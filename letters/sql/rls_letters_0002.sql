-- Who may read a letter (map 10): the sender, every recipient (to, cc, referral) once it is sent,
-- and - except for «محرمانه» letters - the central archive (letter.archive, the secretariat).
-- The admin has no read path (admin manages, it does not read letters).
CREATE OR REPLACE FUNCTION kh_can_see_letter(l bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND EXISTS (
        SELECT 1 FROM letters x
        WHERE x.id = l AND (
            x.sender_id = kh_current_person()
            OR (x.status <> 'draft' AND EXISTS (
                SELECT 1 FROM letter_recipients r WHERE r.letter_id = x.id AND r.person_id = kh_current_person()))
            OR (x.status <> 'draft' AND x.confidentiality <> 'secret'
                AND kh_has_perm(kh_current_person(), 'letter.archive'))))
$$;
