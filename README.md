# Use `shell: python` for graceful job cancellation in GitHub Actions

If your CI step spawns a child process and needs to shut it down cleanly on timeout or
cancellation, use `shell: python` — not `shell: bash`. Bash defers signal traps until its
foreground child exits, which means the child never gets the signal and everything is
force-killed. Python signal handlers fire immediately, even mid-wait, letting you forward
signals to children and give them time to clean up.

A `shell: python` step can receive SIGINT and SIGTERM on timeout or cancellation and
forward those signals to child processes it has spawned. The pattern is very short.

**Single child:**
```python
child = subprocess.Popen([...])

def _forward(signum, frame):
    try: os.kill(child.pid, signum)
    except ProcessLookupError: pass

signal.signal(signal.SIGINT, _forward)
signal.signal(signal.SIGTERM, _forward)
sys.exit(child.wait())
```

**Multiple children, run serially** — reassigning `child` before each `Popen` is enough
because Python resolves the name at the time the handler is called:
```python
child = None

def _forward(signum, frame):
    if child is not None:
        try: os.kill(child.pid, signum)
        except ProcessLookupError: pass

signal.signal(signal.SIGINT, _forward)
signal.signal(signal.SIGTERM, _forward)

child = subprocess.Popen(["first", ...])
child.wait()
child = subprocess.Popen(["second", ...])
child.wait()
```

