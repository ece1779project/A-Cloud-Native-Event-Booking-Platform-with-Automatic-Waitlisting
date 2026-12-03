"""The backup tool end to end: the real image against PostgreSQL 18 and an
S3 server, both started in Docker and removed afterwards.

    docker build -t ticketbooking-backup:dev deploy/backup
    BACKUP_TEST_IMAGE=ticketbooking-backup:dev uv run pytest tests/backup

Without the variable these tests are skipped. They use no cloud account and no
other database.

Design: TECHNICAL_DESIGN.md Section 13.6.
"""

import asyncio
import os
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.config import Settings
from app.db.engine import create_engine, create_session_factory
from tests.factories import make_account, make_held, make_scope, make_waiting

ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("BACKUP_TEST_IMAGE")
pytestmark = pytest.mark.skipif(not IMAGE, reason="BACKUP_TEST_IMAGE is not set")

BUCKET = "test-backups"
ENV = {
    "PGHOST": "postgres",
    "PGUSER": "test",
    "PGPASSWORD": "test-password",
    "PGDATABASE": "booking_test",
    "BACKUP_S3_PROVIDER": "Rclone",
    "BACKUP_S3_ENDPOINT": "http://store:9000",
    "BACKUP_S3_BUCKET": BUCKET,
    "BACKUP_S3_ACCESS_KEY_ID": "test-key",
    "BACKUP_S3_SECRET_ACCESS_KEY": "test-secret-value",
    "BACKUP_PUSHGATEWAY_URL": "http://pushgateway:9091",
}
PREFIX_DIR = f"/data/{BUCKET}/postgres"


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["docker", *args], check=False, capture_output=True, text=True
    )
    if check and result.returncode != 0:
        raise AssertionError(f"docker {args[0]} failed: {result.stderr}")
    return result


