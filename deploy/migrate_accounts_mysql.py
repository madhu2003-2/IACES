"""Copy a mounted FitPredict account database to an empty MySQL schema once."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3

from mysql.connector import Error

from iaces.database import _connect_mysql


SCHEMA_DIR = Path(__file__).resolve().parents[1] / "database"
MIGRATION = "sqlite-private-history-v1"
TABLES = (
    "users", "accounts", "account_sessions", "account_recovery_codes", "account_rate_limits",
    "fitness_profiles", "goal_profile_log", "workout_sessions", "progress_entries",
    "food_entries", "workout_plans", "strength_entries", "saved_meals", "logged_workouts", "body_fat_entries",
)
OPTIONAL_TABLES = {"account_recovery_codes"}


def _prepare_schema(cursor, schema):
    base = (SCHEMA_DIR / "schema.sql").read_text(encoding="utf-8")
    base = base.replace("CREATE DATABASE IF NOT EXISTS fitpredict_ai", f"CREATE DATABASE IF NOT EXISTS {schema}", 1)
    base = base.replace("USE fitpredict_ai;", f"USE {schema};", 1)
    accounts = (SCHEMA_DIR / "accounts_mysql.sql").read_text(encoding="utf-8")
    for statement in (base + "\n" + accounts).split(";"):
        if statement.strip():
            cursor.execute(statement)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS account_migrations (
            migration VARCHAR(64) PRIMARY KEY,
            completed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
    """)


def _copy_table(source, cursor, table):
    columns = [row[1] for row in source.execute(f"PRAGMA table_info({table})")]
    cursor.execute(f"SHOW COLUMNS FROM {table}")
    accepted = {row[0] for row in cursor.fetchall()}
    if any(not column.isidentifier() or column not in accepted for column in columns):
        raise ValueError(f"The MySQL schema cannot represent all columns in {table}.")
    column_names = ", ".join(f"`{column}`" for column in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    insert = f"INSERT INTO {table} ({column_names}) VALUES ({placeholders})"
    records = source.execute(f"SELECT {column_names} FROM {table}")
    count = 0
    while batch := records.fetchmany(256):
        cursor.executemany(insert, batch)
        count += len(batch)
    cursor.execute(f"SELECT COUNT(*) FROM {table}")
    if cursor.fetchone()[0] != count:
        raise RuntimeError(f"The migrated row count for {table} does not match SQLite.")
    return count


def migrate(source_path: Path, schema: str) -> None:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", schema):
        raise ValueError("The MySQL migration needs a schema name beginning with a letter.")
    with closing(_connect_mysql("information_schema")) as target, closing(target.cursor()) as cursor:
        lock_name = "fitpredict-migrate:" + sha256(schema.encode()).hexdigest()[:32]
        cursor.execute("SELECT GET_LOCK(%s, 30)", (lock_name,))
        if cursor.fetchone()[0] != 1:
            raise RuntimeError("Could not lock the FitPredict account migration.")
        _prepare_schema(cursor, schema)
        cursor.execute("SELECT 1 FROM account_migrations WHERE migration = %s", (MIGRATION,))
        if cursor.fetchone():
            return
        target.commit()

        source_path = source_path.resolve(strict=True)
        with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)) as source:
            source.execute("BEGIN")
            if (source.execute("PRAGMA quick_check").fetchall() != [("ok",)]
                    or source.execute("PRAGMA foreign_key_check").fetchone()):
                raise ValueError("The source SQLite database failed its integrity check.")
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if (set(TABLES) - OPTIONAL_TABLES - tables) or tables - set(TABLES) - {"sqlite_sequence"}:
                raise ValueError("The SQLite account database has an unexpected set of tables.")

            target.start_transaction()
            table = "account database"
            try:
                for table in TABLES:
                    cursor.execute(f"SELECT 1 FROM {table} LIMIT 1")
                    if cursor.fetchone():
                        raise RuntimeError(f"Migration requires an empty destination table: {table}.")
                counts = {}
                for table in TABLES:
                    if table in tables:
                        counts[table] = _copy_table(source, cursor, table)
                cursor.execute("INSERT INTO account_migrations (migration) VALUES (%s)", (MIGRATION,))
                target.commit()
            except Error as exc:
                target.rollback()
                raise RuntimeError(f"MySQL migration failed while copying {table} (error {exc.errno}).") from None
            except Exception:
                target.rollback()
                raise
    print(f"MySQL migration complete: {counts['accounts']} accounts, {sum(counts.values())} total rows.", flush=True)
