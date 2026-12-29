"""Тесты учёта оплат с базой данных (pytest-django)."""
import json
from datetime import time, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from payments import services
from payments.models import LessonCharge, Payment
from schedule.models import Lesson
from schedule.services import calculate_schedule_analytics, create_recurring_lessons, delete_recurring_lessons
from users.models import Role, StudentGroup, StudentProfile, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def teacher(teacher_user):
    return teacher_user.teacher_profile


@pytest.fixture
def make_student(teacher):
    def factory(username):
        role, _ = Role.objects.get_or_create(slug="student", defaults={"name": "Ученик"})
        user = User.objects.create_user(username=username, password="password", role=role)
        profile = StudentProfile.objects.create(user=user)
        profile.teachers.add(teacher)
        return profile

    return factory


@pytest.fixture
def student(make_student):
    return make_student("anna")


def make_lesson(teacher, days=-1, status=Lesson.Status.COMPLETED, price="45", **target):
    lesson = Lesson.objects.create(
        teacher=teacher,
        date=timezone.localdate() + timedelta(days=days),
        start_time=time(12, 0),
        end_time=time(13, 0),
        status=status,
        price=Decimal(price),
        **target,
    )
    services.refresh_lesson(lesson)
    return lesson


def account(teacher, student):
    return services.build_accounts(teacher, [student])[student.id]


def reload(lesson):
    lesson.refresh_from_db()
    return lesson


def test_overpayment_becomes_prepayment(teacher, student):
    first = make_lesson(teacher, -7, student=student)
    second = make_lesson(teacher, -1, student=student)
    services.create_payment(teacher, student, Decimal("100"))

    assert reload(first).payment_status == "PAID"
    assert reload(second).payment_status == "PAID"
    assert account(teacher, student).free_credit == Decimal("10")

    third = make_lesson(teacher, 3, Lesson.Status.SCHEDULED, student=student)
    assert reload(third).payment_status == "PARTIAL"
    assert account(teacher, student).free_credit == 0
    assert account(teacher, student).prepaid_total == Decimal("10")


def test_debt_counts_only_completed(teacher, student):
    make_lesson(teacher, -7, student=student)
    make_lesson(teacher, 7, Lesson.Status.SCHEDULED, student=student)

    result = account(teacher, student)
    assert result.debt_total == Decimal("45")
    assert len(result.debts) == 1


def test_cancel_payment_restores_debt(teacher, student):
    lesson = make_lesson(teacher, student=student)
    payment = services.create_payment(teacher, student, Decimal("45"))
    services.cancel_payment(payment)

    assert reload(lesson).payment_status == "UNPAID"
    assert account(teacher, student).debt_total == Decimal("45")
    assert Payment.all_objects.get(pk=payment.pk).deleted_at is not None


def test_canceled_lesson_returns_money(teacher, student):
    lesson = make_lesson(teacher, 1, Lesson.Status.SCHEDULED, student=student)
    services.mark_lesson_paid(lesson)

    lesson.status = Lesson.Status.CANCELED
    lesson.save()
    services.refresh_lesson(lesson)

    assert account(teacher, student).free_credit == Decimal("45")


def test_deleted_lesson_returns_money(teacher, student):
    lesson = make_lesson(teacher, student=student)
    services.mark_lesson_paid(lesson)
    delete_recurring_lessons(lesson)

    assert not LessonCharge.objects.exists()
    assert account(teacher, student).free_credit == Decimal("45")


def test_series_is_covered_by_advance(teacher, student):
    services.create_payment(teacher, student, Decimal("90"))
    today = timezone.localdate()
    _rule, lessons = create_recurring_lessons(
        teacher, student, None, [today.weekday()], time(12), time(13), Decimal("45"),
        today, today + timedelta(weeks=3),
    )

    statuses = [reload(lesson).payment_status for lesson in lessons]
    assert statuses == ["PAID", "PAID", "UNPAID", "UNPAID"]

    delete_recurring_lessons(lessons[0], mode="all")
    assert account(teacher, student).free_credit == Decimal("90")


