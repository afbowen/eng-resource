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


def attachment(binding, root=USB_ROOT, node=None):
    directory = root / selector(binding)["usb_path"]
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)

            def attribute(name):
                field = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=fd)
                with os.fdopen(field, "rb") as data:
                    return data.read(512).decode().strip()

            if (attribute("idVendor"), attribute("idProduct")) != ("3474", "45a2"):
                return None
            if "serial" in binding and attribute("serial") != binding["serial"]:
                return None
            bus, address = int(attribute("busnum")), int(attribute("devnum"))
            current = directory.stat()
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                return None
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return None
    if not 1 <= bus <= 255 or not 1 <= address <= 127:
        return None
    target = node if node is not None else Path(f"/dev/bus/usb/{bus:03d}/{address:03d}")
    try:
        opened_node = _node_identity(target.lstat())
    except (OSError, RuntimeError):
        return None
    return {"bus": bus, "address": address, "sysfs_device": info.st_dev, "sysfs_inode": info.st_ino,
            "node": opened_node}


def _node_identity(info):
    if not stat.S_ISCHR(info.st_mode):
        raise RuntimeError("The enrolled USB binding must be a character device.")
    return [info.st_dev, info.st_ino, info.st_rdev]


def present(binding):
    return attachment(binding) is not None


def verify_port(fd, binding, expected_node):
    if _node_identity(os.fstat(fd)) != expected_node:
        raise RuntimeError("The opened USB node does not match the admitted attachment.")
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
