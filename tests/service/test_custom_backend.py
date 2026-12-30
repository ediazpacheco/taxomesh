"""Tests for custom storage backend support.

Validates that TaxomeshService accepts any Protocol-conforming object without
requiring inheritance from TaxomeshRepositoryBase.
"""

from collections.abc import Callable, Sequence

import pytest

from taxomesh.application.service import TaxomeshService
from taxomesh.ports.repository import (
    TaxomeshLastPlacementRepositoryBase,
    TaxomeshPagedRepositoryBase,
    TaxomeshRepositoryBase,
)
from tests.service.conftest import CountingRepository, InMemoryRepository


def test_in_memory_repository_has_no_taxomesh_base_in_mro() -> None:
    """InMemoryRepository must not inherit from TaxomeshRepositoryBase."""
    mro_names = {cls.__name__ for cls in InMemoryRepository.__mro__}
    assert "TaxomeshRepositoryBase" not in mro_names


def test_service_delegates_writes_to_custom_backend() -> None:
    """Service must store data in the provided backend, not bypass it."""
    repo = InMemoryRepository()
    svc = TaxomeshService(repository=repo)
    item = svc.items.create(name="custom-123", external_id="custom-123")
    assert item.item_id in repo._items
    assert repo._items[item.item_id].external_id == "custom-123"


def test_service_delegates_category_writes_to_custom_backend() -> None:
    repo = InMemoryRepository()
    svc = TaxomeshService(repository=repo)
    cat = svc.categories.create(name="Custom")
    assert cat.category_id in repo._categories


def test_service_delegates_tag_writes_to_custom_backend() -> None:
    repo = InMemoryRepository()
    svc = TaxomeshService(repository=repo)
    tag = svc.tags.create(name="ctag")
    assert tag.tag_id in repo._tags


# ---------------------------------------------------------------------------
# tags.delete and items.place_in call the custom backend
# ---------------------------------------------------------------------------


def test_service_delegates_tags_delete_to_backend() -> None:
    repo = InMemoryRepository()
    svc = TaxomeshService(repository=repo)
    tag = svc.tags.create(name="del")
    svc.tags.delete(tag.tag_id)
    assert tag.tag_id not in repo._tags


def test_service_delegates_place_in_to_backend() -> None:
    repo = InMemoryRepository()
    svc = TaxomeshService(repository=repo)
    item = svc.items.create(name="x", external_id="x")
    cat = svc.categories.create(name="C")
    svc.items.place_in(item.item_id, cat.category_id)
    assert len(repo._item_parent_links) == 1


def test_in_memory_repository_implements_only_the_1_0_port() -> None:
    """The test double has every member of the port, and none of its optional extensions."""
    repo = InMemoryRepository()
    assert isinstance(repo, TaxomeshRepositoryBase)
    assert not isinstance(repo, TaxomeshPagedRepositoryBase)
    assert not isinstance(repo, TaxomeshLastPlacementRepositoryBase)
    assert not hasattr(repo, "list_items_page")
    assert not hasattr(repo, "list_categories_page")


def test_a_backend_of_the_1_0_port_is_a_repository_to_mypy_and_to_the_service() -> None:
    """mypy checks the annotation below, and the service accepts the object."""
    repository: TaxomeshRepositoryBase = InMemoryRepository()
    assert TaxomeshService(repository=repository).repository is repository


def test_a_counter_registered_only_with_the_port_is_not_the_extension() -> None:
    """A class that forwards with ``__getattr__`` is the extension only when it registers with it."""
    counter = CountingRepository(InMemoryRepository())
    assert isinstance(counter, TaxomeshRepositoryBase)
    assert not isinstance(counter, TaxomeshPagedRepositoryBase)


def test_a_service_over_a_backend_of_the_1_0_port_reads_every_page() -> None:
    """Every listing form pages over the 1.0 port, with no keyword that its members do not take."""
    svc = TaxomeshService(repository=InMemoryRepository())
    parent = svc.categories.create("Parent")
    tag = svc.tags.create("t")
    for n in range(5):
        child = svc.categories.create(f"Child {n}")
        svc.categories.add_parent(child, parent)
        item = svc.items.create(f"Item {n}")
        svc.items.place_in(item, child)
        svc.items.place_in(item, parent, sort_index=n)
        svc.items.tag(item, tag)
    listings: list[Callable[..., Sequence[object]]] = [
        svc.items.list,
        lambda **page: svc.items.list(category=parent, **page),
        lambda **page: svc.items.list(category=parent, tag=tag, **page),
        lambda **page: svc.items.list(tag=tag, **page),
        lambda **page: svc.items.list(category=parent, recursive=True, **page),
        svc.categories.list,
        lambda **page: svc.categories.list(parent=parent, **page),
        lambda **page: svc.categories.list(item=item, **page),
    ]
    for listing in listings:
        full = listing()
        assert listing(limit=2, offset=1) == full[1:3]
        assert listing(offset=1) == full[1:]
        assert listing(offset=len(full)) == ()


@pytest.mark.parametrize("member", ["map_item_ids_by_external_id", "map_category_ids_by_external_id"])
def test_a_backend_that_lacks_an_identifier_map_is_refused(member: str) -> None:
    """The two identifier maps are required members of the port, so a backend without one is refused."""
    lacking = type("Lacking", (), {k: v for k, v in vars(InMemoryRepository).items() if k != member})
    with pytest.raises(TypeError, match=r"^repository must implement TaxomeshRepositoryBase, not Lacking$"):
        TaxomeshService(repository=lacking())
    assert callable(getattr(InMemoryRepository(), member))
