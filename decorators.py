from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect
from django.http import HttpResponseBadRequest, JsonResponse


def ajax_required(f):
    """
    Проверяет, является ли запрос AJAX-запросом.
    Если нет — возвращает ошибку 400 (Bad Request).
    """

    def wrap(request, *args, **kwargs):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return f(request, *args, **kwargs)
        return HttpResponseBadRequest("Этот URL доступен только через AJAX.")

    wrap.__doc__ = f.__doc__
    wrap.__name__ = f.__name__
    return wrap


def get_teacher_profile(user):
    """TeacherProfile пользователя или None. Никогда не бросает исключений.

    Проверяет и роль, и наличие профиля: hasattr(user, 'teacher_profile')
    сам по себе пропускает пользователя с любой ролью, если профиль
    однажды создали, а request.user.role.slug падает при role=None.
    """
    if not user.is_authenticated:
        return None

    role = getattr(user, 'role', None)
    if role is None or role.slug != 'teacher':
        return None

    # Обратный OneToOne: если профиля нет, Django бросает RelatedObjectDoesNotExist,
    # а он наследуется от AttributeError — поэтому getattr с дефолтом безопасен.
    return getattr(user, 'teacher_profile', None)


def get_student_profile(user):
    if not user.is_authenticated:
        return None
    role = getattr(user, 'role', None)
    if role is None or role.slug != 'student':
        return None
    return getattr(user, 'student_profile', None)


def teacher_required(view_func=None, *, on_missing='redirect'):
    """Пускает только учителя. Профиль кладёт в request.teacher_profile."""
    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            teacher = get_teacher_profile(request.user)
            if teacher is None:
                if on_missing == 'forbidden':
                    return JsonResponse({'error': 'Доступ запрещён'}, status=403)
                messages.error(request, "Доступ разрешён только преподавателям.")
                return redirect('index')
            request.teacher_profile = teacher
            return func(request, *args, **kwargs)
        return wrapper

    if view_func is not None:
        return decorator(view_func)
    return decorator