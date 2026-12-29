"""Тесты правил распределения денег. База данных и настройки Django не нужны."""
from datetime import date, time
from decimal import Decimal

from payments.allocation import ChargeItem, PaymentItem, distribute


def D(value):
    return Decimal(str(value))


def charge(cid, day, amount=45, completed=True):
    return ChargeItem(cid, D(amount), completed, date(2026, 11, day), time(12, 0))


def pay(pid, amount, day=1, targets=()):
    return PaymentItem(pid, D(amount), date(2026, 11, day), frozenset(targets))


def per_charge(shares):
    result = {}
    for (_pid, cid), amount in shares.items():
        result[cid] = result.get(cid, D(0)) + amount
    return result


def test_payment_after_each_lesson():
    shares = distribute([charge(1, 2), charge(2, 9)], [pay(1, 45, 2), pay(2, 45, 9)])
    assert shares == {(1, 1): D(45), (2, 2): D(45)}


def test_one_payment_for_several_completed_lessons():
    shares = distribute([charge(1, 2), charge(2, 9), charge(3, 16)], [pay(1, 135, 17)])
    assert per_charge(shares) == {1: D(45), 2: D(45), 3: D(45)}


def test_prepayment_for_several_lessons():
    lessons = [charge(i, i, completed=False) for i in (1, 2, 3, 4)]
    assert per_charge(distribute(lessons, [pay(1, 180)])) == {1: D(45), 2: D(45), 3: D(45), 4: D(45)}


def test_100_for_lessons_of_45_covers_two_and_10_more():
    lessons = [charge(i, i, completed=False) for i in (1, 2, 3)]
    assert per_charge(distribute(lessons, [pay(1, 100)])) == {1: D(45), 2: D(45), 3: D(10)}


def test_extra_money_stays_free_when_no_lessons_left():
    shares = distribute([charge(1, 1), charge(2, 2)], [pay(1, 100)])
    assert sum(shares.values()) == D(90)  # 10 BYN остаются свободным авансом


def test_next_payment_completes_partially_paid_lesson():
    lessons = [charge(i, i) for i in (1, 2, 3)]
    shares = distribute(lessons, [pay(1, 100, 1), pay(2, 35, 5)])
    assert shares[(1, 3)] == D(10)
    assert shares[(2, 3)] == D(35)


def test_debts_are_paid_before_future_lessons():
    scheduled_earlier = charge(1, 1, completed=False)
    completed_later = charge(2, 10)
    assert per_charge(distribute([scheduled_earlier, completed_later], [pay(1, 45)])) == {2: D(45)}


def test_oldest_debt_first_regardless_of_input_order():
    assert per_charge(distribute([charge(2, 9), charge(1, 2)], [pay(1, 50)])) == {1: D(45), 2: D(5)}


def test_targeted_payment_goes_to_chosen_lesson_first():
    lessons = [charge(1, 2), charge(2, 9)]
    assert per_charge(distribute(lessons, [pay(1, 45, targets=[2])])) == {2: D(45)}


def test_targeted_surplus_goes_to_general_queue():
    lessons = [charge(1, 2), charge(2, 9)]
    assert per_charge(distribute(lessons, [pay(1, 60, targets=[2])])) == {1: D(15), 2: D(45)}


def test_targeted_payment_wins_over_earlier_general_one():
    lessons = [charge(1, 2), charge(2, 9)]
    shares = distribute(lessons, [pay(1, 45, 1), pay(2, 45, 5, targets=[1])])
    assert shares == {(2, 1): D(45), (1, 2): D(45)}


def test_money_for_removed_lesson_moves_to_next():
    # Занятие 1 отменили: его нет в списке, а платёж был адресован именно ему
    shares = distribute([charge(2, 9, completed=False)], [pay(1, 45, targets=[1])])
    assert shares == {(1, 2): D(45)}


def test_mark_paid_completes_lesson_partially_covered_by_advance():
    lessons = [charge(i, i, completed=False) for i in (1, 2, 3)]
    advance = pay(1, 100, 1)
    quick = pay(2, 35, 5, targets=[3])  # кнопка «Оплачено» на третьем уроке
    assert per_charge(distribute(lessons, [advance, quick]))[3] == D(45)


def test_kopecks_and_individual_prices():
    lessons = [charge(1, 1, "33.33"), charge(2, 2, "20.00"), charge(3, 3, "45.50")]
    result = per_charge(distribute(lessons, [pay(1, "60.00")]))
    assert result == {1: D("33.33"), 2: D("20.00"), 3: D("6.67")}


def test_never_overpays_and_never_creates_money():
    lessons = [charge(i, i, completed=i % 2 == 0) for i in range(1, 8)]
    payments = [pay(1, "17.25", 3, [5]), pay(2, 200, 1), pay(3, "0.01", 2, [1, 2])]
    shares = distribute(lessons, payments)
    amounts = {c.id: c.amount for c in lessons}
    assert all(total <= amounts[cid] for cid, total in per_charge(shares).items())
    for p in payments:
        assert sum(v for (pid, _), v in shares.items() if pid == p.id) <= p.amount
    assert sum(shares.values()) == min(sum(amounts.values()), sum(p.amount for p in payments))


def test_empty_inputs():
    assert distribute([], [pay(1, 10)]) == {}
    assert distribute([charge(1, 1)], []) == {}
