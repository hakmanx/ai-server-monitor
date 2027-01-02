"""S03 / S04. Only in-memory observations and disposable DEMO state."""
from unittest import TestCase

import test_http
from domain import StorageSample, storage_snapshot, MAX_AGE, BACKUP_MAX_AGE
from engine import ROUTE


class Storage(TestCase):
    setUp = test_http.HTTP.setUp
    launch = test_http.HTTP.launch
    stop = test_http.HTTP.stop
    login = test_http.HTTP.login
    call = test_http.HTTP.call
    step = test_http.HTTP.step

    def test_S03_directory_alone_is_insufficient(self):
        data = self.step("storage_detached")
        card = data["storage"]
        self.assertIs(card["directory"], True)
        self.assertNotEqual(card["actual"], card["volume"])
        self.assertEqual(card["open"], ["mount"])
        self.assertIn("записи в другой раздел", data["audit"][0]["rule"])
        for changes in (dict(actual_volume="other"), dict(mounted=False), dict(directory=False)):
            self.assertEqual(storage_snapshot(StorageSample(**changes))["open"], ["mount"])

    def test_S04_one_card_replay_restart_without_ai(self):
        progress = self.step("start")
        off = self.step("ai_offline")
        data = self.step("storage_pair", off["rev"], "s04-replay")
        self.assertEqual(data["ai"]["attempts"], 0)
        self.assertEqual(data["view"], progress["view"])
        card = data["storage"]
        self.assertEqual((card["priority"], card["open"]), ("P1", ["array", "backup"]))
        self.assertEqual(sum(c["status"] == "risk" for c in card["checks"]), 2)
        for text in ("Массив деградировал", "Копия просрочена"):
            self.assertIn(text, data["audit"][0]["rule"])
        self.stop()
        self.launch()
        self.login()
        self.assertEqual(self.call()["storage"], card)
        self.assertEqual(self.step("storage_pair", off["rev"], "s04-replay"), data)
        self.assertEqual(self.call()["audit"], data["audit"])
        self.assertEqual(self.step("storage_pair")["storage"], card)
        self.assertEqual(len(self.call(ROUTE + "/outbox")["events"]), 1)

    def test_S04_different_volumes_do_not_combine(self):
        pair = StorageSample(degraded=True, last_success_h=32)
        for field, expected in (("array_volume", "backup"), ("backup_volume", "array")):
            card = storage_snapshot(pair._replace(**{field: "other"}))
            self.assertEqual(card["open"], [expected])
            self.assertEqual(card["priority"], "P2")
            self.assertIn("unknown", [c["status"] for c in card["checks"]])

    def test_no_false_recovery_on_gap_then_partial_then_clear(self):
        self.step("storage_pair")
        gap = self.step("storage_gap")["storage"]
        self.assertEqual(gap["pending"], ["array", "backup"])
        self.assertEqual(gap["priority"], "P1")
        self.assertEqual([c["status"] for c in gap["checks"]], ["unknown"] * 3)
        partial = self.step("storage_partial")["storage"]
        self.assertEqual((partial["priority"], partial["open"]), ("P2", ["backup"]))
        clear = self.step("storage_ok")["storage"]
        self.assertIsNone(clear["priority"])
        self.assertEqual(clear["open"], [])
        self.assertEqual([c["status"] for c in clear["checks"]], ["ok"] * 3)
        self.assertEqual(self.call(ROUTE + "/outbox")["events"], [])

    def test_absent_stale_and_invalid_are_unknown(self):
        for changes in (dict(actual_volume=None, degraded=None, last_success_h=None),
                        dict(mount_age_s=MAX_AGE+1, array_age_s=MAX_AGE+1,
                             report_age_s=BACKUP_MAX_AGE+1),
                        dict(mounted=None, array_age_s=-1, last_success_h=-1),
                        dict(directory=None, degraded=0, last_success_h=True)):
            card = storage_snapshot(StorageSample(**changes))
            self.assertEqual([c["status"] for c in card["checks"]], ["unknown"] * 3)
            self.assertIsNone(card["priority"])

    def test_missing_signal_cannot_create_new_escalation(self):
        first = storage_snapshot(StorageSample(degraded=True))
        second = storage_snapshot(StorageSample(degraded=None, last_success_h=32), first)
        self.assertEqual(second["priority"], "P2")
        self.assertEqual(second["pending"], ["array"])

    def test_age_boundaries(self):
        current = StorageSample(last_success_h=24, report_age_s=BACKUP_MAX_AGE,
                                array_age_s=MAX_AGE, mount_age_s=MAX_AGE)
        self.assertEqual([c["status"] for c in storage_snapshot(current)["checks"]], ["ok"] * 3)
        self.assertEqual(storage_snapshot(current._replace(last_success_h=25))["open"], ["backup"])

    def test_client_cannot_inject_or_request_operations(self):
        for field in ("path", "volume", "host", "command", "degraded"):
            self.call(data={"action": "storage_ok", field: "override"}, status=422)
        for action in ("mount", "repair", "start_backup"):
            self.step(action, status=422)
        self.call(data={"action": "storage_pair"}, status=401, **{"X-Session": ""})
        self.assertIsNone(self.call()["storage"])

    def test_S07_fresh_copy_cannot_clear_failed_restore(self):
        failed = self.step("storage_restore_failed")
        card = failed["storage"]
        self.assertTrue(card["restore_risk"])
        self.assertEqual((card["priority"], card["open"]), ("P2", ["backup"]))
        self.assertIn("Возраст 8 ч", card["checks"][-1]["note"])
        self.assertIn("Пригодность копии не подтверждена", failed["audit"][0]["rule"])
        for action in ("storage_gap", "storage_ok"):
            card = self.step(action)["storage"]
            self.assertTrue(card["restore_risk"])
            self.assertEqual(card["pending"], ["backup"])
        passed = self.step("storage_restore_passed")["storage"]
        self.assertFalse(passed["restore_risk"])
        self.assertEqual(passed["open"], [])

    def test_S08_observer_opens_once_on_third_consecutive_miss(self):
        self.step("storage_pair")
        for _ in range(2):
            self.assertFalse(self.step("observer_miss")["observer"]["lost"])
        self.assertEqual(self.step("observer_signal")["observer"]["missed"], 0)
        for count in (1, 2):
            card = self.step("observer_miss")["observer"]
            self.assertEqual((card["missed"], card["lost"], card["event"]), (count, False, None))
        opened = self.step("observer_miss")
        self.assertEqual(opened["observer"]["elapsed_s"], 360)
        self.assertTrue(opened["observer"]["lost"])
        self.assertIn("Причина не установлена", opened["audit"][0]["rule"])
        self.stop()
        self.launch()
        self.login()
        self.assertEqual(self.call()["observer"], opened["observer"])
        fourth = self.step("observer_miss")
        self.assertTrue(fourth["observer"]["lost"])
        self.assertIsNone(fourth["observer"]["event"])
        restored = self.step("observer_signal")
        self.assertFalse(restored["observer"]["lost"])
        self.assertEqual(restored["observer"]["missed"], 0)
        self.assertEqual(restored["storage"], opened["storage"])
        self.assertEqual(self.call(ROUTE + "/outbox")["events"], [])
