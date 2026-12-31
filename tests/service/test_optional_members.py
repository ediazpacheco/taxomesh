"""The service finds each optional member of the port by itself.

A repository has an optional member when it has a callable attribute of that name. The service looks
once, when it is built, and uses each member that it finds where a repository without it uses the
fallback. So a backend may have any of the 11 members and lack the others, and a class that gives its
members through ``__getattr__`` has them.

``DjangoRepository`` has the 11 members. ``OnlyRepository`` wraps it and forwards the port and the
optional members that a test names, so each test runs a repository with exactly those.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, get_protocol_members

import pytest

from taxomesh.adapters.repositories.json_repository import JsonRepository
from taxomesh.adapters.repositories.yaml_repository import YamlRepository
from taxomesh.application.optional_members import OptionalMembers
from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import Category, Item
from taxomesh.ports.repository import TaxomeshOptionalRepositoryBase, TaxomeshRepositoryBase
from tests.service.conftest import DJANGO_PARAM, OPTIONAL_MEMBERS, InMemoryRepository, _build_repository

OPTIONAL: Final = OPTIONAL_MEMBERS

# The optional members that the file backends have: the batch writes and the counts.
FILE_MEMBERS: Final = frozenset(
    {"save_item_category_links", "save_category_parent_links", "count_items", "count_categories", "count_tags"}
)


class OnlyRepository:
    """Forward the port, and only the named optional members, of a repository that has all of them.

    It records each call of an optional member.
    """

    def __init__(self, wrapped: TaxomeshRepositoryBase, *members: str) -> None:
        assert set(members) <= OPTIONAL
        self._wrapped = wrapped
        self._members = frozenset(members)
        self.calls: list[str] = []

    # Any: the proxy forwards whatever attribute the wrapped repository has.
    def __getattr__(self, name: str) -> Any:
        if name not in OPTIONAL:
            return getattr(self._wrapped, name)
        if name not in self._members:
            raise AttributeError(name)
        member = getattr(self._wrapped, name)

        # Any: the forwarded member takes and returns whatever the optional member does.
        def recorded(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            return member(*args, **kwargs)

        return recorded


@pytest.fixture(params=[DJANGO_PARAM])
def full(request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
    """Return an empty repository that has every optional member."""
    return _build_repository(request, tmp_path)


class Store:
    """A small store, and services over it with the optional members that a test names."""

    def __init__(self, full: TaxomeshRepositoryBase) -> None:
        self._full = full
        port = self.port()
        self.parent = port.categories.create("Parent")
        self.first = port.categories.create("First")
        self.second = port.categories.create("Second")
        self.items = [port.items.create(name) for name in ("One", "Two", "Three")]
        self.spare = port.items.create("Spare")
        self.loose = port.categories.create("Loose")
        for child in (self.first, self.second):
            port.categories.add_parent(child, self.parent)
        for item in self.items:
            port.items.add_to_category(item, self.first)
        port.items.add_tag(self.items[0], port.tags.create("tag"))

    def port(self) -> TaxomeshService:
        """Return a new service over the port alone, with an empty cache."""
        return TaxomeshService(repository=OnlyRepository(self._full))

    def having(self, *members: str) -> tuple[TaxomeshService, OnlyRepository]:
        """Return a new service over the port and these optional members, and its repository."""
        repository = OnlyRepository(self._full, *members)
        return TaxomeshService(repository=repository), repository


def _names(rows: object) -> list[str]:
    assert isinstance(rows, tuple)
    return [row.name for row in rows if isinstance(row, Category | Item)]


# For each optional member: the call of the service that it serves, and what a service over the port
# alone answers afterwards. The two must agree.
def _reorder_items(svc: TaxomeshService, store: Store) -> object:
    svc.items.reorder(store.first, store.items[::-1])
    return _names(store.port().items.list(category=store.first))


def _reorder_categories(svc: TaxomeshService, store: Store) -> object:
    svc.categories.reorder(store.parent, [store.second, store.first])
    return _names(store.port().categories.list(parent=store.parent))


def _add_item_last(svc: TaxomeshService, store: Store) -> object:
    svc.items.add_to_category(store.spare, store.first)
    return _names(store.port().items.list(category=store.first))


def _add_last(svc: TaxomeshService, store: Store) -> object:
    svc.categories.add_parent(store.loose, store.parent)
    return _names(store.port().categories.list(parent=store.parent))


SERVED: Final[dict[str, tuple[Callable[[TaxomeshService, Store], object], object]]] = {
    "list_items_page": (lambda svc, _: _names(svc.items.list(limit=2)), ["One", "Spare"]),
    "list_categories_page": (lambda svc, _: _names(svc.categories.list(limit=2)), ["First", "Loose"]),
    "list_item_ids_in_categories": (
        lambda svc, store: _names(svc.items.list(category=store.parent, recursive=True, limit=2)),
        ["One", "Two"],
    ),
    "save_item_category_links": (_reorder_items, ["Three", "Two", "One"]),
    "save_category_parent_links": (_reorder_categories, ["Second", "First"]),
    "find_last_item_category_link": (_add_item_last, ["One", "Two", "Three", "Spare"]),
    "find_last_category_parent_link": (_add_last, ["First", "Second", "Loose"]),
    "count_items": (lambda svc, _: svc.items.count(), 4),
    "count_categories": (lambda svc, _: svc.categories.count(), 4),
    "count_tags": (lambda svc, _: len(svc.tags), 1),
    "list_categories_by_name": (lambda svc, _: sorted(_names(svc.categories.list_roots())), ["Loose", "Parent"]),
}


def _found(repository: TaxomeshRepositoryBase) -> dict[str, bool]:
    """Return, for each name that the service looks for, whether it found it on this repository."""
    return {name: has for name, has in vars(OptionalMembers(repository)).items() if name != "repository"}


def test_every_optional_member_has_a_call_that_it_serves() -> None:
    assert set(SERVED) == OPTIONAL


@pytest.mark.parametrize("member", sorted(SERVED))
def test_a_repository_with_one_optional_member_has_it_used(full: TaxomeshRepositoryBase, member: str) -> None:
    """The service calls the one member that the repository has, and answers as on the port alone."""
    serve, expected = SERVED[member]
    store = Store(full)
    without = serve(store.port(), store) if member.startswith(("list_", "count_")) else expected

    svc, repository = store.having(member)
    answer = serve(svc, store)

    assert answer == expected == without
    assert set(repository.calls) == {member}


def test_one_member_of_a_pair_is_used_without_the_other(full: TaxomeshRepositoryBase) -> None:
    """A count of items in storage does not need a count of tags, nor a page of items a page of categories."""
    store = Store(full)
    svc, repository = store.having("count_items", "list_items_page")

    assert svc.items.count() == 4
    assert len(svc.tags) == 1
    assert _names(svc.items.list(limit=1)) == ["One"]
    assert _names(svc.categories.list(limit=1)) == ["First"]
    assert set(repository.calls) == {"count_items", "list_items_page"}


def test_a_repository_of_the_port_alone_has_no_optional_member_called(full: TaxomeshRepositoryBase) -> None:
    store = Store(full)
    svc, repository = store.having()

    for serve, _ in SERVED.values():
        serve(svc, store)
    assert repository.calls == []


def test_an_attribute_that_is_not_callable_is_not_a_member() -> None:
    class Odd(InMemoryRepository):
        count_items = 3

    svc = TaxomeshService(repository=Odd())
    svc.items.create("One")

    assert svc.items.count() == 1
    assert len(svc.items) == 1


def test_the_service_looks_for_exactly_the_members_of_the_protocol(tmp_path: Path) -> None:
    """Each shipped file backend has five of them, and a backend of the port alone has none."""
    assert set(_found(InMemoryRepository())) == OPTIONAL
    assert not any(_found(InMemoryRepository()).values())
    for repository in (YamlRepository(tmp_path / "t.yaml"), JsonRepository(tmp_path / "t.json")):
        assert {name for name, has in _found(repository).items() if has} == FILE_MEMBERS


def test_django_has_every_optional_member(full: TaxomeshRepositoryBase) -> None:
    """mypy checks the annotation below, and the service finds the 11 members."""
    from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

    repository: TaxomeshOptionalRepositoryBase = DjangoRepository()

    assert all(_found(DjangoRepository()).values())
    assert repository is not None


def test_the_protocol_of_the_optional_members_is_not_for_isinstance() -> None:
    """``isinstance`` would ask for the 11 members together, which the service never does."""
    with pytest.raises(TypeError, match="runtime_checkable"):
        isinstance(InMemoryRepository(), TaxomeshOptionalRepositoryBase)  # type: ignore[misc]


def test_the_optional_members_have_names_that_say_what_they_return() -> None:
    """Two members were named with a participle: ``list_placed_item_ids`` and ``list_categories_named``."""
    declared = get_protocol_members(TaxomeshOptionalRepositoryBase)

    assert {"list_item_ids_in_categories", "list_categories_by_name"} <= declared
    assert not {"list_placed_item_ids", "list_categories_named"} & declared


def test_an_optional_member_under_its_old_name_is_not_called(full: TaxomeshRepositoryBase) -> None:
    """The service finds a member by its name, so a backend that kept an old name is served by the fallback."""
    store = Store(full)

    class Old(OnlyRepository):
        # Any: the two members stand in for the old names, whatever their arguments.
        def list_placed_item_ids(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("called under its old name")

        def list_categories_named(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("called under its old name")

    repository = Old(full)
    svc = TaxomeshService(repository=repository)

    assert _names(svc.items.list(category=store.parent, recursive=True, limit=2)) == ["One", "Two"]
    assert sorted(_names(svc.categories.list_roots())) == ["Loose", "Parent"]
    assert repository.calls == []
