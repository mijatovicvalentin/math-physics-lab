import os
import secrets
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def postgres_url(free_tcp_port_factory):
    """Use a configured server or start a private, local PostgreSQL cluster."""
    if url := os.environ.get("DATABASE_URL"):
        yield url
        return

    pg_ctl = shutil.which("pg_ctl")
    if not pg_ctl and os.name == "nt":
        installs = Path(os.environ["ProgramFiles"]) / "PostgreSQL"
        pg_ctl = next(installs.glob("*/bin/pg_ctl.exe"), None)
    if not pg_ctl and shutil.which("pg_config"):
        bindir = subprocess.check_output(["pg_config", "--bindir"], text=True).strip()
        pg_ctl = shutil.which("pg_ctl", path=bindir)
    if not pg_ctl:
        pytest.fail("Set DATABASE_URL or install PostgreSQL server tools")

    with TemporaryDirectory(prefix="roundtrip-") as directory:
        root = Path(directory)
        password = secrets.token_hex(24)
        pwfile = root / "password"
        pwfile.write_text(password, encoding="ascii")
        port = free_tcp_port_factory()
        data = root / "data"
        initdb = Path(pg_ctl).with_stem("initdb")
        subprocess.run(
            [
                initdb, "-D", data, "-U", "lab", "-A", "scram-sha-256",
                "--pwfile", pwfile, "--encoding=UTF8", "--locale=C", "--no-sync",
            ],
            check=True,
        )
        ctl = [pg_ctl, "-D", data, "-w"]
        subprocess.run(
            [*ctl, "-l", root / "postgres.log", "-o", f"-h 127.0.0.1 -p {port}", "start"],
            check=True,
        )
        try:
            yield f"postgresql://lab:{password}@127.0.0.1:{port}/postgres"
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True)


@pytest.fixture(scope="module")
def database(postgres_url):
    """Apply all migrations in a fresh schema, isolated from existing rows."""
    schema = f"roundtrip_{uuid4().hex}"
    identifier = sql.Identifier(schema)
    migrations = sorted((ROOT / "db" / "migrations").glob("*.sql"))
    with psycopg.connect(postgres_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            dsn = make_conninfo(postgres_url, options=f"-csearch_path={schema}")
            with pytest.MonkeyPatch.context() as patch:
                patch.setenv("DATABASE_URL", dsn)
                with psycopg.connect(dsn, autocommit=True) as conn:
                    for migration in migrations:
                        conn.execute(migration.read_text(encoding="utf-8"))
                    yield conn
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    from backend.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client
