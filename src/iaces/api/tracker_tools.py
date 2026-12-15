"""API for training, reusable meals, and calculator previews."""

from calendar import monthrange
from datetime import date
from sqlite3 import Error as SQLiteError

from flask import Blueprint, g, jsonify, request
from werkzeug.exceptions import BadRequest, HTTPException, NotFound, ServiceUnavailable

from iaces import tracker_records as records
from iaces.api.routes import LOGGER, _history_enabled, _tracker_name, _tracker_payload
from iaces.api.services import estimate_checkin_calories
from iaces.api.validation import FIELD_RULES, _clean_number, _clean_user_name
from iaces.database import DatabaseDisabledError, mysql_connector_error
from iaces.goal_planning import BODY_FAT_AGE_RANGE, MEASUREMENTS, TAPE_FIELDS, body_fat_estimate
from iaces.ml.predict import ModelUnavailableError
from iaces.weee_cardio import WEEE_ACTIVITIES
from iaces.workout_log import CSV_MAX_BYTES, normalize_workout, parse_workout_csv
from iaces.workout_energy import MIN_ADULT_REFERENCE_AGE
from iaces.workouts import WorkoutCatalogUnavailable, workout_catalog


tracker_tools = Blueprint('tracker_tools', __name__)


@tracker_tools.errorhandler(HTTPException)
def request_error(error):
    return jsonify(success=False, error=error.description), error.code


@tracker_tools.errorhandler(mysql_connector_error)
@tracker_tools.errorhandler(SQLiteError)
def storage_error(error):
    LOGGER.error('Training or saved meal storage failed', exc_info=error)
    return jsonify(success=False, error='Training or saved meal storage is unavailable.'), 503


@tracker_tools.errorhandler(DatabaseDisabledError)
@tracker_tools.errorhandler(ModelUnavailableError)
@tracker_tools.errorhandler(WorkoutCatalogUnavailable)
def unavailable(error):
    return jsonify(success=False, error=str(error)), 503


def _owner(payload=None):
    if not _history_enabled():
        raise ServiceUnavailable('Enable SQLite or MySQL in .env to save and view tracker records.')
    errors = []
    name = _clean_user_name({'user_name': _tracker_name()} if payload is None else payload, errors)
    if errors:
        raise BadRequest(errors[0])
    return name


def _json(payload):
    if not isinstance(payload, dict):
        raise BadRequest('Request body must be a JSON object.')
    return payload


def _date(value, label):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f'{label} must be YYYY-MM-DD.') from exc


def _number(payload, field, low, high, *, whole=False):
    errors = []
    value = _clean_number(payload, field, errors, minimum=low, maximum=high, required=True, whole_number=whole)
    if errors:
        raise BadRequest(errors[0])
    return value


def _label(payload, field):
    value = payload.get(field)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
        raise BadRequest(f'{field} must contain 1–100 characters.')
    return value.strip()


def _month_dates():
    month = request.args.get('month', date.today().isoformat()[:7])
    try:
        start = date.fromisoformat(f'{month}-01')
    except ValueError as exc:
        raise BadRequest('Use YYYY-MM for the report month.') from exc
    if month != start.isoformat()[:7] or start.year < 1000:
        raise BadRequest('Use YYYY-MM for the report month.')
    return start.isoformat(), start.replace(day=monthrange(start.year, start.month)[1]).isoformat()


def _activities():
    return {item['value'] for item in workout_catalog()['types']}


@tracker_tools.get('/training-week')
def week():
    name = _owner()
    day = _date(request.args.get('date', date.today().isoformat()), 'date')
    return jsonify(success=True, **records.training_week(name, day))


@tracker_tools.post('/workout-plans')
def add_plan():
    payload = _json(_tracker_payload())
    name = _owner(payload)
    activity = _label(payload, 'workout_type')
    if activity not in _activities():
        raise BadRequest('Select a workout type from the catalog.')
    result = records.insert_training_entry(records.WORKOUT_PLANS, name, {
        'entry_date': _date(payload.get('entry_date'), 'entry_date').isoformat(),
        'workout_type': activity,
        'planned_minutes': round(_number(payload, 'planned_minutes', 1, 300), 2),
    })
    return jsonify(success=True, **result), 201


