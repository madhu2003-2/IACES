"""HTTP routes for health, calorie prediction, and workout history."""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta

from flask import Blueprint, current_app, g, jsonify, request

from iaces.config import DATABASE_ENABLED, MODEL_PATH, PROJECT_ROOT
from iaces.database import (
    get_fitness_profile,
    get_linked_history,
    delete_food_entry,
    get_food_entries,
    get_progress_entries,
    get_workouts,
    save_fitness_profile,
    save_food_entry,
    save_progress_entry,
    save_workout,
)
from iaces.api.services import calorie_model_inputs, describe_model, estimate_calories, estimate_checkin_calories
from iaces.api.validation import (
    validate_fitness_profile_payload,
    validate_food_entry_payload,
    validate_prediction_payload,
    validate_progress_payload,
)
from iaces.ml.predict import ModelUnavailableError
from iaces.ml.fitness_assessment import AssessmentModelUnavailable, predict_assessment, validate as validate_assessment
from iaces.fitness_chat import answer_question
from iaces.nutrition import NutritionDataUnavailableError, estimate_food, search_foods, food_catalog_counts
from iaces.weee_cardio import WEEE_REPORT_PATH
from iaces.workouts import WorkoutCatalogUnavailable, workout_catalog
from iaces.weekly_progress import summarize_week


LOGGER = logging.getLogger("fitpredict.api")
api = Blueprint("api", __name__)


def _history_enabled():
    return (DATABASE_ENABLED or current_app.config.get("ACCOUNT_DATABASE") is not None
            or g.get("workout_database_path") is not None)


def _tracker_name():
    account = getattr(g, "account", None)
    return account["storage_name"] if account else request.args.get("user_name", "").strip()


def _tracker_payload():
    payload = request.get_json(silent=True)
    account = getattr(g, "account", None)
    if account and isinstance(payload, dict):
        return {**payload, "user_name": account["storage_name"]}
    return payload


@api.post("/fitness-assessment")
def fitness_assessment():
    values, errors = validate_assessment(request.get_json(silent=True))
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400
    try:
        result = predict_assessment(values)
    except AssessmentModelUnavailable as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except Exception:
        LOGGER.exception("Fitness assessment prediction failed")
        return jsonify({"success": False, "error": "Fitness assessment is unavailable."}), 500
    return jsonify({"success": True, **result}), 200


@api.get("/health")
def health():
    model_available = MODEL_PATH.is_file()
    return jsonify(
        {
            "success": True,
            "service": "iaces-api",
            "status": "ok",
            "model_available": model_available,
            "database_enabled": _history_enabled(),
        }
    ), 200


@api.get("/workout-types")
def workout_types():
    try:
        return jsonify({"success": True, **workout_catalog()}), 200
    except WorkoutCatalogUnavailable as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except Exception:
        LOGGER.exception("Workout choices could not be loaded")
        return jsonify({"success": False, "error": "Workout choices are unavailable."}), 503


@api.get("/model-info")
def model_info():
    try:
        return jsonify({"success": True, **describe_model()}), 200
    except ModelUnavailableError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except Exception:
        LOGGER.exception("Model information could not be loaded")
        return jsonify({"success": False, "error": "Model information is unavailable."}), 500


@api.get("/model-benchmark")
def model_benchmark():
    try:
        path = PROJECT_ROOT / "reports" / "independent_calorimetry.json"
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return jsonify(success=False, error="The independent benchmark report is unavailable."), 503
    return jsonify(success=True, report=report), 200


