"""Work pages under the app role: rows must not vanish when a linked person is out of scope.

A worker (scope "self") cannot read the person who referred a task to them. A
`select_related("assigned_by")` would INNER JOIN `persons` and drop the task itself.
"""

from __future__ import annotations

import pytest

from core.tests.test_rls import as_app
from org.access import clear_cache
from work import flow
from work.dashboard import follow_ups
from work.request_views import get_request_for
from work.task_views import get_task_for
from work.views import decorate, my_open_tasks

pytestmark = pytest.mark.django_db


@pytest.fixture
def referred(world):
    req = flow.submit(world["worker"], flow.NewRequest(rtype=world["repair"], place="خط ۲"))
    flow.approve(world["sup"], req)
    (task,) = flow.refer(world["sup"], req, [(world["repairer"], "repairer")])
    for key in ("repairer", "worker", "sup"):
        clear_cache(world[key])
    return world, req, task


def test_worker_sees_a_task_from_someone_out_of_scope(referred):
    world, _req, task = referred
    worker = world["repairer"]
    with as_app(worker.pk) as cur:
        cur.execute("SELECT count(*) FROM persons WHERE id = %s", [world["sup"].pk])
        assert cur.fetchone()[0] == 0  # the referrer really is hidden from them
        tasks = decorate(my_open_tasks(worker))
        assert [t.pk for t in tasks] == [task.pk]
        assert tasks[0].from_label == world["head_a"].title
        opened = get_task_for(worker, task.pk)
        assert opened.assigned_by == world["sup"]


def test_requester_opens_request_with_its_tasks(referred):
    world, req, _task = referred
    with as_app(world["worker"].pk):
        opened = get_request_for(world["worker"], req.pk)
        assert opened.requester == world["worker"]


def test_pages_render_under_the_app_role(referred, login_as):
    world, req, task = referred
    worker, repairer = login_as(world["worker"]), login_as(world["repairer"])
    with as_app(world["repairer"].pk):
        assert repairer.get("/").status_code == 200
        tasks_page = repairer.get("/dashboard/").content.decode()
        assert f"task-{task.pk}" in tasks_page
        assert repairer.get(f"/tasks/{task.pk}/").status_code == 200
        assert repairer.get("/tasks/").status_code == 200
    with as_app(world["worker"].pk):
        assert worker.get(f"/requests/{req.pk}/").status_code == 200


def test_follow_ups_keep_tasks_for_the_referrer(referred):
    world, _req, task = referred
    with as_app(world["sup"].pk):
        tasks, _ = follow_ups(world["sup"])
        assert [t.pk for t in tasks] == [task.pk]
        assert tasks[0].assigned_to == world["repairer"]
