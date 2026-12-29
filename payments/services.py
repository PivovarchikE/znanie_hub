"""
Бизнес-логика учёта оплат.

Любое изменение (урок, состав группы, платёж) приводит к пересчёту «счёта»
пары учитель–ученик: все деньги заново раскладываются по занятиям (см. allocation.py).
Поэтому отмена или удаление урока автоматически возвращает деньги в аванс.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone

from schedule.models import Lesson
from users.models import StudentGroup, StudentProfile

from .allocation import ChargeItem, PaymentItem, distribute
from .models import LessonCharge, Payment, PaymentAllocation

ZERO = Decimal("0.00")


class PaymentError(Exception):
    """Ошибка, текст которой можно показать учителю."""


def student_name(student):
    return student.user.full_name or student.user.username


# ---------------------------------------------------------------------------
# Начисления
# ---------------------------------------------------------------------------

def _sync_charges(lesson):
    """
    Приводит список начислений урока в соответствие с участниками.
    Возвращает множество id учеников, чьи счета нужно пересчитать.

    Состав группового урока:
    - пока урок «Назначено» — повторяет текущий состав группы;
    - после проведения/отмены — фиксируется и не меняется вместе с группой.
    """
    existing = {c.student_id: c for c in LessonCharge.objects.filter(lesson=lesson)}

    if lesson.student_id:
        wanted = {lesson.student_id}
    elif lesson.group_id:
        group_changed = any(c.group_id != lesson.group_id for c in existing.values())
        if lesson.status == Lesson.Status.SCHEDULED or group_changed or not existing:
            wanted = set(lesson.group.students.values_list("id", flat=True))
        else:
            wanted = set(existing)
    else:
        wanted = set(existing)  # группа удалена — историю не трогаем

    affected = set(existing) | wanted

    obsolete = [c.id for sid, c in existing.items() if sid not in wanted]
    if obsolete:
        LessonCharge.objects.filter(id__in=obsolete).delete()

    for student_id in wanted:
        charge = existing.get(student_id)
        if charge is None:
            LessonCharge.objects.create(
                lesson=lesson,
                student_id=student_id,
                group_id=lesson.group_id,
                amount=lesson.price,
            )
            continue

        charge.group_id = lesson.group_id
        if not charge.is_custom_amount:
            charge.amount = lesson.price
        charge.save(update_fields=["group", "amount", "updated_at"])

    return affected


@transaction.atomic
def refresh_lessons(lessons):
    """Вызывать после создания или изменения уроков."""
    lessons = list(lessons)
    accounts = set()
    for lesson in lessons:
        for student_id in _sync_charges(lesson):
            accounts.add((lesson.teacher_id, student_id))

    recalculate_accounts(accounts)
    update_lesson_statuses([lesson.id for lesson in lessons])


def refresh_lesson(lesson):
    refresh_lessons([lesson])


def accounts_for_lessons(lessons_qs):
    """Пары (учитель, ученик), затронутые уроками. Нужно получить ДО удаления уроков."""
    return set(
        LessonCharge.objects.filter(lesson__in=lessons_qs)
        .values_list("lesson__teacher_id", "student_id")
    )


# ---------------------------------------------------------------------------
# Пересчёт
# ---------------------------------------------------------------------------

def recalculate_accounts(accounts):
    # Сортировка задаёт единый порядок блокировок и защищает от взаимных блокировок
    for teacher_id, student_id in sorted(accounts):
        recalculate_account(teacher_id, student_id)


@transaction.atomic
def recalculate_account(teacher_id, student_id):
    """Заново распределяет все платежи ученика по его занятиям у этого учителя."""
    # Блокируем ученика, чтобы два одновременных пересчёта не перемешались
    list(StudentProfile.all_objects.select_for_update().filter(pk=student_id))

    charges = list(
        LessonCharge.objects
        .filter(lesson__teacher_id=teacher_id, student_id=student_id)
        .select_related("lesson")
    )
    payments = list(
        Payment.objects
        .filter(teacher_id=teacher_id, student_id=student_id)
        .prefetch_related("targets")
    )

    shares = distribute(
        [
            ChargeItem(
                id=c.id,
                amount=c.amount,
                is_completed=c.lesson.status == Lesson.Status.COMPLETED,
                date=c.lesson.date,
                start_time=c.lesson.start_time,
            )
            for c in charges if c.is_billable
        ],
        [
            PaymentItem(
                id=p.id,
                amount=p.amount,
                paid_on=p.paid_on,
                target_ids=frozenset(t.id for t in p.targets.all()),
            )
            for p in payments
        ],
    )

    PaymentAllocation.objects.filter(
        charge__student_id=student_id, charge__lesson__teacher_id=teacher_id
    ).delete()
    PaymentAllocation.objects.bulk_create([
        PaymentAllocation(payment_id=payment_id, charge_id=charge_id, amount=amount)
        for (payment_id, charge_id), amount in shares.items()
    ])

    paid = {}
    for (_payment_id, charge_id), amount in shares.items():
        paid[charge_id] = paid.get(charge_id, ZERO) + amount
    for charge in charges:
        charge.paid_amount = paid.get(charge.id, ZERO)
    LessonCharge.objects.bulk_update(charges, ["paid_amount"])

    update_lesson_statuses({c.lesson_id for c in charges})


def lesson_payment_status(charges):
    """Сводный статус урока по начислениям всех участников."""
    billable = [c for c in charges if c.is_billable]
    if not billable:
        return Lesson.PaymentStatus.UNPAID
    if all(c.paid_amount >= c.amount for c in billable):
        return Lesson.PaymentStatus.PAID
    if any(c.paid_amount > 0 for c in billable):
        return Lesson.PaymentStatus.PARTIAL
    return Lesson.PaymentStatus.UNPAID


def update_lesson_statuses(lesson_ids):
    lesson_ids = list(lesson_ids)
    by_lesson = {lesson_id: [] for lesson_id in lesson_ids}
    for charge in LessonCharge.objects.filter(lesson_id__in=lesson_ids).select_related("lesson"):
        by_lesson[charge.lesson_id].append(charge)

    by_status = {}
    for lesson_id, charges in by_lesson.items():
        by_status.setdefault(lesson_payment_status(charges), []).append(lesson_id)

    for status, ids in by_status.items():
        # update() вместо save(): не запускаем валидацию урока ради одного поля
        Lesson.all_objects.filter(id__in=ids).update(payment_status=status)


# ---------------------------------------------------------------------------
# Платежи и действия учителя
# ---------------------------------------------------------------------------

@transaction.atomic
def create_payment(teacher, student, amount, paid_on=None, method=Payment.Method.UNSPECIFIED,
                   comment="", source=Payment.Source.MANUAL, charges=()):
    if amount is None or amount <= 0:
        raise PaymentError("Сумма оплаты должна быть больше нуля.")

    charges = list(charges)
    for charge in charges:
        if charge.student_id != student.id or charge.lesson.teacher_id != teacher.id:
            raise PaymentError("Выбрано чужое занятие.")

    payment = Payment.objects.create(
        teacher=teacher,
        student=student,
        amount=amount,
        paid_on=paid_on or timezone.localdate(),
        method=method,
        comment=comment,
        source=source,
    )
    if charges:
        payment.targets.set(charges)

    recalculate_account(teacher.id, student.id)
    return payment


@transaction.atomic
def cancel_payment(payment):
    teacher_id, student_id = payment.teacher_id, payment.student_id
    payment.delete()  # мягкое удаление: запись остаётся в БД
    recalculate_account(teacher_id, student_id)


@transaction.atomic
def mark_charge_paid(charge):
    """«Оплачено» в один клик: создаёт платёж ровно на недостающую сумму."""
    charge = LessonCharge.objects.select_related("lesson__teacher", "student").get(pk=charge.pk)
    if charge.due <= 0:
        return None
    return create_payment(
        teacher=charge.lesson.teacher,
        student=charge.student,
        amount=charge.due,
        source=Payment.Source.CALENDAR,
        charges=[charge],
    )


@transaction.atomic
def unmark_charge(charge):
    """
    Отменяет отметку «Оплачено». Удаляются только платежи, созданные отметкой.
    Платежи, внесённые вручную, отменяются явно в разделе «Оплаты».
    Возвращает пояснение для учителя или пустую строку.
    """
    quick = list(
        charge.targeted_payments.filter(
            source__in=[Payment.Source.CALENDAR, Payment.Source.IMPORT]
        )
    )
    for payment in quick:
        # Старый перенесённый платёж всегда относится к одному занятию
        cancel_payment(payment)

    charge.refresh_from_db()
    if charge.paid_amount <= 0:
        return ""
    if quick:
        return (f"Отметка снята, но {charge.paid_amount} BYN по этому занятию "
                f"покрыты другими платежами (аванс).")
    return ("Это занятие оплачено из внесённого платежа или аванса. "
            "Чтобы изменить оплату, отмените платёж на странице оплат ученика.")


def mark_lesson_paid(lesson):
    for charge in LessonCharge.objects.filter(lesson=lesson).select_related("lesson"):
        mark_charge_paid(charge)


def unmark_lesson(lesson):
    """Возвращает список пояснений (по участникам)."""
    notes = []
    charges = LessonCharge.objects.filter(lesson=lesson).select_related("lesson", "student__user")
    for charge in charges:
        note = unmark_charge(charge)
        if note:
            notes.append(f"{student_name(charge.student)}: {note}")
    return notes


@transaction.atomic
def apply_charge_action(charge, action, amount=None):
    """Действия над начислением одного участника. Возвращает пояснение для учителя."""
    charge = LessonCharge.objects.select_related("lesson", "student").get(pk=charge.pk)
    note = ""

    if action == "mark_paid":
        if charge.is_canceled:
            raise PaymentError("Занятие отменено — оплата не требуется.")
        mark_charge_paid(charge)
        return note
    if action == "unmark":
        return unmark_charge(charge)

    if action == "exclude":
        charge.is_excluded = True
    elif action == "include":
        charge.is_excluded = False
    elif action == "set_amount":
        if amount is None or amount < 0:
            raise PaymentError("Укажите корректную сумму.")
        charge.amount = amount
        charge.is_custom_amount = True
    elif action == "reset_amount":
        charge.amount = charge.lesson.price
        charge.is_custom_amount = False
    else:
        raise PaymentError("Неизвестное действие.")

    charge.save(update_fields=["is_excluded", "amount", "is_custom_amount", "updated_at"])
    recalculate_account(charge.lesson.teacher_id, charge.student_id)
    return note


# ---------------------------------------------------------------------------
# Сводки
# ---------------------------------------------------------------------------

@dataclass
class Account:
    """Состояние расчётов с одним учеником."""
    student: StudentProfile
    today: object
    charges: list = field(default_factory=list)   # все подлежащие оплате, по возрастанию даты
    received_total: Decimal = ZERO

    @property
    def name(self):
        return student_name(self.student)

    @property
    def debts(self):
        """Проведённые, но не оплаченные полностью."""
        return [c for c in self.charges
                if c.lesson.status == Lesson.Status.COMPLETED and c.due > 0]

    @property
    def unmarked(self):
        """Прошедшие по календарю, не отмеченные как проведённые и не оплаченные."""
        return [c for c in self.charges
                if c.lesson.status == Lesson.Status.SCHEDULED
                and c.lesson.date < self.today and c.due > 0]

    @property
    def upcoming(self):
        return [c for c in self.charges
                if c.lesson.status == Lesson.Status.SCHEDULED
                and (c.lesson.date >= self.today or c.due == 0)]

    @property
    def prepaid(self):
        """Ещё не проведённые занятия, на которые уже есть деньги."""
        return [c for c in self.charges
                if c.lesson.status == Lesson.Status.SCHEDULED and c.paid_amount > 0]

    @property
    def paid_completed(self):
        return [c for c in self.charges
                if c.lesson.status == Lesson.Status.COMPLETED and c.due == 0]

    @property
    def debt_total(self):
        return sum((c.due for c in self.debts), ZERO)

    @property
    def prepaid_total(self):
        return sum((c.paid_amount for c in self.prepaid), ZERO)

    @property
    def prepaid_full_count(self):
        return sum(1 for c in self.prepaid if c.due == 0)

    @property
    def free_credit(self):
        """Деньги, которые пока не к чему отнести (нет подходящих занятий в календаре)."""
        used = sum((c.paid_amount for c in self.charges), ZERO)
        return max(self.received_total - used, ZERO)

    @property
    def advance_total(self):
        return self.prepaid_total + self.free_credit


def teacher_charges(teacher):
    return (
        LessonCharge.objects
        .filter(
            lesson__teacher=teacher,
            lesson__deleted_at__isnull=True,
            is_excluded=False,
            amount__gt=0,
        )
        .exclude(lesson__status=Lesson.Status.CANCELED)
        .select_related("lesson", "lesson__subject", "lesson__group", "student__user")
        .order_by("lesson__date", "lesson__start_time", "id")
    )


def teacher_students(teacher):
    """Ученики учителя, включая бывших, по которым есть начисления или платежи."""
    with_charges = LessonCharge.objects.filter(lesson__teacher=teacher).values("student_id")
    with_payments = Payment.objects.filter(teacher=teacher).values("student_id")
    ids = StudentProfile.objects.filter(
        Q(teachers=teacher) | Q(id__in=with_charges) | Q(id__in=with_payments)
    ).values("id")
    return (
        StudentProfile.objects
        .filter(id__in=ids)
        .select_related("user", "school_class")
        .prefetch_related(Prefetch(
            "student_groups",
            queryset=StudentGroup.objects.filter(teacher=teacher),
            to_attr="teacher_groups",
        ))
    )


def build_accounts(teacher, students):
    """Возвращает {student_id: Account} для переданных учеников."""
    today = timezone.localdate()
    accounts = {s.id: Account(student=s, today=today) for s in students}

    for charge in teacher_charges(teacher).filter(student_id__in=accounts.keys()):
        accounts[charge.student_id].charges.append(charge)

    payments = Payment.objects.filter(teacher=teacher, student_id__in=accounts.keys())
    for student_id, amount in payments.values_list("student_id", "amount"):
        accounts[student_id].received_total += amount

    return accounts


def lesson_payload(lesson):
    """Данные об оплате урока для окна редактирования в календаре."""
    charges = list(
        LessonCharge.objects.filter(lesson=lesson)
        .select_related("lesson", "student__user")
        .order_by("student__user__last_name", "student__user__first_name")
    )
    accounts = build_accounts(lesson.teacher, [c.student for c in charges])

    participants = []
    for c in charges:
        account = accounts[c.student_id]
        participants.append({
            "charge_id": str(c.id),
            "student_id": str(c.student_id),
            "name": student_name(c.student),
            "amount": float(c.amount),
            "paid": float(c.paid_amount),
            "due": float(c.due),
            "state": str(c.state),
            "state_label": c.state_label,
            "is_excluded": c.is_excluded,
            "is_custom_amount": c.is_custom_amount,
            "total_debt": float(account.debt_total),
            "free_credit": float(account.free_credit),
        })

    return {
        "lesson_id": str(lesson.id),
        "is_group": bool(lesson.group_id),
        "participants": participants,
    }
