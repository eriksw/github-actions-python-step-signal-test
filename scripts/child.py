#!/usr/bin/env python3
"""Child process: logs signals with timestamps.

Exits on SIGTERM by default. Pass signal names as positional args to override,
e.g. `child.py SIGINT` to exit on SIGINT instead.
"""

import os
import signal
import sys
import time
from datetime import datetime, timezone


def ts() -> str:
    return datetime.now(timezone.utc).isoformat()


exit_on = set(sys.argv[1:]) if len(sys.argv) > 1 else {"SIGTERM"}


def make_handler(sig_name: str):
    def handler(signum, frame):
        print(f"[{ts()}] child PID={os.getpid()} received {sig_name}", flush=True)
        if sig_name in exit_on:
            sys.exit(0)
    return handler


signal.signal(signal.SIGINT, make_handler("SIGINT"))
signal.signal(signal.SIGTERM, make_handler("SIGTERM"))

print(f"[{ts()}] child PID={os.getpid()} started", flush=True)

start = time.monotonic()
tick = 0
while True:
    time.sleep(1)
    tick += 1
    if tick % 10 == 0:
        uptime = int(time.monotonic() - start)
        print(f"[{ts()}] child PID={os.getpid()} running (uptime {uptime}s)", flush=True)
