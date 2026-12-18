"""Pytest session setup: spin up an ephemeral ParadeDB container matching dev."""

from __future__ import annotations

import os

from django.conf import settings
import psycopg
import pytest


@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    if os.environ.get("TEST_SQLITE") == "1" or os.environ.get("TEST_DATABASE_URL"):
        yield
        return

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("paradedb/paradedb:0.28.0-pg18", driver=None) as pg:
        host = pg.get_container_host_ip()
        port = int(pg.get_exposed_port(5432))
        user = pg.username
        password = pg.password
        dbname = pg.dbname

        # Ensure pg_search is enabled in template1 so Django's test_<db> inherits it.
        with psycopg.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            dbname="template1",
            autocommit=True,
        ) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS pg_search;")

        from django.db import connections

        settings.DATABASES["default"] = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": dbname,
            "USER": user,
            "PASSWORD": password,
            "HOST": host,
            "PORT": str(port),
        }
        connections.close_all()
        connections.__dict__.pop("settings", None)
        if hasattr(connections._connections, "default"):
            delattr(connections._connections, "default")
        yield
