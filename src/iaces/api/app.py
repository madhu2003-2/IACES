"""Flask application entry point."""

from __future__ import annotations

import os
from pathlib import Path
import re

from flask import Flask, g, jsonify, request

from iaces.api.routes import api
from iaces.api.tracker_tools import tracker_tools
from iaces.browser_history import SESSION_HEADER, browser_history_database
from iaces.config import DATABASE_BACKEND, DATABASE_ENABLED, DATABASE_PATH, configured_path


def _install_browser_history(app: Flask, root: Path, account_mode: bool) -> None:
    @app.before_request
    def use_browser_history():
        session = request.headers.get(SESSION_HEADER)
        if account_mode and (
            session is None
            or "Authorization" in request.headers
            or request.blueprint not in {"api", "tracker_tools"}
        ):
            return None
        path = browser_history_database(root, session or "")
        if path is None:
            return jsonify(success=False, error="Start a new guest session to use temporary history."), 403
        g.workout_database_path = path
        g.guest_history = True
        return None


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False
    app.register_blueprint(api)
    app.register_blueprint(tracker_tools)
    account_database = os.getenv("IACES_ACCOUNT_DATABASE", "").strip()
    if session_root := os.getenv("IACES_HOSTED_SESSION_DIR", "").strip():
        if DATABASE_BACKEND != "sqlite" and not account_database.startswith("mysql:"):
            raise ValueError("Temporary browser history requires SQLite or MySQL account mode.")
        _install_browser_history(app, Path(session_root).resolve(), bool(account_database))
    if account_database:
        from iaces.api.accounts import install_accounts

        if account_database.startswith("mysql:"):
            schema = account_database.removeprefix("mysql:")
            if (DATABASE_BACKEND != "mysql" or not DATABASE_ENABLED
                    or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", schema)):
                raise ValueError("MySQL accounts require DATABASE_ENABLED=true, DATABASE_BACKEND=mysql, "
                                 "and a MySQL schema name in IACES_ACCOUNT_DATABASE.")
            install_accounts(app, mysql_schema=schema)
        else:
            path = configured_path("IACES_ACCOUNT_DATABASE", "database/accounts.sqlite3")
            if DATABASE_BACKEND != "sqlite" or path.resolve() == DATABASE_PATH.resolve():
                raise ValueError("SQLite accounts require DATABASE_BACKEND=sqlite and a separate account file.")
            install_accounts(app, path)
    return app


def main() -> None:
    app = create_app()
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    port = int(os.getenv("FLASK_PORT", "5001"))
    debug = os.getenv("FLASK_DEBUG", "false").strip().lower() in {"1", "true", "yes"}
    app.run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    main()
