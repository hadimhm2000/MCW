-- Row-Level Security for handovers and delay records (phase 2).

CREATE OR REPLACE FUNCTION kh_can_see_handover(viewer bigint, ho bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT viewer IS NOT NULL AND EXISTS (
        SELECT 1 FROM handovers h
        WHERE h.id = ho AND (
            h.from_person_id = viewer
            OR h.supervisor_confirmed_by_id = viewer
            OR EXISTS (SELECT 1 FROM handover_receipts r WHERE r.handover_id = h.id AND r.to_person_id = viewer)
            OR kh_can_see_person(viewer, h.from_person_id)
        )
    )
$$;
