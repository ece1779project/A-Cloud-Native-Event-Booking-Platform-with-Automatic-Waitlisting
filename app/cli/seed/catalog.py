"""Seed step 2: events and sessions in every publication and registration
status, owned by two organizers.

Session names repeat the event's topic because "My registrations" shows the
session name.
"""

from datetime import timedelta

from app.cli.seed.context import SeedContext, SessionSpec

KUBERNETES = "Kubernetes in Practice: Hands-on Lab"
LAB_OPEN = "Kubernetes Lab 1: Pods and Services"
LAB_FULL = "Kubernetes Lab 2: Stateful Workloads"
LAB_LATER = "Kubernetes Lab 3: Autoscaling (registration opens later)"
LAB_CANCELLED = "Kubernetes Lab 4: Networking"
LAB_DRAFT = "Kubernetes Lab 5: Security (draft)"

CAREER = "Cloud Career Panel 2027"
PANEL = "Career Panel: Industry Stories"
CLINIC = "Career Panel: Resume Clinic"

OBSERVABILITY = "Observability Workshop: Prometheus and Grafana"
METRICS = "Observability: Metrics Basics"
ALERTING = "Observability: Alerting Clinic"
DASHBOARDS = "Observability: Dashboard Design"

EDGE = "Edge Computing Guest Lecture"
EDGE_TALK = "Edge Computing: Guest Lecture"

# Enough seminars to push the public list past one page of 20.
SEMINARS = (
    "Consensus and Replication",
    "Container Runtime Internals",
    "Cost-Aware Scheduling",
    "Data Privacy in the Cloud",
    "Event-Driven Architecture",
    "Global Load Balancing",
    "Infrastructure as Code",
    "Incident Response Stories",
    "Multi-Tenant Databases",
    "Serverless Patterns",
    "Service Mesh in Production",
    "Storage Systems Today",
    "Stream Processing",
    "Zero-Trust Networking",
)


async def run(ctx: SeedContext) -> None:
    await ctx.ensure_event(
        "organizer_a",
        KUBERNETES,
        "Five lab sections that show every session status: open with seats, full "
        "with a waitlist, not open yet, cancelled, and a draft only its owner and "
        "the administrator can see.",
        "Bahen Centre, Room 3175, Toronto",
        [
            SessionSpec(LAB_OPEN, 12, day=46, hour=10),
            SessionSpec(LAB_FULL, 3, day=47, hour=10),
            SessionSpec(
                LAB_LATER,
                20,
                day=60,
                hour=10,
                opens=timedelta(days=40),
                closes=timedelta(days=55),
            ),
            SessionSpec(LAB_CANCELLED, 10, day=48, hour=14),
            SessionSpec(LAB_DRAFT, 15, day=49, hour=14, draft=True),
        ],
    )
    await ctx.ensure_event(
        "organizer_a",
        CAREER,
        "A large panel with many confirmed seats and a small resume clinic that is "
        "full, with people on hold and on the waitlist.",
        "Myhal Centre Auditorium, Toronto",
        [
            SessionSpec(PANEL, 40, day=50, hour=18, hours=3),
            SessionSpec(CLINIC, 4, day=51, hour=13),
        ],
    )
    await ctx.ensure_event(
        "organizer_b",
        OBSERVABILITY,
        "Three sessions that show open waitlist offers, an expired hold, a declined "
        "offer, and a queue that skipped a disabled account.",
        "Online (Zoom)",
        [
            SessionSpec(METRICS, 2, day=52, hour=9),
            SessionSpec(ALERTING, 8, day=52, hour=13),
            SessionSpec(DASHBOARDS, 1, day=53, hour=9),
        ],
    )
    await ctx.ensure_event(
        "organizer_a",
        EDGE,
        "A guest lecture that its organizer cancelled after people had registered.",
        "Galbraith Building, Room 120, Toronto",
        [SessionSpec(EDGE_TALK, 5, day=54, hour=16)],
    )
    await ctx.ensure_event(
        "organizer_a",
        "Winter Hackathon 2027",
        "An unpublished draft with two sessions, ready to be edited and published.",
        "Myhal Centre, Toronto",
        [
            SessionSpec("Hackathon: Kickoff", 60, day=55, hour=9),
            SessionSpec("Hackathon: Final Demos", 60, day=56, hour=15),
        ],
        publish=False,
    )
    await ctx.ensure_event(
        "organizer_b",
        "Research Poster Night",
        "A draft of Organizer B. Organizer A cannot open it; the administrator can.",
        "Engineering Commons, Toronto",
        [SessionSpec("Poster Night: Evening Session", 30, day=57, hour=18)],
        publish=False,
    )
    for index, topic in enumerate(SEMINARS):
        await ctx.ensure_event(
            "organizer_b",
            f"Cloud Seminar {index + 1:02d}: {topic}",
            f"One-hour seminar on {topic.lower()}. Search for 'seminar' to filter "
            "the list.",
            "Sandford Fleming, Room 1105, Toronto",
            [SessionSpec(f"Seminar: {topic}", 25, day=70 + index, hour=12, hours=1)],
        )
