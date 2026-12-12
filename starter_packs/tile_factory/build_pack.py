"""Build `pack.json` for the tile-factory starter pack from the original tree HTML.

Run from the repository root:  python starter_packs/tile_factory/build_pack.py
This is a data-preparation tool; the application never imports it. The post -> template
rules below come from section 15 of the map (docs/common/map_02_access_templates.md).
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "ui" / "org_tree_original_reference.html"
TARGET = Path(__file__).resolve().parent / "pack.json"
REQUEST_TYPES = Path(__file__).resolve().parent / "request_types.csv"
FORMS = Path(__file__).resolve().parent / "forms.json"  # 11 sample forms (incl. the pilot feedback form) (ordinary, editable)

GROUP_NODES = {"ستاد مدیرعامل"}  # a grouping of posts, not a post itself
SHIFT_SUBTREES = {"مدیر تولید", "مدیر نگهداری و تعمیرات"}
EXPERT_PREFIXES = ("کارشناس", "مهندس", "حسابدار", "بازرس")
EXPERT_EXACT = {"پزشک یا بهیار کار", "خدمات پس از فروش", "مشاور حقوقی", "حسابرس داخلی", "حراست"}
EXTERNAL = {"ویزیتور", "نمایندگان فروش"}
HOME_BUTTONS = ["repair", "breakdown", "cleaning_services", "it_issue", "incident_hazard", "other_request"]


def parse_tree() -> list[Any]:
    html = SOURCE.read_text(encoding="utf-8")
    match = re.search(r"var D=(\[.*?\]);\s*var root", html, re.S)
    if not match:
        raise SystemExit("Tree data not found in the reference HTML")
    return json.loads(match.group(1))


def classify(title: str, depth: int) -> tuple[str, str]:
    """Return (level, template code) for a post title."""
    if depth == 0:
        return "ceo", "upstream"
    if title == "مدیرعامل":
        return "ceo", "ceo"
    if title.startswith("مدیر"):
        return "manager", "manager"
    if title.startswith("رئیس"):
        return "head", "head"
    if title.startswith("سرپرست"):
        return "supervisor", "supervisor"
    if title == "دبیرخانه":
        return "expert", "secretariat"
    if title == "دفتر مدیرعامل و منشی":
        return "expert", "secretariat"
    if title.startswith(EXPERT_PREFIXES) or title in EXPERT_EXACT:
        return "expert", "expert"
    return "staff", "executive"


def build() -> dict[str, Any]:
    units: list[dict[str, Any]] = []
    positions: list[dict[str, Any]] = []
    counter = {"u": 0, "p": 0}

    def unit(name: str, kind: str, parent: str | None) -> str:
        counter["u"] += 1
        key = f"u{counter['u']}"
        units.append({"key": key, "name": name, "kind": kind, "parent": parent, "sort_order": counter["u"]})
        return key

    def walk(items: list[Any], depth: int, parent_pos: str | None, unit_key: str, in_shift: bool) -> None:
        for order, item in enumerate(items):
            title, kids = item[0], (item[1] if len(item) > 1 else None)
            if title in GROUP_NODES:
                group_unit = unit(title, "section", unit_key)
                walk(kids or [], depth + 1, parent_pos, group_unit, in_shift)
                continue
            level, template = classify(title, depth)
            own_unit = unit_key
            if kids and level in {"manager", "head"}:
                own_unit = unit(title.replace("مدیر ", "").replace("رئیس ", ""), "management" if level == "manager" else "unit", unit_key)
            elif kids and level == "ceo" and depth == 1:
                own_unit = unit("مدیرعامل", "management", unit_key)
            counter["p"] += 1
            key = f"p{counter['p']}"
            shift_here = in_shift or title in SHIFT_SUBTREES
            positions.append(
                {
                    "key": key,
                    "title": title,
                    "level": level,
                    "template": template,
                    "unit": own_unit,
                    "parent": parent_pos,
                    "is_board": depth == 0,
                    "is_shift_position": shift_here and level in {"supervisor", "staff"},
                    "account_type": "external" if title in EXTERNAL else "internal",
                    "home_buttons": HOME_BUTTONS if template == "executive" else [],
                    "sort_order": order,
                }
            )
            if kids:
                walk(kids, depth + 1, key, own_unit, shift_here)

    board_unit = unit("هیئت مدیره و مجمع عمومی", "board", None)
    walk(parse_tree(), 0, None, board_unit, False)
    # Suggested post from section 3.2 / 15: system admin under the IT manager.
    it_manager = next(p for p in positions if p["title"] == "مدیر فناوری اطلاعات")
    positions.append(
        {
            "key": f"p{counter['p'] + 1}",
            "title": "ادمین سیستم",
            "level": "expert",
            "template": "admin",
            "unit": it_manager["unit"],
            "parent": it_manager["key"],
            "is_board": False,
            "is_shift_position": False,
            "account_type": "internal",
            "home_buttons": [],
            "sort_order": 99,
        }
    )
    return {
        "format": "karghahyar-config",
        "request_types": request_types(units, positions),
        "version": 1,
        "name": "tile_factory",
        "title": "نمونه کارخانه کاشی",
        "templates": [
            {
                "code": "ceo",
                "name": "مدیرعامل",
                "base_scope": "all",
                "copy_from": "upstream",
                "extra_permissions": ["announce.public.post", "announce.grant", "org.edit"],
            }
        ],
        "shifts": [
            {"name": "شیفت الف", "start_time": "06:00", "end_time": "14:00", "crosses_midnight": False},
            {"name": "شیفت ب", "start_time": "14:00", "end_time": "22:00", "crosses_midnight": False},
            {"name": "شیفت ج", "start_time": "22:00", "end_time": "06:00", "crosses_midnight": True},
            {"name": "روزکار", "start_time": "07:30", "end_time": "16:00", "crosses_midnight": False},
        ],
        "units": units,
        "positions": positions,
        "settings": {},
        "holidays": [],
        "forms": json.loads(FORMS.read_text(encoding="utf-8")),
    }


def _loose(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.replace("ي", "ی").replace("ك", "ک"))


def request_types(units: list[dict[str, Any]], positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Suggested request types from request_types.csv; the responding post's unit becomes the responder."""
    by_title = {_loose(p["title"]): p["unit"] for p in positions}
    by_unit = {_loose(u["name"]): u["key"] for u in units}
    result = []
    with REQUEST_TYPES.open(encoding="utf-8") as handle:
        for order, row in enumerate(csv.DictReader(handle), start=1):
            responder = row["responding_unit_fa"].strip()
            unit_key = by_title.get(_loose(responder)) or by_unit.get(_loose(responder)) if responder else None
            if responder and unit_key is None:
                raise SystemExit(f"Responding unit not found: {responder}")
            result.append(
                {
                    "code": row["code"],
                    "name": row["title_fa"],
                    "icon": row["icon"],
                    "responder_unit": unit_key,
                    "default_priority": row["default_priority"],
                    "needs_supervisor_approval": row["needs_approval"] == "yes",
                    "big_button": True,
                    "button_style": "danger" if row["default_priority"] == "urgent" else "default",
                    "action": "forms" if row["code"] == "other_request" else "request",
                    "sort_order": order,
                    "due_urgent": float(row["due_urgent_hours"]),
                    "due_important": float(row["due_important_hours"]),
                    "due_normal": float(row["due_normal_hours"]),
                }
            )
    return result


if __name__ == "__main__":
    TARGET.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {TARGET}")
