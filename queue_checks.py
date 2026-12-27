"""Two ways for a worker to answer the same question: which emails are due?"""
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql").read_text()
COLUMNS = "id, recipient, subject, body, send_at, sent_at"


def set_up(conn, total, due=5, body_kb=5):
    """Create a queue with a few due emails among sent and scheduled ones."""
    if not 0 <= due <= total:
        raise ValueError("due must be between 0 and total")
    conn.execute(SCHEMA)
    conn.execute(
        """
        INSERT INTO emails (recipient, subject, body, send_at, sent_at, next_check_at)
        SELECT 'person' || n || '@example.com',
               'Message ' || n,
               (SELECT string_agg(md5(n || '-' || part), '') FROM generate_series(1, %(parts)s) part),
               send_at,
               sent_at,
               CASE WHEN sent_at IS NULL THEN send_at END
        FROM (
            SELECT n,
                   CASE WHEN n <= %(due)s THEN now() - interval '1 minute'
                        WHEN n %% 2 = 0   THEN now() - interval '7 days'
                        ELSE now() + interval '1 day' END AS send_at,
                   CASE WHEN n > %(due)s AND n %% 2 = 0
                        THEN now() - interval '7 days' END AS sent_at
            FROM generate_series(1, %(total)s) n
        ) queue
        """,
        {"total": total, "due": due, "parts": body_kb * 32},  # An md5 hash is 32 characters.
    )
    conn.execute("ANALYZE emails")
    conn.commit()


def read_everything(conn, now):
    """Load every email in full, then check each one in Python."""
    rows = conn.execute(f"SELECT {COLUMNS} FROM emails").fetchall()
    due = [row for row in rows if row[5] is None and row[4] <= now]
    return due, rows


def read_due(conn, now):
    """Ask the database for the emails whose next check has arrived."""
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM emails WHERE next_check_at <= %s", (now,)
    ).fetchall()
    return rows, rows


def mark_sent(conn, email_id, now):
    """Clear the next check in the same update, so a sent email can't be picked up twice.

    The body goes too. It has been delivered, and it takes up most of the space.
    """
    conn.execute(
        "UPDATE emails SET sent_at = %s, next_check_at = NULL, body = NULL WHERE id = %s", (now, email_id)
    )


def reschedule(conn, email_id, send_at):
    """Move both times together. Changing send_at alone would leave the worker with a stale answer."""
    conn.execute(
        "UPDATE emails SET send_at = %s, next_check_at = %s WHERE id = %s AND sent_at IS NULL",
        (send_at, send_at, email_id),
    )
