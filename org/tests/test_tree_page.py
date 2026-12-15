"""Step 1.8: organization tree page (counters, search, edit mode permissions, export/import)."""

from __future__ import annotations

import io
import json
from typing import Any

import pytest

from core.configio import load_starter_pack
from core.rls import system_context
from identity.models import Person
from org import tree as tree_mod
from org.models import PermissionTemplate, PersonPosition, Position
from org.tree import filter_tree, tree_stats


def build_tree() -> list[Any]:
    with system_context():
        return tree_mod.build_tree()


pytestmark = pytest.mark.django_db


def _find(nodes: list[Any], title: str) -> Any:
    for node in nodes:
        if node.title == title:
            return node
        found = _find(node.children, title)
        if found:
            return found
    return None


@pytest.fixture
def tile_tree() -> list[Any]:
    assert load_starter_pack("tile_factory", actor=None, apply=True).ok
    return build_tree()


def test_counters_match_reference(tile_tree):
    # Values from docs/ui/org_tree_and_new_role.html (leaf counts like the reference count()).
    assert _find(tile_tree, "مدیر تولید").leaf_count == 21
    assert _find(tile_tree, "مدیر کنترل کیفیت").leaf_count == 5
    assert _find(tile_tree, "مدیر بازرگانی و فروش").leaf_count == 6
    assert _find(tile_tree, "مدیر مالی").leaf_count == 4
    assert _find(tile_tree, "مدیر منابع انسانی و اداری").leaf_count == 8
    staff = _find(tile_tree, "ستاد مدیرعامل")
    assert staff.is_group and staff.leaf_count == 4 and staff.depth == 2
    root = tile_tree[0]
    assert root.depth == 0 and root.children[0].title == "مدیرعامل"


def test_people_count_and_empty_badge(tile_tree, make_person):
    post = Position.objects.get(title="رئیس آزمایشگاه")
    person = make_person(first_name="سارا", last_name="محمدی")
    PersonPosition.objects.create(person=person, position=post)
    tree = build_tree()
    lab = _find(tree, "رئیس آزمایشگاه")
    assert lab.people == 1 and not lab.is_empty
    assert _find(tree, "تکنسین آزمایشگاه").is_empty
    stats = tree_stats(tree)
    assert stats["posts"] == Position.objects.filter(status="active").count()
    assert stats["empty"] == stats["posts"] - 1


def test_search_by_post_person_and_code(tile_tree, make_person):
    post = Position.objects.get(title="جوشکار")
    person = make_person(first_name="رضا", last_name="کریمی")
    PersonPosition.objects.create(person=person, position=post)
    by_title = filter_tree(build_tree(), "جوشكار")  # Arabic kaf must match too
    assert _find(by_title, "جوشکار") and _find(by_title, "رئیس مکانیک")
    assert _find(by_title, "مدیر مالی") is None
    assert _find(filter_tree(build_tree(), "کریمی"), "جوشکار").match
    assert _find(filter_tree(build_tree(), person.employee_code), "جوشکار")
    assert filter_tree(build_tree(), "چیزی که نیست") == []


def _viewer(code: str = "executive") -> Person:
    tpl = PermissionTemplate.objects.get(code=code)
    post = Position.objects.filter(template=tpl).first() or Position.objects.filter(is_board=False).first()
    assert post is not None
    post.template = tpl
    post.save()
    person = Person.objects.create(
        employee_code=f"v-{code}", first_name="بیننده", last_name=code, phone="0912"
    )
    PersonPosition.objects.create(person=person, position=post)
    return person


def test_page_renders_for_everyone_but_edit_only_for_admin_and_ceo(client, login_as, tile_tree):
    login_as(_viewer("executive"))
    r = client.get("/org/?edit=1")
    body = r.content.decode()
    assert r.status_code == 200
    assert "مدیر تولید" in body and "۲۱ پست" in body
    assert 'aria-expanded="true"' in body and 'aria-expanded="false"' in body
    assert "+ زیرشاخه" not in body and "حالت ویرایش" not in body
    assert client.get("/org/export/").status_code == 403
    assert client.get("/org/import/").status_code == 403

    client.cookies.clear()
    login_as(_viewer("admin"))
    body = client.get("/org/?edit=1").content.decode()
    assert "+ زیرشاخه" in body and "+ نقش" in body and "ویرایش مدیر تولید" in body


def test_ceo_has_edit_mode(client, login_as, tile_tree):
    ceo_post = Position.objects.get(title="مدیرعامل", is_board=False)
    ceo = Person.objects.create(employee_code="c1", first_name="مدیر", last_name="عامل", phone="0912")
    PersonPosition.objects.create(person=ceo, position=ceo_post)
    login_as(ceo)
    assert "+ زیرشاخه" in client.get("/org/?edit=1").content.decode()


def test_search_via_htmx_returns_partial(client, login_as, tile_tree):
    login_as(_viewer())
    r = client.get("/org/?q=جوشکار", HTTP_HX_REQUEST="true")
    body = r.content.decode()
    assert body.startswith('<div id="kh-tree"') and "جوشکار" in body and "مدیر مالی" not in body


def test_empty_tree_shows_empty_state(client, login_as, admin_person, monkeypatch):
    monkeypatch.setattr("org.views.build_tree", lambda: [])
    login_as(admin_person)
    body = client.get("/org/").content.decode()
    assert "درخت سازمانی هنوز خالی است" in body and "ساخت اولین شاخه" in body


def test_anonymous_is_sent_to_login(client):
    assert client.get("/org/").status_code == 302


def test_tree_export_import_round_trip(client, login_as, tile_tree):
    login_as(_viewer("admin"))
    data = json.loads(client.get("/org/export/").content)
    assert (
        data["settings"] == {} and len(data["positions"]) == Position.objects.filter(status="active").count()
    )
    upload = io.BytesIO(json.dumps(data).encode())
    upload.name = "tree.json"
    preview = client.post("/org/import/", {"file": upload})
    assert preview.context["plan"].ok and not preview.context["plan"].create  # everything exists already
    xlsx = client.get("/org/export/?format=xlsx").content
    upload = io.BytesIO(xlsx)
    upload.name = "tree.xlsx"
    assert client.post("/org/import/", {"file": upload}).context["plan"].ok


def test_branch_heads_show_their_names_on_tree_and_chart(client, login_as, tile_tree, make_person):
    head = Position.objects.get(title="رئیس آزمایشگاه")  # has posts under it
    assert Position.objects.filter(parent_position=head).exists()
    PersonPosition.objects.create(person=make_person(first_name="سارا", last_name="محمدی"), position=head)
    login_as(_viewer("executive"))
    assert "۱ نفر: سارا محمدی" in client.get("/org/").content.decode()
    assert "سارا محمدی" in client.get("/org/branches/").content.decode()
