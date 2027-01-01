"""С-03 и Д-04 на виртуальных часах. Никаких внешних систем."""

import json
import unittest

import domain


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.state = domain.initial()

    def play(self, *actions):
        for action in actions:
            screen = domain.view(self.state)
            self.assertIn(action, dict(screen["actions"]))
            domain.apply(self.state, action)
            self.state = json.loads(json.dumps(self.state))
        return domain.view(self.state)

    def rejected(self, *actions):
        before = json.dumps(self.state)
        for action in actions:
            with self.subTest(action=action), self.assertRaises(ValueError):
                domain.apply(self.state, action)
            self.assertEqual(before, json.dumps(self.state))

    def test_S01_capacity_opens_once_and_recovers_on_seventh_sample(self):
        opened = self.play("start")
        self.assertEqual("P2 · Открыт", opened["heading"])
        self.assertEqual([88, 91, 94, 92], self.state["values"])
        self.assertEqual(4, self.state["incidents"][0]["opened"])
        for value in (89, 84):
            current = self.play("next")
            self.assertEqual(f"{value} %", dict(current["stats"])["Заполнение"])
            self.assertEqual("P2 · Открыт", current["heading"])
        closed = self.play("next")
        self.assertEqual("P2 · Закрыт", closed["heading"])
        self.assertEqual([88, 91, 94, 92, 89, 84, 83], self.state["values"])
        self.assertEqual(1, len(self.state["incidents"]))
        self.assertEqual(7, self.state["incidents"][0]["closed"])
        # Условие исчезло в момент напоминания. Второго сообщения нет.
        self.assertEqual([4], self.state["incidents"][0]["messages"])

    def test_S01_missing_before_open_interrupts_high_readings(self):
        gap = self.play("start_gap")
        self.assertEqual("Пропуск телеметрии", gap["heading"])
        self.assertEqual("—", dict(gap["stats"])["Заполнение"])
        self.play("next", "next")
        self.assertEqual([], self.state["incidents"])
        self.assertEqual([{"opened": 4, "closed": 5}], self.state["gaps"])
        self.assertEqual("P2 · Открыт", self.play("next")["heading"])
        self.assertEqual(7, self.state["incidents"][0]["opened"])
        self.assertEqual("P2 · Закрыт", self.play("next", "next", "next")["heading"])

    def test_S01_missing_during_recovery_does_not_close_p2(self):
        before = self.play("start", "next", "next")
        gap = self.play("gap")
        self.assertEqual(before["evidence"], gap["evidence"][:-1])
        self.assertEqual("P2 · Открыт", gap["heading"])
        self.assertEqual(0, self.state["low"])
        self.assertEqual([4, 7], self.state["incidents"][0]["messages"])
        self.assertIn("напоминание", dict(gap["facts"])["Канал владельца · DEMO"])
        after = self.play("next")
        self.assertEqual(83, self.state["values"][-1])
        self.assertEqual("P2 · Открыт", after["heading"])
        self.assertEqual([{"opened": 7, "closed": 8}], self.state["gaps"])
        self.assertEqual("P2 · Закрыт", self.play("next")["heading"])
        self.assertEqual(9, self.state["incidents"][0]["closed"])

    def test_S02_smart_unknown_even_when_capacity_recovers(self):
        for step in ((), ("start",), ("next",), ("next",), ("next",)):
            current = self.play(*step)
            self.assertIn("неизвестно", dict(current["facts"])["SMART · нет данных"])
            self.assertNotIn("исправен", json.dumps(current, ensure_ascii=False))
        self.assertEqual("83 %", dict(current["stats"])["Заполнение"])
        self.assertIn("пропущено 1", dict(current["facts"])["Проверки за серию"])

    def test_ack_stops_reminder_without_changing_samples_or_cause(self):
        self.play("start")
        self.assertEqual("P2 · Принят в работу", self.play("ack")["heading"])
        self.assertEqual([88, 91, 94, 92], self.state["values"])
        self.rejected("ack", "close")
        self.play("next", "next", "gap")
        incident = self.state["incidents"][0]
        self.assertEqual([4], incident["messages"])
        self.assertIsNone(incident["closed"])
        self.assertEqual("P2 · Закрыт", self.play("next", "next")["heading"])

    def test_thresholds_are_inclusive_at_90_and_strict_at_85(self):
        for value in (90, 90, 89, 90, 90, 90, 91, 92, 84, 85, 84, 83):
            domain._sample(self.state, value)
        self.assertEqual(1, len(self.state["incidents"]))
        incident = self.state["incidents"][0]
        self.assertEqual((6, 12), (incident["opened"], incident["closed"]))

    def test_stale_data_interrupts_series_and_adjacent_gaps_merge(self):
        self.play("start", "next", "next")
        domain._sample(self.state, 81, age=421)
        domain._sample(self.state, None)
        self.assertEqual(0, self.state["low"])
        self.assertEqual([{"opened": 7, "closed": None}], self.state["gaps"])
        domain._sample(self.state, 83, age=420)
        self.assertIsNone(self.state["incidents"][0]["closed"])
        self.assertEqual(9, self.state["gaps"][0]["closed"])
        domain._sample(self.state, 84)
        self.assertEqual(10, self.state["incidents"][0]["closed"])

    def test_repeated_risk_creates_new_incident_after_recovery(self):
        for value in (90, 91, 94, 84, 82, 91, 94, 92):
            domain._sample(self.state, value)
        self.assertEqual([3, 8], [event["opened"] for event in self.state["incidents"]])
        self.assertEqual([5, None], [event["closed"] for event in self.state["incidents"]])

    def test_invalid_values_rejected_without_state_change(self):
        for value, age in ((True, 0), (101, 0), (-1, 0), ("90%", 0), (50, -1), (80, False)):
            with self.subTest(value=value, age=age), self.assertRaises(ValueError):
                domain._sample(self.state, value, age=age)
            self.assertEqual(domain.initial(), self.state)

    def test_rejects_unavailable_or_unsolicited_actions(self):
        self.rejected("next", "ack", "gap", "reset", "restart", "role", "set_threshold", [], None)
        self.play("start")
        self.rejected("gap", "start", "start_gap", "close", "delete_files")
        self.play("next", "next", "next")
        self.rejected("next", "ack", "gap", "start")

    def test_view_contract(self):
        for step in ((), ("start",), ("ack",), ("next",), ("next",), ("gap",), ("next",), ("next",)):
            current = self.play(*step)
            self.assertEqual({"heading", "summary", "stats", "facts", "actions", "evidence"}, set(current))
            self.assertTrue(current["evidence"])
            self.assertLessEqual(len(current["stats"]), 3)
            for section in ("stats", "facts", "actions"):
                for key, value in current[section]:
                    self.assertIsInstance(key, str)
                    self.assertIsInstance(value, str)
                    if section == "actions":
                        self.assertRegex(key, r"^[a-z][a-z0-9_]{0,39}$")


if __name__ == "__main__":
    unittest.main()
