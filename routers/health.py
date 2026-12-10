"""Public readiness check for the app and its configured account store."""

from contextlib import closing
from pathlib import Path
import sqlite3
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter()


def _check_account_database(engine: Engine) -> None:
    if engine.dialect.name == "sqlite":
        database = engine.url.database
        uri_database = database and database.startswith("file:") and engine.url.query.get("uri") == "true"
        in_memory = database == ":memory:" or (
            uri_database and (database == "file::memory:" or engine.url.query.get("mode") == "memory")
        )
        if database and not in_memory:
            if uri_database:
                options = {**engine.url.query, "mode": "ro"}
                options.pop("uri")
                uri = f"{database}?{urlencode(options)}"
            else:
                uri = Path(database).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as connection:
                connection.execute("PRAGMA schema_version").fetchone()
            return

    with engine.connect() as connection:
        connection.exec_driver_sql("SELECT 1").scalar_one()


@router.get("/health")
def health(request: Request) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    try:
        account_engine = getattr(request.app.state, "health_account_engine", None)
        if account_engine is not None:
            _check_account_database(account_engine)
    except (OSError, ValueError, sqlite3.Error, SQLAlchemyError):
        return JSONResponse({"status": "unavailable"}, status_code=503, headers=headers)
    return JSONResponse({"status": "ok"}, headers=headers)
