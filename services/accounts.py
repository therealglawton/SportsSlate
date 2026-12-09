import base64
import hashlib
import json
import secrets
import time
from threading import Lock

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


SESSION_LIFETIME = 30 * 24 * 60 * 60
IOS_CODE_LIFETIME = 120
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
    """CREATE TABLE IF NOT EXISTS sports_slate_ios_codes (
        code_hash TEXT PRIMARY KEY,
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        challenge TEXT NOT NULL,
        expires_at BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_favorites (
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        sport TEXT NOT NULL,
        team_id TEXT NOT NULL,
        label TEXT NOT NULL,
        PRIMARY KEY (google_sub, sport, team_id)
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_preferences (
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        name TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (google_sub, name)
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_apple_tokens (
        google_sub TEXT PRIMARY KEY REFERENCES sports_slate_accounts (google_sub),
        refresh_token TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sports_slate_favorite_games (
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub),
        sport TEXT NOT NULL,
        event_id TEXT NOT NULL,
        game_date TEXT NOT NULL,
        label TEXT NOT NULL,
        PRIMARY KEY (google_sub, sport, event_id)
    )""",
    # A sign-in identity (Google sub or "apple:" sub) linked to an account created by another
    # provider, because both shared the same verified email.
    """CREATE TABLE IF NOT EXISTS sports_slate_identities (
        identity TEXT PRIMARY KEY,
        google_sub TEXT NOT NULL REFERENCES sports_slate_accounts (google_sub)
    )""",
)


# Accounts are keyed by the sign-in provider's subject. The column is named for Google, which
# came first; Apple accounts are stored with this prefix so the two can never collide.
APPLE_PREFIX = "apple:"
APPLE_EMAIL_FALLBACK = "Apple ID"
ACCOUNT_TABLES = (
    "sports_slate_sessions", "sports_slate_ios_codes", "sports_slate_favorites",
    "sports_slate_preferences", "sports_slate_favorite_games", "sports_slate_apple_tokens",
    "sports_slate_identities",
)


