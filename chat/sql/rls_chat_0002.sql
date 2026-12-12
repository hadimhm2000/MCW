-- Row-Level Security for the messenger (phase 3, step 3.1).
-- Only members read a room. There is NO admin/system-wide read path for people: an admin who is not
-- a member sees nothing (map 9.1). SECURITY DEFINER helpers read the membership tables without
-- recursing into their own policies and only return booleans.

CREATE OR REPLACE FUNCTION kh_in_channel(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND EXISTS (
        SELECT 1 FROM channel_members m
        WHERE m.channel_id = ch AND m.person_id = kh_current_person() AND m.left_at IS NULL)
$$;

CREATE OR REPLACE FUNCTION kh_can_read_channel(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_in_channel(ch)
$$;

CREATE OR REPLACE FUNCTION kh_channel_manager(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND (
        EXISTS (SELECT 1 FROM channels c WHERE c.id = ch AND c.owner_id = kh_current_person())
        OR EXISTS (SELECT 1 FROM channel_members m
                   WHERE m.channel_id = ch AND m.person_id = kh_current_person()
                     AND m.left_at IS NULL AND m.role IN ('owner', 'admin')))
$$;

CREATE OR REPLACE FUNCTION kh_can_write_channel(ch bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND EXISTS (
        SELECT 1 FROM channel_members m JOIN channels c ON c.id = m.channel_id
        WHERE m.channel_id = ch AND m.person_id = kh_current_person() AND m.left_at IS NULL
          AND c.archived_at IS NULL AND m.role <> 'read_only'
          AND (c.kind <> 'announce_only' OR m.role IN ('owner', 'admin')))
$$;

CREATE OR REPLACE FUNCTION kh_in_conversation(cv bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT kh_current_person() IS NOT NULL AND EXISTS (
        SELECT 1 FROM conversation_members m
        WHERE m.conversation_id = cv AND m.person_id = kh_current_person() AND m.left_at IS NULL)
$$;

CREATE OR REPLACE FUNCTION kh_conversation_creator(cv bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT EXISTS (SELECT 1 FROM conversations c WHERE c.id = cv AND c.created_by_id = kh_current_person())
$$;

CREATE OR REPLACE FUNCTION kh_can_read_message(msg bigint) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT EXISTS (
        SELECT 1 FROM messages m WHERE m.id = msg AND (
            (m.channel_id IS NOT NULL AND kh_can_read_channel(m.channel_id))
            OR (m.conversation_id IS NOT NULL AND kh_in_conversation(m.conversation_id))))
$$;

CREATE OR REPLACE FUNCTION kh_message_sender(msg bigint) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT sender_id FROM messages WHERE id = msg
$$;