> **Prerequisite: Python must be the top-level process of the step.**
> The runner delivers SIGINT and SIGTERM to the top-level process only. Two ways to
> achieve this:
>
> 1. **`shell: python`** — Python is the step interpreter; it is the top-level process by definition.
> 2. **`exec` inside a bash step** — replace the bash process with Python using `exec`:
>    ```yaml
>    - run: exec python my_script.py
>    ```
>    A plain `python my_script.py` (without `exec`) leaves bash as the top-level process.
>    Bash receives the signals and defers them (see [Why `shell: bash` can't do this](#why-shell-bash-cant-do-this)),
>    and Python sees nothing.

---

## How GitHub Actions cancels a running step

When a step times out or is cancelled, the Actions runner
([source](https://github.com/orgs/community/discussions/26311#discussioncomment-3251359)):

1. Sends **SIGINT** to the **top-level process only** (not the whole process tree)
2. Waits up to **7,500 ms** for it to exit
3. Sends **SIGTERM** to the top-level process only
4. Waits up to **2,500 ms** for it to exit
5. Force-kills the entire process tree (SIGKILL or equivalent)

Signals are not propagated to child processes automatically. The main process must
explicitly forward them via `os.kill(child.pid, signum)`.

Python signal handlers fire on the main thread at the next bytecode boundary, or when a
blocking syscall is interrupted by EINTR. Python then runs the pending handler and
automatically retries the syscall (PEP 475), so `child.wait()` resumes seamlessly after
the handler returns. No polling, no threads, no workarounds needed.

### Why `shell: bash` can't do this

The typical instinct is a `trap` in bash, but it
[doesn't work](https://github.com/ringerc/github-actions-signal-handling-demo?tab=readme-ov-file#why-child-process-tasks-dont-get-a-chance-to-clean-up-on-job-cancel).
When bash is waiting on a foreground command, it defers any `trap` until that command
exits. The foreground command never exits because it never received the signal (bash didn't
forward it). So bash does nothing, the grace period expires, SIGTERM is again deferred,
and 2,500 ms later SIGKILL destroys everything. This is documented behavior, not a bug.

Python doesn't have this problem because signal handlers are independent of whatever the
main thread is blocked on.

---

## Verified by experiment

### Single child

The workflow [`.github/workflows/test-minimal-signal-handling.yml`](.github/workflows/test-minimal-signal-handling.yml)
runs the single-child pattern with `timeout-minutes: 1`. The child emits a heartbeat
every 10 seconds, logs any signal it receives, ignores SIGINT, and exits 0 on SIGTERM.

Annotated log from a run on 2026-02-27:

```
20:07:39  main PID=2074 started child PID=2075
20:07:39  child PID=2075 started
20:07:49  child PID=2075 running (uptime 10s)
20:07:59  child PID=2075 running (uptime 20s)
20:08:09  child PID=2075 running (uptime 30s)
20:08:19  child PID=2075 running (uptime 40s)
20:08:29  child PID=2075 running (uptime 50s)

20:08:38.941130  main PID=2074 received SIGINT          ← runner fires at 1-min mark
20:08:38.941233  child PID=2075 received SIGINT          ← main forwarded it (97 µs gap)

                 ... 7,503 ms grace period — child still running, ignoring SIGINT ...

20:08:39.054875  child PID=2075 running (uptime 60s)    ← heartbeat; child.wait() doesn't read stdout

20:08:46.443984  main PID=2074 received SIGTERM         ← runner fires SIGTERM
20:08:46.444334  child PID=2075 received SIGTERM        ← main forwarded it; child exits 0
```

The SIGINT interrupted `child.wait()` mid-syscall. The handler ran, forwarded the signal,
and returned — then `child.wait()` resumed. The child's SIGTERM line is present in the
log because with no pipes involved, the child writes directly to the runner's log capture;
there is no buffer to lose.

### Serial children

The workflow [`.github/workflows/test-serial-signal-handling.yml`](.github/workflows/test-serial-signal-handling.yml)
uses the `child = None` pattern to run two children back-to-back. The first child is
configured to exit on SIGINT; the second uses the default (exit on SIGTERM). The handler
has no logging — it only calls `os.kill`.

Annotated log from a run on 2026-02-27:

```
20:47:53  starting first child (exits on SIGINT)
20:47:53  child PID=2064 started
20:48:03  child PID=2064 running (uptime 10s)
20:48:13  child PID=2064 running (uptime 20s)
20:48:23  child PID=2064 running (uptime 30s)
20:48:33  child PID=2064 running (uptime 40s)
20:48:43  child PID=2064 running (uptime 50s)

20:48:53.385097  child PID=2064 received SIGINT          ← main forwarded SIGINT; first child exits
20:48:53.389891  first child exited with code 0
20:48:53.389919  starting second child (exits on SIGTERM) ← child reassigned; handler now targets PID=2095

20:48:53.406211  child PID=2095 started

                 ... 7,482 ms grace period ...

20:49:00.888191  child PID=2095 received SIGTERM         ← main forwarded SIGTERM; second child exits
20:49:00.892340  second child exited with code 0
```

The handler forwarded SIGINT to the first child (PID 2064). That child exited, `child.wait()`
returned, and `child` was immediately reassigned to the second process (PID 2095). When
SIGTERM arrived 7.5 seconds later, the handler looked up `child` by name and found the
second process — confirming that Python resolves the global name at call time. The second
child was only running for about 7.5 seconds before SIGTERM arrived and it exited cleanly.

---

## Key findings

**Signals are delivered — and handlers fire immediately.** In both the single-child and
serial-child experiments, the runner sent SIGINT and SIGTERM exactly as documented and
the handler ran before the next heartbeat line arrived.

**`child.wait()` is safely interrupted.** In the single-child experiment, SIGINT hit
mid-`child.wait()`. Python ran the handler via EINTR and retried the wait. The child kept
running until it decided to exit on SIGTERM ~7.5s later. The same EINTR behaviour applies
when the main thread is blocked on reading a pipe — confirmed in a separate experiment
([`.github/workflows/test-blocking-io-signal-handling.yml`](.github/workflows/test-blocking-io-signal-handling.yml))
where the main thread blocked on `for line in child.stdout:` with no background threads.

**Signal forwarding is essentially instantaneous.** In the single-child experiment, the
gap between the main process logging a received signal and the child logging the same
signal was ~100 µs. The handler runs and calls `os.kill` before the next line of the log.

**The child has nearly all of the 2,500 ms after SIGTERM.** In the single-child experiment, the child
exited in 4 ms. In a real workload — flushing a database write, checkpointing state —
that window matters. Forwarding immediately in the handler gives the child almost the
entire 2,500 ms budget; the small overhead is the time for the main process to forward
the signal and complete any cleanup after the child exits.

**No threads are required for signal delivery.** Both the single-child and serial-child
experiments use no threads and signals were delivered correctly. See
[`.github/workflows/test-signal-handling.yml`](.github/workflows/test-signal-handling.yml)
for a threaded variant that reads the child's stdout and stderr on separate background
threads.

**If you open a pipe to the child, drain it to EOF before exiting.** Spawning a child with
`stdout=subprocess.PIPE` (or `stderr=PIPE`) creates a kernel buffer between the child and
your process. Any output the child writes while that buffer has no active reader is not
lost immediately — it queues in the buffer — but if your process exits before reading it,
it's gone. This happened in the blocking-IO experiment
([`.github/workflows/test-blocking-io-signal-handling.yml`](.github/workflows/test-blocking-io-signal-handling.yml)):
the main thread broke out of its read loop on SIGINT, leaving the pipe unread. When the
child later wrote its "received SIGTERM" line before exiting, no one was reading the pipe
and that output was silently discarded. The single-child and serial-child experiments
sidestep this entirely — the child inherits parent stdio, writes directly to the runner's
log capture, and there is no buffer to lose. If you do use pipes, read them to EOF before
your process exits.