def sign_in_provider(account_id: str) -> str:
    return "apple" if account_id.startswith(APPLE_PREFIX) else "google"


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

    def start_session(self, identity: str, email: str | None, previous_token: str | None) -> str:
        self._ensure_schema()
        with self.engine.begin() as conn:
            account_id = self._save_account(conn, identity, email)
            return self._insert_session(conn, account_id, previous_token)

    def create_ios_code(self, google_sub: str, email: str, challenge: str) -> str:
        self._ensure_schema()
        code = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.engine.begin() as conn:
            account_id = self._save_account(conn, google_sub, email)
            conn.execute(text("DELETE FROM sports_slate_ios_codes WHERE expires_at <= :now"), {"now": now})
            conn.execute(text("""
                INSERT INTO sports_slate_ios_codes (code_hash, google_sub, challenge, expires_at)
                VALUES (:code, :sub, :challenge, :expires)
            """), {"code": token_hash(code), "sub": account_id,
                   "challenge": challenge, "expires": now + IOS_CODE_LIFETIME})
        return code

    def redeem_ios_code(self, code: str, verifier: str, previous_token: str | None) -> str | None:
        self._ensure_schema()
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        with self.engine.begin() as conn:
            google_sub = conn.execute(text("""
                DELETE FROM sports_slate_ios_codes
                WHERE code_hash = :code AND challenge = :challenge AND expires_at > :now
                RETURNING google_sub
            """), {"code": token_hash(code), "challenge": challenge, "now": int(time.time())}).scalar_one_or_none()
            if google_sub is None:
                return None
            return self._insert_session(conn, google_sub, previous_token)

    @staticmethod
    def _linked_account(conn, identity: str) -> str | None:
        return conn.execute(text("""
            SELECT google_sub FROM sports_slate_identities WHERE identity = :identity
        """), {"identity": identity}).scalar_one_or_none()

    @classmethod
    def _save_account(cls, conn, identity: str, email: str | None) -> str:
        """Find or create the account for a sign-in identity and return its id.

        A new identity whose verified email matches an existing account (say, Sign in with Apple
        after Google with the same address) is linked to that account instead of starting a new one.
        Callers pass an email only when the provider verified it."""
        linked = cls._linked_account(conn, identity)
        if linked is not None:
            return linked
        exists = conn.execute(text("SELECT 1 FROM sports_slate_accounts WHERE google_sub = :sub"),
                              {"sub": identity}).first() is not None
        if not exists and email and "@" in email:
            match = conn.execute(text("""
                SELECT google_sub FROM sports_slate_accounts
                WHERE lower(email) = lower(:email) ORDER BY google_sub LIMIT 1
            """), {"email": email}).scalar_one_or_none()
            if match is not None:
                conn.execute(text("""
                    INSERT INTO sports_slate_identities (identity, google_sub) VALUES (:identity, :sub)
                """), {"identity": identity, "sub": match})
                return match
        # Apple shares the email only on the first sign-in, so keep the saved one when it's absent.
        update = "DO UPDATE SET email = excluded.email" if email else "DO NOTHING"
        conn.execute(text(f"""
            INSERT INTO sports_slate_accounts (google_sub, email) VALUES (:sub, :email)
            ON CONFLICT (google_sub) {update}
        """), {"sub": identity, "email": email or APPLE_EMAIL_FALLBACK})
        return identity

    def save_apple_token(self, identity: str, refresh_token: str):
        self._ensure_schema()
        with self.engine.begin() as conn:
            account_id = self._linked_account(conn, identity) or identity
            conn.execute(text("""
                INSERT INTO sports_slate_apple_tokens (google_sub, refresh_token) VALUES (:sub, :token)
                ON CONFLICT (google_sub) DO UPDATE SET refresh_token = excluded.refresh_token
            """), {"sub": account_id, "token": refresh_token})

    def delete_account(self, account_id: str) -> str | None:
        """Delete the account and everything saved with it. Returns its Apple refresh token, if any,
        so the caller can revoke it with Apple."""
        self._ensure_schema()
        with self.engine.begin() as conn:
            apple_token = conn.execute(text("""
                SELECT refresh_token FROM sports_slate_apple_tokens WHERE google_sub = :sub
            """), {"sub": account_id}).scalar_one_or_none()
            for table in ACCOUNT_TABLES:
                conn.execute(text(f"DELETE FROM {table} WHERE google_sub = :sub"), {"sub": account_id})
            conn.execute(text("DELETE FROM sports_slate_accounts WHERE google_sub = :sub"), {"sub": account_id})
        return apple_token

    @staticmethod
    def _insert_session(conn, google_sub: str, previous_token: str | None) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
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
            if account is None:
                return None
            linked = conn.execute(text("""
                SELECT identity FROM sports_slate_identities WHERE google_sub = :sub
            """), {"sub": account["google_sub"]}).scalars().all()
        providers = {sign_in_provider(account["google_sub"]), *map(sign_in_provider, linked)}
        return {**account, "providers": sorted(providers)}

    def end_session(self, token: str):
        self._ensure_schema()
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM sports_slate_sessions WHERE token_hash = :token"), {
                "token": token_hash(token),
            })

    def get_preferences(self, google_sub: str) -> dict:
        self._ensure_schema()
        with self.engine.connect() as conn:
            return self._read_preferences(conn, google_sub)

    def set_preferences(self, google_sub: str, changes: dict, *, initialize: bool = False) -> dict:
        self._ensure_schema()
        with self.engine.begin() as conn:
            if changes:
                conflict = "DO NOTHING" if initialize else "DO UPDATE SET value = excluded.value"
                conn.execute(text(f"""
                    INSERT INTO sports_slate_preferences (google_sub, name, value)
                    VALUES (:sub, :name, :value)
                    ON CONFLICT (google_sub, name) {conflict}
                """), [
                    {"sub": google_sub, "name": name, "value": json.dumps(changes[name])}
                    for name in sorted(changes)
                ])
            return self._read_preferences(conn, google_sub)

    @staticmethod
    def _read_preferences(conn, google_sub: str) -> dict:
        rows = conn.execute(text("""
            SELECT name, value FROM sports_slate_preferences WHERE google_sub = :sub
        """), {"sub": google_sub})
        return {name: json.loads(value) for name, value in rows}

    def list_favorites(self, google_sub: str) -> list[dict]:
        self._ensure_schema()
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT sport, team_id, label FROM sports_slate_favorites
                WHERE google_sub = :sub
                ORDER BY sport, label, team_id
            """), {"sub": google_sub}).mappings()
            favorites = [dict(row) for row in rows]
            games = conn.execute(text("""
                SELECT sport, event_id, game_date AS date, label FROM sports_slate_favorite_games
                WHERE google_sub = :sub ORDER BY game_date DESC, sport, event_id
            """), {"sub": google_sub}).mappings()
            return favorites + [dict(row) for row in games]

    def set_favorite_game(self, google_sub: str, sport: str, event_id: str, date: str, label: str, saved: bool):
        self._ensure_schema()
        fields = {"sub": google_sub, "sport": sport, "event_id": event_id, "date": date, "label": label}
        with self.engine.begin() as conn:
            if saved:
                conn.execute(text("""
                    INSERT INTO sports_slate_favorite_games (google_sub, sport, event_id, game_date, label)
                    VALUES (:sub, :sport, :event_id, :date, :label)
                    ON CONFLICT (google_sub, sport, event_id)
                    DO UPDATE SET game_date = excluded.game_date, label = excluded.label
                """), fields)
            else:
                conn.execute(text("""
                    DELETE FROM sports_slate_favorite_games
                    WHERE google_sub = :sub AND sport = :sport AND event_id = :event_id
                """), fields)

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
