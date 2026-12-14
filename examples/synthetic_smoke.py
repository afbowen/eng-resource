"""Run in the explicitly selected synthetic profile during target qualification."""

import os
from pathlib import Path

assert Path("/test/main.py").is_file()
assert not Path("/proc/self/status").exists()
assert not Path("/sys").exists()
assert not Path("/run/eng-resource").exists()
assert set(os.listdir("/dev")) == {"null"}
Path("/tmp/fixture.txt").write_text("sandbox scratch\n", encoding="utf-8")
assert Path("/tmp/fixture.txt").read_text(encoding="utf-8") == "sandbox scratch\n"
print("synthetic Python smoke passed")
