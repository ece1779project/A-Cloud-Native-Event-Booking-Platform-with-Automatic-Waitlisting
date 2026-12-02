"""Seed step 4: an ended event and one whose registration has closed.

The services refuse times in the past, so both events are inserted directly,
each in one transaction with consistent history, queue numbers and versions.
They hold no unfinished attempt, so the workers leave them alone.
"""

from datetime import datetime, timedelta

from app.cli.seed.accounts import guest
from app.cli.seed.context import ZONE, SeedContext, Step, insert_attempt
from app.domain.enums import EndReason, PublicationStatus, TransitionReason
from app.domain.enums import ParticipationState as S
from app.models.event import Event
from app.models.event_session import EventSession

ENDED = "Docker Fundamentals Workshop (ended)"
CLOSED = "Distributed Systems Reading Group (registration closed)"

HOLD = timedelta(minutes=5)
OFFER = timedelta(minutes=10)
LAG = timedelta(seconds=0.6)  # the worker notices a deadline within a second

# One attempt: account name, steps, queue number, validity.
Attempt = tuple[str, list[Step], int | None, timedelta]


def confirmed(name: str, at: datetime) -> Attempt:
    return (
        name,
        [
            Step(S.HELD, TransitionReason.BOOKED, at),
            Step(
                S.CONFIRMED,
                TransitionReason.PAYMENT_CONFIRMED,
                at + timedelta(minutes=2),
            ),
        ],
        None,
        HOLD,
    )


def hold_expired(name: str, at: datetime) -> Attempt:
    return (
        name,
        [
            Step(S.HELD, TransitionReason.BOOKED, at),
            Step(S.EXPIRED, EndReason.HOLD_EXPIRED, at + HOLD + LAG, by_system=True),
        ],
        None,
        HOLD,
    )


def offer_expired(name: str, joined: datetime, offered: datetime, seq: int) -> Attempt:
    return (
        name,
        [
            Step(S.WAITLISTED, TransitionReason.ENQUEUED, joined),
            Step(S.OFFERED, TransitionReason.PROMOTED, offered),
            Step(
                S.EXPIRED,
                EndReason.OFFER_EXPIRED,
                offered + OFFER + LAG,
                by_system=True,
            ),
        ],
        seq,
        OFFER,
    )


def offer_confirmed(
    name: str, joined: datetime, offered: datetime, seq: int
) -> Attempt:
    return (
        name,
        [
            Step(S.WAITLISTED, TransitionReason.ENQUEUED, joined),
            Step(S.OFFERED, TransitionReason.PROMOTED, offered),
            Step(
                S.CONFIRMED,
                TransitionReason.PAYMENT_CONFIRMED,
                offered + timedelta(minutes=4),
            ),
        ],
        seq,
        OFFER,
    )


def closed_out(name: str, joined: datetime, closes: datetime, seq: int) -> Attempt:
    return (
        name,
        [
            Step(S.WAITLISTED, TransitionReason.ENQUEUED, joined),
            Step(
                S.CANCELLED,
                EndReason.REGISTRATION_CLOSED,
                closes + LAG,
                by_system=True,
            ),
        ],
        seq,
        OFFER,
    )


async def _insert_event(
    ctx: SeedContext,
    owner: str,
    title: str,
    description: str,
    location: str,
    sessions: list[tuple[EventSession, list[Attempt]]],
) -> None:
    if await ctx.find_event(owner, title) is not None:
        return
    async with ctx.factory.begin() as db:
        event = Event(
            organizer_id=ctx.account(owner).id,
            title=title,
            description=description,
            location=location,
            status=PublicationStatus.PUBLISHED.value,
            created_at=ctx.now - timedelta(days=40),
        )
        db.add(event)
        await db.flush()
        for session, attempts in sessions:
            session.event_id = event.id
            session.last_queue_seq = max((a[2] or 0 for a in attempts), default=0)
            # One version per transition, plus the publication.
            session.version = 1 + sum(len(steps) for _, steps, _, _ in attempts)
            db.add(session)
            await db.flush()
            for name, steps, seq, validity in attempts:
                await insert_attempt(
                    db,
                    session,
                    ctx.account(name),
                    steps,
                    validity=validity,
                    queue_seq=seq,
                )


def _session(
    name: str, capacity: int, opens: datetime, closes: datetime, starts: datetime
) -> EventSession:
    return EventSession(
        name=name,
        time_zone=ZONE,
        status=PublicationStatus.PUBLISHED.value,
        registration_opens_at=opens,
        registration_closes_at=closes,
        starts_at=starts,
        ends_at=starts + timedelta(hours=3),
        capacity=capacity,
    )


async def run(ctx: SeedContext) -> None:
    opens = ctx.at(-35, 9)
    closes = ctx.at(-12, 17)
    later = opens + timedelta(days=2)
    await _insert_event(
        ctx,
        "organizer_a",
        ENDED,
        "Already held. Confirmed bookings stay on record after the event ends.",
        "Bahen Centre, Room 2220, Toronto",
        [
            (
                _session(
                    "Docker Fundamentals: Morning (ended)",
                    3,
                    opens,
                    closes,
                    ctx.at(-10, 10),
                ),
                [
                    confirmed("attendee_a", opens + timedelta(hours=1)),
                    confirmed("attendee_b", opens + timedelta(hours=2)),
                    confirmed("organizer_b", opens + timedelta(hours=3)),
                ],
            ),
            (
                _session(
                    "Docker Fundamentals: Afternoon (ended)",
                    2,
                    opens,
                    closes,
                    ctx.at(-10, 14),
                ),
                [
                    confirmed(guest(1), opens + timedelta(hours=1)),
                    hold_expired("attendee_b", opens + timedelta(hours=2)),
                    # B's expired hold went to the first waiter.
                    offer_confirmed(
                        guest(2),
                        opens + timedelta(hours=2, minutes=1),
                        opens + timedelta(hours=2) + HOLD + LAG,
                        1,
                    ),
                    closed_out("attendee_a", later, closes, 2),
                ],
            ),
        ],
    )

    opens = ctx.at(-20, 9)
    closes = ctx.at(-1, 17)
    late = closes - timedelta(minutes=30)
    await _insert_event(
        ctx,
        "organizer_b",
        CLOSED,
        "Registration has closed but the meeting is still ahead. One seat is empty: "
        "an offer ran out just before the close and seats are not reassigned after it.",
        "Pratt Building, Room 266, Toronto",
        [
            (
                _session(
                    "Reading Group: The Raft Paper (registration closed)",
                    3,
                    opens,
                    closes,
                    ctx.at(58, 15),
                ),
                [
                    confirmed("organizer_a", opens + timedelta(hours=1)),
                    confirmed("attendee_b", opens + timedelta(hours=2)),
                    (
                        guest(5),
                        [
                            *confirmed(guest(5), opens + timedelta(hours=3))[1],
                            Step(S.CANCELLED, EndReason.USER_CANCELLED, late),
                        ],
                        None,
                        HOLD,
                    ),
                    # Offered the cancelled seat and let it run out.
                    offer_expired("attendee_a", opens + timedelta(days=1), late, 1),
                ],
            )
        ],
    )
