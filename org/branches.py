"""Branch chart: one superior post with its branches and the posts in each (read-only view).

Built from the same tree as the organization page, so it needs no extra data:
a "branch" is a direct child of the chosen post; posts are the leaves under it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from org.tree import TreeNode


@dataclass
class Branch:
    node: TreeNode
    posts: list[TreeNode] = field(default_factory=list)  # leaves, or sub-superiors that open their own chart

    @property
    def is_role(self) -> bool:
        """A single post hanging directly under the superior (drawn dashed)."""
        return not self.node.children

    @property
    def shift_count(self) -> int:
        return sum(1 for leaf in _leaves(self.node) if leaf.is_shift)


@dataclass
class Chart:
    node: TreeNode
    parent: TreeNode | None
    branches: list[Branch]
    heads: int
    posts: int
    shift_posts: int
    empty_posts: int


def _walk(
    nodes: list[TreeNode], parent: TreeNode | None = None
) -> Iterator[tuple[TreeNode, TreeNode | None]]:
    for node in nodes:
        yield node, parent
        yield from _walk(node.children, node if not node.is_group else parent)


def _leaves(node: TreeNode) -> list[TreeNode]:
    if not node.children:
        return [] if node.is_group else [node]
    return [leaf for child in node.children for leaf in _leaves(child)]


def superiors(roots: list[TreeNode]) -> list[TreeNode]:
    """Every post that has posts below it, in tree order."""
    return [n for n, _ in _walk(roots) if n.position_id and n.children]


def default_tabs(roots: list[TreeNode], own_ids: set[int], limit: int = 6) -> list[TreeNode]:
    """The viewer's own superior posts first, else the posts one level below the top manager."""
    tops = superiors(roots)
    mine = [n for n in tops if n.position_id in own_ids]
    if mine:
        kids = [c for n in mine for c in _real_children(n) if c.children]
        return (mine + kids)[:limit]
    for node in tops:
        kids = [c for c in _real_children(node) if c.children]
        if len(kids) >= 2:
            return kids[:limit]
    return tops[:limit]


def _real_children(node: TreeNode) -> list[TreeNode]:
    """Children with section groups opened up."""
    out: list[TreeNode] = []
    for child in node.children:
        out.extend(_real_children(child) if child.is_group else [child])
    return out


def chart_for(roots: list[TreeNode], position_id: int) -> Chart | None:
    for node, parent in _walk(roots):
        if node.position_id == position_id and node.children:
            branches = []
            for child in _real_children(node):
                posts = [] if not child.children else _real_children(child)
                branches.append(Branch(node=child, posts=posts))
            branches.sort(key=lambda b: b.is_role)  # single roles last, like the design
            leaves = _leaves(node)
            return Chart(
                node=node,
                parent=parent,
                branches=branches,
                heads=sum(1 for b in branches if not b.is_role),
                posts=len(leaves) + sum(1 for n, _ in _walk(node.children) if n.children and not n.is_group),
                shift_posts=sum(1 for leaf in leaves if leaf.is_shift),
                empty_posts=sum(1 for leaf in leaves if leaf.is_empty),
            )
    return None


def path_to(roots: list[TreeNode], position_id: int) -> list[TreeNode]:
    """The nodes from a root down to the post (groups included), or [] when it is not in the tree."""

    def walk(nodes: list[TreeNode], trail: list[TreeNode]) -> list[TreeNode]:
        for node in nodes:
            here = [*trail, node]
            if node.position_id == position_id:
                return here
            found = walk(node.children, here)
            if found:
                return found
        return []

    return walk(roots, [])


def mark_open(roots: list[TreeNode], position_id: int | None, depth: int = 2) -> None:
    """Open the first `depth` levels and the path down to a chosen post (that post is the focus)."""
    for node, _ in _walk(roots):
        node.start_open = node.depth < depth
    for node in path_to(roots, position_id) if position_id else []:
        node.start_open = True
        node.is_focus = node.position_id == position_id
