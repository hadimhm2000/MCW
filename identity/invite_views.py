"""Invite links and QR (section 4.4): my links, create, revoke, use, account activation."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.activity import log_event
from core.permissions import public, require_login
from core.rls import system_context
from identity import invites, mfa
from identity.auth_views import _send_code, register_kiosk_cookie
from identity.models import Credential, InviteLink, InvitePurpose, Person
from identity.pins import PinError, hash_pin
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
    if link is not None and link.purpose == InvitePurpose.ACTIVATE_ACCOUNT and person is None:
        return _activate(request, token, link)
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
    """First login of a person from HR: personnel code -> SMS code to the phone on record -> new PIN.
    The link is used up only when everything succeeds; it never creates an account."""
    ctx: dict[str, Any] = {"usable": invites.is_usable(link), "step": "code"}
    state = request.session.get(ACTIVATE_KEY) or {}
    if not ctx["usable"]:
        return render(request, "invites/activate.html", ctx)
    with system_context():
        target = Person.objects.filter(pk=int(link.target_id), status="active").first()
    if target is None:
        ctx["usable"] = False
        return render(request, "invites/activate.html", ctx)
    if request.method == "POST":
        with system_context(), transaction.atomic():
            action = request.POST.get("action")
            if action == "code":
                if request.POST.get("employee_code", "").strip() != target.employee_code:
                    ctx["error"] = "کد پرسنلی با این لینک یکی نیست."
                else:
                    _send_code(target, "activate")
                    request.session[ACTIVATE_KEY] = {"link": link.pk, "at": timezone.now().timestamp()}
                    ctx["step"] = "pin"
            elif action == "pin" and state.get("link") == link.pk:
                ctx["step"] = "pin"
                pin, pin2 = request.POST.get("pin", ""), request.POST.get("pin2", "")
                if pin != pin2:
                    ctx["error"] = "رمز و تکرار آن یکی نیستند."
                elif not mfa.check_sms_challenge(target, request.POST.get("code", ""), kind="activate"):
                    ctx["error"] = "کد پیامکی درست نیست یا منقضی شده است."
                else:
                    try:
                        pin_hash = hash_pin(pin)
                    except PinError as exc:
                        ctx["error"] = str(exc)
                    else:
                        try:
                            invites.use_invite(token, target)
                        except invites.InviteError as exc:
                            ctx["error"] = str(exc)
                            return render(request, "invites/activate.html", ctx)
                        Credential.objects.update_or_create(
                            person=target,
                            defaults={
                                "pin_hash": pin_hash,
                                "pin_changed_at": timezone.now(),
                                "failed_count": 0,
                                "locked_until": None,
                            },
                        )
                        log_event("account.activated", actor=target, obj=target)
                        start_session(request, target)
                        request.session.pop(ACTIVATE_KEY, None)
                        messages.success(request, "حساب شما فعال شد.")
                        return HttpResponseRedirect("/")
    elif state.get("link") == link.pk:
        ctx["step"] = "pin"
    return render(request, "invites/activate.html", ctx)
