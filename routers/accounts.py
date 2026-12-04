import logging
import os
from urllib.parse import urlsplit

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse
from httpx import HTTPError
from joserfc.errors import JoseError
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.sessions import SessionMiddleware

from services.accounts import AccountStore, SESSION_LIFETIME


logger = logging.getLogger(__name__)
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
GOOGLE_DISCOVERY = "https://accounts.google.com/.well-known/openid-configuration"


def create_account_app(
    origin: str, client_id: str, client_secret: str, oauth_secret: str, store: AccountStore,
) -> FastAPI:
    account_app = FastAPI(openapi_url=None)
    secure = origin.startswith("https://")
    session_cookie = "__Host-sports_slate_session" if secure else "sports_slate_session"
    account_app.add_middleware(
        SessionMiddleware, secret_key=oauth_secret, session_cookie="sports_slate_oauth",
        max_age=600, path="/api/account", https_only=secure,
    )
    oauth = OAuth()
    google = oauth.register(
        name="google", client_id=client_id, client_secret=client_secret,
        server_metadata_url=GOOGLE_DISCOVERY,
        client_kwargs={"scope": "openid email", "code_challenge_method": "S256", "timeout": 5},
    )

    def back_to_scores(status: str = "") -> RedirectResponse:
        return RedirectResponse(origin + "/ui" + (f"?account={status}" if status else ""), 303, PRIVATE_HEADERS)

    @account_app.get("/login")
    async def login(request: Request):
        try:
            response = await google.authorize_redirect(request, origin + "/api/account/callback")
        except (HTTPError, OAuthError):
            return back_to_scores("unavailable")
        response.headers.update(PRIVATE_HEADERS)
        return response

    @account_app.get("/callback")
    async def callback(request: Request):
        try:
            token = await google.authorize_access_token(request)
        except (HTTPError, OAuthError, JoseError, ValueError):
            return back_to_scores("failed")
        finally:
            request.session.clear()
        identity = token.get("userinfo") or {}
        sub, email = identity.get("sub"), identity.get("email")
        if not sub or not email or identity.get("email_verified") is not True:
            return back_to_scores("failed")
        try:
            session = await run_in_threadpool(store.start_session, sub, email, request.cookies.get(session_cookie))
        except SQLAlchemyError as exc:
            logger.warning("Could not start account session (%s)", type(exc).__name__)
            return back_to_scores("unavailable")
        response = back_to_scores()
        response.set_cookie(session_cookie, session, max_age=SESSION_LIFETIME, httponly=True, secure=secure)
        return response

    @account_app.get("/session")
    def session(request: Request):
        token = request.cookies.get(session_cookie)
        try:
            account = store.current_account(token) if token else None
        except SQLAlchemyError as exc:
            logger.warning("Could not load account session (%s)", type(exc).__name__)
            raise HTTPException(503, "Accounts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({"user": {"email": account["email"]} if account else None}, headers=PRIVATE_HEADERS)

    @account_app.post("/logout")
    def logout(request: Request):
        if request.headers.get("origin") != origin:
            raise HTTPException(403, "Invalid origin", headers=PRIVATE_HEADERS)
        try:
            if token := request.cookies.get(session_cookie):
                store.end_session(token)
        except SQLAlchemyError as exc:
            logger.warning("Could not revoke account session (%s)", type(exc).__name__)
            raise HTTPException(503, "Accounts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        response = JSONResponse({"user": None}, headers=PRIVATE_HEADERS)
        response.delete_cookie(session_cookie, secure=secure, httponly=True)
        return response

    return account_app


def configure_accounts(app: FastAPI) -> bool:
    origin = os.getenv("SPORTS_SLATE_ORIGIN", "").strip().rstrip("/")
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    oauth_secret = os.getenv("ACCOUNT_OAUTH_SECRET", "").strip()
    database = os.getenv("ACCOUNT_DATABASE_URL", "").strip()
    if not (origin and client_id and client_secret and len(oauth_secret) >= 32):
        return False
    try:
        url = urlsplit(origin)
        local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            (not local and url.scheme != "https") or not url.hostname
            or url.username is not None or url.password is not None
            or url.path or url.query or url.fragment
        ):
            return False
        if not database and local:
            database = "sqlite:///sports_slate_accounts.sqlite3"
        if not (database.startswith(("postgresql://", "postgres://")) or (local and database.startswith("sqlite:///"))):
            return False
        store = AccountStore(database)
    except (SQLAlchemyError, ValueError, ImportError) as exc:
        logger.warning("Invalid account configuration (%s)", type(exc).__name__)
        return False
    app.mount("/api/account", create_account_app(origin, client_id, client_secret, oauth_secret, store))
    return True
