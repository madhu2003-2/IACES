"""Regression checks for API address mix-ups and invalid JSON responses."""
from pathlib import Path
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import requests
from streamlit.testing.v1 import AppTest

from iaces.api_client import APIResponseError, default_api_url, read_api_json, validate_health
from iaces.api.app import create_app

APP = Path(__file__).resolve().parents[1] / 'frontend/streamlit_app.py'


def setUpModule():
    account_mode = patch.dict(os.environ, {"IACES_ACCOUNT_DATABASE": "", "IACES_HOSTED_SESSION_DIR": ""})
    account_mode.start()
    unittest.addModuleCleanup(account_mode.stop)


def response(body, status=200, content_type='application/json'):
    item = requests.Response()
    item.status_code = status
    item.headers['Content-Type'] = content_type
    item._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    item.url = 'http://127.0.0.1:5001/test'
    return item


class ConnectionChecks(unittest.TestCase):
    def test_project_settings_and_process_override(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'.env'
            path.write_text('FLASK_PORT=5991\nFITPREDICT_API_URL=http://127.0.0.1:5992/\n')
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(default_api_url(path), 'http://127.0.0.1:5992')
                os.environ['FITPREDICT_API_URL'] = 'http://127.0.0.1:5993/'
                self.assertEqual(default_api_url(path), 'http://127.0.0.1:5993')

    def test_port_fallback_and_default(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            path = Path(folder)/'.env'
            path.write_text('FLASK_PORT=5991\n')
            self.assertEqual(default_api_url(path), 'http://127.0.0.1:5991')
            path.write_text('')
            self.assertEqual(default_api_url(path), 'http://127.0.0.1:5001')

    def test_html_error_explains_wrong_address_without_exposing_page(self):
        for status in (200, 404, 500):
            with self.subTest(status=status), self.assertRaises(APIResponseError) as error:
                read_api_json(response('<html>private server detail</html>', status, 'text/html'))
            self.assertIn('web page', str(error.exception))
            self.assertIn(str(status), str(error.exception))
            self.assertNotIn('private server detail', str(error.exception))

    def test_empty_invalid_json_and_non_object_payloads(self):
        for body in ('', 'not-json', '[]', 'null', '"string"'):
            with self.subTest(body=body), self.assertRaises(APIResponseError):
                read_api_json(response(body))

    def test_valid_api_error_is_preserved(self):
        payload = {'success':False, 'errors':['Duration must be positive.']}
        self.assertEqual(read_api_json(response(payload, 400)), payload)

    def test_health_rejects_other_service_and_accepts_current_and_older_iaces(self):
        with self.assertRaisesRegex(APIResponseError, 'not the IACES API'):
            validate_health({'service':'another-project-api','status':'ok'})
        validate_health({'service':'iaces-api','status':'ok','model_available':True})
        validate_health({'success':True,'status':'ok','model_available':False})

    def test_api_identifies_itself_and_predicts_without_saving_history(self):
        with patch('iaces.api.routes.DATABASE_ENABLED', False):
            client = create_app().test_client()
            self.assertEqual(client.get('/health').json['service'], 'iaces-api')
            result = client.post('/calories', json={'age':25,'gender':'Female','weight':70,
                                                 'duration':45,'heart_rate':130})
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json['success'])
        self.assertGreater(result.json['estimated_calories'], 0)
        self.assertFalse(result.json['history_saved'])

    def test_model_benchmark_identifies_the_bundled_artifact_and_breakdowns(self):
        from hashlib import sha256

        response = create_app().test_client().get('/model-benchmark')
        self.assertEqual(response.status_code, 200, response.json)
        report = response.json['report']
        expected = sha256((APP.parents[1] / 'deploy' / 'workout.joblib').read_bytes()).hexdigest()
        self.assertEqual(report['model_sha256'], expected)
        for grouping in ('by_activity', 'by_duration'):
            self.assertEqual(sum(group['bouts'] for group in report[grouping]), report['overall']['bouts'])

    def test_running_cycling_benchmark_reports_all_estimators(self):
        response = create_app().test_client().get('/running-cycling-benchmark')
        self.assertEqual(response.status_code, 200, response.json)
        report = response.json['report']
        self.assertEqual({row['activity'] for row in report['by_activity']}, {'Running', 'Cycling'})
        for group in ('by_activity', 'by_duration'):
            self.assertEqual(sum(row['bouts'] for row in report[group]), report['overall']['bouts'])
        self.assertEqual(set(report['overall']['models']), {'bundled_duration_only', 'generic_cardio', 'weee_cardio_v1'})


class DashboardConnectionChecks(unittest.TestCase):
    def app(self):
        return AppTest.from_file(str(APP), default_timeout=30).run()

    def test_switching_backend_clears_data_loaded_from_the_previous_server(self):
        app = self.app()
        app.session_state['analytics_data'] = {'owner': 'Earlier profile'}
        app.session_state['weekly_summary'] = ('earlier server', {})
        app.text_input(key='iaces_api_url').set_value('http://127.0.0.1:5992').run()
        self.assertFalse(app.exception)
        self.assertEqual(app.text_input(key='iaces_api_url').value, 'http://127.0.0.1:5992')
        self.assertNotIn('analytics_data', app.session_state)
        self.assertNotIn('weekly_summary', app.session_state)

    def test_check_api_reports_html_as_wrong_address(self):
        with patch('requests.get', return_value=response('<html>dashboard</html>', content_type='text/html')):
            app = self.app()
            app.button(key='check_api').click().run()
        self.assertFalse(app.exception)
        self.assertIn('web page', app.error[0].value)
        self.assertNotIn('Expecting value', app.error[0].value)

    def test_check_api_rejects_unrelated_service(self):
        with patch('requests.get', return_value=response({'service':'another-project-api','status':'ok'})):
            app = self.app()
            app.button(key='check_api').click().run()
        self.assertFalse(app.exception)
        self.assertIn('not the IACES API', app.error[0].value)

    def test_valid_health_shows_ready(self):
        with patch('requests.get', return_value=response({'service':'iaces-api','model_available':True})):
            app = self.app()
            app.button(key='check_api').click().run()
        self.assertFalse(app.exception)
        self.assertIn('API is ready', app.success[0].value)

    def test_unreachable_backend_is_still_a_connection_error(self):
        with patch('requests.get', side_effect=requests.ConnectionError('Connection refused')):
            app = self.app()
            app.button(key='check_api').click().run()
        self.assertFalse(app.exception)
        self.assertIn('Could not reach', app.error[0].value)

    def test_prediction_html_and_valid_api_error_are_handled(self):
        from iaces.dashboard import catalog
        cases = [(response('<html>Not Found</html>',404,'text/html'),'web page'),
                 (response({'success':False,'errors':['Bad duration']},400),'Bad duration')]
        for reply, message in cases:
            catalog.clear()
            def fake(method,url,**kwargs):
                if url.endswith('/workout-types'):
                    return response({'success':True,'count':1,'named_count':1,'coded_count':0,
                                     'types':[{'value':'Cardio','named':True}]})
                return reply
            with self.subTest(message=message), patch('requests.request',side_effect=fake):
                app = self.app()
                app.session_state['tracker_section']='Daily check-in'; app.run()
                next(button for button in app.button if button.label == 'Save and estimate calories').click().run()
                self.assertFalse(app.exception)
                self.assertIn(message,app.error[0].value)

    def test_history_invalid_json_is_readable(self):
        with patch('requests.request',return_value=response('<html>wrong server</html>',404,'text/html')):
            app=self.app()
            app.session_state['tracker_section']='Workout history'; app.run()
            app.button(key='load_history').click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any('web page' in item.value for item in app.error))


if __name__ == '__main__':
    unittest.main()
