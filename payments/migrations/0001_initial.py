import django.contrib.auth.models
import django.core.validators
import django.db.models.deletion
import django.db.models.functions.datetime
import django.utils.timezone
import users.models
from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("schedule", "0005_alter_lesson_payment_status"),
        ("users", "0016_user_is_validate_approve_existing"),
    ]

    operations = [
        migrations.CreateModel(
            name="LessonCharge",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("0.00"),
                        max_digits=10,
                        verbose_name="Сумма к оплате",
                    ),
                ),
                (
                    "paid_amount",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("0.00"),
                        max_digits=10,
                        verbose_name="Оплачено",
                    ),
                ),
                (
                    "is_custom_amount",
                    models.BooleanField(
                        default=False, verbose_name="Индивидуальная сумма"
                    ),
                ),
                (
                    "is_excluded",
                    models.BooleanField(
                        default=False, verbose_name="Освобождён от оплаты"
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "group",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="users.studentgroup",
                        verbose_name="Группа",
                    ),
                ),
                (
                    "lesson",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="charges",
                        to="schedule.lesson",
                        verbose_name="Занятие",
                    ),
                ),
                (
                    "student",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="lesson_charges",
                        to="users.studentprofile",
                        verbose_name="Ученик",
                    ),
                ),
            ],
            options={
                "verbose_name": "Начисление за занятие",
                "verbose_name_plural": "Начисления за занятия",
            },
        ),
        migrations.CreateModel(
            name="Payment",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        auto_now_add=True,
                        db_default=django.db.models.functions.datetime.Now(),
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        auto_now=True,
                        db_default=django.db.models.functions.datetime.Now(),
                    ),
                ),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=10,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.01"))
                        ],
                        verbose_name="Сумма",
                    ),
                ),
                (
                    "paid_on",
                    models.DateField(
                        default=django.utils.timezone.localdate,
                        verbose_name="Дата оплаты",
                    ),
                ),
                (
                    "method",
                    models.CharField(
                        choices=[
                            ("UNSPECIFIED", "Не указан"),
                            ("CASH", "Наличные"),
                            ("CARD", "Карта"),
                            ("TRANSFER", "Перевод / ЕРИП"),
                            ("OTHER", "Другое"),
                        ],
                        default="UNSPECIFIED",
                        max_length=20,
                        verbose_name="Способ оплаты",
                    ),
                ),
                (
                    "source",
                    models.CharField(
                        choices=[
                            ("MANUAL", "Раздел «Оплаты»"),
                            ("CALENDAR", "Отметка об оплате занятия"),
                            ("IMPORT", "Перенесено из старых отметок"),
                        ],
                        default="MANUAL",
                        max_length=20,
                        verbose_name="Источник",
                    ),
                ),
                (
                    "comment",
                    models.CharField(
                        blank=True, max_length=255, verbose_name="Комментарий"
                    ),
                ),
                (
                    "student",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="payments",
                        to="users.studentprofile",
                        verbose_name="Ученик",
                    ),
                ),
                (
                    "targets",
                    models.ManyToManyField(
                        blank=True,
                        related_name="targeted_payments",
                        to="payments.lessoncharge",
                        verbose_name="За какие занятия",
                    ),
                ),
                (
                    "teacher",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="payments",
                        to="users.teacherprofile",
                        verbose_name="Преподаватель",
                    ),
                ),
            ],
            options={
                "verbose_name": "Оплата",
                "verbose_name_plural": "Оплаты",
                "ordering": ["-paid_on", "-id"],
            },
            managers=[
                ("objects", users.models.SoftDeleteManager()),
                ("all_objects", django.contrib.auth.models.UserManager()),
            ],
        ),
        migrations.CreateModel(
            name="PaymentAllocation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "amount",
                    models.DecimalField(
                        decimal_places=2, max_digits=10, verbose_name="Сумма"
                    ),
                ),
                (
                    "charge",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="allocations",
                        to="payments.lessoncharge",
                        verbose_name="Начисление",
                    ),
                ),
                (
                    "payment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="allocations",
                        to="payments.payment",
                        verbose_name="Оплата",
                    ),
                ),
            ],
            options={
                "verbose_name": "Распределение оплаты",
                "verbose_name_plural": "Распределения оплат",
            },
        ),
        migrations.AddConstraint(
            model_name="lessoncharge",
            constraint=models.UniqueConstraint(
                fields=("lesson", "student"), name="unique_lesson_student_charge"
            ),
        ),
        migrations.AddIndex(
            model_name="payment",
            index=models.Index(
                fields=["teacher", "student"], name="payments_teacher_student_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="paymentallocation",
            constraint=models.UniqueConstraint(
                fields=("payment", "charge"), name="unique_payment_charge_allocation"
            ),
        ),
    ]
