"""Run ``svc.atomic()`` blocks on a Django database that two threads share, and print what they leave as JSON.

``python -m tests.contrib.django._atomic_block <directory>`` builds one SQLite database, a file in
``<directory>``, and migrates it. It runs in a process of its own: the suite's test database is
SQLite in memory, which refuses a second writer at once instead of making it wait.

- ``cached during the block``: thread A updates an item inside its block; thread B, which shares the
  service, reads the item before A's block ends, so it reads the row as it was; A's block commits,
  and A reads the item.
- ``recipe``: two threads each add their own metadata keys to one item, one key in each block.
"""

import json
import sys
import threading
from pathlib import Path
from typing import Final

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connections

from taxomesh.adapters.repositories.django_repository import DjangoRepository
from taxomesh.application.service import TaxomeshService
from tests.service.test_atomic_block import KEYS, add_key

# How long a thread waits for the other one.
WAIT: Final[float] = 10.0


def _configure(directory: Path) -> None:
    settings.configure(
        INSTALLED_APPS=["django.contrib.contenttypes", "taxomesh.contrib.django"],
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": str(directory / "taxomesh.sqlite3"),
                "OPTIONS": {"transaction_mode": "IMMEDIATE"},
            }
        },
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        USE_TZ=True,
    )
    django.setup()
    call_command("migrate", verbosity=0)


def cached_during_the_block() -> dict[str, object]:
    """What a service serves after a block during which another thread read a row that the block changed."""
    svc = TaxomeshService(DjangoRepository())
    item = svc.items.create("before")
    wrote, cached = threading.Event(), threading.Event()
    seen: dict[str, object] = {}

    def read() -> None:
        wrote.wait(WAIT)
        seen["B during the block"] = svc.items[item].name
        seen["B found during the block"] = [found.name for found in svc.items.search("before")]
        connections.close_all()
        cached.set()

    reader = threading.Thread(target=read)
    reader.start()
    with svc.atomic():
        svc.items.update(item, name="after")
        wrote.set()
        cached.wait(WAIT)
    reader.join(WAIT)
    seen["A after the block"] = svc.items[item].name
    seen["A found after the block"] = [found.name for found in svc.items.search("after")]
    return seen


def recipe() -> dict[str, object]:
    """How many metadata keys an item holds after two threads each added their own."""
    svc = TaxomeshService(DjangoRepository())
    item = svc.items.create("shared")
    failures: list[str] = []

    def add_keys(thread: str) -> None:
        try:
            for n in range(KEYS):
                add_key(svc, item, f"{thread}{n}")
        except Exception as exc:
            failures.append(repr(exc))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=add_keys, args=(name,)) for name in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    return {"failures": failures, "keys": len(svc.items[item].metadata)}


def main(directory: str) -> None:
    _configure(Path(directory))
    cases = {"cached during the block": cached_during_the_block, "recipe": recipe}
    print(json.dumps({name: case() for name, case in cases.items()}))


if __name__ == "__main__":
    main(*sys.argv[1:])
