"""Build two services at the same moment on a Django database that holds no implicit root, and print the outcomes.

``python -m tests.contrib.django._root_race <directory>`` builds two databases of its own, ``default``
and ``other``, and migrates both. On each alias it deletes the implicit root that the migrations stored,
runs the forced schedule of ``tests/service/_root_race.py`` with two ``DjangoRepository`` on that alias,
and then the natural race ``ROUNDS`` times, each round on a store with no root. Then it checks that a
block that waited for the first root keeps out the next block. Each thread opens a connection of its own
and closes it at its end. It runs in a process of its own: the suite's test database can be SQLite in
memory, which refuses a second writer at once instead of making it wait. It prints one JSON object, by
alias.
"""

import json
import sys
from collections import Counter
from pathlib import Path
from threading import Event, Thread
from time import sleep
from typing import Final

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connections

from taxomesh.adapters.repositories.django_repository import DjangoRepository
from taxomesh.domain.constants import ROOT_CATEGORY_NAME
from taxomesh.domain.models import Category
from tests.contrib.django._database import own_databases
from tests.service._root_race import race_naturally, start_together

ALIASES: Final[tuple[str, ...]] = ("default", "other")

# How many times the natural race runs on each alias.
ROUNDS: Final[int] = 20

# The seconds that a thread gets to reach a lock, and the longest wait for another thread.
PAUSE: Final[float] = 0.3
WAIT: Final[float] = 10


def _configure(directory: Path) -> None:
    settings.configure(
        INSTALLED_APPS=["django.contrib.contenttypes", "taxomesh.contrib.django"],
        DATABASES=own_databases(directory, *ALIASES),
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        USE_TZ=True,
    )
    django.setup()
    for alias in ALIASES:
        call_command("migrate", database=alias, verbosity=0)


def _empty(alias: str) -> None:
    """Delete every row of the alias's store, the implicit root included."""
    call_command("flush", database=alias, interactive=False, verbosity=0)


def _next_block_waits(alias: str) -> bool:
    """Return whether a block that waited while the root was stored keeps out the block that comes after it."""
    _empty(alias)
    repository = DjangoRepository(alias)
    waiter_inside, waiter_may_end, next_inside = Event(), Event(), Event()

    def waiter() -> None:
        with DjangoRepository(alias).atomic():
            waiter_inside.set()
            waiter_may_end.wait(WAIT)
        connections.close_all()

    def next_block() -> None:
        with DjangoRepository(alias).atomic():
            next_inside.set()
        connections.close_all()

    threads = [Thread(target=waiter), Thread(target=next_block)]
    with repository.atomic():
        repository.save_category(Category(name=ROOT_CATEGORY_NAME))
        threads[0].start()
        sleep(PAUSE)  # the waiter reaches the lock while the root is not committed
    assert waiter_inside.wait(WAIT)
    threads[1].start()
    kept_out = not next_inside.wait(PAUSE)
    waiter_may_end.set()
    for thread in threads:
        thread.join(WAIT)
    return kept_out and next_inside.is_set()


def _race(alias: str) -> dict[str, object]:
    _empty(alias)
    forced = start_together(
        DjangoRepository, lambda: DjangoRepository(alias), lambda: DjangoRepository(alias), connections.close_all
    )
    natural: Counter[str] = Counter()
    for _ in range(ROUNDS):
        _empty(alias)
        natural[race_naturally(lambda: DjangoRepository(alias), connections.close_all)] += 1
    return {"forced": forced, "natural": dict(natural), "next block waits": _next_block_waits(alias)}


def main(directory: str) -> None:
    _configure(Path(directory))
    print(json.dumps({alias: _race(alias) for alias in ALIASES}))


if __name__ == "__main__":
    main(*sys.argv[1:])
