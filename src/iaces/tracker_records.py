"""Persistence for training, nutrition, and body-fat records."""

from contextlib import closing, contextmanager
from datetime import date, timedelta
import json

from iaces import database as db
from iaces.workout_log import fingerprint, personal_records


WORKOUT_PLANS = 'workout_plans'
STRENGTH_ENTRIES = 'strength_entries'
SAVED_MEALS = 'saved_meals'
LOGGED_WORKOUTS = 'logged_workouts'
BODY_FAT_ENTRIES = 'body_fat_entries'
RECORD_IDS = {WORKOUT_PLANS: 'plan_id', STRENGTH_ENTRIES: 'strength_id', SAVED_MEALS: 'meal_id',
              LOGGED_WORKOUTS: 'log_id', BODY_FAT_ENTRIES: 'body_fat_id'}
FOOD_FIELDS = ('fdc_id', 'food_description', 'amount_g', 'calories_kcal', 'protein_g', 'diet_type')


@contextmanager
def _tracker_cursor():
    mysql = db.history_backend() == 'mysql'
    with closing(db._connect()) as connection, closing(connection.cursor(**({'dictionary': True} if mysql else {}))) as cursor:
        if mysql:
            for table, create in db.tracker_feature_tables(mysql=True).items():
                try:
                    cursor.execute(f'SELECT 1 FROM {table} LIMIT 0')
                    cursor.fetchall()
                except db.mysql_connector_error as exc:
                    if exc.errno != 1146:
                        raise
                    cursor.execute(create)

        def execute(query, params):
            cursor.execute(query.replace('?', '%s') if mysql else query, params)
            return cursor

        try:
            yield execute, cursor, connection
        except Exception:
            connection.rollback()
            raise


def _user_id(connection, user_name):
    # The existing profile helper uses a tuple cursor for both storage engines.
    with closing(connection.cursor()) as cursor:
        return db._ensure_user_id(cursor, user_name)


def _meal_record(row):
    meal = db._serialize_database_row(row)
    items = json.loads(meal.pop('items_json'))
    meal['items'] = items
    meal['calories_kcal'] = round(sum(item['calories_kcal'] for item in items), 2)
    meal['protein_g'] = round(sum(item['protein_g'] for item in items), 2)
    return meal


def _strength_record(row):
    entry = db._serialize_database_row(row)
    entry['volume_kg'] = round(entry['set_count'] * entry['reps_per_set'] * entry['load_kg'], 2)
    return entry


def _read_records(execute, table, name, dates=None):
    order = ('r.entry_date, ' if table != SAVED_MEALS else '') + f'r.{RECORD_IDS[table]}'
    where = ' AND r.entry_date BETWEEN ? AND ?' if dates is not None else ''
    rows = execute(
        f'SELECT r.* FROM {table} r JOIN users u ON u.user_id = r.user_id '
        f'WHERE u.display_name = ?{where} ORDER BY {order}', (name, *(() if dates is None else dates)),
    ).fetchall()
    serialize = {SAVED_MEALS: _meal_record, STRENGTH_ENTRIES: _strength_record}.get(table, db._serialize_database_row)
    return [{key: value for key, value in serialize(row).items() if key not in {'user_id', 'fingerprint'}} for row in rows]


def training_week(user_name, day: date):
    start = day - timedelta(days=day.weekday())
    end = start + timedelta(days=min(6, (date.max - start).days))
    dates = start.isoformat(), end.isoformat()
    with _tracker_cursor() as (execute, _, _):
        plans = _read_records(execute, WORKOUT_PLANS, user_name, dates)
        strength = _read_records(execute, STRENGTH_ENTRIES, user_name, dates)
    return {
        'week_start': dates[0], 'week_end': dates[1], 'plans': plans, 'strength_entries': strength,
        **_plan_totals(plans), 'strength_volume_kg': round(sum(entry['volume_kg'] for entry in strength), 2),
    }


def _plan_totals(plans):
    completed = [plan for plan in plans if plan['completed_minutes'] is not None]
    return {
        'planned_sessions': len(plans), 'completed_sessions': len(completed),
        'planned_minutes': round(sum(plan['planned_minutes'] for plan in plans), 2),
        'completed_minutes': round(sum(plan['completed_minutes'] for plan in completed), 2),
    }


def saved_meals(user_name):
    with _tracker_cursor() as (execute, _, _):
        return _read_records(execute, SAVED_MEALS, user_name)


def body_fat_entries(user_name, dates=None):
    with _tracker_cursor() as (execute, _, _):
        return _read_records(execute, BODY_FAT_ENTRIES, user_name, dates)


