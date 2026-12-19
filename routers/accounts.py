import asyncio
import logging
import os
import secrets
import time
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

from services.accounts import APPLE_PREFIX, AccountStore, SESSION_LIFETIME, sign_in_provider, token_hash
from services.apple_push import ApplePush
from services.apple_sign_in import AppleSignIn, AppleSignInError
from services.game_alerts import GameAlertWatcher
from services.slate import SPORTS, Sport


logger = logging.getLogger(__name__)
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
GOOGLE_DISCOVERY = "https://accounts.google.com/.well-known/openid-configuration"
IOS_CALLBACK = "com.getsportsslate.ios://auth"
IOS_TOKEN_PATTERN = r"^[A-Za-z0-9_-]{43}$"


class IOSCodeExchange(BaseModel):
    code: str = Field(pattern=IOS_TOKEN_PATTERN)
    verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$")


class AppleNativeSignIn(BaseModel):
    identity_token: str = Field(max_length=8192, pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
    authorization_code: str = Field(max_length=1024, pattern=r"^[A-Za-z0-9._-]+$")
    nonce: str = Field(pattern=IOS_TOKEN_PATTERN)


class AlertSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: StrictBool
    close: StrictBool
    final: StrictBool


class PushDevice(BaseModel):
    token: str = Field(pattern=r"^[0-9a-f]{64,200}$")
    environment: Literal["production", "development"] = "production"


class LogoutRequest(BaseModel):
    device_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64,200}$")


class FavoriteChange(BaseModel):
    sport: Sport
    team_id: str = Field(default="", pattern=r"^(?:[0-9]{1,20})?$")
    event_id: str | None = Field(default=None, pattern=r"^[0-9]{1,20}$")
    date: Date | None = None
    label: str = Field(default="", max_length=120)
    saved: bool


class PreferenceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    league_selection_mode: Literal["manual", "automatic"] | None = None
    automatic_leagues: list[Sport] | None = Field(default=None, min_length=1, max_length=len(SPORTS))
    visible_sports: list[Sport] | None = Field(default=None, min_length=1, max_length=len(SPORTS))
    live_major_only: StrictBool | None = None
    game_card_view: Literal["compact", "expanded"] | None = None
    cbb_min_thrill: Literal[0, 40, 50, 60, 70, 80] | None = None
    cbb_conference: str | None = Field(default=None, pattern=r"^(?:top25|hi|mid|conf:[0-9]{1,20})?$")
    cfb_conference: Literal["", "p4", "nonp4", "p4:acc", "p4:big12", "p4:bigten", "p4:sec"] | None = None
    cfb_division: Literal["fbs", "all"] | None = None

    @field_validator("visible_sports", "automatic_leagues")
    @classmethod
    def unique_sports(cls, value: list[Sport] | None) -> list[Sport] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Choose each sport at most once")
        return value


