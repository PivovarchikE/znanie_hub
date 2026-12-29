from datetime import datetime, timedelta, date, time
from decimal import Decimal
from django.db import transaction
from django.db.models import Q, Sum, Count, F, DecimalField
from payments.models import LessonCharge
from payments.services import accounts_for_lessons, recalculate_accounts, refresh_lessons
from .models import Lesson, RecurringRule


def check_lesson_overlap(teacher, date_val, start_time, end_time, exclude_lesson_id=None):
    """
    Проверяет пересечение времени урока с существующими уроками учителя.
    Возвращает найденный конфликтный урок или None.
    """
    qs = Lesson.objects.filter(
        teacher=teacher,
        date=date_val,
        start_time__lt=end_time,
        end_time__gt=start_time
    ).exclude(status=Lesson.Status.CANCELED)

    if exclude_lesson_id:
        qs = qs.exclude(pk=exclude_lesson_id)

    return qs.select_related('student__user').first()


@transaction.atomic
def create_recurring_lessons(teacher, student, subject, days_of_week, start_time, end_time,
                             price, start_date, end_date, group=None):
    rule = RecurringRule.objects.create(
        teacher=teacher,
        student=student,
        group=group,
        subject=subject,
        days_of_week=days_of_week,
        start_time=start_time,
        end_time=end_time,
        price=price,
        start_date=start_date,
        end_date=end_date
    )

    # bulk_create не вызывает save(), поэтому длительность считаем явно
    t_start = datetime.combine(date.today(), start_time)
    t_end = datetime.combine(date.today(), end_time)
    if t_end <= t_start:
        t_end += timedelta(days=1)
    duration_minutes = max(0, int((t_end - t_start).total_seconds() // 60))

    lessons_to_create = []
    current_date = start_date

    while current_date <= end_date:
        if current_date.weekday() in days_of_week:
            lessons_to_create.append(
                Lesson(
                    teacher=teacher,
                    student=student,
                    group=group,
                    subject=subject,
                    date=current_date,
                    start_time=start_time,
                    end_time=end_time,
                    duration_minutes=duration_minutes,
                    price=price,
                    recurring_rule=rule
                )
            )
        current_date += timedelta(days=1)

    created_lessons = Lesson.objects.bulk_create(lessons_to_create)
    # Начисления участникам и распределение имеющегося аванса
    refresh_lessons(created_lessons)
    return rule, created_lessons


@transaction.atomic
def delete_recurring_lessons(lesson, mode='this_only'):
    """
    Режимы удаления повторяющихся уроков:
    - 'this_only': Удалить только текущий
    - 'future': Удалить этот и все будущие в серии
    - 'all': Удалить все уроки этой серии
    """
    rule = lesson.recurring_rule

    if not rule or mode == 'this_only':
        doomed = Lesson.objects.filter(pk=lesson.pk)
    elif mode == 'future':
        doomed = Lesson.objects.filter(recurring_rule=rule, date__gte=lesson.date)
    elif mode == 'all':
        doomed = Lesson.objects.filter(recurring_rule=rule)
    else:
        return

    # Запоминаем, чьи счета затронуты, пока уроки ещё существуют
    accounts = accounts_for_lessons(doomed)

    if not rule or mode == 'this_only':
        lesson.delete()
    else:
        doomed.delete()
        if mode == 'all':
            rule.delete()

    # Деньги, привязанные к удалённым урокам, возвращаются в аванс
    recalculate_accounts(accounts)


def calculate_schedule_analytics(teacher, start_date, end_date, student_id=None, group_id=None):
    """Универсальный расчет аналитики за произвольный период (неделя/месяц)."""
    queryset = Lesson.objects.filter(
        teacher=teacher,
        date__range=[start_date, end_date]
    )

    if student_id:
        queryset = queryset.filter(student_id=student_id)
    elif group_id:
        queryset = queryset.filter(group_id=group_id)

    total_lessons = queryset.count()
    completed_lessons = queryset.filter(status=Lesson.Status.COMPLETED).count()
    canceled_lessons = queryset.filter(status=Lesson.Status.CANCELED).count()

    paid_lessons = queryset.exclude(status=Lesson.Status.CANCELED).filter(
        payment_status=Lesson.PaymentStatus.PAID
    ).count()

    # Деньги считаются по начислениям: учитываются все участники групп и частичные оплаты
    charges = LessonCharge.objects.filter(
        lesson__in=queryset.exclude(status=Lesson.Status.CANCELED),
        is_excluded=False,
    )

    # Фактический доход: сколько уже оплачено за уроки периода
    total_revenue_agg = charges.aggregate(total=Sum('paid_amount'))['total'] or 0

    # Ожидается к поступлению: остаток долга за проведенные уроки
    expected_revenue_agg = charges.filter(
        lesson__status=Lesson.Status.COMPLETED,
        amount__gt=F('paid_amount'),
    ).aggregate(
        total=Sum(F('amount') - F('paid_amount'), output_field=DecimalField())
    )['total'] or 0

    total_minutes = sum(l.duration_minutes for l in queryset if l.duration_minutes)
    total_hours = round(total_minutes / 60, 1)

    return {
        'total_lessons': total_lessons,
        'completed_lessons': completed_lessons,
        'canceled_lessons': canceled_lessons,
        'paid_lessons': paid_lessons,
        'total_hours': total_hours,
        'total_revenue': float(total_revenue_agg),
        'expected_revenue': float(expected_revenue_agg)
    }