def save_body_fat_entry(user_name, entry_date, method, body_fat_percent):
    replace = ('ON DUPLICATE KEY UPDATE body_fat_percent = ?' if db.history_backend() == 'mysql' else
               'ON CONFLICT (user_id, entry_date, method) DO UPDATE SET body_fat_percent = ?')
    with _tracker_cursor() as (execute, _, connection):
        user_id = _user_id(connection, user_name)
        execute('INSERT INTO body_fat_entries (user_id, entry_date, method, body_fat_percent) '
                f'VALUES (?, ?, ?, ?) {replace}', (user_id, entry_date, method, body_fat_percent, body_fat_percent))
        connection.commit()


def export_records(user_name):
    with _tracker_cursor() as (execute, _, _):
        return {table: _read_records(execute, table, user_name) for table in RECORD_IDS}


def insert_training_entry(table, user_name, values):
    # The caller builds these columns from validated fields, never directly from the request.
    placeholders = ', '.join(['?'] * (len(values) + 1))
    with _tracker_cursor() as (execute, cursor, connection):
        user_id = _user_id(connection, user_name)
        execute(f"INSERT INTO {table} (user_id, {', '.join(values)}) VALUES ({placeholders})",
                (user_id, *values.values()))
        record_id = cursor.lastrowid
        result = {RECORD_IDS[table]: record_id}
        if table == STRENGTH_ENTRIES:
            marks = personal_records([], _read_records(execute, STRENGTH_ENTRIES, user_name))
            result['new_records'] = [mark['label'] for mark in marks if mark['strength_id'] == record_id]
        connection.commit()
        return result


def get_workouts_and_records(user_name, dates):
    with _tracker_cursor() as (execute, _, _):
        workouts = _read_records(execute, LOGGED_WORKOUTS, user_name)
        strength = _read_records(execute, STRENGTH_ENTRIES, user_name)
    return {'workouts': [row for row in workouts if dates[0] <= row['entry_date'] <= dates[1]],
            'records': personal_records(workouts, strength)}


def preview_workout_import(user_name, parsed):
    if not parsed:
        return []
    fingerprints = [fingerprint(row['workout']) for row in parsed]
    placeholders = ', '.join('?' for _ in fingerprints)
    with _tracker_cursor() as (execute, _, _):
        rows = execute(
            'SELECT r.fingerprint FROM logged_workouts r JOIN users u ON u.user_id = r.user_id '
            f'WHERE u.display_name = ? AND r.fingerprint IN ({placeholders})', (user_name, *fingerprints),
        ).fetchall()
    existing = {row['fingerprint'] for row in rows}
    seen, preview = set(), []
    for parsed_row, signature in zip(parsed, fingerprints, strict=True):
        status = 'Already saved' if signature in existing else 'Duplicate in file' if signature in seen else 'Ready'
        seen.add(signature)
        preview.append({'row': parsed_row['row'], **parsed_row['workout'], 'status': status})
    return preview


def insert_workouts(user_name, workouts, origin):
    if not workouts:
        return {'saved': 0, 'skipped': 0, 'new_records': []}
    # The unique constraint also handles concurrent imports after preview.
    no_duplicate = ('ON DUPLICATE KEY UPDATE log_id = log_id' if db.history_backend() == 'mysql'
                    else 'ON CONFLICT (user_id, fingerprint) DO NOTHING')
    added = set()
    with _tracker_cursor() as (execute, cursor, connection):
        user_id = _user_id(connection, user_name)
        # Insert in a consistent key order so overlapping imports acquire locks in the same order.
        keyed = sorted(((fingerprint(row), row) for row in workouts), key=lambda item: item[0])
        for signature, workout in keyed:
            execute('INSERT INTO logged_workouts (user_id, entry_date, start_time, workout_type, duration_minutes, '
                    'distance_km, heart_rate_bpm, origin, fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ' + no_duplicate,
                    (user_id, workout['entry_date'], workout['start_time'], workout['workout_type'], workout['duration_minutes'],
                     workout['distance_km'], workout['heart_rate_bpm'], origin, signature))
            if cursor.rowcount == 1:
                added.add(cursor.lastrowid)
        marks = personal_records(_read_records(execute, LOGGED_WORKOUTS, user_name), []) if added else []
        result = {'saved': len(added), 'skipped': len(workouts) - len(added),
                  'new_records': [mark['label'] for mark in marks if mark['log_id'] in added]}
        connection.commit()
        return result


