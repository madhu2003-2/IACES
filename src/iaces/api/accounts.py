"""Private accounts for SQLite and MySQL tracker databases."""

from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
import re
from secrets import token_hex, token_urlsafe
import sqlite3
from time import time
from uuid import uuid4

from flask import Blueprint, Flask, current_app, g, jsonify, request
from mysql.connector import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from iaces.config import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, PROJECT_ROOT
from iaces.database import _connect_mysql, _connect_sqlite, get_fitness_profile, get_linked_history
from iaces.tracker_records import export_records

accounts = Blueprint("accounts", __name__)
SESSION_SECONDS = 7 * 24 * 60 * 60
PUBLIC_ENDPOINTS = {None, "api.health", "accounts.register", "accounts.login", "accounts.reset_password"}
USERNAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]{2,39}")


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA secure_delete = ON")
    return connection


@contextmanager
def _db(*, write=False):
    schema = current_app.config["ACCOUNT_MYSQL_SCHEMA"]
    connection = _connect_mysql(schema) if schema else _connect(current_app.config["ACCOUNT_DATABASE"])
    with closing(connection), closing(connection.cursor(**({"dictionary": True, "buffered": True} if schema else {}))) as cursor:
        def execute(query, params=()):
            cursor.execute(query.replace("?", "%s") if schema else query, params)
            return cursor

        if write:
            if schema:
                connection.start_transaction(isolation_level="READ COMMITTED")
            else:
                execute("BEGIN IMMEDIATE")
        try:
            yield execute
            if write:
                connection.commit()
        except Exception:
            if write:
                connection.rollback()
            raise


def _locked(query):
    return query + " FOR UPDATE" if current_app.config["ACCOUNT_MYSQL_SCHEMA"] else query


