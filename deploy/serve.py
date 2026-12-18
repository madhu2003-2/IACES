"""Start the hosted dashboard and its private, same-process Flask API."""
import os
from pathlib import Path
import sys
import tempfile
import threading

from dotenv import load_dotenv
from waitress import create_server

ROOT = Path(__file__).resolve().parents[1]


def run(session_root):
    os.environ.setdefault("DATABASE_BACKEND", "sqlite")
    os.environ.update(
        DATABASE_ENABLED="true",
        FITPREDICT_MODEL_PATH=str(ROOT / "deploy/workout.joblib"),
        FITPREDICT_MANIFEST_PATH=str(ROOT / "deploy/workout_manifest.json"),
        IACES_HOSTED_SESSION_DIR=str(session_root),
    )
    # Import after applying the hosted settings. The local CLI retains its own config.
    from iaces.api.app import create_app
    from iaces.ml.predict import load_model
    from streamlit.web import cli

    load_model()
    if source := os.getenv("IACES_MYSQL_MIGRATION_SOURCE", "").strip():
        from migrate_accounts_mysql import migrate

        account_database = os.getenv("IACES_ACCOUNT_DATABASE", "").strip()
        if os.environ["DATABASE_BACKEND"] != "mysql" or not account_database.startswith("mysql:"):
            raise ValueError("The account migration requires MySQL account mode.")
        migrate(Path(source), account_database.removeprefix("mysql:"))
    app = create_app()

    server = create_server(app, host="127.0.0.1", port=0)
    os.environ["FITPREDICT_API_URL"] = f"http://127.0.0.1:{server.effective_port}"
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    try:
        sys.argv = [
            "streamlit", "run", str(ROOT / "frontend/streamlit_app.py"),
            f"--server.address={os.getenv('STREAMLIT_SERVER_ADDRESS', '0.0.0.0')}",
            f"--server.port={os.getenv('PORT', '8501')}",
            "--server.headless=true", "--server.fileWatcherType=none",
            "--browser.gatherUsageStats=false",
        ]
        cli.main()
    finally:
        server.task_dispatcher.shutdown()
        server.close()


if __name__ == "__main__":
    load_dotenv(ROOT / ".env")
    with tempfile.TemporaryDirectory(prefix="iaces-hosted-") as directory:
        run(Path(directory))
