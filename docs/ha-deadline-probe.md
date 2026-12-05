# Synthetic Home Assistant Deadline Probe

The existing synchronous reader's five-second socket timeout is not a total
deadline: `slow_home_assistant_probe.py` reproduced a 26-byte loopback response
taking over six seconds. `isolated_ha_probe.py` explores a different mechanism
on Windows: a test-owned Job Object wrapper starts a separate Python worker,
and the parent kills the wrapper after a deadline if its child has not returned.
Only a server created on `127.0.0.1`, fixed synthetic bytes and a synthetic
token are used. No physical device, real Home Assistant, chat or user database
is contacted. The request selector and port travel through stdin, not argv;
the token is a synthetic constant in the worker.

On one local Windows run with Python 3.12.13, the direct small-response mean of
three requests was 62.7 ms. The isolated small responses took 625, 578 and
578 ms including spawn; one isolated 1-MiB response took 672 ms. A slowly
dripped 26-byte response was reported as timeout 3000 ms after spawn, and the
parent waited for its wrapper to exit. These are exploratory observations, not
latency guarantees or measurements of a real network or phone.
An earlier local run before the reply-shape assertion gave 73.0 ms direct,
640/641/562 ms isolated small, 844 ms isolated 1 MiB, and the same three-second
slow-response timeout. Its timing is retained as a separate observation.
Independent reproduction at `9d2e9cd` reported 62.3 ms direct, 656/907/640 ms
isolated small, 610 ms isolated 1 MiB, and a slow-response timeout 3015 ms
after spawn; the three test-owned Job Object tests passed. These remain
measurements on this host and synthetic fixtures, not a general benchmark.

The deadline starts after `Popen` returns, includes worker startup and response
handling, and cannot bound process creation or an OS-level kill failure. The
test-owned Job Object's cleanup was tested separately on synthetic children;
this probe observes wrapper completion, not a handle to every descendant.
Windows job assignment can fail under other host policies. The existing sync
reader and production phone path are unchanged.

The worker bounds its own encoded output; the parent checks size before base64
decoding. However `communicate()` buffers stdout before the parent's size
check, so this is not a hard memory bound against a faulty or compromised
worker. Its large test is 1 MiB, not the maximum response; peak memory is not
measured. This prototype must not be used for real credentials or devices, and
is not proposed as a production fix without bounded IPC, cancellation/error
review, cross-platform support and representative performance measurements.

Reproduce only on Windows from the repository root:

```powershell
$env:PYTHONPATH = '.'
& .\.venv\Scripts\python.exe -B experiments/isolated_ha_probe.py
```

Python documents that a `communicate` timeout alone does not kill its child:
https://docs.python.org/3.12/library/subprocess.html#subprocess.Popen.communicate
(accessed 2026-12-06). The experiment explicitly kills its owned wrapper and
waits, but does not claim that cleanup succeeds after an OS error.