def create_account_app(
    origin: str, client_id: str, client_secret: str, oauth_secret: str, store: AccountStore,
    apple: AppleSignIn | None = None, push: ApplePush | None = None,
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

    @account_app.post("/apple/native")
    async def apple_native(request: Request, sign_in: AppleNativeSignIn):
        """The iPhone app's native Sign in with Apple, posted from inside its web view."""
        check_origin(request)
        if apple is None:
            raise HTTPException(404, "Sign in with Apple is not available", headers=PRIVATE_HEADERS)
        try:
            identity = await apple.verify(sign_in.identity_token, sign_in.nonce)
        except AppleSignInError as exc:
            logger.warning("Rejected Apple identity token (%s)", exc)
            raise HTTPException(401, "Sign in again to continue", headers=PRIVATE_HEADERS) from exc
        refresh_token = await apple.refresh_token(sign_in.authorization_code)
        account_id = APPLE_PREFIX + identity["sub"]
        try:
            session = await run_in_threadpool(
                store.start_session, account_id, identity["email"], request.cookies.get(session_cookie),
            )
            if refresh_token:
                await run_in_threadpool(store.save_apple_token, account_id, refresh_token)
        except SQLAlchemyError as exc:
            logger.warning("Could not start Apple account session (%s)", type(exc).__name__)
            raise HTTPException(503, "Accounts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        return set_session_cookie(Response(status_code=204, headers=PRIVATE_HEADERS), session)

    @account_app.get("/session")
    def session(request: Request):
        account = read_account(request)
        user = {
            "email": account["email"], "id": token_hash(account["google_sub"]),
            "provider": sign_in_provider(account["google_sub"]),
            "providers": account["providers"],
        } if account else None
        return JSONResponse({"user": user}, headers=PRIVATE_HEADERS)

    @account_app.post("/delete")
    async def delete_account(request: Request):
        """Permanently delete the signed-in account, its sessions, favorites and preferences."""
        check_origin(request)
        account_id = require_matching_account(request)
        try:
            apple_token = await run_in_threadpool(store.delete_account, account_id)
        except SQLAlchemyError as exc:
            logger.warning("Could not delete account (%s)", type(exc).__name__)
            raise HTTPException(503, "Could not delete your account", headers=PRIVATE_HEADERS) from exc
        if apple_token and apple is not None:
            await apple.revoke(apple_token)
        response = JSONResponse({"user": None}, headers=PRIVATE_HEADERS)
        response.delete_cookie(session_cookie, secure=secure, httponly=True)
        return response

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

    @account_app.get("/alerts")
    def alert_settings(request: Request):
        google_sub = require_matching_account(request)
        try:
            settings = store.get_alert_settings(google_sub)
        except SQLAlchemyError as exc:
            logger.warning("Could not load alert settings (%s)", type(exc).__name__)
            raise HTTPException(503, "Alerts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({**settings, "available": push is not None}, headers=PRIVATE_HEADERS)

    @account_app.put("/alerts")
    def change_alert_settings(request: Request, change: AlertSettings):
        check_origin(request)
        google_sub = require_matching_account(request)
        try:
            settings = store.set_alert_settings(google_sub, change.model_dump())
        except SQLAlchemyError as exc:
            logger.warning("Could not save alert settings (%s)", type(exc).__name__)
            raise HTTPException(503, "Could not save your alerts", headers=PRIVATE_HEADERS) from exc
        return JSONResponse({**settings, "available": push is not None}, headers=PRIVATE_HEADERS)

    test_alerts_sent: dict[str, float] = {}

    @account_app.post("/alerts/test")
    async def send_test_alert(request: Request):
        """Send a test notification to the signed-in account's iPhones."""
        check_origin(request)
        google_sub = require_matching_account(request)
        if push is None:
            raise HTTPException(404, "Alerts are not available", headers=PRIVATE_HEADERS)
        now = time.monotonic()
        if now - test_alerts_sent.get(google_sub, -60) < 30:
            raise HTTPException(429, "Wait a moment before sending another test", headers=PRIVATE_HEADERS)
        test_alerts_sent[google_sub] = now
        try:
            devices = await run_in_threadpool(store.list_devices, google_sub)
        except SQLAlchemyError as exc:
            logger.warning("Could not load push devices (%s)", type(exc).__name__)
            raise HTTPException(503, "Alerts are temporarily unavailable", headers=PRIVATE_HEADERS) from exc
        payload = {"aps": {"alert": {"title": "SportsSlate test alert",
                                     "body": "Game alerts are working on this iPhone."}, "sound": "default"}}
        sent = 0
        for device_token, environment in devices:
            result = await push.send(device_token, environment, payload)
            if result == "sent":
                sent += 1
            elif result == "gone":
                await run_in_threadpool(store.remove_device, device_token)
        return JSONResponse({"devices": len(devices), "sent": sent}, headers=PRIVATE_HEADERS)

    @account_app.post("/push/devices")
    def register_push_device(request: Request, device: PushDevice):
        """The iPhone app registers its notification token for the signed-in account."""
        check_origin(request)
        google_sub = require_account(request)
        try:
            store.register_device(google_sub, device.token, device.environment)
        except SQLAlchemyError as exc:
            logger.warning("Could not save push device (%s)", type(exc).__name__)
            raise HTTPException(503, "Could not turn on alerts", headers=PRIVATE_HEADERS) from exc
        return Response(status_code=204, headers=PRIVATE_HEADERS)

    @account_app.post("/logout")
    def logout(request: Request, body: LogoutRequest | None = None):
        check_origin(request)
        try:
            if token := request.cookies.get(session_cookie):
                if body and body.device_token and (account := store.current_account(token)):
                    # Stop this iPhone's alerts for the account it is signing out of.
                    store.remove_device(body.device_token, account["google_sub"])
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
    apple = None
    apple_settings = [os.getenv(name, "").strip() for name in (
        "APPLE_BUNDLE_ID", "APPLE_TEAM_ID", "APPLE_KEY_ID", "APPLE_PRIVATE_KEY",
    )]
    if all(apple_settings):
        bundle_id, team_id, key_id, private_key = apple_settings
        try:
            # Hosting dashboards often store the .p8 key on one line with literal \n.
            apple = AppleSignIn(bundle_id, team_id, key_id, private_key.replace("\\n", "\n"))
        except (JoseError, ValueError) as exc:
            logger.warning("Invalid Sign in with Apple configuration (%s)", type(exc).__name__)
    push = None
    push_settings = [os.getenv(name, "").strip() for name in (
        "APPLE_BUNDLE_ID", "APPLE_TEAM_ID", "APNS_KEY_ID", "APNS_PRIVATE_KEY",
    )]
    if all(push_settings):
        bundle_id, team_id, key_id, private_key = push_settings
        try:
            push = ApplePush(team_id, key_id, private_key.replace("\\n", "\n"), bundle_id)
        except (JoseError, ValueError) as exc:
            logger.warning("Invalid push notification configuration (%s)", type(exc).__name__)
    app.mount("/api/account", create_account_app(origin, client_id, client_secret, oauth_secret, store, apple, push))
    if push is not None and os.getenv("GAME_ALERTS", "on").strip().lower() != "off":
        watcher = GameAlertWatcher(store, push)
        tasks = []

        async def start_game_alerts():
            tasks.append(asyncio.create_task(watcher.run_forever()))

        async def stop_game_alerts():
            for task in tasks:
                task.cancel()
            await push.close()

        app.add_event_handler("startup", start_game_alerts)
        app.add_event_handler("shutdown", stop_game_alerts)
    return True
