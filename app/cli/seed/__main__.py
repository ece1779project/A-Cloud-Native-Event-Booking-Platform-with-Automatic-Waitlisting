"""Command line of the demo seed.

    python -m app.cli.seed credentials            write .env.seed with new passwords
    python -m app.cli.seed all                    run the five steps, then check
    python -m app.cli.seed all --reset --yes      empty every table first
    python -m app.cli.seed accounts|catalog|registrations|history|playground
    python -m app.cli.seed check                  read-only summary

``--reset`` deletes all application data, not only the demo data, and is meant
for a demonstration deployment. It truncates because the history tables reject
``DELETE``. Passwords are read from ``SEED_*`` and never printed.
"""

import argparse
import asyncio
import secrets
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import func, select, text

import app.models  # noqa: F401 - registers every table for --reset
from app.cli.seed import accounts, catalog, check, history, playground, registrations
from app.cli.seed.context import SeedContext, SeedError
from app.core.config import SeedSettings, get_settings
from app.core.errors import AppError
from app.db.base import Base
from app.db.engine import create_engine, create_session_factory

CREDENTIALS_FILE = Path(".env.seed")
STEPS = {
    "catalog": catalog.run,
    "registrations": registrations.run,
    "history": history.run,
    "playground": playground.run,
}


def write_credentials(path: Path = CREDENTIALS_FILE) -> int:
    if path.exists():
        print(f"{path} already exists; delete it first to replace", file=sys.stderr)
        return 2
    lines = [
        f"SEED_{name.upper()}_PASSWORD={secrets.token_urlsafe(12)}"
        for name in accounts.LOGINS
    ]
    path.touch(mode=0o600)
    path.write_text("\n".join(lines) + "\n")
    print(f"wrote {path}; keep it out of git and send it to the graders privately")
    return 0


async def reset(ctx: SeedContext) -> None:
    tables = Base.metadata.sorted_tables
    async with ctx.factory.begin() as db:
        for table in tables:
            rows = await db.scalar(select(func.count()).select_from(table))
            print(f"deleting {rows:>6} rows from {table.name}")
        await db.execute(text(f"TRUNCATE {', '.join(t.name for t in tables)}"))


async def run_step(ctx: SeedContext, secret: SeedSettings, step: str) -> None:
    """One step, or all of them in order."""
    if step in ("all", "accounts"):
        await accounts.run(ctx, secret)
        print("seeded accounts")
    else:
        await accounts.load(ctx)
    for name, run in STEPS.items():
        if step in ("all", name):
            await run(ctx)
            print(f"seeded {name}")


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli.seed")
    parser.add_argument(
        "step", choices=["all", "accounts", *STEPS, "check", "credentials"]
    )
    parser.add_argument("--reset", action="store_true", help="delete ALL data first")
    parser.add_argument("--yes", action="store_true", help="confirm --reset")
    args = parser.parse_args(argv)
    if args.step == "credentials":
        return write_credentials()
    if args.reset and not (args.step == "all" and args.yes):
        print("--reset needs the step `all` and --yes", file=sys.stderr)
        return 2
    try:
        secret = SeedSettings()
    except ValidationError as exc:
        missing = sorted(f"SEED_{e['loc'][0]}".upper() for e in exc.errors())
        print(
            f"set these to at least 12 characters: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 2

    settings = get_settings()
    engine = create_engine(settings)
    try:
        ctx = SeedContext(create_session_factory(engine), settings)
        if args.reset:
            await reset(ctx)
        if args.step != "check":
            await run_step(ctx, secret, args.step)
        if args.step in ("all", "check"):
            return 0 if await check.run(ctx, secret) else 1
    except (SeedError, AppError) as exc:
        print(f"seed failed: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
