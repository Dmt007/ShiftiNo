from unittest import TestCase

from shiftino_platform import quests
from shiftino_platform.db import Database


class QuestTests(TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO users(source_user_id,name,mobile,is_active,first_seen_at,last_seen_at,source_payload)
                VALUES('worker-1','Worker 1','09120000001',1,'2026-01-01','2026-01-01','{}')""")

    def test_attendance_quest_snapshots_and_completes_once(self):
        quest_id = quests.create(self.db, {
            "name": "Three presences", "objective": "attendance", "variant": "consecutive",
            "event_type": "attendance_confirmed", "target_count": "2", "reward_tomans": "200000",
            "starts_at": "2026-12-01", "ends_at": "2026-12-31",
        })
        self.assertEqual(quests.snapshot_audience(self.db, quest_id), 1)
        quests.activate(self.db, quest_id)
        first = quests.apply_event(self.db, source_event_id="event-1", source_user_id="worker-1",
                                   event_type="attendance_confirmed", event_at="2026-12-02", status="present_full")
        self.assertEqual((first[0]["progress"], first[0]["completed"]), (1, False))
        second = quests.apply_event(self.db, source_event_id="event-2", source_user_id="worker-1",
                                    event_type="attendance_confirmed", event_at="2026-12-03", status="present")
        self.assertEqual((second[0]["progress"], second[0]["completed"], second[0]["reward_tomans"]), (2, True, 200000))
        self.assertEqual(quests.apply_event(self.db, source_event_id="event-2", source_user_id="worker-1",
                                            event_type="attendance_confirmed", event_at="2026-12-03", status="present"), [])
        member = quests.members(self.db, quest_id)[0]
        self.assertEqual((member["current_progress"], member["status"], member["reward_status"]), (2, "completed", "earned"))

    def test_non_presence_event_does_not_progress_attendance_quest(self):
        quest_id = quests.create(self.db, {
            "name": "Presence", "objective": "attendance", "variant": "basic",
            "event_type": "attendance_confirmed", "target_count": "1", "reward_tomans": "100",
            "starts_at": "2026-12-01", "ends_at": "2026-12-31",
        })
        quests.snapshot_audience(self.db, quest_id)
        quests.activate(self.db, quest_id)
        self.assertEqual(quests.apply_event(self.db, source_event_id="event-1", source_user_id="worker-1",
                                             event_type="attendance_confirmed", event_at="2026-12-02", status="absent"), [])

    def test_sms_dispatch_and_consecutive_reset(self):
        quest_id = quests.create(self.db, {
            "name": "Consecutive", "objective": "attendance", "variant": "low_attendance",
            "event_type": "attendance_confirmed", "target_count": "2", "reward_tomans": "100",
            "starts_at": "2026-12-01", "ends_at": "2026-12-31", "progress_mode": "consecutive",
            "min_shifts": "0", "max_shifts": "1000", "min_attendance_rate": "0", "max_attendance_rate": "100",
            "sms_progress_template": "{name}:{progress}/{target}",
        })
        quests.snapshot_audience(self.db, quest_id)
        quests.activate(self.db, quest_id)
        quests.apply_event(self.db, source_event_id="event-1", source_user_id="worker-1",
                           event_type="attendance_confirmed", event_at="2026-12-02", status="present")
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM quest_sms_dispatches WHERE stage='progress'"), 1)
        quests.apply_event(self.db, source_event_id="event-absent", source_user_id="worker-1",
                           event_type="attendance_confirmed", event_at="2026-12-03", status="absent")
        self.assertEqual(self.db.scalar("SELECT current_progress FROM quest_members WHERE quest_id=?", (quest_id,)), 0)
