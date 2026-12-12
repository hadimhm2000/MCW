"""Step 3.10: letters — numbering under a lock, confidentiality, referral, deadline follow-up, secretariat."""

from __future__ import annotations

import io
import random
import threading
from datetime import timedelta
from typing import Any

import pytest
from django.db import connections
from django.utils import timezone

from core import feeds
from core.models import Notification
from core.rls import rls_context
from core.tests.test_rls import as_app
from forms.tests.test_submissions import PIN, ink
from identity.models import Credential
from identity.pins import hash_pin
from letters import services
from letters.models import Letter, LetterCounter, RecipientStatus
from org import services as org_services
from org.models import PermissionTemplate
from shift import escalation
from shift.models import DelayRecord
from work.tests.conftest import world  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def lw(world: dict[str, Any], make_person: Any) -> dict[str, Any]:  # noqa: F811
    w = dict(world)
    tpl = PermissionTemplate.objects.get(code="secretariat")
    pos = org_services.create_position(
        actor=None, unit=w["unit"], title="دبیرخانه", level="staff", template_id=tpl.pk, parent=w["manager"]
    )
    w["sec"] = make_person()
    pos.assignments.create(person=w["sec"])
    for key in ("mgr", "mhead", "sec", "worker"):
        Credential.objects.create(person=w[key], pin_hash=hash_pin(PIN))
    return w


def draft(w: dict[str, Any], to: list[str], cc: list[str] = (), **kw: Any) -> Letter:  # type: ignore[assignment]
    d = services.Draft(
        subject=kw.pop("subject", "تعمیرات خط ۲"),
        body=kw.pop("body", "متن محرمانه نامه"),
        to=[w[k].pk for k in to],
        cc=[w[k].pk for k in cc],
        **kw,
    )
    return services.save_draft(w["mgr"], d)


def sent(w: dict[str, Any], to: list[str], cc: list[str] = (), **kw: Any) -> Letter:  # type: ignore[assignment]
    return services.send(w["mgr"], draft(w, to, cc, **kw), image=ink(), pin=PIN, device="test")


# --- numbering -----------------------------------------------------------------------------------


def test_concurrent_numbering_never_duplicates() -> None:
    year = random.randint(5000, 8999)  # noqa: S311 - a year nobody else uses; committed by the worker threads
    got: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        from django.db import transaction

        try:
            with transaction.atomic():
                n = services.next_number(year)
            with lock:
                got.append(n)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(25)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    def cleanup() -> None:
        LetterCounter.objects.filter(year=year).delete()
        connections.close_all()

    done = threading.Thread(target=cleanup)
    done.start()
    done.join()
    assert not errors
    assert sorted(got) == list(range(1, 26))


def test_sent_letters_get_year_serial_numbers(lw) -> None:
    w = lw
    first, second = sent(w, ["worker"]), sent(w, ["worker2"])
    year = services.jalali_year()
    assert first.number_text == f"{year}/0001" and second.number_text == f"{year}/0002"
    assert (first.year, first.serial) == (year, 1)
    assert draft(w, ["worker"]).number_text == ""  # drafts have no number


# --- sending, seeing, rights ---------------------------------------------------------------------


def test_executive_users_do_not_send_official_letters(lw, login_as) -> None:
    w = lw
    with pytest.raises(services.LetterError, match="ثبت درخواست"):
        services.save_draft(w["worker"], services.Draft("x", "", [w["mgr"].pk], []))
    assert login_as(w["worker"]).get("/letters/new/").status_code in (302, 403)


def test_send_notify_without_content_and_seen_list(lw, login_as) -> None:
    w = lw
    with pytest.raises(Exception, match="خالی"):
        services.send(w["mgr"], draft(w, ["worker"]), image=ink(blank=True), pin=PIN)
    letter = sent(w, ["worker"], ["sup"])
    assert letter.signature is not None and letter.content_hash
    note = Notification.objects.get(person=w["worker"], kind="letter.new")
    assert "تعمیرات" not in note.title and "محرمانه" not in note.title
    assert Notification.objects.filter(person=w["sup"], kind="letter.new").exists()

    page = login_as(w["worker"]).get(f"/letters/{letter.pk}/").content.decode()
    assert "متن محرمانه نامه" in page and "ارجاع به دیگری" in page and "بایگانی" in page
    assert "تأیید و ارسال پاسخ" not in page  # no letter.send: no reply button
    sender_page = login_as(w["mgr"]).get(f"/letters/{letter.pk}/").content.decode()
    assert "چه کسی کی دیده" in sender_page and "دیده شد" in sender_page and "دیده نشده" in sender_page
    assert login_as(w["worker2"]).get(f"/letters/{letter.pk}/").status_code == 404
    with as_app(w["worker2"].pk) as cur:
        cur.execute("SELECT count(*) FROM letters")
        assert cur.fetchone()[0] == 0
    inbox = login_as(w["worker"]).get("/letters/?box=received").content.decode()
    assert "تعمیرات خط" in inbox


