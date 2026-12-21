#!/usr/bin/env python3
"""Categorized focus timer. Standard library only; SQLite serializes bar events."""
import datetime as dt
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

DEFAULT_CATEGORIES = {'research': 'Research', 'course': 'Study', 'social': 'Service', 'reading': 'Reading', 'uncategorized': 'Untagged'}
PERSONAL_OS_TIMER_API = 4
CLOSE_EVENTS = {'mouse.exited.global', 'space_change', 'display_change', 'front_app_switched'}
SCREEN_UNLOCKED = 'timer_screen_unlocked'
BAR_TIMEOUT = 2
HEARTBEAT_TIMEOUT = 60
POMO = 25 * 60
CONFIG = Path(os.environ.get('CONFIG_DIR', Path.home() / '.config/sketchybar'))
DATA = Path(os.environ.get('SKETCHYBAR_DATA_DIR', CONFIG / 'data'))
CACHE = Path(os.environ.get('TMPDIR', '/tmp')) / 'sketchybar'


def category_labels(data=DATA):
    labels = dict(DEFAULT_CATEGORIES)
    try:
        configured = json.loads((data / 'personal-os-categories.json').read_text(encoding='utf-8'))
        for category, name in configured.items():
            if re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', category) and isinstance(name, str) and name.strip():
                labels[category] = name.replace('\n', ' ').replace('\t', ' ')[:80]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return labels


CATEGORIES = dict(DEFAULT_CATEGORIES)


def archived_categories(data=DATA):
    try:
        return set(json.loads((data / 'personal-os-settings.json').read_text(encoding='utf-8')).get('archived_categories', []))
    except (OSError, ValueError, TypeError):
        return set()


def timezone_for(name):
    if not isinstance(name, str) or not 0 < len(name) <= 128:
        return None
    try:
        return ZoneInfo(name)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def system_timezone():
    localtime = os.path.realpath('/etc/localtime').partition('/zoneinfo/')[2]
    return timezone_for(os.environ.get('TZ')) or timezone_for(localtime)


def timer_timezones(data=DATA):
    try:
        settings = json.loads((data / 'personal-os-settings.json').read_text(encoding='utf-8'))
        fixed = timezone_for(settings.get('timezone'))
        if settings.get('follow_device_timezone') is True:
            return system_timezone() or fixed, fixed
        if fixed is not None:
            return fixed, fixed
    except (OSError, ValueError, AttributeError):
        pass
    return system_timezone(), None


def fresh(category='research'):
    return dict(mode='idle', category=category, elapsed=0, anchor=0,
                last_tick=0, pending=[], notified=False)


def split_interval(start, end, category, timezone=None):
    """Split actual working intervals at local midnight, including DST days."""
    rows = []
    while start < end:
        date = dt.datetime.fromtimestamp(start, timezone).date()
        midnight = int(dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), timezone).timestamp())
        stop = min(end, midnight)
        rows.append([date.isoformat(), category, stop - start])
        start = stop
    return rows


def migrate(now, cache, timezone=None):
    state = fresh()
    try:
        mode, accum, anchor, meta = (cache / 'timer_state').read_text().split()
        accum, anchor = int(accum), int(anchor)
        if mode == 'idle':
            return state
        if mode not in ('up', 'down', 'overtime', 'up_paused', 'down_paused', 'overtime_paused'):
            raise ValueError('unknown legacy timer mode')
        state.update(mode=mode, category='uncategorized', elapsed=accum, anchor=anchor)
        if mode.startswith('overtime'):
            state['elapsed'] += POMO
            state['notified'] = True
        # Old accumulated/paused time has no interval dates; retain on migration day.
        if state['elapsed']:
            state['pending'] = [[dt.datetime.fromtimestamp(now, timezone).date().isoformat(),
                                 'uncategorized', state['elapsed']]]
        try:
            state['last_tick'] = int((cache / 'timer_last_tick').read_text())
        except (FileNotFoundError, ValueError):
            state['last_tick'] = anchor
    except FileNotFoundError:
        pass
    return state


