"""The databases that a helper process of the Django tests builds for itself.

A race needs a database that makes a second writer wait, which SQLite in memory does not. Each helper
therefore configures Django with databases of its own: SQLite files in its directory or, when the
suite runs on PostgreSQL, new databases on that server, which it drops at its exit.
"""

import atexit
import os
from pathlib import Path
from typing import Any

from tests.django_settings import DATABASES

# Any: what Django's DATABASES setting holds for one alias.
type Database = dict[str, Any]


def own_databases(directory: Path, *aliases: str, sqlite_options: dict[str, str] | None = None) -> dict[str, Database]:
    """Return the ``DATABASES`` of a helper: a database of its own for each alias, on the suite's backend.

    Args:
        directory: The helper's own directory, where an SQLite file goes.
        aliases: The aliases of the databases.
        sqlite_options: The ``OPTIONS`` of a database on SQLite. PostgreSQL has no use for them.
    """
    suite = DATABASES["default"]
    if suite["ENGINE"] == "django.db.backends.sqlite3":
        options = {"OPTIONS": sqlite_options or {}}
        return {alias: {**suite, **options, "NAME": str(directory / f"{alias}.sqlite3")} for alias in aliases}
    databases = {alias: {**suite, "NAME": f"{suite['NAME']}_{os.getpid()}_{alias}"} for alias in aliases}
    names = [database["NAME"] for database in databases.values()]
    _on_the_server(*(f'CREATE DATABASE "{name}"' for name in names))
    atexit.register(_on_the_server, *(f'DROP DATABASE "{name}" WITH (FORCE)' for name in names))
    return databases


def _on_the_server(*statements: str) -> None:
    """Run each statement on the PostgreSQL server, outside any database of the suite."""
    import psycopg  # noqa: PLC0415 - a run on SQLite does not need it

    with psycopg.connect(dbname="postgres", autocommit=True) as connection:
        for statement in statements:
            connection.execute(statement.encode())
