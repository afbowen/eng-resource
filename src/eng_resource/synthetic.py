"""Inputs and results for the bounded synthetic Python profile."""

import base64
import binascii
import codecs
import io
import time
import tokenize
from dataclasses import dataclass

from .protocol import bad, choice, fields, flag, whole

PROFILE = "synthetic-python"
MAX_SOURCE = 65536
MAX_OUTPUT = 65536
RUNNER_REQUEST_LIMIT = 98304
RUNNER_REPLY_LIMIT = 262144
MAX_TIMEOUT = 60
DEFAULT_TIMEOUT = 30
NANOSECONDS = 10**9


def boot_time_ns():
    return time.clock_gettime_ns(time.CLOCK_BOOTTIME)


def unbase64(value, limit, label):
    if not isinstance(value, str) or len(value) > (limit + 2) // 3 * 4:
        raise bad(f"{label} exceeds its byte limit or is not base64.")
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as error:
        raise bad(f"{label} must be canonical base64.") from error
    if len(data) > limit or base64.b64encode(data).decode("ascii") != value:
        raise bad(f"{label} exceeds its byte limit or is not canonical base64.")
    return data


def input_bytes(value):
    source = unbase64(value, MAX_SOURCE, "Python source")
    try:
        source.decode("utf-8", errors="strict")
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source).readline)
        if codecs.lookup(encoding).name != "utf-8":
            raise ValueError
    except (SyntaxError, ValueError, LookupError) as error:
        raise bad("Python source must be UTF-8 without a BOM or a conflicting encoding declaration.") from error
    return source


def submission(params):
    fields(params, ("source_b64",), ("timeout_seconds",))
    return input_bytes(params["source_b64"]), whole(params.get("timeout_seconds", DEFAULT_TIMEOUT),
                                                   "execution timeout", 1, MAX_TIMEOUT)


@dataclass(frozen=True)
class SyntheticResult:
    outcome: str
    exit_status: int | None
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool
    stderr_truncated: bool
    elapsed_ms: int

    @classmethod
    def from_wire(cls, value):
        fields(value, ("outcome", "exit_status", "stdout_b64", "stderr_b64", "stdout_truncated",
                       "stderr_truncated", "elapsed_ms"))
        outcome = choice(value["outcome"], ("completed", "timed_out", "output_limit", "sandbox_error"), "job outcome")
        status = value["exit_status"]
        if outcome == "completed":
            whole(status, "exit status", 0, 255)
        elif status is not None:
            raise bad("Only a completed interpreter run can provide an exit status.")
        stdout = unbase64(value["stdout_b64"], MAX_OUTPUT, "stdout")
        stderr = unbase64(value["stderr_b64"], MAX_OUTPUT, "stderr")
        out_cut = flag(value["stdout_truncated"], "stdout truncation")
        err_cut = flag(value["stderr_truncated"], "stderr truncation")
        if (out_cut and len(stdout) != MAX_OUTPUT or err_cut and len(stderr) != MAX_OUTPUT
                or outcome == "output_limit" and not (out_cut or err_cut)
                or outcome == "completed" and (out_cut or err_cut)):
            raise bad("The runner output and truncation status disagree.")
        return cls(outcome, status, stdout, stderr, out_cut, err_cut, whole(value["elapsed_ms"], "elapsed ms", 0, 85000))

    def to_wire(self):
        return {"outcome": self.outcome, "exit_status": self.exit_status,
                "stdout_b64": base64.b64encode(self.stdout).decode("ascii"),
                "stderr_b64": base64.b64encode(self.stderr).decode("ascii"),
                "stdout_truncated": self.stdout_truncated, "stderr_truncated": self.stderr_truncated,
                "elapsed_ms": self.elapsed_ms}


@dataclass(frozen=True)
class SyntheticJob:
    job_id: str
    lease_id: str
    source_sha256: str
    state: str
    result: SyntheticResult | None

    @classmethod
    def from_wire(cls, value):
        return cls(value["job_id"], value["lease_id"], value["source_sha256"], value["state"],
                   SyntheticResult.from_wire(value["result"]) if value["result"] is not None else None)
