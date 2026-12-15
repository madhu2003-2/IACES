"""Flask application entry point."""

from __future__ import annotations

import os

from flask import Flask

from iaces.api.routes import api
from iaces.api.tracker_tools import tracker_tools
from iaces.config import DATABASE_BACKEND, DATABASE_PATH, configured_path


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_SORT_KEYS"] = False
    app.register_blueprint(api)
    app.register_blueprint(tracker_tools)
    if os.getenv("IACES_ACCOUNT_DATABASE", "").strip():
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
