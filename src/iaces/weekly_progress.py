"""Summarize a seven-day window of dated check-ins."""

from datetime import date, timedelta


def summarize_week(end: date, checkins: list[dict], profile: dict | None) -> dict:
    start = end - timedelta(days=6)
    days = [(start + timedelta(days=offset)).isoformat() for offset in range(7)]
    by_date = {row["entry_date"]: row for row in checkins if row["entry_date"] in days}
    weights = [
        {"date": day, "weight_kg": by_date[day]["weight_kg"] if day in by_date else None}
        for day in days
    ]
    recorded = [point["weight_kg"] for point in weights if point["weight_kg"] is not None]
    workout_minutes = sum(
        row["workout_duration_minutes"] or 0
        for row in by_date.values()
        if row.get("calorie_source") != "rest_day"
    )
    progress = None
    if profile:
        starting = float(profile["starting_weight_kg"])
        target = float(profile["target_weight_kg"])
        goal_start = profile.get("start_date")
        latest = next(
            (point for point in reversed(weights)
             if point["weight_kg"] is not None and (not goal_start or point["date"] >= goal_start)),
            None,
        )
        if latest and starting != target:
            current = float(latest["weight_kg"])
            fraction = (current - starting) / (target - starting)
            progress = {
                "measured_on": latest["date"],
                "weight_kg": current,
                "target_weight_kg": target,
                "fraction": min(1.0, max(0.0, fraction)),
                "remaining_kg": round(max(0.0, abs(target - starting) * (1 - fraction)), 2),
            }
    return {
        "start_date": days[0],
        "end_date": days[-1],
        "checkin_days": len(by_date),
        "workout_minutes": round(workout_minutes, 2),
        "weights": weights,
        "weight_change_kg": round(recorded[-1] - recorded[0], 2) if len(recorded) > 1 else None,
        "goal_progress": progress,
    }
