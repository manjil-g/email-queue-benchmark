import smtplib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import psycopg

from benchmark import DATABASE_URL
from queue_checks import set_up
from retries import GIVE_UP, PAUSE, RETRY, SENT
from worker import CLAIM_FOR, MAX_ATTEMPTS, PAUSE_FOR, Worker, claim_due

NOW = datetime.now(timezone.utc)
BUSY = smtplib.SMTPDataError(451, b"Try again")
NO_MAILBOX = smtplib.SMTPRecipientsRefused({"person1@example.com": (550, b"No such user")})
BAD_LOGIN = smtplib.SMTPAuthenticationError(535, b"Bad username or password")


class MailServer:
    """Stands in for a real mail server. `errors` maps an email's id to the errors it hits."""

    def __init__(self, errors=None):
        self.errors = {email_id: list(queue) for email_id, queue in (errors or {}).items()}
        self.tried = []

    def __call__(self, email):
        self.tried.append(email.id)
        if self.errors.get(email.id):
            raise self.errors[email.id].pop(0)


def make_worker(conn, server, **options):
    return Worker(conn, server, gap=0, **options)


def outcomes(results):
    return {email.id: outcome for email, outcome in results}


def stored(conn, email_id):
    return conn.execute(
        "SELECT attempts, next_check_at, sent_at, failed_at, last_error FROM emails WHERE id = %s", (email_id,)
    ).fetchone()


def test_due_emails_are_sent_once(conn):
    server = MailServer()
    worker = make_worker(conn, server)
    assert outcomes(worker.run_once(NOW)) == dict.fromkeys([1, 2, 3, 4, 5], SENT)
    assert worker.run_once(NOW + timedelta(hours=1)) == []
    assert sorted(server.tried) == [1, 2, 3, 4, 5]


def test_a_batch_has_a_limit_and_a_gap_between_emails(conn):
    gaps = []
    worker = Worker(conn, MailServer(), batch=3, gap=2, sleep=gaps.append)
    assert len(worker.run_once(NOW)) == 3
    assert gaps == [2, 2]
    assert len(worker.run_once(NOW)) == 2


def test_a_short_term_problem_is_tried_again_later(conn):
    worker = make_worker(conn, MailServer({1: [BUSY]}))
    assert outcomes(worker.run_once(NOW))[1] == RETRY
    attempts, next_check_at, *_ = stored(conn, 1)
    assert attempts == 1
    assert timedelta(seconds=48) <= next_check_at - NOW <= timedelta(seconds=72)
    assert worker.run_once(NOW + timedelta(seconds=30)) == []
    assert outcomes(worker.run_once(NOW + timedelta(minutes=2))) == {1: SENT}


def test_a_bad_address_is_not_tried_again(conn):
    server = MailServer({1: [NO_MAILBOX]})
    worker = make_worker(conn, server)
    assert outcomes(worker.run_once(NOW))[1] == GIVE_UP
    _, next_check_at, sent_at, failed_at, last_error = stored(conn, 1)
    assert (next_check_at, sent_at, failed_at) == (None, None, NOW)
    assert "No such user" in last_error
    assert conn.execute("SELECT body FROM emails WHERE id = 1").fetchone()[0]  # Kept so someone can fix it.
    worker.run_once(NOW + timedelta(days=1))
    assert server.tried.count(1) == 1


def test_it_gives_up_after_the_last_attempt(conn):
    server = MailServer({1: [BUSY] * 20})
    worker = make_worker(conn, server)
    results = [outcomes(worker.run_once(NOW + timedelta(hours=2 * n))).get(1) for n in range(MAX_ATTEMPTS + 2)]
    assert results == [RETRY] * (MAX_ATTEMPTS - 1) + [GIVE_UP, None, None]


def test_a_rejected_login_pauses_everything_and_costs_no_attempts(conn):
    server = MailServer({email_id: [BAD_LOGIN] for email_id in range(1, 6)})
    worker = make_worker(conn, server)
    assert list(outcomes(worker.run_once(NOW)).values()) == [PAUSE]
    assert len(server.tried) == 1  # The other four never reach the server.
    assert all(stored(conn, email_id)[:2] == (0, NOW + PAUSE_FOR) for email_id in range(1, 6))

    # An email that becomes due during the pause has to wait as well.
    conn.execute("UPDATE emails SET next_check_at = %s WHERE id = 7", (NOW,))
    assert worker.run_once(NOW + PAUSE_FOR / 2) == []
    server.errors.clear()
    assert set(outcomes(worker.run_once(NOW + PAUSE_FOR))) == {1, 2, 3, 4, 5, 7}


def test_a_crashed_workers_emails_come_back(conn):
    claimed = claim_due(conn, NOW, limit=10)  # Claimed, and then the worker stops.
    assert len(claimed) == 5
    worker = make_worker(conn, MailServer())
    assert worker.run_once(NOW + CLAIM_FOR / 2) == []
    assert len(worker.run_once(NOW + CLAIM_FOR)) == 5


def test_an_email_that_keeps_crashing_the_worker_is_stopped(conn):
    for n in range(MAX_ATTEMPTS):
        claim_due(conn, NOW + CLAIM_FOR * n, limit=10)
    server = MailServer()
    results = make_worker(conn, server).run_once(NOW + CLAIM_FOR * MAX_ATTEMPTS)
    assert set(outcomes(results).values()) == {GIVE_UP}
    assert server.tried == []


def test_a_slow_worker_cannot_undo_a_newer_attempt(conn):
    """The first worker's claim runs out while it waits, and a second worker sends the email."""
    second = make_worker(conn, MailServer())

    def slow_server(email):
        second.run_once(NOW + CLAIM_FOR)
        raise BUSY

    make_worker(conn, slow_server, batch=1).run_once(NOW)
    assert all(stored(conn, email_id)[2] for email_id in range(1, 6))
    assert all(stored(conn, email_id)[1] is None for email_id in range(1, 6))


def test_several_workers_never_share_an_email(conn):
    set_up(conn, total=300, due=300, body_kb=1)
    server = MailServer()

    def drain(_):
        with psycopg.connect(DATABASE_URL, options="-c search_path=email_queue_benchmark") as own:
            worker = make_worker(own, server, batch=7)
            while worker.run_once(NOW):
                pass

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(drain, range(4)))
    assert Counter(server.tried) == Counter(range(1, 301))


def test_claiming_uses_the_index(conn):
    set_up(conn, total=5000, due=5, body_kb=1)
    plan = conn.execute(
        "EXPLAIN SELECT id FROM emails WHERE next_check_at <= %s ORDER BY next_check_at LIMIT 20 FOR UPDATE SKIP LOCKED",
        (NOW,),
    ).fetchall()
    assert any("emails_next_check" in row[0] for row in plan)
