import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app import app
from routers import health
from routers.accounts import configure_accounts


class HealthTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.account_path = Path(directory) / "accounts.sqlite3"

    def test_public_route_is_registered_independently_of_debug(self):
        with TestClient(app) as client:
            response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(sum(route.path == "/health" for route in app.routes), 1)

    def readiness_client(self, accounts_enabled=False):
        application = FastAPI()
        with patch.dict(os.environ, {
            "SPORTS_SLATE_ORIGIN": "http://localhost" if accounts_enabled else "",
            "GOOGLE_CLIENT_ID": "test-client",
            "GOOGLE_CLIENT_SECRET": "test-secret",
            "ACCOUNT_OAUTH_SECRET": "x" * 32,
            "ACCOUNT_DATABASE_URL": f"sqlite:///{self.account_path}",
            "APPLE_BUNDLE_ID": "",
        }):
            self.assertEqual(configure_accounts(application), accounts_enabled)
        application.include_router(health.router)
        return self.enterContext(TestClient(application))

    def test_accounts_disabled_does_not_probe_account_database(self):
        client = self.readiness_client()
        self.assertEqual(client.get("/health").json(), {"status": "ok"})
        self.assertFalse(self.account_path.exists())

    def test_accounts_enabled_probes_database_without_creating_file_or_schema(self):
        client = self.readiness_client(accounts_enabled=True)
        response = client.get("/health")
        self.assertEqual((response.status_code, response.json()), (503, {"status": "unavailable"}))
        self.assertFalse(self.account_path.exists())

        self.account_path.touch()
        response = client.get("/health")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok"}))
        self.assertEqual(self.account_path.stat().st_size, 0)

    def test_postgres_probe_runs_select_one_and_hides_driver_error_details(self):
        client = self.readiness_client(accounts_enabled=True)
        engine = MagicMock()
        engine.dialect.name = "postgresql"
        connection = engine.connect.return_value.__enter__.return_value
        client.app.state.health_account_engine = engine

        self.assertEqual(client.get("/health").status_code, 200)
        connection.exec_driver_sql.assert_called_once_with("SELECT 1")

        engine.connect.side_effect = OperationalError("SELECT 1", {}, Exception("sensitive hostname"))
        response = client.get("/health")
        self.assertEqual((response.status_code, response.json()), (503, {"status": "unavailable"}))
        self.assertEqual(response.headers["cache-control"], "no-store")
