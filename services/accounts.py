import hashlib
import secrets
import time
from threading import Lock

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


SESSION_LIFETIME = 30 * 24 * 60 * 60
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS sports_slate_accounts (
        google_sub TEXT PRIMARY KEY,
        email TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_sessions (
        token_hash TEXT PRIMARY KEY,
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        expires_at BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_favorites (
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        sport TEXT NOT NULL,
        team_id TEXT NOT NULL,
        label TEXT NOT NULL,
        PRIMARY KEY (google_sub, sport, team_id)
    )""",
)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AccountStore:
    def __init__(self, database_url: str):
        postgres = database_url.startswith(("postgresql://", "postgres://"))
        url = make_url(database_url)
        if postgres:
            query = {"sslmode": "require", **url.query}
            url = url.set(drivername="postgresql+psycopg", query=query)
        self.engine = create_engine(
            url,
            poolclass=NullPool,
            connect_args={"connect_timeout": 5} if postgres else {},
            hide_parameters=True,
        )
        self._schema_ready = False
        self._schema_lock = Lock()

    def _ensure_schema(self):
        with self._schema_lock:
            if self._schema_ready:
                return
            with self.engine.begin() as conn:
                if self.engine.dialect.name == "postgresql":
                    conn.execute(text("SELECT pg_advisory_xact_lock(23571260)"))
                for statement in SCHEMA:
                    conn.execute(text(statement))
            self._schema_ready = True

    def start_session(self, google_sub: str, email: str, previous_token: str | None) -> str:
        self._ensure_schema()
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO sports_slate_accounts (google_sub, email) VALUES (:sub, :email)
                ON CONFLICT (google_sub) DO UPDATE SET email = excluded.email
            """), {"sub": google_sub, "email": email})
            conn.execute(text("DELETE FROM sports_slate_sessions WHERE expires_at <= :now"), {"now": now})
            if previous_token:
                conn.execute(text("DELETE FROM sports_slate_sessions WHERE token_hash = :token"), {
                    "token": token_hash(previous_token),
                })
            conn.execute(text("""
                INSERT INTO sports_slate_sessions (token_hash, google_sub, expires_at)
                VALUES (:token, :sub, :expires)
            """), {"token": token_hash(token), "sub": google_sub, "expires": now + SESSION_LIFETIME})
        return token

    def current_account(self, token: str) -> dict | None:
        self._ensure_schema()
        with self.engine.connect() as conn:
            account = conn.execute(text("""
                SELECT accounts.google_sub, accounts.email
                FROM sports_slate_sessions AS sessions
                JOIN sports_slate_accounts AS accounts ON accounts.google_sub = sessions.google_sub
                WHERE sessions.token_hash = :token AND sessions.expires_at > :now
            """), {"token": token_hash(token), "now": int(time.time())}).mappings().one_or_none()
        return dict(account) if account is not None else None

    def end_session(self, token: str):
        self._ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM sports_slate_sessions WHERE token_hash = :token"), {
                "token": token_hash(token),
            })

    def list_favorites(self, google_sub: str) -> list[dict]:
        self._ensure_schema()
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT sport, team_id, label FROM sports_slate_favorites
                WHERE google_sub = :sub
                ORDER BY sport, label, team_id
            """), {"sub": google_sub}).mappings()
            return [dict(row) for row in rows]

    def set_favorite(self, google_sub: str, sport: str, team_id: str, label: str, saved: bool):
        self._ensure_schema()
        fields = {"sub": google_sub, "sport": sport, "team_id": team_id, "label": label}
        with self.engine.begin() as conn:
            if saved:
                conn.execute(text("""
                    INSERT INTO sports_slate_favorites (google_sub, sport, team_id, label)
                    VALUES (:sub, :sport, :team_id, :label)
                    ON CONFLICT (google_sub, sport, team_id) DO UPDATE SET label = excluded.label
                """), fields)
            else:
                conn.execute(text("""
                    DELETE FROM sports_slate_favorites
                    WHERE google_sub = :sub AND sport = :sport AND team_id = :team_id
                """), fields)
