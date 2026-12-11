"""Tests for size tags and Today-order priority. Run: python3 -m unittest test_plan"""
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import db
import things_bridge
from models import ThingsTask
from stacking import assign_slots

DAY = date(2026, 11, 20)


def at(h, m=0):
    return datetime(DAY.year, DAY.month, DAY.day, h, m)


def task(tid, minutes=30):
    return ThingsTask(tid, tid, DAY, None, None, None, False, duration_minutes=minutes)


class StackingTests(unittest.TestCase):
    def test_default_tasks_stack_in_30_minute_slots(self):
        out = assign_slots(DAY, [task("a"), task("b")], [], {})
        self.assertEqual(out["a"], (at(8), at(8, 30)))
        self.assertEqual(out["b"], (at(8, 30), at(9)))

    def test_durations_are_respected_and_back_to_back(self):
        out = assign_slots(DAY, [task("a", 60), task("b", 15), task("c", 120), task("d")], [], {})
        self.assertEqual(out["a"], (at(8), at(9)))
        self.assertEqual(out["b"], (at(9), at(9, 15)))
        self.assertEqual(out["c"], (at(9, 15), at(11, 15)))
        self.assertEqual(out["d"], (at(11, 15), at(11, 45)))

    def test_long_task_skips_a_meeting_it_would_overlap(self):
        meeting = [(at(9), at(10))]
        out = assign_slots(DAY, [task("a", 120)], meeting, {})
        self.assertEqual(out["a"], (at(10), at(12)))

    def test_order_given_is_priority(self):
        out = assign_slots(DAY, [task("urgent"), task("later")], [], {})
        self.assertLess(out["urgent"][0], out["later"][0])

    def test_overflow_stays_on_the_same_day(self):
        tasks = [task(f"t{i}", 120) for i in range(7)]
        out = assign_slots(DAY, tasks, [], {})
        for start, end in out.values():
            self.assertEqual(start.date(), DAY)
            self.assertEqual(end.date() if end.time() != datetime.min.time() else DAY, DAY)


class SizeTagTests(unittest.TestCase):
    def test_no_tag_is_default(self):
        self.assertEqual(things_bridge.duration_from_tags([]), 30)
        self.assertEqual(things_bridge.duration_from_tags(["thuis"]), 30)

    def test_size_tags_case_insensitive(self):
        self.assertEqual(things_bridge.duration_from_tags(["@15m"]), 15)
        self.assertEqual(things_bridge.duration_from_tags(["@1U"]), 60)
        self.assertEqual(things_bridge.duration_from_tags(["x", "@2u"]), 120)

    def test_largest_wins(self):
        self.assertEqual(things_bridge.duration_from_tags(["@15m", "@2u"]), 120)


class ParserTests(unittest.TestCase):
    def test_rank_follows_today_order_and_sizes_parse(self):
        rows = [
            "A\tEerst\t2026-11-20\t\t\t\t1\t@1u",
            "B\tWacht\t2026-11-20\t\t\t\t1\t@w",
            "C\tTweede\t2026-11-20\t\t\t\t1\t",
            "D\tLater\t2026-11-25\t\t\t\t0\t@15m",
        ]
        things_bridge._run_osascript = lambda s: "\n".join(rows)
        got = {t.things_id: t for t in things_bridge.list_active_tasks()}
        self.assertNotIn("B", got)
        self.assertEqual((got["A"].today_rank, got["A"].duration_minutes), (0, 60))
        self.assertEqual((got["C"].today_rank, got["C"].duration_minutes), (1, 30))
        self.assertEqual((got["D"].today_rank, got["D"].duration_minutes), (None, 15))


