from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from iaces.goal_planning import body_fat_estimate
import test_tracker_workflow as tracker


CSV = '''Activity Date,Activity Type,Duration Seconds,Distance Miles,Average Heart Rate (bpm),Start Time
2026-11-02,Ride,3600,12.4,132,07:00
2026-11-02,Ride,3600,12.4,132,07:00:00
2026-11-04,Run,1500,,,06:00
'''


class WorkoutLogChecks(TestCase):
    setUp = tracker.TrackerChecks.setUp
    owner = tracker.CHECKIN['user_name']

    def csv(self, action, contents=CSV):
        return self.client.post('/workout-import', data={'user_name': self.owner, 'action': action,
                               'file': (BytesIO(contents.encode('utf-8-sig')), 'workouts.csv')})

    def workout(self, **values):
        return self.client.post('/logged-workouts', json={
            'user_name': self.owner, 'date': '2026-11-10', 'activity': 'Running', 'duration_minutes': 25,
            'distance_km': 5, **values,
        })

    def test_csv_preview_conversion_duplicate_detection_and_idempotent_save(self):
        response = self.csv('preview')
        self.assertEqual(response.status_code, 200, response.json)
        rows = response.json['rows']
        self.assertEqual([row['status'] for row in rows], ['Ready', 'Duplicate in file', 'Ready'])
        self.assertEqual((rows[0]['duration_minutes'], rows[0]['distance_km'], rows[0]['heart_rate_bpm']), (60, 19.956, 132))
        self.assertEqual(self.csv('save').json['saved'], 2)
        self.assertEqual(self.csv('save').json['skipped'], 3)
        self.assertTrue(all(row['status'] == 'Already saved' for row in self.csv('preview').json['rows']))

    def test_invalid_workout_prevents_a_partial_import(self):
        malformed = CSV + 'bad-date,Run,2400,,,\n'
        self.assertEqual(len(self.csv('preview', malformed).json['errors']), 1)
        self.assertEqual(self.csv('save', malformed).status_code, 400)
        result = self.client.get('/logged-workouts', query_string={'user_name': self.owner, 'month': '2026-11'})
        self.assertFalse(result.json['workouts'])

    def test_personal_records_ignore_other_distances_and_respect_owners(self):
        self.assertEqual(self.workout().json['new_records'], ['Fastest logged 5K'])
        self.assertEqual(self.workout().status_code, 409)
        self.assertFalse(self.workout(duration_minutes=10, distance_km=2).json['new_records'])
        self.assertEqual(self.workout(duration_minutes=24, start_time='18:00').json['new_records'], ['Fastest logged 5K'])
        self.assertEqual(self.workout(activity='Cycling', distance_km=20).json['new_records'], ['Longest ride'])
        strength = dict(user_name=self.owner, entry_date='2026-11-10', exercise='Squat', set_count=3, reps_per_set=8, load_kg=40)
        self.assertEqual(self.client.post('/strength-entries', json=strength).json['new_records'], ['Heaviest Squat'])
        self.assertFalse(self.client.post('/strength-entries', json=strength | {'exercise': 'squat', 'load_kg': 30}).json['new_records'])
        someone_else = self.client.get('/logged-workouts', query_string={'user_name': 'Other', 'month': '2026-11'}).json
        self.assertEqual(someone_else['records'], [])
        own = self.client.get('/logged-workouts', query_string={'user_name': self.owner, 'month': '2026-11'}).json
        self.assertEqual([(row['label'], row['value']) for row in own['records']],
                         [('Fastest logged 5K', 24), ('Longest ride', 20), ('Heaviest Squat', 40)])
        path = f"/logged-workouts/{own['workouts'][0]['log_id']}"
        self.assertEqual(self.client.delete(path, query_string={'user_name': 'Other'}).status_code, 404)
        self.assertEqual(self.client.delete(path, query_string={'user_name': self.owner}).status_code, 200)

    def test_monthly_totals_keep_sources_separate_and_use_month_end_records(self):
        day = '2026-11-10'
        self.assertEqual(self.workout().status_code, 201)
        self.assertEqual(self.workout(date='2026-12-03', duration_minutes=22).status_code, 201)
        plan = self.client.post('/workout-plans', json={'user_name': self.owner, 'entry_date': day,
                                'workout_type': 'Running', 'planned_minutes': 30})
        self.client.patch(f"/workout-plans/{plan.json['plan_id']}", json={'user_name': self.owner, 'completed_minutes': 25})
        self.client.put('/fitness-profile', json=tracker.GOAL)
        self.assertEqual(self.client.post('/progress', json=tracker.CHECKIN | {
            'entry_date': day, 'workout_type': 'Running', 'workout_duration_minutes': 25,
        }).status_code, 200)
        self.client.post('/strength-entries', json={'user_name': self.owner, 'entry_date': day, 'exercise': 'Squat',
                                                 'set_count': 3, 'reps_per_set': 8, 'load_kg': 40})
        result = self.client.get('/monthly-training-report', query_string={'user_name': self.owner, 'month': '2026-11'})
        self.assertEqual(result.status_code, 200, result.json)
        report = result.json
        for key, value in {'logged_workouts': 1, 'logged_minutes': 25, 'workout_checkins': 1, 'checkin_minutes': 25,
                           'planned_sessions': 1, 'planned_minutes': 30, 'completed_minutes': 25,
                           'strength_sets': 3, 'strength_volume_kg': 960}.items():
            self.assertEqual(report[key], value, key)
        self.assertEqual(report['records'][0]['value'], 25)

    def test_body_fat_preview_uses_existing_equations_for_bmi_and_tape(self):
        profile = {'method': 'bmi', 'sex': 'male', 'age': 30, 'height_cm': 175, 'weight_kg': 75}
        bmi = self.client.post('/body-fat-estimate', json=profile)
        self.assertEqual(bmi.status_code, 200, bmi.json)
        self.assertEqual(bmi.json['body_fat_percent'], 20.1)
        measures = {'neck_cm': 34, 'waist_cm': 78, 'hip_cm': 99}
        tape = self.client.post('/body-fat-estimate', json=profile | measures | {'method': 'tape', 'sex': 'female'})
        self.assertEqual(tape.status_code, 200, tape.json)
        self.assertEqual(tape.json['body_fat_percent'], body_fat_estimate(None, 175, 30, 'female', measures)[0])
        invalid = self.client.post('/body-fat-estimate', json=profile | {'method': 'tape', 'sex': 'female', 'neck_cm': 34, 'waist_cm': 78})
        self.assertEqual(invalid.status_code, 400)

    def test_body_fat_history_saves_server_value_and_updates_same_method_and_day(self):
        day = '2026-11-10'
        profile = {'user_name': self.owner, 'entry_date': day, 'method': 'bmi', 'sex': 'male', 'age': 30,
                   'height_cm': 175, 'weight_kg': 75, 'body_fat_percent': 1}
        params = {'user_name': self.owner, 'start_date': day, 'end_date': day}
        preview = self.client.post('/body-fat-estimate', json=profile)
        self.assertEqual(preview.json['body_fat_percent'], 20.1)
        self.assertFalse(self.client.get('/body-fat-entries', query_string=params).json['entries'])

        saved = self.client.post('/body-fat-entries', json=profile)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['body_fat_percent'], 20.1)
        self.assertEqual(self.client.post('/body-fat-entries', json=profile | {'weight_kg': 80}).status_code, 200)
        self.assertEqual(self.client.post('/body-fat-entries', json=profile | {
            'method': 'tape', 'waist_cm': 83, 'neck_cm': 37,
        }).status_code, 200)
        self.assertEqual(self.client.post('/body-fat-entries', json=profile | {'entry_date': '2026-11-09'}).status_code, 200)

        rows = self.client.get('/body-fat-entries', query_string=params).json['entries']
        self.assertEqual([row['method'] for row in rows], ['bmi', 'tape'])
        self.assertEqual(rows[0]['body_fat_percent'], 22.0)
        self.assertEqual(set(rows[0]), {'body_fat_id', 'entry_date', 'method', 'body_fat_percent'})
        self.assertFalse(self.client.get('/body-fat-entries', query_string=params | {'user_name': 'Other'}).json['entries'])
        self.assertEqual(self.client.get('/body-fat-entries', query_string=params | {'end_date': '2026-11-09'}).status_code, 400)


