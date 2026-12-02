"""The demo seed: every account has something to see, a repeat changes
nothing, and the data keeps the capacity and FIFO rules."""

import pytest
from sqlalchemy import func, select

from app.cli.seed import __main__ as seed
from app.cli.seed import accounts, check
from app.cli.seed.context import SeedContext
from app.core.config import SeedSettings
from app.db.base import Base
from app.domain.enums import EndReason, ManagementActionType
from app.domain.enums import ParticipationState as S
from app.models.account import Account
from app.models.management_action import ManagementAction
from app.models.participation import Participation
from tests.helpers import expire, fifo_violations

pytestmark = pytest.mark.usefixtures("capacity_invariant")


@pytest.fixture
def secret() -> SeedSettings:
    return SeedSettings(
        _env_file=None, **{f"{n}_password": f"{n}-demo-pass" for n in accounts.LOGINS}
    )


@pytest.fixture
def ctx(session_factory, settings) -> SeedContext:
    return SeedContext(session_factory, settings)


async def _row_counts(session_factory) -> dict[str, int]:
    async with session_factory() as db:
        return {
            t.name: await db.scalar(select(func.count()).select_from(t))
            for t in Base.metadata.sorted_tables
        }


async def _states(session_factory, name: str) -> set[str]:
    email = accounts.LOGINS[name][0]
    async with session_factory() as db:
        return set(
            await db.scalars(
                select(Participation.state)
                .join(Account, Account.id == Participation.account_id)
                .where(Account.email == email)
            )
        )


async def test_seed_covers_every_state_and_is_repeatable(
    ctx, secret, session_factory, settings
):
    await seed.run_step(ctx, secret, "all")
    assert await check.run(ctx, secret)
    for name in ("attendee_a", "attendee_b"):
        assert await _states(session_factory, name) == set(S)
    for name in ("admin", "organizer_a", "organizer_b"):
        assert await _states(session_factory, name)
    async with session_factory() as db:
        reasons = set(
            await db.scalars(
                select(Participation.end_reason).where(
                    Participation.end_reason.is_not(None)
                )
            )
        )
        actions = set(await db.scalars(select(ManagementAction.action)))
    assert reasons == set(EndReason) - {EndReason.INELIGIBLE}
    # Enabling an account and a capacity change are left to the audience.
    assert actions == set(ManagementActionType) - {
        ManagementActionType.ACCOUNT_ENABLED,
        ManagementActionType.CAPACITY_CHANGED,
    }
    assert await fifo_violations(session_factory) == []

    before = await _row_counts(session_factory)
    await seed.run_step(SeedContext(session_factory, settings), secret, "all")
    assert await _row_counts(session_factory) == before


async def test_seeded_holds_and_offers_outlive_the_workers(
    ctx, secret, session_factory
):
    await seed.run_step(ctx, secret, "all")
    async with session_factory() as db:
        ids = set(
            await db.scalars(
                select(Participation.session_id).where(
                    Participation.state.in_((S.HELD, S.OFFERED))
                )
            )
        )
    assert ids
    for session_id in ids:
        assert await expire(session_factory, session_id) is None


async def test_reset_empties_every_table(ctx, secret, session_factory):
    await seed.run_step(ctx, secret, "all")
    await seed.reset(ctx)
    assert set((await _row_counts(session_factory)).values()) == {0}


async def test_seeded_account_signs_in_and_passwords_rotate(
    ctx, secret, session_factory, settings, client
):
    await seed.run_step(ctx, secret, "accounts")
    email = accounts.LOGINS["organizer_a"][0]

    async def login(password: str):
        return await client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )

    r = await login("organizer_a-demo-pass")
    assert r.status_code == 200
    assert r.json()["data"]["account"]["role"] == "ORGANIZER"

    changed = secret.model_copy(
        update={"organizer_a_password": type(secret.admin_password)("a-new-password")}
    )
    await seed.run_step(SeedContext(session_factory, settings), changed, "accounts")
    assert (await login("organizer_a-demo-pass")).status_code == 401
    assert (await login("a-new-password")).status_code == 200


async def test_reset_needs_confirmation(capsys):
    assert await seed.main(["all", "--reset"]) == 2
    assert await seed.main(["catalog", "--reset", "--yes"]) == 2


def test_credentials_are_written_once(tmp_path, capsys):
    path = tmp_path / ".env.seed"
    assert seed.write_credentials(path) == 0
    lines = path.read_text().splitlines()
    assert len(lines) == len(accounts.LOGINS)
    assert path.stat().st_mode & 0o077 == 0
    assert seed.write_credentials(path) == 2
    assert path.read_text().splitlines() == lines
    assert not any(line.split("=", 1)[1] in capsys.readouterr().out for line in lines)
