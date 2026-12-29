"""
Переносит существующие уроки в новый учёт:
- каждому участнику каждого урока создаётся начисление;
- уроки с отметкой «Оплачено» получают платёж на их стоимость (источник IMPORT).
Для группового урока состав берётся такой, какой у группы сейчас.
"""
from decimal import Decimal

from django.db import migrations
from django.utils import timezone

ZERO = Decimal("0.00")


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Lesson = apps.get_model("schedule", "Lesson")
    StudentGroup = apps.get_model("users", "StudentGroup")
    LessonCharge = apps.get_model("payments", "LessonCharge")
    Payment = apps.get_model("payments", "Payment")
    PaymentAllocation = apps.get_model("payments", "PaymentAllocation")

    through = StudentGroup.students.through
    members = {}
    for group_id, student_id in through.objects.using(db).filter(
        studentprofile__deleted_at__isnull=True
    ).values_list("studentgroup_id", "studentprofile_id"):
        members.setdefault(group_id, []).append(student_id)

    today = timezone.localdate()
    lessons = Lesson.objects.using(db).filter(deleted_at__isnull=True).order_by("date", "start_time", "id")

    for lesson in lessons.iterator():
        if lesson.student_id:
            student_ids = [lesson.student_id]
        else:
            student_ids = members.get(lesson.group_id, [])

        was_paid = (
            lesson.payment_status == "PAID"
            and lesson.status != "CANCELED"
            and lesson.price > 0
        )

        for student_id in student_ids:
            charge = LessonCharge.objects.using(db).create(
                lesson_id=lesson.id,
                student_id=student_id,
                group_id=lesson.group_id,
                amount=lesson.price,
                paid_amount=lesson.price if was_paid else ZERO,
            )
            if was_paid:
                payment = Payment.objects.using(db).create(
                    teacher_id=lesson.teacher_id,
                    student_id=student_id,
                    amount=lesson.price,
                    paid_on=min(lesson.date, today),
                    source="IMPORT",
                )
                payment.targets.add(charge)
                PaymentAllocation.objects.using(db).create(
                    payment_id=payment.id, charge_id=charge.id, amount=lesson.price
                )

        # Отметка без денег (отменённый урок, нулевая цена, пустая группа) сбрасывается
        if lesson.payment_status == "PAID" and not (was_paid and student_ids):
            Lesson.objects.using(db).filter(id=lesson.id).update(payment_status="UNPAID")


def backwards(apps, schema_editor):
    # Отметки на уроках остаются как есть; «Частично» превращаем в «Не оплачено»
    Lesson = apps.get_model("schedule", "Lesson")
    Lesson.objects.using(schema_editor.connection.alias).filter(
        payment_status="PARTIAL"
    ).update(payment_status="UNPAID")


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
