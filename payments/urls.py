from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("", views.overview_view, name="overview"),
    path("student/<int:student_id>/", views.student_account_view, name="student"),
    path("group/<int:group_id>/", views.group_payments_view, name="group"),
    path("<int:payment_id>/cancel/", views.cancel_payment_view, name="cancel"),
    path("charge/<int:charge_id>/", views.charge_action_view, name="charge_action"),

    # API для календаря
    path("api/lesson/<int:lesson_id>/", views.lesson_payments_api, name="api_lesson"),
    path("api/charge/<int:charge_id>/", views.charge_action_api, name="api_charge"),
]
