import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('timer', Path(__file__).parents[1] / 'plugins/timer.py')
t = importlib.util.module_from_spec(spec)
# The engine reads category names at import; keep the real bar data out of tests.
_isolated = tempfile.TemporaryDirectory()
with patch.dict(os.environ, {'SKETCHYBAR_DATA_DIR': _isolated.name}):
    spec.loader.exec_module(t)


def stamp(date):
    return int(dt.datetime.fromisoformat(date).timestamp())


class TimerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.db = t.connect(self.path)
        self.s = t.fresh()
        self.now = stamp('2026-09-15T10:00:00')

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def event(self, offset, name='timer', sender='mouse.clicked', button='left'):
        with self.db:
            return t.transition(self.db, self.s, self.now + offset, name, sender, button)

    def totals(self, offset):
        return t.stats(self.db, self.s, self.now + offset, self.path)

    def test_switch_pause_resume_save(self):
        self.event(0)
        self.event(60, 'timer_category.course')
        self.event(120, button='right')
        self.assertEqual(self.totals(500)['day']['research'], 0)
        self.assertEqual(self.totals(500)['day']['course'], 120)
        self.event(600)
        self.event(660)
        self.assertEqual(self.totals(1000)['day']['course'], 180)
        self.assertEqual(self.s['mode'], 'idle')
        self.assertEqual(sum(self.totals(1000)['day'].values()), 180)
        self.event(1001, sender='routine')
        self.assertEqual(sum(self.totals(1001)['day'].values()), 180)

    def test_discard_removes_all_pending_categories(self):
        self.event(0)
        self.event(60, 'timer_category.social')
        self.event(120, button='right')
        self.event(121, 'focus.discard')
        self.assertEqual(sum(self.totals(121)['week'].values()), 0)

    def test_midnight_and_monday_live_then_saved(self):
        self.now = stamp('2026-09-13T23:59:00')
        self.event(0)
        self.assertEqual(self.totals(120)['day']['research'], 60)
        self.assertEqual(self.totals(120)['week']['research'], 60)
        self.event(120)
        self.assertEqual(self.totals(120)['week']['research'], 60)
        self.assertEqual(list(self.db.execute('SELECT day,seconds FROM sessions')),
                         [('2026-09-13', 60), ('2026-09-14', 60)])

    def test_explicit_zone_splits_at_local_midnight_on_a_short_day(self):
        zone = t.timezone_for('Europe/Berlin')
        start = int(dt.datetime(2026, 3, 29, tzinfo=zone).timestamp())
        end = int(dt.datetime(2026, 3, 30, 0, 1, tzinfo=zone).timestamp())
        self.assertEqual(t.split_interval(start, end, 'research', zone),
                         [['2026-03-29', 'research', 23 * 3600], ['2026-03-30', 'research', 60]])

    def test_pause_across_midnight_excludes_gap(self):
        self.now = stamp('2026-09-14T23:58:00')
        self.event(0)
        self.event(60, button='right')
        self.event(3600)
        self.event(3660)
        self.assertEqual(self.totals(3660)['day']['research'], 60)
        self.assertEqual(self.totals(3660)['week']['research'], 120)

    def test_pomodoro_pause_overtime_and_sound_once(self):
        self.event(0, button='right')
        self.event(60)  # countdown left click does not stop
        self.assertEqual(self.s['mode'], 'down')
        self.event(100, button='right')
        self.event(200)
        self.assertEqual(self.event(1605, sender='routine'), (False, True))
        self.assertEqual(self.s['mode'], 'overtime')
        self.assertEqual(self.event(1606, sender='routine'), (False, False))
        self.event(1610)
        self.assertEqual(self.totals(1610)['day']['research'], 1510)

    def test_sleep_wake_freezes_at_last_tick(self):
        self.event(0)
        self.event(30, sender='routine')
        self.event(3600, sender='system_woke')
        self.assertEqual(self.s['mode'], 'up_paused')
        self.assertEqual(self.totals(3600)['day']['research'], 30)
        self.event(3601)
        self.event(3611, sender='system_will_sleep')
        self.event(7000, sender='system_woke')
        self.assertEqual(self.totals(7000)['day']['research'], 40)

    def test_lid_close(self):
        self.event(0)
        t.transition(self.db, self.s, self.now + 20, 'timer', 'routine', closed=True)
        self.assertEqual(self.s['mode'], 'up_paused')
        self.assertEqual(self.s['elapsed'], 20)

    def test_lid_sleep_policy_preserves_external_display_clamshell(self):
        for lid, causes_sleep, expected_pause in [
                ('No', 'Yes', False), ('Yes', 'No', False), ('Yes', 'Yes', True)]:
            with self.subTest(lid=lid, causes_sleep=causes_sleep):
                ioreg = f'"AppleClamshellState" = {lid}\n"AppleClamshellCausesSleep" = {causes_sleep}'
                state = t.fresh()
                state.update(mode='up', anchor=self.now)
                with self.db:
                    t.transition(self.db, state, self.now + 20, 'timer', 'routine',
                                 closed=t.lid_closed(ioreg))
                self.assertEqual(state['mode'], 'up_paused' if expected_pause else 'up')
                self.assertEqual(t.total_elapsed(state, self.now + 40),
                                 20 if expected_pause else 40)

    def test_reading_history_and_selected_category_survive_reopen(self):
        self.event(0, 'timer_category.reading')
        self.event(1)
        self.event(61)
        self.db.close()
        self.db = t.connect(self.path)
        self.s = t.load(self.db, self.now + 62)
        self.assertEqual(self.s['category'], 'reading')
        self.assertEqual(self.totals(62)['day']['reading'], 60)
        self.assertEqual(self.totals(62)['day']['uncategorized'], 0)
        with patch.object(t, 'bar') as render:
            t.render_timer(self.s, self.now + 62)
        self.assertIn('label=Reading ▾', render.call_args.args)

    def test_legacy_history_and_week_boundaries(self):
        (self.path / 'focus_2026-09-15.log').write_text('14:24:04 4575\ninvalid\n12:00:00 xyz\n')
        (self.path / 'focus_2026-09-14.log').write_text('14:00:00 60\n')
        (self.path / 'focus_2026-09-13.log').write_text('14:00:00 900\n')
        totals = self.totals(0)
        self.assertEqual(totals['day']['uncategorized'], 4575)
        self.assertEqual(totals['week']['uncategorized'], 4635)
        self.assertEqual(totals['week']['research'], 0)

    def test_running_legacy_migration_and_reopen(self):
        (self.path / 'timer_state').write_text(f'up 60 {self.now - 30} 0')
        (self.path / 'timer_last_tick').write_text(str(self.now - 1))
        self.s = t.load(self.db, self.now, self.path)
        self.assertEqual(self.totals(0)['day']['uncategorized'], 90)
        self.event(0, sender='routine')
        again = t.load(self.db, self.now, self.path)
        self.assertEqual(again, self.s)
        self.event(10)
        self.assertEqual(self.totals(10)['day']['uncategorized'], 100)

    def test_legacy_paused_overtime(self):
        (self.path / 'timer_state').write_text('overtime_paused 100 0 1')
        self.s = t.load(self.db, self.now, self.path)
        self.assertEqual(self.totals(0)['day']['uncategorized'], 1600)
        self.event(10)
        self.event(20)
        self.assertEqual(self.totals(20)['day']['uncategorized'], 1610)

    def test_final_selection_covers_whole_session_and_saved_history_stays_fixed(self):
        self.event(0)
        self.event(60, 'timer_category.course')
        self.event(119, 'timer_category.social')
        self.assertEqual(self.s['mode'], 'up')
        self.assertEqual(t.total_elapsed(self.s, self.now + 119), 119)
        self.assertEqual(self.totals(119)['day']['social'], 119)
        self.event(120)
        self.event(121, 'timer_category.research')
        self.assertEqual(list(self.db.execute('SELECT category,seconds FROM sessions')),
                         [('social', 120)])
        self.assertEqual(self.totals(121)['day']['social'], 120)
        self.event(130)  # A separate session uses the newly selected category.
        self.event(140)
        self.assertEqual(self.totals(140)['day']['research'], 10)
        self.assertEqual(self.totals(140)['day']['social'], 120)

    def test_final_category_applies_across_week_boundary(self):
        self.now = stamp('2026-09-13T23:59:00')
        self.event(0)
        self.event(90, 'timer_category.course')
        self.event(120)
        self.assertEqual(list(self.db.execute('SELECT day,category,seconds FROM sessions')),
                         [('2026-09-13', 'course', 60), ('2026-09-14', 'course', 60)])
        self.assertEqual(self.totals(120)['week']['course'], 60)

    def test_change_category_while_pomodoro_paused_and_in_overtime(self):
        self.event(0, button='right')
        self.event(60, 'timer_category.course')
        self.assertEqual(self.s['mode'], 'down')
        self.event(100, button='right')
        self.event(150, 'timer_category.social')
        self.assertEqual(self.s['mode'], 'down_paused')
        self.assertEqual(self.totals(150)['day']['social'], 100)
        self.event(200)
        self.event(1601, sender='routine')
        self.event(1605, 'timer_category.research')
        self.assertEqual(self.s['mode'], 'overtime')
        self.event(1610)
        self.assertEqual(self.totals(1610)['day']['research'], 1510)
        self.assertEqual(self.totals(1610)['day']['social'], 0)

    def test_open_session_from_previous_version_uses_final_category(self):
        self.s.update(mode='up_paused', category='social', elapsed=120,
                      pending=[['2026-09-15', 'research', 60], ['2026-09-15', 'course', 60]])
        self.assertEqual(self.totals(0)['day']['social'], 120)
        self.event(0)
        self.event(30)
        self.assertEqual(list(self.db.execute('SELECT category,seconds FROM sessions')),
                         [('social', 150)])

    def test_paused_right_click_saves_for_all_timer_modes(self):
        for mode, seconds in [('up', 60), ('down', 60), ('overtime', 1560)]:
            with self.subTest(mode=mode):
                self.s = t.fresh('course')
                self.s.update(mode=mode, anchor=self.now)
                self.event(seconds, button='right')
                self.assertTrue(self.s['mode'].endswith('_paused'))
                self.event(seconds + 30, button='right')
                self.assertEqual(self.s['mode'], 'idle')
                self.assertEqual(self.db.execute('SELECT seconds FROM sessions ORDER BY id DESC LIMIT 1').fetchone()[0], seconds)
        self.assertEqual(self.db.execute('SELECT count(*) FROM discarded_sessions').fetchone()[0], 0)

    def test_discard_restore_is_persistent_and_does_not_replace_active_timer(self):
        self.event(0)
        self.event(60, 'timer_category.social')
        self.event(120, 'focus.discard')
        self.assertEqual(self.s['mode'], 'idle')
        self.assertEqual(sum(self.totals(120)['day'].values()), 0)
        self.db.close()
        self.db = t.connect(self.path)
        self.s = t.load(self.db, self.now + 121)
        self.event(130, 'timer_category.course')
        self.event(140)
        self.event(150, 'focus.restore')
        self.assertEqual(self.s['mode'], 'up')
        self.assertEqual(self.s['category'], 'course')
        self.assertEqual(self.totals(150)['day']['social'], 120)
        self.assertEqual(self.totals(150)['day']['course'], 10)
        self.event(151, 'focus.restore')
        self.assertEqual(self.totals(151)['day']['social'], 120)

    def test_restore_discard_preserves_dates_and_final_category(self):
        self.now = stamp('2026-09-13T23:59:00')
        self.event(0)
        self.event(90, 'timer_category.course')
        self.event(120, 'focus.discard')
        self.event(240, 'focus.restore')
        self.assertEqual(list(self.db.execute('SELECT day,category,seconds FROM sessions')),
                         [('2026-09-13', 'course', 60), ('2026-09-14', 'course', 60)])

    def test_discard_transaction_rolls_back_archive_and_reset(self):
        self.event(0)
        with self.assertRaises(RuntimeError):
            with self.db:
                t.transition(self.db, self.s, self.now + 60, 'focus.discard', 'mouse.clicked')
                raise RuntimeError('simulated failure')
        self.assertEqual(t.load(self.db, self.now)['mode'], 'up')
        self.assertEqual(self.db.execute('SELECT count(*) FROM discarded_sessions').fetchone()[0], 0)

    def test_transaction_rolls_back_save_and_state_together(self):
        self.event(0)
        with self.assertRaises(RuntimeError):
            with self.db:
                t.transition(self.db, self.s, self.now + 60, 'timer', 'mouse.clicked')
                raise RuntimeError('simulated failure')
        reloaded = t.load(self.db, self.now)
        self.assertEqual(reloaded['mode'], 'up')
        self.assertEqual(self.db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)

    def test_shared_category_catalog_keeps_defaults_and_ignores_invalid_ids(self):
        self.assertEqual(t.category_labels(self.path), t.DEFAULT_CATEGORIES)
        (self.path / 'personal-os-categories.json').write_text(
            json.dumps({'biology': '生物学\t基础', 'research': '科研', 'Bad ID': 'x', 'empty': ' '}), encoding='utf-8')
        labels = t.category_labels(self.path)
        self.assertEqual((labels['biology'], labels['research']), ('生物学 基础', '科研'))
        self.assertIn('uncategorized', labels)
        self.assertNotIn('Bad ID', labels)
        self.assertNotIn('empty', labels)
        (self.path / 'personal-os-categories.json').write_text('not json', encoding='utf-8')
        self.assertEqual(t.category_labels(self.path), t.DEFAULT_CATEGORIES)

    def saved_rows(self):
        return list(self.db.execute('SELECT day,category,seconds,started_at,ended_at FROM sessions ORDER BY id'))

    def test_saved_record_keeps_first_start_and_last_end(self):
        self.s.update(mode='up', anchor=self.now)
        t.pause(self.s, self.now + 600)
        self.s.update(mode='up', anchor=self.now + 1200)
        with self.db:
            t.save_session(self.db, self.s, self.now + 1800)
        # Paused time is not counted, but the clock range spans the whole sitting.
        self.assertEqual(self.saved_rows(), [('2026-09-15', 'research', 1200, self.now, self.now + 1800)])
        self.assertNotIn('spans', self.s)

    def test_record_across_midnight_gets_times_per_day(self):
        start = stamp('2026-09-15T23:50:00')
        self.s.update(mode='up', anchor=start)
        with self.db:
            t.save_session(self.db, self.s, start + 1200)
        midnight = stamp('2026-09-16T00:00:00')
        self.assertEqual(self.saved_rows(), [('2026-09-15', 'research', 600, start, midnight),
                                             ('2026-09-16', 'research', 600, midnight, start + 1200)])

    def test_delete_keeps_a_copy(self):
        self.s.update(mode='up', anchor=self.now)
        with self.db:
            t.save_session(self.db, self.s, self.now + 300)
            session_id = self.db.execute('SELECT id FROM sessions').fetchone()[0]
            self.assertTrue(t.delete_session(self.db, session_id, self.now + 400))
            self.assertFalse(t.delete_session(self.db, session_id, self.now + 500))
        self.assertEqual(self.saved_rows(), [])
        kept = json.loads(self.db.execute('SELECT row_json FROM deleted_sessions').fetchone()[0])
        self.assertEqual((kept['category'], kept['seconds'], kept['started_at']), ('research', 300, self.now))

    def test_old_ledger_gains_time_columns(self):
        folder = Path(self.tmp.name) / 'old'
        folder.mkdir()
        import sqlite3
        old = sqlite3.connect(folder / 'focus.sqlite3')
        old.execute('CREATE TABLE sessions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, category TEXT NOT NULL, seconds INTEGER NOT NULL)')
        old.execute("INSERT INTO sessions(day,category,seconds) VALUES('2026-09-01','research',60)")
        old.commit()
        old.close()
        upgraded = t.connect(folder)
        try:
            self.assertEqual(list(upgraded.execute('SELECT seconds,started_at,ended_at FROM sessions')), [(60, None, None)])
        finally:
            upgraded.close()

    def test_time_added_in_personal_os_counts_in_totals(self):
        (self.path / 'personal-os-manual.json').write_text(json.dumps([
            {'day': '2026-09-15', 'category': 'course', 'seconds': 1800},
            {'day': '2026-09-14', 'category': 'reading', 'seconds': 600},
            {'day': '2026-09-01', 'category': 'course', 'seconds': 999},
            {'day': '2026-09-15', 'category': 'course'}, 'not an entry']), encoding='utf-8')
        totals = self.totals(0)
        self.assertEqual(totals['day']['course'], 1800)
        self.assertEqual((totals['week']['course'], totals['week']['reading']), (1800, 600))

    def test_unreadable_added_time_file_is_ignored(self):
        (self.path / 'personal-os-manual.json').write_text('{broken', encoding='utf-8')
        self.assertEqual(self.totals(0)['week']['course'], 0)

    def test_archived_category_cannot_be_selected_from_bar(self):
        self.assertEqual(t.archived_categories(self.path), set())
        (self.path / 'personal-os-settings.json').write_text(
            json.dumps({'timezone': 'Asia/Hong_Kong', 'archived_categories': ['course']}), encoding='utf-8')
        self.assertEqual(t.archived_categories(self.path), {'course'})
        self.event(0)
        with patch.object(t, 'archived_categories', return_value={'course'}):
            self.event(5, 'timer_category.course')
            self.event(10, 'timer_category.reading')
        self.assertEqual(self.s['category'], 'reading')


if __name__ == '__main__':
    unittest.main()
