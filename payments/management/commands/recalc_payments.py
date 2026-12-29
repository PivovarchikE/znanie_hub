from django.core.management.base import BaseCommand

from payments import services
from payments.models import LessonCharge, Payment
from schedule.models import Lesson


class Command(BaseCommand):
    help = ("Пересчитывает начисления и распределение оплат. Нужна, если уроки меняли "
            "в обход приложения (через shell или напрямую в БД).")

    def handle(self, *args, **options):
        lessons = list(Lesson.objects.select_related("group"))
        services.refresh_lessons(lessons)

        accounts = set(Payment.objects.values_list("teacher_id", "student_id"))
        accounts |= set(LessonCharge.objects.values_list("lesson__teacher_id", "student_id"))
        services.recalculate_accounts(accounts)

        self.stdout.write(self.style.SUCCESS(
            f"Готово: занятий — {len(lessons)}, счетов — {len(accounts)}."
        ))
