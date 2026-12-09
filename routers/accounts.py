import logging
import os
import secrets
from datetime import date as Date
from typing import Literal
from urllib.parse import urlencode, urlsplit

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse
from httpx import HTTPError
from joserfc.errors import JoseError
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.sessions import SessionMiddleware

from services.accounts import AccountStore, SESSION_LIFETIME, token_hash
from services.slate import SPORTS, Sport


logger = logging.getLogger(__name__)
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
GOOGLE_DISCOVERY = "https://accounts.google.com/.well-known/openid-configuration"
IOS_CALLBACK = "com.getsportsslate.ios://auth"
IOS_TOKEN_PATTERN = r"^[A-Za-z0-9_-]{43}$"


class IOSCodeExchange(BaseModel):
    code: str = Field(pattern=IOS_TOKEN_PATTERN)
    verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$")


class FavoriteChange(BaseModel):
    sport: Sport
    team_id: str = Field(default="", pattern=r"^(?:[0-9]{1,20})?$")
    event_id: str | None = Field(default=None, pattern=r"^[0-9]{1,20}$")
    date: Date | None = None
    label: str = Field(default="", max_length=120)
    saved: bool


class PreferenceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visible_sports: list[Sport] | None = Field(default=None, min_length=1, max_length=len(SPORTS))
    live_major_only: StrictBool | None = None
    game_card_view: Literal["compact", "expanded"] | None = None
    cbb_min_thrill: Literal[0, 40, 50, 60, 70, 80] | None = None
    cbb_conference: str | None = Field(default=None, pattern=r"^(?:hi|mid|conf:[0-9]{1,20})?$")
    cfb_conference: Literal["", "p4", "nonp4", "p4:acc", "p4:big12", "p4:bigten", "p4:sec"] | None = None
    cfb_division: Literal["fbs", "all"] | None = None

    @field_validator("visible_sports")
    @classmethod
    def unique_sports(cls, value: list[Sport] | None) -> list[Sport] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Choose each sport at most once")
        return value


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

    def back_to_ios(state: str, **result: str) -> RedirectResponse:
        query = urlencode({"state": state, **result})
        return RedirectResponse(f"{IOS_CALLBACK}?{query}", 303, PRIVATE_HEADERS)

    def set_session_cookie(response: Response, session: str) -> Response:
        response.set_cookie(session_cookie, session, max_age=SESSION_LIFETIME, httponly=True, secure=secure)
        return response

    def check_origin(request: Request):
        if request.headers.get("origin") != origin:
            raise HTTPException(403, "Invalid origin", headers=PRIVATE_HEADERS)

    def read_account(request: Request):
        token = request.cookies.get(session_cookie)
        try:
            return store.current_account(token) if token else None
        except SQLAlchemyError as exc:
            logger.warning("Could not load account session (%s)", type(exc).__name__)
            raise HTTPException(503, "Accounts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc

    def require_account(request: Request):
        account = read_account(request)
        if account is None:
            raise HTTPException(401, "Sign in to manage your account", headers=PRIVATE_HEADERS)
        return account["google_sub"]

    def require_matching_account(request: Request):
        google_sub = require_account(request)
        expected = request.headers.get("x-sportsslate-account")
        if expected is not None and expected != token_hash(google_sub):
            raise HTTPException(409, "The signed-in account changed", headers=PRIVATE_HEADERS)
        return google_sub

    @account_app.get("/login")
    async def login(request: Request):
        try:
            response = await google.authorize_redirect(request, origin + "/api/account/callback")
        except (HTTPError, OAuthError):
            return back_to_scores("unavailable")
        response.headers.update(PRIVATE_HEADERS)
        return response

    @account_app.get("/ios/login")
    async def ios_login(
        request: Request, state: str = Query(pattern=IOS_TOKEN_PATTERN),
        challenge: str = Query(pattern=IOS_TOKEN_PATTERN),
    ):
        oauth_state = secrets.token_urlsafe(32)
        try:
            response = await google.authorize_redirect(
                request, origin + "/api/account/callback", state=oauth_state,
            )
        except (HTTPError, OAuthError):
            return back_to_ios(state, error="unavailable")
        request.session["ios_sign_in"] = {"oauth_state": oauth_state, "state": state, "challenge": challenge}
        response.headers.update(PRIVATE_HEADERS)
        return response

    @account_app.get("/callback")
    async def callback(request: Request):
        ios = request.session.get("ios_sign_in")
        if ios and request.query_params.get("state") != ios["oauth_state"]:
            ios = None

        def failure(status: str) -> RedirectResponse:
            return back_to_ios(ios["state"], error=status) if ios else back_to_scores(status)

        try:
            token = await google.authorize_access_token(request)
        except (HTTPError, OAuthError, JoseError, ValueError):
            return failure("failed")
        finally:
            request.session.clear()
        identity = token.get("userinfo") or {}
        sub, email = identity.get("sub"), identity.get("email")
        if not sub or not email or identity.get("email_verified") is not True:
            return failure("failed")
        try:
            if ios:
                code = await run_in_threadpool(store.create_ios_code, sub, email, ios["challenge"])
                return back_to_ios(ios["state"], code=code)
            session = await run_in_threadpool(store.start_session, sub, email, request.cookies.get(session_cookie))
        except SQLAlchemyError as exc:
            logger.warning("Could not start account session (%s)", type(exc).__name__)
            return failure("unavailable")
        return set_session_cookie(back_to_scores(), session)

    @account_app.post("/ios/exchange")
    def ios_exchange(request: Request, exchange: IOSCodeExchange):
        check_origin(request)
        try:
            session = store.redeem_ios_code(exchange.code, exchange.verifier, request.cookies.get(session_cookie))
        except SQLAlchemyError as exc:
            logger.warning("Could not exchange iOS sign-in code (%s)", type(exc).__name__)
            raise HTTPException(503, "Accounts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        if session is None:
            raise HTTPException(401, "Sign in again to continue", headers=PRIVATE_HEADERS)
        return set_session_cookie(Response(status_code=204, headers=PRIVATE_HEADERS), session)

    @account_app.get("/session")
    def session(request: Request):
        account = read_account(request)
        user = {"email": account["email"], "id": token_hash(account["google_sub"])} if account else None
        return JSONResponse({"user": user}, headers=PRIVATE_HEADERS)

    @account_app.get("/preferences")
    def preferences(request: Request):
        google_sub = require_matching_account(request)
        try:
            saved = store.get_preferences(google_sub)
        except SQLAlchemyError as exc:
            logger.warning("Could not load preferences (%s)", type(exc).__name__)
            raise HTTPException(503, "Preferences are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({"preferences": saved}, headers=PRIVATE_HEADERS)

    @account_app.patch("/preferences")
    def change_preferences(request: Request, change: PreferenceChange, initialize: bool = False):
        check_origin(request)
        google_sub = require_matching_account(request)
        try:
            saved = store.set_preferences(google_sub, change.model_dump(exclude_none=True), initialize=initialize)
        except SQLAlchemyError as exc:
            logger.warning("Could not save preferences (%s)", type(exc).__name__)
            raise HTTPException(503, "Could not save your preferences", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({"preferences": saved}, headers=PRIVATE_HEADERS)

    @account_app.get("/favorites")
    def favorites(request: Request):
        google_sub = require_matching_account(request)
        try:
            items = store.list_favorites(google_sub)
        except SQLAlchemyError as exc:
            logger.warning("Could not load favorites (%s)", type(exc).__name__)
            raise HTTPException(503, "Favorites are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({"favorites": items}, headers=PRIVATE_HEADERS)

    @account_app.put("/favorites")
    def change_favorite(request: Request, change: FavoriteChange):
        check_origin(request)
        google_sub = require_matching_account(request)
        label = change.label.strip() if change.team_id or change.event_id else ""
        if change.event_id:
            if change.team_id or not change.date or change.sport == "pga" or (change.saved and not label):
                raise HTTPException(422, "A supported game and date are required", headers=PRIVATE_HEADERS)
            game_date = change.date.isoformat()
            try:
                store.set_favorite_game(google_sub, change.sport, change.event_id, game_date, label, change.saved)
            except SQLAlchemyError as exc:
                logger.warning("Could not save game favorite (%s)", type(exc).__name__)
                raise HTTPException(503, "Could not save your favorite", headers=PRIVATE_HEADERS) from exc
            return JSONResponse({"sport": change.sport, "event_id": change.event_id, "date": game_date,
                                 "label": label, "saved": change.saved}, headers=PRIVATE_HEADERS)
        if change.saved and change.team_id and (not label or change.sport == "pga"):
            raise HTTPException(422, "A supported team name is required", headers=PRIVATE_HEADERS)
        try:
            store.set_favorite(google_sub, change.sport, change.team_id, label, change.saved)
        except SQLAlchemyError as exc:
            logger.warning("Could not save favorite (%s)", type(exc).__name__)
            raise HTTPException(503, "Could not save your favorite", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({"sport": change.sport, "team_id": change.team_id, "label": label,
                             "saved": change.saved}, headers=PRIVATE_HEADERS)

    @account_app.post("/logout")
    def logout(request: Request):
        check_origin(request)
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
