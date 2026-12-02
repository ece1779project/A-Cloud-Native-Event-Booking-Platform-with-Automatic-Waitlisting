"""Seed step 1: the five sign-in accounts and the background guests.

The administrator comes from the bootstrap command and the organizers from
public registration followed by an administrator role change, the same path a
real deployment uses, so both role changes appear in the audit table.
"""

import secrets

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli.bootstrap_admin import bootstrap
from app.cli.seed.context import SeedContext, SeedError, stable_id
from app.core.config import SeedSettings
from app.core.security import hash_password, verify_password
from app.domain.enums import Role
from app.models.account import Account
from app.services import accounts as service

# name -> (email, display name, role); the name is the key used by every step.
LOGINS: dict[str, tuple[str, str, Role]] = {
    "admin": ("demo.admin@example.com", "Demo Admin", Role.ADMIN),
    "organizer_a": (
        "demo.organizer.a@example.com",
        "Demo Organizer A",
        Role.ORGANIZER,
    ),
    "organizer_b": (
        "demo.organizer.b@example.com",
        "Demo Organizer B",
        Role.ORGANIZER,
    ),
    "attendee_a": ("demo.attendee.a@example.com", "Demo Attendee A", Role.ATTENDEE),
    "attendee_b": ("demo.attendee.b@example.com", "Demo Attendee B", Role.ATTENDEE),
}

# Fictional people who fill rosters and queues. Nobody can sign in as them.
GUEST_NAMES = (
    "Amara Osei",
    "Bruno Costa",
    "Chloe Martin",
    "Daniel Kim",
    "Elena Petrova",
    "Farah Haddad",
    "Gabriel Silva",
    "Hana Sato",
    "Isaac Cohen",
    "Julia Novak",
    "Kofi Mensah",
    "Lena Fischer",
    "Mateo Garcia",
    "Nadia Rahman",
)


def guest(number: int) -> str:
    return f"guest{number:02d}"


def login_password(secret: SeedSettings, name: str) -> str:
    return getattr(secret, f"{name}_password").get_secret_value()


async def load(ctx: SeedContext) -> None:
    """Fill the registry from the database; missing accounts stay out of it."""
    emails = {name: email for name, (email, _, _) in LOGINS.items()}
    emails |= {
        guest(i): f"{guest(i)}@example.com" for i in range(1, len(GUEST_NAMES) + 1)
    }
    async with ctx.factory() as db:
        for name, email in emails.items():
            account = await service.find_by_email(db, email)
            if account is not None:
                ctx.accounts[name] = account


async def _insert(
    factory: async_sessionmaker[AsyncSession], email: str, display: str, pw_hash: str
) -> None:
    async with factory.begin() as db:
        if await service.find_by_email(db, email) is None:
            db.add(
                Account(
                    email=email,
                    display_name=display,
                    password_hash=pw_hash,
                    role=Role.ATTENDEE.value,
                )
            )


async def run(ctx: SeedContext, secret: SeedSettings) -> None:
    email, display, _ = LOGINS["admin"]
    if await bootstrap(
        ctx.factory, email=email, password=login_password(secret, "admin")
    ):
        async with ctx.factory.begin() as db:
            (await service.find_by_email(db, email)).display_name = display

    for name, (email, display, _) in LOGINS.items():
        if name != "admin":
            await _insert(
                ctx.factory,
                email,
                display,
                hash_password(login_password(secret, name)),
            )

    # One hash of a discarded random value: no password can match it.
    unusable = hash_password(secrets.token_urlsafe(32))
    for number, display in enumerate(GUEST_NAMES, start=1):
        await _insert(ctx.factory, f"{guest(number)}@example.com", display, unusable)

    await load(ctx)
    for name, (email, _, role) in LOGINS.items():
        account = ctx.account(name)
        if role == Role.ORGANIZER and account.role == Role.ATTENDEE:
            await service.admin_patch_account(
                ctx.factory,
                actor=ctx.account("admin"),
                target_id=account.id,
                role=Role.ORGANIZER,
                disabled=None,
                reason="Approved as an event organizer for the Winter 2027 program",
                request_id=stable_id("role", account.id),
            )
        # A password changed in .env.seed takes effect on the next run.
        password = login_password(secret, name)
        if not verify_password(account.password_hash, password):
            async with ctx.factory.begin() as db:
                row = await service.find_by_email(db, email)
                row.password_hash = hash_password(password)

    ctx.accounts.clear()
    await load(ctx)
    wrong = [n for n, (_, _, role) in LOGINS.items() if ctx.account(n).role != role]
    if wrong:
        raise SeedError(
            f"unexpected role for {', '.join(wrong)}; run `all --reset --yes`"
        )
