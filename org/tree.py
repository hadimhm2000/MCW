"""Build the organization tree for the tree page (section 3.1).

The page mirrors docs/ui/org_tree_original_reference.html:
- nodes are positions; posts of a "section" unit (e.g. "ستاد مدیرعامل") hang under a group node,
- a node with children is collapsible, a node without children is a plain leaf,
- "N پست" counts leaves below a node (exactly like the reference `count()`), shown from depth 2.

People counts and names come from the directory views, which every colleague may read.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from django.db import connection

from core.text import search_key
from org.models import Position, UnitKind


@dataclass
class TreeNode:
    title: str
    depth: int = 0
    position_id: int | None = None
    unit_id: int | None = None
    is_group: bool = False
    is_complete: bool = True
    is_new: bool = False
    people: int = 0
    names: list[str] = field(default_factory=list)
    children: list[TreeNode] = field(default_factory=list)
    search_text: str = ""
    match: bool = False
    is_shift: bool = False
    start_open: bool = False  # branch chart: shown opened on first load
    is_focus: bool = False  # branch chart: the post asked for with ?p=

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def has_branches(self) -> bool:
        """Some child has children of its own (then children sit side by side, else in one column)."""
        return any(child.children for child in self.children)

    @property
    def leaf_count(self) -> int:
        return sum(child.leaf_count if child.children else 1 for child in self.children)

    @property
    def css_depth(self) -> int:
        return min(self.depth, 3)

    @property
    def is_empty(self) -> bool:
        return not self.is_group and self.people == 0


def _holders() -> dict[int, list[tuple[str, str]]]:
    """position_id -> [(full name, employee code)] of current holders (directory views)."""
    result: dict[int, list[tuple[str, str]]] = defaultdict(list)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT pd.position_id, p.first_name, p.last_name, p.employee_code "
            "FROM position_directory pd JOIN person_directory p ON p.id = pd.person_id "
            "ORDER BY pd.position_id, p.last_name, p.first_name"
        )
        for position_id, first, last, code in cur.fetchall():
            result[position_id].append((f"{first} {last}".strip(), code))
    return result


def build_tree() -> list[TreeNode]:
    positions = list(
        Position.objects.filter(status="active", deleted_at__isnull=True)
        .select_related("unit")
        .order_by("sort_order", "id")
    )
    holders = _holders()
    from datetime import timedelta

    from django.utils import timezone

    from core.config import get_int

    new_since = timezone.now() - timedelta(days=get_int("org.new_badge_days"))
    children_of: dict[int | None, list[Position]] = defaultdict(list)
    ids = {p.pk for p in positions}
    for p in positions:
        parent = p.parent_position_id if p.parent_position_id in ids else None
        children_of[parent].append(p)

    def make(p: Position, depth: int) -> TreeNode:
        people = holders.get(p.pk, [])
        node = TreeNode(
            title=p.title,
            depth=depth,
            position_id=p.pk,
            unit_id=p.unit_id,
            is_complete=p.is_complete,
            is_shift=p.is_shift_position,
            is_new=p.created_by_id is not None and p.created_at >= new_since,
            people=len(people),
            names=[name for name, _ in people],
            search_text=search_key(" ".join([p.title, *(f"{n} {c}" for n, c in people)])),
        )
        groups: dict[int, TreeNode] = {}
        for child in children_of.get(p.pk, []):
            unit = child.unit
            if unit.kind == UnitKind.SECTION and unit.pk != p.unit_id:
                group = groups.get(unit.pk)
                if group is None:
                    group = TreeNode(
                        title=unit.name,
                        depth=depth + 1,
                        unit_id=unit.pk,
                        is_group=True,
                        search_text=search_key(unit.name),
                    )
                    groups[unit.pk] = group
                    node.children.append(group)
                group.children.append(make(child, depth + 2))
            else:
                node.children.append(make(child, depth + 1))
        return node

    roots = [make(p, 0) for p in children_of.get(None, [])]
    return roots


def filter_tree(roots: list[TreeNode], query: str) -> list[TreeNode]:
    """Keep nodes that match (post title, person name or code) and their ancestors."""
    key = search_key(query)
    if not key:
        return roots

    def keep(node: TreeNode) -> TreeNode | None:
        kids = [k for k in (keep(c) for c in node.children) if k is not None]
        node.match = key in node.search_text
        if node.match or kids:
            node.children = kids if not node.match else node.children
            return node
        return None

    return [n for n in (keep(r) for r in roots) if n is not None]


def tree_stats(roots: list[TreeNode]) -> dict[str, Any]:
    posts = empty = incomplete = 0
    stack = list(roots)
    while stack:
        node = stack.pop()
        stack.extend(node.children)
        if node.is_group:
            continue
        posts += 1
        empty += node.is_empty
        incomplete += not node.is_complete
    return {"posts": posts, "empty": empty, "incomplete": incomplete}
