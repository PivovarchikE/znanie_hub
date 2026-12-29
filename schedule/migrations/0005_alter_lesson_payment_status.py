from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("schedule", "0004_recurringrule_group_alter_lesson_student_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="lesson",
            name="payment_status",
            field=models.CharField(
                choices=[
                    ("UNPAID", "Не оплачено"),
                    ("PARTIAL", "Оплачено частично"),
                    ("PAID", "Оплачено"),
                ],
                default="UNPAID",
                max_length=20,
                verbose_name="Статус оплаты",
            ),
        ),
    ]
