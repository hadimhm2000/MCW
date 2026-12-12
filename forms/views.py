"""«ثبت درخواست» page: search, tabs, recent and favourite forms (map 11.1)."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from core.permissions import require_permission
from forms import library
from forms.models import Form
from identity.models import Person
from work.views import header_context

TABS = (("popular", "پراستفاده"), ("unit", "واحد من"), ("all", "همه"))


def _person(request: HttpRequest) -> Person:
    return request.person  # type: ignore[attr-defined, no-any-return]


@require_permission("form.fill")
@require_GET
def submit_request(request: HttpRequest) -> HttpResponse:
    person = _person(request)
    query = request.GET.get("q", "").strip()
    tab = request.GET.get("tab", "popular")
    if query:
        rows = list(library.search(person, query))
    elif tab == "unit":
        rows = library.of_my_unit(person)
    elif tab == "all":
        rows = list(library.visible_forms(person).order_by("category__sort_order", "title"))
    else:
        tab, rows = "popular", library.popular(person)
    ctx = {
        "q": query,
        "tab": tab,
        "tabs": TABS,
        "rows": rows,
        "groups": library.grouped(rows) if tab == "all" and not query else None,
        "recent": library.recent(person),
        "favorites": library.favorites(person),
        "favorite_ids": {f.pk for f in library.favorites(person)},
        "nav": "tasks",
        **header_context(person),
    }
    if request.headers.get("HX-Request"):
        return render(request, "forms/_results.html", ctx)
    return render(request, "forms/submit_request.html", ctx)


def _visible_form(person: Person, form_id: int) -> Form | None:
    return library.visible_forms(person).filter(pk=form_id).first()


@require_permission("form.fill")
@require_GET
def form_start(request: HttpRequest, form_id: int) -> HttpResponse:
    person = _person(request)
    form = _visible_form(person, form_id)
    if form is None:  # outside the person's visibility: same answer as "missing"
        return render(request, "chat/not_found.html", {"nav": "tasks"}, status=404)
    return render(
        request,
        "forms/form_start.html",
        {
            "form": form,
            "is_favorite": form in library.favorites(person),
            "nav": "tasks",
            **header_context(person),
        },
    )


@require_permission("form.fill")
@require_POST
def form_favorite(request: HttpRequest, form_id: int) -> HttpResponse:
    person = _person(request)
    form = _visible_form(person, form_id)
    if form is not None:
        library.toggle_favorite(person, form)
    nxt = request.POST.get("next", "")
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/forms/")
