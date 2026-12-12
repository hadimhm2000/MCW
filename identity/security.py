"""Second-factor gate for sensitive admin pages (e.g. HR import: "admin only, with 2FA")."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any
from urllib.parse import quote

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect


def second_factor_passed(request: HttpRequest) -> bool:
    session = getattr(request, "login_session", None)
    return session is not None and session.mfa_at is not None


def require_second_factor[F: Callable[..., Any]](view: F) -> F:
    """Use under a permission decorator. Sends the person to /security/verify/ first."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not second_factor_passed(request):
            return HttpResponseRedirect(f"/security/verify/?next={quote(request.get_full_path())}")
        return view(request, *args, **kwargs)  # type: ignore[no-any-return]

    return wrapper  # type: ignore[return-value]
