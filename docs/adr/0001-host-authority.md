# ADR 0001 — Host authority, persistence and transport

**Status** — Accepted as the baseline for V0.1A.

| Decision | Alternatives and trade-offs | Proposal |
| --- | --- | --- |
| Resource authority | A central coordinator simplifies fleet-wide scheduling but introduces a shared failure domain and still needs host-side enforcement during network partitions. Independent hosts make local use and offline recovery straightforward but limit atomic reservations to one host. | One daemon is authoritative for each resource, with host-local atomic reservation. Group interdependent equipment on one authority. |
| Persistence | File-based locks and JSON are easy to inspect but would require custom multi-resource transactions, crash recovery and audit synchronization. PostgreSQL provides more concurrency and central reporting at the cost of a second service. SQLite WAL improves reader concurrency at the cost of checkpoint and deployment considerations. | Start with SQLite rollback journaling. Revisit WAL if measurements on a representative Pi show read/write contention. Keep data on the host. |
| Local transport | In-process locking gives simple scripts but puts policy in client code. Loopback HTTP is familiar but would require a separate credential and endpoint even for a local script. | Unix socket and `SO_PEERCRED`. A protected service account is the multi-user trust boundary. |
| Remote transport | HTTPS with mutual TLS works well for fleets but introduces a listener and certificate lifecycle. General-purpose SSH is easy to demo but exposes broader shell capabilities. Restricted SSH reuses host key verification and account administration, at the cost of OpenSSH provisioning and per-principal account administration. | Use existing OpenSSH with a fixed bridge and restricted principals. Keep the wire codec independent of SSH. Revisit mTLS when fleet provisioning or service identity makes the extra listener worthwhile. |
| Remote identity | A shared gateway account with request-supplied names is ambiguous at the Unix socket. A signed identity handoff needs a separate key and validation design. Dedicated Unix identities require account provisioning but preserve a direct peer-credential mapping. | Use a separate mapped Unix identity for each remote principal. Scope automation identities to a single project. |
| Client contract | gRPC offers generators and streams but adds runtime dependencies and schema tooling. Bounded JSON over a stream is easy to inspect and carry over SSH, at the cost of explicit validation and compatibility rules. | Use typed Python models and a versioned JSON contract. Version the storage schema separately. |

V0.1A demonstrates host-local serialization and durable recovery.
V0.1B must demonstrate that the local and SSH paths enforce the same identity and
policy decisions. Service provisioning should account for the cost of separate
Unix identities for remote principals.
