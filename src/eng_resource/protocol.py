"""V1 envelopes, framing, and validation shared by the client and daemon."""

import json
import math
import re
import time
from enum import EnumMeta
from uuid import UUID

VERSION = 1
MAX_FRAME = 1024 * 1024
MAX_PAGE = 100
NAME = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")


class ResourceError(Exception):
    def __init__(self, code, message, *, retryable=False, details=None):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.details = details or {}

    def as_dict(self):
        return {
            "code": self.code, "message": str(self), "retryable": self.retryable,
            "details": self.details,
        }


def bad(message):
    return ResourceError("INVALID_REQUEST", message)


def fields(value, required=(), optional=()):
    if not isinstance(value, dict):
        raise bad("Expected an object.")
    missing = set(required) - value.keys()
    unexpected = value.keys() - set(required) - set(optional)
    if missing or unexpected:
        raise bad("Unexpected or missing fields: " + ", ".join(sorted(missing | unexpected)))
    return value


def string(value, label, limit=512):
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.strip():
        raise bad(f"{label} must be a nonempty string of at most {limit} characters.")
    if any(0xD800 <= ord(char) <= 0xDFFF or ord(char) < 32 for char in value):
        raise bad(f"{label} contains characters that are not allowed.")
    return value


def name(value, label):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise bad(f"{label} must be a lowercase name of at most 64 characters.")
    return value


def identifier(value, label):
    try:
        if isinstance(value, str) and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise bad(f"{label} must be a canonical UUID.")


def resource_ref(value):
    if isinstance(value, str) and NAME.fullmatch(value):
        return value
    return identifier(value, "resource")


def whole(value, label, low=0, high=2**31 - 1):
    if type(value) is not int or not low <= value <= high:
        raise bad(f"{label} must be an integer between {low} and {high}.")
    return value


def flag(value, label):
    if type(value) is not bool:
        raise bad(f"{label} must be a boolean.")
    return value


def choice(value, options, label):
    if isinstance(options, EnumMeta):
        options = tuple(entry.value for entry in options)
    if not isinstance(value, str) or value not in options:
        raise bad(f"Invalid {label}.")
    return value


def array(value, label, minimum=0, maximum=100):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise bad(f"{label} must be an array with {minimum} to {maximum} entries.")
    return value


def unique(values, label):
    if len(values) != len(set(values)):
        raise bad(f"Duplicate {label}.")
    return values


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise bad("Duplicate JSON field.")
        result[key] = value
    return result


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise bad("Nonfinite JSON number.")
    return number


def decode(data):
    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_finite,
            parse_float=_finite,
        )
    except (ValueError, UnicodeError, RecursionError) as error:
        raise bad("Malformed UTF-8 JSON.") from error


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def frame(value):
    try:
        data = (encode(value) + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError) as error:
        raise bad("The request or response cannot be encoded as JSON.") from error
    if len(data) > MAX_FRAME:
        raise bad("Response or request exceeds the frame limit.")
    return data


def decode_frame(data):
    if len(data) > MAX_FRAME or not data.endswith(b"\n") or data.count(b"\n") != 1:
        raise bad("Expected one complete protocol frame.")
    return decode(data[:-1])


def socket_frame(connection, timeout, limit=MAX_FRAME):
    deadline = time.monotonic() + timeout
    raw = bytearray()
    while len(raw) < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Frame receive deadline elapsed")
        connection.settimeout(remaining)
        block = connection.recv(min(65536, limit - len(raw)))
        if not block:
            if not raw:
                raise EOFError
            break
        raw.extend(block)
        if b"\n" in block:
            if block.index(b"\n") != len(block) - 1:
                raise bad("Send one request or response per connection.")
            return decode(raw)
    raise bad("Incomplete or oversized frame.")


def check_request(value):
    fields(value, ("schema_version", "request_id", "method", "params"), ("project", "operation_id"))
    if type(value["schema_version"]) is not int or value["schema_version"] != VERSION:
        raise ResourceError("UNSUPPORTED_VERSION", "This service supports schema version 1.")
    string(value["request_id"], "request ID", 64)
    name(value["method"], "method")
    if not isinstance(value["params"], dict):
        raise bad("params must be an object.")
    if "project" in value:
        name(value["project"], "project")
    if "operation_id" in value:
        identifier(value["operation_id"], "operation ID")
    return value
