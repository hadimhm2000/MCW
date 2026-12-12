"""View-level permission declarations. Every view must declare one (default deny).

- `@require_permission("code")`: the logged-in person must hold the permission;
- `@require_login`: any logged-in person (own profile, own security settings, ...);
- `@public`: no login (only login pages, invite landing, health, PWA files).

A test walks every URL pattern and fails if a view declares none of these.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any, TypeVar

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

from org.access import can

if TYPE_CHECKING:
    from rest_framework.views import APIView

SAFE_DENY_MESSAGE = "شما به این بخش دسترسی ندارید."

F = TypeVar("F", bound=Callable[..., Any])


def _person(request: HttpRequest | Request) -> Any:
    return getattr(request, "person", None)


def _deny_or_login(request: HttpRequest) -> HttpResponse:
    if _person(request) is None and request.method == "GET" and not request.headers.get("HX-Request"):
        return redirect_to_login(request.get_full_path(), login_url="/login/")
    raise PermissionDenied(SAFE_DENY_MESSAGE)


def require_permission(code: str) -> Callable[[F], F]:
    def decorator(view: F) -> F:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
            if not can(_person(request), code):
                return _deny_or_login(request)
            return view(request, *args, **kwargs)

        wrapper.required_permission = code  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorator


def require_any_permission(*codes: str) -> Callable[[F], F]:
    def decorator(view: F) -> F:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
            person = _person(request)
            if not any(can(person, c) for c in codes):
                return _deny_or_login(request)
            return view(request, *args, **kwargs)

        wrapper.required_permission = codes  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorator


def require_login[F: Callable[..., Any]](view: F) -> F:
    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        person = _person(request)
        if person is None or not person.is_active:
            return _deny_or_login(request)
        return view(request, *args, **kwargs)

    wrapper.access_login = True  # type: ignore[attr-defined]
    return wrapper  # type: ignore[return-value]


def public[F: Callable[..., Any]](view: F) -> F:
    """Explicit marker: this view is reachable without login. Use sparingly."""
    view.access_public = True  # type: ignore[attr-defined]
    return view


class HasPermission(BasePermission):
    """DRF permission class: the view sets `required_permission = "code"`. Missing = deny."""

    message = SAFE_DENY_MESSAGE

    def has_permission(self, request: Request, view: APIView) -> bool:
        code = getattr(view, "required_permission", None)
        if not code:
            return False
        return can(_person(request), code)


class PermissionRequiredMixin:
    """Class-based view mixin: set `required_permission`. Missing declaration = deny."""

    required_permission: str = ""

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        if not self.required_permission or not can(_person(request), self.required_permission):
            return _deny_or_login(request)
        return super().dispatch(request, *args, **kwargs)  # type: ignore[misc]


def view_declares_access(view: Any) -> bool:
    """Used by the URL-walk test: does this view (function, CBV or DRF view) declare access?"""
    target = getattr(view, "view_class", None) or getattr(view, "cls", None) or view
    for obj in (view, target):
        if getattr(obj, "access_public", False) or getattr(obj, "access_login", False):
            return True
        if getattr(obj, "required_permission", None):
            return True
    return False
