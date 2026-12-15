from datetime import date, timedelta
from unittest import TestCase

from iaces.api.services import estimate_checkin_calories
import test_tracker_workflow as tracker


class TrackerToolChecks(TestCase):
    setUp = tracker.TrackerChecks.setUp
    name = tracker.CHECKIN['user_name']

    def week(self, day=tracker.DAY, name=None):
        result = self.client.get('/training-week', query_string={'user_name': name or self.name, 'date': day})
        self.assertEqual(result.status_code, 200, result.json)
        return result.json

    def test_planner_compares_multiple_workouts_and_reopens_one(self):
        body = dict(user_name=self.name, entry_date=tracker.DAY, workout_type='Cycling', planned_minutes=30)
        first = self.client.post('/workout-plans', json=body)
        second = self.client.post('/workout-plans', json=body | {'workout_type': 'Running', 'planned_minutes': 20})
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        path = f"/workout-plans/{first.json['plan_id']}"
        completed = {'user_name': self.name, 'completed_minutes': 25}
        self.assertEqual(self.client.patch(path, json=completed | {'user_name': 'Other'}).status_code, 404)
        self.assertEqual(self.client.patch(path, json=completed).status_code, 200)
        week = self.week()
        self.assertEqual((week['planned_sessions'], week['completed_sessions']), (2, 1))
        self.assertEqual((week['planned_minutes'], week['completed_minutes']), (50, 25))
        self.assertFalse(self.week((date.fromisoformat(tracker.DAY) - timedelta(days=7)).isoformat())['plans'])
        self.assertEqual(self.client.patch(path, json=completed | {'completed_minutes': None}).status_code, 200)
        self.assertEqual(self.week()['completed_sessions'], 0)
        self.assertEqual(self.client.delete(path, query_string={'user_name': self.name}).status_code, 200)
        self.assertEqual(self.week()['planned_sessions'], 1)

    def test_strength_volume_supports_multiple_loads_and_bodyweight(self):
        body = dict(user_name=self.name, entry_date=tracker.DAY, exercise='Squat', set_count=3, reps_per_set=8, load_kg=40)
        for values in (body, body | {'set_count': 1, 'load_kg': 50}, body | {'exercise': 'Push-up', 'load_kg': 0}):
            result = self.client.post('/strength-entries', json=values)
            self.assertEqual(result.status_code, 201, result.json)
        week = self.week()
        self.assertEqual([entry['volume_kg'] for entry in week['strength_entries']], [960, 400, 0])
        self.assertEqual(week['strength_volume_kg'], 1360)
        self.assertFalse(self.week(name='Other')['strength_entries'])

    def test_meal_replay_scales_the_snapshot_and_writes_all_items_atomically(self):
        log_params = {'user_name': self.name, 'entry_date': tracker.DAY}
        for food_id, amount in ((1, 120), (3, 600)):
            result = self.client.post('/food-entries', json=log_params | {'fdc_id': food_id, 'amount_g': amount})
            self.assertEqual(result.status_code, 201, result.json)
        original_log = self.client.get('/food-entries', query_string=log_params).json
        original = original_log['entries']
        recipe = {'user_name': self.name, 'meal_name': 'Breakfast', 'food_entry_ids': [entry['entry_id'] for entry in original]}
        self.assertEqual(self.client.post('/saved-meals', json=recipe | {'user_name': 'Other'}).status_code, 404)
        saved = self.client.post('/saved-meals', json=recipe)
        self.assertEqual(saved.status_code, 201, saved.json)
        path = f"/saved-meals/{saved.json['meal_id']}/log"
        for entry in original:
            self.assertEqual(self.client.delete(f"/food-entries/{entry['entry_id']}", query_string=log_params).status_code, 200)
        self.assertEqual(self.client.post(path, json=log_params | {'servings': 10}).status_code, 400)
        self.assertFalse(self.client.get('/food-entries', query_string=log_params).json['entries'])
        self.assertEqual(self.client.post(path, json=log_params | {'user_name': 'Other', 'servings': 1}).status_code, 404)
        replay = self.client.post(path, json=log_params | {'servings': 1.5})
        self.assertEqual(replay.status_code, 201, replay.json)
        self.assertEqual(replay.json['entries_added'], 2)
        updated = self.client.get('/food-entries', query_string=log_params).json
        self.assertEqual(sorted(item['amount_g'] for item in updated['entries']), [180, 900])
        for key in ('calories_kcal', 'protein_g'):
            self.assertEqual(updated['daily_totals'][key], round(sum(round(item[key] * 1.5, 2) for item in original), 2))

    def test_sandbox_matches_checkin_estimators_without_writing_records(self):
        body = dict(workout_type='Cycling', age=30, weight=70, duration=30, heart_rate=130)
        result = self.client.post('/calorie-preview', json=body)
        self.assertEqual(result.status_code, 200, result.json)
        for estimator, activity in (('weee', 'Cycling'), ('cardio', 'Cardio')):
            expected = estimate_checkin_calories(workout_type=activity, age=30, weight_kg=70,
                                                 duration_minutes=30, heart_rate_bpm=130)
            self.assertEqual(result.json['estimates'][estimator]['kcal'], expected.kcal)
        self.assertEqual(self.client.post('/calorie-preview', json=body | {'age': 18}).status_code, 400)
        history = self.client.get('/history').json
        self.assertEqual((history['workouts'], history['checkins']), ([], []))
