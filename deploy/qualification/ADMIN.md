# Pi qualification handoff

Use the checksum from the handoff outside the archive to verify the release.
The synthetic grant applies after administrator installation and qualification.
The Pi target is `pi4-syneng` on ARM64. Existing tunnel health on the VPS is
available as `ssh -T pi4-syneng health`, using the legacy restricted account.
If the Debian venv package is missing, the Pi administrator can install it
with `sudo apt-get install --no-install-recommends python3-venv` before installing
the candidate.

## Transfer from the VPS

On the workstation of the administrator, use the existing **administrator**
routes. Set the VPS hostname and Pi administrator SSH destination to their
known values. The legacy `hil-worker` key is for its existing forced commands.

```bash
VPS=YOUR_VPS_HOSTNAME
PI_ADMIN=YOUR_ADMIN_USER@YOUR_PI_ADMIN_HOST
release=erm-pi-pr3-0a94003
scp "dev@$VPS:.local/state/eng-resource/pi-pr3-0a94003/$release.tar.gz" .
scp "$release.tar.gz" "$PI_ADMIN:~/"
```

## Install and start the private service

Run on the **Pi as its administrator** from an existing console or authorized
administrative SSH session. Set `ARCHIVE_SHA256` to the SHA-256 in the handoff.
Keep that session open during SSH enrollment. This procedure is for a fresh
eng-resource qualification install. If a reserved path or user already exists,
stop and review it with the administrator before reusing it.

