# Networking

Moved out of `AGENTS.md` on 2026-11-14, unchanged, so that file stays short
enough to read every session. `AGENTS.md` keeps the rules; this has the
reasons and the detail.

`pyguara.net` is opt-in: a single-player game imports none of it. The transport, session, replication, prediction and game
events exist; projectiles are the rest of phase 4 of
`project/backlog/active/network_multiplayer.md`.

**Everything decoded from the network is untrusted, and that includes messages
from an invited player.** The Rust core authenticates packets and survives hostile
ones, but it does not make a value sensible. A decoder bounds-checks lengths, ids
and enums, rejects non-finite floats, and never raises into the frame loop. Never
unpickle network data.

**`renet` and `renetcode` are pinned exactly, because both can be crashed remotely
as shipped**, and `core.rs` and `link.rs` in `rust/src/net/` guard the specific versions. Before moving
either, re-read their parsers and run `tests/test_net_hostile.py`. ADR 0007 lists
each problem and its guard.

`NativeNetEndpoint._inject_payload`, which those tests use to hand a guest anything
at all, is behind the Cargo feature `test-hooks`: on in a checkout, off in the wheels.
A new hook that only tests call goes behind it too.

**Don't test a stall with `time.sleep` or a Python busy loop.** The first releases
the GIL and the second offers it every 5 ms, so neither proves a thread is
independent of Python. And watch round trip past the end of a stall: it only updates
when an ack lands, so held-back acks leave it frozen at a good value. An earlier
version of `tests/integration/test_net_udp.py` passed with the thread deliberately
broken for both reasons.

**Don't wait for a datagram with a timeout on the socket.** The thread asks `poll` for
the time that is left, then reads without blocking. `SO_RCVTIMEO` corrupted the
thread's stack on Windows, about once in 25 runs of 24 connections on a loaded
machine, and in nearly every run when it was set anew for each wait. No test in the
suite puts enough load on it to show that.

**A host never accepts a position from a client, only commands**, and one per tick
however many arrive. `velocity_of` runs on untrusted commands on the host, so it has to
limit what it returns. Velocity must be a pure function of the command, or a replay has
nothing to re-run.

```bash
uv run python tools/net_probe.py simulate --latency-ms 50 --loss 0.02
```

**Capture `net_horde` after changing replication:** `tools/agent_view.py net_horde`
draws the host and client side by side over a simulated bad network, with the state
hash counts on screen. Its first capture found a desync that 121 passing tests had
missed, because they all spawned entities after joining rather than before.

**Test deltas with the acknowledgements lost, not only the snapshots.** The host sends a record until
it hears back, so a test that always answers never sees one sent twice. And test what starts to move
after a rest: a record says how long its entity had been still, and without that it jumps.
`tests/test_net_deltas.py` has both.

A simulated network proves the logic, the way `agent_view` proves the render path.
It cannot show how a real connection behaves, or whether playing over one feels
good. See `docs/guides/network-probe.md`.
