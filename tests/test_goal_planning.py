"""Goal planner and chat checks using an isolated SQLite database."""

from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import test_tracker_workflow as tracker


class GoalPlanningChecks(unittest.TestCase):
    setUp = tracker.TrackerChecks.setUp

    def test_preview_save_and_load_a_balanced_plan(self):
        goal = tracker.GOAL | {'gender': 'male', 'height_cm': 163, 'target_weight_kg': 62}
        inputs = {'activity_level': 'mostly_sitting', 'neck_cm': 37, 'waist_cm': 85}
        preview = self.client.post('/goal-plan', json=goal | {'planning': inputs})
        self.assertEqual(preview.status_code, 200, preview.json)
        plan = preview.json['plan']
        self.assertEqual(plan['body_fat_method'], 'Tape circumference equation')
        self.assertGreater(plan['body_fat_percent'], 0)
        self.assertGreaterEqual(plan['minimum_days'], 124)
        self.assertIsNone(self.client.get('/fitness-profile', query_string={'user_name': goal['user_name']}).json['profile'])
        duration = plan['minimum_days'] + 7
        save = self.client.put('/fitness-profile', json=goal | {'planning': inputs | {'duration_days': duration}})
        self.assertEqual(save.status_code, 200, save.json)
        profile = save.json['profile']
        self.assertEqual(profile['end_date'], (date.fromisoformat(goal['start_date']) + timedelta(days=duration)).isoformat())
        totals = profile['plan']['totals']
        self.assertEqual(totals['day']['intake_kcal'] - totals['day']['burn_kcal'], totals['day']['balance_kcal'])
        self.assertLess(totals['day']['balance_kcal'], 0)
        self.assertEqual(totals['week']['protein_g'], totals['day']['protein_g'] * 7)
        self.assertEqual(totals['month']['burn_kcal'], totals['day']['burn_kcal'] * 30)
        self.assertEqual(totals['goal']['intake_kcal'], totals['day']['intake_kcal'] * duration)
        history = self.client.get('/history').json['goals'][0]
        self.assertEqual(profile['plan'], history['plan'])

    def test_gain_and_unsupported_planning_inputs(self):
        goal = tracker.GOAL | {'goal': 'gain_weight', 'target_weight_kg': 74}
        inputs = {'activity_level': 'light_activity'}
        result = self.client.post('/goal-plan', json=goal | {'planning': inputs | {'duration_days': 112}})
        self.assertEqual(result.status_code, 200, result.json)
        plan = result.json['plan']
        self.assertEqual(plan['body_fat_method'], 'BMI, age and sex equation')
        self.assertGreater(plan['totals']['day']['balance_kcal'], 0)
        for changes, planning in (({'age': 16}, inputs), ({'target_weight_kg': 21, 'goal': 'lose_weight'}, inputs),
                                  ({}, inputs | {'neck_cm': 32, 'waist_cm': 80}),
                                  ({}, inputs | {'duration_days': 3}), ({}, inputs | {'activity_level': []})):
            result = self.client.put('/fitness-profile', json=goal | changes | {'planning': planning})
            self.assertEqual(result.status_code, 400, result.json)

    def test_chat_calculates_requested_examples_locally(self):
        examples = (
            ('I ran 5 km in 30 minutes', ('305 active kcal', '342 total kcal')),
            ('I ate 100g of rice and 50g of chicken in this lunch how much calories and protein?', ('212.5 kcal', '18.2 g protein')),
            ('How much protien in 100ml of Freedom oli?', ('819.0 kcal', '0.0 g protein')),
        )
        for text, numbers in examples:
            with self.subTest(text=text), patch('iaces.fitness_chat.requests.post') as remote:
                response = self.client.post('/fitness-chat', json={'messages': [{'role': 'user', 'text': text}],
                                                                   'weight_kg': 70, 'use_gemini': True})
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual(response.json['source'], 'local')
                self.assertTrue(all(number in response.json['answer'] for number in numbers), response.json)
                remote.assert_not_called()

    def test_chat_asks_for_missing_food_and_combines_one_follow_up(self):
        messages = [{'role': 'user', 'text': 'How much protein is in 100 g of rice and chicken?'}]
        with patch('iaces.fitness_chat.requests.post') as remote:
            reply = self.client.post('/fitness-chat', json={'messages': messages, 'use_gemini': True}).json
            self.assertEqual(reply['source'], 'local')
            self.assertIn('**chicken**', reply['answer'])
            self.assertNotIn('130.0 kcal', reply['answer'])
            messages += [{'role': 'model', 'text': reply['answer']}, {'role': 'user', 'text': '50 g cooked chicken'}]
            combined = self.client.post('/fitness-chat', json={'messages': messages, 'use_gemini': True}).json
            self.assertIn('Total: 212.5 kcal and 18.2 g protein.', combined['answer'])
            remote.assert_not_called()

    def test_chat_supports_amounts_after_foods_and_metric_volume(self):
        for message, expected in (
            ('cooked white rice 100 g, chicken 50 g', 'Total: 212.5 kcal and 18.2 g protein.'),
            ('How many calories in 0.1 litres of Freedom sunflower oil?', '819.0 kcal'),
            ('I ate 100 g of rice with sauce', '**sauce**'),
        ):
            answer = self.client.post('/fitness-chat', json={'messages': [{'role': 'user', 'text': message}]}).json
            self.assertIn(expected, answer['answer'], answer)

    def test_chat_combines_workout_details_supplied_over_two_follow_ups(self):
        messages = [{'role': 'user', 'text': 'I ran 5 km. How many calories did I burn?'}]
        first = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('body weight', first['answer'])
        messages += [{'role': 'model', 'text': first['answer']}, {'role': 'user', 'text': '70 kg'}]
        second = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('duration', second['answer'])
        self.assertNotIn('body weight', second['answer'])
        messages += [{'role': 'model', 'text': second['answer']}, {'role': 'user', 'text': '30 minutes'}]
        final = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('305 active kcal', final['answer'])
        self.assertIn('342 total kcal', final['answer'])

    def test_chat_and_checkin_use_the_same_number_for_matching_inputs(self):
        self.assertEqual(self.client.put('/fitness-profile', json=tracker.GOAL).status_code, 200)
        for workout_type, age in (('Cardio', 25), ('Yoga', 32), ('HIIT', 40), ('Exercise 1', 25), ('Strength', 18)):
            with self.subTest(workout_type=workout_type, age=age), patch('iaces.fitness_chat.requests.post') as gemini:
                saved = self.client.post('/progress', json=tracker.CHECKIN | {'workout_type': workout_type, 'age': age})
                self.assertEqual(saved.status_code, 200, saved.json)
                question = f'{workout_type}, weight 70, average heart rate 130 bpm, duration 45, age {age}, female. Calories?'
                reply = self.client.post('/fitness-chat', json={'messages': [{'role': 'user', 'text': question}],
                                                                'use_gemini': True, 'age': 36})
                self.assertEqual(reply.status_code, 200, reply.json)
                self.assertEqual(reply.json['source'], 'local')
                self.assertIn(f"{saved.json['entry']['calories_burned']:,.2f} kcal", reply.json['answer'])
                gemini.assert_not_called()

    def test_checkin_chat_asks_for_heart_rate_then_age_without_guessing(self):
        messages = [{'role': 'user', 'text': 'How many calories for 45 min of Cardio at 70 kg?'}]
        first = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('heart rate', first['answer'])
        messages += [{'role': 'model', 'text': first['answer']}, {'role': 'user', 'text': '130 bpm'}]
        second = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('age in years', second['answer'])
        self.assertNotIn('bpm', second['answer'])
        self.assertNotIn('kcal', second['answer'])
        messages += [{'role': 'model', 'text': second['answer']}, {'role': 'user', 'text': '25'}]
        final = self.client.post('/fitness-chat', json={'messages': messages}).json
        self.assertIn('328.08 kcal', final['answer'])
        self.assertEqual(self.client.get('/history').json['checkins'], [])

    def test_gemini_fallback_requires_opt_in_and_keeps_key_in_header(self):
        payload = {'messages': [{'role': 'user', 'text': 'How many calories does a round of golf use?'}]}
        with patch.dict('os.environ', {'GEMINI_API_KEY': 'example-key'}), patch('iaces.fitness_chat.requests.post') as post:
            post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': 'How long did you play?'}]}}]}
            self.assertEqual(self.client.post('/fitness-chat', json=payload).json['source'], 'local')
            post.assert_not_called()
            reply = self.client.post('/fitness-chat', json=payload | {'use_gemini': True}).json
            self.assertEqual(reply, {'success': True, 'answer': 'How long did you play?', 'source': 'gemini'})
            url = post.call_args.args[0]
            self.assertNotIn('example-key', url)
            self.assertEqual(post.call_args.kwargs['headers']['x-goog-api-key'], 'example-key')


