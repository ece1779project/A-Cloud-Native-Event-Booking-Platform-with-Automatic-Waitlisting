"""``check``: what each demo account will see, and whether the data is sound.

Read-only. Prints no password; it only reports whether the configured one works.
"""

from collections import Counter

from sqlalchemy import func, select

from app.cli.seed import accounts
from app.cli.seed.accounts import LOGINS
from app.cli.seed.context import SeedContext
from app.core.config import SeedSettings
from app.core.security import verify_password
from app.db.participation_store import capacity_violations
from app.models.event import Event
from app.models.management_action import ManagementAction
from app.models.participation import Participation
from app.models.participation_change import ParticipationChange


async def run(ctx: SeedContext, secret: SeedSettings) -> bool:
    ctx.accounts.clear()
    await accounts.load(ctx)
    ok = True
    print(f"{'account':<32}{'role':<11}{'sign-in':<9}{'events':<8}registrations")
    async with ctx.factory() as db:
        for name, (email, _, _) in LOGINS.items():
            account = ctx.accounts.get(name)
            if account is None:
                print(f"{email:<32}missing")
                ok = False
                continue
            can_sign_in = account.disabled_at is None and verify_password(
                account.password_hash, accounts.login_password(secret, name)
            )
            ok &= can_sign_in
            owned = await db.scalar(
                select(func.count()).where(Event.organizer_id == account.id)
            )
            states = Counter(
                await db.scalars(
                    select(Participation.state).where(
                        Participation.account_id == account.id
                    )
                )
            )
            ok &= bool(states)
            summary = ", ".join(f"{s} {n}" for s, n in sorted(states.items()))
            print(
                f"{email:<32}{account.role:<11}{'ok' if can_sign_in else 'FAILED':<9}"
                f"{owned:<8}{summary}"
            )
        by_status = Counter(await db.scalars(select(Event.status)))
        changes = await db.scalar(select(func.count()).select_from(ParticipationChange))
        audit = Counter(await db.scalars(select(ManagementAction.action)))
        violations = await capacity_violations(db)
    print(f"events: {dict(sorted(by_status.items()))}")
    print(f"history rows: {changes}; audit: {dict(sorted(audit.items()))}")
    print(f"capacity violations: {len(violations)}")
    return ok and not violations
