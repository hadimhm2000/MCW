-- Public announcements (step 3.4). Everyone in the target reads; posting needs the permission
-- `announce.public.post` (CEO, admin) or an active, unrevoked grant in announcement_posters.

CREATE OR REPLACE FUNCTION kh_can_announce(p bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT p IS NOT NULL AND (
        kh_has_perm(p, 'announce.public.post')
        OR EXISTS (SELECT 1 FROM announcement_posters g
                   WHERE g.person_id = p AND g.revoked_at IS NULL AND g.from_at <= now()
                     AND (g.to_at IS NULL OR g.to_at > now())))
$$;

CREATE OR REPLACE FUNCTION kh_in_announcement_target(p bigint, ann bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT p IS NOT NULL AND EXISTS (
        SELECT 1 FROM announcements a WHERE a.id = ann AND a.withdrawn_at IS NULL AND (
            coalesce((a.target ->> 'all')::boolean, false)
            OR EXISTS (SELECT 1 FROM person_positions pp JOIN positions pos ON pos.id = pp.position_id
                       WHERE pp.person_id = p AND pos.unit_id = ANY (a.unit_ids)
                         AND pp.starts_on <= kh_today() AND (pp.ends_on IS NULL OR pp.ends_on >= kh_today()))))
$$;

CREATE OR REPLACE FUNCTION kh_can_see_announcement(ann bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_in_announcement_target(kh_current_person(), ann)
        OR EXISTS (SELECT 1 FROM announcements a WHERE a.id = ann AND a.author_id = kh_current_person())
        OR kh_can_announce(kh_current_person())
$$;
