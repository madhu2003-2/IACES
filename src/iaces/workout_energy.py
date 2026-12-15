"""Activity and average heart-rate estimates for adult workout check-ins."""


ACTIVITY_CALORIE_SOURCE = 'activity_met_v1'
ACTIVITY_CALORIE_INPUTS = ('workout_type', 'weight', 'heart_rate', 'duration', 'age')
MIN_ADULT_REFERENCE_AGE = 19
ASSUMED_RESTING_BPM = 70.0
HEART_RATE_RESERVE_LOW = 0.30
HEART_RATE_RESERVE_HIGH = 0.85
MAX_STORED_WORKOUT_KCAL = 5000

# Reference activities from the 2024 Adult Compendium of Physical Activities.
ACTIVITY_MET_RANGES = {
    'Cardio': (4.8, 8.0),     # 02005, 02006: low-impact and high-impact aerobic dance
    'Strength': (3.5, 6.0),   # 02054, 02050: varied and vigorous resistance training
    'Yoga': (2.3, 4.0),       # 02150, 02160: Hatha and power yoga
    'HIIT': (7.0, 11.0),      # 02210, 02214: moderate- and vigorous-effort intervals
}
GENERAL_CONDITIONING_MET_RANGE = (3.8, 5.5)  # 02064, 02060: general home and health club exercise


def reference_max_heart_rate(age: int) -> float:
    return 208 - 0.7 * age  # Tanaka et al., population estimate for adults


def estimate_workout_energy(*, workout_type: str, weight_kg: float, average_heart_rate: float,
                            duration_minutes: float, age: int) -> float:
    """Estimate gross session kcal with a bounded, uncalibrated intensity adjustment."""
    low_met, high_met = ACTIVITY_MET_RANGES.get(workout_type, GENERAL_CONDITIONING_MET_RANGE)
    reference_max_bpm = reference_max_heart_rate(age)
    reserve = (average_heart_rate - ASSUMED_RESTING_BPM) / (reference_max_bpm - ASSUMED_RESTING_BPM)
    intensity = (reserve - HEART_RATE_RESERVE_LOW) / (HEART_RATE_RESERVE_HIGH - HEART_RATE_RESERVE_LOW)
    met = low_met + max(0.0, min(intensity, 1.0)) * (high_met - low_met)
    calories = round(met * 3.5 * weight_kg * duration_minutes / 200, 2)
    if calories > MAX_STORED_WORKOUT_KCAL:
        raise ValueError('The workout estimate exceeds 5,000 kcal. Review the duration, weight, and average heart rate.')
    return calories
