#!/usr/bin/env python3
"""Child process: logs signals with timestamps and exits 0 on SIGTERM."""

import os
import signal
import sys
import time
from datetime import datetime, timezone


def ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_handler(sig_name: str, should_exit: bool):
    def handler(signum, frame):
        print(f"[{ts()}] child PID={os.getpid()} received {sig_name}", flush=True)
        if should_exit:
            sys.exit(0)
    return handler


signal.signal(signal.SIGINT, make_handler("SIGINT", should_exit=False))
signal.signal(signal.SIGTERM, make_handler("SIGTERM", should_exit=True))

print(f"[{ts()}] child PID={os.getpid()} started", flush=True)

start = time.monotonic()
tick = 0
while True:
    time.sleep(1)
    tick += 1
    if tick % 10 == 0:
        uptime = int(time.monotonic() - start)
        print(f"[{ts()}] child PID={os.getpid()} running (uptime {uptime}s)", flush=True)
