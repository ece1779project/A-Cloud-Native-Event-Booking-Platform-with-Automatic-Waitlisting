"""Demonstration data for graders: ``python -m app.cli.seed <step>``.

One module per step, run in this order by ``all``:

- ``accounts``: five sign-in accounts and the background guests.
- ``catalog``: events and sessions in every status.
- ``registrations``: participations in every active state, plus terminal ones.
- ``history``: ended and closed events with a backdated past.
- ``playground``: small sessions prepared for live demonstrations.

The steps call the same services as the API, so seeded rows pass the same
locks, checks, history and audit rules as real ones. Only ``history`` and one
expired hold are inserted directly, because their times lie in the past.

Every step can be repeated: events are found by owner and title, and commands
use request IDs derived from their inputs, so a repeat replays stored receipts.
"""