@tracker_tools.patch('/workout-plans/<int:plan_id>')
def update_plan(plan_id):
    payload = _json(_tracker_payload())
    name = _owner(payload)
    if 'completed_minutes' not in payload:
        raise BadRequest('Send completed_minutes or null to reopen this workout.')
    minutes = payload['completed_minutes']
    if minutes is not None:
        minutes = round(_number(payload, 'completed_minutes', 1, 300), 2)
    if not records.update_completed_minutes(name, plan_id, minutes):
        raise NotFound('Workout plan was not found.')
    return jsonify(success=True)


@tracker_tools.delete('/workout-plans/<int:plan_id>')
def remove_plan(plan_id):
    if not records.delete_record(records.WORKOUT_PLANS, _owner(), plan_id):
        raise NotFound('Workout plan was not found.')
    return jsonify(success=True)


@tracker_tools.post('/strength-entries')
def add_strength():
    payload = _json(_tracker_payload())
    name = _owner(payload)
    result = records.insert_training_entry(records.STRENGTH_ENTRIES, name, {
        'entry_date': _date(payload.get('entry_date'), 'entry_date').isoformat(),
        'exercise': _label(payload, 'exercise'),
        'set_count': _number(payload, 'set_count', 1, 100, whole=True),
        'reps_per_set': _number(payload, 'reps_per_set', 1, 200, whole=True),
        'load_kg': round(_number(payload, 'load_kg', 0, 1000), 2),
    })
    return jsonify(success=True, **result), 201


@tracker_tools.delete('/strength-entries/<int:strength_id>')
def remove_strength(strength_id):
    if not records.delete_record(records.STRENGTH_ENTRIES, _owner(), strength_id):
        raise NotFound('Strength entry was not found.')
    return jsonify(success=True)


@tracker_tools.get('/saved-meals')
def meals():
    return jsonify(success=True, meals=records.saved_meals(_owner()))


@tracker_tools.post('/saved-meals')
def create_meal():
    payload = _json(_tracker_payload())
    name = _owner(payload)
    meal_name = _label(payload, 'meal_name')
    food_ids = payload.get('food_entry_ids')
    if (not isinstance(food_ids, list) or not 1 <= len(food_ids) <= 30
            or any(type(food_id) is not int or not 1 <= food_id < 2**63 for food_id in food_ids)
            or len(set(food_ids)) != len(food_ids)):
        raise BadRequest('Select 1–30 distinct items from your food log.')
    meal_id = records.save_meal(name, meal_name, food_ids)
    if meal_id is None:
        raise NotFound('At least one selected food entry could not be found in your food log.')
    return jsonify(success=True, meal_id=meal_id), 201


@tracker_tools.post('/saved-meals/<int:meal_id>/log')
def replay_meal(meal_id):
    payload = _json(_tracker_payload())
    name = _owner(payload)
    entry_date = _date(payload.get('entry_date'), 'entry_date').isoformat()
    servings = _number(payload, 'servings', 0.25, 10)
    try:
        count = records.log_saved_meal(name, meal_id, entry_date, servings)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    if count is None:
        raise NotFound('Saved meal was not found.')
    return jsonify(success=True, entries_added=count), 201


@tracker_tools.delete('/saved-meals/<int:meal_id>')
def remove_meal(meal_id):
    if not records.delete_record(records.SAVED_MEALS, _owner(), meal_id):
        raise NotFound('Saved meal was not found.')
    return jsonify(success=True)


@tracker_tools.post('/calorie-preview')
def calorie_preview():
    payload = _json(request.get_json(silent=True))
    activity = payload.get('workout_type')
    if activity not in WEEE_ACTIVITIES:
        raise BadRequest('Choose Running or Cycling.')
    age = _number(payload, 'age', MIN_ADULT_REFERENCE_AGE, FIELD_RULES['age'][1], whole=True)
    workout = dict(age=age, weight_kg=_number(payload, 'weight', *FIELD_RULES['weight']),
                   heart_rate_bpm=_number(payload, 'heart_rate', *FIELD_RULES['heart_rate']),
                   duration_minutes=_number(payload, 'duration', *FIELD_RULES['duration']))
    try:
        calibrated = estimate_checkin_calories(workout_type=activity, **workout)
        generic = estimate_checkin_calories(workout_type='Cardio', **workout)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    return jsonify(success=True, estimates={'weee': calibrated._asdict(), 'cardio': generic._asdict()})


