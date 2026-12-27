import smtplib
from datetime import timedelta

import pytest

from retries import GIVE_UP, PAUSE, RETRY, wait_before_retry, what_next


@pytest.mark.parametrize(
    "error, expected",
    [
        (smtplib.SMTPDataError(451, b"Local error, try again"), RETRY),
        (smtplib.SMTPServerDisconnected("Connection closed"), RETRY),
        (TimeoutError("timed out"), RETRY),
        (smtplib.SMTPRecipientsRefused({"a@example.com": (450, b"Mailbox busy")}), RETRY),
        (smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"No such user")}), GIVE_UP),
        (smtplib.SMTPDataError(554, b"Message rejected"), GIVE_UP),
        (KeyError("name"), GIVE_UP),  # A bug in our code. Waiting won't fix it.
        (smtplib.SMTPAuthenticationError(535, b"Bad username or password"), PAUSE),
        (smtplib.SMTPAuthenticationError(454, b"Too many login attempts"), PAUSE),
        (smtplib.SMTPSenderRefused(530, b"Authentication required", "us@example.com"), PAUSE),
        (smtplib.SMTPConnectError(421, b"Too many messages, slow down"), PAUSE),
    ],
)
def test_the_error_decides_what_happens_next(error, expected):
    assert what_next(error) == expected


def test_waits_double_up_to_an_hour():
    waits = [wait_before_retry(attempt, spread=0) for attempt in (1, 2, 3, 4, 20)]
    assert waits == [timedelta(minutes=minutes) for minutes in (1, 2, 4, 8, 60)]


def test_waits_are_spread_out():
    """Emails that fail together shouldn't all come back together."""
    waits = {wait_before_retry(3) for _ in range(50)}
    assert len(waits) > 1
    assert all(timedelta(minutes=3.2) <= wait <= timedelta(minutes=4.8) for wait in waits)
