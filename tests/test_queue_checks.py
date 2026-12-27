from datetime import datetime, timedelta, timezone

from queue_checks import mark_sent, read_due, read_everything, reschedule, set_up

NOW = datetime.now(timezone.utc)


def ids(rows):
    return sorted(row[0] for row in rows)


def test_both_checks_find_the_same_emails(conn):
    slow, everything = read_everything(conn, NOW)
    fast, fetched = read_due(conn, NOW)
    assert ids(slow) == ids(fast) == [1, 2, 3, 4, 5]
    assert len(everything) == 50
    assert len(fetched) == 5


def test_an_empty_queue_reads_nothing(conn):
    set_up(conn, total=0, due=0)
    assert read_everything(conn, NOW)[0] == read_due(conn, NOW)[0] == []


def test_a_sent_email_is_not_picked_up_again(conn):
    mark_sent(conn, 1, NOW)
    assert ids(read_everything(conn, NOW)[0]) == ids(read_due(conn, NOW)[0]) == [2, 3, 4, 5]


def test_a_sent_email_keeps_its_details_but_not_its_body(conn):
    mark_sent(conn, 1, NOW)
    row = conn.execute("SELECT recipient, subject, body, sent_at FROM emails WHERE id = 1").fetchone()
    assert row == ("person1@example.com", "Message 1", None, NOW)


def test_a_rescheduled_email_waits_for_its_new_time(conn):
    later = NOW + timedelta(hours=1)
    reschedule(conn, 1, later)
    assert ids(read_due(conn, NOW)[0]) == [2, 3, 4, 5]
    assert ids(read_due(conn, later)[0]) == [1, 2, 3, 4, 5]


def test_a_stale_next_check_hides_a_due_email(conn):
    """The cost of the faster check: send_at and next_check_at have to change together."""
    conn.execute("UPDATE emails SET send_at = %s WHERE id = 7", (NOW - timedelta(minutes=1),))
    assert 7 in ids(read_everything(conn, NOW)[0])
    assert 7 not in ids(read_due(conn, NOW)[0])


def test_the_faster_check_uses_its_index(conn):
    set_up(conn, total=5000, due=5, body_kb=1)
    plan = conn.execute("EXPLAIN SELECT id FROM emails WHERE next_check_at <= %s", (NOW,)).fetchall()
    assert any("emails_next_check" in row[0] for row in plan)