def connect(data=DATA):
    data.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(data / 'focus.sqlite3', timeout=15)
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, category TEXT NOT NULL, seconds INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS discarded_sessions (id INTEGER PRIMARY KEY, discarded_at INTEGER NOT NULL, state_json TEXT NOT NULL, restored_at INTEGER)')
        columns = {row[1] for row in db.execute('PRAGMA table_info(sessions)')}
        for column, kind in (('started_at', 'INTEGER'), ('ended_at', 'INTEGER'), ('timezone', 'TEXT')):
            if column not in columns:
                db.execute(f'ALTER TABLE sessions ADD COLUMN {column} {kind}')
        db.execute('CREATE TABLE IF NOT EXISTS deleted_sessions (id INTEGER PRIMARY KEY, deleted_at INTEGER NOT NULL, row_json TEXT NOT NULL)')
    return db


def load(db, now, cache=CACHE, timezone=None):
    row = db.execute('SELECT value FROM state WHERE id=1').fetchone()
    state = json.loads(row[0]) if row else migrate(now, cache, timezone)
    if state['mode'] != 'idle' and not state.get('timezone') and timezone is not None:
        state['timezone'] = timezone.key
    return state


def running(state):
    return state['mode'] in ('up', 'down', 'overtime')


def settle(state, now):
    if running(state):
        end = max(state['anchor'], now)
        pieces = split_interval(state['anchor'], end, state['category'], timezone_for(state.get('timezone')))
        # First start and last end per day, so a saved record can show its clock times.
        spans, cursor = state.setdefault('spans', {}), state['anchor']
        for day, _, seconds in pieces:
            spans.setdefault(day, [cursor, cursor])[1] = cursor + seconds
            cursor += seconds
        state['pending'].extend(pieces)
        state['elapsed'] += end - state['anchor']
        state['anchor'] = end


def pause(state, now):
    if running(state):
        settle(state, now)
        state['mode'] += '_paused'
        state['anchor'] = 0


def total_elapsed(state, now):
    return state['elapsed'] + (max(0, now - state['anchor']) if running(state) else 0)


def write_session(db, state):
    """Commit the stored working intervals using the session's final category."""
    totals = {}
    for day, _, seconds in state['pending']:
        totals[day] = totals.get(day, 0) + seconds
    spans = state.get('spans', {})
    db.executemany('INSERT INTO sessions(day,category,seconds,started_at,ended_at,timezone) VALUES(?,?,?,?,?,?)',
                   [(day, state['category'], sec, *spans.get(day, (None, None)), state.get('timezone'))
                    for day, sec in totals.items() if sec > 0])


def reset(state):
    category = state['category']
    state.clear()
    state.update(fresh(category))


def save_session(db, state, now):
    settle(state, now)
    write_session(db, state)
    reset(state)


def discard_session(db, state, now):
    if state['mode'] == 'idle':
        return False
    pause(state, now)
    db.execute('INSERT INTO discarded_sessions(discarded_at,state_json) VALUES(?,?)',
               (now, json.dumps(state)))
    reset(state)
    return True


def restore_last_discarded(db, now):
    row = db.execute('SELECT id,state_json FROM discarded_sessions WHERE restored_at IS NULL ORDER BY id DESC LIMIT 1').fetchone()
    if not row:
        return False
    write_session(db, json.loads(row[1]))
    db.execute('UPDATE discarded_sessions SET restored_at=? WHERE id=?', (now, row[0]))
    return True


def delete_session(db, session_id, now):
    """Remove one saved record; a copy stays in deleted_sessions."""
    row = db.execute('SELECT id,day,category,seconds,started_at,ended_at,timezone FROM sessions WHERE id=?', (session_id,)).fetchone()
    if not row:
        return False
    db.execute('INSERT INTO deleted_sessions(deleted_at,row_json) VALUES(?,?)',
               (now, json.dumps(dict(zip(('id', 'day', 'category', 'seconds', 'started_at', 'ended_at', 'timezone'), row)))))
    db.execute('DELETE FROM sessions WHERE id=?', (session_id,))
    return True