class Stack:
    def __init__(self) -> None:
        self.network = f"backup-test-{uuid.uuid4().hex[:8]}"
        self.containers: list[str] = []

    def start(self, alias: str, image: str, *args: str, env=(), ports=()) -> str:
        name = f"{self.network}-{alias}"
        command = ["run", "-d", "--name", name, "--network", self.network]
        command += ["--network-alias", alias]
        for key, value in dict(env).items():
            command += ["-e", f"{key}={value}"]
        for port in ports:
            command += ["-p", f"127.0.0.1::{port}"]
        self.containers.append(name)
        docker(*command, image, *args)
        return name

    def tool(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        command = ["run", "--rm", "--network", self.network]
        for key, value in {**ENV, **env}.items():
            command += ["-e", f"{key}={value}"]
        result = docker(*command, IMAGE, *args, check=False)
        assert ENV["BACKUP_S3_SECRET_ACCESS_KEY"] not in result.stdout + result.stderr
        assert ENV["PGPASSWORD"] not in result.stdout + result.stderr
        return result

    def ok(self, *args: str, **env: str) -> str:
        result = self.tool(*args, **env)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def sql(self, statement: str, database: str = ENV["PGDATABASE"]) -> str:
        return docker(
            "exec", f"{self.network}-postgres", "psql", "-XqAt", "-v",
            "ON_ERROR_STOP=1", "-U", "test", "-d", database, "-c", statement,
        ).stdout.strip()  # fmt: skip

    def store(self, script: str) -> str:
        return docker(
            "exec", f"{self.network}-store", "bash", "-c", script
        ).stdout.strip()

    def databases(self) -> set[str]:
        return set(self.sql("SELECT datname FROM pg_database").split())

    def metric(self, name: str, operation: str) -> float | None:
        text = docker(
            "exec", f"{self.network}-pushgateway", "wget", "-qO-",
            "http://127.0.0.1:9091/metrics",
        ).stdout  # fmt: skip
        for line in text.splitlines():
            if line.startswith(f"{name}{{") and f'operation="{operation}"' in line:
                return float(line.rsplit(" ", 1)[1])
        return None


def _wait_for_postgres(stack: Stack) -> None:
    # Over TCP: the image's first-start server listens on the socket only.
    for _ in range(60):
        ready = docker(
            "exec", f"{stack.network}-postgres", "pg_isready", "-h", "127.0.0.1",
            "-U", "test", check=False,
        )  # fmt: skip
        if ready.returncode == 0:
            return
        time.sleep(0.5)
    raise AssertionError("PostgreSQL did not start")


async def _populate(url: str) -> None:
    engine = create_engine(Settings(_env_file=None, database_url=url))
    async with create_session_factory(engine).begin() as db:
        _, _, session = await make_scope(db, capacity=1)
        await make_held(db, session, await make_account(db))
        for queue_seq in (1, 2, 3):
            await make_waiting(db, session, await make_account(db), queue_seq)
        session.last_queue_seq = 3
    await engine.dispose()


@pytest.fixture(scope="module")
def stack():
    stack = Stack()
    docker("network", "create", stack.network)
    try:
        stack.start(
            "postgres", "postgres:18", ports=["5432"],
            env={"POSTGRES_USER": "test", "POSTGRES_PASSWORD": ENV["PGPASSWORD"],
                 "POSTGRES_DB": ENV["PGDATABASE"]},
        )  # fmt: skip
        stack.start("store", IMAGE, "serve-s3", env=ENV)
        stack.start("pushgateway", "prom/pushgateway:v1.11.2")
        _wait_for_postgres(stack)

        # Before the first migration there is nothing worth keeping.
        refused = stack.tool("backup")
        assert refused.returncode != 0
        assert stack.ok("list") == ""
        assert stack.metric("database_backup_last_run_success", "backup") == 0
        assert stack.metric(
            "database_backup_last_success_timestamp_seconds", "backup"
        ) is None  # fmt: skip

        port = docker("port", f"{stack.network}-postgres", "5432").stdout
        port = port.splitlines()[0].rsplit(":", 1)[1]
        url = (
            f"postgresql+asyncpg://test:{ENV['PGPASSWORD']}@127.0.0.1:{port}"
            f"/{ENV['PGDATABASE']}"
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env={**os.environ, "DATABASE_URL": url},
            check=True,
            capture_output=True,
        )
        asyncio.run(_populate(url))
        yield stack
    finally:
        for name in stack.containers:
            docker("rm", "-f", "-v", name, check=False)
        docker("network", "rm", stack.network, check=False)


@pytest.fixture
def backup(stack) -> str:
    """A fresh, complete backup; the store holds nothing else."""
    stack.store(f"rm -rf {PREFIX_DIR}")
    return stack.ok("backup")


@pytest.fixture
def fresh_db(stack):
    name = f"restored_{uuid.uuid4().hex[:8]}"
    yield name
    stack.sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_restore_reproduces_the_rows_at_backup_time(stack, backup, fresh_db):
    rows = "SELECT id, state, queue_seq, deadline_at FROM participations ORDER BY id"
    at_backup = stack.sql(rows)
    stack.sql("UPDATE accounts SET display_name = 'changed after the backup'")

    stack.ok("restore", backup, fresh_db)

    assert at_backup and stack.sql(rows, fresh_db) == at_backup
    assert stack.sql("SELECT DISTINCT display_name FROM accounts", fresh_db) == (
        "Test User"
    )
    # Guard triggers are live in the copy: history stays append-only.
    with pytest.raises(AssertionError, match="append-only|history|forbid|immutable"):
        stack.sql("DELETE FROM participation_changes", fresh_db)
    stack.sql("UPDATE accounts SET display_name = 'Test User'")


def test_list_show_and_metrics(stack, backup):
    assert stack.ok("list") == backup
    assert f'"name": "{backup}"' in stack.ok("show", "latest")
    assert stack.metric("database_backup_last_run_success", "backup") == 1
    assert stack.metric("database_backup_size_bytes", "backup") > 0
    age = time.time() - stack.metric(
        "database_backup_last_success_timestamp_seconds", "backup"
    )
    assert age < 120


def test_backup_is_one_snapshot_under_concurrent_writes(stack, fresh_db):
    """The manifest and the dump agree although rows change during the run."""
    writer = docker(
        "exec", "-d", f"{stack.network}-postgres", "bash", "-c",
        "for i in $(seq 400); do psql -Xq -U test -d booking_test -c \"UPDATE "
        "accounts SET display_name = 'w$i'\"; done",
    )  # fmt: skip
    assert writer.returncode == 0
    time.sleep(0.5)
    name = stack.ok("backup")
    stack.ok("restore", name, fresh_db)
    assert stack.sql("SELECT min(display_name) FROM accounts", fresh_db)[0] == "w"
    docker("exec", f"{stack.network}-postgres", "pkill", "-f", "seq 400", check=False)
    time.sleep(1)
    stack.sql("UPDATE accounts SET display_name = 'Test User'")


def test_restore_refuses_existing_live_and_invalid_names(stack, backup, fresh_db):
    stack.sql(f"CREATE DATABASE {fresh_db}")
    existing = stack.tool("restore", backup, fresh_db)
    assert existing.returncode != 0 and "already exists" in existing.stderr
    assert fresh_db in stack.databases()

    live = stack.tool("restore", backup, ENV["PGDATABASE"])
    assert live.returncode != 0 and "live database" in live.stderr
    assert stack.tool("restore", backup, 'x"; DROP').returncode != 0
    assert stack.tool("restore", "../../etc", "other_db").returncode != 0


def test_a_corrupt_dump_is_rejected_and_leaves_no_database(stack, backup, fresh_db):
    stack.store(f"printf broken >> {PREFIX_DIR}/{backup}.dump")
    result = stack.tool("restore", backup, fresh_db)
    assert result.returncode != 0 and "checksum mismatch" in result.stderr
    assert fresh_db not in stack.databases()


def test_content_that_differs_from_the_manifest_fails_verification(
    stack, backup, fresh_db
):
    stack.store(f'sed -i \'s/"rows":[0-9]*/"rows":999/\' {PREFIX_DIR}/*.json')
    result = stack.tool("restore", backup, fresh_db)
    assert result.returncode != 0 and "differs from the backup" in result.stderr
    assert fresh_db in stack.databases()  # kept for examination


def test_failed_restore_leaves_no_database(stack, backup, fresh_db):
    """A dump that breaks halfway: valid checksum, invalid archive."""
    stack.store(
        f"cd {PREFIX_DIR} && head -c 2000 {backup}.dump > t && mv t {backup}.dump"
        f" && sum=$(sha256sum < {backup}.dump | cut -d' ' -f1)"
        f' && sed -i "s/\\"sha256\\":\\"[0-9a-f]*/\\"sha256\\":\\"$sum/" *.json'
    )
    result = stack.tool("restore", backup, fresh_db)
    assert result.returncode != 0 and "checksum" not in result.stderr
    assert fresh_db not in stack.databases()


def test_failed_upload_fails_the_run_and_keeps_the_last_success(stack, backup):
    last = stack.metric("database_backup_last_success_timestamp_seconds", "backup")
    result = stack.tool("backup", BACKUP_S3_ACCESS_KEY_ID="wrong-key")
    assert result.returncode != 0
    assert stack.ok("list") == backup
    assert stack.metric("database_backup_last_run_success", "backup") == 0
    assert last == stack.metric(
        "database_backup_last_success_timestamp_seconds", "backup"
    )


def test_unreachable_database_fails_the_run(stack, backup):
    assert stack.tool("backup", PGHOST="nowhere").returncode != 0
    assert stack.ok("list") == backup


def test_a_metrics_outage_does_not_fail_a_good_backup(stack, backup):
    name = stack.ok("backup", BACKUP_PUSHGATEWAY_URL="http://nowhere:1")
    assert name in stack.ok("list")


def test_an_incomplete_upload_is_not_listed(stack, backup):
    later = datetime.now(UTC) + timedelta(days=1)
    stack.store(f"touch {PREFIX_DIR}/{later:%Y%m%dT%H%M%SZ}-abcd.dump")
    assert stack.ok("list") == backup
    stack.ok("drill")  # "latest" is the complete one


def _copy_as_old(stack: Stack, source: str, days: float, suffix: str) -> str:
    name = f"{datetime.now(UTC) - timedelta(days=days):%Y%m%dT%H%M%SZ}-{suffix}"
    stack.store(
        f"cd {PREFIX_DIR} && cp {source}.dump {name}.dump"
        f" && cp {source}.manifest.json {name}.manifest.json"
    )
    return name


def test_retention_removes_only_expired_backups(stack, backup):
    expired = _copy_as_old(stack, backup, 8, "aaaa")
    recent = _copy_as_old(stack, backup, 6, "bbbb")
    orphan = f"{datetime.now(UTC) - timedelta(days=9):%Y%m%dT%H%M%SZ}-cccc"
    stack.store(
        f"touch {PREFIX_DIR}/{orphan}.dump {PREFIX_DIR}/keep-me.txt"
        f" && mkdir -p /data/{BUCKET}/other && touch /data/{BUCKET}/other/x.dump"
    )
    newest = stack.ok("backup", BACKUP_KEEP_MIN="1")
    assert stack.ok("list").split() == [recent, *sorted([backup, newest])]
    files = stack.store(f"ls {PREFIX_DIR}")
    assert expired not in files and orphan not in files
    assert "keep-me.txt" in files
    assert stack.store(f"ls /data/{BUCKET}/other") == "x.dump"


def test_retention_keeps_the_newest_however_old(stack, backup):
    olds = [_copy_as_old(stack, backup, d, "aaaa") for d in (30, 20, 10)]
    newest = stack.ok("backup", BACKUP_KEEP_MIN="4")
    assert stack.ok("list").split() == [*olds[1:], *sorted([backup, newest])]


def test_drill_verifies_and_removes_its_database(stack, backup):
    stack.sql("CREATE DATABASE dbbackup_drill_leftover")
    before = stack.databases() - {"dbbackup_drill_leftover"}
    stack.ok("drill")
    assert stack.databases() == before
    assert stack.metric("database_backup_last_run_success", "drill") == 1

    stack.store(f"printf broken >> {PREFIX_DIR}/{backup}.dump")
    assert stack.tool("drill").returncode != 0
    assert stack.databases() == before
    assert stack.metric("database_backup_last_run_success", "drill") == 0


def test_promote_swaps_the_databases_and_can_be_rolled_back(stack, backup, fresh_db):
    live = ENV["PGDATABASE"]
    stack.sql("UPDATE accounts SET display_name = 'damaged'")
    stack.ok("restore", "latest", fresh_db)
    assert stack.tool("promote", fresh_db).returncode != 0  # needs --yes
    assert stack.tool("promote", "missing_db", "--yes").returncode != 0

    holder = f"{stack.network}-postgres"
    docker("exec", "-d", holder, "psql", "-U", "test", "-d", live, "-c",
           "SELECT pg_sleep(4)")  # fmt: skip
    time.sleep(1)
    busy = stack.tool("promote", fresh_db, "--yes")
    assert busy.returncode != 0 and "still connected" in busy.stderr
    time.sleep(4)

    stack.ok("promote", fresh_db, "--yes")
    assert stack.sql("SELECT DISTINCT display_name FROM accounts") == "Test User"
    replaced = [d for d in stack.databases() if d.startswith(f"{live}_replaced_")]
    assert len(replaced) == 1

    time.sleep(1.1)  # the new name has a resolution of one second
    stack.ok("promote", replaced[0], "--yes")
    assert stack.sql("SELECT DISTINCT display_name FROM accounts") == "damaged"
    stack.sql("UPDATE accounts SET display_name = 'Test User'")
    for name in stack.databases():
        if name.startswith(f"{live}_replaced_"):
            stack.sql(f'DROP DATABASE "{name}"', "postgres")