```bash
export LC_ALL=C
ARCHIVE_SHA256=PASTE_ARCHIVE_SHA256_FROM_HANDOFF
archive="$HOME/erm-pi-pr3-0a94003.tar.gz"
printf '%s  %s\n' "$ARCHIVE_SHA256" "$archive" | sha256sum --check --strict - &&
sudo env ARCHIVE_SHA256="$ARCHIVE_SHA256" bash -s -- "$archive" <<'ROOT'
set -euo pipefail
umask 077
archive=$1
base=/root/erm-pi-pr3-0a94003
test "$(hostname -s)" = pi4-syneng
test "$(uname -m)" = aarch64
test "$(stat -fc %T /sys/fs/cgroup)" = cgroup2fs
if ! grep -qw memory /sys/fs/cgroup/cgroup.controllers; then
  printf '%s\n' 'The running kernel does not expose the cgroup v2 memory controller.' >&2
  printf '%s\n' 'Verify target kernel and boot configuration before installing the runner.' >&2
  exit 1
fi
systemd_version=$(/usr/bin/systemctl --version | awk 'NR == 1 {print $2}')
if ! [[ "$systemd_version" =~ ^[0-9]+$ ]] || ((systemd_version < 255)); then
  printf 'Requires systemd 255 or later (found %s).\n' "${systemd_version:-unknown}" >&2
  exit 1
fi
getent passwd hil-worker >/dev/null
getent group hil-worker >/dev/null
for program in /usr/bin/python3 /usr/bin/bwrap /usr/bin/ldd /usr/sbin/sshd /usr/sbin/nft; do
  test -x "$program"
done
/usr/bin/bwrap --version | grep -E '^bubblewrap 0\.12\.[0-9]+$'
version=$(/usr/bin/python3 -I -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
test "$(dpkg-query -W -f '${db:Status-Status}' "python$version-venv")" = installed
for path in "$base" /opt/eng-resource /etc/eng-resource /var/lib/eng-resource-pi-pr3 \
    /var/empty/erm-pi-test /run/eng-resource /run/eng-resource-ssh /run/eng-resource-synthetic \
    /etc/systemd/system/eng-resource-synthetic.socket \
    /etc/systemd/system/eng-resource-synthetic@.service \
    /etc/tmpfiles.d/eng-resource-ssh.conf /etc/ssh/sshd_config.d/90-eng-resource-pi-synthetic.conf; do
  if test -e "$path" || test -L "$path"; then printf 'Already exists: %s\n' "$path" >&2; exit 1; fi
done
for account in eng-resource erm-pi-test; do
  if getent passwd "$account" >/dev/null; then printf 'Already exists: %s\n' "$account" >&2; exit 1; fi
done
for group in eng-resource eng-resource-bridge; do
  if getent group "$group" >/dev/null; then printf 'Already exists: %s\n' "$group" >&2; exit 1; fi
done
mkdir -m 0700 "$base"
install -m 0600 "$archive" "$base/input.tar.gz"
printf '%s  %s\n' "$ARCHIVE_SHA256" "$base/input.tar.gz" | sha256sum --check --strict -
tar --no-same-owner --no-same-permissions -xzf "$base/input.tar.gz" -C "$base"
cd "$base"
sha256sum --check --strict SHA256SUMS
install -d -m 0700 evidence
nft --stateless list ruleset >evidence/firewall.before
sshd -T -C user=hil-worker,host=localhost,addr=127.0.0.1 >evidence/legacy-ssh.before
id hil-worker >evidence/hil-worker.before
{ date -u; uname -srmo; /usr/bin/systemctl --version | head -n 1; /usr/bin/bwrap --version;
  /usr/bin/python3 --version; dpkg-query -W bubblewrap libseccomp2 openssh-server systemd; } >evidence/platform.txt

groupadd --system eng-resource
groupadd --system eng-resource-bridge
useradd --system --gid eng-resource --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin eng-resource
install -d -m 0755 /var/empty/erm-pi-test
useradd --system --gid eng-resource-bridge --home-dir /var/empty/erm-pi-test --no-create-home --shell /bin/sh erm-pi-test
install -d -m 0755 /opt/eng-resource /opt/eng-resource/qualification /etc/eng-resource
install -d -o eng-resource -g eng-resource -m 0700 /var/lib/eng-resource-pi-pr3
install -d -o eng-resource -g eng-resource-bridge -m 2750 /run/eng-resource
py=/opt/eng-resource/venv/bin/python
(
  umask 022
  /usr/bin/python3 -m venv /opt/eng-resource/venv
  "$py" -I -m pip install --no-index --no-deps ./eng_resource-0.1.0a2-py3-none-any.whl
)
"$py" -I -m pip check
runuser -u eng-resource -- /opt/eng-resource/venv/bin/ermd --help >/dev/null
runuser -u hil-worker -- /opt/eng-resource/venv/bin/erm-synthetic-runner --help >/dev/null
runuser -u erm-pi-test -- /opt/eng-resource/venv/bin/erm-ssh-bridge --help >/dev/null
"$py" -I pi-config.py runtime >evidence/runtime.json
"$py" -I pi-config.py inventory pi-synthetic.json --bridge-uid "$(id -u erm-pi-test)" \
    --daemon-uid "$(id -u eng-resource)" >evidence/inventory.json
install -m 0600 evidence/runtime.json /etc/eng-resource/synthetic-python.json
# The worker reads the root-owned manifest through its existing group.
chgrp hil-worker /etc/eng-resource/synthetic-python.json
chmod 0640 /etc/eng-resource/synthetic-python.json
install -o eng-resource -g eng-resource -m 0600 evidence/inventory.json /etc/eng-resource/pi-synthetic.json
install -m 0644 verify-job.py synthetic_smoke.py /opt/eng-resource/qualification/
install -m 0644 eng-resource-ssh.conf /etc/tmpfiles.d/eng-resource-ssh.conf
systemd-tmpfiles --create /etc/tmpfiles.d/eng-resource-ssh.conf
install -m 0644 eng-resource-synthetic.socket eng-resource-synthetic@.service /etc/systemd/system/
systemd-analyze verify /etc/systemd/system/eng-resource-synthetic.socket /etc/systemd/system/eng-resource-synthetic@.service
systemctl daemon-reload
systemctl start eng-resource-synthetic.socket
systemd-run --unit=eng-resource-pi-pr3.service --property=User=eng-resource --property=Group=eng-resource \
  /opt/eng-resource/venv/bin/ermd --config /etc/eng-resource/pi-synthetic.json --state-dir /var/lib/eng-resource-pi-pr3 \
  --socket /run/eng-resource/erm.sock --socket-mode 0660 \
  --synthetic-runner-socket /run/eng-resource-synthetic/runner.sock
ROOT
```

