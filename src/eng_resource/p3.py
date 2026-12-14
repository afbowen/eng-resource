"""Inputs and bounded artifacts for one enrolled Thermal Master P3 capture."""

import base64
import binascii
import fcntl
import os
import re
import stat
import struct
import time
from hashlib import sha256
from pathlib import Path

from .protocol import bad, encode, fields, string

PROFILE = "p3-validation"
TIMEOUT = 30
MAX_ARTIFACT = 640 * 1024
MAX_ARTIFACT_B64 = 4 * ((MAX_ARTIFACT + 2) // 3)
USB_NODE = Path("/dev/eng-resource-p3")
USB_ROOT = Path("/sys/bus/usb/devices")
USB_PORT = re.compile(r"[1-9][0-9]{0,2}-[1-9][0-9]{0,2}(?:\.[1-9][0-9]{0,2}){0,5}")
# asm-generic _IOC(_IOC_READ, 'U', 32, sizeof(usbdevfs_conninfo_ex)).
WORKER_SLICE = Path("/sys/fs/cgroup/system.slice") / r"system-eng\x2dresource\x2dp3.slice"
WORKER_UNIT = re.compile(r"eng-resource-p3@[0-9]+-[0-9]+-[0-9]+\.service")
CONNINFO = struct.Struct("=IIIIB7B")
CONNINFO_EX = (2 << 30) | (CONNINFO.size << 16) | (ord("U") << 8) | 32


def selector(binding):
    fields(binding, ("vendor_id", "product_id", "usb_path"), ("serial",))
    if binding["vendor_id"] != "3474" or binding["product_id"] != "45a2":
        raise bad("The P3 profile requires USB 3474:45a2.")
    if not USB_PORT.fullmatch(string(binding["usb_path"], "P3 USB port", 30)):
        raise bad("The P3 profile requires a Linux USB port path.")
    if "serial" in binding:
        string(binding["serial"], "P3 standard USB serial", 160)
    return binding


def digest(spec):
    return sha256(encode(spec).encode()).hexdigest()


def present(binding, root=USB_ROOT):
    directory = root / selector(binding)["usb_path"]
    try:
        identity = ((directory / "idVendor").read_text().strip(), (directory / "idProduct").read_text().strip())
        return identity == ("3474", "45a2") and ("serial" not in binding or
                (directory / "serial").read_text().strip() == binding["serial"])
    except (OSError, UnicodeError):
        return False


def verify_port(fd, binding):
    if not stat.S_ISCHR(os.fstat(fd).st_mode):
        raise RuntimeError("The enrolled USB binding must be a character device.")
    data = bytearray(CONNINFO.size)
    fcntl.ioctl(fd, CONNINFO_EX, data, True)
    size, bus, address, _, count, *ports = CONNINFO.unpack(data)
    if not 1 <= count <= 6 or size < 17 + count or not 1 <= address <= 127 or not bus:
        raise RuntimeError("The opened USB device has no verifiable port path.")
    actual = f"{bus}-" + ".".join(map(str, ports[:count]))
    if actual != selector(binding)["usb_path"]:
        raise RuntimeError("The opened USB handle does not match the enrolled port.")
    return bus, address, actual


def wait_for_worker_drain(unit, root=WORKER_SLICE):
    if not isinstance(unit, str) or not WORKER_UNIT.fullmatch(unit):
        raise bad("The P3 worker returned an unexpected cgroup identity.")
    events = root / unit / "cgroup.events"
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            state = events.read_text().splitlines()
        except FileNotFoundError:
            return
        if "populated 0" in state:
            return
        time.sleep(0.02)
    raise RuntimeError("The P3 worker cgroup did not drain.")


def artifact(raw):
    if not isinstance(raw, bytes) or not 4 <= len(raw) <= MAX_ARTIFACT or not raw.startswith(b"PK\x03\x04"):
        raise bad("Expected a bounded P3 NPZ artifact.")
    return {"media_type": "application/zip", "filename": "capture.npz", "size": len(raw),
            "sha256": sha256(raw).hexdigest()}


def decode_artifact(encoded):
    try:
        raw = base64.b64decode(string(encoded, "P3 artifact", MAX_ARTIFACT_B64), validate=True)
    except binascii.Error as error:
        raise bad("Invalid P3 artifact encoding.") from error
    artifact(raw)
    return raw


def verified_artifact(result):
    fields(result, ("media_type", "filename", "size", "sha256", "data_b64"))
    raw = decode_artifact(result["data_b64"])
    metadata = artifact(raw)
    if metadata != {key: result[key] for key in metadata}:
        raise bad("The returned P3 artifact does not match its digest and metadata.")
    return metadata, raw
