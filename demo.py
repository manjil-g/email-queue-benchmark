"""Watch the worker deal with a bad day. Nothing is sent, and the clock skips ahead between checks."""
import random
import smtplib
from datetime import datetime, timezone

import psycopg

from benchmark import DATABASE_URL
from queue_checks import set_up
from worker import Worker

ERRORS = {
    2: [smtplib.SMTPDataError(451, "Try again shortly")] * 2,
    3: [smtplib.SMTPDataError(550, "No such mailbox")],
    5: [smtplib.SMTPConnectError(421, "Too many messages, slow down")],
}


def pretend_to_send(email):
    if ERRORS.get(email.id):
        raise ERRORS[email.id].pop(0)


def main():
    random.seed(1)  # The same waits on every run.
    with psycopg.connect(DATABASE_URL) as conn:
        set_up(conn, total=6, due=6, body_kb=1)
        worker = Worker(conn, pretend_to_send, gap=0)
        start = now = datetime.now(timezone.utc)
        while now:
            for email, outcome in worker.run_once(now):
                minutes, seconds = divmod(int((now - start).total_seconds()), 60)
                print(f"{minutes:02}:{seconds:02}  email {email.id}  attempt {email.attempts}  {outcome}")
            now = conn.execute("SELECT min(next_check_at) FROM emails").fetchone()[0]
            if now and worker.paused_until:
                now = max(now, worker.paused_until)


if __name__ == "__main__":
    main()
