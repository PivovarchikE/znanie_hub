from decimal import Decimal, InvalidOperation

from django import forms
from django.utils import timezone

from .models import LessonCharge, Payment


def parse_money(value):
    """Принимает и «100,50», и «100.50»."""
    try:
        amount = Decimal(str(value).replace(" ", "").replace(",", "."))
    except InvalidOperation:
        raise forms.ValidationError("Введите сумму числом, например 45 или 45,50.") from None
    if not amount.is_finite() or amount.as_tuple().exponent < -2 or abs(amount) >= Decimal("100000000"):
        raise forms.ValidationError("Некорректная сумма (не более двух знаков после запятой).")
    return amount


class PaymentForm(forms.Form):
    amount = forms.CharField(
        label="Сумма, BYN",
        widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal", "placeholder": "0,00"}),
    )
    paid_on = forms.DateField(
        label="Дата оплаты",
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}, format="%Y-%m-%d"),
    )
    method = forms.ChoiceField(
        label="Способ оплаты",
        choices=Payment.Method.choices,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    comment = forms.CharField(
        label="Комментарий",
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Например: перевела мама"}),
    )
    charges = forms.ModelMultipleChoiceField(
        queryset=LessonCharge.objects.none(),
        required=False,
    )

    def __init__(self, *args, teacher, student, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["paid_on"].initial = timezone.localdate()
        self.fields["method"].initial = Payment.Method.CASH
        self.fields["charges"].queryset = (
            LessonCharge.objects
            .filter(student=student, lesson__teacher=teacher, lesson__deleted_at__isnull=True)
            .select_related("lesson")
        )

    def clean_amount(self):
        amount = parse_money(self.cleaned_data["amount"])
        if amount <= 0:
            raise forms.ValidationError("Сумма должна быть больше нуля.")
        return amount

    def clean_paid_on(self):
        paid_on = self.cleaned_data["paid_on"]
        if paid_on > timezone.localdate():
            raise forms.ValidationError("Дата оплаты не может быть в будущем.")
        return paid_on
