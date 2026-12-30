"""Tests for custom storage backend support.

Validates that TaxomeshService accepts any Protocol-conforming object without
requiring inheritance from TaxomeshRepositoryBase.
"""

from collections.abc import Callable, Sequence
from uuid import UUID

import pytest

from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import Category, Item
from taxomesh.ports.repository import (
    TaxomeshCountRepositoryBase,
    TaxomeshItemIdsRepositoryBase,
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
    assert not isinstance(repo, TaxomeshItemIdsRepositoryBase)
    assert not isinstance(repo, TaxomeshLastPlacementRepositoryBase)
    assert not isinstance(repo, TaxomeshCountRepositoryBase)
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


class PagedOnlyRepository(InMemoryRepository):
    """A backend with the page extension and without the identifier one, as a backend for 1.1 is."""

    def __init__(self) -> None:
        super().__init__()
        self.pages = 0

    def list_items_page(
        self,
        *,
        category_id: UUID | None = None,
        tag_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> Sequence[Item]:
        assert category_id is None and tag_id is None  # the one form that the test below reads
        self.pages += 1
        return self.list_items(enabled=enabled)[slice(offset, None if limit is None else offset + limit)]

    def list_categories_page(
        self,
        *,
        parent_category_id: UUID | None = None,
        item_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> Sequence[Category]:
        raise NotImplementedError


class ItemIdsOnlyRepository(InMemoryRepository):
    """A backend with the identifier extension and without the page one."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[list[UUID]] = []

    def list_placed_item_ids(self, category_ids: Sequence[UUID], *, enabled: bool | None = True) -> Sequence[UUID]:
        self.asked.append(list(category_ids))
        placed = [
            link.item_id
            for category_id in category_ids
            for link in sorted(
                self.list_item_parent_links(category_ids=[category_id]), key=lambda lnk: (lnk.sort_index, lnk.item_id)
            )
        ]
        kept = self.map_items_by_id(set(placed), enabled=enabled)
        return [item_id for item_id in dict.fromkeys(placed) if item_id in kept]


def _nested(svc: TaxomeshService) -> tuple[Category, Category]:
    """Store five items in a category and its child, one of them in both, and return the two categories."""
    parent = svc.categories.create("Parent")
    child = svc.categories.create("Child")
    svc.categories.add_parent(child, parent)
    items = [svc.items.create(f"Item {n}") for n in range(5)]
    for item in items[:3]:
        svc.items.place_in(item, child)
    for item in items[2:]:
        svc.items.place_in(item, parent)
    return parent, child


def test_a_backend_with_only_the_page_extension_keeps_it_and_slices_the_recursive_listing() -> None:
    repo = PagedOnlyRepository()
    svc = TaxomeshService(repository=repo)
    parent, _ = _nested(svc)
    assert isinstance(repo, TaxomeshPagedRepositoryBase)
    assert not isinstance(repo, TaxomeshItemIdsRepositoryBase)

    assert svc.items.list(limit=2, offset=1) == svc.items.list()[1:3]
    assert repo.pages == 1
    full = svc.items.list(category=parent, recursive=True)
    assert len(full) == 5
    assert svc.items.list(category=parent, recursive=True, limit=2, offset=1) == full[1:3]


def test_a_backend_with_only_the_identifier_extension_orders_the_recursive_page() -> None:
    repo = ItemIdsOnlyRepository()
    svc = TaxomeshService(repository=repo)
    parent, child = _nested(svc)
    assert isinstance(repo, TaxomeshItemIdsRepositoryBase)
    assert not isinstance(repo, TaxomeshPagedRepositoryBase)

    full = svc.items.list(category=parent, recursive=True)
    assert repo.asked == []  # a listing with no page does not call the member
    assert svc.items.list(category=parent, recursive=True, limit=2, offset=2) == full[2:4]
    assert repo.asked == [[parent.category_id, child.category_id]]


@pytest.mark.parametrize("member", ["map_item_ids_by_external_id", "map_category_ids_by_external_id"])
def test_a_backend_that_lacks_an_identifier_map_is_refused(member: str) -> None:
    """The two identifier maps are required members of the port, so a backend without one is refused."""
    lacking = type("Lacking", (), {k: v for k, v in vars(InMemoryRepository).items() if k != member})
    with pytest.raises(TypeError, match=r"^repository must implement TaxomeshRepositoryBase, not Lacking$"):
        TaxomeshService(repository=lacking())
    assert callable(getattr(InMemoryRepository(), member))
