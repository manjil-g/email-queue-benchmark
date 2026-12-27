# Email queue benchmark

A background worker wakes up every 30 seconds and asks one question. **Are any emails due?**

I [fixed a worker at Dodgems & Floss](https://manjilghale.com/work/email-worker/) that answered it by reading every email in full. Most services handled around 10 emails a day, so nobody would notice. One could add thousands.

That code is private, so I built this small PostgreSQL version from scratch to show the ideas. It compares the two ways of checking, then uses the faster one in a worker that copes with failures. Every email in it is made up.

| File | What’s in it |
| --- | --- |
| [`queue_checks.py`](./queue_checks.py) | Both ways of finding due emails |
| [`worker.py`](./worker.py) | Claims a batch, sends it and records what happened |
| [`retries.py`](./retries.py) | Decides whether to try again, give up or pause |
| [`benchmark.py`](./benchmark.py) | Produces the results below |
| [`demo.py`](./demo.py) | Shows the worker dealing with errors, without sending anything |

## Results

| Stored emails | Check | Emails read | Data read | Median time | Data read per day |
| ---: | --- | ---: | ---: | ---: | ---: |
| 10 | Read everything | 10 | 0.05 MB | 0.4 ms | 0.15 GB |
| 10 | Read what’s due | 5 | 0.03 MB | 0.3 ms | 0.07 GB |
| 1,000 | Read everything | 1,000 | 5.15 MB | 22.4 ms | 14.84 GB |
| 1,000 | Read what’s due | 5 | 0.03 MB | 0.6 ms | 0.07 GB |
| 10,000 | Read everything | 10,000 | 51.54 MB | 244.9 ms | 148.43 GB |
| 10,000 | Read what’s due | 5 | 0.03 MB | 0.7 ms | 0.07 GB |

At 10 emails you can’t tell the two apart. At 10,000 the first check reads about 50 MB to find five emails, while the second still reads only those five.

The worker also removes the body once an email has been sent. That keeps a record of who was emailed and when, in far less space.

| Sent emails | Bodies kept | Bodies removed |
| ---: | ---: | ---: |
| 10 | 0.11 MB | 0.04 MB |
| 1,000 | 6.41 MB | 0.17 MB |
| 10,000 | 63.64 MB | 1.36 MB |

I ran this on an Apple M5 Pro with PostgreSQL 18 in Docker. Each time is the median of 20 runs. The daily figure multiplies one check by the 2,880 that happen in a day. How much space you save depends on the size of the bodies, which are 5 KB here. These numbers describe this benchmark. They aren’t measurements from the production system.

## The two checks

**Read everything** loads each email, including its body, then decides in Python whether it’s due.

```sql
SELECT id, recipient, subject, body, send_at, sent_at FROM emails;
```

**Read what’s due** stores the next time each email needs checking and lets an index find the right ones.

```sql
SELECT id, recipient, subject, body, send_at, sent_at FROM emails
WHERE next_check_at <= now();
```

A sent email has no next check, so it stays out of the index. The history can keep growing without slowing the worker down.

## When sending fails

The worker reads the mail server’s reply to work out where the problem is.

| Problem | Example | What the worker does |
| --- | --- | --- |
| The moment | A timeout, or “try again later” | Tries again after 1, 2, 4 and then 8 minutes. It gives up after five attempts. |
| The email | An address that doesn’t exist | Gives up straight away and keeps the error for a person to look at. |
| The account | A rejected login, or “slow down” | Pauses all sending for 30 minutes. More attempts could get the account blocked. |

Each wait varies by up to 20%, so emails that failed together don’t all come back together. A pause doesn’t use up an attempt, because the email wasn’t at fault.

Retries needed no extra scheduling. They move `next_check_at` later, and the same query finds the email when it’s time. Claiming a batch works that way too. The worker moves those emails five minutes ahead before sending, so another worker won’t pick them up. If it crashes, they become due again by themselves.

Here’s `demo.py` sending six emails on a bad day:

```text
00:00  email 1  attempt 1  sent
00:00  email 2  attempt 1  try again
00:00  email 3  attempt 1  give up
00:00  email 4  attempt 1  sent
00:00  email 5  attempt 1  pause
30:00  email 2  attempt 2  try again
30:00  email 5  attempt 1  sent
30:00  email 6  attempt 1  sent
32:16  email 2  attempt 3  sent
```

## The trade-offs

**The stored time can go stale.** `next_check_at` repeats something the table already knows. If code changes `send_at` and forgets `next_check_at`, a due email gets missed. The slower check would have found it. `mark_sent` and `reschedule` update both in one statement to avoid that, and [one of the tests](./tests/test_queue_checks.py) shows what happens without them.

**An email could be sent twice.** If the worker crashes after the mail server accepts an email but before the database records it, the email is sent again when the claim runs out. The other choice is to record it first and risk never sending it. For most emails, a rare duplicate is better than silence.

## Run it

You’ll need Docker and Python 3.11 or later.

```sh
docker compose up -d --wait
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python benchmark.py
.venv/bin/python demo.py
```

Try other sizes with `--sizes 10,50000`, or bigger emails with `--body-kb 20`. The database uses port 55432 and everything stays in its own `email_queue_benchmark` schema.

Run the tests with `.venv/bin/python -m pytest -q`. Remove the database with `docker compose down`.

## What it leaves out

- **Real sending.** The worker takes any function that sends an email, and the tests use a pretend mail server.
- **Hourly and daily limits.** It leaves a gap between emails and limits each batch, but it doesn’t count towards a provider’s quota.
- **A shared pause.** Each worker pauses by itself. Several workers on one mail account would need to store the pause in the database.
