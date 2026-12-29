"""
Распределение оплат по занятиям.

Модуль намеренно не зависит от Django: это чистая функция, которую легко проверить тестами.

Правила:
1. Платёж, в котором учитель выбрал конкретные занятия (или нажал «Оплачено» в календаре),
   сначала закрывает именно эти занятия.
2. Всё остальное (в том числе сдача от пункта 1) идёт по очереди:
   сначала проведённые занятия от самых старых (долги), затем назначенные (предоплата).
3. Платежи расходуются в порядке даты оплаты.
4. То, что не на что распределить, остаётся свободным авансом.
"""
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ChargeItem:
    """Сколько ученик должен за одно занятие."""
    id: int
    amount: Decimal
    is_completed: bool
    date: date
    start_time: time

    @property
    def priority(self):
        return (0 if self.is_completed else 1, self.date, self.start_time, self.id)


@dataclass(frozen=True)
class PaymentItem:
    """Поступившие деньги."""
    id: int
    amount: Decimal
    paid_on: date
    target_ids: frozenset = frozenset()


def distribute(charges, payments):
    """
    Возвращает словарь {(payment_id, charge_id): сумма}.
    В charges передаются только занятия, подлежащие оплате (не отменённые и не освобождённые).
    """
    ordered_charges = sorted(charges, key=lambda c: c.priority)
    ordered_payments = sorted(payments, key=lambda p: (p.paid_on, p.id))

    due = {c.id: max(c.amount, ZERO) for c in ordered_charges}
    left = {p.id: max(p.amount, ZERO) for p in ordered_payments}
    result = {}

    def put(payment_id, charge_id):
        share = min(left[payment_id], due[charge_id])
        if share <= ZERO:
            return
        left[payment_id] -= share
        due[charge_id] -= share
        key = (payment_id, charge_id)
        result[key] = result.get(key, ZERO) + share

    # Проход 1: адресные платежи
    for payment in ordered_payments:
        if not payment.target_ids:
            continue
        for charge in ordered_charges:
            if charge.id in payment.target_ids:
                put(payment.id, charge.id)

    # Проход 2: остатки всех платежей по общей очереди
    for payment in ordered_payments:
        for charge in ordered_charges:
            if left[payment.id] <= ZERO:
                break
            put(payment.id, charge.id)

    return result
