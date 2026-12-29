"""Изменение состава группы обновляет начисления будущих (ещё не проведённых) уроков."""
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
from django.utils import timezone

from users.models import StudentGroup


@receiver(m2m_changed, sender=StudentGroup.students.through, dispatch_uid="payments_group_members")
def sync_group_lessons(sender, instance, action, reverse, pk_set, **kwargs):
    # reverse=True: меняли student.student_groups, instance — ученик
    if reverse and action == "pre_clear":
        instance._cleared_group_ids = set(instance.student_groups.values_list("id", flat=True))
        return
    if action not in ("post_add", "post_remove", "post_clear"):
        return

    if not reverse:
        group_ids = {instance.pk}
    elif action == "post_clear":
        group_ids = getattr(instance, "_cleared_group_ids", set())
    else:
        group_ids = set(pk_set or ())

    if not group_ids:
        return

    from schedule.models import Lesson
    from .services import refresh_lessons

    refresh_lessons(
        Lesson.objects.filter(
            group_id__in=group_ids,
            status=Lesson.Status.SCHEDULED,
            date__gte=timezone.localdate(),
        ).select_related("group")
    )