def lid_closed(ioreg):
    """A closed lid on an external display (clamshell mode) does not cause sleep; keep timing."""
    return '"AppleClamshellState" = Yes' in ioreg and '"AppleClamshellCausesSleep" = Yes' in ioreg


def system_output(*args):
    try:
        return subprocess.check_output(args, text=True, timeout=1)
    except (OSError, subprocess.SubprocessError):
        return ''


def timer_event(db, name, sender, button, timezone, fixed_timezone):
    # System queries such as ioreg can stall while the display is waking up.
    # Read the current mode first and do those queries outside the write transaction.
    boot_time = None
    closed = False
    if sender not in ('system_will_sleep', 'system_woke'):
        recent = load(db, int(time.time()), timezone=fixed_timezone or timezone)
        if running(recent):
            boot = re.search(r'sec = (\d+)', system_output('sysctl', '-n', 'kern.boottime'))
            boot_time = int(boot[1]) if boot else None
            if boot_time is None or not recent['last_tick'] or recent['last_tick'] >= boot_time:
                closed = lid_closed(system_output('ioreg', '-r', '-k', 'AppleClamshellState', '-d', '1'))
    with db:
        db.execute('BEGIN IMMEDIATE')
        now = int(time.time())
        state = load(db, now, timezone=fixed_timezone or timezone)
        last_tick = state['last_tick']
        if running(state) and last_tick and (
                (boot_time and last_tick < boot_time) or now - last_tick > HEARTBEAT_TIMEOUT):
            pause(state, max(state['anchor'], last_tick))
        saved, sound = transition(db, state, now, name, sender, button, closed, timezone)
    return saved, sound


def transition(db, state, now, name, sender, button='left', closed=False, timezone=None):
    """Return (refresh_focus, sound). State/history changes commit together."""
    saved = False
    # Wake must be processed before clicks/ticks so sleep cannot enter the ledger.
    if sender == 'system_woke' and running(state):
        pause(state, max(state['anchor'], state['last_tick']))
    elif sender == 'system_will_sleep' or closed:
        pause(state, now)

    if name == 'focus.discard' and sender == 'mouse.clicked':
        saved = discard_session(db, state, now)
    elif name == 'focus.restore' and sender == 'mouse.clicked':
        saved = restore_last_discarded(db, now)
    elif name.startswith('timer_category.') and sender == 'mouse.clicked':
        category = name.split('.', 1)[1]
        if category in CATEGORIES and category not in archived_categories():
            # The selection applies to the whole open session, fixed on save.
            state['category'] = category
    elif name == 'timer' and sender == 'mouse.clicked':
        mode = state['mode']
        if mode == 'idle':
            category = state['category']
            state.clear()
            state.update(fresh(category))
            state.update(mode='down' if button == 'right' else 'up', anchor=now,
                         timezone=timezone.key if timezone is not None else None)
        elif mode.endswith('_paused'):
            if button == 'left':
                state.update(mode=mode.removesuffix('_paused'), anchor=now)
            elif button == 'right':
                save_session(db, state, now)
                saved = True
        elif button == 'right':
            pause(state, now)
        elif button == 'left' and (mode != 'down' or total_elapsed(state, now) >= POMO):
            save_session(db, state, now)
            saved = True

    sound = False
    if state['mode'].startswith('down') and total_elapsed(state, now) >= POMO:
        state['mode'] = state['mode'].replace('down', 'overtime')
        sound = not state['notified']
        state['notified'] = True
    if running(state):
        state['last_tick'] = now
    db.execute('INSERT OR REPLACE INTO state(id,value) VALUES(1,?)', (json.dumps(state),))
    return saved, sound


def legacy_rows(data, first, last):
    day = first
    while day <= last:
        path = data / f'focus_{day.isoformat()}.log'
        if path.exists():
            for line in path.read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].isdigit() and int(parts[-1]) > 0:
                    category = parts[1] if len(parts) >= 3 and parts[1] in CATEGORIES else 'uncategorized'
                    yield day.isoformat(), category, int(parts[-1])
        day += dt.timedelta(days=1)


