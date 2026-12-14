# Engineering Resource

Linux-native resource management and access control for shared engineering hardware, remote
development environments, and automated testing.

V0.1A provides a local daemon, typed Python SDK, and `erm` CLI for inventory,
cooperative reservations, project policy, and recovery. Start with the
[simulated quickstart](docs/operations.md#try-the-simulated-inventory). It runs
in a foreground user process and uses a private Unix socket and state directory.

Run the offline regression suite on Linux as an unprivileged user.

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The first usable release target is `v0.2.0`. The restricted SSH and synthetic
execution increments extend the local foundation. Check the [roadmap](docs/roadmap.md)
for qualification status. General approval workflows and hardware isolation
remain later work.

- [Standalone read-only web UI](docs/web.md)
- [Architecture and repository layout](docs/design/architecture.md)
- [SDK and CLI contract](docs/design/interfaces.md)
- [Operations and recovery](docs/operations.md)
- [Synthetic test runner qualification](docs/synthetic-operations.md)
- [Requirements, milestones, and acceptance criteria](docs/roadmap.md)

## Continue from a fresh checkout

Use `feat/initial-resource-manager` for the V0.1A review. Run the offline suite
above as an unprivileged Linux user, then check the
[V0.1A evidence](docs/roadmap.md#v01a-traceability-and-verification). The checkout
contains the simulated inventory and requires only Python 3.10+ for the tests.
ARM64 and Raspberry Pi runtime verification are still open.

After V0.1A approval, continue with the
[V0.1B acceptance criteria](docs/roadmap.md#v01b--restricted-ssh-transport).
Use an isolated test environment for the SSH bridge. Live rollout and hardware
access require separate authorization. See [repository instructions](AGENTS.md)
for the pinned engineering standards and standing authorization.