def test_unmark_removes_only_calendar_payment(teacher, student):
    lesson = make_lesson(teacher, student=student)
    services.mark_lesson_paid(lesson)
    assert services.unmark_lesson(lesson) == []
    assert reload(lesson).payment_status == "UNPAID"

    services.create_payment(teacher, student, Decimal("45"))
    assert services.unmark_lesson(lesson)  # есть пояснение для учителя
    assert reload(lesson).payment_status == "PAID"


def test_group_is_tracked_per_student(teacher, make_student):
    first, second = make_student("first"), make_student("second")
    group = StudentGroup.objects.create(name="5А", teacher=teacher)
    group.students.set([first, second])
    lesson = make_lesson(teacher, group=group, price="30")

    services.mark_charge_paid(LessonCharge.objects.get(lesson=lesson, student=first))

    assert reload(lesson).payment_status == "PARTIAL"
    assert account(teacher, first).debt_total == 0
    assert account(teacher, second).debt_total == Decimal("30")


def test_membership_change_affects_only_future_lessons(teacher, make_student):
    first, newcomer = make_student("first"), make_student("newcomer")
    group = StudentGroup.objects.create(name="5А", teacher=teacher)
    group.students.set([first])
    past = make_lesson(teacher, -3, group=group)
    future = make_lesson(teacher, 3, Lesson.Status.SCHEDULED, group=group)

    group.students.add(newcomer)

    assert past.charges.count() == 1
    assert future.charges.count() == 2


def test_custom_amount_survives_price_change(teacher, student):
    lesson = make_lesson(teacher, student=student)
    charge = lesson.charges.get()
    services.apply_charge_action(charge, "set_amount", Decimal("20"))

    lesson.price = Decimal("50")
    lesson.save()
    services.refresh_lesson(lesson)

    assert lesson.charges.get().amount == Decimal("20")


def test_analytics_uses_real_money(teacher, student):
    lesson = make_lesson(teacher, student=student)
    services.create_payment(teacher, student, Decimal("10"))

    stats = calculate_schedule_analytics(teacher, lesson.date, lesson.date)
    assert stats["total_revenue"] == 10.0
    assert stats["expected_revenue"] == 35.0


def _save(client, lesson, **extra):
    payload = {
        "id": lesson.id, "target_type": "student", "student_id": lesson.student_id,
        "date": str(lesson.date), "start_time": "12:00", "end_time": "13:00",
        "price": 45, "status": lesson.status, **extra,
    }
    return client.post(reverse("schedule:api_save_lesson"), json.dumps(payload),
                       content_type="application/json", secure=True)


def test_calendar_save_does_not_invent_money(client, teacher_user, teacher, student):
    client.force_login(teacher_user)
    lesson = make_lesson(teacher, student=student)
    services.mark_lesson_paid(lesson)

    # Подорожавший урок: статус «Частично», новый платёж сам не появляется
    response = _save(client, lesson, price=60, payment_status=None)

    assert response.status_code == 200
    assert reload(lesson).payment_status == "PARTIAL"
    assert Payment.objects.count() == 1


def test_pages_open(client, teacher_user, teacher, student):
    client.force_login(teacher_user)
    group = StudentGroup.objects.create(name="5А", teacher=teacher)
    group.students.set([student])
    lesson = make_lesson(teacher, group=group)
    services.create_payment(teacher, student, Decimal("10"))

    urls = [
        reverse("payments:overview"),
        reverse("payments:student", args=[student.id]),
        reverse("payments:group", args=[group.id]) + f"?month={lesson.date:%Y-%m}",
        reverse("payments:api_lesson", args=[lesson.id]),
        reverse("schedule:list"),
    ]
    for url in urls:
        assert client.get(url, secure=True).status_code == 200, url


def test_other_teacher_has_no_access(client, teacher, student):
    from users.models import TeacherProfile

    stranger = User.objects.create_user(username="stranger", password="password")
    TeacherProfile.objects.create(user=stranger)
    lesson = make_lesson(teacher, student=student)
    client.force_login(stranger)

    assert client.get(reverse("payments:student", args=[student.id]), secure=True).status_code == 404
    response = client.post(
        reverse("payments:api_charge", args=[lesson.charges.get().id]),
        json.dumps({"action": "mark_paid"}), content_type="application/json", secure=True,
    )
    assert response.status_code == 404
    assert not Payment.objects.exists()