def manual_rows(data, first, last):
    """Time added by hand in Personal OS (personal-os-manual.json), counted like saved sessions."""
    try:
        entries = json.loads((data / 'personal-os-manual.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    result = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            day, category, seconds = entry['day'], entry['category'], int(entry['seconds'])
        except (TypeError, KeyError, ValueError):
            continue
        if isinstance(day, str) and isinstance(category, str) and first.isoformat() <= day <= last.isoformat() and seconds > 0:
            result.append((day, category, seconds))
    return result


def rows(db, state, now, data=DATA, live=True, timezone=None):
    today = dt.datetime.fromtimestamp(now, timezone).date()
    monday = today - dt.timedelta(days=today.weekday())
    result = list(legacy_rows(data, monday, today))
    result.extend(manual_rows(data, monday, today))
    result.extend(db.execute('SELECT day,category,seconds FROM sessions WHERE day BETWEEN ? AND ?',
                             (monday.isoformat(), today.isoformat())))
    if live:
        result.extend((day, state['category'], sec) for day, _, sec in state['pending'])
        if running(state):
            session_zone = timezone_for(state.get('timezone')) or timezone
            result.extend(split_interval(state['anchor'], now, state['category'], session_zone))
    return result


def stats(db, state, now, data=DATA, timezone=None):
    today = dt.datetime.fromtimestamp(now, timezone).date()
    monday = today - dt.timedelta(days=today.weekday())
    totals = {period: {cat: 0 for cat in CATEGORIES} for period in ('day', 'week')}
    for day, category, seconds in rows(db, state, now, data, timezone=timezone):
        cat = category if category in CATEGORIES else 'uncategorized'
        if monday.isoformat() <= day <= today.isoformat():
            totals['week'][cat] += seconds
        if day == today.isoformat():
            totals['day'][cat] += seconds
    return totals


def duration(seconds):
    h, rem = divmod(max(0, seconds), 3600)
    m, s = divmod(rem, 60)
    return f'{h}:{m:02}:{s:02}' if h else f'{m:02}:{s:02}'


def human(seconds):
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f'{h}h {m:02}m {s:02}s' if h else f'{m}m {s:02}s'


def bar(*args):
    subprocess.run(['sketchybar', *args], check=True, stdout=subprocess.DEVNULL, timeout=BAR_TIMEOUT)


def render_timer(state, now, *, close_popups=False):
    mode = state['mode']
    elapsed = total_elapsed(state, now)
    if mode.startswith('down'):
        label, icon = duration(POMO - elapsed), '󰔛'
    elif mode.startswith('overtime'):
        label, icon = duration(elapsed - POMO), '󰔛'
    elif mode.startswith('up'):
        label, icon = duration(elapsed), '󰔟'
    else:
        label, icon = 'Timer', '󰄉'
    if mode.endswith('_paused'):
        icon = '󰏤'
    args = ['--set', 'timer', f'label={label}', f'icon={icon}',
            f'update_freq={1 if running(state) else 0}',
            '--set', 'timer_category', f'label={CATEGORIES.get(state["category"], state["category"])} ▾']
    for category in CATEGORIES:
        args += ['--set', f'timer_category.{category}',
                 'icon.drawing=off',
                 f'background.drawing={"on" if category == state["category"] else "off"}']
    if close_popups:
        args += ['--set', 'timer_category', 'popup.drawing=off',
                 '--set', 'focus', 'popup.drawing=off', 'update_freq=0']
    bar(*args)


def refresh_after_wake(db, timezone=None):
    for delay in (0, 1):
        if delay:
            time.sleep(delay)
        now = int(time.time())
        try:
            render_timer(load(db, now, timezone=timezone), now, close_popups=True)
            return
        except (OSError, subprocess.SubprocessError):
            if delay:
                raise


def render_stats(db, state, now, sender, timezone=None):
    totals = stats(db, state, now, timezone=timezone)
    today = dt.datetime.fromtimestamp(now, timezone).date()
    monday = today - dt.timedelta(days=today.weekday())
    args = []
    for period, title in [('day', f'Today · {today:%m/%d}'),
                          ('week', f'This week · {monday:%m/%d}–{monday + dt.timedelta(days=6):%m/%d}')]:
        args += ['--set', f'focus.{period}', f'label={title}  Total {human(sum(totals[period].values()))}']
        for cat, label in CATEGORIES.items():
            args += ['--set', f'focus.{period}.{cat}', f'label={label}    {human(totals[period][cat])}']
    note = 'Running session counted under its current category' if state['mode'] != 'idle' else 'Saved focus time · weeks start on Monday'
    args += ['--set', 'focus.note', f'label={note}']
    last = db.execute('SELECT state_json FROM discarded_sessions WHERE restored_at IS NULL ORDER BY id DESC LIMIT 1').fetchone()
    restore_label = 'Restore last discarded'
    if last:
        discarded = json.loads(last[0])
        restore_label += f" · {CATEGORIES.get(discarded['category'], discarded['category'])} {duration(discarded['elapsed'])}"
    discard_color = '0xffa33b32' if state['mode'] != 'idle' else '0x661e1e1e'
    args += ['--set', 'focus.restore', f'label={restore_label}',
             f'label.color={"0xff1e1e1e" if last else "0x661e1e1e"}',
             '--set', 'focus.discard',
             f'label.color={discard_color}']
    if sender == 'mouse.clicked':
        bar('--set', 'timer_category', 'popup.drawing=off')
        current = json.loads(subprocess.check_output(['sketchybar', '--query', 'focus'], timeout=BAR_TIMEOUT))
        drawing = current.get('popup', {}).get('drawing', 'off')
        opened = drawing not in ('on', True)
        args += ['--set', 'focus', f'popup.drawing={"on" if opened else "off"}', f'update_freq={10 if opened else 0}']
    bar(*args)


def main():
    global CATEGORIES
    CATEGORIES = category_labels()
    action = sys.argv[1] if len(sys.argv) > 1 else 'event'
    if action in ('categories', 'picker-categories'):
        for category, label in CATEGORIES.items():
            if action == 'picker-categories' and category in archived_categories():
                continue
            print(category + '\t' + label)
        return
    name, sender = os.environ.get('NAME', ''), os.environ.get('SENDER', '')
    if action == 'stats' and sender in CLOSE_EVENTS:
        return bar('--set', 'focus', 'popup.drawing=off', 'update_freq=0')
    if action == 'event' and name == 'timer_category':
        if sender in CLOSE_EVENTS:
            return bar('--set', 'timer_category', 'popup.drawing=off')
        if sender == 'mouse.clicked':
            return bar('--set', 'focus', 'popup.drawing=off', 'update_freq=0',
                       '--set', 'timer_category', 'popup.drawing=toggle')

    saved = sound = False
    db = connect()
    try:
        timezone, fixed_timezone = timer_timezones()
        if action == 'event' and sender != SCREEN_UNLOCKED:
            saved, sound = timer_event(db, name, sender, os.environ.get('BUTTON', 'left'), timezone, fixed_timezone)
        if action == 'event' and sender in ('system_woke', SCREEN_UNLOCKED):
            refresh_after_wake(db, fixed_timezone or timezone)
        else:
            now = int(time.time())
            state = load(db, now, timezone=fixed_timezone or timezone)
            if action == 'durations':
                today = dt.datetime.fromtimestamp(now, timezone).date().isoformat()
                for day, _, sec in rows(db, state, now, live=False, timezone=timezone):
                    if day == today:
                        print(sec)
                return
            if action == 'stats':
                return render_stats(db, state, now, sender, timezone)

            render_timer(state, now)
            if name.startswith('timer_category.'):
                bar('--set', 'timer_category', 'popup.drawing=off')
            if name in ('focus.discard', 'focus.restore'):
                bar('--set', 'focus', 'popup.drawing=off', 'update_freq=0')
        if saved:
            env = dict(os.environ, NAME='focus', SENDER='timer_saved')
            subprocess.run([str(CONFIG / 'plugins/focus.sh')], env=env, check=True, timeout=10)
        if sound:
            subprocess.Popen(['afplay', '/System/Library/Sounds/Glass.aiff'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        db.close()


if __name__ == '__main__':
    main()
