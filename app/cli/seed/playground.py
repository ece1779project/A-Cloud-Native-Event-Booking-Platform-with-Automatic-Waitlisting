"""Seed step 5: small sessions prepared for live demonstrations with two
browsers. Each one is a short script; the event description says what to do.
"""

import uuid

from app.cli.seed.accounts import guest
from app.cli.seed.context import SeedContext, SessionSpec

OWNER = "organizer_a"
TWO_SEATS = "Live Demo 1: Two-Seat Workshop"
CANCEL = "Live Demo 2: Cancel and Promote"
GROW = "Live Demo 3: Grow Capacity"
CHAIN = "Live Demo 4: Decline an Offer"


async def _one(
    ctx: SeedContext, title: str, name: str, capacity: int, day: int, text: str
) -> uuid.UUID:
    """The demo's session ID, creating the event on the first run."""
    await ctx.ensure_event(
        OWNER,
        title,
        text,
        "Demo Room, Toronto",
        [SessionSpec(name, capacity, day=day, hour=11)],
    )
    return await ctx.session_id(OWNER, title, name)


async def run(ctx: SeedContext) -> None:
    await _one(
        ctx,
        TWO_SEATS,
        "Live Demo 1: Two Seats",
        2,
        46,
        "Empty, two seats. Book with two accounts, join the waitlist with a third, "
        "then cancel one booking and watch the offer arrive.",
    )

    cancel = await _one(
        ctx,
        CANCEL,
        "Live Demo 2: One Seat",
        1,
        46,
        "Full. Attendee A holds the only seat and Attendee B is first in line. Cancel "
        "as A while B has the page open.",
    )
    await ctx.book_and_confirm("attendee_a", cancel)
    for name in ("attendee_b", guest(10)):
        await ctx.join(name, cancel)

    grow = await _one(
        ctx,
        GROW,
        "Live Demo 3: Growing Session",
        2,
        46,
        "Full with four waiting. As Organizer A, raise the capacity from 2 to 4: the "
        "first two waiters receive offers in queue order.",
    )
    for name in (guest(1), guest(2)):
        await ctx.book_and_confirm(name, grow)
    for name in ("attendee_b", "attendee_a", guest(3), guest(4)):
        await ctx.join(name, grow)

    chain = await _one(
        ctx,
        CHAIN,
        "Live Demo 4: Offer Chain",
        1,
        46,
        "Attendee B has an open offer and Attendee A is next. Decline as B: the offer "
        "moves to A at once.",
    )
    seat = await ctx.book_and_confirm(guest(6), chain)
    for name in ("attendee_b", "attendee_a"):
        await ctx.join(name, chain)
    await ctx.release("cancel", guest(6), seat)
