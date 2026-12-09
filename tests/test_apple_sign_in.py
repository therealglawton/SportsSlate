import asyncio
import hashlib
import time
import unittest
from unittest.mock import patch

from joserfc import jwt
from joserfc.jwk import ECKey, KeySet, RSAKey

from services.apple_sign_in import APPLE_ISSUER, AppleSignIn, AppleSignInError


class AppleIdentityTokenTests(unittest.TestCase):
    bundle_id = "com.getsportsslate.ios"

    def setUp(self):
        self.apple_key = RSAKey.generate_key(2048, parameters={"kid": "apple-1", "alg": "RS256", "use": "sig"})
        private_key = ECKey.generate_key("P-256").as_pem(private=True).decode()
        self.apple = AppleSignIn(self.bundle_id, "TEAM123456", "KEY1234567", private_key)
        self.apple._keys = KeySet([self.apple_key])
        self.apple._keys_loaded_at = time.time()

    def token(self, nonce="n" * 43, key=None, **claims):
        now = int(time.time())
        body = {"iss": APPLE_ISSUER, "aud": self.bundle_id, "sub": "001234.abcd", "iat": now,
                "exp": now + 600, "nonce": hashlib.sha256(nonce.encode()).hexdigest(),
                "email": "fan@privaterelay.appleid.com", "email_verified": "true", **claims}
        return jwt.encode({"alg": "RS256", "kid": "apple-1"}, body, key or self.apple_key)

    def verify(self, token, nonce="n" * 43):
        return asyncio.run(self.apple.verify(token, nonce))

    def test_accepts_a_valid_token_and_returns_the_subject_and_email(self):
        self.assertEqual(self.verify(self.token()),
                         {"sub": "001234.abcd", "email": "fan@privaterelay.appleid.com"})

    def test_unverified_email_is_not_trusted(self):
        self.assertIsNone(self.verify(self.token(email_verified="false"))["email"])

    def test_rejects_tokens_for_another_app_issuer_nonce_or_time(self):
        for token, nonce in (
            (self.token(aud="com.example.other"), "n" * 43),
            (self.token(iss="https://example.com"), "n" * 43),
            (self.token(), "x" * 43),
            (self.token(exp=int(time.time()) - 3600), "n" * 43),
        ):
            with self.subTest(token=token[-12:], nonce=nonce[:1]), self.assertRaises(AppleSignInError):
                self.verify(token, nonce)

    def test_rejects_a_token_signed_by_someone_else_even_after_refreshing_keys(self):
        forger = RSAKey.generate_key(2048, parameters={"kid": "apple-1", "alg": "RS256", "use": "sig"})
        refreshed = KeySet([self.apple_key])

        async def apple_keys(refresh=False):
            return refreshed if refresh else self.apple._keys

        with patch.object(self.apple, "_apple_keys", side_effect=apple_keys) as keys, \
                self.assertRaises(AppleSignInError):
            self.verify(self.token(key=forger))
        self.assertEqual(keys.call_count, 2)

    def test_client_secret_is_signed_for_apple(self):
        secret = jwt.decode(self.apple._client_secret(), self.apple._private_key, algorithms=["ES256"])
        self.assertEqual(secret.header["kid"], "KEY1234567")
        self.assertEqual((secret.claims["iss"], secret.claims["sub"], secret.claims["aud"]),
                         ("TEAM123456", self.bundle_id, APPLE_ISSUER))


if __name__ == "__main__":
    unittest.main()
