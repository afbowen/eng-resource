from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from eng_resource import Claim, Client, Intent, LeaseMode
from eng_resource.daemon.config import parse_config
from eng_resource.daemon.service import Service
from eng_resource.daemon.store import Moment, Store

ROOT = Path(__file__).resolve().parents[1]
ADMIN_UID = 1000
OTHER_UID = 1001
CAMERA = "34f1a144-4861-4b56-adb6-1a7f4fd4c88e"
DATASET = "be0323af-d2d8-41de-81a7-0b7110319581"
WORKSPACE = "fe3ad20f-09c8-42d8-a6cc-464b8f6a04ec"
OTHER_ACTOR = "2edf83a0-3cfe-45aa-b5de-41ced9ca5081"
INTENT = Intent.TEST_EXECUTE


def example():
    return json.loads((ROOT / "examples" / "simulated.json").read_text())


def camera(mode=LeaseMode.EXCLUSIVE):
    return Claim("sim-camera", "capture", mode)


def dataset(mode=LeaseMode.EXCLUSIVE):
    return Claim("sim-dataset", "read", mode)


def workspace():
    return Claim("sim-workspace", "edit", LeaseMode.EXCLUSIVE)


def wire(method, params=None, **kwargs):
    return {"schema_version": 1, "request_id": str(uuid4()), "method": method, "params": params or {}} | kwargs


def two_projects():
    config = example()
    config["projects"].append({"name": "tower", "phase": "development"})
    config["actors"].append({"principal_id": OTHER_ACTOR, "uid": OTHER_UID,
                             "kind": "automation", "projects": ["tower"], "roles": ["developer", "audit"]})
    for resource in config["resources"][:2]:
        resource["projects"].append("tower")
    for rule in config["rules"]:
        rule["projects"].append("tower")
    return config


class SimulatedClock:
    def __init__(self):
        self.moment = Moment("test-boot", 500.0, 1_700_000_000.0)

    def now(self):
        return self.moment

    def advance(self, elapsed, wall=None):
        self.moment = replace(self.moment, elapsed=self.moment.elapsed + elapsed,
                              wall=self.moment.wall + (elapsed if wall is None else wall))


class DirectTransport:
    def __init__(self, service, uid):
        self.service = service
        self.uid = uid

    def exchange(self, request):
        return self.service.handle(self.uid, request)


class Fixture:
    def __init__(self, config=None):
        self.tmp = TemporaryDirectory(prefix="erm-test-")
        self.clock = SimulatedClock()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.store.initialize(parse_config(config or example(), ADMIN_UID), self.clock.now())
        self.restart()

    def restart(self):
        self.service = Service(self.store, self.clock, ADMIN_UID)
        self.service.reconcile(startup=True)
        self.admin = self.client()

    def client(self, uid=ADMIN_UID, project=None):
        return Client(DirectTransport(self.service, uid), project=project)

    def close(self):
        self.tmp.cleanup()
