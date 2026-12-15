"""Private account sessions for the SQLite tracker."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
from secrets import token_urlsafe
import sqlite3
from time import time
from uuid import uuid4

from flask import Blueprint, Flask, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from iaces.config import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from iaces.database import _connect_sqlite, get_fitness_profile, get_linked_history
from iaces.tracker_records import export_records

accounts = Blueprint("accounts", __name__)
SESSION_SECONDS = 7 * 24 * 60 * 60


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA secure_delete = ON")
    return connection


def _db():
    return closing(_connect(current_app.config["ACCOUNT_DATABASE"]))


def install_accounts(app: Flask, path: Path) -> None:
    with closing(_connect_sqlite(path)) as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS account_sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES accounts(user_id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_account_sessions_user ON account_sessions(user_id);
            CREATE TABLE IF NOT EXISTS account_rate_limits (
                bucket TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
        """)
    app.config.update(ACCOUNT_DATABASE=path, MAX_CONTENT_LENGTH=64 * 1024)
    app.extensions["account_dummy_hash"] = generate_password_hash(token_urlsafe(32))
    app.register_blueprint(accounts)
    app.before_request(_require_account)
    app.after_request(_private_response)


def _error(message: str, status: int):
    return jsonify(success=False, error=message), status


def _private_response(response):
    response.headers["Cache-Control"] = "no-store"
    return response


def _require_account():
    if request.endpoint in {None, "api.health", "accounts.register", "accounts.login"}:
        return None
    if g.get("guest_history"):
        return None
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return _error("Sign in to access private history.", 401)
    g.session_hash = sha256(token.encode()).hexdigest()
    with _db() as connection:
        account = connection.execute("""
            SELECT a.user_id, a.username, a.password_hash, u.display_name AS storage_name
            FROM account_sessions s JOIN accounts a ON a.user_id = s.user_id
            JOIN users u ON u.user_id = a.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
        """, (g.session_hash, int(time()))).fetchone()
    if account is None:
        return _error("Your session has expired. Sign in again.", 401)
    g.account = account
    g.workout_database_path = current_app.config["ACCOUNT_DATABASE"]
    return None


def _credentials():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return "", ""
    username = payload.get("username")
    password = payload.get("password")
    return (
        username.strip().lower() if isinstance(username, str) else "",
        password if isinstance(password, str) and len(password) <= MAX_PASSWORD_LENGTH else "",
    )


def _issue_session(connection, user_id, username, status=200):
    token = token_urlsafe(32)
    now = int(time())
    connection.execute("DELETE FROM account_sessions WHERE expires_at <= ?", (now,))
    connection.execute(
        "INSERT INTO account_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (sha256(token.encode()).hexdigest(), user_id, now + SESSION_SECONDS),
    )
    return jsonify(success=True, username=username, token=token), status


def _allow_attempt(bucket, limit, seconds):
    now = int(time())
    with _db() as connection, connection:
        connection.execute("DELETE FROM account_rate_limits WHERE expires_at <= ?", (now,))
        updated = connection.execute("""
            INSERT INTO account_rate_limits (bucket, attempts, expires_at) VALUES (?, 1, ?)
            ON CONFLICT(bucket) DO UPDATE SET attempts = attempts + 1
            WHERE attempts < ?
        """, (bucket, now + seconds, limit))
        return updated.rowcount == 1


@accounts.post("/account/register")
def register():
    username, password = _credentials()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,39}", username):
        return _error("Use 3–40 letters, digits, dots, hyphens or underscores. Start with a letter or digit.", 400)
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return _error(f"Use a password of {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters.", 400)
    if not _allow_attempt("registration", 30, 3600):
        return _error("Too many registrations. Try again later.", 429)
    password_hash = generate_password_hash(password)
    with _db() as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
            return _error("That username is already in use.", 409)
        user_id = connection.execute(
            "INSERT INTO users (display_name) VALUES (?)", (uuid4().hex,)
        ).lastrowid
        connection.execute(
            "INSERT INTO accounts (user_id, username, password_hash) VALUES (?, ?, ?)",
            (user_id, username, password_hash),
        )
        return _issue_session(connection, user_id, username, 201)


@accounts.post("/account/login")
def login():
    username, password = _credentials()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,39}", username) or not password:
        return _error("Username or password is incorrect.", 401)
    bucket = f"login:{username}"
    if not _allow_attempt("login", 120, 60) or not _allow_attempt(bucket, 8, 900):
        return _error("Too many sign-in attempts. Try again later.", 429)
    with _db() as connection:
        account = connection.execute(
            "SELECT user_id, password_hash FROM accounts WHERE username = ?", (username,)
        ).fetchone()
        password_hash = account["password_hash"] if account else current_app.extensions["account_dummy_hash"]
        if not check_password_hash(password_hash, password) or account is None:
            return _error("Username or password is incorrect.", 401)
        with connection:
            # The account could have been deleted while its password was being checked.
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute("SELECT 1 FROM accounts WHERE user_id = ?", (account["user_id"],)).fetchone():
                return _error("Username or password is incorrect.", 401)
            connection.execute("DELETE FROM account_rate_limits WHERE bucket = ?", (bucket,))
            return _issue_session(connection, account["user_id"], username)


@accounts.get("/account")
def status():
    return jsonify(success=True, username=g.account["username"])


@accounts.post("/account/logout")
def logout():
    with _db() as connection, connection:
        connection.execute("DELETE FROM account_sessions WHERE token_hash = ?", (g.session_hash,))
    return jsonify(success=True)


@accounts.get("/account/export")
def export():
    name = g.account["storage_name"]
    data = {"username": g.account["username"], "profile": get_fitness_profile(name),
            **get_linked_history(name, include_all_goals=True), **export_records(name)}
    response = jsonify(success=True, **data)
    response.headers["Content-Disposition"] = 'attachment; filename="fitpredict-history.json"'
    return response


@accounts.delete("/account")
def delete():
    payload = request.get_json(silent=True)
    password = payload.get("password") if isinstance(payload, dict) else None
    if not isinstance(password, str) or not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
        return _error("Enter your current password to delete the account.", 400)
    if not _allow_attempt(f"delete:{g.account['user_id']}", 5, 900):
        return _error("Too many password attempts. Try again later.", 429)
    if not check_password_hash(g.account["password_hash"], password):
        return _error("Password is incorrect.", 403)
    with _db() as connection, connection:
        user_id = g.account["user_id"]
        connection.execute("DELETE FROM workout_sessions WHERE user_id = ?", (user_id,))
        connection.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        connection.execute("DELETE FROM account_rate_limits WHERE bucket IN (?, ?)",
                           (f"login:{g.account['username']}", f"delete:{user_id}"))
    return jsonify(success=True)