class MigrationTests(unittest.TestCase):
    def test_old_database_gets_new_columns_and_keeps_rows(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            con = sqlite3.connect(path)
            con.execute(
                """CREATE TABLE task_map (
                    things_id TEXT PRIMARY KEY, cal_uid TEXT UNIQUE, things_title TEXT NOT NULL,
                    synced_date TEXT NOT NULL, synced_start_time TEXT NOT NULL,
                    synced_end_time TEXT NOT NULL, user_pinned INTEGER NOT NULL DEFAULT 0,
                    pinned_start_time TEXT, pinned_end_time TEXT, last_synced_at TEXT NOT NULL,
                    things_mod_at TEXT, creation_date TEXT)"""
            )
            con.execute(
                "INSERT INTO task_map VALUES ('x','u','t','2026-11-20','s','e',0,NULL,NULL,'n',NULL,NULL)"
            )
            con.commit()
            con.close()
            db.init_db(path)
            with db.connect(path) as conn:
                rec = db.get_record(conn, "x")
                self.assertEqual((rec.duration_minutes, rec.priority_rank), (30, None))
                db.update_plan(conn, "x", 60, 3)
                rec = db.get_record(conn, "x")
                self.assertEqual((rec.duration_minutes, rec.priority_rank), (60, 3))
                # rewriting the record (as Phase 3/4 do) must not reset the plan
                db.upsert_record(conn, rec.__class__(**{**rec.__dict__, "duration_minutes": 30, "priority_rank": None}))
                rec = db.get_record(conn, "x")
                self.assertEqual((rec.duration_minutes, rec.priority_rank), (60, 3))


class ZonderWhenTests(unittest.TestCase):
    RAW = (
        "Anytime\tA1\tBel Piet\t\t@w\tProject X\n"
        "Anytime\tA2\tBegroting\t2026-12-20\t\t\n"
        "Someday\tS1\tOoit\t\t\tThuis\n"
        "Inbox\tI1\tLos idee\t\t\t\n"
        "kapot\n"
    )

    def test_parse_skips_malformed_rows(self):
        import zonder_when
        self.assertEqual(len(zonder_when.parse(self.RAW)), 4)

    def test_projects_group_comes_first(self):
        import zonder_when
        rows = zonder_when.parse("Projecten\tP1\tTaak in project\t\t\tDak\n" + self.RAW)
        text = zonder_when.render(rows)
        self.assertIn("== Projecten (1) ==", text)
        self.assertLess(text.index("Projecten"), text.index("== Anytime"))
        self.assertIn("Totaal: 5", text)

    def test_render_groups_by_list_and_filters_deadline(self):
        import zonder_when
        rows = zonder_when.parse(self.RAW)
        text = zonder_when.render(rows)
        self.assertIn("== Anytime (2) ==", text)
        self.assertIn("deadline 2026-12-20", text)
        self.assertIn("Totaal: 4", text)
        text = zonder_when.render(rows, only_no_deadline=True)
        self.assertIn("== Anytime (1) ==", text)
        self.assertNotIn("Begroting", text)
        self.assertIn("Totaal: 3", text)


class RollForwardTests(unittest.TestCase):
    """Rolled-forward and new Today tasks end up in 30-minute slots, not one block."""

    def setUp(self):
        import sync
        self.sync = sync
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        db.init_db(self.path)
        self.cal = {}  # uid -> (things_id, start, end)
        self.n = 0

        def create_event(title, start_dt, end_dt, things_id, **kw):
            self.n += 1
            uid = f"u{self.n}"
            self.cal[uid] = (things_id, start_dt, end_dt)
            return uid

        def update_event_times(uid, s, e, **kw):
            tid, _, _ = self.cal[uid]
            self.cal[uid] = (tid, s, e)

        self.saved = {}
        cb = sync.calendar_bridge
        for name, fn in (("create_event", create_event),
                         ("update_event_times", update_event_times),
                         ("delete_event", lambda uid, **kw: self.cal.pop(uid, None))):
            self.saved[name] = getattr(cb, name)
            setattr(cb, name, fn)
        self.saved_busy = sync._busy_slots
        sync._busy_slots = lambda conn, a, b: {}

    def tearDown(self):
        for name, fn in self.saved.items():
            setattr(self.sync.calendar_bridge, name, fn)
        self.sync._busy_slots = self.saved_busy
        self.tmp.cleanup()

    def events(self):
        return sorted((s, e) for _, s, e in self.cal.values())

    def test_new_events_are_created_at_their_stacked_slot(self):
        from models import SyncSummary
        from datetime import timedelta
        today = date.today()
        # two left over from yesterday (roll forward), two planned for today
        tasks = {
            t.things_id: t for t in (
                ThingsTask(f"t{i}", f"t{i}", today - timedelta(days=1 if i < 2 else 0),
                           None, None, None, True, today_rank=i)
                for i in range(4)
            )
        }
        with db.connect(self.path) as conn:
            summary = SyncSummary()
            self.sync.phase_things_to_calendar(conn, tasks, {}, summary)
            self.sync.phase_restack(conn, summary)
            def t(h, m=0):
                return datetime(today.year, today.month, today.day, h, m)
            self.assertEqual(
                self.events(),
                [(t(8), t(8, 30)), (t(8, 30), t(9)), (t(9), t(9, 30)), (t(9, 30), t(10))],
            )
            for r in db.records_for_date(conn, today.isoformat()):
                self.assertIsNotNone(r.cal_uid)

    def test_exchange_revert_to_placeholder_is_not_a_pin(self):
        from models import CalEvent, SyncRecord, SyncSummary
        with db.connect(self.path) as conn:
            db.upsert_record(conn, SyncRecord(
                "a", "u1", "a", DAY.isoformat(), "2026-11-20T09:00:00", "2026-11-20T09:30:00",
                False, None, None, "n", None, None))
            summary = SyncSummary()
            ev = CalEvent("u1", "a", at(8), at(8, 30), "", things_id="a")
            self.sync.phase_calendar_to_things(conn, {}, [ev], summary)
            self.assertFalse(db.get_record(conn, "a").user_pinned)
            self.assertEqual(summary.pinned, 0)
            self.assertIn(DAY.isoformat(), summary.affected_dates)

    def test_tasks_pinned_together_on_placeholder_are_released(self):
        from models import SyncRecord, SyncSummary
        with db.connect(self.path) as conn:
            for i in range(3):
                uid = f"p{i}"
                self.cal[uid] = (f"t{i}", at(8), at(8, 30))
                db.upsert_record(conn, SyncRecord(
                    f"t{i}", uid, f"t{i}", DAY.isoformat(), "2026-11-20T08:00:00",
                    "2026-11-20T08:30:00", True, "2026-11-20T08:00:00",
                    "2026-11-20T08:30:00", "n", None, None))
            summary = SyncSummary(affected_dates={DAY.isoformat()})
            self.sync.phase_restack(conn, summary)
            self.assertEqual(
                self.events(), [(at(8), at(8, 30)), (at(8, 30), at(9)), (at(9), at(9, 30))])

    def test_single_user_pin_at_eight_is_kept(self):
        from models import SyncRecord, SyncSummary
        with db.connect(self.path) as conn:
            self.cal["p"] = ("p", at(8), at(8, 30))
            self.cal["q"] = ("q", at(8), at(8, 30))
            db.upsert_record(conn, SyncRecord(
                "p", "p", "p", DAY.isoformat(), "2026-11-20T08:00:00", "2026-11-20T08:30:00",
                True, "2026-11-20T08:00:00", "2026-11-20T08:30:00", "n", None, None))
            db.upsert_record(conn, SyncRecord(
                "q", "q", "q", DAY.isoformat(), "2026-11-20T08:00:00", "2026-11-20T08:30:00",
                False, None, None, "n", None, None))
            self.sync.phase_restack(conn, SyncSummary(affected_dates={DAY.isoformat()}))
            self.assertEqual(self.cal["p"][1:], (at(8), at(8, 30)))
            self.assertEqual(self.cal["q"][1:], (at(8, 30), at(9)))


class LockTests(unittest.TestCase):
    def test_old_lock_of_a_live_run_is_respected(self):
        import os, time
        import sync
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sync.lock"
            path.write_text(f"{os.getpid()}\n")
            old = time.time() - 3 * 3600
            os.utime(path, (old, old))
            with self.assertRaises(sync.LockBusy):
                with sync.FileLock(path):
                    pass

    def test_old_lock_of_a_dead_run_is_taken_over(self):
        import os, time
        import sync
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sync.lock"
            path.write_text("999999\n")
            old = time.time() - 3 * 3600
            os.utime(path, (old, old))
            with sync.FileLock(path):
                self.assertTrue(path.exists())
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
