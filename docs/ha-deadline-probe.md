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

`bounded_ha_probe.py` is a separate experimental parent that reads stdout in
chunks instead of `communicate`. Its own bytearray stops at the configured
limit plus one byte; this is not a bound on process RSS or on the internal
`StreamReader` and pipe buffers. On one local run, the 26-byte and 1-MiB
synthetic replies passed, a slow reply timed out after 3015 ms from spawn,
and an oversized writer was rejected with 65,537 bytes collected against a
65,536-byte limit. Two focused local tests covered the size boundary and
repeated cancellation during mock cleanup. Independent review of `040a9ac`
passed both tests and reproduced the loopback probe: small 656 ms, 1 MiB
750 ms, slow timeout 3016 ms and overflow at 65,537 bytes. Additional fake
process probes covered cancellation of `isolated` plus three repeated cancels,
no partial body on overflow, and surfaced kill/wait errors. An initial custom
fixture accidentally blocked `wait` after kill; its corrected run is the one
reported here. These are not measurements of actual phone or HA behavior.

The async timeout covers waiting on pipes and the wrapper after process spawn;
it cannot preempt synchronous JSON/base64 decoding, process creation, or
an OS cleanup failure. A failed kill or wait is an error, not proof that all
descendants exited. This experiment does not change the production HA reader.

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
