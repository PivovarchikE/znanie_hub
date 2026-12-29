from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from users.models import BaseModel

ZERO = Decimal("0.00")


class LessonCharge(models.Model):
    """
    Начисление: сколько конкретный ученик должен за конкретное занятие.
    Для индивидуального урока начисление одно, для группового — по одному на каждого участника.
    """

    class State(models.TextChoices):
        PAID = "PAID", "Оплачено"
        PARTIAL = "PARTIAL", "Частично"
        UNPAID = "UNPAID", "Не оплачено"
        FREE = "FREE", "Без оплаты"
        CANCELED = "CANCELED", "Отменено"

    lesson = models.ForeignKey(
        "schedule.Lesson",
        on_delete=models.CASCADE,
        related_name="charges",
        verbose_name="Занятие",
    )
    student = models.ForeignKey(
        "users.StudentProfile",
        on_delete=models.CASCADE,
        related_name="lesson_charges",
        verbose_name="Ученик",
    )
    # Группа на момент начисления (чтобы заметить, что занятие перенесли в другую группу)
    group = models.ForeignKey(
        "users.StudentGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Группа",
    )
    amount = models.DecimalField("Сумма к оплате", max_digits=10, decimal_places=2, default=ZERO)
    # Кэш суммы распределений; пересчитывается в payments.services
    paid_amount = models.DecimalField("Оплачено", max_digits=10, decimal_places=2, default=ZERO)
    is_custom_amount = models.BooleanField("Индивидуальная сумма", default=False)
    is_excluded = models.BooleanField("Освобождён от оплаты", default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Начисление за занятие"
        verbose_name_plural = "Начисления за занятия"
        constraints = [
            models.UniqueConstraint(fields=["lesson", "student"], name="unique_lesson_student_charge")
        ]

    def __str__(self):
        return f"{self.student_id} / занятие {self.lesson_id}: {self.paid_amount} из {self.amount}"

    # --- вычисляемые свойства (используют self.lesson) ---

    @property
    def is_canceled(self):
        return self.lesson.status == "CANCELED"

    @property
    def is_billable(self):
        """Нужно ли вообще платить за это занятие."""
        return (
            self.lesson.deleted_at is None
            and not self.is_canceled
            and not self.is_excluded
            and self.amount > 0
        )

    @property
    def due(self):
        """Сколько осталось доплатить."""
        if not self.is_billable:
            return ZERO
        return max(self.amount - self.paid_amount, ZERO)

    @property
    def state(self):
        if self.is_canceled:
            return self.State.CANCELED
        if not self.is_billable:
            return self.State.FREE
        if self.paid_amount >= self.amount:
            return self.State.PAID
        if self.paid_amount > 0:
            return self.State.PARTIAL
        return self.State.UNPAID

    @property
    def state_label(self):
        return self.State(self.state).label


class Payment(BaseModel):
    """Деньги, полученные учителем за ученика (любая сумма: за урок, за несколько, авансом)."""

    class Method(models.TextChoices):
        UNSPECIFIED = "UNSPECIFIED", "Не указан"
        CASH = "CASH", "Наличные"
        CARD = "CARD", "Карта"
        TRANSFER = "TRANSFER", "ЕРИП"
        OTHER = "OTHER", "Другое"

    class Source(models.TextChoices):
        MANUAL = "MANUAL", "Раздел «Оплаты»"
        CALENDAR = "CALENDAR", "Отметка об оплате занятия"
        IMPORT = "IMPORT", "Перенесено из старых отметок"

    teacher = models.ForeignKey(
        "users.TeacherProfile",
        on_delete=models.CASCADE,
        related_name="payments",
        verbose_name="Преподаватель",
    )
    student = models.ForeignKey(
        "users.StudentProfile",
        on_delete=models.CASCADE,
        related_name="payments",
        verbose_name="Ученик",
    )
    amount = models.DecimalField(
        "Сумма",
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    paid_on = models.DateField("Дата оплаты", default=timezone.localdate)
    method = models.CharField(
        "Способ оплаты", max_length=20, choices=Method.choices, default=Method.UNSPECIFIED
    )
    source = models.CharField(
        "Источник", max_length=20, choices=Source.choices, default=Source.MANUAL
    )
    comment = models.CharField("Комментарий", max_length=255, blank=True)
    # Занятия, которые учитель выбрал для этой оплаты (необязательно)
    targets = models.ManyToManyField(
        LessonCharge,
        blank=True,
        related_name="targeted_payments",
        verbose_name="За какие занятия",
    )

    class Meta:
        ordering = ["-paid_on", "-id"]
        verbose_name = "Оплата"
        verbose_name_plural = "Оплаты"
        indexes = [
            models.Index(fields=["teacher", "student"], name="payments_teacher_student_idx"),
        ]

    def __str__(self):
        return f"{self.amount} от {self.paid_on:%d.%m.%Y} (ученик {self.student_id})"


class PaymentAllocation(models.Model):
    """Какая часть платежа ушла на какое занятие. Производные данные: пересоздаются при пересчёте."""

    payment = models.ForeignKey(
        Payment, on_delete=models.CASCADE, related_name="allocations", verbose_name="Оплата"
    )
    charge = models.ForeignKey(
        LessonCharge, on_delete=models.CASCADE, related_name="allocations", verbose_name="Начисление"
    )
    amount = models.DecimalField("Сумма", max_digits=10, decimal_places=2)

    class Meta:
        verbose_name = "Распределение оплаты"
        verbose_name_plural = "Распределения оплат"
        constraints = [
            models.UniqueConstraint(fields=["payment", "charge"], name="unique_payment_charge_allocation")
        ]