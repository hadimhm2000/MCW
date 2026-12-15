"""Step 3.5: shared multi-person task."""

from __future__ import annotations

import pytest

from chat import services as chat
from chat.models import Channel, ChannelKind
from core.tests.test_rls import as_app
from identity import invites
from work import collab
from work.models import CollabStatus, ColleagueStatus

pytestmark = pytest.mark.django_db


@pytest.fixture
def project(world):
    # sup (supervisor template) may create; members: worker (sup's own) and repairer (maint unit)
    return collab.create(
        world["sup"],
        collab.NewCollab(title="تعویض قالب پرس", goal="هماهنگی", people=[world["worker"], world["repairer"]]),
    )


def _row(project, person):
    return project.members.get(person=person)


def test_every_person_may_start_a_shared_task(world, login_as):
    """2026-12-15 owner (map 8.2 step 1): «هر کاربر درگیر کار، ساخت کار مشترک را می‌زند»."""
    project = collab.create(world["worker"], collab.NewCollab(title="x"))
    assert project.status == CollabStatus.PENDING
    assert "ساخت کار مشترک" in login_as(world["worker"]).get("/collab/").content.decode()


def test_create_page_posts_under_the_app_role(world, login_as):
    """The view runs as the app role (RLS on): INSERT ... RETURNING once failed with HTTP 500."""
    client = login_as(world["sup"])
    people = [str(world["worker"].pk), str(world["repairer"].pk)]
    r = client.post(
        "/collab/new/", {"title": "تعویض قالب", "goal": "g", "due": "۱۴۰۵/۱۰/۰۱", "people": people}
    )
    assert r.status_code == 302 and r["Location"].startswith("/collab/")
    assert client.get(r["Location"]).status_code == 200


def test_member_cannot_join_without_own_supervisor_approval(world, project):
    assert project.status == CollabStatus.PENDING
    # the creator's supervisor (mgr) approves the creator -> active + chat channel
    collab.decide(world["mgr"], _row(project, world["sup"]), True)
    project.refresh_from_db()
    assert project.status == CollabStatus.ACTIVE and project.chat_channel_id
    channel = Channel.objects.get(pk=project.chat_channel_id)
    assert channel.kind == ChannelKind.COLLAB
    # repairer is still pending: no access, no chat
    assert collab.access(world["repairer"], project) == ""
    with pytest.raises(chat.ChatError):
        chat.get_room(world["repairer"], f"c{channel.pk}")
    with pytest.raises(collab.CollabError):
        collab.add_item(world["repairer"], project, "کار من")
    # only repairer's own supervisor (mhead) may approve him, not sup
    with pytest.raises(collab.CollabError):
        collab.decide(world["sup"], _row(project, world["repairer"]), True)
    collab.decide(world["mhead"], _row(project, world["repairer"]), True)
    assert collab.access(world["repairer"], project) == "member"
    assert chat.get_room(world["repairer"], f"c{channel.pk}")


def test_per_member_status_and_progress(world, project):
    collab.decide(world["mgr"], _row(project, world["sup"]), True)
    collab.decide(world["sup"], _row(project, world["worker"]), True)
    a = collab.add_item(world["worker"], project, "باز کردن قالب")
    b = collab.add_item(world["sup"], project, "هماهنگی با تولید")
    with pytest.raises(collab.CollabError):  # nobody changes another member's part
        collab.set_item_status(world["sup"], a, "done")
    collab.set_item_status(world["worker"], a, "in_progress")
    collab.set_item_status(world["worker"], a, "done")
    assert collab.progress(project) == 50
    with pytest.raises(collab.CollabError):  # explicit state machine
        collab.set_item_status(world["sup"], b, "closed")
    with pytest.raises(collab.CollabError):
        collab.close(world["worker"], project)  # only the creator closes
    collab.close(world["sup"], project)
    project.refresh_from_db()
    assert project.status == CollabStatus.DONE
    assert Channel.objects.get(pk=project.chat_channel_id).archived_at is not None


def test_supervisors_of_members_read_only(world, project, login_as):
    collab.decide(world["mgr"], _row(project, world["sup"]), True)
    collab.decide(world["mhead"], _row(project, world["repairer"]), True)
    assert collab.access(world["mhead"], project) == "viewer"
    page = login_as(world["mhead"]).get(f"/collab/{project.pk}/").content.decode()
    assert "فقط‌خواندنی" in page and "کار من در این پروژه" not in page
    with pytest.raises(collab.CollabError):
        collab.add_item(world["mhead"], project, "x")
    assert login_as(world["worker_b"]).get(f"/collab/{project.pk}/").status_code == 404
    with as_app(world["worker_b"].pk) as cur:
        cur.execute("SELECT count(*) FROM collab_projects")
        assert cur.fetchone()[0] == 0
    with as_app(world["repairer"].pk) as cur:
        cur.execute("SELECT count(*) FROM collab_projects")
        assert cur.fetchone()[0] == 1


def test_rejected_creator_closes_project(world, project):
    collab.decide(world["mgr"], _row(project, world["sup"]), False)
    project.refresh_from_db()
    assert project.status == CollabStatus.DONE and not project.chat_channel_id


def test_invite_link_only_suggests(world, project):
    collab.decide(world["mgr"], _row(project, world["sup"]), True)
    created = collab.invite(world["sup"], project)
    invites.use_invite(created.token, world["repairer2"])
    row = _row(project, world["repairer2"])
    assert row.status == ColleagueStatus.PENDING
    assert row in collab.pending_for(world["mhead"])


def test_pages_work(world, project, login_as):
    collab.decide(world["mgr"], _row(project, world["sup"]), True)
    client = login_as(world["sup"])
    assert "تعویض قالب پرس" in client.get("/collab/").content.decode()
    client.post(f"/collab/{project.pk}/item/", {"title": "قالب جدید"})
    page = client.get(f"/collab/{project.pk}/").content.decode()
    assert "قالب جدید" in page and "چت این کار" in page and "ثبت کار عضو" in page
    resp = login_as(world["mhead"]).get("/collab/approvals/").content.decode()
    assert world["repairer"].full_name in resp