class GoalDashboardChecks(unittest.TestCase):
    setUp = tracker.TrackerChecks.setUp
    bridge = tracker.DashboardChecks.bridge

    def test_goal_duration_analytics_history_and_chat(self):
        app_path = Path(__file__).resolve().parents[1] / 'frontend' / 'streamlit_app.py'
        with patch('requests.request', side_effect=self.bridge):
            app = AppTest.from_file(str(app_path), default_timeout=35).run()
            app.text_input(key='goal_name').set_value('Planner test').run()
            app.selectbox(key='goal_gender').select('male')
            app.number_input(key='goal_height').set_value(163.0)
            app.number_input(key='goal_target_weight').set_value(62.0)
            app.checkbox(key='goal_include_plan').check()
            next(button for button in app.button if button.label == 'Save goal').click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(any(item.label == 'Estimated body fat' for item in app.metric))

            app.session_state['tracker_section'] = 'Goal duration'
            app.run()
            self.assertFalse(app.exception)
            app.button(key='calculate_goal_targets').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(item.label == 'Target date' for item in app.metric))
            app.button(key='save_goal_targets').click().run()
            self.assertFalse(app.error)
            self.assertTrue(any('targets saved' in item.value for item in app.success))

            app.session_state['tracker_section'] = 'Analytics'
            app.run().button(key='refresh_analytics').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(item.value == 'Saved goal targets' for item in app.subheader))

            app.session_state['tracker_section'] = 'Workout history'
            app.run().button(key='load_history').click().run()
            self.assertFalse(app.exception)
            self.assertIn('Selected days', app.dataframe[0].value.columns)

            app.session_state['tracker_section'] = 'Fitness chat'
            app.run().button(key='chat_example_oil').click().run()
            self.assertIn('10 mL of Freedom sunflower oil', app.text_area(key='checkin_chat_draft').value)
            self.assertFalse(any('0.0 g protein' in item.value for item in app.markdown))
            next(button for button in app.button if button.label == 'Send question').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any('0.0 g protein' in item.value for item in app.markdown))
            app.chat_input[0].set_value('Cardio 45 minutes, 70 kg, average heart rate 130 bpm. Calories?').run()
            self.assertFalse(app.exception)
            self.assertTrue(any('328.08 kcal' in item.value for item in app.markdown))
