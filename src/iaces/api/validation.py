"""Input validation for calorie prediction requests."""

from __future__ import annotations

from datetime import date
from numbers import Real
from typing import Any

from iaces.goal_planning import ACTIVITY_LEVELS, MAX_PLANNING_DAYS, MEASUREMENTS, build_goal_plan
from iaces.workout_energy import MIN_ADULT_REFERENCE_AGE
from iaces.workouts import workout_catalog


FIELD_RULES = {
    "age": (10, 100),
    "weight": (20, 350),
    "duration": (1, 300),
    "heart_rate": (30, 240),
}
REQUIRED_FIELDS = ("age", "gender", "weight", "duration", "heart_rate")


def validate_prediction_payload(payload: object) -> tuple[dict[str, Any] | None, list[str]]:
    if not isinstance(payload, dict):
        return None, ["Request body must be a JSON object."]

    errors: list[str] = []
    missing = [field for field in REQUIRED_FIELDS if field not in payload]
    if missing:
        errors.extend(f"Missing required field: {field}." for field in missing)

    cleaned: dict[str, Any] = {}
    gender = payload.get("gender")
    if isinstance(gender, str):
        normalized_gender = gender.strip().lower()
        if normalized_gender not in {"male", "female"}:
            errors.append("gender must be 'Male' or 'Female'.")
        else:
            cleaned["gender"] = normalized_gender
    elif "gender" in payload:
        errors.append("gender must be a string: 'Male' or 'Female'.")

    for field, (minimum, maximum) in FIELD_RULES.items():
        value = payload.get(field)
        if field not in payload:
            continue
        if isinstance(value, bool) or not isinstance(value, Real):
            errors.append(f"{field} must be a number.")
            continue
        if not minimum <= value <= maximum:
            errors.append(f"{field} must be between {minimum} and {maximum}.")
            continue
        number = float(value)
        if field == "age" and not number.is_integer():
            errors.append("age must be a whole number of years.")
            continue
        cleaned[field] = int(number) if field == "age" else number

    user_name = payload.get("user_name")
    if user_name is not None:
        if not isinstance(user_name, str) or len(user_name.strip()) > 100:
            errors.append("user_name must be a string of at most 100 characters.")
        elif user_name.strip():
            cleaned["user_name"] = user_name.strip()

    return (None, errors) if errors else (cleaned, [])


def _clean_user_name(payload: dict[str, Any], errors: list[str]) -> str | None:
    user_name = payload.get("user_name")
    if not isinstance(user_name, str) or not user_name.strip():
        errors.append("user_name is required and must be a non-empty string.")
        return None
    if len(user_name.strip()) > 100:
        errors.append("user_name must be at most 100 characters.")
        return None
    return user_name.strip()


def _clean_number(
    payload: dict[str, Any],
    field: str,
    errors: list[str],
    *,
    minimum: float,
    maximum: float,
    required: bool,
    whole_number: bool = False,
) -> int | float | None:
    if field not in payload or payload[field] is None:
        if required:
            errors.append(f"{field} is required.")
        return None
    value = payload[field]
    if isinstance(value, bool) or not isinstance(value, Real):
        errors.append(f"{field} must be a number.")
        return None
    if not minimum <= value <= maximum:
        errors.append(f"{field} must be between {minimum:g} and {maximum:g}.")
        return None
    number = float(value)
    if whole_number and not number.is_integer():
        errors.append(f"{field} must be a whole number.")
        return None
    return int(number) if whole_number else number


