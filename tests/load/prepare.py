"""Register the load-test accounts and print the target session ID.

    uv run python tests/load/prepare.py [host] [accounts]

Uses only the public API. Accounts that already exist are kept. The target is
a seeded seminar with 25 seats, fewer than the accounts, so the run also
exercises the waitlist.
"""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

EVENT = "Cloud Seminar 01"
EMAIL_TEMPLATE = os.environ.get("LOAD_EMAIL_TEMPLATE", "load{index}@example.com")
PASSWORD = os.environ.get("LOAD_PASSWORD", "Load-test-only-123!")


def call(host: str, path: str, body: dict | None = None) -> dict:
    request = Request(
        f"{host}/api/v1{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)["data"]


def main() -> None:
    host = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    for index in range(count):
        account = {
            "email": EMAIL_TEMPLATE.format(index=index),
            "display_name": f"Load User {index}",
            "password": PASSWORD,
        }
        try:
            call(host, "/accounts", account)
        except HTTPError as exc:
            if exc.code != 409:  # 409: already registered
                raise
    events = call(host, f"/events?q={EVENT.replace(' ', '%20')}")["items"]
    if not events:
        sys.exit(f"{EVENT!r} not found; run the seed first")
    print(call(host, f"/events/{events[0]['id']}")["sessions"][0]["id"])


if __name__ == "__main__":
    main()
