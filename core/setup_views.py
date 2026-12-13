"""First-run setup wizard: factory -> starter pack -> first admin (+ authenticator) -> CEO -> finish.

Shown only while the database has no admin. The state between steps lives in the Django
session; the TOTP secret and the PIN hash are encrypted there. Nothing is written to the
business tables until the last step, which runs in one transaction.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render

from core.configio import available_packs, plan_config, read_pack
from core.crypto import decrypt, encrypt
from core.files import FileRejectedError, store_upload
from core.permissions import public
from core.rls import system_context
from core.setup import SetupData, ceo_candidates, finish_setup, setup_needed
from identity.mfa import check_totp, new_totp_secret, qr_svg
from identity.models import Person
from identity.pins import PinError, hash_new_pin
from identity.sessions import start_session

STEPS = [
    ("factory", "کارخانه"),
    ("pack", "داده اولیه"),
    ("admin", "ادمین"),
    ("mfa", "مرحله دوم"),
    ("ceo", "مدیرعامل"),
]
KEY = "kh_setup"


class FactoryForm(forms.Form):
    factory_name = forms.CharField(label="نام کارخانه", max_length=200)
    logo = forms.FileField(label="لوگو (اختیاری)", required=False, help_text="PNG یا JPG، حداکثر ۲ مگابایت")


class PackForm(forms.Form):
    pack = forms.ChoiceField(label="داده اولیه", widget=forms.RadioSelect)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["pack"].choices = available_packs()  # type: ignore[attr-defined]


class AdminForm(forms.Form):
    employee_code = forms.CharField(label="کد پرسنلی", max_length=40)
    first_name = forms.CharField(label="نام", max_length=100)
    last_name = forms.CharField(label="نام خانوادگی", max_length=100)
    phone = forms.CharField(label="شماره موبایل", max_length=20)
    pin = forms.CharField(
        label="رمز عبور",
        widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}),
    )
    pin2 = forms.CharField(
        label="تکرار رمز عبور",
        widget=forms.PasswordInput(attrs={"dir": "ltr", "autocomplete": "new-password"}),
    )

    def clean_employee_code(self) -> str:
        code = str(self.cleaned_data["employee_code"]).strip()
        with system_context():
            if Person.objects.filter(employee_code=code).exists():
                raise forms.ValidationError("این کد پرسنلی قبلاً ثبت شده است.")
        return code

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        # Errors go under the password fields themselves, next to the live meter.
        try:
            data["pin_hash"] = hash_new_pin(data.get("pin", ""))
        except PinError as exc:
            self.add_error("pin", str(exc))
            return data
        if data.get("pin") != data.get("pin2"):
            self.add_error("pin2", "رمز و تکرار آن یکی نیستند.")
        return data


class CodeForm(forms.Form):
    code = forms.CharField(
        label="کد ۶ رقمی برنامه Authenticator",
        max_length=10,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}),
    )


class CeoForm(forms.Form):
    ceo_title = forms.CharField(label="عنوان پست مدیرعامل", max_length=200, initial="مدیرعامل")


def _state(request: HttpRequest) -> dict[str, Any]:
    return dict(request.session.get(KEY, {}))


def _save(request: HttpRequest, **values: Any) -> None:
    state = _state(request)
    state.update(values)
    request.session[KEY] = state


def _render(request: HttpRequest, step: str, form: forms.Form, **extra: Any) -> HttpResponse:
    keys = [key for key, _ in STEPS]
    current = keys.index(step) if step in keys else 0
    steps = [(key, label, i < current) for i, (key, label) in enumerate(STEPS)]
    context = {"steps": steps, "step": step, "form": form, **extra}
    return render(request, "setup/wizard.html", context)


@public
def wizard(request: HttpRequest) -> HttpResponse:
    if not setup_needed():
        return redirect("home")
    state = _state(request)
    step = request.GET.get("step") or state.get("step", "factory")
    if step not in dict(STEPS):
        step = "factory"

    form: forms.Form
    if step == "factory":
        form = FactoryForm(
            request.POST or None,
            request.FILES or None,
            initial={"factory_name": state.get("factory_name", "")},
        )
        if request.method == "POST" and form.is_valid():
            logo_id = state.get("logo_file_id")
            upload = form.cleaned_data.get("logo")
            if upload:
                try:
                    with system_context():
                        logo_id = store_upload(
                            owner=None,
                            data=upload.read(),
                            kind="logo",
                            purpose="logo",
                            original_name=upload.name,
                        ).pk
                except FileRejectedError as exc:
                    form.add_error("logo", str(exc))
                    return _render(request, step, form)
            _save(
                request,
                factory_name=form.cleaned_data["factory_name"].strip(),
                logo_file_id=logo_id,
                step="pack",
            )
            return redirect("setup")
        return _render(request, step, form)

    if step == "pack":
        form = PackForm(request.POST or None, initial={"pack": state.get("pack", "empty")})
        previews = {}
        with system_context():
            for name, _title in available_packs():
                previews[name] = plan_config(read_pack(name)).summary()
        if request.method == "POST" and form.is_valid():
            _save(request, pack=form.cleaned_data["pack"], step="admin")
            return redirect("setup")
        return _render(request, step, form, previews=previews)

    if step == "admin":
        form = AdminForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            d = form.cleaned_data
            secret = new_totp_secret()
            _save(
                request,
                employee_code=d["employee_code"],
                first_name=d["first_name"].strip(),
                last_name=d["last_name"].strip(),
                phone=d["phone"].strip(),
                pin_hash_enc=encrypt(d["pin_hash"]).decode("ascii"),
                totp_enc=encrypt(secret).decode("ascii"),
                step="mfa",
            )
            return redirect("setup")
        return _render(request, step, form)

    if step == "mfa":
        totp_secret = decrypt(state["totp_enc"].encode("ascii")) if state.get("totp_enc") else None
        if not totp_secret:
            return redirect(f"{request.path}?step=admin")
        form = CodeForm(request.POST or None)
        uri = f"otpauth://totp/Karghahyar:{state['employee_code']}?secret={totp_secret}&issuer=Karghahyar"
        if request.method == "POST" and form.is_valid():
            if check_totp(totp_secret, form.cleaned_data["code"]):
                _save(request, mfa_ok=True, step="ceo")
                return redirect("setup")
            form.add_error("code", "کد درست نیست؛ کد تازه برنامه را وارد کنید.")
        return _render(request, step, form, qr=qr_svg(uri), secret=totp_secret)

    # step == "ceo"
    if not state.get("mfa_ok"):
        return redirect(f"{request.path}?step=mfa")
    candidates = ceo_candidates(state.get("pack", "empty"))
    form = CeoForm(
        request.POST or None, initial={"ceo_title": candidates[0]["title"] if candidates else "مدیرعامل"}
    )
    if request.method == "POST" and form.is_valid():
        data = SetupData(
            factory_name=state["factory_name"],
            logo_file_id=state.get("logo_file_id"),
            pack=state["pack"],
            employee_code=state["employee_code"],
            first_name=state["first_name"],
            last_name=state["last_name"],
            phone=state["phone"],
            pin_hash=decrypt(state["pin_hash_enc"].encode("ascii")) or "",
            totp_secret=decrypt(state["totp_enc"].encode("ascii")) or "",
            ceo_title=form.cleaned_data["ceo_title"].strip(),
            use_pack_ceo=bool(candidates),
        )
        admin, codes = finish_setup(data)
        request.session.pop(KEY, None)
        start_session(request, admin)
        return render(request, "setup/done.html", {"codes": codes, "factory_name": data.factory_name})
    return _render(request, "ceo", form, candidates=candidates)
