"""Check public SportsSlate routes with unauthenticated GET requests."""

import argparse

import requests


def check_routes(base_url: str) -> None:
    health = requests.get(f"{base_url}/health", timeout=5, allow_redirects=False)
    if health.status_code != 200:
        raise ValueError(f"GET /health returned HTTP {health.status_code}")
    if health.json() != {"status": "ok"}:
        raise ValueError("GET /health must return the ready status")

    root = requests.get(f"{base_url}/", timeout=5, allow_redirects=False)
    if root.status_code != 307 or root.headers.get("Location") != "/ui":
        raise ValueError("GET / must redirect to /ui with HTTP 307")

    response = requests.get(f"{base_url}/api/version", timeout=5, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"GET /api/version returned HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("version"), str) or not payload["version"].strip():
        raise ValueError("GET /api/version must return a nonempty version string")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8799")
    args = parser.parse_args()

    try:
        check_routes(args.base_url.rstrip("/"))
    except (ValueError, requests.RequestException) as exc:
        parser.exit(1, f"Smoke check failed: {exc}\n")
    print("GET /health, GET /, and GET /api/version passed")


if __name__ == "__main__":
    main()