class WorkoutLogDashboardChecks(TestCase):
    setUp = tracker.TrackerChecks.setUp
    bridge = tracker.DashboardChecks.bridge

    def test_csv_preview_import_and_body_fat_in_dashboard(self):
        with patch('requests.request', side_effect=self.bridge):
            app = AppTest.from_file(str(tracker.APP), default_timeout=45).run()
            app.session_state['tracker_section'] = 'Training'
            app.run()
            app.text_input(key='training_name').set_value(tracker.CHECKIN['user_name']).run()
            app.segmented_control(key='training_view').set_value('Workout log').run()
            app.segmented_control(key='workout_log_view').set_value('Import CSV').run()
            app.file_uploader(key='workout_csv_file').upload('workouts.csv', CSV.encode(), 'text/csv').run()
            app.button(key='workout_csv_preview').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value['Import status'].tolist(), ['Ready', 'Duplicate in file', 'Ready'])
            app.button(key='workout_csv_save').click().run()
            self.assertTrue(any('Imported 2 workouts' in result.value for result in app.success))

            app.session_state['tracker_section'] = 'Goal'
            app.run()
            app.segmented_control(key='goal_view').set_value('Body fat estimate').run()
            self.assertEqual(app.segmented_control(key='fat_method').value, 'Tape measurements')
            app.selectbox(key='fat_sex').select('male').run()
            self.assertTrue(any(field.key == 'fat_waist_cm' for field in app.number_input))
            app.segmented_control(key='fat_method').set_value('BMI equation').run()
            app.number_input(key='fat_age').set_value(30)
            app.number_input(key='fat_height').set_value(175.)
            app.number_input(key='fat_weight').set_value(75.)
            app.button(key='fat_calculate').click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual(app.metric[0].value, '20.1%')

            app.text_input(key='fat_profile_name').set_value(tracker.CHECKIN['user_name']).run()
            app.button(key='fat_save').click().run()
            self.assertFalse(app.error)
            self.assertTrue(any(result.value.startswith('Saved for') for result in app.success))
            app.button(key='fat_open_analytics').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['tracker_section'], 'Analytics')
            chart = app.get('vega_lite_chart')[0]
            self.assertEqual(json.loads(chart.proto.spec)['encoding']['color']['field'], 'method')
