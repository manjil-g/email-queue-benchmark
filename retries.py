"""Decide what happens after an email fails to send."""
import random
import smtplib
from datetime import timedelta

SENT, RETRY, GIVE_UP, PAUSE = "sent", "try again", "give up", "pause"

SLOW_DOWN = 421
LOGIN_NEEDED = {530, 534, 535}


def what_next(error):
    """Work out whether the problem is the moment, the email or our whole account."""
    code = reply_code(error)
    if isinstance(error, smtplib.SMTPAuthenticationError) or code == SLOW_DOWN or code in LOGIN_NEEDED:
        return PAUSE  # Every other email would fail too, and more attempts could get the account blocked.
    if code and code >= 500:
        return GIVE_UP  # A permanent refusal, such as an address that doesn't exist.
    if isinstance(error, OSError):
        return RETRY  # Timeouts, dropped connections and temporary refusals.
    return GIVE_UP  # A bug in our own code. Waiting won't fix it.


def reply_code(error):
    """Find the mail server's three-digit reply, if it gave one."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return next(iter(error.recipients.values()))[0]
    return getattr(error, "smtp_code", None)


def wait_before_retry(attempt, spread=0.2):
    """Double the wait each time, up to an hour. The spread stops failed emails returning all at once."""
    minutes = min(2 ** (attempt - 1), 60)
    return timedelta(minutes=minutes * random.uniform(1 - spread, 1 + spread))
