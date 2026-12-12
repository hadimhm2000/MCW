-- Migration 0004: "today" must be the factory's local date, not the UTC date of the DB session.
-- Django keeps the DB session in UTC, so CURRENT_DATE is wrong between local midnight and UTC midnight.
-- kh_today() uses app.tz if a transaction sets it, otherwise the TIME_ZONE setting baked in at migrate time.

CREATE OR REPLACE FUNCTION kh_today() RETURNS date
LANGUAGE sql STABLE AS $$
  SELECT (now() AT TIME ZONE coalesce(nullif(current_setting('app.tz', true), ''), '__KH_TZ__'))::date
$$;

-- Helper functions for Row-Level Security (see core/rls.py).
-- SECURITY DEFINER functions run as the owner, so they can read the tree without being
-- filtered themselves; they only ever return booleans/scopes, never rows.

CREATE OR REPLACE FUNCTION kh_current_person() RETURNS bigint
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.person_id', true), '')::bigint
$$;

CREATE OR REPLACE FUNCTION kh_is_system() RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce(current_setting('app.system', true), '') = 'on'
$$;

CREATE OR REPLACE FUNCTION kh_scope_rank(s text) RETURNS int
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE s WHEN 'self' THEN 0 WHEN 'shift' THEN 1 WHEN 'branch' THEN 2
                  WHEN 'management' THEN 3 WHEN 'all' THEN 4 ELSE -1 END
$$;

CREATE OR REPLACE FUNCTION kh_acting_positions(p bigint)
RETURNS TABLE(position_id bigint, scope text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT pos.id, t.base_scope
    FROM person_positions pp
    JOIN positions pos ON pos.id = pp.position_id
    JOIN permission_templates t ON t.id = pos.template_id
    WHERE pp.person_id = p AND pos.status = 'active' AND t.status = 'active'
      AND pp.starts_on <= kh_today() AND (pp.ends_on IS NULL OR pp.ends_on >= kh_today())
    UNION
    SELECT pos.id, t.base_scope
    FROM delegations d
    JOIN positions pos ON pos.id = d.position_id
    JOIN permission_templates t ON t.id = pos.template_id
    WHERE d.delegate_person_id = p AND d.revoked_at IS NULL
      AND d.from_at <= now() AND d.to_at > now()
      AND pos.status = 'active' AND t.status = 'active'
$$;

CREATE OR REPLACE FUNCTION kh_person_scope(p bigint) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_override text;
    v_status text;
    v_scope text;
BEGIN
    SELECT scope_override, status INTO v_override, v_status
    FROM persons WHERE id = p AND deleted_at IS NULL;
    IF v_status IS DISTINCT FROM 'active' THEN
        RETURN 'none';
    END IF;
    IF kh_scope_rank(v_override) >= 0 THEN
        RETURN v_override;
    END IF;
    SELECT a.scope INTO v_scope FROM kh_acting_positions(p) a
    ORDER BY kh_scope_rank(a.scope) DESC LIMIT 1;
    RETURN coalesce(v_scope, 'self');
END;
$$;

CREATE OR REPLACE FUNCTION kh_has_perm(p bigint, perm text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT p IS NOT NULL
      AND EXISTS (SELECT 1 FROM persons WHERE id = p AND status = 'active' AND deleted_at IS NULL)
      AND NOT EXISTS (
          SELECT 1 FROM person_permission_overrides o JOIN permissions k ON k.id = o.permission_id
          WHERE o.person_id = p AND k.key = perm AND o.effect = 'revoke' AND o.revoked_at IS NULL
            AND (o.expires_at IS NULL OR o.expires_at > now()))
      AND (
          EXISTS (
              SELECT 1 FROM kh_acting_positions(p) a
              JOIN positions pos ON pos.id = a.position_id
              JOIN template_permissions tp ON tp.template_id = pos.template_id
              JOIN permissions k ON k.id = tp.permission_id
              WHERE k.key = perm)
          OR EXISTS (
              SELECT 1 FROM person_permission_overrides o JOIN permissions k ON k.id = o.permission_id
              WHERE o.person_id = p AND k.key = perm AND o.effect = 'grant' AND o.revoked_at IS NULL
                AND (o.expires_at IS NULL OR o.expires_at > now()))
      )
$$;

-- Can `viewer` see the personal record of `target`? (section 3.6)
CREATE OR REPLACE FUNCTION kh_can_see_person(viewer bigint, target bigint) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_scope text;
    v_shift bigint;
BEGIN
    IF viewer IS NULL OR target IS NULL THEN
        RETURN false;
    END IF;
    v_scope := kh_person_scope(viewer);
    IF v_scope = 'none' THEN
        RETURN false;
    END IF;
    IF viewer = target OR v_scope = 'all' THEN
        RETURN true;
    END IF;
    IF v_scope = 'self' THEN
        RETURN false;
    END IF;
    SELECT shift_id INTO v_shift FROM persons WHERE id = viewer;
    RETURN EXISTS (
        SELECT 1
        FROM kh_acting_positions(viewer) mine
        JOIN position_paths pp ON pp.ancestor_id = mine.position_id
        JOIN person_positions tgt ON tgt.position_id = pp.descendant_id
        JOIN persons tp ON tp.id = tgt.person_id
        WHERE tgt.person_id = target
          AND kh_scope_rank(mine.scope) >= 1
          AND tgt.starts_on <= kh_today() AND (tgt.ends_on IS NULL OR tgt.ends_on >= kh_today())
          AND (v_scope <> 'shift' OR v_shift IS NULL OR tp.shift_id = v_shift)
    );
END;
$$;

-- Public directory: the profile card every colleague may see (section 4.3).
-- A view runs with its owner's rights, so it is not filtered by the persons policy;
-- it exposes only directory columns, and the phone only when the visibility rule allows it.
CREATE OR REPLACE VIEW person_directory WITH (security_barrier = true) AS
SELECT p.id, p.employee_code, p.first_name, p.last_name, p.photo_file_id, p.shift_id,
       p.status, p.account_type, p.search_text, p.phone_visibility,
       CASE WHEN p.phone_visibility = 'all'
              OR kh_can_see_person(kh_current_person(), p.id)
              OR kh_can_see_person(p.id, kh_current_person())
            THEN p.phone ELSE '' END AS phone
FROM persons p
WHERE p.deleted_at IS NULL AND (kh_is_system() OR kh_current_person() IS NOT NULL);

CREATE OR REPLACE VIEW position_directory WITH (security_barrier = true) AS
SELECT pp.id, pp.person_id, pp.position_id, pp.is_primary
FROM person_positions pp
JOIN persons p ON p.id = pp.person_id
WHERE p.status = 'active' AND p.deleted_at IS NULL
  AND pp.starts_on <= kh_today() AND (pp.ends_on IS NULL OR pp.ends_on >= kh_today())
  AND (kh_is_system() OR kh_current_person() IS NOT NULL);

-- Activity log is append-only for everyone, including the owner.
