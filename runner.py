"""Run one outbox pass under a lock, for a scheduler (systemd timer, cron) to call.

    python3 runner.py --db /var/lib/claims/ledger.db --gateway simulated --gateway-db gateway.db

Each run takes an exclusive lock on <db>.worker.lock, does one pass with OutboxWorker, prints
a JSON summary and exits. If another run holds the lock, this run does nothing and exits 0
with "skipped", so overlapping timer firings cannot send the same delivery twice. The lock is
released by the operating system if the process dies, so a crash does not leave it held.

The lock uses fcntl.flock, so this runner is for Linux and macOS.

Exit codes: 0 ran or skipped, 2 bad arguments or an unsupported gateway.

Only the simulated gateway is wired in. A production gateway adapter does not exist yet (see
docs/REMAINING.md, B2), so this entry point cannot send to a real clearinghouse.
"""
import argparse
import fcntl
import json
import os
import sys
import time

from claims import Ledger, SimulatedClearinghouse
from worker import OutboxWorker


def lock_path_for(db_path):
    return db_path + ".worker.lock"


def run_pass(ledger, gateway, *, lock_path, max_attempts=5, clock=time.time):
    """Do one worker pass if no other pass holds the lock. Returns the pass report."""
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"skipped": "another worker pass holds the lock"}
        return OutboxWorker(ledger, gateway, max_attempts=max_attempts, clock=clock).run_once()
    finally:
        os.close(fd)  # closing the descriptor releases the lock


GATEWAYS = {"simulated": SimulatedClearinghouse}


def main(argv=None, *, out=sys.stdout, err=sys.stderr):
    parser = argparse.ArgumentParser(description="Run one outbox pass under a lock.")
    parser.add_argument("--db", required=True, help="ledger database file")
    parser.add_argument("--gateway", required=True, choices=sorted(GATEWAYS))
    parser.add_argument("--gateway-db", required=True, help="gateway database file")
    parser.add_argument("--max-attempts", type=int, default=5)
    args = parser.parse_args(argv)

    if args.max_attempts < 1:
        print("--max-attempts must be at least 1", file=err)
        return 2

    ledger = Ledger(args.db)
    gateway = GATEWAYS[args.gateway](args.gateway_db)
    try:
        report = run_pass(ledger, gateway, lock_path=lock_path_for(args.db),
                          max_attempts=args.max_attempts)
    finally:
        ledger.db.close()
        gateway.db.close()
    print(json.dumps(report, sort_keys=True), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