@tracker_tools.get('/logged-workouts')
def logged_workouts():
    result = records.get_workouts_and_records(_owner(), _month_dates())
    return jsonify(success=True, **result)


@tracker_tools.post('/logged-workouts')
def add_logged_workout():
    payload = _json(_tracker_payload())
    name = _owner(payload)
    try:
        workout = normalize_workout(payload, _activities())
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    result = records.insert_workouts(name, [workout], 'manual')
    if not result['saved']:
        return jsonify(success=False, error='That workout is already logged. Add a start time to distinguish similar sessions.'), 409
    return jsonify(success=True, **result), 201


@tracker_tools.delete('/logged-workouts/<int:log_id>')
def remove_logged_workout(log_id):
    if not 1 <= log_id < 2**63 or not records.delete_record(records.LOGGED_WORKOUTS, _owner(), log_id):
        raise NotFound('Workout was not found.')
    return jsonify(success=True)


@tracker_tools.post('/workout-import')
def import_workouts():
    name = _owner({'user_name': _tracker_name() if getattr(g, 'account', None) else request.form.get('user_name')})
    upload = request.files.get('file')
    action = request.form.get('action')
    if upload is None or action not in ('preview', 'save'):
        raise BadRequest('Send a workout CSV file and choose preview or save.')
    try:
        parsed, errors = parse_workout_csv(upload.stream.read(CSV_MAX_BYTES + 1), _activities())
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    if action == 'preview':
        return jsonify(success=True, rows=records.preview_workout_import(name, parsed), errors=errors)
    if errors:
        raise BadRequest('Correct the rows marked in the preview before importing.')
    result = records.insert_workouts(name, [row['workout'] for row in parsed], 'csv')
    return jsonify(success=True, **result)


@tracker_tools.get('/monthly-training-report')
def training_report():
    result = records.monthly_training_report(_owner(), *_month_dates())
    return jsonify(success=True, **result)


def _body_fat_result(payload):
    sex = payload.get('sex')
    method = payload.get('method')
    if sex not in ('male', 'female') or method not in ('bmi', 'tape'):
        raise BadRequest('Choose an equation input and either the BMI or tape method.')
    height = _number(payload, 'height_cm', 100, 250)
    age = _number(payload, 'age', *BODY_FAT_AGE_RANGE, whole=True)
    weight = _number(payload, 'weight_kg', *FIELD_RULES['weight']) if method == 'bmi' else None
    measures = {field: _number(payload, field, *MEASUREMENTS[field]) for field in TAPE_FIELDS[sex]} if method == 'tape' else {}
    try:
        fat, label = body_fat_estimate(weight, height, age, sex, measures)
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    return {'body_fat_percent': fat, 'method': label}


@tracker_tools.post('/body-fat-estimate')
def estimate_body_fat():
    return jsonify(success=True, **_body_fat_result(_json(request.get_json(silent=True))))


@tracker_tools.post('/body-fat-entries')
def save_body_fat():
    payload = _json(_tracker_payload())
    name = _owner(payload)
    day = _date(payload.get('entry_date'), 'entry_date')
    if day.year < 1000:
        raise BadRequest('Enter a valid measurement date.')
    result = _body_fat_result(payload)
    records.save_body_fat_entry(name, day.isoformat(), payload['method'], result['body_fat_percent'])
    return jsonify(success=True, entry_date=day.isoformat(), **result)


@tracker_tools.get('/body-fat-entries')
def body_fat_history():
    name = _owner()
    start = request.args.get('start_date')
    end = request.args.get('end_date')
    dates = None
    if start is not None or end is not None:
        first, last = _date(start, 'start_date'), _date(end, 'end_date')
        if first > last:
            raise BadRequest('Choose an end date on or after the start date.')
        dates = first.isoformat(), last.isoformat()
    return jsonify(success=True, entries=records.body_fat_entries(name, dates))