@api.get("/running-cycling-benchmark")
def running_cycling_benchmark():
    try:
        report = json.loads(WEEE_REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return jsonify(success=False, error="The running and cycling benchmark report is unavailable."), 503
    return jsonify(success=True, report=report), 200


@api.post("/calories")
def calories():
    payload = _tracker_payload()
    values, errors = validate_prediction_payload(payload)
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400

    try:
        estimate = estimate_calories(values)
        model_inputs = calorie_model_inputs()
    except ModelUnavailableError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except Exception:
        LOGGER.exception("Prediction failed")
        return jsonify({"success": False, "error": "Prediction failed due to a server error."}), 500

    history_saved = False
    history_message = "Workout history is disabled."
    if _history_enabled():
        try:
            save_workout(values, estimate)
            history_saved = True
            history_message = "Workout saved."
        except Exception:
            LOGGER.exception("Prediction succeeded but workout history could not be saved")
            history_message = "Prediction succeeded, but workout history could not be saved."

    return jsonify(
        {
            "success": True,
            "estimated_calories": round(estimate, 2),
            "model_inputs": model_inputs,
            "unit": "kcal",
            "history_saved": history_saved,
            "history_message": history_message,
        }
    ), 200


@api.get("/workouts")
def workouts():
    if not _history_enabled():
        return jsonify(
            {
                "success": False,
                "error": "Workout history is disabled. Set DATABASE_ENABLED=true in .env and choose SQLite or MySQL.",
            }
        ), 503

    user_name = _tracker_name() or None
    try:
        rows = get_workouts(user_name=user_name)
    except Exception:
        LOGGER.exception("Workout history could not be retrieved")
        return jsonify({"success": False, "error": "Workout history is unavailable."}), 503
    return jsonify({"success": True, "workouts": rows}), 200


@api.get("/history")
def linked_history():
    if not _history_enabled():
        return jsonify({"success": False, "error": "History is disabled. Enable SQLite or MySQL in .env."}), 503
    user_name = _tracker_name() or None
    try:
        logs = get_linked_history(user_name=user_name)
    except Exception:
        LOGGER.exception("Linked history could not be retrieved")
        return jsonify({"success": False, "error": "History is unavailable."}), 503
    return jsonify({"success": True, **logs}), 200


@api.get("/fitness-profile")
def fitness_profile():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Progress tracking is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    user_name = _tracker_name()
    if not user_name:
        return jsonify({"success": False, "error": "user_name is required."}), 400
    try:
        profile = get_fitness_profile(user_name)
    except Exception:
        LOGGER.exception("Fitness profile could not be retrieved")
        return jsonify({"success": False, "error": "Fitness profile is unavailable."}), 503
    return jsonify({"success": True, "profile": profile}), 200


@api.put("/fitness-profile")
def save_fitness_profile_route():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Progress tracking is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    values, errors = validate_fitness_profile_payload(_tracker_payload())
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400
    try:
        profile = save_fitness_profile(values)
    except Exception:
        LOGGER.exception("Fitness profile could not be saved")
        return jsonify({"success": False, "error": "Fitness profile could not be saved."}), 503
    return jsonify({"success": True, "profile": profile}), 200


@api.post("/goal-plan")
def preview_goal_plan():
    values, errors = validate_fitness_profile_payload(_tracker_payload())
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400
    if "plan" not in values:
        return jsonify({"success": False, "error": "Planning inputs are required."}), 400
    return jsonify({"success": True, "plan": values["plan"]}), 200


@api.post("/fitness-chat")
def fitness_chat():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"success": False, "error": "Request body must be a JSON object."}), 400
    messages = payload.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 9 or len(messages) % 2 == 0:
        return jsonify({"success": False, "error": "Send one to five user messages with their preceding replies."}), 400
    cleaned = []
    for index, item in enumerate(messages):
        role = "user" if index % 2 == 0 else "model"
        limit = 600 if role == "user" else 5000
        if not isinstance(item, dict) or item.get("role") != role or not isinstance(item.get("text"), str):
            return jsonify({"success": False, "error": "Alternate user messages and assistant replies."}), 400
        text = item["text"].strip()
        if not 1 <= len(text) <= limit:
            return jsonify({"success": False, "error": f"Each {role} message must contain 1 to {limit} characters."}), 400
        cleaned.append({"role": role, "text": text})
    weight = payload.get("weight_kg")
    if weight is not None and (type(weight) not in {int, float} or not 20 <= weight <= 350):
        return jsonify({"success": False, "error": "Enter a body weight from 20 to 350 kg."}), 400
    age = payload.get("age")
    if age is not None and (type(age) is not int or not 10 <= age <= 100):
        return jsonify({"success": False, "error": "Enter an age from 10 to 100 in whole years."}), 400
    gender = payload.get("gender")
    if gender is not None and (not isinstance(gender, str) or gender not in {"male", "female"}):
        return jsonify({"success": False, "error": "The earlier workout model uses female or male as its gender input."}), 400
    answer, source = answer_question(cleaned, weight, age=age, gender=gender, use_gemini=payload.get("use_gemini") is True)
    return jsonify({"success": True, "answer": answer, "source": source}), 200


@api.get("/progress")
def progress_entries():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Progress tracking is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    user_name = _tracker_name()
    if not user_name:
        return jsonify({"success": False, "error": "user_name is required."}), 400
    entry_date = request.args.get("entry_date")
    if entry_date is not None:
        try:
            entry_date = date.fromisoformat(entry_date).isoformat()
        except ValueError:
            return jsonify({"success": False, "error": "entry_date must be YYYY-MM-DD."}), 400
    try:
        entries = get_progress_entries(user_name, entry_date=entry_date)
    except Exception:
        LOGGER.exception("Progress entries could not be retrieved")
        return jsonify({"success": False, "error": "Progress history is unavailable."}), 503
    return jsonify({"success": True, "entries": entries}), 200


@api.get("/weekly-progress")
def weekly_progress():
    if not _history_enabled():
        return jsonify(success=False, error="Enable history to view weekly progress."), 503
    user_name = _tracker_name()
    if not user_name:
        return jsonify(success=False, error="user_name is required."), 400
    try:
        end = date.fromisoformat(request.args.get("end_date", date.today().isoformat()))
        start = end - timedelta(days=6)
    except (ValueError, OverflowError):
        return jsonify(success=False, error="Choose an end date for a seven-day window."), 400
    try:
        rows = get_progress_entries(user_name, limit=7, date_range=(start.isoformat(), end.isoformat()))
        summary = summarize_week(end, rows, get_fitness_profile(user_name))
    except Exception:
        LOGGER.exception("Weekly progress could not be retrieved")
        return jsonify(success=False, error="Weekly progress is unavailable."), 503
    return jsonify(success=True, summary=summary), 200


