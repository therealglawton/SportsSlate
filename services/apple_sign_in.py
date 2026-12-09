"""Sign in with Apple for the SportsSlate iPhone app.

The app signs in natively with AuthenticationServices and posts Apple's identity token and
authorization code here. The identity token proves who signed in; the authorization code is
exchanged for a refresh token so the account can be revoked with Apple when it is deleted,
as App Store Review Guideline 5.1.1(v) requires for Sign in with Apple accounts.
"""

import hashlib
import logging
import time

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import ECKey, KeySet


logger = logging.getLogger(__name__)
APPLE_ISSUER = "https://appleid.apple.com"
APPLE_KEYS_URL = APPLE_ISSUER + "/auth/keys"
APPLE_TOKEN_URL = APPLE_ISSUER + "/auth/token"
APPLE_REVOKE_URL = APPLE_ISSUER + "/auth/revoke"
KEYS_MAX_AGE = 60 * 60
CLIENT_SECRET_LIFETIME = 5 * 60


class AppleSignInError(Exception):
    """Apple's token was missing, invalid, or could not be checked."""


class AppleSignIn:
    def __init__(self, bundle_id: str, team_id: str, key_id: str, private_key: str, timeout: float = 5):
        self.bundle_id = bundle_id
        self.team_id = team_id
        self.key_id = key_id
        self._private_key = ECKey.import_key(private_key)
        self._timeout = timeout
        self._keys: KeySet | None = None
        self._keys_loaded_at = 0.0

    async def _apple_keys(self, refresh: bool = False) -> KeySet:
        if refresh or self._keys is None or time.time() - self._keys_loaded_at > KEYS_MAX_AGE:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(APPLE_KEYS_URL)
                response.raise_for_status()
            self._keys = KeySet.import_key_set(response.json())
            self._keys_loaded_at = time.time()
        return self._keys

    async def verify(self, identity_token: str, raw_nonce: str) -> dict:
        """Check Apple's signature and claims; return the account's sub and email."""
        try:
            try:
                token = jwt.decode(identity_token, await self._apple_keys(), algorithms=["RS256"])
            except (JoseError, ValueError):
                # Apple rotates its signing keys; retry once with a fresh set before failing.
                token = jwt.decode(identity_token, await self._apple_keys(refresh=True), algorithms=["RS256"])
            jwt.JWTClaimsRegistry(
                leeway=60,
                iss={"essential": True, "value": APPLE_ISSUER},
                aud={"essential": True, "value": self.bundle_id},
                sub={"essential": True},
                exp={"essential": True},
                nonce={"essential": True, "value": hashlib.sha256(raw_nonce.encode()).hexdigest()},
            ).validate(token.claims)
        except (JoseError, ValueError, KeyError, httpx.HTTPError) as exc:
            raise AppleSignInError(type(exc).__name__) from exc
        claims = token.claims
        verified = claims.get("email_verified") in (True, "true")
        return {"sub": claims["sub"], "email": claims.get("email") if verified else None}

    def _client_secret(self) -> str:
        now = int(time.time())
        return jwt.encode(
            {"alg": "ES256", "kid": self.key_id},
            {"iss": self.team_id, "iat": now, "exp": now + CLIENT_SECRET_LIFETIME,
             "aud": APPLE_ISSUER, "sub": self.bundle_id},
            self._private_key,
        )

    async def refresh_token(self, authorization_code: str) -> str | None:
        """Exchange the one-time authorization code; None if Apple refuses it."""
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(APPLE_TOKEN_URL, data={
                    "client_id": self.bundle_id, "client_secret": self._client_secret(),
                    "code": authorization_code, "grant_type": "authorization_code",
                })
            response.raise_for_status()
            return response.json().get("refresh_token")
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Could not exchange Apple authorization code (%s)", type(exc).__name__)
            return None

    async def revoke(self, refresh_token: str) -> bool:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(APPLE_REVOKE_URL, data={
                    "client_id": self.bundle_id, "client_secret": self._client_secret(),
                    "token": refresh_token, "token_type_hint": "refresh_token",
                })
            response.raise_for_status()
            return True
        except httpx.HTTPError as exc:
            logger.warning("Could not revoke Apple token (%s)", type(exc).__name__)
            return False
