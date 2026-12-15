"""Flask application entry point."""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, g, jsonify, request

from iaces.api.routes import api
from iaces.api.tracker_tools import tracker_tools
from iaces.browser_history import SESSION_HEADER, browser_history_database
from iaces.config import DATABASE_BACKEND, DATABASE_PATH, configured_path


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
    account_mode = bool(os.getenv("IACES_ACCOUNT_DATABASE", "").strip())
    if session_root := os.getenv("IACES_HOSTED_SESSION_DIR", "").strip():
        if DATABASE_BACKEND != "sqlite":
            raise ValueError("Temporary browser history requires SQLite.")
        _install_browser_history(app, Path(session_root).resolve(), account_mode)
    if account_mode:
        from iaces.api.accounts import install_accounts

        path = configured_path("IACES_ACCOUNT_DATABASE", "database/accounts.sqlite3")
        if DATABASE_BACKEND != "sqlite" or path.resolve() == DATABASE_PATH.resolve():
            raise ValueError("Private accounts require SQLite and a separate IACES_ACCOUNT_DATABASE file.")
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
