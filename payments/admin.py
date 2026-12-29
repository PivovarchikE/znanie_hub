from django.contrib import admin

from . import services
from .models import LessonCharge, Payment, PaymentAllocation


class PaymentAllocationInline(admin.TabularInline):
    model = PaymentAllocation
    extra = 0
    can_delete = False
    readonly_fields = ("charge", "amount")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("paid_on", "teacher", "student", "amount", "method", "source")
    list_filter = ("method", "source", "paid_on")
    search_fields = ("student__user__last_name", "student__user__username", "comment")
    inlines = [PaymentAllocationInline]
    exclude = ("deleted_at", "targets")

    def get_readonly_fields(self, request, obj=None):
        # Плательщика у существующей оплаты не меняем: отмените и внесите заново
        return ("teacher", "student", "source") if obj else ()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        services.recalculate_account(form.instance.teacher_id, form.instance.student_id)

    def delete_model(self, request, obj):
        services.cancel_payment(obj)

    def delete_queryset(self, request, queryset):
        for payment in queryset:
            services.cancel_payment(payment)


@admin.register(LessonCharge)
class LessonChargeAdmin(admin.ModelAdmin):
    list_display = ("lesson", "student", "amount", "paid_amount", "is_excluded")
    search_fields = ("student__user__last_name", "student__user__username")
    readonly_fields = ("lesson", "student", "group", "amount", "paid_amount",
                       "is_custom_amount", "is_excluded")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