def _install_sqlite_accounts(path: Path) -> None:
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
            CREATE TABLE IF NOT EXISTS account_recovery_codes (
                user_id INTEGER PRIMARY KEY REFERENCES accounts(user_id) ON DELETE CASCADE,
                code_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS account_rate_limits (
                bucket TEXT PRIMARY KEY,
                attempts INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            );
        """)


def install_accounts(app: Flask, path: Path | None = None, *, mysql_schema: str | None = None) -> None:
    if mysql_schema:
        statements = (PROJECT_ROOT / "database" / "accounts_mysql.sql").read_text(encoding="utf-8")
        with closing(_connect_mysql(mysql_schema)) as connection, closing(connection.cursor()) as cursor:
            for statement in statements.split(";"):
                if statement.strip():
                    cursor.execute(statement)
    elif path is not None:
        _install_sqlite_accounts(path)
    else:
        raise ValueError("An account database is required.")
    app.config.update(ACCOUNT_DATABASE=path, ACCOUNT_MYSQL_SCHEMA=mysql_schema, MAX_CONTENT_LENGTH=64 * 1024)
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
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if g.get("guest_history"):
        return None
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return _error("Sign in to access private history.", 401)
    g.session_hash = sha256(token.encode()).hexdigest()
    with _db() as execute:
        account = execute("""
            SELECT a.user_id, a.username, a.password_hash, u.display_name AS storage_name
            FROM account_sessions s JOIN accounts a ON a.user_id = s.user_id
            JOIN users u ON u.user_id = a.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
        """, (g.session_hash, int(time()))).fetchone()
    if account is None:
        return _error("Your session has expired. Sign in again.", 401)
    g.account = account
    if current_app.config["ACCOUNT_MYSQL_SCHEMA"]:
        g.account_mysql_schema = current_app.config["ACCOUNT_MYSQL_SCHEMA"]
    else:
        g.workout_database_path = current_app.config["ACCOUNT_DATABASE"]
    return None


def _payload():
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def _credentials(payload):
    username = payload.get("username")
    password = payload.get("password")
    return (
        username.strip().lower() if isinstance(username, str) else "",
        password if isinstance(password, str) and len(password) <= MAX_PASSWORD_LENGTH else "",
    )


def _issue_session(execute, user_id, username):
    token = token_urlsafe(32)
    now = int(time())
    execute("DELETE FROM account_sessions WHERE expires_at <= ?", (now,))
    execute(
        "INSERT INTO account_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (sha256(token.encode()).hexdigest(), user_id, now + SESSION_SECONDS),
    )
    response = {"success": True, "username": username, "token": token}
    if not execute("SELECT 1 FROM account_recovery_codes WHERE user_id = ?", (user_id,)).fetchone():
        response["recovery_code"] = _replace_recovery_code(execute, user_id)
    return jsonify(response)


def _replace_recovery_code(execute, user_id):
    code = token_hex(16)
    execute("DELETE FROM account_recovery_codes WHERE user_id = ?", (user_id,))
    execute("INSERT INTO account_recovery_codes (user_id, code_hash) VALUES (?, ?)",
            (user_id, sha256(code.encode()).hexdigest()))
    return "-".join(code[index:index + 8] for index in range(0, len(code), 8))


def _current_session_and_password(execute):
    user_id = g.account["user_id"]
    account = execute(_locked("SELECT 1 FROM accounts WHERE user_id = ? AND password_hash = ?"),
                      (user_id, g.account["password_hash"])).fetchone()
    return account and execute(_locked("""
        SELECT 1 FROM account_sessions WHERE user_id = ? AND token_hash = ? AND expires_at > ?
    """), (user_id, g.session_hash, int(time()))).fetchone()


def _allow_attempt(bucket, limit, seconds):
    now = int(time())
    with _db(write=True) as execute:
        execute("DELETE FROM account_rate_limits WHERE expires_at <= ?", (now,))
        if current_app.config["ACCOUNT_MYSQL_SCHEMA"]:
            execute("""
                INSERT INTO account_rate_limits (bucket, attempts, expires_at) VALUES (?, 0, ?)
                ON DUPLICATE KEY UPDATE bucket = bucket
            """, (bucket, now + seconds))
            return execute("UPDATE account_rate_limits SET attempts = attempts + 1 WHERE bucket = ? AND attempts < ?",
                           (bucket, limit)).rowcount == 1
        updated = execute("""
            INSERT INTO account_rate_limits (bucket, attempts, expires_at) VALUES (?, 1, ?)
            ON CONFLICT(bucket) DO UPDATE SET attempts = attempts + 1
            WHERE attempts < ?
        """, (bucket, now + seconds, limit))
        return updated.rowcount == 1


@accounts.post("/account/register")
def register():
    username, password = _credentials(_payload())
    if not USERNAME_PATTERN.fullmatch(username):
        return _error("Use 3–40 letters, digits, dots, hyphens or underscores. Start with a letter or digit.", 400)
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return _error(f"Use a password of {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters.", 400)
    if not _allow_attempt("registration", 30, 3600):
        return _error("Too many registrations. Try again later.", 429)
    password_hash = generate_password_hash(password)
    try:
        with _db(write=True) as execute:
            if execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
                return _error("That username is already in use.", 409)
            user_id = execute("INSERT INTO users (display_name) VALUES (?)", (uuid4().hex,)).lastrowid
            execute("INSERT INTO accounts (user_id, username, password_hash) VALUES (?, ?, ?)",
                    (user_id, username, password_hash))
    except IntegrityError as exc:
        if exc.errno == 1062:
            return _error("That username is already in use.", 409)
        raise
    return jsonify(success=True, username=username), 201


@accounts.post("/account/login")
def login():
    username, password = _credentials(_payload())
    if not USERNAME_PATTERN.fullmatch(username) or not password:
        return _error("Username or password is incorrect.", 401)
    bucket = f"login:{username}"
    if not _allow_attempt("login", 120, 60) or not _allow_attempt(bucket, 8, 900):
        return _error("Too many sign-in attempts. Try again later.", 429)
    with _db() as execute:
        account = execute("SELECT user_id, password_hash FROM accounts WHERE username = ?", (username,)).fetchone()
    password_hash = account["password_hash"] if account else current_app.extensions["account_dummy_hash"]
    if not check_password_hash(password_hash, password) or account is None:
        return _error("Username or password is incorrect.", 401)
    with _db(write=True) as execute:
        if not execute(_locked("SELECT 1 FROM accounts WHERE user_id = ? AND password_hash = ?"),
                       (account["user_id"], password_hash)).fetchone():
            return _error("Username or password is incorrect.", 401)
        execute("DELETE FROM account_rate_limits WHERE bucket = ?", (bucket,))
        return _issue_session(execute, account["user_id"], username)


@accounts.post("/account/reset-password")
def reset_password():
    payload = _payload()
    username, new_password = _credentials(payload)
    recovery_code = payload.get("recovery_code")
    code = recovery_code.strip().lower().replace("-", "") if isinstance(recovery_code, str) else ""
    invalid = "Username or recovery code is incorrect."
    if not USERNAME_PATTERN.fullmatch(username) or not re.fullmatch(r"[a-f0-9]{32}", code):
        return _error(invalid, 401)
    if not MIN_PASSWORD_LENGTH <= len(new_password) <= MAX_PASSWORD_LENGTH:
        return _error(f"Use a password of {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters.", 400)
    bucket = f"reset:{username}"
    if not _allow_attempt("reset", 120, 60) or not _allow_attempt(bucket, 8, 900):
        return _error("Too many password reset attempts. Try again later.", 429)
    code_hash = sha256(code.encode()).hexdigest()
    with _db() as execute:
        account = execute("""
            SELECT a.user_id FROM accounts a JOIN account_recovery_codes r ON r.user_id = a.user_id
            WHERE a.username = ? AND r.code_hash = ?
        """, (username, code_hash)).fetchone()
    if account is None:
        return _error(invalid, 401)
    user_id = account["user_id"]
    password_hash = generate_password_hash(new_password)
    with _db(write=True) as execute:
        if not execute(_locked("SELECT 1 FROM accounts WHERE user_id = ?"), (user_id,)).fetchone():
            return _error(invalid, 401)
        consumed = execute("DELETE FROM account_recovery_codes WHERE user_id = ? AND code_hash = ?", (user_id, code_hash))
        if not consumed.rowcount:
            return _error(invalid, 401)
        execute("UPDATE accounts SET password_hash = ? WHERE user_id = ?", (password_hash, user_id))
        execute("DELETE FROM account_sessions WHERE user_id = ?", (user_id,))
        execute("DELETE FROM account_rate_limits WHERE bucket IN (?, ?)", (f"login:{username}", bucket))
    return jsonify(success=True, username=username)


@accounts.post("/account/recovery-code")
def replace_recovery_code():
    _, password = _credentials(_payload())
    if not password:
        return _error("Enter your current password.", 400)
    user_id = g.account["user_id"]
    if not _allow_attempt(f"recovery-code:{user_id}", 5, 900):
        return _error("Too many recovery code requests. Try again later.", 429)
    if not check_password_hash(g.account["password_hash"], password):
        return _error("Password is incorrect.", 403)
    with _db(write=True) as execute:
        if not _current_session_and_password(execute):
            return _error("Your session has expired. Sign in again.", 401)
        return jsonify(success=True, recovery_code=_replace_recovery_code(execute, user_id))


@accounts.get("/account")
def status():
    return jsonify(success=True, username=g.account["username"])


@accounts.post("/account/logout")
def logout():
    with _db(write=True) as execute:
        execute("DELETE FROM account_sessions WHERE token_hash = ?", (g.session_hash,))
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
    _, password = _credentials(_payload())
    if not password:
        return _error("Enter your current password to delete the account.", 400)
    if not _allow_attempt(f"delete:{g.account['user_id']}", 5, 900):
        return _error("Too many password attempts. Try again later.", 429)
    if not check_password_hash(g.account["password_hash"], password):
        return _error("Password is incorrect.", 403)
    with _db(write=True) as execute:
        if not _current_session_and_password(execute):
            return _error("Your session has expired. Sign in again.", 401)
        user_id = g.account["user_id"]
        execute("DELETE FROM workout_sessions WHERE user_id = ?", (user_id,))
        execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        execute("DELETE FROM account_rate_limits WHERE bucket IN (?, ?, ?, ?)",
                (f"login:{g.account['username']}", f"reset:{g.account['username']}",
                 f"delete:{user_id}", f"recovery-code:{user_id}"))
    return jsonify(success=True)
