-- Forms RLS (phase 3, steps 3.6-3.8). A form is visible when one of its form_visibility rows
-- matches the person: the person, an acting post, the template of an acting post, or a unit that
-- contains (directly or above) one of the person's posts.

CREATE OR REPLACE FUNCTION kh_form_visible_to(p bigint, f bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    WITH RECURSIVE my_pos AS (SELECT a.position_id FROM kh_acting_positions(p) a),
    my_units AS (
        SELECT pos.unit_id AS id FROM positions pos WHERE pos.id IN (SELECT position_id FROM my_pos)
        UNION
        SELECT u.parent_id FROM units u JOIN my_units mu ON u.id = mu.id WHERE u.parent_id IS NOT NULL
    )
    SELECT p IS NOT NULL AND EXISTS (
        SELECT 1 FROM form_visibility v
        WHERE v.form_id = f AND v.removed_at IS NULL AND (
            (v.target_type = 'person' AND v.target_id = p)
            OR (v.target_type = 'position' AND v.target_id IN (SELECT position_id FROM my_pos))
            OR (v.target_type = 'template' AND v.target_id IN (
                    SELECT template_id FROM positions WHERE id IN (SELECT position_id FROM my_pos)))
            OR (v.target_type = 'unit' AND v.target_id IN (SELECT id FROM my_units))))
$$;

CREATE OR REPLACE FUNCTION kh_can_use_form(f bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT EXISTS (SELECT 1 FROM forms WHERE id = f AND status = 'published')
       AND kh_form_visible_to(kh_current_person(), f)
$$;

-- Who may read a submission (map 11.7): the filler, every approver of its steps (person or acting
-- post), and - except for «محرمانه» forms - those who may see the filler (the upstream chain).
CREATE OR REPLACE FUNCTION kh_can_see_submission(sub bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND EXISTS (
        SELECT 1 FROM submissions s
        JOIN form_versions v ON v.id = s.form_version_id
        JOIN forms f ON f.id = v.form_id
        WHERE s.id = sub AND (
            s.submitter_id = kh_current_person()
            OR EXISTS (SELECT 1 FROM submission_steps st WHERE st.submission_id = s.id AND (
                    st.approver_id = kh_current_person()
                    OR (st.approver_position_id IS NOT NULL
                        AND kh_acts_in(kh_current_person(), st.approver_position_id))))
            OR (f.confidentiality <> 'secret' AND s.status <> 'draft'
                AND kh_can_see_person(kh_current_person(), s.submitter_id))))
$$;
