"""Normalize workout entries and compute records from saved results."""

import csv
from datetime import date, datetime, time
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from io import StringIO
import json
import re


CSV_MAX_BYTES = 48 * 1024
CSV_MAX_ROWS = 500
CSV_COLUMNS = ('date', 'activity', 'duration_minutes', 'distance_km', 'heart_rate_bpm', 'start_time')
CSV_EXAMPLE = (','.join(CSV_COLUMNS) + '\n'
               '2026-06-01,Running,25.5,5,145,07:30:00\n'
               '2026-06-03,Cycling,60,20,132,18:15:00\n')
CSV_ALIASES = {
    'entry_date': 'date', 'activity_date': 'date', 'start_date': 'date',
    'workout_type': 'activity', 'activity_type': 'activity', 'sport': 'activity',
    'duration_min': 'duration_minutes', 'elapsed_minutes': 'duration_minutes',
    'elapsed_seconds': 'duration_seconds', 'moving_time_seconds': 'duration_seconds',
    'average_heart_rate_bpm': 'heart_rate_bpm', 'avg_heart_rate_bpm': 'heart_rate_bpm',
}
ACTIVITY_ALIASES = {'run': 'Running', 'jog': 'Running', 'ride': 'Cycling', 'bike': 'Cycling',
                    'biking': 'Cycling', 'cycle': 'Cycling', 'bicycle': 'Cycling'}


def _measurement(raw, label, minimum, maximum, decimals, *, required=False, factor=Decimal(1)):
    if raw is None or isinstance(raw, str) and not raw.strip():
        if required:
            raise ValueError(f'Enter {label}.')
        return None
    try:
        value = Decimal(str(raw))
        if not value.is_finite():
            raise InvalidOperation
        value *= factor
    except DecimalException as exc:
        raise ValueError(f'{label.capitalize()} must be a number.') from exc
    if not minimum <= value <= maximum:
        raise ValueError(f'{label.capitalize()} must be between {minimum:g} and {maximum:g}.')
    return float(value.quantize(Decimal(10) ** -decimals, rounding=ROUND_HALF_UP))


def _date_and_time(raw_date, raw_time):
    if not isinstance(raw_date, str):
        raise ValueError('Enter a workout date in YYYY-MM-DD format.')
    raw_date = raw_date.strip()
    try:
        day = date.fromisoformat(raw_date)
        start = None
    except ValueError:
        try:
            timestamp = datetime.fromisoformat(raw_date)
        except ValueError as exc:
            raise ValueError('Use YYYY-MM-DD or an ISO date and time for the workout date.') from exc
        day, start = timestamp.date(), timestamp.time()
    if isinstance(raw_time, str):
        raw_time = raw_time.strip()
    if raw_time not in (None, ''):
        try:
            start = time.fromisoformat(raw_time.strip())
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError('Use HH:MM or HH:MM:SS for the start time.') from exc
    if day.year < 1000:
        raise ValueError('Enter a valid workout date.')
    return day.isoformat(), start.isoformat(timespec='seconds')[:8] if start is not None else None


def normalize_workout(row, activities):
    day, start = _date_and_time(row.get('date'), row.get('start_time'))
    activity = row.get('activity')
    known = {value.casefold(): value for value in activities}
    token = activity.strip().casefold() if isinstance(activity, str) else ''
    workout_type = known.get(token, ACTIVITY_ALIASES.get(token))
    if workout_type is None:
        raise ValueError('Choose a workout type from the catalog, such as Running or Cycling.')
    duration = row.get('duration_minutes')
    minutes = _measurement(duration, 'duration in minutes', Decimal('.1'), 1440, 2)
    if minutes is None:
        minutes = _measurement(row.get('duration_seconds'), 'duration in minutes', Decimal('.1'), 1440, 2,
                               factor=Decimal(1) / 60, required=True)
    distance = _measurement(row.get('distance_km'), 'distance in km', Decimal('.001'), 1000, 3)
    if distance is None:
        distance = _measurement(row.get('distance_miles'), 'distance in km', Decimal('.001'), 1000, 3,
                                factor=Decimal('1.609344'))
    return {
        'entry_date': day, 'start_time': start, 'workout_type': workout_type, 'duration_minutes': minutes,
        'distance_km': distance, 'heart_rate_bpm': _measurement(row.get('heart_rate_bpm'), 'heart rate in bpm', 30, 240, 1),
    }


def fingerprint(workout):
    canonical = json.dumps(workout, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return sha256(canonical.encode('utf-8')).hexdigest()


def parse_workout_csv(contents, activities):
    if not 0 < len(contents) <= CSV_MAX_BYTES:
        raise ValueError('Choose a non-empty CSV file up to 48 KiB.')
    try:
        reader = csv.reader(StringIO(contents.decode('utf-8-sig'), newline=''), strict=True)
        headers = [re.sub(r'[^a-z0-9]+', '_', value.strip().lower()).strip('_') for value in next(reader, [])]
        headers = [CSV_ALIASES.get(header, header) for header in headers]
        supported = set(CSV_COLUMNS) | {'duration_seconds', 'distance_miles'}
        recognized = [header for header in headers if header in supported]
        if len(set(recognized)) != len(recognized):
            raise ValueError('The CSV has more than one column for the same field.')
        if not {'date', 'activity'} <= set(headers) or not {'duration_minutes', 'duration_seconds'}.intersection(headers):
            raise ValueError('CSV needs date, activity, and duration_minutes or duration_seconds. Download the example for the layout.')
        workouts, errors, count = [], [], 0
        for line, fields in enumerate(reader, start=2):
            if not any(field.strip() for field in fields):
                continue
            count += 1
            if count > CSV_MAX_ROWS:
                raise ValueError('Import up to 500 workout rows at a time.')
            try:
                if len(fields) != len(headers):
                    raise ValueError('The number of fields does not match the header.')
                raw = {key: value for key, value in zip(headers, fields, strict=True) if key in supported}
                workouts.append({'row': line, 'workout': normalize_workout(raw, activities)})
            except ValueError as exc:
                errors.append({'row': line, 'error': str(exc)})
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError('Use a UTF-8 CSV file with comma-separated fields.') from exc
    if not workouts and not errors:
        raise ValueError('The CSV has no workouts to import.')
    return workouts, errors


def personal_records(workouts, strength):
    best_run = min((row for row in workouts if row['workout_type'] == 'Running' and row['distance_km'] == 5),
                   key=lambda row: (row['duration_minutes'], row['entry_date'], row['log_id']), default=None)
    best_ride = min((row for row in workouts if row['workout_type'] == 'Cycling' and row['distance_km']),
                    key=lambda row: (-row['distance_km'], row['entry_date'], row['log_id']), default=None)
    marks = []
    for row, mark, field, unit in ((best_run, 'Fastest logged 5K', 'duration_minutes', 'min'),
                                   (best_ride, 'Longest ride', 'distance_km', 'km')):
        if row is not None:
            marks.append(dict(label=mark, value=row[field], unit=unit, date=row['entry_date'], log_id=row['log_id']))
    heaviest = {}
    for row in sorted(strength, key=lambda item: (-item['load_kg'], item['entry_date'], item['strength_id'])):
        if row['load_kg'] > 0:
            heaviest.setdefault(row['exercise'].casefold(), row)
    for exercise, row in sorted(heaviest.items()):
        marks.append(dict(label=f"Heaviest {row['exercise']}", value=row['load_kg'], unit='kg', date=row['entry_date'],
                          strength_id=row['strength_id']))
    return marks
