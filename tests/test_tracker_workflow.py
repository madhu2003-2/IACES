"""Tracker integration checks use a temporary database, never personal records."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import csv
from io import BytesIO
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from streamlit.testing.v1 import AppTest

from iaces.api.app import create_app
from iaces import database, dashboard, nutrition
from iaces.api import routes
from iaces.food_diets import classify_foods, ingredient_type
from iaces.ml.predict import ModelUnavailableError
from iaces.workouts import workout_catalog

APP = Path(__file__).resolve().parents[1]/'frontend/streamlit_app.py'
DAY = date.today().isoformat()
GOAL = dict(user_name='Workflow test',goal='lose_weight',gender='female',age=25,
            height_cm=170,starting_weight_kg=70,target_weight_kg=65,start_date=DAY,end_date=DAY)
CHECKIN = dict(user_name='Workflow test',entry_date=DAY,age=25,gender='female',weight_kg=70,
               workout_duration_minutes=45,workout_type='Cardio',heart_rate_bpm=130)


def write_food_catalog(project_root):
    directory = project_root / 'data' / 'raw' / 'test-catalog'
    directory.mkdir(parents=True)
    # More than 25 vegetarian entries keep the full-category search behavior covered.
    foods = [(1, 'Milk, whole'), (2, 'Egg, whole'), *[(i, f'Rice, sample {i}') for i in range(3, 29)]]
    tables = {
        'food.csv': [('fdc_id', 'description'), *foods],
        'nutrient.csv': [('nutrient_nbr',), (203,), (208,)],
        'food_portion.csv': [('fdc_id', 'gram_weight', 'portion_description'), (1, 120, 'Half cup')],
        'food_nutrient.csv': [('fdc_id', 'nutrient_id', 'amount')],
    }
    for food_id, _ in foods:
        tables['food_nutrient.csv'].extend([(food_id, 203, 4), (food_id, 208, 120)])
    for filename, rows in tables.items():
        with (directory / filename).open('w', encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerows(rows)


class TrackerChecks(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"IACES_ACCOUNT_DATABASE": "", "IACES_HOSTED_SESSION_DIR": ""}))
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        write_food_catalog(root)
        nutrition._load_food_catalog.cache_clear()
        self.addCleanup(nutrition._load_food_catalog.cache_clear)
        for module, attr, value in [(database,'DATABASE_PATH',root/'history.sqlite3'),
                                     (database,'DATABASE_ENABLED',True),(database,'DATABASE_BACKEND','sqlite'),
                                     (routes,'DATABASE_ENABLED',True), (nutrition,'PROJECT_ROOT',root)]:
            guard=patch.object(module,attr,value); guard.start(); self.addCleanup(guard.stop)
        self.client = create_app().test_client()

    def save_goal(self):
        result=self.client.put('/fitness-profile',json=GOAL)
        self.assertEqual(result.status_code,200,result.json)

    def test_goal_dates_validation_and_history(self):
        self.save_goal()
        saved=self.client.get('/fitness-profile',query_string={'user_name':GOAL['user_name']}).json['profile']
        self.assertEqual(saved['start_date'],DAY)
        self.assertEqual(saved['end_date'],DAY)
        for bad in ({'end_date':'2000-01-01'},{'start_date':None},{'user_name':''}):
            self.assertEqual(self.client.put('/fitness-profile',json=GOAL|bad).status_code,400)
        history=self.client.get('/history').json
        self.assertEqual(len(history['goals']),1)
        self.assertEqual(history['goals'][0]['start_date'],DAY)

    def test_daily_estimate_is_server_computed_and_same_date_updates(self):
        self.save_goal()
        result=self.client.post('/progress',json=CHECKIN|{'calories_burned':999999})
        self.assertEqual(result.status_code,200,result.json)
        self.assertAlmostEqual(result.json['entry']['calories_burned'],328.08,places=2)
        self.assertEqual(result.json['model_inputs'],['workout_type','weight','heart_rate','duration','age'])
        self.assertEqual(result.json['entry']['calorie_source'],'activity_met_v1')
        result=self.client.post('/progress',json=CHECKIN|{'workout_type':'Yoga','weight_kg':69})
        self.assertEqual(result.status_code,200,result.json)
        history=self.client.get('/history').json
        self.assertEqual(len(history['checkins']),1)
        row=history['checkins'][0]
        self.assertEqual((row['workout_type'],row['age'],row['gender'],row['heart_rate_bpm']),('Yoga',25,'female',130))
        self.assertEqual(row['weight_kg'],69)
        self.assertEqual(len(history['workouts']),0)
        self.assertEqual(row['profile_id'],history['goals'][0]['profile_id'])

    def test_adult_session_estimate_uses_each_input_and_caps_heart_rate_effect(self):
        self.save_goal()
        cases = (
            ({'workout_type': 'Yoga'}, 160.51),
            ({'weight_kg': 80}, 374.95),
            ({'workout_duration_minutes': 90}, 656.16),
            ({'heart_rate_bpm': 240}, 441.00),
            ({'heart_rate_bpm': 220}, 441.00),
            ({'workout_type': 'Exercise 1'}, 243.20),
        )
        with patch('iaces.api.services.estimate_calories', side_effect=AssertionError('Adult check-in used the earlier model')):
            for changes, expected in cases:
                with self.subTest(changes=changes):
                    reply = self.client.post('/progress', json=CHECKIN | changes)
                    self.assertEqual(reply.status_code, 200, reply.json)
                    self.assertAlmostEqual(reply.json['entry']['calories_burned'], expected, places=2)
        younger = self.client.post('/progress', json=CHECKIN | {'age': 18})
        self.assertEqual(younger.status_code, 200, younger.json)
        self.assertEqual(younger.json['entry']['calorie_source'], 'model')
        self.assertEqual(younger.json['model_inputs'], ['duration'])
        excessive = self.client.post('/progress', json=CHECKIN | {'workout_type': 'HIIT', 'weight_kg': 350,
                                                                'workout_duration_minutes': 300, 'heart_rate_bpm': 200})
        self.assertEqual(excessive.status_code, 400, excessive.json)
        saved = self.client.get('/progress', query_string={'user_name': GOAL['user_name'], 'entry_date': DAY}).json['entries'][0]
        self.assertEqual(saved['age'], 18)

    def test_gender_is_optional_from_age_nineteen(self):
        self.save_goal()
        workout = {key: value for key, value in CHECKIN.items() if key != 'gender'}
        for values in ({}, {'gender': None}):
            with self.subTest(values=values):
                rejected = self.client.post('/progress', json=workout | values | {'age': 18})
                self.assertEqual(rejected.status_code, 400, rejected.json)
                self.assertIn('gender must be male or female for ages 10–18.', rejected.json['errors'])
                saved = self.client.post('/progress', json=workout | values | {'age': 19})
                self.assertEqual(saved.status_code, 200, saved.json)
                self.assertIsNone(saved.json['entry']['gender'])
                self.assertEqual(saved.json['entry']['calorie_source'], 'activity_met_v1')
        entries = self.client.get('/progress', query_string={'user_name': GOAL['user_name']}).json['entries']
        self.assertEqual(len(entries), 1)
        self.assertIsNone(entries[0]['gender'])

    def test_rest_day_saves_without_catalog_or_model_and_replaces_workout(self):
        self.save_goal()
        first = self.client.post('/progress', json=CHECKIN | {'pushups': 20})
        self.assertEqual(first.status_code, 200, first.json)
        rest = {'user_name': GOAL['user_name'], 'entry_date': DAY, 'weight_kg': 69.5,
                'rest_day': True, 'calories_consumed': 1800, 'protein_grams': 80}
        with patch('iaces.api.validation.workout_catalog', side_effect=AssertionError('Catalog used on rest day')), \
             patch.object(routes, 'estimate_checkin_calories', side_effect=AssertionError('Estimator used on rest day')):
            saved = self.client.post('/progress', json=CHECKIN | rest | {'calories_burned': 999, 'pushups': 20})
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['model_inputs'], [])
        self.assertEqual(saved.json['entry']['calorie_source'], 'rest_day')
        checkins = self.client.get('/history').json['checkins']
        self.assertEqual(len(checkins), 1)
        row = checkins[0]
        self.assertEqual((row['weight_kg'], row['calories_consumed'], row['protein_grams']), (69.5, 1800, 80))
        for field in ('age', 'gender', 'heart_rate_bpm', 'workout_duration_minutes', 'calories_burned', 'workout_type', 'pushups'):
            self.assertIsNone(row[field], field)
        for invalid in ({'rest_day': 'true'}, {'weight_kg': None}, {'protein_grams': -1}):
            self.assertEqual(self.client.post('/progress', json=rest | invalid).status_code, 400)
        again = self.client.post('/progress', json=CHECKIN | {'rest_day': False})
        self.assertEqual(again.status_code, 200, again.json)
        self.assertEqual(again.json['entry']['calorie_source'], 'activity_met_v1')

    def test_failed_or_invalid_checkin_does_not_write(self):
        self.assertEqual(self.client.post('/progress',json=CHECKIN).status_code,400)
        self.save_goal()
        for bad in ({'workout_type':'Invented activity'},{'age':None},{'heart_rate_bpm':999},
                    {'workout_duration_minutes':0},{'gender':[]},{'entry_date':'wrong'}):
            result=self.client.post('/progress',json=CHECKIN|bad)
            self.assertEqual(result.status_code,400,result.json)
        with patch('iaces.api.services.estimate_calories', side_effect=ModelUnavailableError('Unavailable')):
            self.assertEqual(self.client.post('/progress',json=CHECKIN | {'age': 18}).status_code,503)
        self.assertEqual(self.client.get('/history').json['checkins'],[])

    def test_weekly_progress_counts_rest_days_and_uses_only_the_requested_week(self):
        today = date.fromisoformat(DAY)
        start = (today - timedelta(days=6)).isoformat()
        prior = (today - timedelta(days=7)).isoformat()
        profile = self.client.put('/fitness-profile', json=GOAL | {'start_date': start})
        self.assertEqual(profile.status_code, 200, profile.json)
        for day, weight in ((prior, 90), (start, 70)):
            result = self.client.post('/progress', json=CHECKIN | {'entry_date': day, 'weight_kg': weight})
            self.assertEqual(result.status_code, 200, result.json)
        rest = self.client.post('/progress', json=CHECKIN | {'weight_kg': 68, 'rest_day': True})
        self.assertEqual(rest.status_code, 200, rest.json)
        query = {'user_name': GOAL['user_name'], 'end_date': DAY}
        reply = self.client.get('/weekly-progress', query_string=query)
        self.assertEqual(reply.status_code, 200, reply.json)
        week = reply.json['summary']
        self.assertEqual((week['start_date'], week['end_date']), (start, DAY))
        self.assertEqual((week['checkin_days'], week['workout_minutes']), (2, 45))
        self.assertEqual(week['weight_change_kg'], -2)
        self.assertEqual(week['weights'][1]['weight_kg'], None)
        self.assertEqual(week['goal_progress']['remaining_kg'], 3)
        self.assertEqual(week['goal_progress']['fraction'], 0.4)
        self.assertEqual(self.client.get('/weekly-progress', query_string=query | {'end_date': '0001-01-01'}).status_code, 400)

    def test_out_of_range_numbers_get_a_validation_response(self):
        oversized = 10 ** 350
        workout = dict(age=25, gender='female', weight=oversized, duration=45, heart_rate=130)
        self.assertEqual(self.client.post('/calories', json=workout).status_code, 400)
        self.assertEqual(self.client.post('/progress', json=CHECKIN | {'weight_kg': oversized}).status_code, 400)

    def test_food_categories_all_items_and_server_validation(self):
        veg=self.client.get('/foods?diet_type=veg').json
        nonveg=self.client.get('/foods?diet_type=non_veg').json
        self.assertGreater(veg['count'],25)
        self.assertEqual(veg['count'],veg['counts']['veg'])
        self.assertEqual(nonveg['count'],nonveg['counts']['non_veg'])
        self.assertTrue(all(x['diet_type']=='veg' for x in veg['foods']))
        self.assertTrue(any(x['description'].lower().startswith('egg,') for x in nonveg['foods']))
        self.assertTrue(any(x['description'].lower().startswith('milk,') for x in veg['foods']))
        food=veg['foods'][0]
        body=dict(user_name=GOAL['user_name'],entry_date=DAY,fdc_id=food['fdc_id'],amount_g=200,diet_type='veg')
        for value in ('non_veg',[],{},'invalid'):
            self.assertEqual(self.client.post('/food-entries',json=body|{'diet_type':value}).status_code,400)
        saved=self.client.post('/food-entries',json=body)
        self.assertEqual(saved.status_code,201,saved.json)
        log=self.client.get('/food-entries',query_string={'user_name':GOAL['user_name'],'entry_date':DAY}).json
        self.assertAlmostEqual(log['daily_totals']['calories_kcal'],round(food['calories_kcal_per_100g']*2,2))
        self.assertEqual(log['entries'][0]['diet_type'],'veg')
        entry_id=log['entries'][0]['entry_id']
        self.assertEqual(self.client.delete(f'/food-entries/{entry_id}?user_name=Another').status_code,404)
        self.assertEqual(self.client.delete(f'/food-entries/{entry_id}',query_string={'user_name':GOAL['user_name']}).status_code,200)

    def test_existing_rows_survive_idempotent_concurrent_migration(self):
        # Start with the schema used before the new fields, with one row per log.
        conn=database._connect_sqlite()
        for table,columns in {'fitness_profiles':['start_date','end_date'],
                              'goal_profile_log':['start_date','end_date'],
                              'progress_entries':['age','gender','workout_type','heart_rate_bpm','calorie_source'],
                              'food_entries':['diet_type']}.items():
            for column in columns:
                conn.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
        conn.executescript("""
          INSERT INTO users(user_id,display_name) VALUES (1,'Earlier user');
          INSERT INTO fitness_profiles(user_id,goal,gender,age,height_cm,starting_weight_kg,target_weight_kg)
            VALUES (1,'lose_weight','female',30,170,80,70);
          INSERT INTO progress_entries(user_id,entry_date,weight_kg,calories_burned) VALUES (1,'2026-01-01',79,123);
          INSERT INTO food_entries(user_id,entry_date,fdc_id,food_description,amount_g,calories_kcal,protein_g)
            VALUES (1,'2026-01-01',10,'Earlier food',100,80,4);
          INSERT INTO workout_sessions(user_id,age,gender,weight_kg,duration_minutes,heart_rate_bpm,estimated_calories)
            VALUES (1,30,'female',80,30,130,200);
        """)
        conn.close()
        with ThreadPoolExecutor(max_workers=3) as pool:
            histories=list(pool.map(lambda _:database.get_linked_history(),range(3)))
        for history in histories:
            self.assertEqual([len(history[k]) for k in ('goals','checkins','foods','workouts')],[1,1,1,1])
            self.assertEqual(history['checkins'][0]['calories_burned'],123)
            self.assertIsNone(history['checkins'][0]['calorie_source'])
            self.assertIsNone(history['goals'][0]['start_date'])
            self.assertIsNone(history['foods'][0]['diet_type'])

    def test_dataset_workout_labels(self):
        data=self.client.get('/workout-types').json
        self.assertEqual((data['count'], data['named_count'], data['coded_count']), (16, 6, 10))
        self.assertEqual({x['value'] for x in data['types'] if x['named']},
                         {'Cardio', 'Cycling', 'HIIT', 'Running', 'Strength', 'Yoga'})

    def test_calibrated_checkin_and_chat_agree_for_running_and_cycling(self):
        self.save_goal()
        estimates = []
        for activity in ('Running', 'Cycling'):
            with self.subTest(activity=activity):
                response = self.client.post('/progress', json=CHECKIN | {'workout_type': activity, 'gender': None})
                self.assertEqual(response.status_code, 200, response.json)
                entry = response.json['entry']
                self.assertEqual(entry['calorie_source'], 'weee_cardio_v1')
                self.assertIsNone(entry['gender'])
                estimates.append(entry['calories_burned'])
                history = self.client.get('/history').json['checkins'][0]
                self.assertEqual(history['calorie_source'], entry['calorie_source'])
                chat = self.client.post('/fitness-chat', json={'messages': [{'role': 'user', 'text':
                    f'{activity} for 45 minutes at 70 kg. Average heart rate 130 bpm. '
                    'Age 25. What is my Daily check-in calorie estimate?'}]})
                self.assertEqual(chat.status_code, 200, chat.json)
                self.assertIn(f"{entry['calories_burned']:,.2f} kcal", chat.json['answer'])
                self.assertIn('WEEE calibration', chat.json['answer'])
        self.assertEqual(len(set(estimates)), 2)


class ClassificationChecks(unittest.TestCase):
    def test_egg_milk_eggplant_and_uncertain_ingredients(self):
        for text,expected in [('Egg, whole','non_veg'),('Eggplant, raw','veg'),('Milk, whole','veg'),
                              ('Gelatin, dry','non_veg'),('Chicken, meatless','unclassified'),
                              ('Unknown prepared meal','unclassified'),('Shortening','unclassified')]:
            self.assertEqual(ingredient_type(text),expected,text)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            with (path/'input_food.csv').open('w',newline='') as f:
                writer=csv.DictWriter(f,fieldnames=['fdc_id','sr_description','gram_weight'])
                writer.writeheader()
                for food_id,text in [(1,'Flour, wheat'),(1,'Egg, whole'),(2,'Unknown sauce'),(3,'Milk'),(3,'Sugar')]:
                    writer.writerow(dict(fdc_id=food_id,sr_description=text,gram_weight=10))
            foods={1:{'description':'Cake'},2:{'description':'Rice dish'},3:{'description':'Dessert'}}
            classify_foods(path,foods)
            self.assertEqual([foods[i]['diet_type'] for i in (1,2,3)],['non_veg','unclassified','veg'])


class DashboardChecks(unittest.TestCase):
    setUp = TrackerChecks.setUp
    # Reuse the temporary database setup but do not run inherited backend checks twice.
    def bridge(self,method,url,**kwargs):
        data = kwargs.get('data')
        if files := kwargs.get('files'):
            data = dict(data or {})
            for field, (name, contents, mime) in files.items():
                data[field] = (BytesIO(contents), name, mime)
        reply=self.client.open(urlsplit(url).path,method=method,query_string=kwargs.get('params'),json=kwargs.get('json'),data=data)
        result=requests.Response(); result.status_code=reply.status_code
        result._content=reply.data; result.headers['Content-Type']='application/json'; result.url=url
        return result

    def test_tracker_sections_save_load_and_tab_state(self):
        dashboard.catalog.clear()
        with patch('requests.request',side_effect=self.bridge):
            app=AppTest.from_file(str(APP),default_timeout=45).run()
            self.assertFalse(app.exception)
            self.assertEqual([x.label for x in app.tabs], ['Goal', 'Goal duration', 'Daily check-in', 'Food log',
                                                            'Analytics', 'Workout history', 'Fitness chat', 'Training'])
            app.text_input(key='goal_name').set_value(GOAL['user_name']).run()
            app.selectbox(key='goal_gender').select('prefer_not_to_say')
            next(b for b in app.button if b.label=='Save goal').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any('Goal saved' in x.value for x in app.success))
            app.session_state['tracker_section']='Daily check-in'; app.run()
            self.assertIsNone(app.selectbox(key='daily_gender').value)
            app.selectbox(key='daily_workout_type').select('Cardio')
            next(b for b in app.button if b.label=='Save and estimate calories').click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(any('328.08' in x.value for x in app.metric))
            app.session_state['tracker_section']='Food log'; app.run()
            self.assertFalse(app.exception)
            item=app.selectbox(key='food_item_veg'); item.select(item.options[0]).run()
            app.button(key='add_food').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any('Food and nutrition' in x.value for x in app.success))
            app.session_state['tracker_section']='Analytics'; app.run()
            app.button(key='refresh_analytics').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(x.label=='Daily check-ins' and x.value=='1' for x in app.metric))
            app.session_state['tracker_section']='Workout history'; app.run()
            app.button(key='load_history').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe),3)
            app.session_state['tracker_section']='Goal'; app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.number_input(key='goal_age').value,25)
            self.assertEqual(app.selectbox(key='goal_gender').value,'prefer_not_to_say')
            app.session_state['tracker_section']='Daily check-in'; app.run()
            self.assertEqual(app.selectbox(key='daily_workout_type').value,'Cardio')
            self.assertEqual(app.number_input(key='daily_duration').value,45)
            app.button(key='load_checkin').click().run()
            self.assertFalse(app.exception)
            app.text_input(key='daily_name').set_value('Another user').run()
            self.assertFalse(any('328.08' in x.value for x in app.metric))

    def test_rest_day_hides_workout_inputs_and_reopens_from_history(self):
        saved_goal = self.client.put('/fitness-profile', json=GOAL)
        self.assertEqual(saved_goal.status_code, 200, saved_goal.json)
        with patch('requests.request', side_effect=self.bridge), \
             patch.object(dashboard, 'catalog', side_effect=RuntimeError('Unavailable workout catalog')):
            app = AppTest.from_file(str(APP), default_timeout=45).run()
            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().text_input(key='daily_name').set_value(GOAL['user_name']).run()
            self.assertTrue(any('Workout types are unavailable' in item.value for item in app.warning))
            app.toggle(key='daily_rest_day').set_value(True).run()
            self.assertFalse(app.exception)
            self.assertFalse(any(item.key == 'daily_duration' for item in app.number_input))
            self.assertFalse(any(item.key == 'daily_workout_type' for item in app.selectbox))
            app.number_input(key='daily_weight').set_value(68.5)
            app.number_input(key='daily_calories_consumed').set_value(1650.)
            app.number_input(key='daily_protein_grams').set_value(81.)
            next(button for button in app.button if button.label == 'Save rest day').click().run()
            self.assertFalse(app.error)
            self.assertTrue(any(item.value == 'Rest day saved.' for item in app.success))
            self.assertTrue(any(item.label == 'Protein logged' and item.value == '81.0 g' for item in app.metric))
            self.assertFalse(any(item.label == 'Estimated workout calories' for item in app.metric))

            app.button(key='daily_open_analytics').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(item.label == 'Daily check-ins' and item.value == '1' for item in app.metric))
            self.assertTrue(any(item.label == 'Estimated workout calories' and item.value == '0.0 kcal' for item in app.metric))

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().button(key='daily_open_workout_history').click().run()
            self.assertTrue(any('Check-in type' in table.value and 'Rest day' in table.value['Check-in type'].values
                                for table in app.dataframe))

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().button(key='load_checkin').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.toggle(key='daily_rest_day').value)
            self.assertEqual(app.number_input(key='daily_weight').value, 68.5)
            self.assertEqual(app.number_input(key='daily_protein_grams').value, 81.)

    def test_daily_checkin_tracks_selected_day_food_targets_and_links(self):
        name = GOAL['user_name']
        today = date.fromisoformat(DAY)
        earlier = today - timedelta(days=1)
        planned = GOAL | {'start_date': earlier.isoformat(),
                          'planning': {'activity_level': 'light_activity', 'duration_days': 125}}
        goal = self.client.put('/fitness-profile', json=planned)
        self.assertEqual(goal.status_code, 200, goal.json)
        food = next(item for item in self.client.get('/foods?diet_type=veg').json['foods']
                    if item['calories_kcal_per_100g'] and item['protein_g_per_100g'])
        result = self.client.post('/food-entries', json={'user_name': name, 'entry_date': DAY,
                                  'fdc_id': food['fdc_id'], 'amount_g': 150, 'diet_type': 'veg'})
        self.assertEqual(result.status_code, 201, result.json)
        food_kcal = result.json['entry']['calories_kcal']
        for day, weight in ((today, 68.5), (earlier, 69.0)):
            result = self.client.post('/progress', json=CHECKIN | {'entry_date': day.isoformat(), 'weight_kg': weight,
                                                                  'calories_consumed': 700, 'protein_grams': 22})
            self.assertEqual(result.status_code, 200, result.json)
        response = self.client.get('/progress', query_string={'user_name': name, 'entry_date': earlier.isoformat()})
        self.assertEqual([row['weight_kg'] for row in response.json['entries']], [69])
        self.assertEqual(self.client.get('/progress', query_string={'user_name': name, 'entry_date': 'bad'}).status_code, 400)

        dashboard.catalog.clear()
        with patch('requests.request', side_effect=self.bridge) as calls:
            app = AppTest.from_file(str(APP), default_timeout=45).run()
            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().text_input(key='daily_name').set_value(name).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.number_input(key='daily_weight').value, 68.5)
            self.assertTrue(any(metric.label == 'Planned total daily burn' for metric in app.metric))
            self.assertEqual(next(metric.value for metric in app.metric if metric.label == 'Calories logged'), f'{food_kcal:,.1f} kcal')

            app.date_input(key='daily_date').set_value(earlier).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.number_input(key='daily_weight').value, 69)
            self.assertEqual(next(metric.value for metric in app.metric if metric.label == 'Calories logged'), '700.0 kcal')

            app.button(key='daily_open_food').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['tracker_section'], 'Food log')
            self.assertEqual(app.text_input(key='food_name').value, name)
            self.assertEqual(app.date_input(key='food_date').value, earlier)

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().button(key='daily_open_analytics').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.date_input(key='analytics_dates').value[-1], earlier)
            self.assertTrue(any(metric.label == 'Daily check-ins' and metric.value == '1' for metric in app.metric))

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().button(key='daily_open_workout_history').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_input(key='history_name').value, name)
            self.assertTrue(any('Daily check-ins' == sub.value for sub in app.subheader))

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().button(key='daily_open_fitness_chat').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['tracker_section'], 'Fitness chat')
            self.assertIn('Cardio for 45 minutes at 69 kg. Average heart rate 130 bpm. Age 25.',
                          app.text_area(key='checkin_chat_draft').value)
            self.assertFalse(any(call.args[0] == 'POST' and call.args[1].endswith('/fitness-chat') for call in calls.call_args_list))
            app.text_area(key='checkin_chat_draft').set_value('I ran 5 km in 30 minutes and weigh 69 kg.')
            next(button for button in app.button if button.label == 'Send question').click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any('active kcal' in message.value for message in app.markdown))

    def test_analytics_compares_only_dates_covered_by_the_selected_goal(self):
        name = GOAL['user_name']
        start = date.fromisoformat(DAY) - timedelta(days=160)
        target_day = start + timedelta(days=112)
        before = start - timedelta(days=1)
        last_covered = target_day - timedelta(days=1)
        next_start = target_day - timedelta(days=2)
        older = GOAL | {'start_date': start.isoformat(),
                        'planning': {'activity_level': 'light_activity', 'duration_days': 112}}
        result = self.client.put('/fitness-profile', json=older)
        self.assertEqual(result.status_code, 200, result.json)
        with closing(database._connect_sqlite()) as conn, conn:
            conn.execute('UPDATE goal_profile_log SET saved_at = ? WHERE user_id = ?',
                         (start.isoformat() + ' 12:00:00', result.json['profile']['profile_id']))
        newer = older | {'start_date': next_start.isoformat(), 'target_weight_kg': 63,
                         'planning': {'activity_level': 'light_activity', 'duration_days': 128}}
        result = self.client.put('/fitness-profile', json=newer)
        self.assertEqual(result.status_code, 200, result.json)

        for day, weight, calories in (
            (before, 90, 900),
            (start, 70, 100),
            (start + timedelta(days=1), 69.2, 300),
            (last_covered, 68, None),
            (target_day, 77, 1500),
        ):
            saved = self.client.post('/progress', json=CHECKIN | {'entry_date': day.isoformat(), 'weight_kg': weight})
            self.assertEqual(saved.status_code, 200, saved.json)
            if calories is not None:
                database.save_food_entry({'user_name': name, 'entry_date': day.isoformat(), 'fdc_id': 1,
                                          'food_description': 'Test portion', 'amount_g': 100,
                                          'calories_kcal': calories, 'protein_g': calories / 10, 'diet_type': 'veg'})

        with patch('requests.request', side_effect=self.bridge):
            app = AppTest.from_file(str(APP), default_timeout=45).run()
            app.session_state['tracker_section'] = 'Analytics'
            app.run().text_input(key='analytics_name').set_value(name).run()
            app.date_input(key='analytics_dates').set_value((before, start + timedelta(days=1))).run()
            app.button(key='refresh_analytics').click().run()
            self.assertFalse(app.exception)
            metrics = {metric.label: metric.value for metric in app.metric}
            self.assertEqual(metrics['Check-in days'], '3 / 7')
            self.assertEqual(metrics['Workout minutes'], '135')
            self.assertEqual(metrics['Weight change'], '-20.8 kg')
            self.assertEqual(metrics['Logged food calories'], '1300.0 kcal')
            self.assertEqual(metrics['Goal weight'], '65 kg')
            self.assertEqual(metrics['Average logged calories'], '200.0 kcal')
            self.assertEqual(metrics['Average logged protein'], '20.0 g')
            self.assertEqual(metrics['Latest check-in during goal'], '69.2 kg')

            app.date_input(key='analytics_dates').set_value((before, target_day)).run()
            self.assertFalse(app.exception)
            metrics = {metric.label: metric.value for metric in app.metric}
            self.assertEqual(metrics['Goal weight'], '63 kg')
            self.assertEqual(metrics['Latest check-in during goal'], '77.0 kg')
            picker = app.selectbox(key='analytics_goal_version')
            picker.select(next(option for option in picker.options if option.startswith('65 kg'))).run()
            self.assertFalse(app.exception)
            metrics = {metric.label: metric.value for metric in app.metric}
            self.assertEqual(metrics['Goal weight'], '65 kg')
            self.assertEqual(metrics['Latest check-in during goal'], '68.0 kg')
            self.assertEqual(metrics['Average logged calories'], '200.0 kcal')
            self.assertTrue(any(item.value == f'Comparison dates: {start} to {last_covered}.' for item in app.caption))

            app.date_input(key='analytics_dates').set_value((before, before)).run()
            self.assertFalse(app.exception)
            metrics = {metric.label: metric.value for metric in app.metric}
            self.assertEqual(metrics['Logged food calories'], '900.0 kcal')
            self.assertNotIn('Goal weight', metrics)
            self.assertNotIn('Average logged calories', metrics)
            self.assertNotIn('Latest check-in during goal', metrics)

            app.session_state['tracker_section'] = 'Daily check-in'
            app.run().text_input(key='daily_name').set_value(name).run()
            newer_target_day = next_start + timedelta(days=128)
            app.date_input(key='daily_date').set_value(newer_target_day).run()
            self.assertFalse(app.exception)
            self.assertFalse(any(metric.label == 'Planned total daily burn' for metric in app.metric))


if __name__=='__main__':
    unittest.main()
