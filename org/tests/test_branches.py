"""«نمودار شاخه‌ها»: one superior post with its branches, built from the tile-factory pack."""

from __future__ import annotations

from typing import Any

import pytest

from core.configio import load_starter_pack
from org.branches import chart_for, default_tabs, superiors
from org.models import Position
from org.tests.test_tree_page import _find, _viewer, build_tree

pytestmark = pytest.mark.django_db

MAINT = "مدیر نگهداری و تعمیرات"


@pytest.fixture
def tile_tree() -> list[Any]:
    assert load_starter_pack("tile_factory", actor=None, apply=True).ok
    return build_tree()


def test_maintenance_chart_counts(tile_tree: list[Any]) -> None:
    node = _find(tile_tree, MAINT)
    chart = chart_for(tile_tree, node.position_id)
    assert chart is not None and chart.parent is not None and chart.parent.title == "مدیرعامل"
    titles = [b.node.title for b in chart.branches]
    assert titles[:3] == ["رئیس مکانیک", "رئیس برق و ابزار دقیق", "رئیس تأسیسات"]
    assert chart.branches[-1].is_role  # the die maker hangs directly under the manager
    mech = chart.branches[0]
    assert [p.title for p in mech.posts] == ["مکانیک", "جوشکار", "تراشکار"] and mech.shift_count == 3
    assert chart.heads == 3 and chart.posts == 11
    assert chart.empty_posts == 8  # nobody is assigned in the bare pack


def test_leaf_post_has_no_chart_and_tabs_fall_back(tile_tree: list[Any]) -> None:
    leaf = Position.objects.get(title="جوشکار")
    assert chart_for(tile_tree, leaf.pk) is None
    tabs = default_tabs(tile_tree, own_ids=set())
    assert MAINT in [t.title for t in tabs] and len(tabs) <= 6
    assert all(n.children for n in superiors(tile_tree))


def test_own_post_comes_first(tile_tree: list[Any]) -> None:
    own = _find(tile_tree, MAINT)
    tabs = default_tabs(tile_tree, own_ids={own.position_id})
    assert tabs[0].title == MAINT and tabs[1].title == "رئیس مکانیک"


def test_page_is_one_tree_that_opens_in_place(client, login_as, tile_tree) -> None:
    login_as(_viewer())
    body = client.get("/org/branches/").content.decode()
    assert (
        "نمودار شاخه‌ها" in body and "مدیرعامل" in body and "رئیس برق و ابزار دقیق" in body
    )  # all of it, closed
    assert "data-kh-flow-focus" not in body and 'class="kh-oc__card kh-oc__card--top' in body
    pk = Position.objects.get(title=MAINT).pk
    focused = client.get(f"/org/branches/?p={pk}").content.decode()
    assert focused.count("data-kh-flow-focus") == 1  # the asked-for post is opened and marked
    assert client.get("/org/branches/?p=999999").status_code == 200
    assert client.get("/org/branches/?p=x").status_code == 200


def test_anonymous_is_sent_to_login(client) -> None:
    assert client.get("/org/branches/").status_code == 302
