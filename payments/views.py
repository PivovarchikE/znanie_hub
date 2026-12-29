import json
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Prefetch, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from schedule.models import Lesson
from users.models import StudentGroup

from . import services
from .forms import PaymentForm, parse_money
from .models import LessonCharge, Payment, PaymentAllocation

ZERO = Decimal("0.00")
UPCOMING_LIMIT = 12
PAYMENTS_PER_PAGE = 10
HISTORY_PER_PAGE = 15

MONTH_NAMES = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]


def teacher_required(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        teacher = getattr(request.user, "teacher_profile", None)
        if not teacher:
            raise PermissionDenied("Раздел оплат доступен только преподавателям.")
        request.teacher = teacher
        return view(request, *args, **kwargs)

    return wrapper


def _redirect_back(request, fallback):
    url = request.POST.get("next", "")
    if url and url_has_allowed_host_and_scheme(
            url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(url)
    return redirect(fallback)


def _own_charge(request, charge_id):
    return get_object_or_404(
        LessonCharge.objects.select_related("lesson"),
        pk=charge_id,
        lesson__teacher=request.teacher,
        lesson__deleted_at__isnull=True,
    )


# ---------------------------------------------------------------------------
# Сводка по всем ученикам
# ---------------------------------------------------------------------------

@require_GET
@teacher_required
def overview_view(request):
    teacher = request.teacher
    show = request.GET.get("show", "all")
    query = request.GET.get("q", "").strip().lower()
    groups = list(StudentGroup.objects.filter(teacher=teacher).order_by("status", "name"))

    group_id = request.GET.get("group", "")
    selected_group = next((g for g in groups if str(g.id) == group_id), None)

    all_accounts = list(
        services.build_accounts(teacher, services.teacher_students(teacher)).values()
    )

    accounts = all_accounts
    if selected_group:
        member_ids = set(selected_group.students.values_list("id", flat=True))
        accounts = [a for a in accounts if a.student.id in member_ids]
    if query:
        accounts = [a for a in accounts
                    if query in a.name.lower() or query in a.student.user.username.lower()]
    if show == "debtors":
        accounts = [a for a in accounts if a.debts]
    elif show == "advance":
        accounts = [a for a in accounts if a.advance_total > 0]
    elif show == "unmarked":
        accounts = [a for a in accounts if a.unmarked]

    # Сначала самые крупные долги, затем по алфавиту
    accounts.sort(key=lambda a: (-a.debt_total, a.name.lower()))

    month_start = timezone.localdate().replace(day=1)
    received_month = Payment.objects.filter(
        teacher=teacher, paid_on__gte=month_start
    ).aggregate(total=Sum("amount"))["total"] or ZERO

    return render(request, "payments/overview.html", {
        "accounts": accounts,
        "groups": groups,
        "selected_group": selected_group,
        "show": show,
        "query": request.GET.get("q", ""),
        "total_debt": sum((a.debt_total for a in all_accounts), ZERO),
        "debtors_count": sum(1 for a in all_accounts if a.debts),
        "debt_lessons_count": sum(len(a.debts) for a in all_accounts),
        "total_advance": sum((a.advance_total for a in all_accounts), ZERO),
        "unmarked_count": sum(len(a.unmarked) for a in all_accounts),
        "received_month": received_month,
        "filtered_debt": sum((a.debt_total for a in accounts), ZERO),
    })


# ---------------------------------------------------------------------------
# Счёт ученика
# ---------------------------------------------------------------------------

@require_http_methods(["GET", "POST"])
@teacher_required
def student_account_view(request, student_id):
    teacher = request.teacher
    student = get_object_or_404(services.teacher_students(teacher), pk=student_id)

    if request.method == "POST":
        form = PaymentForm(request.POST, teacher=teacher, student=student)
        if form.is_valid():
            data = form.cleaned_data
            try:
                services.create_payment(
                    teacher=teacher,
                    student=student,
                    amount=data["amount"],
                    paid_on=data["paid_on"],
                    method=data["method"],
                    comment=data["comment"],
                    charges=data["charges"],
                )
            except services.PaymentError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, f"Оплата {data['amount']} BYN сохранена.")
                return redirect("payments:student", student_id=student.id)
        selected = {str(v) for v in request.POST.getlist("charges")}
    else:
        form = PaymentForm(teacher=teacher, student=student)
        selected = set(request.GET.getlist("charge"))

    account = services.build_accounts(teacher, [student])[student.id]

    upcoming = account.upcoming
    # Ближайшие занятия плюс все, на которые уже внесены деньги
    upcoming_shown = [c for i, c in enumerate(upcoming)
                      if i < UPCOMING_LIMIT or c.paid_amount > 0]

    # Что можно выбрать в форме оплаты: долги, неотмеченные и ближайшие неоплаченные
    payable = account.debts + account.unmarked + [
        c for c in upcoming if c.due > 0
    ][:UPCOMING_LIMIT]
    payable_rows = [{"charge": c, "selected": str(c.id) in selected} for c in payable]

    payments = (
        Payment.objects.filter(teacher=teacher, student=student)
        .prefetch_related(Prefetch(
            "allocations",
            queryset=PaymentAllocation.objects
            .select_related("charge__lesson__group", "charge__lesson__subject")
            .order_by("charge__lesson__date", "charge__lesson__start_time"),
        ))
    )
    # История оплат: пагинация на уровне БД, prefetch выполняется только для текущей страницы
    pay_page = Paginator(payments, PAYMENTS_PER_PAGE).get_page(request.GET.get("pay_page"))
    payment_rows = []
    for payment in pay_page:
        allocations = list(payment.allocations.all())
        used = sum((a.amount for a in allocations), ZERO)
        payment_rows.append({
            "payment": payment,
            "allocations": allocations,
            "rest": payment.amount - used,
        })

    excluded = (
        LessonCharge.objects
        .filter(student=student, lesson__teacher=teacher,
                lesson__deleted_at__isnull=True, is_excluded=True)
        .select_related("lesson__group", "lesson__subject")
        .order_by("-lesson__date")
    )

    history_all = list(reversed(account.paid_completed))
    hist_page = Paginator(history_all, HISTORY_PER_PAGE).get_page(request.GET.get("hist_page"))

    return render(request, "payments/student.html", {
        "student": student,
        "account": account,
        "form": form,
        "payable_rows": payable_rows,
        "upcoming": upcoming_shown,
        "upcoming_hidden": len(upcoming) - len(upcoming_shown),
        "history": hist_page,
        "hist_page": hist_page,
        "history_total": len(history_all),
        "excluded": excluded,
        "payment_rows": payment_rows,
        "pay_page": pay_page,
    })


@require_POST
@teacher_required
def cancel_payment_view(request, payment_id):
    payment = get_object_or_404(Payment, pk=payment_id, teacher=request.teacher)
    student_id = payment.student_id
    services.cancel_payment(payment)
    messages.success(request, "Платёж отменён, расчёты пересчитаны.")
    return redirect("payments:student", student_id=student_id)


@require_POST
@teacher_required
def charge_action_view(request, charge_id):
    charge = _own_charge(request, charge_id)
    try:
        amount = None
        if request.POST.get("action") == "set_amount":
            amount = parse_money(request.POST.get("amount", ""))
        note = services.apply_charge_action(charge, request.POST.get("action"), amount)
    except forms.ValidationError as error:
        messages.error(request, error.messages[0])
    except services.PaymentError as error:
        messages.error(request, str(error))
    else:
        if note:
            messages.warning(request, note)
        else:
            messages.success(request, "Сохранено.")
    return _redirect_back(
        request, reverse("payments:student", args=[charge.student_id])
    )


# ---------------------------------------------------------------------------
# Оплаты группы в разрезе учеников
# ---------------------------------------------------------------------------

def _parse_month(value):
    try:
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    except (ValueError, AttributeError):
        return timezone.localdate().replace(day=1)


@require_GET
@teacher_required
def group_payments_view(request, group_id):
    teacher = request.teacher
    group = get_object_or_404(StudentGroup, pk=group_id, teacher=teacher)

    month_start = _parse_month(request.GET.get("month"))
    month_end = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])

    lessons = list(
        Lesson.objects.filter(teacher=teacher, group=group, date__range=[month_start, month_end])
        .exclude(status=Lesson.Status.CANCELED)
        .order_by("date", "start_time")
    )

    group_charges = list(
        LessonCharge.objects.filter(
            lesson__teacher=teacher, lesson__group=group, lesson__deleted_at__isnull=True
        ).select_related("lesson", "student__user")
    )
    by_cell = {(c.student_id, c.lesson_id): c for c in group_charges}

    student_ids = set(group.students.values_list("id", flat=True))
    student_ids |= {c.student_id for c in group_charges}
    students = services.teacher_students(teacher).filter(id__in=student_ids)
    accounts = services.build_accounts(teacher, students)
    member_ids = set(group.students.values_list("id", flat=True))

    rows = []
    for account in sorted(accounts.values(), key=lambda a: a.name.lower()):
        sid = account.student.id
        cells = [by_cell.get((sid, lesson.id)) for lesson in lessons]
        month_charges = [c for c in cells if c and c.is_billable]
        group_debts = [c for c in account.debts if c.lesson.group_id == group.id]

        # Бывшего участника показываем, только если по нему есть что показать
        if sid not in member_ids and not group_debts and not any(cells):
            continue

        rows.append({
            "account": account,
            "is_member": sid in member_ids,
            "cells": cells,
            "month_amount": sum((c.amount for c in month_charges), ZERO),
            "month_paid": sum((c.paid_amount for c in month_charges), ZERO),
            "group_debts": group_debts,
            "group_debt": sum((c.due for c in group_debts), ZERO),
        })

    columns = []
    for index, lesson in enumerate(lessons):
        billable = [r["cells"][index] for r in rows
                    if r["cells"][index] and r["cells"][index].is_billable]
        columns.append({
            "lesson": lesson,
            "paid_count": sum(1 for c in billable if c.due == 0),
            "total_count": len(billable),
            "paid_sum": sum((c.paid_amount for c in billable), ZERO),
            "amount_sum": sum((c.amount for c in billable), ZERO),
        })

    prev_month = (month_start - timedelta(days=1)).replace(day=1)
    next_month = month_end + timedelta(days=1)

    return render(request, "payments/group.html", {
        "group": group,
        "rows": rows,
        "columns": columns,
        "month_title": f"{MONTH_NAMES[month_start.month - 1]} {month_start.year}",
        "month_value": month_start.strftime("%Y-%m"),
        "prev_month": prev_month.strftime("%Y-%m"),
        "next_month": next_month.strftime("%Y-%m"),
        "total_debt": sum((r["group_debt"] for r in rows), ZERO),
        "month_amount": sum((r["month_amount"] for r in rows), ZERO),
        "month_paid": sum((r["month_paid"] for r in rows), ZERO),
    })


# ---------------------------------------------------------------------------
# API для календаря
# ---------------------------------------------------------------------------

@require_GET
@teacher_required
def lesson_payments_api(request, lesson_id):
    lesson = get_object_or_404(Lesson, pk=lesson_id, teacher=request.teacher)
    return JsonResponse({"success": True, **services.lesson_payload(lesson)})


@require_POST
@teacher_required
def charge_action_api(request, charge_id):
    charge = _own_charge(request, charge_id)
    try:
        data = json.loads(request.body)
        action = data.get("action")
        amount = parse_money(data.get("amount", "")) if action == "set_amount" else None
        note = services.apply_charge_action(charge, action, amount)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({"success": False, "message": "Некорректный запрос"}, status=400)
    except forms.ValidationError as error:
        return JsonResponse({"success": False, "message": error.messages[0]}, status=400)
    except services.PaymentError as error:
        return JsonResponse({"success": False, "message": str(error)}, status=400)

    return JsonResponse({
        "success": True,
        "note": note,
        **services.lesson_payload(charge.lesson),
    })
