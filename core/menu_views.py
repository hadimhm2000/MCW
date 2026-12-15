"""«مدیریت سامانه»: one page that groups the admin screens (core.menu.ADMIN_GROUPS)."""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core import menu
from core.permissions import require_login


@require_login
@require_GET
def admin_hub(request: HttpRequest) -> HttpResponse:
    from work.views import header_context

    person = request.person  # type: ignore[attr-defined]
    groups = menu.admin_links(person)
    if not groups:  # each link checks its own permission; nothing to show means no admin rights
        raise Http404
    return render(request, "core/admin_hub.html", {"groups": groups, "nav": "me", **header_context(person)})
