"""Send notifications to the SportsSlate iPhone app through Apple Push Notification service.

Apple accepts a short-lived ES256 token signed with an APNs key (.p8) instead of a certificate.
APNs only speaks HTTP/2, which httpx supports with the h2 package.
"""

import logging
import time
from typing import Literal

import httpx
from joserfc import jwt
from joserfc.jwk import ECKey


logger = logging.getLogger(__name__)
APNS_HOSTS = {
    "production": "https://api.push.apple.com",
    "development": "https://api.sandbox.push.apple.com",
}
# Apple rejects tokens older than an hour and throttles ones refreshed more than every 20 minutes.
TOKEN_LIFETIME = 40 * 60
# Apple's answers that mean the token will never work again, so the device should be forgotten.
GONE_REASONS = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"}
PushResult = Literal["sent", "gone", "failed"]


class ApplePush:
    def __init__(self, team_id: str, key_id: str, private_key: str, topic: str, timeout: float = 10):
        self.team_id = team_id
        self.key_id = key_id
        self.topic = topic
        self._private_key = ECKey.import_key(private_key)
        self._timeout = timeout
        self._token = ""
        self._token_made_at = 0.0
        self._client: httpx.AsyncClient | None = None

    def _provider_token(self) -> str:
        now = time.time()
        if not self._token or now - self._token_made_at > TOKEN_LIFETIME:
            self._token = jwt.encode({"alg": "ES256", "kid": self.key_id},
                                     {"iss": self.team_id, "iat": int(now)}, self._private_key)
            self._token_made_at = now
        return self._token

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(http2=True, timeout=self._timeout)
        return self._client

    async def send(self, device_token: str, environment: str, payload: dict, collapse_id: str = "") -> PushResult:
        host = APNS_HOSTS.get(environment, APNS_HOSTS["production"])
        headers = {
            "authorization": "bearer " + self._provider_token(),
            "apns-topic": self.topic,
            "apns-push-type": "alert",
            "apns-priority": "10",
        }
        if collapse_id:
            headers["apns-collapse-id"] = collapse_id[:64]
        try:
            response = await self._http().post(f"{host}/3/device/{device_token}", json=payload, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("Could not reach Apple's push service (%s)", type(exc).__name__)
            return "failed"
        if response.status_code == 200:
            return "sent"
        try:
            reason = response.json().get("reason", "")
        except ValueError:
            reason = ""
        if response.status_code == 410 or reason in GONE_REASONS:
            return "gone"
        logger.warning("Apple refused a push (%s %s)", response.status_code, reason)
        return "failed"

    async def close(self):
        if self._client is not None:
            await self._client.aclose()
            self._client = None
