from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Barrier
import unittest
from uuid import uuid4

from eng_resource import Claim, Enforcement, Intent, LeaseMode, LeaseState, OperatingMode, ResourceError
from eng_resource.daemon.config import parse_config

from support import ADMIN_UID, CAMERA, DATASET, INTENT, OTHER_UID, WORKSPACE, Fixture, camera, dataset, example, two_projects, wire, workspace


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture(two_projects())
        self.addCleanup(self.fixture.close)
        self.admin = self.fixture.admin
        self.tower = self.fixture.client(OTHER_UID)

    def error(self, code, operation, *args, **kwargs):
        with self.assertRaises(ResourceError) as raised:
            operation(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def acquire(self, *claims, ttl=30, operation_id=None):
        return self.admin.acquire(claims, INTENT, ttl, operation_id)

    def test_atomic_bundles_and_transitive_dependencies(self):
        config = two_projects()
        config["resources"][1]["dependencies"] = [{"resource": WORKSPACE, "capability": "edit", "mode": "exclusive"}]
        self.admin.apply_config(config, 1)
        hold = self.acquire(workspace())
        self.error("RESOURCE_CONFLICT", self.acquire, camera(), dataset())
        self.assertEqual(self.admin.get_resource(CAMERA).holds, ())
        self.assertEqual(self.admin.get_resource(DATASET).holds, ())
        self.admin.release(hold.lease_id, hold.revision, evidence="Fixture activity stopped and output closed")
        bundle = self.acquire(camera(), dataset())
        self.assertEqual({claim.resource_id for claim in bundle.claims}, {CAMERA, DATASET, WORKSPACE})
        self.assertEqual(next(claim.mode for claim in bundle.claims if claim.resource_id == DATASET), LeaseMode.EXCLUSIVE)
        self.assertEqual(bundle.enforcement, Enforcement.COOPERATIVE)

    def test_compatible_shared_capacity_and_exclusive_conflict(self):
        first = self.acquire(camera(LeaseMode.SHARED))
        second = self.tower.acquire([camera(LeaseMode.SHARED)], INTENT, 30)
        conflict = self.error("RESOURCE_CONFLICT", self.acquire, camera(LeaseMode.SHARED))
        self.assertEqual(conflict.details["conflicts"][0]["blocking_mode"], "shared")
        self.assertNotIn(second.lease_id, str(conflict.details))
        self.error("RESOURCE_CONFLICT", self.acquire, camera())
        self.admin.release(first.lease_id, first.revision)
        self.tower.release(second.lease_id, second.revision)
        self.assertEqual(self.acquire(camera()).state, LeaseState.ACTIVE)

    def test_conflict_group_spans_aliases_and_projects(self):
        config = two_projects()
        for item in config["resources"][:2]:
            item["conflict_groups"] = ["same-device"]
        self.admin.apply_config(config, 1)
        lease = self.tower.acquire([dataset()], INTENT, 30)
        error = self.error("RESOURCE_CONFLICT", self.acquire, camera())
        self.assertNotIn(lease.lease_id, str(error.details))
        self.assertEqual(self.admin.get_resource(CAMERA).availability, "reserved")

    def test_concurrent_acquisitions_and_idempotent_replay(self):
        barrier = Barrier(10)

        def try_acquire(index):
            client = self.admin if index % 2 else self.tower
            barrier.wait(timeout=5)
            try:
                return client.acquire([camera()], INTENT, 30)
            except ResourceError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=10) as executor:
            outcomes = list(executor.map(try_acquire, range(10)))
        self.assertEqual(outcomes.count("RESOURCE_CONFLICT"), 9)
        winner = next(result for result in outcomes if result != "RESOURCE_CONFLICT")
        owner = self.admin if winner.project == "thermal-capture" else self.tower
        owner.release(winner.lease_id, winner.revision)
        operation_id = uuid4()
        with ThreadPoolExecutor(max_workers=8) as executor:
            leases = list(executor.map(lambda _: self.acquire(camera(), operation_id=operation_id), range(8)))
        self.assertEqual(len({lease.lease_id for lease in leases}), 1)
        self.error("OPERATION_ID_REUSED", self.acquire, dataset(), operation_id=operation_id)

    def test_unmapped_actor_project_forgery_and_hidden_owner(self):
        self.error("UNAUTHENTICATED", self.fixture.client(9000).host_status)
        self.error("POLICY_DENIED", self.fixture.client(OTHER_UID, "thermal-capture").list_resources)
        forged = self.fixture.service.handle(OTHER_UID, wire("host.status", principal_id="someone-else"))
        self.assertEqual(forged["error"]["code"], "INVALID_REQUEST")
        self.error("RESOURCE_NOT_FOUND", self.tower.get_resource, WORKSPACE)
        self.assertNotIn(WORKSPACE, [resource.resource_id for resource in self.tower.list_resources().items])
        lease = self.acquire(camera())
        self.error("LEASE_NOT_FOUND", self.tower.renew, lease.lease_id, lease.revision, 30)
        self.error("LEASE_NOT_FOUND", self.tower.release, lease.lease_id, lease.revision)
        self.error("POLICY_DENIED", self.tower.set_mode, OperatingMode.NORMAL, 1)
        self.error("POLICY_DENIED", self.tower.list_audit, host_wide=True)
        self.assertEqual(self.tower.get_resource(CAMERA).holds, ())

    def test_same_project_actors_cannot_renew_or_release_each_others_lease(self):
        config = two_projects()
        config["actors"][1]["projects"] = ["thermal-capture"]
        self.admin.apply_config(config, 1)
        lease = self.acquire(workspace())
        for operation in (self.tower.release, self.tower.renew):
            extra = (30,) if operation == self.tower.renew else ()
            self.error("LEASE_NOT_FOUND", operation, lease.lease_id, lease.revision, *extra)
        self.error("POLICY_DENIED", self.tower.resolve_recovery, lease.lease_id, lease.revision, "No process remains")

    def test_policy_effects_phases_intents_and_modes(self):
        config = two_projects()
        config["rules"].extend([
            {"rule_id": "human-review", "effect": "require_approval", "actions": ["lease.acquire"],
             "resources": [CAMERA], "intents": ["test_execute"], "phases": ["development"]},
            {"rule_id": "dataset-prohibited", "effect": "deny", "actions": ["lease.acquire"],
             "resources": [DATASET], "principals": [config["actors"][1]["principal_id"]]},
        ])
        self.admin.apply_config(config, 1)
        self.error("APPROVAL_UNSUPPORTED", self.acquire, camera())
        denial = self.error("POLICY_DENIED", self.tower.acquire, [camera()], INTENT, 30)
        self.assertEqual(denial.details["rule_ids"], ["dataset-prohibited"])
        self.error("POLICY_DENIED", self.admin.acquire, [dataset()], Intent.INSPECT, 30)
        self.error("POLICY_DENIED", self.admin.acquire, [dataset()], Intent.DEPLOY, 30)
        self.error("ENFORCEMENT_UNAVAILABLE", self.admin.acquire, [dataset()], INTENT, 30, require_enforcement=True)
        config["projects"][0]["phase"] = "integration"
        self.admin.apply_config(config, 2)
        self.error("POLICY_DENIED", self.acquire, dataset())
        self.assertEqual(self.admin.host_status().project_phase, "integration")
        config["projects"][0]["phase"] = "development"
        self.admin.apply_config(config, 3)
        lease = self.acquire(dataset())
        self.admin.set_mode(OperatingMode.INSPECTION_ONLY, 1)
        self.error("POLICY_DENIED", self.admin.renew, lease.lease_id, lease.revision, 30)
        self.assertEqual(self.admin.get_lease(lease.lease_id).state, LeaseState.ACTIVE)
        self.admin.release(lease.lease_id, lease.revision)
        self.admin.set_mode(OperatingMode.MAINTENANCE, 2)
        self.error("POLICY_DENIED", self.tower.acquire, [dataset()], INTENT, 30)
        self.assertEqual(self.acquire(dataset()).state, LeaseState.ACTIVE)

    def test_dependency_permissions_are_checked_without_partial_holds(self):
        config = two_projects()
        config["resources"][1]["projects"] = ["thermal-capture"]
        self.admin.apply_config(config, 1)
        self.error("POLICY_DENIED", self.tower.acquire, [camera()], INTENT, 30)
        self.assertEqual(self.admin.get_resource(CAMERA).holds, ())

    def test_inspection_rules_cannot_grant_hardware_intent(self):
        config = two_projects()
        config["resources"][2]["capabilities"][0]["intents"] = ["develop"]
        self.admin.apply_config(config, 1)
        self.assertEqual(self.admin.get_resource(WORKSPACE).capabilities[0].intents, (Intent.DEVELOP,))
        self.error("CAPABILITY_UNAVAILABLE", self.acquire, workspace())

    def test_elapsed_clock_and_revisions_fence_control_plane_operations(self):
        lease = self.acquire(workspace(), ttl=3)
        self.fixture.clock.advance(1, wall=10**6)
        renewed = self.admin.renew(lease.lease_id, lease.revision, 4)
        self.error("REVISION_MISMATCH", self.admin.release, lease.lease_id, lease.revision)
        self.fixture.clock.advance(4, wall=-2 * 10**6)
        stale = self.error("LEASE_STALE", self.admin.renew, renewed.lease_id, renewed.revision, 30)
        self.assertEqual(stale.details["reason"], "HEARTBEAT_EXPIRED")
        self.error("RESOURCE_QUARANTINED", self.acquire, workspace())
        fenced = self.admin.get_lease(lease.lease_id)
        self.admin.resolve_recovery(fenced.lease_id, fenced.revision, "Verified fixture writes and worker stopped")
        replacement = self.acquire(workspace())
        self.assertNotEqual(replacement.lease_id, lease.lease_id)
        self.error("LEASE_STALE", self.admin.renew, renewed.lease_id, renewed.revision, 30)
        self.assertEqual(self.admin.get_lease(replacement.lease_id).state, LeaseState.ACTIVE)

    def test_heartbeat_cannot_extend_past_hard_deadline(self):
        config = two_projects()
        config["rules"][1]["max_lease_seconds"] = 10
        self.admin.apply_config(config, 1)
        self.error("POLICY_LIMIT", self.acquire, workspace(), ttl=121)
        lease = self.acquire(workspace(), ttl=7)
        self.fixture.clock.advance(6)
        renewed = self.admin.renew(lease.lease_id, lease.revision, 100)
        self.assertEqual(renewed.heartbeat_deadline, renewed.hard_deadline)
        self.assertEqual(datetime.fromisoformat(renewed.hard_deadline), datetime.fromisoformat(lease.hard_deadline))

    def test_restart_and_boot_change_preserve_uncertain_holds(self):
        op = uuid4()
        lease = self.acquire(workspace(), operation_id=op)
        host = self.admin.host_status().host_id
        self.fixture.restart()
        self.admin = self.fixture.admin
        self.assertEqual(self.admin.host_status().host_id, host)
        self.assertEqual(self.acquire(workspace(), operation_id=op), lease)
        self.assertEqual(self.admin.get_lease(lease.lease_id).reason, "DAEMON_RESTART")
        self.error("RESOURCE_QUARANTINED", self.acquire, workspace())
        simulated = self.acquire(camera())
        self.fixture.clock.moment = replace(self.fixture.clock.now(), boot_id="next-boot", elapsed=2)
        self.fixture.restart()
        self.admin = self.fixture.admin
        self.assertEqual(self.admin.get_lease(simulated.lease_id).state, LeaseState.RELEASED)
        self.assertEqual(self.admin.get_lease(lease.lease_id).state, LeaseState.QUARANTINED)
        self.assertTrue(any(event.reason == "HOST_REBOOT" for event in self.admin.list_audit().items))

    def test_strict_release_and_outstanding_lease_limit(self):
        config = two_projects()
        config["rules"][1]["max_active_leases"] = 1
        self.admin.apply_config(config, 1)
        lease = self.acquire(workspace())
        self.error("RECOVERY_EVIDENCE_REQUIRED", self.admin.release, lease.lease_id, lease.revision)
        self.error("RECOVERY_NOT_PENDING", self.admin.resolve_recovery, lease.lease_id, lease.revision, "Checked")
        self.error("POLICY_LIMIT", self.acquire, camera())
        result = self.admin.release(lease.lease_id, lease.revision, evidence="Workspace writes stopped")
        self.assertEqual(result.state, LeaseState.RELEASED)
        self.assertEqual(self.acquire(camera()).state, LeaseState.ACTIVE)

    def test_config_changes_are_transactional_and_ids_stable(self):
        original = self.admin.get_resource(CAMERA)
        lease = self.acquire(camera())
        config = two_projects()
        config["resources"][0]["binding"]["fixture"] = "replacement"
        self.error("CONFIG_CONFLICT", self.admin.apply_config, config, 1)
        self.assertEqual(self.admin.host_status().config_revision, 1)
        self.admin.release(lease.lease_id, lease.revision)
        config["resources"][0]["name"] = "renamed-camera"
        self.admin.apply_config(config, 1)
        new = self.admin.get_resource("renamed-camera")
        self.assertEqual(new.resource_id, original.resource_id)
        self.assertEqual(new.binding_generation, original.binding_generation + 1)
        config["resources"][0]["administrative_state"] = "retired"
        self.admin.apply_config(config, 2)
        self.error("RESOURCE_UNAVAILABLE", self.admin.acquire, [Claim(CAMERA, "capture", LeaseMode.EXCLUSIVE)], INTENT, 30)
        config["resources"][0]["administrative_state"] = "enabled"
        self.error("CONFIG_CONFLICT", self.admin.apply_config, config, 3)
        config = two_projects()
        config["actors"][1]["uid"] = OTHER_UID + 1
        self.error("CONFIG_CONFLICT", self.admin.apply_config, config, 3)

    def test_all_configured_kinds_and_freshness_for_operator_reports(self):
        config = two_projects()
        physical = {
            "usb": {"vendor_id": "1234", "product_id": "5678", "serial": "USB1"},
            "serial": {"device": "/devices/serial"}, "can": {"interface": "virtual-can"},
            "camera": {"device": "/devices/camera"}, "power_controller": {"endpoint": "fixture"},
            "instrument": {"endpoint": "meter"}, "development_directory": {"path": "/fake/work"},
            "test_dataset": {"path": "/fake/data"},
        }
        for kind, binding in physical.items():
            config["resources"].append({"resource_id": str(uuid4()), "name": kind, "kind": kind, "steward": "fixture",
                                        "projects": ["thermal-capture"], "binding": binding, "capabilities": [{"name": "use"}]})
        self.admin.apply_config(config, 1)
        self.assertEqual({resource.kind.value for resource in self.admin.list_resources().items}, set(physical) | {"simulated"})
        claim = Claim("camera", "use", LeaseMode.EXCLUSIVE)
        self.error("RESOURCE_UNAVAILABLE", self.acquire, claim)
        camera_config = next(item for item in config["resources"] if item["kind"] == "camera")
        first_report = str(uuid4())
        camera_config["observation"] = {"presence": "present", "state": "ready", "max_age_seconds": 5, "report_id": first_report}
        self.admin.apply_config(config, 2)
        lease = self.acquire(claim)
        release = self.admin.release(lease.lease_id, lease.revision)
        self.assertEqual(release.state, LeaseState.QUARANTINED)
        self.admin.resolve_recovery(release.lease_id, release.revision, "Verified simulated camera binding stopped")
        repeated = self.acquire(claim)
        self.fixture.clock.advance(5)
        self.assertEqual(self.admin.get_resource("camera").presence, "unknown")
        self.assertEqual(self.admin.get_lease(repeated.lease_id).reason, "OBSERVATION_UNCERTAIN")
        self.admin.apply_config(config, 3)
        self.assertEqual(self.admin.get_resource("camera").presence, "unknown")
        camera_config["observation"]["report_id"] = str(uuid4())
        self.admin.apply_config(config, 4)
        self.assertEqual(self.admin.get_resource("camera").presence, "present")
        camera_config["observation"]["report_id"] = first_report
        self.error("CONFIG_CONFLICT", self.admin.apply_config, config, 5)

    def test_audit_pagination_redaction_and_order(self):
        lease = self.acquire(camera())
        self.error("RESOURCE_CONFLICT", self.acquire, camera())
        self.admin.release(lease.lease_id, lease.revision)
        self.tower.list_resources()
        page = self.admin.list_audit(limit=2)
        other_page = self.admin.list_audit(after=page.next_cursor)
        rows = page.items + other_page.items
        self.assertEqual([event.sequence for event in rows], sorted({event.sequence for event in rows}))
        self.assertTrue(all(event.project == "thermal-capture" for event in rows))
        self.assertTrue(any(event.reason == "RESOURCE_CONFLICT" for event in rows))
        self.assertTrue(any(event.reason == "OWNER_RELEASED" for event in rows))
        self.assertTrue(any(event.project == "tower" for event in self.admin.list_audit(host_wide=True).items))
        self.assertIsNotNone(other_page.resume_cursor)
        self.assertEqual(self.admin.list_audit(after=other_page.resume_cursor).items, ())
        self.error("INVALID_REQUEST", self.admin.list_resources, after=page.next_cursor)

    def test_audit_write_failure_rolls_back_acquisition_and_idempotency_record(self):
        op = uuid4()
        with self.fixture.store.transaction() as db:
            db.execute("CREATE TRIGGER reject_audit BEFORE INSERT ON audit BEGIN SELECT RAISE(ABORT, 'simulated audit failure'); END")
        self.error("STORAGE_FAILURE", self.acquire, camera(), operation_id=op)
        with self.fixture.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM holds").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM operations").fetchone()[0], 0)
            db.execute("DROP TRIGGER reject_audit")
        self.assertEqual(self.acquire(camera(), operation_id=op).state, LeaseState.ACTIVE)

    def test_busy_write_is_retryable(self):
        with self.fixture.store.transaction():
            error = self.error("SERVICE_BUSY", self.acquire, camera())
        self.assertTrue(error.retryable)
        self.assertEqual(self.acquire(camera()).state, LeaseState.ACTIVE)


