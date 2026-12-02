"""Seed step 3: registrations on the catalog in every active state, and the
ways an attempt can end while registration is still open.

Every queue below is FIFO and every offer comes from a real release, so the
history and ``promotion_report`` show genuine promotions.
"""

from datetime import timedelta

from app.cli.seed import catalog as c
from app.cli.seed.accounts import guest
from app.cli.seed.context import SeedContext, Step, insert_attempt, stable_id
from app.db.locks import lock_session_scope
from app.db.participation_store import bump_version
from app.domain.enums import EndReason, TransitionReason
from app.domain.enums import ParticipationState as S
from app.models.participation import Participation


async def run(ctx: SeedContext) -> None:
    await _kubernetes(ctx)
    await _career(ctx)
    await _observability(ctx)
    await _cancelled_event(ctx)


async def _kubernetes(ctx: SeedContext) -> None:
    async def sid(name):
        return await ctx.session_id("organizer_a", c.KUBERNETES, name)

    # Open: 9 of 12 seats taken, three of them holds.
    lab = await sid(c.LAB_OPEN)
    for i in range(1, 6):
        await ctx.book_and_confirm(guest(i), lab)
    await ctx.book_and_confirm("organizer_b", lab)
    for name in (guest(6), guest(7), "attendee_a"):
        await ctx.book(name, lab)

    # Full, five people waiting: Attendee A is second, the administrator fifth.
    full = await sid(c.LAB_FULL)
    for name in (guest(1), guest(2), "attendee_b"):
        await ctx.book_and_confirm(name, full)
    for name in (guest(8), "attendee_a", guest(9), guest(10), "admin"):
        await ctx.join(name, full)

    # Cancelled by its organizer with a hold and confirmed seats on it.
    cancelled = await sid(c.LAB_CANCELLED)
    await ctx.book("attendee_a", cancelled)
    for name in ("attendee_b", guest(3)):
        await ctx.book_and_confirm(name, cancelled)
    await ctx.cancel_session(
        "organizer_a", cancelled, "The lab room is closed for maintenance"
    )


async def _career(ctx: SeedContext) -> None:
    panel = await ctx.session_id("organizer_a", c.CAREER, c.PANEL)
    people = ["attendee_a", "attendee_b", "organizer_b", "admin"]
    for name in people + [guest(i) for i in range(1, 13)]:
        await ctx.book_and_confirm(name, panel)

    # Full: two confirmed, two on hold. Attendee A joined the queue and left it.
    clinic = await ctx.session_id("organizer_a", c.CAREER, c.CLINIC)
    for name in (guest(4), guest(5)):
        await ctx.book_and_confirm(name, clinic)
    for name in ("attendee_b", guest(3)):
        await ctx.book(name, clinic)
    await ctx.join(guest(11), clinic)
    waiting = await ctx.join("attendee_a", clinic)
    await ctx.join("organizer_b", clinic)
    await ctx.release("leave", "attendee_a", waiting)


async def _observability(ctx: SeedContext) -> None:
    async def sid(name):
        return await ctx.session_id("organizer_b", c.OBSERVABILITY, name)

    # Two cancellations turned the first two waiters into open offers.
    metrics = await sid(c.METRICS)
    first = await ctx.book_and_confirm(guest(1), metrics)
    second = await ctx.book_and_confirm(guest(2), metrics)
    for name in ("attendee_a", "attendee_b", guest(12)):
        await ctx.join(name, metrics)
    await ctx.release("cancel", guest(1), first)
    await ctx.release("cancel", guest(2), second)

    # A user cancellation, an administrator cancellation and an expired hold.
    alerting = await sid(c.ALERTING)
    for name in (guest(6), guest(7), guest(8), "organizer_a"):
        await ctx.book_and_confirm(name, alerting)
    mine = await ctx.book_and_confirm("attendee_a", alerting)
    await ctx.release("cancel", "attendee_a", mine)
    other = await ctx.book_and_confirm(guest(13), alerting)
    await ctx.admin_cancel(other, "Duplicate registration reported by the attendee")
    await _expired_hold(ctx, alerting, "attendee_b")

    # The queue head's account is disabled, so the freed seat skips to B, who
    # declines; A is offered next and declines too. The seat ends up free.
    dashboards = await sid(c.DASHBOARDS)
    seat = await ctx.book_and_confirm(guest(3), dashboards)
    await ctx.join(guest(14), dashboards)
    offer_b = await ctx.join("attendee_b", dashboards)
    offer_a = await ctx.join("attendee_a", dashboards)
    await ctx.disable(guest(14), "Repeated no-shows at earlier events")
    await ctx.release("cancel", guest(3), seat)
    await ctx.release("decline", "attendee_b", offer_b)
    await ctx.release("decline", "attendee_a", offer_a)


async def _expired_hold(ctx: SeedContext, session_id, name: str) -> None:
    """A hold from three days ago that was never confirmed (default validity)."""
    account = ctx.account(name)
    async with ctx.factory.begin() as db:
        scope = await lock_session_scope(db, session_id)
        if await db.get(Participation, stable_id("attempt", session_id, account.id)):
            return
        held = ctx.now - timedelta(days=3)
        minutes = timedelta(minutes=5)
        await insert_attempt(
            db,
            scope.session,
            account,
            [
                Step(S.HELD, TransitionReason.BOOKED, held),
                Step(
                    S.EXPIRED,
                    EndReason.HOLD_EXPIRED,
                    held + minutes + timedelta(seconds=0.6),
                    by_system=True,
                ),
            ],
            validity=minutes,
        )
        await bump_version(db, scope.session)


async def _cancelled_event(ctx: SeedContext) -> None:
    talk = await ctx.session_id("organizer_a", c.EDGE, c.EDGE_TALK)
    await ctx.book_and_confirm("attendee_a", talk)
    await ctx.book_and_confirm(guest(9), talk)
    await ctx.book("attendee_b", talk)
    event = await ctx.find_event("organizer_a", c.EDGE)
    await ctx.cancel_event(
        "organizer_a", event.id, "The speaker is no longer able to travel"
    )
