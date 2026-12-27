"""Time both queue checks as the number of stored emails grows, then measure the sent history."""
import argparse
import os
import time
from datetime import datetime, timezone
from statistics import median

import psycopg

from queue_checks import read_due, read_everything, set_up

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://benchmark:benchmark@127.0.0.1:55432/benchmark"
)
CHECKS_PER_DAY = 24 * 60 * 60 // 30  # One check every 30 seconds.
CHECKS = [("Read everything", read_everything), ("Read what’s due", read_due)]


def megabytes(rows):
    """Count the text the worker receives. Protocol overhead is left out."""
    return sum(len(value.encode()) for row in rows for value in row if isinstance(value, str)) / 1e6


def compare(conn, runs):
    now = datetime.now(timezone.utc)
    found = [sorted(row[0] for row in check(conn, now)[0]) for _, check in CHECKS]
    if found[0] != found[1]:
        raise RuntimeError("The two checks found different emails")

    # The comparison above warmed the cache. Alternate the checks so background load affects both.
    timings = {name: [] for name, _ in CHECKS}
    for _ in range(runs):
        for name, check in CHECKS:
            start = time.perf_counter()
            check(conn, now)
            timings[name].append((time.perf_counter() - start) * 1000)
    for name, check in CHECKS:
        rows = check(conn, now)[1]
        yield name, len(rows), megabytes(rows), median(timings[name])


def history_size(conn, total, body_kb, keep_bodies):
    """Fill the table with sent emails and return its size on disk in MB."""
    set_up(conn, total, due=0, body_kb=body_kb)
    conn.execute("UPDATE emails SET sent_at = now(), next_check_at = NULL")
    if not keep_bodies:
        conn.execute("UPDATE emails SET body = NULL")
    conn.commit()
    conn.autocommit = True
    conn.execute("VACUUM FULL emails")  # Give the space from old row versions back to the disk.
    conn.autocommit = False
    size = conn.execute("SELECT pg_total_relation_size('emails')").fetchone()[0] / 1e6
    conn.commit()
    return size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="10,1000,10000", help="stored emails, separated by commas")
    parser.add_argument("--runs", type=int, default=20, help="timed runs per check")
    parser.add_argument("--body-kb", type=int, default=5, help="size of each email body in KB")
    args = parser.parse_args()

    with psycopg.connect(DATABASE_URL) as conn:
        print("| Stored emails | Check | Emails read | Data read | Median time | Data read per day |")
        print("| ---: | --- | ---: | ---: | ---: | ---: |")
        for size in map(int, args.sizes.split(",")):
            set_up(conn, size, body_kb=args.body_kb)
            for name, count, size_mb, ms in compare(conn, args.runs):
                print(f"| {size:,} | {name} | {count:,} | {size_mb:.2f} MB | {ms:.1f} ms "
                      f"| {size_mb * CHECKS_PER_DAY / 1000:,.2f} GB |")

        print("\n| Sent emails | Bodies kept | Bodies removed |")
        print("| ---: | ---: | ---: |")
        for size in map(int, args.sizes.split(",")):
            kept, removed = (history_size(conn, size, args.body_kb, keep) for keep in (True, False))
            print(f"| {size:,} | {kept:.2f} MB | {removed:.2f} MB |")


if __name__ == "__main__":
    main()
