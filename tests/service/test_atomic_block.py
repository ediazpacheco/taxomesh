"""``svc.atomic()`` stores the writes of its block together or not at all, on every backend.

A read through the service inside the block comes from storage, so it sees the writes of the block.
When the block ends, the service holds no cached read and no search corpus. The same two facts on a
Django database that two threads share are in ``tests/contrib/django/test_atomic_block.py``.
"""

import threading
from typing import Final

import pytest

from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import Item
from tests.service.conftest import InMemoryRepository

# How long a thread waits for the other one.
WAIT: Final[float] = 10.0

# The keys that each thread of the recipe adds.
KEYS: Final[int] = 20


class Failed(Exception):
    """Raised inside a block to make it fail."""


def _names(service: TaxomeshService) -> list[str]:
    return [item.name for item in service.items.list(enabled=None)]


def test_a_block_that_raises_stores_none_of_its_writes(service: TaxomeshService) -> None:
    kept = service.items.create("kept")

    with pytest.raises(Failed), service.atomic():
        service.items.create("lost")
        service.categories.create("lost too")
        service.items.update(kept, name="renamed")
        raise Failed

    assert _names(service) == _names(TaxomeshService(service.repository)) == ["kept"]
    assert service.categories.list(enabled=None) == ()


def test_a_block_inside_another_takes_back_only_its_own_writes(service: TaxomeshService) -> None:
    with service.atomic():
        service.items.create("outer")
        with pytest.raises(Failed), service.atomic():
            service.items.create("inner")
            raise Failed
        inside = _names(service)

    assert inside == _names(service) == ["outer"]


def test_a_read_inside_the_block_comes_from_storage(service: TaxomeshService) -> None:
    item = service.items.create("shared", metadata={"a": 1})
    assert service.items[item].metadata == {"a": 1}
    TaxomeshService(service.repository).items.update(item, metadata={"a": 1, "theirs": 1})

    with service.atomic():
        read = service.items[item]
        service.items.update(read, metadata={**read.metadata, "mine": 1})

    assert service.items[item].metadata == {"a": 1, "theirs": 1, "mine": 1}


def test_nothing_that_a_failed_block_read_is_served_afterwards(service: TaxomeshService) -> None:
    with pytest.raises(Failed), service.atomic():
        item = service.items.create("Phantom")
        assert service.items[item].name == "Phantom"
        assert [found.name for found in service.items.search("phantom")] == ["Phantom"]
        raise Failed

    assert service.items.get(item) is None
    assert service.items.search("phantom") == ()


def test_a_row_that_another_thread_cached_during_a_failed_block_is_not_served_after_it() -> None:
    # The in-memory store lets a read outside a block see the writes of an open block.
    service = TaxomeshService(InMemoryRepository())
    item = service.items.create("before")
    wrote, cached = threading.Event(), threading.Event()

    def read() -> None:
        wrote.wait(WAIT)
        service.items[item]
        service.items.search("during")
        cached.set()

    reader = threading.Thread(target=read)
    reader.start()
    with pytest.raises(Failed), service.atomic():
        service.items.update(item, name="during")
        wrote.set()
        assert cached.wait(WAIT)
        raise Failed
    reader.join(WAIT)

    assert service.items[item].name == "before"
    assert [found.name for found in service.items.search("before")] == ["before"]


@pytest.mark.parametrize("service", ["in_memory", "json", "yaml"], indirect=True)
def test_two_threads_that_each_change_some_metadata_keys_lose_none(service: TaxomeshService) -> None:
    item = service.items.create("shared")
    failures: list[Exception] = []

    def add_keys(thread: str) -> None:
        try:
            for n in range(KEYS):
                add_key(service, item, f"{thread}{n}")
        except Exception as exc:
            failures.append(exc)

    threads = [threading.Thread(target=add_keys, args=(name,)) for name in "ab"]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)

    assert failures == []
    assert len(service.items[item].metadata) == 2 * KEYS


def add_key(service: TaxomeshService, item: Item, key: str) -> None:
    """Change one metadata key of an item as the Python API guide says to."""
    with service.atomic():
        stored = service.items[item]
        service.items.update(stored, metadata={**stored.metadata, key: 1})
