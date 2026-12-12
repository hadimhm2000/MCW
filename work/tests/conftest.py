"""A small factory for phase 2 tests.

board -> ceo -> manager -> head_a (supervisor) -> worker_a (executive)
                        -> head_b (supervisor) -> worker_b
                        -> head_m (head, unit "نگهداری") -> repairer_m (executive)
"""

from __future__ import annotations

from typing import Any

import pytest

from org import services
from org.access import clear_cache
from org.models import PermissionTemplate, Unit
from work.models import RequestType


@pytest.fixture
def world(org_tree: dict[str, Any], make_person: Any) -> dict[str, Any]:
    t = org_tree
    tpl = {c: PermissionTemplate.objects.get(code=c) for c in ("supervisor", "manager", "head", "executive")}
    for key, code in (("head_a", "supervisor"), ("head_b", "supervisor"), ("manager", "manager")):
        t[key].template = tpl[code]
        t[key].save()
    maint = Unit.objects.create(name="نگهداری", parent=t["unit"])
    head_m = services.create_position(
        actor=None,
        unit=maint,
        title="رئیس نگهداری",
        level="head",
        template_id=tpl["head"].pk,
        parent=t["manager"],
    )
    repairer_m = services.create_position(
        actor=None,
        unit=maint,
        title="تعمیرکار",
        level="staff",
        template_id=tpl["executive"].pk,
        parent=head_m,
    )
    people = {}
    for name, pos in (
        ("ceo_person", t["ceo"]),
        ("mgr", t["manager"]),
        ("sup", t["head_a"]),
        ("sup_b", t["head_b"]),
        ("worker", t["worker_a"]),
        ("worker2", t["worker_a"]),
        ("worker_b", t["worker_b"]),
        ("mhead", head_m),
        ("repairer", repairer_m),
        ("repairer2", repairer_m),
    ):
        person = make_person()
        pos.assignments.create(person=person)
        people[name] = person
    repair = RequestType.objects.create(
        code="repair", name="درخواست تعمیر", icon="wrench", responder_unit=maint, sort_order=1
    )
    incident = RequestType.objects.create(
        code="incident_hazard",
        name="گزارش حادثه یا خطر",
        icon="shield-alert",
        responder_unit=maint,
        needs_supervisor_approval=False,
        default_priority="urgent",
        button_style="danger",
        sort_order=2,
    )
    other = RequestType.objects.create(
        code="other_request", name="ثبت درخواست دیگر", action="forms", sort_order=3
    )
    t["worker_a"].home_buttons = ["repair", "incident_hazard", "other_request"]
    t["worker_a"].save()
    for person in people.values():
        clear_cache(person)
    return {
        **t,
        **people,
        "maint": maint,
        "head_m": head_m,
        "repairer_m": repairer_m,
        "repair": repair,
        "incident": incident,
        "other": other,
    }
