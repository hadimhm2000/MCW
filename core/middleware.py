"""Request-level transaction with Row-Level Security context.

Every request runs inside one transaction in which `app.person_id` is set with SET LOCAL
semantics, so the database filters rows for the logged-in person. The person is resolved by
`identity.middleware.PersonSessionMiddleware`, which must come right after this middleware.
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from core.rls import rls_context


class RlsTransactionMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    # Paths that must work even when the database is down, and need no data.
    exempt_paths = frozenset({"/health"})

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path in self.exempt_paths:
            return self.get_response(request)
        # Start as "nobody": unauthenticated requests see no protected rows.
        with rls_context(None):
            return self.get_response(request)
