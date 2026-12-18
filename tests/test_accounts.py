"""Exercise account isolation and lifecycle against a temporary SQLite database."""

from contextlib import closing
from pathlib import Path
import os
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

import requests
from streamlit.testing.v1 import AppTest

from iaces.api.app import create_app
from iaces import database
from iaces.browser_history import SESSION_HEADER, new_browser_history
import test_tracker_workflow as tracker

PASSWORD = "test-only passphrase"


class AccountChecks(TestCase):
    def setUp(self):
        tracker.TrackerChecks.setUp(self)
        path = Path(self.folder.name) / "accounts.sqlite3"
        self.enterContext(patch.dict(os.environ, {"IACES_ACCOUNT_DATABASE": str(path)}))
        self.enterContext(patch("iaces.api.app.DATABASE_BACKEND", "sqlite"))
        self.client = create_app().test_client()

    def register_and_sign_in(self, username):
        credentials = {"username": username, "password": PASSWORD}
        registration = self.client.post("/account/register", json=credentials)
        self.assertEqual(registration.status_code, 201)
        self.assertEqual(registration.json, {"success": True, "username": username})
        login = self.client.post("/account/login", json=credentials)
        self.assertEqual(login.status_code, 200, login.json)
        return {"Authorization": f"Bearer {login.json['token']}"}

    def test_private_history_and_export_are_bound_to_the_account(self):
        self.assertEqual(self.client.get("/history?user_name=alex").status_code, 401)
        self.assertEqual(self.client.post("/progress", json=tracker.CHECKIN).status_code, 401)
        alex = self.register_and_sign_in("alex")
        sam = self.register_and_sign_in("sam")
        goal = self.client.put("/fitness-profile", json=tracker.GOAL | {"user_name": "sam"}, headers=alex)
        self.assertEqual(goal.status_code, 200, goal.json)
        self.assertEqual(goal.json["profile"]["user_name"], "alex")
        saved = self.client.post("/progress", json=tracker.CHECKIN | {"user_name": "sam"}, headers=alex)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json["entry"]["user_name"], "alex")
        self.assertIsNone(self.client.get("/fitness-profile?user_name=alex", headers=sam).json["profile"])
        self.assertEqual(self.client.get("/history?user_name=alex", headers=sam).json["checkins"], [])
        weekly = f"/weekly-progress?end_date={tracker.DAY}"
        self.assertEqual(self.client.get(weekly, headers=sam).json["summary"]["checkin_days"], 0)
        self.assertEqual(self.client.get(weekly, headers=alex).json["summary"]["checkin_days"], 1)

        food = self.client.post("/food-entries", headers=alex, json={
            "entry_date": tracker.DAY, "fdc_id": 1, "amount_g": 100, "diet_type": "veg",
        })
        self.assertEqual(food.status_code, 201, food.json)
        restarted = create_app().test_client()
        report = restarted.get("/account/export?user_name=sam", headers=alex)
        self.assertEqual(report.status_code, 200, report.json)
        self.assertEqual(report.headers["Cache-Control"], "no-store")
        self.assertEqual(report.json["username"], "alex")
        self.assertEqual(len(report.json["goals"]), 1)
        self.assertEqual(len(report.json["foods"]), 1)
        self.assertEqual(report.json["checkins"][0]["user_name"], "alex")
        self.assertNotIn("password_hash", report.get_data(as_text=True))
        self.assertEqual(restarted.get("/account/export", headers=sam).json["foods"], [])

    def test_logout_and_password_confirmed_delete(self):
        alex = self.register_and_sign_in("alex")
        sam = self.register_and_sign_in("sam")
        self.assertEqual(self.client.put("/fitness-profile", json=tracker.GOAL, headers=sam).status_code, 200)
        self.assertEqual(self.client.put("/fitness-profile", json=tracker.GOAL, headers=alex).status_code, 200)
        self.assertEqual(self.client.post("/account/logout", headers=alex).status_code, 200)
        self.assertEqual(self.client.get("/account", headers=alex).status_code, 401)
        result = self.client.post("/account/login", json={"username": "Alex", "password": PASSWORD})
        self.assertEqual(result.status_code, 200, result.json)
        headers = {"Authorization": f"Bearer {result.json['token']}"}
        other_session = self.client.post("/account/login", json={"username": "alex", "password": PASSWORD})
        self.assertEqual(other_session.status_code, 200, other_session.json)
        other_headers = {"Authorization": f"Bearer {other_session.json['token']}"}
        account_db = Path(os.environ["IACES_ACCOUNT_DATABASE"])
        response = self.client.delete("/account", json={"password": "wrong"}, headers=headers)
        self.assertEqual(response.status_code, 403)
        self.assertIsNotNone(self.client.get("/account/export", headers=headers).json["profile"])

        workout = dict(age=25, gender="female", weight=70, duration=45, heart_rate=130)
        self.assertTrue(self.client.post("/calories", json=workout, headers=headers).json["history_saved"])
        self.assertEqual(self.client.post("/progress", json=tracker.CHECKIN, headers=headers).status_code, 200)
        food = {"entry_date": tracker.DAY, "fdc_id": 1, "amount_g": 100, "diet_type": "veg"}
        self.assertEqual(self.client.post("/food-entries", json=food, headers=headers).status_code, 201)
        plan = dict(entry_date=tracker.DAY, workout_type='Running', planned_minutes=30)
        self.assertEqual(self.client.post('/workout-plans', json=plan, headers=headers).status_code, 201)
        strength = dict(entry_date=tracker.DAY, exercise='Squat', set_count=3, reps_per_set=8, load_kg=40)
        self.assertEqual(self.client.post('/strength-entries', json=strength, headers=headers).status_code, 201)
        food_id = self.client.get('/food-entries', query_string={'entry_date': tracker.DAY}, headers=headers).json['entries'][0]['entry_id']
        meal = dict(meal_name='Breakfast', food_entry_ids=[food_id])
        self.assertEqual(self.client.post('/saved-meals', json=meal, headers=headers).status_code, 201)
        logged = dict(date=tracker.DAY, activity='Running', duration_minutes=30, distance_km=5)
        self.assertEqual(self.client.post('/logged-workouts', json=logged, headers=headers).status_code, 201)
        fat = dict(entry_date=tracker.DAY, method='bmi', sex='male', age=30, height_cm=175, weight_kg=75, user_name='sam')
        self.assertEqual(self.client.post('/body-fat-entries', json=fat, headers=headers).status_code, 200)
        self.assertEqual(self.client.get('/body-fat-entries', headers=sam).json['entries'], [])
        export = self.client.get('/account/export', headers=headers).json
        for collection in ('workout_plans', 'strength_entries', 'saved_meals', 'logged_workouts', 'body_fat_entries'):
            self.assertEqual(len(export[collection]), 1)
            self.assertEqual(self.client.get('/account/export', headers=sam).json[collection], [])
        response = self.client.delete("/account", json={"password": PASSWORD}, headers=headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.client.get("/account", headers=headers).status_code, 401)
        self.assertEqual(self.client.get("/account", headers=other_headers).status_code, 401)
        self.assertIsNotNone(self.client.get("/account/export", headers=sam).json["profile"])
        with closing(database._connect_sqlite(account_db)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM workout_sessions").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM progress_entries").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM food_entries").fetchone()[0], 0)
            for table in ('workout_plans', 'strength_entries', 'saved_meals', 'logged_workouts', 'body_fat_entries'):
                self.assertEqual(connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM fitness_profiles").fetchone()[0], 1)
        replacement = self.register_and_sign_in("alex")
        self.assertEqual(self.client.get("/account/export", headers=replacement).json["goals"], [])

    def test_recovery_code_rotation_and_reset_preserve_history(self):
        credentials = {"username": "alex", "password": PASSWORD}
        self.assertEqual(self.client.post("/account/register", json=credentials).status_code, 201)
        login = self.client.post("/account/login", json=credentials)
        original_code = login.json["recovery_code"]
        headers = {"Authorization": f"Bearer {login.json['token']}"}
        other_login = self.client.post("/account/login", json=credentials)
        self.assertNotIn("recovery_code", other_login.json)
        other_headers = {"Authorization": f"Bearer {other_login.json['token']}"}
        self.assertEqual(self.client.put("/fitness-profile", headers=headers, json=tracker.GOAL).status_code, 200)
        self.assertEqual(self.client.post("/account/recovery-code", json=credentials).status_code, 401)
        self.assertEqual(self.client.post("/account/recovery-code", headers=headers,
                                          json={"password": "incorrect"}).status_code, 403)

        replaced = self.client.post("/account/recovery-code", headers=headers, json=credentials)
        code = replaced.json["recovery_code"]
        self.assertNotEqual(code, original_code)
        self.assertEqual(replaced.headers["Cache-Control"], "no-store")
        with closing(database._connect_sqlite(Path(os.environ["IACES_ACCOUNT_DATABASE"]))) as connection:
            stored = connection.execute("SELECT code_hash FROM account_recovery_codes").fetchone()[0]
            self.assertNotIn(code.replace("-", ""), stored)

        reset_path = "/account/reset-password"
        reset = credentials | {"password": "updated password", "recovery_code": code}
        superseded = self.client.post(reset_path, json=reset | {"recovery_code": original_code})
        unknown = self.client.post(reset_path, json=reset | {"username": "unknown"})
        self.assertEqual(superseded.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(superseded.json, unknown.json)
        self.assertEqual(self.client.post(reset_path, json=reset | {"password": "1234"}).status_code, 400)
        recovered = self.client.post(reset_path, json=reset | {"recovery_code": code.upper().replace("-", "")})
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json, {"success": True, "username": "alex"})
        for revoked in (headers, other_headers):
            self.assertEqual(self.client.get("/account", headers=revoked).status_code, 401)
        self.assertEqual(self.client.post(reset_path, json=reset).status_code, 401)
        self.assertEqual(self.client.post("/account/login", json=credentials).status_code, 401)

        login = create_app().test_client().post("/account/login", json=credentials | {"password": reset["password"]})
        self.assertNotEqual(login.json["recovery_code"], code)
        new_headers = {"Authorization": f"Bearer {login.json['token']}"}
        saved = self.client.get("/account/export", headers=new_headers)
        self.assertEqual(len(saved.json["goals"]), 1)

    def mock_dashboard_requests(self):
        def bridge(method, url, **kwargs):
            response = self.client.open(urlsplit(url).path, method=method, headers=kwargs.get("headers"),
                                        query_string=kwargs.get("params"), json=kwargs.get("json"))
            result = requests.Response()
            result.status_code = response.status_code
            result._content = response.data
            result.headers["Content-Type"] = response.content_type
            return result

        return patch("requests.request", side_effect=bridge)

    def test_guest_history_is_isolated_from_accounts_and_other_guests(self):
        root = Path(self.folder.name) / "browser-history"
        root.mkdir()
        with (
            patch.dict(os.environ, {"IACES_HOSTED_SESSION_DIR": str(root)}),
            patch.object(database, "DATABASE_ENABLED", False),
            new_browser_history(str(root)) as first,
            new_browser_history(str(root)) as second,
        ):
            self.client = create_app().test_client()
            account = self.register_and_sign_in("alex")
            guest = {SESSION_HEADER: Path(first).name}
            other_guest = {SESSION_HEADER: Path(second).name}
            name = {"user_name": "alex"}

            private = self.client.put("/fitness-profile", headers=account, json=tracker.GOAL)
            self.assertEqual(private.status_code, 200, private.json)
            self.assertIsNone(self.client.get("/fitness-profile", query_string=name, headers=guest).json["profile"])
            saved = self.client.put("/fitness-profile", headers=guest,
                                    json=tracker.GOAL | name | {"starting_weight_kg": 75})
            self.assertEqual(saved.status_code, 200, saved.json)
            self.assertEqual(self.client.get("/fitness-profile", query_string=name, headers=guest)
                             .json["profile"]["starting_weight_kg"], 75)
            self.assertEqual(self.client.get("/fitness-profile", query_string=name, headers=guest | account)
                             .json["profile"]["starting_weight_kg"], 70)
            self.assertIsNone(self.client.get("/fitness-profile", query_string=name, headers=other_guest).json["profile"])
            self.assertEqual(self.client.get("/account/export", headers=guest).status_code, 401)
            self.assertEqual(self.client.get("/history", headers=guest | {"Authorization": "Bearer invalid"})
                             .status_code, 401)
            self.assertEqual(self.client.get("/history", headers={SESSION_HEADER: "missing"}).status_code, 403)
            self.assertEqual(self.client.get("/history").status_code, 401)

    def test_dashboard_guest_can_leave_for_sign_in(self):
        root = Path(self.folder.name) / "browser-history"
        root.mkdir()
        with patch.dict(os.environ, {"IACES_HOSTED_SESSION_DIR": str(root)}), self.mock_dashboard_requests():
            self.client = create_app().test_client()
            app = AppTest.from_file(str(tracker.APP), default_timeout=45).run()
            next(item for item in app.button if item.label == "Continue as guest").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(app.tabs)
            self.assertEqual(app.session_state["_account_name"], "Guest")
            self.assertFalse(any(item.label == "Sign out" for item in app.button))

            next(item for item in app.button if item.label == "Leave guest session").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.tabs)
            self.assertNotIn("_account_name", app.session_state)
            self.assertTrue(any(item.label == "Sign in" for item in app.button))
            self.assertFalse(list(root.iterdir()))

    def test_dashboard_create_account_sign_in_and_recover_password(self):
        with self.mock_dashboard_requests():
            app = AppTest.from_file(str(tracker.APP), default_timeout=45).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.tabs)

            app.segmented_control(key="account_action").set_value("Create account").run()
            self.assertFalse(any(item.label == "Sign in" for item in app.button))
            next(item for item in app.text_input if item.label == "Username").set_value("alex")
            next(item for item in app.text_input if item.label == "Password").set_value("four")
            next(item for item in app.button if item.label == "Create account").click().run()
            self.assertEqual(app.error[0].value, "Use a password of 5–128 characters.")

            next(item for item in app.text_input if item.label == "Username").set_value("alex")
            next(item for item in app.text_input if item.label == "Password").set_value("short")
            next(item for item in app.button if item.label == "Create account").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertFalse(app.tabs)
            self.assertFalse(app.warning)
            self.assertNotIn("_account_session", app.session_state)
            self.assertEqual(app.success[0].value, "Account created successfully. Sign in to open your account.")
            self.assertFalse(any(item.label == "Create account" for item in app.button))
            self.assertEqual(next(item for item in app.text_input if item.label == "Username").value, "alex")
            self.assertEqual(next(item for item in app.text_input if item.label == "Password").value, "")
            with closing(database._connect_sqlite(Path(os.environ["IACES_ACCOUNT_DATABASE"]))) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM account_sessions").fetchone()[0], 0)

            next(item for item in app.text_input if item.label == "Password").set_value("short")
            next(item for item in app.button if item.label == "Sign in").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(app.tabs)
            code = app.session_state["_new_recovery_code"]
            next(item for item in app.button if item.label == "I saved my recovery code").click().run()
            self.assertNotIn("_new_recovery_code", app.session_state)
            next(item for item in app.button if item.label == "Sign out").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.tabs)

            app.segmented_control(key="account_action").set_value("Forgot password").run()
            reset_fields = {
                "Username": "alex",
                "Recovery code": code,
                "New password": "replacement",
                "Confirm new password": "replacement",
            }
            for field in app.text_input:
                if field.label in reset_fields:
                    field.set_value(reset_fields[field.label])
            next(item for item in app.button if item.label == "Reset password").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertFalse(app.tabs)
            self.assertEqual(app.success[0].value, "Password reset successfully. Sign in with your new password.")
            self.assertEqual(app.text_input(key="account_login_username").value, "alex")
            next(item for item in app.text_input if item.label == "Password").set_value("replacement")
            next(item for item in app.button if item.label == "Sign in").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error, [item.value for item in app.error])
            self.assertTrue(app.tabs)
            self.assertNotEqual(app.session_state["_new_recovery_code"], code)