def monthly_training_report(user_name, start, end):
    dates = (start, end)
    with _tracker_cursor() as (execute, _, _):
        workouts = _read_records(execute, LOGGED_WORKOUTS, user_name, ('1000-01-01', end))
        strength = _read_records(execute, STRENGTH_ENTRIES, user_name, ('1000-01-01', end))
        plans = _read_records(execute, WORKOUT_PLANS, user_name, dates)
    checkins = [row for row in db.get_progress_entries(user_name, date_range=dates)
                if row['calorie_source'] != 'rest_day' and (row['workout_duration_minutes'] or 0) > 0]
    month_workouts = [row for row in workouts if row['entry_date'] >= start]
    month_strength = [row for row in strength if row['entry_date'] >= start]
    activity_totals = {}
    for row in month_workouts:
        totals = activity_totals.setdefault(row['workout_type'], {'workouts': 0, 'minutes': 0.0, 'distance_km': None})
        totals['workouts'] += 1
        totals['minutes'] += row['duration_minutes']
        if row['distance_km'] is not None:
            totals['distance_km'] = (totals['distance_km'] or 0) + row['distance_km']
    return {
        'month': start[:7], 'logged_workouts': len(month_workouts),
        'logged_minutes': round(sum(row['duration_minutes'] for row in month_workouts), 2),
        'workout_checkins': len(checkins), 'checkin_minutes': round(sum(row['workout_duration_minutes'] for row in checkins), 2),
        **_plan_totals(plans), 'strength_sets': sum(row['set_count'] for row in month_strength),
        'strength_volume_kg': round(sum(row['volume_kg'] for row in month_strength), 2),
        'activities': [{'activity': name, 'workouts': row['workouts'], 'minutes': round(row['minutes'], 2),
                        'distance_km': round(row['distance_km'], 3) if row['distance_km'] is not None else None}
                       for name, row in sorted(activity_totals.items())],
        'records': [row for row in personal_records(workouts, strength) if row['date'] >= start],
    }


def update_completed_minutes(user_name, plan_id, minutes):
    where = 'WHERE plan_id = ? AND user_id = (SELECT user_id FROM users WHERE display_name = ?)'
    with _tracker_cursor() as (execute, cursor, connection):
        execute(f'UPDATE workout_plans SET completed_minutes = ? {where}', (minutes, plan_id, user_name))
        found = cursor.rowcount > 0 or execute(f'SELECT plan_id FROM workout_plans {where}', (plan_id, user_name)).fetchone() is not None
        connection.commit()
        return found


def delete_record(table, user_name, record_id):
    with _tracker_cursor() as (execute, cursor, connection):
        execute(f'DELETE FROM {table} WHERE {RECORD_IDS[table]} = ? '
                'AND user_id = (SELECT user_id FROM users WHERE display_name = ?)', (record_id, user_name))
        deleted = cursor.rowcount > 0
        connection.commit()
        return deleted


def save_meal(user_name, meal_name, food_ids):
    placeholders = ', '.join(['?'] * len(food_ids))
    with _tracker_cursor() as (execute, cursor, connection):
        rows = execute(
            f"SELECT f.entry_id, {', '.join('f.' + field for field in FOOD_FIELDS)} "
            'FROM food_entries f JOIN users u ON u.user_id = f.user_id '
            f'WHERE u.display_name = ? AND f.entry_id IN ({placeholders})', (user_name, *food_ids),
        ).fetchall()
        if len(rows) != len(food_ids):
            return None
        items = {row['entry_id']: db._serialize_database_row({field: row[field] for field in FOOD_FIELDS}) for row in rows}
        user_id = _user_id(connection, user_name)
        execute('INSERT INTO saved_meals (user_id, meal_name, items_json) VALUES (?, ?, ?)',
                (user_id, meal_name, json.dumps([items[food_id] for food_id in food_ids], ensure_ascii=False)))
        meal_id = cursor.lastrowid
        connection.commit()
        return meal_id


def log_saved_meal(user_name, meal_id, entry_date, servings):
    with _tracker_cursor() as (execute, cursor, connection):
        row = execute(
            'SELECT m.user_id, m.items_json FROM saved_meals m JOIN users u ON u.user_id = m.user_id '
            'WHERE u.display_name = ? AND m.meal_id = ?', (user_name, meal_id),
        ).fetchone()
        if row is None:
            return None
        entries = []
        for item in json.loads(row['items_json']):
            scaled = {field: round(item[field] * servings, 2) for field in ('amount_g', 'calories_kcal', 'protein_g')}
            if not 0.1 <= scaled['amount_g'] <= 5000:
                raise ValueError('With this serving size, every saved food must have an amount from 0.1 to 5,000 g.')
            entries.append({**item, **scaled, 'entry_date': entry_date})
        db._insert_food_entries(cursor, row['user_id'], entries)
        connection.commit()
        return len(entries)
