"""Resolve the logged-in person from the session cookie and set the RLS context.

Full session handling (idle timeout, kiosk, device trust) lives in identity.sessions.
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

from core.rls import set_person

# Anonymous visits to these pages go to the first-run wizard until an admin exists.
SETUP_GATED_PATHS = frozenset({"/", "/login/"})


class PersonSessionMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from identity.sessions import resolve_request_person

        person, login_session = resolve_request_person(request)
        request.person = person  # type: ignore[attr-defined]
        request.login_session = login_session  # type: ignore[attr-defined]
        if person is not None:
            set_person(person.pk)
        elif request.method == "GET" and request.path in SETUP_GATED_PATHS:
            from core.setup import setup_needed

            if setup_needed():
                return HttpResponseRedirect("/setup/")
        response = self.get_response(request)
        from identity.sessions import after_response

        after_response(request, response)
        return response
