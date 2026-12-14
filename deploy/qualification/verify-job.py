"""Exercise one qualification job through the installed erm CLI."""

import argparse
import base64
import json
import subprocess
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

CASES = {
    "smoke": (30, "succeeded", "completed", 0),
    "overflow": (20, "failed", "output_limit", None),
    "timeout": (8, "failed", "timed_out", None),
    "observe": (40, "succeeded", "completed", 0),
}
SOURCES = {
    "overflow": "import sys\nsys.stdout.buffer.write(b'x' * 65537)\n",
    "timeout": "import os, time\nos.fork()\ntime.sleep(25)\n",
    "observe": "import time\nprint('qualification observation')\ntime.sleep(24)\n",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--erm", type=Path, required=True)
    endpoint = parser.add_mutually_exclusive_group(required=True)
    endpoint.add_argument("--socket", type=Path)
    endpoint.add_argument("--ssh-profiles", type=Path)
    parser.add_argument("--operation-id", type=UUID)
    parser.add_argument("--case", choices=CASES, default="smoke")
    parser.add_argument("--smoke", type=Path)
    parser.add_argument("--status-only", action="store_true")
    args = parser.parse_args()
    route = (["--socket", str(args.socket)] if args.socket else
             ["--host", "pi-test", "--ssh-profiles", str(args.ssh_profiles)])
    command = [str(args.erm), *route, "--project", "pi-synthetic", "--json"]

    def erm(*words):
        result = subprocess.run([*command, *words], text=True, capture_output=True, timeout=20)
        reply = json.loads(result.stdout)
        if result.returncode:
            raise RuntimeError(f"{reply['error']['code']}: {reply['error']['message']}")
        return reply["result"]

    status = erm("host", "status")
    if args.status_only:
        print(json.dumps(status, sort_keys=True))
        return
    if args.operation_id is None or (args.case == "smoke" and args.smoke is None):
        parser.error("Job checks require a persisted operation ID and, for smoke, the reviewed fixture path.")
    timeout, expected_state, expected_outcome, expected_exit = CASES[args.case]
    if args.case == "smoke":
        submission = erm("job", "submit", "--source", str(args.smoke), "--timeout", str(timeout),
                         "--operation-id", str(args.operation_id))
    else:
        # ermd receives one bounded file. The temporary file remains private
        # to the enrolled caller and is removed as soon as submission returns.
        with NamedTemporaryFile(mode="w", encoding="utf-8") as fixture:
            fixture.write(SOURCES[args.case])
            fixture.flush()
            submission = erm("job", "submit", "--source", fixture.name, "--timeout", str(timeout),
                             "--operation-id", str(args.operation_id))
    job_id, lease_id = submission["job_id"], submission["lease_id"]
    print(json.dumps({"operation_id": str(args.operation_id), "case": args.case,
                      "job_id": job_id, "lease_id": lease_id}), flush=True)
    deadline = time.monotonic() + timeout + 25
    while time.monotonic() < deadline:
        job = erm("job", "status", job_id)
        if job["state"] in {"succeeded", "failed", "recovery_required"}:
            break
        time.sleep(0.75)
    else:
        raise RuntimeError(f"Job did not reach a terminal state by the client deadline: {job_id}")
    lease = erm("lease", "show", lease_id)
    result = job["result"] or {}
    stdout = base64.b64decode(result.get("stdout_b64", ""), validate=True)
    summary = {"host_id": status["host_id"], "case": args.case, "job_id": job_id, "lease_id": lease_id,
               "state": job["state"], "outcome": result.get("outcome"), "exit_status": result.get("exit_status"),
               "lease_state": lease["state"], "stdout_bytes": len(stdout),
               "stdout_truncated": result.get("stdout_truncated"), "source_sha256": job["source_sha256"]}
    if args.case == "smoke":
        summary["smoke_output_ok"] = stdout == b"synthetic Python smoke passed\n"
    print(json.dumps(summary, sort_keys=True))
    if (job["state"], result.get("outcome"), result.get("exit_status"), lease["state"]) != (
            expected_state, expected_outcome, expected_exit, "released"):
        raise RuntimeError("Unexpected job or lease result. Preserve evidence and halt qualification.")
    if args.case == "smoke" and not summary["smoke_output_ok"]:
        raise RuntimeError("The smoke output did not match the pinned fixture.")
    if args.case == "overflow" and (len(stdout) != 65536 or not result.get("stdout_truncated")):
        raise RuntimeError("The output limit was not reported at the required boundary.")
    wanted = {"job.submit", "job.start", "job.finish"}
    actions = set()
    cursor = None
    for _ in range(64):
        after = ("--after", cursor) if cursor else ()
        page = erm("audit", "list", "--limit", "100", *after)
        actions.update(event["action"] for event in page["items"] if event["details"].get("job_id") == job_id)
        cursor = page["next_cursor"]
        if wanted <= actions or not cursor:
            break
    if not wanted <= actions:
        raise RuntimeError("Expected matching submission, dispatch and completion audit events.")
    print(json.dumps({"job_id": job_id, "audit_actions": sorted(actions)}, sort_keys=True))


if __name__ == "__main__":
    main()