def validate_fitness_profile_payload(
    payload: object,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate the goal profile used by the local progress tracker."""
    if not isinstance(payload, dict):
        return None, ["Request body must be a JSON object."]

    errors: list[str] = []
    cleaned: dict[str, Any] = {}
    user_name = _clean_user_name(payload, errors)
    if user_name is not None:
        cleaned["user_name"] = user_name

    goal = payload.get("goal")
    if not isinstance(goal, str) or goal.strip().lower() not in {"lose_weight", "gain_weight"}:
        errors.append("goal must be 'lose_weight' or 'gain_weight'.")
    else:
        cleaned["goal"] = goal.strip().lower()

    gender = payload.get("gender")
    allowed_genders = {"female", "male", "other", "prefer_not_to_say"}
    if not isinstance(gender, str) or gender.strip().lower() not in allowed_genders:
        errors.append("gender must be Female, Male, Other, or Prefer not to say.")
    else:
        cleaned["gender"] = gender.strip().lower()

    numeric_fields = (
        ("age", 13, 100, True),
        ("height_cm", 100, 250, False),
        ("starting_weight_kg", 20, 350, False),
        ("target_weight_kg", 20, 350, False),
    )
    for field, minimum, maximum, whole_number in numeric_fields:
        value = _clean_number(
            payload,
            field,
            errors,
            minimum=minimum,
            maximum=maximum,
            required=True,
            whole_number=whole_number,
        )
        if value is not None:
            cleaned[field] = value

    if "goal" in cleaned and "starting_weight_kg" in cleaned and "target_weight_kg" in cleaned:
        start = float(cleaned["starting_weight_kg"])
        target = float(cleaned["target_weight_kg"])
        if cleaned["goal"] == "lose_weight" and target >= start:
            errors.append("For a weight-loss goal, target weight must be below starting weight.")
        if cleaned["goal"] == "gain_weight" and target <= start:
            errors.append("For a weight-gain goal, target weight must be above starting weight.")

    for field in ('start_date', 'end_date'):
        try:
            value = payload.get(field)
            if not isinstance(value, str):
                raise ValueError
            cleaned[field] = date.fromisoformat(value).isoformat()
        except ValueError:
            errors.append(f'{field} is required in YYYY-MM-DD format.')
    if 'start_date' in cleaned and 'end_date' in cleaned and cleaned['end_date'] < cleaned['start_date']:
        errors.append('End date must be on or after start date.')

    if not errors and payload.get("planning") is not None:
        planning = payload["planning"]
        if not isinstance(planning, dict):
            return None, ["planning must be a JSON object."]
        activity = planning.get("activity_level")
        if not isinstance(activity, str) or activity not in ACTIVITY_LEVELS:
            return None, ["Choose a supported activity level."]
        inputs = {"activity_level": activity}
        for field, (minimum, maximum) in MEASUREMENTS.items():
            value = _clean_number(planning, field, errors, minimum=minimum, maximum=maximum, required=False)
            if value is not None:
                inputs[field] = value
        duration = _clean_number(planning, "duration_days", errors, minimum=1, maximum=MAX_PLANNING_DAYS,
                                 required=False, whole_number=True)
        if duration is not None:
            inputs["duration_days"] = duration
        if not errors:
            try:
                cleaned["plan"] = build_goal_plan(cleaned, inputs)
                if duration is not None:
                    cleaned["end_date"] = cleaned["plan"]["end_date"]
            except (ValueError, OverflowError) as exc:
                errors.append(str(exc))

    return (None, errors) if errors else (cleaned, [])


def validate_progress_payload(
    payload: object,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate one dated workout or rest-day check-in."""
    if not isinstance(payload, dict):
        return None, ["Request body must be a JSON object."]

    errors: list[str] = []
    cleaned: dict[str, Any] = {}
    user_name = _clean_user_name(payload, errors)
    if user_name is not None:
        cleaned["user_name"] = user_name

    entry_date = payload.get("entry_date")
    if not isinstance(entry_date, str):
        errors.append("entry_date must be a date in YYYY-MM-DD format.")
    else:
        try:
            cleaned["entry_date"] = date.fromisoformat(entry_date.strip()).isoformat()
        except ValueError:
            errors.append("entry_date must be a date in YYYY-MM-DD format.")

    weight = _clean_number(
        payload,
        "weight_kg",
        errors,
        minimum=20,
        maximum=350,
        required=True,
    )
    if weight is not None:
        cleaned["weight_kg"] = weight

    for field, maximum in (("calories_consumed", 15000), ("protein_grams", 500)):
        cleaned[field] = _clean_number(payload, field, errors, minimum=0, maximum=maximum, required=False)

    rest_day = payload.get('rest_day', False)
    if not isinstance(rest_day, bool):
        return None, [*errors, 'rest_day must be true or false.']
    cleaned['calories_burned'] = None
    if rest_day:
        cleaned.update(age=None, gender=None, heart_rate_bpm=None, workout_duration_minutes=None,
                       workout_type=None, pushups=None, situps=None, calorie_source='rest_day')
        return (None, errors) if errors else (cleaned, [])

    numeric_fields = (
        ('age', 10, 100, True, True),
        ('heart_rate_bpm', 30, 240, True, False),
        ('workout_duration_minutes', 1, 300, True, False),
        ('pushups', 0, 5000, False, True),
        ('situps', 0, 5000, False, True),
    )
    for field, minimum, maximum, required, whole in numeric_fields:
        cleaned[field] = _clean_number(payload, field, errors, minimum=minimum, maximum=maximum,
                                       required=required, whole_number=whole)
    gender = payload.get('gender')
    if isinstance(gender, str):
        gender = gender.strip().lower()
    age = cleaned['age']
    requires_gender = age is not None and age < MIN_ADULT_REFERENCE_AGE
    if (requires_gender or gender is not None) and gender not in ('male', 'female'):
        if requires_gender:
            errors.append(f'gender must be male or female for ages 10–{MIN_ADULT_REFERENCE_AGE - 1}.')
        else:
            errors.append('gender must be male or female when supplied.')
    cleaned['gender'] = gender
    workout_type = payload.get('workout_type', '')

    if not isinstance(workout_type, str) or workout_type.strip() not in {
        item['value'] for item in workout_catalog()['types']
    }:
        errors.append('Select a workout_type present in the workout dataset.')
    else:
        cleaned['workout_type'] = workout_type.strip()
    cleaned['calorie_source'] = 'model'
    return (None, errors) if errors else (cleaned, [])


def validate_food_entry_payload(
    payload: object,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate a food-log request; nutrition amounts are calculated by the API."""
    if not isinstance(payload, dict):
        return None, ["Request body must be a JSON object."]

    errors: list[str] = []
    cleaned: dict[str, Any] = {}
    user_name = _clean_user_name(payload, errors)
    if user_name is not None:
        cleaned["user_name"] = user_name

    entry_date = payload.get("entry_date")
    if not isinstance(entry_date, str):
        errors.append("entry_date must be a date in YYYY-MM-DD format.")
    else:
        try:
            cleaned["entry_date"] = date.fromisoformat(entry_date.strip()).isoformat()
        except ValueError:
            errors.append("entry_date must be a date in YYYY-MM-DD format.")

    fdc_id = _clean_number(
        payload,
        "fdc_id",
        errors,
        minimum=1,
        maximum=2_000_000_000,
        required=True,
        whole_number=True,
    )
    if fdc_id is not None:
        cleaned["fdc_id"] = fdc_id

    amount_g = _clean_number(
        payload,
        "amount_g",
        errors,
        minimum=0.1,
        maximum=5000,
        required=True,
    )
    if amount_g is not None:
        cleaned["amount_g"] = amount_g

    diet = payload.get('diet_type')
    if diet is not None and (not isinstance(diet,str) or diet not in {'veg','non_veg'}):
        errors.append('diet_type must be veg or non_veg.')
    cleaned['diet_type'] = diet
    return (None, errors) if errors else (cleaned, [])
