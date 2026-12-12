-- Row-Level Security for requests and tasks (phase 2).
-- SECURITY DEFINER helpers run as the owner, so a policy on one table can look at the other
-- without recursion; they only return booleans.

CREATE OR REPLACE FUNCTION kh_acts_in(viewer bigint, pos bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT viewer IS NOT NULL AND pos IS NOT NULL
       AND EXISTS (SELECT 1 FROM kh_acting_positions(viewer) a WHERE a.position_id = pos)
$$;

CREATE OR REPLACE FUNCTION kh_can_see_request(viewer bigint, req bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT viewer IS NOT NULL AND EXISTS (
        SELECT 1 FROM requests r
        WHERE r.id = req AND (
            r.requester_id = viewer
            OR r.approval_person_id = viewer
            OR r.approver_id = viewer
            OR kh_acts_in(viewer, r.approval_position_id)
            OR EXISTS (SELECT 1 FROM tasks t WHERE t.request_id = r.id
                       AND (t.assigned_to_id = viewer OR t.assigned_by_id = viewer OR t.supervisor_id = viewer))
            OR EXISTS (SELECT 1 FROM task_transfers x JOIN tasks t ON t.id = x.task_id
                       WHERE t.request_id = r.id AND x.from_person_id = viewer)
            OR kh_can_see_person(viewer, r.requester_id)
        )
    )
$$;

CREATE OR REPLACE FUNCTION kh_can_see_task(viewer bigint, tsk bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT viewer IS NOT NULL AND EXISTS (
        SELECT 1 FROM tasks t
        WHERE t.id = tsk AND (
            t.assigned_to_id = viewer OR t.assigned_by_id = viewer OR t.supervisor_id = viewer
            OR EXISTS (SELECT 1 FROM task_transfers x WHERE x.task_id = t.id AND x.from_person_id = viewer)
            OR kh_can_see_person(viewer, t.assigned_to_id)
            OR (t.request_id IS NOT NULL AND kh_can_see_request(viewer, t.request_id))
        )
    )
$$;
