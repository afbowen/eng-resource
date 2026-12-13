# ADR 0002 — Job isolation and hardware access

**Status** — Direction accepted. Select and verify the runner in V0.1C.

| Approach | Benefits and constraints |
| --- | --- |
| Cooperative lock around an ordinary process | Easiest integration for trusted scripts. Existing OS permissions and surviving processes can bypass it. Appropriate for coordination-only workflows with an explicit recovery contract. |
| Rootless OCI runtime | Established image packaging and namespaces. Delegation, user mappings, real device exposure and containment vary by host. An ordinary rootless launch does not establish an enforced profile by itself. |
| Host-supervised namespaces and cgroup v2 | A narrow runner can track descendants, mount registered inputs and outputs, and scope device/network access. The host needs compatible kernel features, controlled setup, and ongoing tests of the privileged boundary. |
| VM or dedicated host | Stronger separation from the host kernel and a useful option for higher-risk work. Hardware passthrough, boot overhead and Pi support increase operational cost. |
| Trusted device broker | Keeps raw access within a small trusted component and can express stream-only or command-specific permissions. Requires a per-device protocol surface and integration work. |

Prototype a host-supervised, unprivileged job process with namespaces and cgroup v2.
Evaluate systemd-backed transient units or an OCI backend against the same runner
contract. Keep the package, daemon, state and policy independent of the chosen
runner. A narrow privileged setup component may be necessary to configure kernel
controls. Its request vocabulary covers host-defined profiles and registered
bindings only. Client binaries execute after the isolation and privilege drop.
Prefer a broker where granting a raw descriptor would also grant out-of-scope
device operations. Reserve dedicated hosts or VMs for workloads that require
separation from the shared kernel.

The V0.1C review must compare deployment prerequisites on x86-64 and ARM64 and
include positive and negative access tests for each profile that reports enforced
access. Raw USB and CAN are separate profiles. A failed or unavailable control
prevents the profile from starting. [Linux cgroup v2](https://www.kernel.org/doc/html/latest/admin-guide/cgroup-v2.html#device-controller), [Linux network namespaces](https://man7.org/linux/man-pages/man7/network_namespaces.7.html)
