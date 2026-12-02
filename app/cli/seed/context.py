"""What the seed steps share: the account registry, time helpers, deterministic
request IDs, one method per attendee command, and backdated inserts.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.participation_store import record_change
from app.domain.enums import ParticipationState as S
from app.domain.enums import PublicationStatus as PS
from app.domain.enums import TransitionReason
from app.domain.transitions import TERMINAL_STATES
from app.models.account import Account
from app.models.event import Event
from app.models.event_session import EventSession
from app.models.participation import Participation
from app.schemas.events import EventCreate
from app.schemas.sessions import SessionCreate
from app.services import accounts as account_service
from app.services import booking, events, participations, sessions
from app.services.idempotency import CommandOutcome

ZONE = "America/Toronto"
# Seeded holds and offers must outlive the grading period, so the seed passes
# the services this validity instead of 5 and 10 minutes. Deadlines are stored
# per row: what users create afterwards keeps the deployed settings.
SEED_VALIDITY = timedelta(days=40)
REGISTRATION_OPENED = timedelta(days=-7)
REGISTRATION_CLOSES = timedelta(days=45)

_NAMESPACE = uuid.UUID("5b0c6d0e-6c5a-4b39-9a47-1779f2026d19")


class SeedError(RuntimeError):
    """A step met a state it cannot seed from; the message says what to do."""


def stable_id(*parts: object) -> uuid.UUID:
    """The same parts always give the same ID, which makes a repeat a replay."""
    return uuid.uuid5(_NAMESPACE, "/".join(str(p) for p in parts))


@dataclass(frozen=True, slots=True)
class SessionSpec:
    """``day`` counts from today; ``hour`` is local time in ``ZONE``."""

    name: str
    capacity: int
    day: int
    hour: int
    hours: int = 2
    opens: timedelta = REGISTRATION_OPENED
    closes: timedelta = REGISTRATION_CLOSES
    draft: bool = False  # left as DRAFT when the event is published


@dataclass(frozen=True, slots=True)
class Step:
    """One transition of a backdated attempt."""

    state: S
    reason: str
    at: datetime
    by_system: bool = False  # promotion, expiry and closure have a null actor


@dataclass
class SeedContext:
    factory: async_sessionmaker[AsyncSession]
    settings: Settings
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    accounts: dict[str, Account] = field(default_factory=dict)

    def __post_init__(self) -> None:
        seconds = int(SEED_VALIDITY.total_seconds())
        self.settings = self.settings.model_copy(
            update={
                "hold_validity_seconds": seconds,
                "offer_validity_seconds": seconds,
            }
        )

    # ---- Lookups ----

    def account(self, name: str) -> Account:
        try:
            return self.accounts[name]
        except KeyError as exc:
            raise SeedError("run the accounts step first") from exc

    def at(self, day: int, hour: int) -> datetime:
        local = self.now.astimezone(ZoneInfo(ZONE)) + timedelta(days=day)
        return local.replace(hour=hour, minute=0, second=0, microsecond=0).astimezone(
            UTC
        )

    async def find_event(self, owner: str, title: str) -> Event | None:
        async with self.factory() as db:
            return await db.scalar(
                select(Event).where(
                    Event.organizer_id == self.account(owner).id, Event.title == title
                )
            )

    async def session_id(self, owner: str, title: str, name: str) -> uuid.UUID:
        async with self.factory() as db:
            found = await db.scalar(
                select(EventSession.id)
                .join(Event, Event.id == EventSession.event_id)
                .where(
                    Event.organizer_id == self.account(owner).id,
                    Event.title == title,
                    EventSession.name == name,
                )
            )
        if found is None:
            raise SeedError(f"{title!r} / {name!r} is missing; run the catalog step")
        return found

    # ---- Management commands ----

    async def ensure_event(
        self,
        owner: str,
        title: str,
        description: str,
        location: str,
        specs: Sequence[SessionSpec],
        *,
        publish: bool = True,
    ) -> uuid.UUID:
        """Create what is missing. A draft event is completed and published; an
        event that has left DRAFT is returned untouched, so a repeat never
        overwrites what a user changed."""
        actor = self.account(owner)
        event = await self.find_event(owner, title)
        if event is None:
            created = await events.create_event(
                self.factory,
                actor,
                EventCreate(title=title, description=description, location=location),
                request_id=uuid.uuid4(),
            )
            event_id = uuid.UUID(created.payload["id"])
        elif event.status != PS.DRAFT:
            return event.id
        else:
            event_id = event.id

        for spec in specs:
            # A draft session is added after publication, which would publish it.
            if not (spec.draft and publish):
                await self._ensure_session(actor, event_id, spec)
        if publish:
            await events.publish_event(
                self.factory, actor, event_id, request_id=uuid.uuid4()
            )
            for spec in specs:
                if spec.draft:
                    await self._ensure_session(actor, event_id, spec)
        return event_id

    async def _ensure_session(
        self, actor: Account, event_id: uuid.UUID, spec: SessionSpec
    ) -> None:
        async with self.factory() as db:
            existing = await db.scalar(
                select(EventSession.id).where(
                    EventSession.event_id == event_id, EventSession.name == spec.name
                )
            )
        if existing is not None:
            return
        starts = self.at(spec.day, spec.hour)
        await sessions.create_session(
            self.factory,
            actor,
            event_id,
            SessionCreate(
                name=spec.name,
                time_zone=ZONE,
                registration_opens_at=self.now + spec.opens,
                registration_closes_at=self.now + spec.closes,
                starts_at=starts,
                ends_at=starts + timedelta(hours=spec.hours),
                capacity=spec.capacity,
            ),
            request_id=uuid.uuid4(),
        )

    async def cancel_session(
        self, owner: str, session_id: uuid.UUID, reason: str
    ) -> None:
        await sessions.cancel_session(
            self.factory,
            self.account(owner),
            session_id,
            reason,
            request_id=stable_id("cancel-session", session_id),
        )

    async def cancel_event(self, owner: str, event_id: uuid.UUID, reason: str) -> None:
        await events.cancel_event(
            self.factory,
            self.account(owner),
            event_id,
            reason,
            request_id=stable_id("cancel-event", event_id),
        )

    async def disable(self, name: str, reason: str) -> None:
        target = self.account(name)
        await account_service.admin_patch_account(
            self.factory,
            actor=self.account("admin"),
            target_id=target.id,
            role=None,
            disabled=True,
            reason=reason,
            request_id=stable_id("disable", target.id),
        )

    # ---- Attendee commands; each returns the participation ID ----

    async def book(self, name: str, session_id: uuid.UUID) -> uuid.UUID:
        outcome = await booking.book(
            self.factory,
            self.settings,
            account=self.account(name),
            session_id=session_id,
            request_id=stable_id("book", session_id, name),
        )
        return self._accepted(outcome, f"{name} books")

    async def join(self, name: str, session_id: uuid.UUID) -> uuid.UUID:
        outcome = await booking.join_waitlist(
            self.factory,
            self.settings,
            account=self.account(name),
            session_id=session_id,
            request_id=stable_id("join", session_id, name),
        )
        return self._accepted(outcome, f"{name} joins")

    async def confirm(self, name: str, participation_id: uuid.UUID) -> None:
        outcome = await participations.confirm(
            self.factory,
            self.settings,
            account=self.account(name),
            participation_id=participation_id,
            simulation_result="success",
            request_id=stable_id("confirm", participation_id),
        )
        self._accepted(outcome, f"{name} confirms")

    async def book_and_confirm(self, name: str, session_id: uuid.UUID) -> uuid.UUID:
        participation_id = await self.book(name, session_id)
        await self.confirm(name, participation_id)
        return participation_id

    async def release(
        self, command: str, name: str, participation_id: uuid.UUID
    ) -> None:
        """``command`` is ``cancel``, ``decline`` or ``leave``."""
        outcome = await getattr(participations, command)(
            self.factory,
            self.settings,
            account=self.account(name),
            participation_id=participation_id,
            request_id=stable_id(command, participation_id),
        )
        self._accepted(outcome, f"{name} {command}")

    async def admin_cancel(self, participation_id: uuid.UUID, reason: str) -> None:
        outcome = await participations.admin_cancel(
            self.factory,
            self.settings,
            admin=self.account("admin"),
            participation_id=participation_id,
            reason=reason,
            request_id=stable_id("admin-cancel", participation_id),
        )
        self._accepted(outcome, "admin cancels")

    @staticmethod
    def _accepted(outcome: CommandOutcome, what: str) -> uuid.UUID:
        if outcome.is_error or outcome.participation_id is None:
            raise SeedError(
                f"{what}: rejected with {outcome.result_code}. The demo data was "
                "changed before this step finished; run `all --reset --yes`."
            )
        return outcome.participation_id


async def insert_attempt(
    db: AsyncSession,
    session: EventSession,
    account: Account,
    steps: Sequence[Step],
    *,
    validity: timedelta,
    queue_seq: int | None = None,
) -> None:
    """Insert an attempt whose whole life is in the past, with its history.

    The caller holds the session lock or inserts the session in the same
    transaction, and accounts for the session version.
    """
    last = steps[-1]
    allocated = next((s.at for s in steps if s.state in (S.HELD, S.OFFERED)), None)
    ended = last if last.state in TERMINAL_STATES else None
    p = Participation(
        id=stable_id("attempt", session.id, account.id),
        session_id=session.id,
        account_id=account.id,
        state=last.state.value,
        queue_seq=queue_seq,
        created_at=steps[0].at,
        allocated_at=allocated,
        deadline_at=allocated
        and min(allocated + validity, session.registration_closes_at),
        confirmed_at=next((s.at for s in steps if s.state == S.CONFIRMED), None),
        ended_at=ended and ended.at,
        end_reason=ended and ended.reason,
    )
    db.add(p)
    await db.flush()
    previous: S | None = None
    for step in steps:
        system = step.by_system or step.reason == TransitionReason.PROMOTED
        await record_change(
            db,
            participation_id=p.id,
            from_state=previous,
            to_state=step.state,
            reason_code=step.reason,
            occurred_at=step.at,
            # Simultaneous steps were one operation: a release and its offer.
            correlation_id=stable_id("correlation", session.id, step.at.isoformat()),
            actor_id=None if system else account.id,
        )
        previous = step.state
