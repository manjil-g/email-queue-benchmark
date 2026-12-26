# Email queue benchmark

A background worker wakes up every 30 seconds and asks one question. **Are any emails due?**

I [fixed a worker at Dodgems & Floss](https://manjilghale.com/#work/email-worker) that answered it by reading every email in full. Most services handled around 10 emails a day, so nobody would notice. One could add thousands.

That code is private, so I built this small PostgreSQL version from scratch to show the idea. Every email in it is made up.

## Results

| Stored emails | Check | Emails read | Data read | Median time | Data read per day |
| ---: | --- | ---: | ---: | ---: | ---: |
| 10 | Read everything | 10 | 0.05 MB | 0.5 ms | 0.15 GB |
| 10 | Read what’s due | 5 | 0.03 MB | 0.4 ms | 0.07 GB |
| 1,000 | Read everything | 1,000 | 5.15 MB | 20.6 ms | 14.84 GB |
| 1,000 | Read what’s due | 5 | 0.03 MB | 0.7 ms | 0.07 GB |
| 10,000 | Read everything | 10,000 | 51.54 MB | 214.3 ms | 148.43 GB |
| 10,000 | Read what’s due | 5 | 0.03 MB | 0.6 ms | 0.07 GB |

At 10 emails you can’t tell the two apart. At 10,000 the first check reads about 50 MB to find five emails, while the second still reads only those five.

I ran this on an Apple M5 Pro with PostgreSQL 18 in Docker. Each time is the median of 20 runs. The daily figure multiplies one check by the 2,880 that happen in a day. These numbers describe this benchmark. They aren’t measurements from the production system.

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

## The trade-off

`next_check_at` repeats something the table already knows, so it can go stale. If code changes `send_at` and forgets `next_check_at`, a due email gets missed. The slower check would have found it.

`mark_sent` and `reschedule` update both in one statement to avoid that. [One of the tests](./tests/test_queue_checks.py) shows what happens without them.

## Run it

You’ll need Docker and Python 3.11 or later.

```sh
docker compose up -d --wait
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python benchmark.py
```

Try other sizes with `--sizes 10,50000`, or bigger emails with `--body-kb 20`. The database uses port 55432 and the benchmark only touches its own `email_queue_benchmark` schema.

Run the tests with `.venv/bin/python -m pytest -q`. Remove the database with `docker compose down`.

## What it leaves out

There’s one worker, and nothing gets sent. Retries, batches and several workers sharing a queue would each need their own tests.
