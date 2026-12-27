"""A small email worker. It claims what's due, sends it and handles whatever goes wrong.

Everything is scheduled through next_check_at. A retry, a claim and a pause each move it later,
and an email that's finished has none.
"""
import time
from datetime import timedelta

from psycopg.rows import namedtuple_row

from queue_checks import mark_sent
from retries import GIVE_UP, PAUSE, RETRY, SENT, wait_before_retry, what_next

MAX_ATTEMPTS = 5
CLAIM_FOR = timedelta(minutes=5)  # Has to be longer than a batch takes to send.
PAUSE_FOR = timedelta(minutes=30)


def claim_due(conn, now, limit):
    """Take a batch of due emails so that no other worker sends them.

    If this worker crashes, its claim runs out and the emails become due again.
    """
    emails = conn.cursor(row_factory=namedtuple_row).execute(
        """
        WITH due AS MATERIALIZED (
            SELECT id FROM emails
            WHERE next_check_at <= %(now)s
            ORDER BY next_check_at
            LIMIT %(limit)s
            FOR UPDATE SKIP LOCKED
        )
        UPDATE emails
        SET attempts = attempts + 1, next_check_at = %(claimed_until)s
        FROM due
        WHERE emails.id = due.id
        RETURNING emails.id, recipient, subject, body, attempts
        """,
        {"now": now, "limit": limit, "claimed_until": now + CLAIM_FOR},
    ).fetchall()
    conn.commit()
    return emails


class Worker:
    def __init__(self, conn, send, batch=20, gap=1, sleep=time.sleep):
        self.conn = conn
        self.send = send  # Takes an email and raises an error if it can't be sent.
        self.batch = batch
        self.gap = gap  # Seconds between emails, so a backlog doesn't arrive as a burst.
        self.sleep = sleep
        self.paused_until = None

    def run_once(self, now):
        """Send one batch. Returns each email that was tried, with what happened to it."""
        if self.paused_until and now < self.paused_until:
            return []
        results = []
        emails = claim_due(self.conn, now, self.batch)
        for position, email in enumerate(emails):
            if position:
                self.sleep(self.gap)
            outcome = self.deliver(email, now)
            results.append((email, outcome))
            if outcome == PAUSE:
                self.pause(emails[position:], now)
                break
        return results

    def deliver(self, email, now):
        if email.attempts > MAX_ATTEMPTS:  # Earlier attempts crashed before they could be recorded.
            return self.give_up(email, now, "The worker stopped during every attempt")
        try:
            self.send(email)
        except Exception as error:
            outcome = what_next(error)
            if outcome == PAUSE:
                return PAUSE
            if outcome == GIVE_UP or email.attempts == MAX_ATTEMPTS:
                return self.give_up(email, now, error)
            return self.try_again(email, now, error)
        mark_sent(self.conn, email.id, now)
        self.conn.commit()
        return SENT

    def try_again(self, email, now, error):
        # Checking the attempt number stops a slow worker from undoing a newer attempt.
        self.conn.execute(
            "UPDATE emails SET next_check_at = %s, last_error = %s WHERE id = %s AND attempts = %s",
            (now + wait_before_retry(email.attempts), str(error), email.id, email.attempts),
        )
        self.conn.commit()
        return RETRY

    def give_up(self, email, now, error):
        """Stop trying, and keep the email and the error so a person can put it right."""
        self.conn.execute(
            "UPDATE emails SET next_check_at = NULL, failed_at = %s, last_error = %s WHERE id = %s AND attempts = %s",
            (now, str(error), email.id, email.attempts),
        )
        self.conn.commit()
        return GIVE_UP

    def pause(self, unsent, now):
        """Stop sending for a while. It isn't these emails' fault, so they get their attempt back."""
        self.paused_until = now + PAUSE_FOR
        for email in unsent:
            self.conn.execute(
                "UPDATE emails SET next_check_at = %s, attempts = attempts - 1 WHERE id = %s AND attempts = %s",
                (self.paused_until, email.id, email.attempts),
            )
        self.conn.commit()