## Qualify the private Unix path

If the private launcher returns `sandbox_error` on Debian 13, see the
included `synthetic-operations.md` under “Select a compatible launcher”
for the verified package compatibility issue and worker-only selection.

On the **Pi as administrator**, the following runs each fixture as the enrolled
bridge UID. It records job IDs and results in the root-private evidence directory.
Observe the installed service during `observe` in a second administrator terminal.

```bash
sudo bash -s <<'ROOT'
set -euo pipefail
evidence=/root/erm-pi-pr3-0a94003/evidence
qual=/opt/eng-resource/qualification
for case in smoke overflow timeout observe; do
  op=$(/usr/bin/python3 -c 'import uuid; print(uuid.uuid4())')
  printf '%s\n' "$op" >"$evidence/$case.operation"
  runuser -u erm-pi-test -- /opt/eng-resource/venv/bin/python -I "$qual/verify-job.py" \
    --erm /opt/eng-resource/venv/bin/erm --socket /run/eng-resource/erm.sock \
    --case "$case" --operation-id "$op" --smoke "$qual/synthetic_smoke.py" | tee "$evidence/$case.jsonl"
done
ROOT
```

During `observe`, use the following in the **second Pi administrator terminal**.
Record the matching service's cgroup, and inspect the Python process in that cgroup.
This is observation only.

```bash
sudo systemctl list-units 'eng-resource-synthetic@*.service' --state=running
sudo systemd-cgls --no-pager
# Substitute the sandboxed Python PID from that service cgroup.
PID=SANDBOX_PYTHON_PID
sudo grep -E '^(Uid|Gid|CapEff|NoNewPrivs|Seccomp):' "/proc/$PID/status"
sudo cat "/proc/$PID/uid_map" "/proc/$PID/gid_map" "/proc/$PID/net/dev"
sudo ls -l "/proc/$PID/ns"
sudo ls -1 "/proc/$PID/fd"
sudo cat "/proc/$PID/mountinfo"
```

Confirm the reviewed runtime, denied device and host-path access, correct
namespace and descriptor scope, network isolation, and effective cgroup limits.
Record the remaining timeout, supervisor failure, memory/task ceiling, and
cleanup cases from `synthetic-operations.md` in the bundle before enabling SSH.
Check unit exit and an empty or removed cgroup after
each case. A failed or uncertain run stays quarantined until the administrator
has stopped the socket and services and recorded cleanup. Share sanitized
results, the runtime manifest hash, and the qualification decision. Keep full
host configuration and journal output local.

## Enable the restricted SSH identity

Run on the **Pi as administrator after private qualification passes**. The
drop-in applies only to `erm-pi-test`. The enrolled key is further restricted
to the Pi's loopback peer on the existing reverse tunnel. Validate the
effective configuration for the new account and compare the old account and
firewall snapshots before reloading. If the existing SSH allowlist excludes
the new account, report the blocker for a loopback-specific enrollment review.

