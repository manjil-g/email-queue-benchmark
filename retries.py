"""Decide what happens after an email fails to send."""
import random
import smtplib
from datetime import timedelta

SENT, RETRY, GIVE_UP, PAUSE = "sent", "try again", "give up", "pause"

ACCOUNT_CODES = {421, 530, 534, 535}  # "Slow down", then three ways of refusing a login.


def what_next(error):
    """Is the problem the moment, this email or our whole account?"""
    code = reply_code(error)
    if code in ACCOUNT_CODES or isinstance(error, smtplib.SMTPAuthenticationError):
        # Every other email would fail too, and more attempts could get us blocked.
        return PAUSE
    if code and code >= 500:
        # A permanent refusal, such as an address that doesn't exist.
        return GIVE_UP
    if isinstance(error, OSError):
        # Timeouts, dropped connections and temporary refusals.
        return RETRY
    # A bug in our own code. Waiting won't fix it.
    return GIVE_UP


def reply_code(error):
    """Find the mail server's three-digit reply, if it gave one."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return next(iter(error.recipients.values()))[0]
    return getattr(error, "smtp_code", None)


def wait_before_retry(attempt, spread=0.2):
    """Double the wait each time, up to an hour. The spread stops failed emails returning all at once."""
    minutes = min(2 ** (attempt - 1), 60)
    return timedelta(minutes=minutes * random.uniform(1 - spread, 1 + spread))
