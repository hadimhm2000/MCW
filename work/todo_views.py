"""«کارهای من» page: the person's own private to-do list (add, done/undo, remove)."""

from __future__ import annotations

import uuid

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from core.permissions import require_login
from identity.models import Person
from work import todos


@require_login
def todo_list(request: HttpRequest) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    if request.method == "POST":
        try:
            todos.add(person, request.POST.get("text", ""), _uuid(request.POST.get("client_uuid", "")))
        except todos.TodoError as exc:
            messages.error(request, str(exc))
        return redirect("todo_list")
    open_items, done = todos.mine(person)
    return render(
        request,
        "work/todo.html",
        {"open_items": open_items, "done": done, "max_text": todos.MAX_TEXT, "nav": "tasks"},
    )


@require_login
@require_POST
def todo_act(request: HttpRequest, item_id: int, action: str) -> HttpResponse:
    person: Person = request.person  # type: ignore[attr-defined]
    try:
        if action == "toggle":
            todos.toggle(person, item_id)
        elif action == "remove":
            todos.remove(person, item_id)
        else:
            raise todos.TodoError(todos.NOT_FOUND)
    except todos.TodoError as exc:
        messages.error(request, str(exc))
    return redirect("todo_list")


def _uuid(raw: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None