def test_confidential_letter_access(lw, admin_person) -> None:
    w = lw
    normal = sent(w, ["worker"])
    secret = sent(w, ["worker"], subject="پرونده پزشکی", confidentiality="secret")
    for person_key, expected in (
        ("sec", {normal.pk}),
        ("worker", {normal.pk, secret.pk}),
        ("worker2", set()),
    ):
        with as_app(w[person_key].pk) as cur:
            cur.execute("SELECT id FROM letters")
            assert {r[0] for r in cur.fetchall()} == expected, person_key
    with as_app(admin_person.pk) as cur:  # the admin manages, it does not read letters
        cur.execute("SELECT count(*) FROM letters")
        assert cur.fetchone()[0] == 0
    # referral brings a new reader in, also for a secret letter (that is the recipient's decision)
    with rls_context(w["worker"].pk):
        services.forward(w["worker"], secret, w["worker2"].pk, "لطفاً پیگیری کنید")
    with as_app(w["worker2"].pk) as cur:
        cur.execute("SELECT id FROM letters")
        assert {r[0] for r in cur.fetchall()} == {secret.pk}
    assert Notification.objects.filter(person=w["worker2"], kind="letter.referred").exists()
    with rls_context(w["worker2"].pk):
        assert [x.pk for x in services.box(w["worker2"], "referred")] == [secret.pk]
    with rls_context(w["sec"].pk):
        found = {x.pk for x in services.search_archive(w["sec"], "پرونده")}
        assert found == set()  # the secretariat archive never shows secret letters
        assert {x.pk for x in services.search_archive(w["sec"], normal.number_text)} == {normal.pk}


def test_reply_archive_and_reply_deadline_escalation(lw) -> None:
    w = lw
    due = (timezone.localtime() + timedelta(days=2)).date()
    import jdatetime

    jdue = jdatetime.date.fromgregorian(date=due).strftime("%Y/%m/%d")
    letter = sent(w, ["mhead"], reply_due=jdue)
    assert letter.reply_due_at is not None
    at = letter.reply_due_at
    escalation.run(now=at - timedelta(minutes=241))
    assert not Notification.objects.filter(person=w["mhead"], kind="followup.reminder").exists()
    escalation.run(now=at - timedelta(minutes=239))
    assert Notification.objects.filter(person=w["mhead"], kind="followup.reminder").exists()
    escalation.run(now=at + timedelta(minutes=61))
    assert Notification.objects.filter(person=w["mgr"], kind="followup.supervisor").exists()
    record = DelayRecord.objects.get(person=w["mhead"], kind="letter_late")
    assert record.actual_at is None

    with rls_context(w["mhead"].pk):
        answer = services.reply(w["mhead"], letter, body="انجام شد", image=ink(), pin=PIN)
    assert answer.parent_id == letter.pk and answer.number_text.endswith("/0002")
    assert Notification.objects.filter(person=w["mgr"], kind="letter.replied").exists()
    escalation.run(now=at + timedelta(minutes=200))
    record.refresh_from_db()
    assert record.actual_at is not None  # the follow-up is closed once the letter is answered
    with rls_context(w["mhead"].pk):
        services.archive(w["mhead"], letter)
        assert letter.pk in {x.pk for x in services.box(w["mhead"], "archived")}
        assert letter.pk not in {x.pk for x in services.box(w["mhead"], "received")}
    row = letter.recipients.get(person=w["mhead"])
    assert row.status == RecipientStatus.ARCHIVED


def test_secretariat_registers_incoming_paper_letter(lw, login_as) -> None:
    w = lw
    with pytest.raises(services.LetterError):
        services.register_incoming(
            w["mgr"],
            external_sender="x",
            external_number="",
            subject="s",
            summary="",
            to=[],
            cc=[],
            scan_file_id=0,
        )
    buf = io.BytesIO()
    from PIL import Image

    Image.new("RGB", (200, 280), "white").save(buf, "PNG")
    upload = io.BytesIO(buf.getvalue())
    upload.name = "scan.png"
    client = login_as(w["sec"])
    response = client.post(
        "/letters/incoming/new/",
        {
            "external_sender": "اداره کار",
            "external_number": "۱۲۳/۴۵",
            "subject": "بازرسی دوره‌ای",
            "to": [w["mgr"].pk],
            "scan": upload,
        },
    )
    letter = Letter.objects.get(subject="بازرسی دوره‌ای")
    assert response.status_code == 302 and letter.kind == "incoming" and letter.number_text
    scan = letter.files.get().file_id
    assert login_as(w["mgr"]).get(f"/files/{scan}/").status_code == 302
    assert login_as(w["worker"]).get(f"/files/{scan}/").status_code == 404


def test_dashboard_letters_card_and_print(lw, admin_person, login_as) -> None:
    w = lw
    letter = sent(w, ["worker"])
    feed = feeds.get("letters", w["worker"])
    assert feed.available and feed.unread == 1 and feed.items[0].url == f"/letters/{letter.pk}/"
    assert "نامه‌های جدید" in login_as(w["worker"]).get("/dashboard/").content.decode()

    from forms import letterheads, printing

    letterheads.save(admin_person, name="سربرگ", fields={"company": "کارخانه نمونه"})
    with rls_context(w["worker"].pk):
        assert not printing.can_print(w["worker"], "letter", letter.pk)
    with rls_context(w["mgr"].pk):
        entry = printing.request_print(w["mgr"], "letter", letter.pk, base_url="https://kh.test/")
        html = printing.render_html(entry, "https://kh.test/v/x/")
    assert "تعمیرات خط" in html and "متن محرمانه نامه" in html and letter.content_hash in html