```bash
sudo bash -s <<'ROOT'
set -euo pipefail
base=/root/erm-pi-pr3-0a94003
cd "$base"
sha256sum --check --strict SHA256SUMS
drop=/etc/ssh/sshd_config.d/90-eng-resource-pi-synthetic.conf
keys=/etc/eng-resource/erm-pi-test.authorized_keys
for path in "$drop" "$keys"; do
  if test -e "$path" || test -L "$path"; then printf 'Already exists: %s\n' "$path" >&2; exit 1; fi
done
check=$(mktemp)
reload_attempted=no
trap 'rm -f "$drop" "$keys" "$check"; if test "$reload_attempted" = yes; then sshd -t && systemctl reload ssh.service; fi' EXIT
command='/opt/eng-resource/venv/bin/python -I -m eng_resource.ssh_bridge --socket /run/eng-resource/erm.sock --admission-dir /run/eng-resource-ssh'
printf 'restrict,from="127.0.0.1,::1",command="%s" %s\n' "$command" "$(cat vps-erm-qualification.pub)" >"$check"
install -m 0644 "$check" "$keys"
install -m 0644 sshd-pi-synthetic.conf "$drop"
sshd -t
for address in 127.0.0.1 ::1; do
  sshd -T -C "user=erm-pi-test,host=localhost,addr=$address" >"$check"
  grep -Fx "forcecommand $command" "$check"
  for line in 'authenticationmethods publickey' "authorizedkeysfile $keys" 'authorizedkeyscommand none' \
      'trustedusercakeys none' 'pubkeyauthentication yes' 'disableforwarding yes' 'permittty no' 'permituserrc no' 'permittunnel no' \
      'permituserenvironment no' 'passwordauthentication no' 'kbdinteractiveauthentication no'; do
    grep -Fx "$line" "$check"
  done
  # Only the standard Debian locale environment is expected for this account.
  awk '$1=="acceptenv" {for(i=2;i<=NF;i++) if($i!="LANG" && $i!="LC_*") bad=1} END {exit bad}' "$check"
done
sshd -T -C user=hil-worker,host=localhost,addr=127.0.0.1 >"$check"
cmp evidence/legacy-ssh.before "$check"
nft --stateless list ruleset >"$check"
cmp evidence/firewall.before "$check"
id hil-worker >"$check"
cmp evidence/hil-worker.before "$check"
reload_attempted=yes
systemctl reload ssh.service
trap - EXIT
rm -f "$check"
ROOT
```

Report when private qualification and SSH enrollment have passed. On the
**VPS as `dev`**, the staged client can then run the real synthetic smoke
test, check its released lease, and repeat the legacy `hostname` and
`health` checks. Root-owned cgroup observations are part of the Pi evidence.

## Roll back

Run on the **Pi as administrator** through the existing administrator
connection. Remove only the installed qualification drop-in and key.
Disable the dedicated bridge account's login shell and retain the state and
evidence so uncertain leases can be recovered safely.

```bash
sudo bash -s <<'ROOT'
set -euo pipefail
base=/root/erm-pi-pr3-0a94003
drop=/etc/ssh/sshd_config.d/90-eng-resource-pi-synthetic.conf
keys=/etc/eng-resource/erm-pi-test.authorized_keys
if bridge=$(getent passwd erm-pi-test); then
  test "$(printf '%s\n' "$bridge" | cut -d: -f6)" = /var/empty/erm-pi-test
  test "$(id -gn erm-pi-test)" = eng-resource-bridge
  usermod --shell /usr/sbin/nologin erm-pi-test
fi
if test -f "$drop"; then
  cmp "$base/sshd-pi-synthetic.conf" "$drop"
  mv "$drop" "$base/evidence/sshd-pi-synthetic.disabled"
  if ! sshd -t || ! systemctl reload ssh.service; then
    mv "$base/evidence/sshd-pi-synthetic.disabled" "$drop"
    sshd -t && systemctl reload ssh.service
    exit 1
  fi
fi
if test -f "$keys"; then mv "$keys" "$base/evidence/erm-pi-test.authorized_keys.disabled"; fi
systemctl stop eng-resource-synthetic.socket
if test "$(systemctl show -P LoadState eng-resource-pi-pr3.service)" = loaded; then
  systemctl stop eng-resource-pi-pr3.service
fi
mapfile -t instances < <(systemctl list-units --all --plain --no-legend 'eng-resource-synthetic@*.service' | awk '{print $1}')
if (("${#instances[@]}")); then systemctl stop "${instances[@]}"; fi
while IFS= read -r -d '' cgroup; do
  grep -Hx 'populated 0' "$cgroup"
done < <(find /sys/fs/cgroup -path '*/eng-resource-synthetic@*.service/cgroup.events' -print0)
nft --stateless list ruleset | cmp "$base/evidence/firewall.before" -
sshd -T -C user=hil-worker,host=localhost,addr=127.0.0.1 | cmp "$base/evidence/legacy-ssh.before" -
ROOT
```

If a matching cgroup remains populated, stop recovery and investigate before
releasing a lease. On the VPS, check `ssh -T pi4-syneng hostname` and
`ssh -T pi4-syneng health` again.
