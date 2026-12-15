"""Serve a heart-rate calibration fitted to WEEE running and cycling data."""

import json
from dataclasses import dataclass
from functools import lru_cache
from math import isfinite

from iaces.config import PROJECT_ROOT
from iaces.workout_energy import MAX_STORED_WORKOUT_KCAL, reference_max_heart_rate


WEEE_SOURCE = 'weee_cardio_v1'
WEEE_ACTIVITIES = ('Cycling', 'Running')
WEEE_DATASET_URL = 'https://zenodo.org/records/6420886'
WEEE_MODEL_PATH = PROJECT_ROOT / 'deploy' / 'weee_cardio.json'
WEEE_REPORT_PATH = PROJECT_ROOT / 'reports' / 'weee_cardio_benchmark.json'
RESTING_KCAL_PER_KG_MINUTE = 0.0175


def cardio_features(workout_type: str, average_heart_rate: float, age: int) -> tuple[float, float, float]:
    fraction = min(1.0, max(0.0, average_heart_rate / reference_max_heart_rate(age)))
    intensity = (fraction - 0.65) / 0.20
    running = float(workout_type == 'Running')
    return running, intensity, running * intensity


@dataclass(frozen=True)
class CardioCalibration:
    intercept: float
    coefficients: tuple[float, ...]

    def estimate(self, *, workout_type: str, weight_kg: float, average_heart_rate: float,
                 duration_minutes: float, age: int) -> float:
        features = cardio_features(workout_type, average_heart_rate, age)
        fitted_rate = self.intercept + sum(
            coefficient * feature for coefficient, feature in zip(self.coefficients, features, strict=True)
        )
        rate = max(RESTING_KCAL_PER_KG_MINUTE, fitted_rate / 100)
        calories = round(rate * weight_kg * duration_minutes, 2)
        if calories > MAX_STORED_WORKOUT_KCAL:
            raise ValueError('The workout estimate exceeds 5,000 kcal. Review the duration, weight, and average heart rate.')
        return calories


@lru_cache(maxsize=1)
def load_cardio_calibration() -> CardioCalibration:
    payload = json.loads(WEEE_MODEL_PATH.read_text(encoding='utf-8'))
    if payload['version'] != WEEE_SOURCE:
        raise ValueError('The running and cycling calorie calibration has an unsupported version.')
    intercept = payload['intercept']
    coefficients = tuple(payload['coefficients'])
    if len(coefficients) != 3 or not all(isfinite(value) for value in (intercept, *coefficients)):
        raise ValueError('The running and cycling calorie calibration contains invalid coefficients.')
    return CardioCalibration(intercept, coefficients)
