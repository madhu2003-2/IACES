"""Adult body-composition and energy-balance planning estimates."""

from datetime import date, timedelta
from math import ceil, log10


ACTIVITY_LEVELS = {
    "mostly_sitting": ("Mostly sitting", 1.4),
    "light_activity": ("Lightly active", 1.6),
    "moderate_activity": ("Moderately active", 1.8),
    "high_activity": ("Very active", 2.0),
}
MEASUREMENTS = {"neck_cm": (20, 80), "waist_cm": (40, 230), "hip_cm": (50, 240)}
TAPE_FIELDS = {"male": ("neck_cm", "waist_cm"), "female": ("neck_cm", "waist_cm", "hip_cm")}
BODY_FAT_AGE_RANGE = (18, 78)
MAX_PLANNING_DAYS = 730


def body_fat_estimate(weight, height, age, sex, measurements):
    """Use the legacy military tape equation or the adult Deurenberg equation."""
    required = TAPE_FIELDS[sex]
    supplied = [measurements.get(field) for field in required]
    if any(value is not None for value in supplied):
        if any(value is None for value in supplied):
            raise ValueError("Enter all tape measurements for the selected formula, or leave them blank.")
        neck, waist, *hip = supplied
        if waist <= neck:
            raise ValueError("Waist circumference must be greater than neck circumference.")
        height_in = height / 2.54
        if sex == "male":
            fat = 86.010 * log10((waist - neck) / 2.54) - 70.041 * log10(height_in) + 36.76
        else:
            fat = 163.205 * log10((waist + hip[0] - neck) / 2.54) - 97.684 * log10(height_in) - 78.387
        method = "Tape circumference equation"
    else:
        bmi = weight / (height / 100) ** 2
        fat = 1.2 * bmi + 0.23 * age - 10.8 * (sex == "male") - 5.4
        method = "BMI, age and sex equation"
    if not 3 <= fat <= 60:
        raise ValueError("The body-fat estimate is outside the supported range. Check the measurements.")
    return round(fat, 1), method


def build_goal_plan(profile, inputs):
    """Build a preview or selected-duration scenario from validated inputs."""
    age, sex, height = profile["age"], profile["gender"], profile["height_cm"]
    start, target = profile["starting_weight_kg"], profile["target_weight_kg"]
    if not BODY_FAT_AGE_RANGE[0] <= age <= BODY_FAT_AGE_RANGE[1] or sex not in TAPE_FIELDS:
        raise ValueError("Estimates use adult equations for ages 18–78 and require male or female as the equation input.")
    if min(start, target) / (height / 100) ** 2 < 18.5:
        raise ValueError("Automatic targets are unavailable when the starting or target BMI is below 18.5.")
    if max(start, target) / (height / 100) ** 2 > 49:
        raise ValueError("Automatic targets are unavailable outside the supported BMI range.")

    fat, fat_method = body_fat_estimate(start, height, age, sex, inputs)
    _, activity = ACTIVITY_LEVELS[inputs["activity_level"]]
    if fat_method == "Tape circumference equation":
        # Project over the selected weight range using the starting lean-mass fraction.
        lean_fraction = 1 - fat / 100
        resting_start = 413 + 19.7 * start * lean_fraction
        resting_target = 413 + 19.7 * target * lean_fraction
        energy_method = "Mifflin fat-free mass equation"
    else:
        intercept = 6.25 * height - 5 * age + (5 if sex == "male" else -161)
        resting_start, resting_target = 10 * start + intercept, 10 * target + intercept
        energy_method = "Mifflin–St Jeor weight, height, age and sex equation"
    burn = round((resting_start + resting_target) * activity / 2)
    losing = target < start
    intake_floor = 1500 if sex == "male" else 1200
    energy_budget = abs(target - start) * 7700
    # The app caps the planning rate at ~0.45 kg/week losing or ~0.27 kg/week gaining.
    daily_limit = min(500, int(resting_target * activity - intake_floor)) if losing else 300
    if daily_limit < 1:
        raise ValueError("These inputs do not leave room for a food target within the planner's minimum intake.")
    minimum = max(7, ceil(energy_budget / daily_limit))
    if minimum > MAX_PLANNING_DAYS:
        raise ValueError("This goal exceeds the planner's two-year window. Try a nearer milestone.")
    maximum = min(MAX_PLANNING_DAYS, max(minimum + 28, minimum * 2))
    result = {
        "version": 1,
        "inputs": {key: value for key, value in inputs.items() if key != "duration_days"},
        "body_fat_percent": fat,
        "body_fat_method": fat_method,
        "energy_method": energy_method,
        "minimum_days": minimum,
        "maximum_days": maximum,
    }
    duration = inputs.get("duration_days")
    if duration is None:
        return result
    if not minimum <= duration <= maximum:
        raise ValueError(f"Choose a duration from {minimum} to {maximum} days for these inputs.")
    gap = round(energy_budget / duration)
    intake = burn + (-gap if losing else gap)
    if intake < intake_floor:
        raise ValueError("These inputs do not produce a food target within the planner's minimum intake.")
    daily = {
        "burn_kcal": burn,
        "intake_kcal": intake,
        "balance_kcal": intake - burn,
        "protein_g": round(1.2 * start),
    }
    end = date.fromisoformat(profile["start_date"]) + timedelta(days=duration)
    result.update(duration_days=duration, end_date=end.isoformat(), totals={
        period: {key: amount * days for key, amount in daily.items()}
        for period, days in (("day", 1), ("week", 7), ("month", 30), ("goal", duration))
    })
    return result
