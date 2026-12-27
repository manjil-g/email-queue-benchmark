-- Everything lives in its own schema so a run never touches other tables.
DROP SCHEMA IF EXISTS email_queue_benchmark CASCADE;
CREATE SCHEMA email_queue_benchmark;
SET search_path TO email_queue_benchmark;

CREATE TABLE emails (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recipient     text NOT NULL,
    subject       text NOT NULL,
    body          text, -- Removed once the email has been sent.
    send_at       timestamptz NOT NULL,
    sent_at       timestamptz,
    failed_at     timestamptz,
    last_error    text,
    attempts      integer NOT NULL DEFAULT 0,
    -- When the worker next needs to look at this email. NULL once it has been sent or given up on.
    next_check_at timestamptz
);

-- Finished emails have no next check, so they stay out of the index as history grows.
CREATE INDEX emails_next_check ON emails (next_check_at) WHERE next_check_at IS NOT NULL;
