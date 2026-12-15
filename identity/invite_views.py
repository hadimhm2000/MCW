"""Invite links and QR (section 4.4): my links, create, revoke, use, account activation."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render

from core.activity import log_event
from core.config import get_int
from core.permissions import public, require_login, require_permission
from core.rls import system_context
from identity import activation, invites, mfa
from identity.auth_views import _send_code, register_kiosk_cookie
from identity.models import InviteLink, InvitePurpose, Person
from identity.sessions import start_session

ACTIVATE_KEY = "kh_activate"


def _link_url(request: HttpRequest, token: str) -> str:
    return request.build_absolute_uri(f"/i/{token}/")


@require_login
def my_invites(request: HttpRequest) -> HttpResponse:
    actor: Person = request.person  # type: ignore[attr-defined]
    created: dict[str, Any] | None = None
    if request.method == "POST":
        purpose = request.POST.get("purpose", "")
        target_type, target_id = (
            request.POST.get("target_type", ""),
            request.POST.get("target_id", "").strip(),
        )
        if purpose == InvitePurpose.ADD_COLLEAGUE:
            target_type, target_id = "person", str(actor.pk)
        elif purpose == InvitePurpose.ACTIVATE_ACCOUNT:
            with system_context():
                target = Person.objects.filter(employee_code=target_id, status="active").first()
            target_type, target_id = "person", str(target.pk) if target else ""
        elif purpose == InvitePurpose.REGISTER_KIOSK:
            target_type, target_id = "kiosk", target_id or "kiosk"
        try:
            result = invites.create_invite(
                actor=actor, purpose=purpose, target_type=target_type, target_id=target_id
            )
        except invites.InviteError as exc:
            messages.error(request, str(exc))
            return redirect("my_invites")
        url = _link_url(request, result.token)
        created = {"link": result.link, "url": url, "qr": mfa.qr_svg(url)}
    purposes = [(value, label) for value, label in InvitePurpose.choices if invites.may_create(actor, value)]
    return render(
        request,
        "invites/list.html",
        {"links": invites.active_links(actor), "created": created, "purposes": purposes, "nav": "me"},
    )


@require_login
def revoke_invite(request: HttpRequest, link_id: int) -> HttpResponse:
    if request.method == "POST":
        link = get_object_or_404(InviteLink, pk=link_id)
        try:
            invites.revoke(actor=request.person, link=link)  # type: ignore[attr-defined]
            messages.success(request, "لینک ابطال شد.")
        except invites.InviteError as exc:
            messages.error(request, str(exc))
    return redirect("my_invites")


@public
def use_invite(request: HttpRequest, token: str) -> HttpResponse:
    person = getattr(request, "person", None)
    with system_context():
        link = invites.find(token)
    if link is not None and link.purpose == InvitePurpose.ACTIVATE_ACCOUNT:
        if person is None:
            return _activate(request, token, link)
        if str(person.pk) != link.target_id:
            # someone else is signed in on this browser (often the admin testing the link):
            # offer to sign out and continue, without touching the link
            return render(
                request,
                "invites/activate.html",
                {"usable": invites.is_usable(link), "signed_in": person.full_name, "next": f"/i/{token}/"},
            )
    if person is None:
        return HttpResponseRedirect(f"/login/?next=/i/{token}/")
    if request.method != "POST":
        return render(
            request, "invites/use.html", {"link": link, "usable": bool(link and invites.is_usable(link))}
        )
    try:
        link, req = invites.use_invite(token, person)
    except invites.InviteError as exc:
        return render(request, "invites/use.html", {"error": str(exc)})
    response = render(
        request, "invites/use.html", {"done": True, "link": link, "request_created": req is not None}
    )
    if link.purpose == InvitePurpose.REGISTER_KIOSK:
        register_kiosk_cookie(response, link.pk)
        log_event("kiosk.registered", actor=person, obj=link)
    return response


def _activate(request: HttpRequest, token: str, link: InviteLink) -> HttpResponse:
    """First entry of an imported person: personnel code + own mobile number + new PIN, then (only when
    `account.activation_sms` is on) the code sent to that number. The link is used up only on success
    and never creates an account."""
    ctx: dict[str, Any] = {
        "usable": invites.is_usable(link),
        "step": "form",
        "sms": activation.sms_check_on(),
    }
    state = request.session.get(ACTIVATE_KEY) or {}
    if not ctx["usable"]:
        return render(request, "invites/activate.html", ctx)
    with system_context():
        target = Person.objects.filter(pk=int(link.target_id), status="active").first()
    if target is None:
        ctx["usable"] = False
        return render(request, "invites/activate.html", ctx)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            with system_context(), transaction.atomic():
                if action == "form":
                    phone, pin_hash = activation.check_form(
                        target,
                        request.POST.get("employee_code", ""),
                        request.POST.get("phone", ""),
                        request.POST.get("pin", ""),
                        request.POST.get("pin2", ""),
                    )
                    if not ctx["sms"]:
                        activation.finish(token=token, target=target, phone=phone, pin_hash=pin_hash)
                        return _activated(request, target)
                    _send_code(target, "activate", phone=phone)
                    request.session[ACTIVATE_KEY] = {"link": link.pk, "phone": phone, "pin_hash": pin_hash}
                    ctx["step"] = "sms"
                elif action == "sms" and state.get("link") == link.pk:
                    ctx["step"] = "sms"
                    # a wrong code must stay counted, so it is not raised inside the transaction
                    if not mfa.check_sms_challenge(target, request.POST.get("code", ""), kind="activate"):
                        ctx["error"] = "کد پیامکی درست نیست یا منقضی شده است."
                    else:
                        activation.finish(
                            token=token, target=target, phone=state["phone"], pin_hash=state["pin_hash"]
                        )
                        return _activated(request, target)
        except ValueError as exc:  # ActivationError, PinError
            ctx["error"] = str(exc)
    elif state.get("link") == link.pk and ctx["sms"]:
        ctx["step"] = "sms"
    return render(request, "invites/activate.html", ctx)


def _activated(request: HttpRequest, target: Person) -> HttpResponse:
    start_session(request, target)
    request.session.pop(ACTIVATE_KEY, None)
    messages.success(request, "حساب شما فعال شد.")
    return HttpResponseRedirect("/")


@require_permission("people.manage")
def activation_links(request: HttpRequest) -> HttpResponse:
    """People without a PIN; one click makes a single-use link for each and downloads them as Excel."""
    actor: Person = request.person  # type: ignore[attr-defined]
    with system_context():
        people = list(activation.people_without_pin())
        if request.method == "POST" and people:
            issued = activation.issue_links(actor=actor, people=people)
            data = activation.links_xlsx(issued, request.build_absolute_uri("/").rstrip("/"))
            response = HttpResponse(
                data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            response["Content-Disposition"] = 'attachment; filename="activation-links.xlsx"'
            return response
    return render(
        request,
        "invites/activation_links.html",
        {"people": people, "hours": min(24, get_int("invite.ttl_hours")), "nav": "home"},
    )