@api.post("/progress")
def save_progress():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Progress tracking is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    try:
        values, errors = validate_progress_payload(_tracker_payload())
    except (WorkoutCatalogUnavailable, OSError, ValueError) as exc:
        return jsonify({'success':False, 'error':str(exc)}), 503
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400
    try:
        model_inputs = []
        if values['calorie_source'] == 'model':
            estimate = estimate_checkin_calories(workout_type=values['workout_type'], weight_kg=values['weight_kg'],
                heart_rate_bpm=values['heart_rate_bpm'], duration_minutes=values['workout_duration_minutes'],
                age=values['age'], gender=values['gender'])
            values.update(calories_burned=estimate.kcal, calorie_source=estimate.source)
            model_inputs = list(estimate.inputs)
        entry = save_progress_entry(values)
    except ModelUnavailableError as exc:
        return jsonify({'success':False, 'error':str(exc)}), 503
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        LOGGER.exception("Progress entry could not be saved")
        return jsonify({"success": False, "error": "Progress entry could not be saved."}), 503
    return jsonify({"success": True, "entry": entry, 'model_inputs':model_inputs}), 200


@api.get("/foods")
def foods():
    query = request.args.get("q", "").strip()
    diet = request.args.get('diet_type')
    if diet is not None and diet not in {'veg','non_veg'}:
        return jsonify({'success':False, 'error':'diet_type must be veg or non_veg.'}), 400
    if len(query) < 2 and diet is None:
        return jsonify({"success": True, "foods": []}), 200
    try:
        matches = search_foods(query, limit=10000 if diet else 25, diet_type=diet)
        counts = food_catalog_counts()
    except NutritionDataUnavailableError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except Exception:
        LOGGER.exception("Local nutrition catalog could not be searched")
        return jsonify({"success": False, "error": "The food catalog could not be read."}), 503
    return jsonify({"success": True, "foods": matches, 'counts':counts,
                    'diet_type':diet, 'count':len(matches)}), 200


@api.post("/food-entries")
def add_food_entry():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Food logging is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    values, errors = validate_food_entry_payload(_tracker_payload())
    if errors or values is None:
        return jsonify({"success": False, "errors": errors}), 400
    try:
        estimate = estimate_food(int(values["fdc_id"]), float(values["amount_g"]))
        selected_diet = values.get('diet_type')
        if selected_diet is not None and selected_diet != estimate['diet_type']:
            return jsonify({'success':False, 'error':'This food does not match the selected veg/non-veg category.'}), 400
        saved_values = {
            **values,
            'diet_type':estimate['diet_type'],
            "food_description": estimate["description"],
            "calories_kcal": estimate["estimated_calories_kcal"],
            "protein_g": estimate["estimated_protein_g"],
        }
        entry = save_food_entry(saved_values)
    except NutritionDataUnavailableError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except KeyError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except Exception:
        LOGGER.exception("Food entry could not be saved")
        return jsonify({"success": False, "error": "Food entry could not be saved."}), 503
    return jsonify(
        {
            "success": True,
            "entry": entry,
            "estimate": {
                "calories_kcal": estimate["estimated_calories_kcal"],
                "protein_g": estimate["estimated_protein_g"],
                "amount_g": estimate["amount_g"],
            },
        }
    ), 201


@api.get("/food-entries")
def food_entries():
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Food logging is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    user_name = _tracker_name()
    if not user_name:
        return jsonify({"success": False, "error": "user_name is required."}), 400
    entry_date = request.args.get("entry_date", date.today().isoformat())
    try:
        entry_date = date.fromisoformat(entry_date).isoformat()
    except ValueError:
        return jsonify({"success": False, "error": "entry_date must be YYYY-MM-DD."}), 400
    try:
        entries = get_food_entries(user_name, entry_date)
    except Exception:
        LOGGER.exception("Food entries could not be retrieved")
        return jsonify({"success": False, "error": "Food log is unavailable."}), 503
    return jsonify(
        {
            "success": True,
            "entries": entries,
            "daily_totals": {
                "calories_kcal": round(sum(float(row["calories_kcal"]) for row in entries), 2),
                "protein_g": round(sum(float(row["protein_g"]) for row in entries), 2),
            },
        }
    ), 200


@api.delete("/food-entries/<int:entry_id>")
def remove_food_entry(entry_id: int):
    if not _history_enabled():
        return jsonify(
            {"success": False, "error": "Food logging is disabled. Enable SQLite or MySQL in .env."}
        ), 503
    user_name = _tracker_name()
    if not user_name:
        return jsonify({"success": False, "error": "user_name is required."}), 400
    try:
        deleted = delete_food_entry(user_name, entry_id)
    except Exception:
        LOGGER.exception("Food entry could not be deleted")
        return jsonify({"success": False, "error": "Food entry could not be deleted."}), 503
    if not deleted:
        return jsonify({"success": False, "error": "Food entry was not found."}), 404
    return jsonify({"success": True}), 200