class ConfigTests(unittest.TestCase):
    def test_resource_name_cannot_point_to_another_resource_id(self):
        config = example()
        owner = next(resource for resource in config["resources"] if resource["resource_id"][0] in "abcdef")
        alias = owner["resource_id"]
        other = next(resource for resource in config["resources"] if resource is not owner)
        original = other["name"]
        other["name"] = alias
        with self.assertRaisesRegex(ResourceError, "match another resource"):
            parse_config(config, ADMIN_UID)
        other["name"] = original
        owner["name"] = alias
        parsed = parse_config(config, ADMIN_UID)
        self.assertEqual(parsed.resource_names[alias]["resource_id"], alias)

    def test_validate_invalid_configs(self):
        def cyclic(config):
            config["resources"][1]["dependencies"] = [{"resource": CAMERA, "capability": "capture", "mode": "exclusive"}]

        def bad_actor(config):
            config["actors"][0]["uid"] = True

        def duplicate_id(config):
            config["resources"][1]["resource_id"] = CAMERA

        def bad_mode(config):
            config["resources"][1]["capabilities"][0]["modes"] = ["read-only"]

        for change in (cyclic, bad_actor, duplicate_id, bad_mode):
            with self.subTest(change=change.__name__):
                config = example()
                change(config)
                with self.assertRaises(ResourceError):
                    parse_config(config, ADMIN_UID)
