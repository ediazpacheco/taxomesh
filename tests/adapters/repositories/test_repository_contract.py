"""The repository port's contract, asserted once for all four implementations.

Every test runs on the in-memory test double, ``JsonRepository``, ``YamlRepository`` and
``DjangoRepository``, and talks to the port directly, with no service in between. A link is always
saved between stored rows, since Django's foreign keys refuse any other.

What a single implementation adds, such as a file's format or a database's query count, is tested
beside that implementation: ``test_file_repositories.py`` for the two file stores, and
``tests/contrib/django/`` for Django.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Literal, Protocol, TypeGuard
from uuid import UUID

import pytest

from taxomesh.domain.constants import ROOT_CATEGORY_NAME
from taxomesh.domain.models import (
    Category,
    CategoryParentLink,
    Item,
    ItemCategoryLink,
    ItemRelationLink,
    ItemTagLink,
    Tag,
)
from taxomesh.exceptions import TaxomeshDuplicateExternalIdError
from taxomesh.ports.repository import TaxomeshOptionalRepositoryBase, TaxomeshRepositoryBase
from tests.service.conftest import BACKEND_PARAMS, DJANGO_PARAM, _build_repository


class _FullRepository(TaxomeshRepositoryBase, TaxomeshOptionalRepositoryBase, Protocol):
    """The port and its optional members, to type a repository in a test that calls both."""


def _has(repo: TaxomeshRepositoryBase, *members: str) -> TypeGuard[_FullRepository]:
    """Return whether the repository has each of these optional members, as the service asks."""
    return all(callable(getattr(repo, member, None)) for member in members)


@pytest.fixture(params=BACKEND_PARAMS)
def repo(request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
    """A fresh, empty repository of each implementation."""
    repository: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
    return repository


class _Failed(Exception):
    """Raised inside a block to make it fail."""


def _uuid(n: int) -> UUID:
    """A fixed identifier whose string form sorts in the numeric order of ``n``."""
    return UUID(int=n)


def _category(n: int, *, name: str = "", enabled: bool = True, external_id: str | None = None) -> Category:
    return Category(category_id=_uuid(n), name=name or f"cat-{n:03d}", enabled=enabled, external_id=external_id)


def _item(n: int, *, name: str = "", enabled: bool = True, external_id: str | None = None) -> Item:
    return Item(item_id=_uuid(n), name=name or f"item-{n:03d}", enabled=enabled, external_id=external_id)


def _store_categories(repo: TaxomeshRepositoryBase, *numbers: int) -> None:
    for n in numbers:
        repo.save_category(_category(n))


def _store_items(repo: TaxomeshRepositoryBase, *numbers: int) -> None:
    for n in numbers:
        repo.save_item(_item(n))


# ---------------------------------------------------------------------------
# Rows: save, find, list, delete
# ---------------------------------------------------------------------------


class TestCategories:
    """``save_category``, ``get_category_by_id``, ``list_categories`` and ``delete_category``."""

    def test_a_saved_category_is_found(self, repo: TaxomeshRepositoryBase) -> None:
        stored = repo.save_category(
            Category(category_id=_uuid(1), name="Books", description="All books", slug="books")
        )
        assert repo.get_category_by_id(_uuid(1)) == stored
        assert (stored.name, stored.description, stored.slug) == ("Books", "All books", "books")

    def test_get_answers_none_for_an_unknown_category(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.get_category_by_id(_uuid(1)) is None

    def test_saving_again_replaces_the_row(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1, name="Original"))
        repo.save_category(_category(1, name="Updated"))
        assert [c.name for c in repo.list_categories()] == ["Updated"]

    def test_list_holds_every_category(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        assert {c.category_id for c in repo.list_categories()} == {_uuid(1), _uuid(2)}

    def test_list_of_an_empty_store_is_empty(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_categories() == []

    def test_delete_answers_true_and_the_row_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1)
        assert repo.delete_category(_uuid(1)) is True
        assert repo.get_category_by_id(_uuid(1)) is None

    def test_delete_answers_false_for_an_unknown_category(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.delete_category(_uuid(1)) is False


class TestItems:
    """``save_item``, ``get_item_by_id``, ``list_items`` and ``delete_item``."""

    def test_a_saved_item_is_found(self, repo: TaxomeshRepositoryBase) -> None:
        stored = repo.save_item(Item(item_id=_uuid(1), name="Lion", external_id="lion", slug="lion"))
        assert repo.get_item_by_id(_uuid(1)) == stored
        assert (stored.name, stored.external_id, stored.slug) == ("Lion", "lion", "lion")

    def test_get_answers_none_for_an_unknown_item(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.get_item_by_id(_uuid(1)) is None

    def test_saving_again_replaces_the_row(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(_item(1, name="Original"))
        repo.save_item(_item(1, name="Updated"))
        assert [i.name for i in repo.list_items()] == ["Updated"]

    def test_list_holds_every_item(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2)
        assert {i.item_id for i in repo.list_items()} == {_uuid(1), _uuid(2)}

    def test_list_of_an_empty_store_is_empty(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_items() == []

    def test_delete_answers_true_and_the_row_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1)
        assert repo.delete_item(_uuid(1)) is True
        assert repo.get_item_by_id(_uuid(1)) is None

    def test_delete_answers_false_for_an_unknown_item(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.delete_item(_uuid(1)) is False


class TestTags:
    """``save_tag``, ``get_tag_by_id``, ``list_tags``, ``get_many_tags_by_id`` and ``delete_tag``."""

    def test_a_saved_tag_is_found(self, repo: TaxomeshRepositoryBase) -> None:
        tag = Tag(tag_id=_uuid(1), name="fiction")
        repo.save_tag(tag)
        assert repo.get_tag_by_id(_uuid(1)) == tag

    def test_get_answers_none_for_an_unknown_tag(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.get_tag_by_id(_uuid(1)) is None

    def test_list_holds_every_tag(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_tag(Tag(tag_id=_uuid(1), name="a"))
        repo.save_tag(Tag(tag_id=_uuid(2), name="b"))
        assert {t.tag_id for t in repo.list_tags()} == {_uuid(1), _uuid(2)}

    def test_list_of_an_empty_store_is_empty(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_tags() == []

    def test_delete_answers_true_and_the_row_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_tag(Tag(tag_id=_uuid(1), name="bye"))
        assert repo.delete_tag(_uuid(1)) is True
        assert repo.get_tag_by_id(_uuid(1)) is None

    def test_delete_answers_false_for_an_unknown_tag(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.delete_tag(_uuid(1)) is False

    def test_map_by_id_holds_the_found_subset(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_tag(Tag(tag_id=_uuid(1), name="a"))
        repo.save_tag(Tag(tag_id=_uuid(2), name="b"))
        found = repo.get_many_tags_by_id([_uuid(1), _uuid(99)])
        assert {key: tag.name for key, tag in found.items()} == {_uuid(1): "a"}
        assert not repo.get_many_tags_by_id([])


class TestListingOrder:
    """``list_categories`` and ``list_items`` order by name, then by identifier."""

    def test_categories_by_name(self, repo: TaxomeshRepositoryBase) -> None:
        for n, name in enumerate(("Zebra", "Alpha", "Mango"), start=1):
            repo.save_category(_category(n, name=name))
        assert [c.name for c in repo.list_categories()] == ["Alpha", "Mango", "Zebra"]

    def test_categories_with_one_name_by_identifier(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(2, name="Same"))
        repo.save_category(_category(1, name="Same"))
        assert [c.category_id for c in repo.list_categories()] == [_uuid(1), _uuid(2)]

    def test_capitals_sort_before_lower_case(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1, name="banana"))
        repo.save_category(_category(2, name="Apple"))
        assert [c.name for c in repo.list_categories()] == ["Apple", "banana"]

    def test_items_by_name(self, repo: TaxomeshRepositoryBase) -> None:
        for n, name in enumerate(("Zeta", "Alpha", "Mu"), start=1):
            repo.save_item(_item(n, name=name))
        assert [i.name for i in repo.list_items()] == ["Alpha", "Mu", "Zeta"]

    def test_items_with_one_name_by_identifier(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(_item(2, name="Same"))
        repo.save_item(_item(1, name="Same"))
        assert [i.item_id for i in repo.list_items()] == [_uuid(1), _uuid(2)]


class TestEnabledFilter:
    """``list_categories`` and ``list_items`` filter by ``enabled``, which defaults to ``True``."""

    @pytest.fixture
    def stored(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        repo.save_category(_category(1, enabled=True))
        repo.save_category(_category(2, enabled=False))
        repo.save_item(_item(1, enabled=True))
        repo.save_item(_item(2, enabled=False))
        return repo

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, {1}), (False, {2}), (None, {1, 2})],
        ids=["true", "false", "none"],
    )
    def test_categories(self, stored: TaxomeshRepositoryBase, enabled: bool | None, expected: set[int]) -> None:
        assert {c.category_id for c in stored.list_categories(enabled=enabled)} == {_uuid(n) for n in expected}

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, {1}), (False, {2}), (None, {1, 2})],
        ids=["true", "false", "none"],
    )
    def test_items(self, stored: TaxomeshRepositoryBase, enabled: bool | None, expected: set[int]) -> None:
        assert {i.item_id for i in stored.list_items(enabled=enabled)} == {_uuid(n) for n in expected}

    def test_the_default_keeps_the_enabled_rows(self, stored: TaxomeshRepositoryBase) -> None:
        assert [c.category_id for c in stored.list_categories()] == [_uuid(1)]
        assert [i.item_id for i in stored.list_items()] == [_uuid(1)]


# ---------------------------------------------------------------------------
# Lookups by slug and by external id
# ---------------------------------------------------------------------------


class TestSlugLookups:
    """``get_category_by_slug`` and ``get_item_by_slug``."""

    def test_a_category_is_found_by_its_slug(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(Category(category_id=_uuid(1), name="Books", slug="books"))
        found = repo.get_category_by_slug("books")
        assert found is not None
        assert found.category_id == _uuid(1)

    def test_an_item_is_found_by_its_slug(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(Item(item_id=_uuid(1), name="Item", slug="my-item"))
        found = repo.get_item_by_slug("my-item")
        assert found is not None
        assert found.item_id == _uuid(1)

    def test_an_unknown_slug_finds_nothing(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.get_category_by_slug("nonexistent") is None
        assert repo.get_item_by_slug("nonexistent") is None


class TestExternalIds:
    """``get_*_by_external_id``, and an external id held by one row only."""

    def test_a_category_is_found_by_its_external_id(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1, external_id="solo"))
        found = repo.get_category_by_external_id("solo")
        assert found is not None
        assert found.category_id == _uuid(1)

    def test_an_item_is_found_by_its_external_id(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(_item(1, external_id="solo"))
        found = repo.get_item_by_external_id("solo")
        assert found is not None
        assert found.item_id == _uuid(1)

    def test_an_unknown_external_id_finds_nothing(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.get_category_by_external_id("nonexistent") is None
        assert repo.get_item_by_external_id("nonexistent") is None

    def test_a_missing_external_id_is_stored_as_none(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1))
        repo.save_item(_item(1))
        stored_category = repo.get_category_by_id(_uuid(1))
        stored_item = repo.get_item_by_id(_uuid(1))
        assert stored_category is not None
        assert stored_item is not None
        assert (stored_category.external_id, stored_item.external_id) == (None, None)

    def test_a_second_category_with_the_external_id_is_refused(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1, external_id="taken"))
        message = "External id 'taken' is already used by another category"
        with pytest.raises(TaxomeshDuplicateExternalIdError, match=re.escape(message)):
            repo.save_category(_category(2, external_id="taken"))

    def test_a_second_item_with_the_external_id_is_refused(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(_item(1, external_id="taken"))
        message = "External id 'taken' is already used by another item"
        with pytest.raises(TaxomeshDuplicateExternalIdError, match=re.escape(message)):
            repo.save_item(_item(2, external_id="taken"))

    def test_saving_the_holder_again_keeps_its_external_id(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(_category(1, name="Original", external_id="kept"))
        repo.save_item(_item(1, name="Original", external_id="kept"))
        repo.save_category(_category(1, name="Updated", external_id="kept"))
        repo.save_item(_item(1, name="Updated", external_id="kept"))
        stored_category = repo.get_category_by_id(_uuid(1))
        stored_item = repo.get_item_by_id(_uuid(1))
        assert stored_category is not None
        assert stored_item is not None
        assert (stored_category.name, stored_item.name) == ("Updated", "Updated")

    def test_rows_without_an_external_id_never_conflict(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        _store_items(repo, 1, 2)
        assert len(repo.list_categories()) == 2
        assert len(repo.list_items()) == 2


class TestBulkExternalIdLookups:
    """``get_many_categories_by_external_id`` and ``get_many_items_by_external_id``, keyed by external id."""

    @pytest.fixture
    def stored(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        repo.save_category(_category(1, external_id="a"))
        repo.save_category(_category(2, external_id="b", enabled=False))
        repo.save_item(_item(1, external_id="a"))
        repo.save_item(_item(2, external_id="b", enabled=False))
        return repo

    def test_every_found_row_is_keyed_by_its_external_id(self, stored: TaxomeshRepositoryBase) -> None:
        categories = stored.get_many_categories_by_external_id(["a", "b"])
        items = stored.get_many_items_by_external_id(["a", "b"])
        assert {key: c.category_id for key, c in categories.items()} == {"a": _uuid(1), "b": _uuid(2)}
        assert {key: i.item_id for key, i in items.items()} == {"a": _uuid(1), "b": _uuid(2)}

    def test_an_unknown_external_id_is_absent(self, stored: TaxomeshRepositoryBase) -> None:
        assert set(stored.get_many_categories_by_external_id(["a", "missing"])) == {"a"}
        assert set(stored.get_many_items_by_external_id(["a", "missing"])) == {"a"}
        assert stored.get_many_items_by_external_id(["missing", "also-missing"]) == {}

    def test_a_repeated_external_id_gives_one_key(self, stored: TaxomeshRepositoryBase) -> None:
        assert set(stored.get_many_categories_by_external_id(["a", "a"])) == {"a"}
        assert set(stored.get_many_items_by_external_id(["a", "a"])) == {"a"}

    def test_values_are_matched_exactly_so_blanks_find_nothing(self, stored: TaxomeshRepositoryBase) -> None:
        assert set(stored.get_many_categories_by_external_id(["a", "", "   "])) == {"a"}
        assert set(stored.get_many_items_by_external_id(["a", "", "   "])) == {"a"}

    def test_no_external_id_gives_an_empty_map(self, stored: TaxomeshRepositoryBase) -> None:
        assert stored.get_many_categories_by_external_id([]) == {}
        assert stored.get_many_items_by_external_id([]) == {}

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, {"a"}), (False, {"b"}), (None, {"a", "b"})],
        ids=["true", "false", "none"],
    )
    def test_the_enabled_filter(
        self, stored: TaxomeshRepositoryBase, enabled: bool | None, expected: set[str]
    ) -> None:
        assert set(stored.get_many_categories_by_external_id(["a", "b"], enabled=enabled)) == expected
        assert set(stored.get_many_items_by_external_id(["a", "b"], enabled=enabled)) == expected


class TestBulkSlugLookups:
    """``get_many_categories_by_slug`` and ``get_many_items_by_slug``, keyed by slug."""

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, {"a": 1}), (False, {"b": 2}), (None, {"a": 1, "b": 2})],
        ids=["true", "false", "none"],
    )
    def test_each_found_row_is_keyed_by_its_slug(
        self, repo: TaxomeshRepositoryBase, enabled: bool | None, expected: dict[str, int]
    ) -> None:
        for n, slug, state in ((1, "a", True), (2, "b", False), (3, "", True), (4, "d", True)):
            repo.save_category(_category(n, enabled=state).model_copy(update={"slug": slug}))
            repo.save_item(_item(n, enabled=state).model_copy(update={"slug": slug}))
        slugs = ["b", "a", "missing"]
        ids = {slug: _uuid(n) for slug, n in expected.items()}
        categories = repo.get_many_categories_by_slug(slugs, enabled=enabled)
        items = repo.get_many_items_by_slug(slugs, enabled=enabled)
        assert {slug: row.category_id for slug, row in categories.items()} == ids
        assert {slug: row.item_id for slug, row in items.items()} == ids
        assert repo.get_many_categories_by_slug([]) == {} and repo.get_many_items_by_slug([]) == {}


type IdentifierMap = Callable[..., Mapping[str, UUID]]


class TestIdentifierMaps:
    """``get_many_item_ids_by_external_id`` and its category sibling: identifiers, keyed by external id.

    Each answer is checked against a reference built from the stored rows: the identifier of each
    row whose external id is one of the keys, as written, and that the ``enabled`` filter keeps.
    """

    KEYS = ("a", "b", " a", "", "zz")
    ROOT = _uuid(90)

    @pytest.fixture
    def stored(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        rows = [(1, "a", True), (2, "b", False), (3, None, True), (4, " a", True), (5, "", True)]
        for n, external_id, enabled in rows:
            repo.save_item(_item(n, enabled=enabled, external_id=external_id))
            repo.save_category(_category(n, enabled=enabled, external_id=external_id))
        return repo

    @staticmethod
    def _references(repo: TaxomeshRepositoryBase) -> list[tuple[IdentifierMap, list[tuple[str | None, bool, UUID]]]]:
        """Each member, with the external id, the state and the identifier of every stored row of its kind."""
        items = [(i.external_id, i.enabled, i.item_id) for i in repo.list_items(enabled=None)]
        categories = [(c.external_id, c.enabled, c.category_id) for c in repo.list_categories(enabled=None)]
        return [
            (repo.get_many_item_ids_by_external_id, items),
            (repo.get_many_category_ids_by_external_id, categories),
        ]

    @pytest.mark.parametrize("enabled", [True, False, None], ids=["true", "false", "none"])
    def test_each_answer_is_the_reference(self, stored: TaxomeshRepositoryBase, enabled: bool | None) -> None:
        for member, rows in self._references(stored):
            answer = member(self.KEYS, enabled=enabled)
            reference = {
                external_id: row_id
                for external_id, state, row_id in rows
                if external_id in self.KEYS and (enabled is None or state == enabled)
            }
            assert isinstance(answer, Mapping)
            assert dict(answer) == reference
            assert all(isinstance(value, UUID) for value in answer.values())

    def test_keys_are_matched_as_written(self, stored: TaxomeshRepositoryBase) -> None:
        for member, _ in self._references(stored):
            assert dict(member(["a", " a", ""])) == {"a": _uuid(1), " a": _uuid(4), "": _uuid(5)}

    def test_a_key_that_no_row_holds_is_left_out(self, stored: TaxomeshRepositoryBase) -> None:
        for member, _ in self._references(stored):
            assert dict(member(["zz", "a"])) == {"a": _uuid(1)}
            assert dict(member(["zz"])) == {}

    def test_no_key_gives_an_empty_mapping(self, stored: TaxomeshRepositoryBase) -> None:
        for member, _ in self._references(stored):
            assert dict(member([])) == {}

    def test_the_filter_defaults_to_every_row(self, stored: TaxomeshRepositoryBase) -> None:
        for member, _ in self._references(stored):
            assert dict(member(["a", "b"])) == {"a": _uuid(1), "b": _uuid(2)}

    def test_the_implicit_root_is_returned_when_its_external_id_matches(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_category(Category(category_id=self.ROOT, name=ROOT_CATEGORY_NAME, external_id="root-key"))
        assert dict(repo.get_many_category_ids_by_external_id(["root-key"])) == {"root-key": self.ROOT}


class TestMapItemsById:
    """``get_many_items_by_id``: the found subset, keyed by identifier."""

    def test_the_found_subset(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2, 3)
        result = repo.get_many_items_by_id([_uuid(1), _uuid(3), _uuid(99)])
        assert {key: item.name for key, item in result.items()} == {_uuid(1): "item-001", _uuid(3): "item-003"}

    def test_nothing_found_gives_an_empty_map(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1)
        assert repo.get_many_items_by_id([_uuid(98), _uuid(99)]) == {}
        assert repo.get_many_items_by_id([]) == {}

    def test_each_value_is_the_stored_row(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 7)
        assert repo.get_many_items_by_id([_uuid(7)])[_uuid(7)] == repo.get_item_by_id(_uuid(7))

    @pytest.mark.parametrize(
        ("enabled", "expected"),
        [(True, {1}), (False, {2}), (None, {1, 2})],
        ids=["true", "false", "none"],
    )
    def test_the_enabled_filter(self, repo: TaxomeshRepositoryBase, enabled: bool | None, expected: set[int]) -> None:
        repo.save_item(_item(1, enabled=True))
        repo.save_item(_item(2, enabled=False))
        assert set(repo.get_many_items_by_id([_uuid(1), _uuid(2)], enabled=enabled)) == {_uuid(n) for n in expected}

    def test_the_filter_defaults_to_every_row(self, repo: TaxomeshRepositoryBase) -> None:
        repo.save_item(_item(1, enabled=True))
        repo.save_item(_item(2, enabled=False))
        assert set(repo.get_many_items_by_id([_uuid(1), _uuid(2)])) == {_uuid(1), _uuid(2)}


class TestMapCategoriesById:
    """``get_many_categories_by_id``: the found subset, keyed by identifier, every row by default."""

    def test_the_found_subset(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        repo.save_category(_category(3, enabled=False))
        found = repo.get_many_categories_by_id([_uuid(1), _uuid(3), _uuid(99)])
        assert {key: category.name for key, category in found.items()} == {_uuid(1): "cat-001", _uuid(3): "cat-003"}
        assert not repo.get_many_categories_by_id([])


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


class TestItemTagLinks:
    """``save_item_tag_link`` and ``delete_item_tag_link``."""

    @pytest.fixture
    def stored(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        _store_items(repo, 1)
        repo.save_tag(Tag(tag_id=_uuid(2), name="tag"))
        return repo

    def test_a_link_joins_the_item_and_the_tag(self, stored: TaxomeshRepositoryBase) -> None:
        stored.save_item_tag_link(ItemTagLink(item_id=_uuid(1), tag_id=_uuid(2)))
        assert [(lnk.item_id, lnk.tag_id) for lnk in stored.list_item_tag_links()] == [(_uuid(1), _uuid(2))]

    def test_saving_a_link_twice_stores_it_once(self, stored: TaxomeshRepositoryBase) -> None:
        stored.save_item_tag_link(ItemTagLink(item_id=_uuid(1), tag_id=_uuid(2)))
        stored.save_item_tag_link(ItemTagLink(item_id=_uuid(1), tag_id=_uuid(2)))
        assert len(stored.list_item_tag_links()) == 1

    def test_delete_answers_true_and_the_link_is_gone(self, stored: TaxomeshRepositoryBase) -> None:
        stored.save_item_tag_link(ItemTagLink(item_id=_uuid(1), tag_id=_uuid(2)))
        assert stored.delete_item_tag_link(_uuid(1), _uuid(2)) is True
        assert stored.list_item_tag_links() == []

    def test_delete_answers_false_for_an_unknown_link(self, stored: TaxomeshRepositoryBase) -> None:
        assert stored.delete_item_tag_link(_uuid(1), _uuid(2)) is False


class TestCategoryParentLinks:
    """``save_category_parent_link``, ``delete_category_parent_link`` and ``list_category_parent_links``.

    The listing filters by either end of the link, or both.
    """

    def test_a_saved_link_is_listed(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        repo.save_category_parent_link(
            CategoryParentLink(category_id=_uuid(1), parent_category_id=_uuid(2), sort_index=1)
        )
        links = repo.list_category_parent_links()
        assert [(lnk.category_id, lnk.parent_category_id, lnk.sort_index) for lnk in links] == [
            (_uuid(1), _uuid(2), 1)
        ]

    def test_saving_the_pair_again_replaces_its_sort_index(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        for sort_index in (0, 42):
            repo.save_category_parent_link(
                CategoryParentLink(category_id=_uuid(1), parent_category_id=_uuid(2), sort_index=sort_index)
            )
        assert [lnk.sort_index for lnk in repo.list_category_parent_links()] == [42]

    def test_an_empty_store_lists_none(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_category_parent_links() == []

    def test_delete_answers_true_once_and_the_link_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2, 3)
        for parent in (2, 3):
            repo.save_category_parent_link(CategoryParentLink(category_id=_uuid(1), parent_category_id=_uuid(parent)))
        assert repo.delete_category_parent_link(_uuid(1), _uuid(2)) is True
        assert repo.delete_category_parent_link(_uuid(1), _uuid(2)) is False
        assert [lnk.parent_category_id for lnk in repo.list_category_parent_links()] == [_uuid(3)]

    def test_links_group_by_parent_then_sort_index(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2, 11, 12, 13)
        for child, parent, sort_index in ((13, 2, 5), (12, 1, 2), (11, 1, 0)):
            repo.save_category_parent_link(
                CategoryParentLink(category_id=_uuid(child), parent_category_id=_uuid(parent), sort_index=sort_index)
            )
        links = repo.list_category_parent_links()
        assert [(lnk.category_id, lnk.parent_category_id) for lnk in links] == [
            (_uuid(11), _uuid(1)),
            (_uuid(12), _uuid(1)),
            (_uuid(13), _uuid(2)),
        ]

    def test_a_sort_index_tie_orders_by_category(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 11, 12)
        for child in (12, 11):
            repo.save_category_parent_link(
                CategoryParentLink(category_id=_uuid(child), parent_category_id=_uuid(1), sort_index=1)
            )
        assert [lnk.category_id for lnk in repo.list_category_parent_links()] == [_uuid(11), _uuid(12)]

    def test_a_negative_sort_index_comes_first(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 11, 12)
        repo.save_category_parent_link(
            CategoryParentLink(category_id=_uuid(11), parent_category_id=_uuid(1), sort_index=5)
        )
        repo.save_category_parent_link(
            CategoryParentLink(category_id=_uuid(12), parent_category_id=_uuid(1), sort_index=-1)
        )
        assert [lnk.sort_index for lnk in repo.list_category_parent_links()] == [-1, 5]

    @pytest.fixture
    def parented(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        """Three parents and four links: 11 under 1 and 2, 12 under 1, 13 under 3."""
        _store_categories(repo, 1, 2, 3, 11, 12, 13)
        for child, parent in ((11, 1), (11, 2), (12, 1), (13, 3)):
            repo.save_category_parent_link(
                CategoryParentLink(category_id=_uuid(child), parent_category_id=_uuid(parent))
            )
        return repo

    @staticmethod
    def _pairs(links: Sequence[CategoryParentLink]) -> list[tuple[UUID, UUID]]:
        return [(lnk.category_id, lnk.parent_category_id) for lnk in links]

    def test_the_category_filter(self, parented: TaxomeshRepositoryBase) -> None:
        assert self._pairs(parented.list_category_parent_links(category_ids=[_uuid(11), _uuid(13)])) == [
            (_uuid(11), _uuid(1)),
            (_uuid(11), _uuid(2)),
            (_uuid(13), _uuid(3)),
        ]

    def test_the_parent_filter(self, parented: TaxomeshRepositoryBase) -> None:
        assert self._pairs(parented.list_category_parent_links(parent_category_ids=[_uuid(1)])) == [
            (_uuid(11), _uuid(1)),
            (_uuid(12), _uuid(1)),
        ]
        assert parented.list_category_parent_links(parent_category_ids=[_uuid(99)]) == []

    def test_an_empty_filter_matches_nothing(self, parented: TaxomeshRepositoryBase) -> None:
        assert parented.list_category_parent_links(category_ids=[]) == []
        assert parented.list_category_parent_links(parent_category_ids=set()) == []

    def test_both_filters_hold_together(self, parented: TaxomeshRepositoryBase) -> None:
        assert self._pairs(
            parented.list_category_parent_links(category_ids=[_uuid(11)], parent_category_ids=[_uuid(2), _uuid(3)])
        ) == [(_uuid(11), _uuid(2))]


class TestItemCategoryLinks:
    """The three required members of an item's category links, with both filters of the listing."""

    def test_a_saved_link_is_listed(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1)
        _store_items(repo, 11)
        repo.save_item_category_link(ItemCategoryLink(item_id=_uuid(11), category_id=_uuid(1), sort_index=0))
        links = repo.list_item_category_links()
        assert [(lnk.item_id, lnk.category_id) for lnk in links] == [(_uuid(11), _uuid(1))]

    def test_saving_the_pair_again_replaces_its_sort_index(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1)
        _store_items(repo, 11)
        for sort_index in (1, 99):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=_uuid(11), category_id=_uuid(1), sort_index=sort_index)
            )
        assert [lnk.sort_index for lnk in repo.list_item_category_links()] == [99]

    def test_an_empty_store_lists_none(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_item_category_links() == []

    def test_delete_answers_true_once_and_the_link_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        _store_categories(repo, 1, 2)
        _store_items(repo, 11)
        for category in (1, 2):
            repo.save_item_category_link(ItemCategoryLink(item_id=_uuid(11), category_id=_uuid(category)))
        assert repo.delete_item_category_link(_uuid(11), _uuid(1)) is True
        assert repo.delete_item_category_link(_uuid(11), _uuid(1)) is False
        assert [lnk.category_id for lnk in repo.list_item_category_links()] == [_uuid(2)]

    @pytest.fixture
    def placed(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        """Two categories, four items and five links, one pair tied on its sort index.

        Saved out of order; listed by category, then sort index, then item:
        (11, 1, 0), (12, 1, 0), (13, 1, 1), (11, 2, 0), (14, 2, 5).
        """
        _store_categories(repo, 1, 2)
        _store_items(repo, 11, 12, 13, 14)
        for item, category, sort_index in ((14, 2, 5), (12, 1, 0), (13, 1, 1), (11, 2, 0), (11, 1, 0)):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=_uuid(item), category_id=_uuid(category), sort_index=sort_index)
            )
        return repo

    @staticmethod
    def _triples(links: Sequence[ItemCategoryLink]) -> list[tuple[UUID, UUID, int]]:
        return [(lnk.item_id, lnk.category_id, lnk.sort_index) for lnk in links]

    def test_every_link_by_category_then_sort_index_then_item(self, placed: TaxomeshRepositoryBase) -> None:
        assert self._triples(placed.list_item_category_links()) == [
            (_uuid(11), _uuid(1), 0),
            (_uuid(12), _uuid(1), 0),
            (_uuid(13), _uuid(1), 1),
            (_uuid(11), _uuid(2), 0),
            (_uuid(14), _uuid(2), 5),
        ]

    def test_the_item_filter(self, placed: TaxomeshRepositoryBase) -> None:
        assert self._triples(placed.list_item_category_links(item_ids=[_uuid(11), _uuid(14)])) == [
            (_uuid(11), _uuid(1), 0),
            (_uuid(11), _uuid(2), 0),
            (_uuid(14), _uuid(2), 5),
        ]
        assert placed.list_item_category_links(item_ids=[_uuid(99)]) == []

    def test_the_category_filter_keeps_the_order(self, placed: TaxomeshRepositoryBase) -> None:
        assert self._triples(placed.list_item_category_links(category_ids=[_uuid(2)])) == [
            (_uuid(11), _uuid(2), 0),
            (_uuid(14), _uuid(2), 5),
        ]
        assert placed.list_item_category_links(category_ids={_uuid(1), _uuid(2)}) == placed.list_item_category_links()

    def test_an_empty_filter_matches_nothing(self, placed: TaxomeshRepositoryBase) -> None:
        assert placed.list_item_category_links(category_ids=[]) == []
        assert placed.list_item_category_links(category_ids=set()) == []
        assert placed.list_item_category_links(item_ids=[]) == []

    def test_both_filters_hold_together(self, placed: TaxomeshRepositoryBase) -> None:
        assert self._triples(placed.list_item_category_links(item_ids=[_uuid(11)], category_ids=[_uuid(2)])) == [
            (_uuid(11), _uuid(2), 0)
        ]
        assert placed.list_item_category_links(item_ids=[_uuid(14)], category_ids=[_uuid(1)]) == []


class TestItemRelationLinks:
    """``save_item_relation_link``, ``delete_item_relation_link`` and ``list_item_relation_links``."""

    def test_every_field_is_stored(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2)
        link = ItemRelationLink(
            source_item_id=_uuid(1), target_item_id=_uuid(2), relation_type="covers", sort_index=7, metadata={"k": "v"}
        )
        repo.save_item_relation_link(link)
        assert list(repo.list_item_relation_links([_uuid(1)])) == [link]

    def test_saving_the_triple_again_replaces_its_sort_index_and_metadata(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2)
        repo.save_item_relation_link(
            ItemRelationLink(source_item_id=_uuid(1), target_item_id=_uuid(2), relation_type="covers", sort_index=1)
        )
        repo.save_item_relation_link(
            ItemRelationLink(
                source_item_id=_uuid(1),
                target_item_id=_uuid(2),
                relation_type="covers",
                sort_index=9,
                metadata={"updated": True},
            )
        )
        links = repo.list_item_relation_links([_uuid(1)])
        assert [(lnk.sort_index, lnk.metadata) for lnk in links] == [(9, {"updated": True})]

    def test_delete_answers_true_and_the_link_is_gone(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2)
        repo.save_item_relation_link(
            ItemRelationLink(source_item_id=_uuid(1), target_item_id=_uuid(2), relation_type="covers")
        )
        assert repo.delete_item_relation_link(_uuid(1), _uuid(2), "covers") is True
        assert repo.list_item_relation_links([_uuid(1)]) == []

    def test_delete_answers_false_for_an_unknown_link(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2)
        assert repo.delete_item_relation_link(_uuid(1), _uuid(2), "covers") is False

    def test_an_item_without_links_lists_none(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.list_item_relation_links([_uuid(1)]) == []

    def test_a_negative_sort_index_comes_first(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2, 3)
        for target, sort_index in ((2, 5), (3, -2)):
            repo.save_item_relation_link(
                ItemRelationLink(
                    source_item_id=_uuid(1), target_item_id=_uuid(target), relation_type="ref", sort_index=sort_index
                )
            )
        assert [lnk.sort_index for lnk in repo.list_item_relation_links([_uuid(1)])] == [-2, 5]

    def test_the_relation_type_filter_keeps_the_order(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2, 3, 4)
        for target, relation_type, sort_index in ((2, "ref", 5), (3, "ref", 1), (4, "other", 0)):
            repo.save_item_relation_link(
                ItemRelationLink(
                    source_item_id=_uuid(1),
                    target_item_id=_uuid(target),
                    relation_type=relation_type,
                    sort_index=sort_index,
                )
            )
        links = repo.list_item_relation_links([_uuid(1)], relation_types=["ref"])
        assert [lnk.sort_index for lnk in links] == [1, 5]


# The relation-link reads, over one dataset. ``relation_type`` and ``sort_index`` disagree on
# purpose: "alpha" sorts before "beta" while carrying the higher sort index, which separates the
# orders that put the relation type first from the one that puts the sort index first.
_ITEM_A = UUID("aaaaaaaa-0000-4000-8000-000000000001")
_ITEM_B = UUID("bbbbbbbb-0000-4000-8000-000000000002")
_ITEM_C = UUID("cccccccc-0000-4000-8000-000000000003")
_ITEM_D = UUID("dddddddd-0000-4000-8000-000000000004")
_LINK_A_C = ItemRelationLink(source_item_id=_ITEM_A, target_item_id=_ITEM_C, relation_type="beta", sort_index=1)
_LINK_A_D = ItemRelationLink(source_item_id=_ITEM_A, target_item_id=_ITEM_D, relation_type="alpha", sort_index=2)
_LINK_B_C = ItemRelationLink(source_item_id=_ITEM_B, target_item_id=_ITEM_C, relation_type="alpha", sort_index=0)


def _key(link: ItemRelationLink) -> tuple[UUID, UUID, str]:
    return (link.source_item_id, link.target_item_id, link.relation_type)


def _keys(links: Sequence[ItemRelationLink]) -> list[tuple[UUID, UUID, str]]:
    return [_key(link) for link in links]


class TestRelationReadOrders:
    """The relation read has one order for each direction.

    ============ =================================================
    direction    ordering
    ============ =================================================
    outgoing     ``(source, relation_type, sort_index, target)``
    incoming     ``(target, relation_type, sort_index, source)``
    both         ``(sort_index, source, target)``
    ============ =================================================

    The first two group by the queried end, then by the relation type. The service orders the
    relations of one item by sort index itself, for ``svc.items.list_relation_links``.
    """

    @pytest.fixture
    def related(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        for index, item_id in enumerate((_ITEM_A, _ITEM_B, _ITEM_C, _ITEM_D)):
            repo.save_item(Item(item_id=item_id, name=f"Item {index}"))
        for link in (_LINK_A_C, _LINK_A_D, _LINK_B_C):
            repo.save_item_relation_link(link)
        return repo

    def test_one_item_reads_its_relation_types_in_order(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_ITEM_A], direction="outgoing")
        assert _keys(links) == [_key(_LINK_A_D), _key(_LINK_A_C)]

    def test_outgoing_orders_by_source_then_relation_type(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_ITEM_A, _ITEM_B], direction="outgoing")
        assert _keys(links) == _keys([_LINK_A_D, _LINK_A_C, _LINK_B_C])

    def test_incoming_orders_by_target_then_relation_type(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_ITEM_C, _ITEM_D], direction="incoming")
        assert _keys(links) == _keys([_LINK_B_C, _LINK_A_C, _LINK_A_D])

    def test_both_orders_by_sort_index(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_ITEM_A, _ITEM_B, _ITEM_C, _ITEM_D], direction="both")
        assert _keys(links) == _keys([_LINK_B_C, _LINK_A_C, _LINK_A_D])

    def test_a_link_with_both_ends_queried_appears_once(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_ITEM_A, _ITEM_C], direction="both")
        assert len(links) == len(set(_keys(links)))

    def test_both_joins_each_direction_of_one_item(self, related: TaxomeshRepositoryBase) -> None:
        both = related.list_item_relation_links([_ITEM_C], direction="both")
        assert _keys(both) == _keys(related.list_item_relation_links([_ITEM_C], direction="incoming"))
        both_a = related.list_item_relation_links([_ITEM_A], direction="both")
        assert _keys(both_a) == [_key(_LINK_A_C), _key(_LINK_A_D)]

    def test_one_identifier_in_place_of_a_collection_is_refused(self, related: TaxomeshRepositoryBase) -> None:
        """The member took one identifier before 2.0. Such a call fails, and returns no wrong answer."""
        with pytest.raises(TypeError):
            related.list_item_relation_links(_ITEM_A)  # type: ignore[arg-type]


class TestRelationBatchRead:
    """``list_item_relation_links``: the links of many items in one read."""

    @pytest.fixture
    def related(self, repo: TaxomeshRepositoryBase) -> TaxomeshRepositoryBase:
        """Items 1 and 2 relate out to 11 and 12; 21 and 22 relate in to 1."""
        _store_items(repo, 1, 2, 3, 11, 12, 21, 22)
        for source, target, relation_type in ((1, 11, "music_by"), (1, 12, "lyrics_by"), (2, 11, "music_by")):
            repo.save_item_relation_link(
                ItemRelationLink(
                    source_item_id=_uuid(source), target_item_id=_uuid(target), relation_type=relation_type
                )
            )
        for source, relation_type in ((21, "music_by"), (22, "lyrics_by")):
            repo.save_item_relation_link(
                ItemRelationLink(source_item_id=_uuid(source), target_item_id=_uuid(1), relation_type=relation_type)
            )
        return repo

    def test_the_outgoing_links_of_every_item_given(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_uuid(1), _uuid(2), _uuid(3)])
        assert {lnk.source_item_id for lnk in links} == {_uuid(1), _uuid(2)}
        assert len(links) == 3

    def test_the_incoming_links_of_every_item_given(self, related: TaxomeshRepositoryBase) -> None:
        links = related.list_item_relation_links([_uuid(1), _uuid(11)], direction="incoming")
        assert {(lnk.source_item_id, lnk.target_item_id) for lnk in links} == {
            (_uuid(21), _uuid(1)),
            (_uuid(22), _uuid(1)),
            (_uuid(1), _uuid(11)),
            (_uuid(2), _uuid(11)),
        }

    @pytest.mark.parametrize("direction", ["outgoing", "incoming", "both"])
    def test_no_item_gives_no_link(
        self, related: TaxomeshRepositoryBase, direction: Literal["outgoing", "incoming", "both"]
    ) -> None:
        assert related.list_item_relation_links([], direction=direction) == []

    @pytest.mark.parametrize("direction", ["outgoing", "incoming"])
    def test_the_relation_type_filter(
        self, related: TaxomeshRepositoryBase, direction: Literal["outgoing", "incoming"]
    ) -> None:
        links = related.list_item_relation_links([_uuid(1)], direction=direction, relation_types=["music_by"])
        assert [lnk.relation_type for lnk in links] == ["music_by"]

    @pytest.mark.parametrize("relation_types", [None, []], ids=["none", "empty"])
    def test_no_relation_type_filter_keeps_every_type(
        self, related: TaxomeshRepositoryBase, relation_types: list[str] | None
    ) -> None:
        links = related.list_item_relation_links([_uuid(1)], relation_types=relation_types)
        assert {lnk.relation_type for lnk in links} == {"music_by", "lyrics_by"}

    def test_one_relation_type_is_refused_as_a_string(self, related: TaxomeshRepositoryBase) -> None:
        """A bare ``str`` is a collection of letters, so the filter would read ``"m"`` and ``"u"``."""
        with pytest.raises(TypeError, match="relation_types must be a collection of str, not str"):
            related.list_item_relation_links([_uuid(1)], relation_types="music_by")

    def test_a_sort_index_tie_orders_by_the_other_end(self, repo: TaxomeshRepositoryBase) -> None:
        _store_items(repo, 1, 2, 11, 12)
        for source, target in ((1, 12), (1, 11), (2, 11)):
            repo.save_item_relation_link(
                ItemRelationLink(source_item_id=_uuid(source), target_item_id=_uuid(target), relation_type="covers")
            )
        outgoing = repo.list_item_relation_links([_uuid(1)])
        incoming = repo.list_item_relation_links([_uuid(11)], direction="incoming")
        assert [lnk.target_item_id for lnk in outgoing] == [_uuid(11), _uuid(12)]
        assert [lnk.source_item_id for lnk in incoming] == [_uuid(1), _uuid(2)]


@pytest.mark.parametrize("name", ["config_summary", "list_item_relation_links_batch", "add_item_tag_link"])
def test_no_repository_has_a_member_that_left_the_port(repo: TaxomeshRepositoryBase, name: str) -> None:
    assert not hasattr(repo, name)


@pytest.mark.parametrize(
    "name",
    [
        "find_category",
        "find_item",
        "find_tag",
        "find_item_by_id",
        "find_last_item_category_link",
        "map_items_by_id",
        "list_placed_item_ids",
        "list_categories_named",
        "save_item_parent_link",
        "delete_item_parent_link",
        "list_item_parent_links",
        "get_last_item_parent_link",
        "save_item_parent_links",
    ],
)
def test_no_repository_has_a_member_under_a_name_that_it_lost(repo: TaxomeshRepositoryBase, name: str) -> None:
    assert not hasattr(repo, name)


# ---------------------------------------------------------------------------
# The atomic boundary
# ---------------------------------------------------------------------------


class TestAtomic:
    """``atomic()`` is a context manager yielding ``None``, whose writes are stored together or not at all.

    A block keeps out every other block of its store, which takes two threads to show:
    ``test_file_threads.py`` and ``tests/service/test_concurrent_writes.py`` assert it for the file
    stores, and ``tests/contrib/django/test_concurrent_writes.py`` for Django, on a SQLite file.
    """

    def test_it_is_a_context_manager(self, repo: TaxomeshRepositoryBase) -> None:
        assert isinstance(repo.atomic(), AbstractContextManager)

    def test_the_block_yields_none(self, repo: TaxomeshRepositoryBase) -> None:
        with repo.atomic() as value:
            assert value is None

    def test_a_write_inside_it_persists(self, repo: TaxomeshRepositoryBase) -> None:
        with repo.atomic():
            stored = repo.save_category(_category(1))
        assert repo.get_category_by_id(_uuid(1)) == stored

    def test_a_block_that_raises_stores_none_of_its_writes(self, repo: TaxomeshRepositoryBase) -> None:
        kept = repo.save_category(_category(1))

        with pytest.raises(_Failed), repo.atomic():
            repo.save_category(_category(2))
            repo.delete_category(_uuid(1))
            raise _Failed

        assert repo.list_categories(enabled=None) == [kept]

    def test_a_block_inside_another_takes_back_only_its_own_writes(self, repo: TaxomeshRepositoryBase) -> None:
        with repo.atomic():
            outer = repo.save_category(_category(1))
            with pytest.raises(_Failed), repo.atomic():
                repo.save_category(_category(2))
                raise _Failed
            inside = repo.list_categories(enabled=None)

        assert inside == repo.list_categories(enabled=None) == [outer]


class TestInTransaction:
    """``in_transaction`` says whether a block is open on the calling thread.

    The Django parameter is a transactional test, so outside a block no transaction is open. A
    caller's own transaction is asserted beside Django's tests, in
    ``tests/contrib/django/test_transaction_cache.py``.
    """

    def test_no_transaction_is_open_outside_a_block(self, repo: TaxomeshRepositoryBase) -> None:
        assert repo.in_transaction is False

    def test_a_transaction_is_open_inside_a_block(self, repo: TaxomeshRepositoryBase) -> None:
        with repo.atomic():
            inside = repo.in_transaction

        assert inside is True
        assert repo.in_transaction is False


# ---------------------------------------------------------------------------
# The optional members that read a page
# ---------------------------------------------------------------------------

# The backends that have the page members. ``test_the_backends_that_read_pages``
# fails when another backend starts to implement it, so that it is added here.
PAGED_BACKEND_PARAMS = (DJANGO_PARAM,)

# Offsets and limits beyond what SQL stores as a 64-bit integer.
HUGE = (2**63 - 1, 2**63, 2**70)


def test_the_backends_that_read_pages(repo: TaxomeshRepositoryBase) -> None:
    assert _has(repo, "list_items_page", "list_categories_page") is (type(repo).__name__ == "DjangoRepository")


def _pages(repo: TaxomeshRepositoryBase) -> _FullRepository:
    """Return the repository typed with the optional members that it has."""
    assert _has(repo, "list_items_page", "list_categories_page")
    return repo


def _sorted_ids[L: (ItemCategoryLink, CategoryParentLink)](links: Sequence[L], key: Callable[[L], UUID]) -> list[UUID]:
    """Return the identifiers that ``key`` takes from the links, ordered by ``(sort_index, identifier)``."""
    return [key(link) for link in sorted(links, key=lambda link: (link.sort_index, key(link)))]


def _items_reference(
    repo: TaxomeshRepositoryBase, *, category_id: UUID | None, tag_id: UUID | None, enabled: bool | None
) -> list[Item]:
    """The rows of ``list_items_page``, built from the 1.0 port's own reads."""
    if category_id is None:
        rows = list(repo.list_items(enabled=enabled))
    else:
        ids = _sorted_ids(repo.list_item_category_links(category_ids=[category_id]), lambda link: link.item_id)
        found = repo.get_many_items_by_id(set(ids), enabled=enabled)
        rows = [found[item_id] for item_id in ids if item_id in found]
    if tag_id is not None:
        tagged = {link.item_id for link in repo.list_item_tag_links(tag_ids=[tag_id])}
        rows = [row for row in rows if row.item_id in tagged]
    return rows


def _is_implicit_root(repo: TaxomeshRepositoryBase, category: Category) -> bool:
    """Whether this is the implicit root: the category named ``__root__`` that holds no parent link."""
    return category.name == ROOT_CATEGORY_NAME and not repo.list_category_parent_links(
        category_ids=[category.category_id]
    )


def _categories_reference(
    repo: TaxomeshRepositoryBase, *, parent_category_id: UUID | None, item_id: UUID | None, enabled: bool | None
) -> list[Category]:
    """The rows of ``list_categories_page``, built from the 1.0 port's own reads, without the implicit root."""
    if parent_category_id is not None:
        links = repo.list_category_parent_links(parent_category_ids=[parent_category_id])
        ids = _sorted_ids(links, lambda link: link.category_id)
    elif item_id is not None:
        ids = _sorted_ids(repo.list_item_category_links(item_ids=[item_id]), lambda link: link.category_id)
    else:
        return [row for row in repo.list_categories(enabled=enabled) if not _is_implicit_root(repo, row)]
    found = repo.get_many_categories_by_id(set(ids), enabled=enabled)
    return [found[i] for i in ids if i in found and not _is_implicit_root(repo, found[i])]


class TestPagedListings:
    """``list_items_page`` and ``list_categories_page`` read one page of a port listing.

    Each form is compared with the rows that the 1.0 port's own reads give, in the order that the
    contract states, then cut as ``rows[offset:offset + limit]``.
    """

    ROOT = _uuid(900)
    NAMESAKE = _uuid(901)
    PARENT = _uuid(1)
    CATEGORY = _uuid(2)
    ITEM = _uuid(101)
    TAG = _uuid(500)

    @pytest.fixture(params=PAGED_BACKEND_PARAMS)
    def paged_repo(self, request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
        """A repository that has the members, with ties, disabled rows and the implicit root."""
        repo: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
        self.fill(repo)
        return repo

    @classmethod
    def fill(cls, repo: TaxomeshRepositoryBase) -> None:
        """Store the rows that these tests, and those of the counts, read."""
        repo.save_category(Category(category_id=cls.ROOT, name=ROOT_CATEGORY_NAME))
        for n, name in ((1, "Parent"), (2, "Same"), (3, "Same"), (4, "Off"), (5, "apple"), (6, "Banana")):
            repo.save_category(_category(n, name=name, enabled=n != 4))
        for n, name in ((101, "Same"), (102, "Same"), (103, "kiwi"), (104, "Off"), (105, "Apple"), (106, "fig")):
            repo.save_item(_item(n, name=name, enabled=n != 104))
        for child, sort_index in ((2, 0), (3, 0), (4, 1), (6, 2)):
            repo.save_category_parent_link(
                CategoryParentLink(category_id=_uuid(child), parent_category_id=cls.PARENT, sort_index=sort_index)
            )
        # A category with the root's name that holds a parent link is not the root, as a name that a
        # case-insensitive collation matches is not: it takes its place in every page.
        repo.save_category(Category(category_id=cls.NAMESAKE, name=ROOT_CATEGORY_NAME))
        repo.save_category_parent_link(
            CategoryParentLink(category_id=cls.NAMESAKE, parent_category_id=cls.PARENT, sort_index=0)
        )
        for item, sort_index in ((101, 1), (102, 0), (103, 0), (104, 2), (105, 3)):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=_uuid(item), category_id=cls.CATEGORY, sort_index=sort_index)
            )
        for category, sort_index in ((3, 0), (5, 0), (4, 1), (900, 0), (901, 2)):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=cls.ITEM, category_id=_uuid(category), sort_index=sort_index)
            )
        repo.save_tag(Tag(tag_id=cls.TAG, name="hot"))
        for item in (101, 103, 104, 106):
            repo.save_item_tag_link(ItemTagLink(item_id=_uuid(item), tag_id=cls.TAG))

    def _item_forms(self) -> list[tuple[UUID | None, UUID | None]]:
        """Each form of ``list_items_page``, as ``(category_id, tag_id)``."""
        return [(None, None), (None, self.TAG), (self.CATEGORY, None), (self.CATEGORY, self.TAG)]

    def _category_forms(self) -> list[tuple[UUID | None, UUID | None]]:
        """Each form of ``list_categories_page``, as ``(parent_category_id, item_id)``."""
        return [(None, None), (self.PARENT, None), (None, self.ITEM)]

    def test_each_item_form_is_its_listing_cut(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        for category_id, tag_id in self._item_forms():
            for enabled in (True, False, None):
                rows = _items_reference(paged_repo, category_id=category_id, tag_id=tag_id, enabled=enabled)
                for offset in (0, 1, len(rows) // 2, len(rows), len(rows) + 1):
                    for limit in (None, 1, 2, len(rows) + 3):
                        page = pages.list_items_page(
                            category_id=category_id, tag_id=tag_id, enabled=enabled, offset=offset, limit=limit
                        )
                        expected = rows[offset:] if limit is None else rows[offset : offset + limit]
                        where = f"category_id={category_id}, tag_id={tag_id}, enabled={enabled}"
                        assert list(page) == expected, f"{where}, offset={offset}, limit={limit}"

    def test_each_category_form_is_its_listing_cut(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        for parent_id, item_id in self._category_forms():
            for enabled in (True, False, None):
                rows = _categories_reference(
                    paged_repo, parent_category_id=parent_id, item_id=item_id, enabled=enabled
                )
                for offset in (0, 1, len(rows) // 2, len(rows), len(rows) + 1):
                    for limit in (None, 1, 2, len(rows) + 3):
                        page = pages.list_categories_page(
                            parent_category_id=parent_id, item_id=item_id, enabled=enabled, offset=offset, limit=limit
                        )
                        expected = rows[offset:] if limit is None else rows[offset : offset + limit]
                        where = f"parent_category_id={parent_id}, item_id={item_id}, enabled={enabled}"
                        assert list(page) == expected, f"{where}, offset={offset}, limit={limit}"

    def test_the_orders_break_ties_by_identifier(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        assert [row.item_id for row in pages.list_items_page(category_id=self.CATEGORY, enabled=None)] == [
            _uuid(102),
            _uuid(103),
            _uuid(101),
            _uuid(104),
            _uuid(105),
        ]
        assert [row.category_id for row in pages.list_categories_page(parent_category_id=self.PARENT)] == [
            _uuid(2),
            _uuid(3),
            self.NAMESAKE,
            _uuid(6),
        ]
        assert [row.name for row in pages.list_categories_page()] == [
            "Banana",
            "Parent",
            "Same",
            "Same",
            ROOT_CATEGORY_NAME,
            "apple",
        ]

    def test_the_implicit_root_never_takes_a_position(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        for parent_id, item_id in self._category_forms():
            listed = pages.list_categories_page(parent_category_id=parent_id, item_id=item_id, enabled=None)
            assert self.ROOT not in {row.category_id for row in listed}, (parent_id, item_id)

    def test_a_namesake_of_the_root_that_holds_a_parent_link_takes_its_place(
        self, paged_repo: TaxomeshRepositoryBase
    ) -> None:
        pages = _pages(paged_repo)
        for parent_id, item_id in self._category_forms():
            listed = pages.list_categories_page(parent_category_id=parent_id, item_id=item_id, enabled=None)
            assert self.NAMESAKE in {row.category_id for row in listed}, (parent_id, item_id)

    def test_each_row_comes_once_and_is_a_row(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        for category_id, tag_id in self._item_forms():
            items = pages.list_items_page(category_id=category_id, tag_id=tag_id, enabled=None)
            assert all(isinstance(row, Item) for row in items)
            assert len({row.item_id for row in items}) == len(items)
        for parent_id, item_id in self._category_forms():
            categories = pages.list_categories_page(parent_category_id=parent_id, item_id=item_id, enabled=None)
            assert all(isinstance(row, Category) for row in categories)
            assert len({row.category_id for row in categories}) == len(categories)

    def test_very_large_values_give_the_true_answer(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        every_item = list(pages.list_items_page(enabled=None))
        every_category = list(pages.list_categories_page(enabled=None))
        for huge in HUGE:
            assert list(pages.list_items_page(enabled=None, offset=huge)) == []
            assert list(pages.list_categories_page(parent_category_id=self.PARENT, offset=huge)) == []
            assert list(pages.list_items_page(enabled=None, limit=huge)) == every_item
            assert list(pages.list_items_page(enabled=None, offset=1, limit=huge)) == every_item[1:]
            assert list(pages.list_categories_page(enabled=None, offset=1, limit=huge)) == every_category[1:]

    def test_a_filter_that_names_no_stored_row_gives_an_empty_page(self, paged_repo: TaxomeshRepositoryBase) -> None:
        pages = _pages(paged_repo)
        absent = _uuid(999)
        assert list(pages.list_items_page(category_id=absent)) == []
        assert list(pages.list_items_page(tag_id=absent)) == []
        assert list(pages.list_items_page(category_id=self.CATEGORY, tag_id=absent)) == []
        assert list(pages.list_categories_page(parent_category_id=absent)) == []
        assert list(pages.list_categories_page(item_id=absent)) == []


# ---------------------------------------------------------------------------
# The optional member that orders item identifiers
# ---------------------------------------------------------------------------


def test_the_backends_that_order_item_identifiers(repo: TaxomeshRepositoryBase) -> None:
    assert _has(repo, "list_item_ids_in_categories") is (type(repo).__name__ == "DjangoRepository")


class TestItemIdsInCategories:
    """``list_item_ids_in_categories`` orders items by their category, then by their category link, each item once."""

    @pytest.fixture(params=PAGED_BACKEND_PARAMS)
    def ids_repo(self, request: pytest.FixtureRequest, tmp_path: Path) -> _FullRepository:
        """Three categories with ties, a disabled item (104) and an item (101) in each category."""
        repo: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
        _store_categories(repo, 1, 2, 3)
        for n in range(101, 107):
            repo.save_item(_item(n, enabled=n != 104))
        for category, item, sort_index in (
            (1, 103, 5),
            (1, 102, 5),
            (1, 104, 0),
            (1, 101, 9),
            (2, 101, 0),
            (2, 105, 1),
            (3, 106, 0),
            (3, 101, 1),
        ):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=_uuid(item), category_id=_uuid(category), sort_index=sort_index)
            )
        assert _has(repo, "list_item_ids_in_categories")
        return repo

    @pytest.mark.parametrize(
        ("categories", "enabled", "expected"),
        [
            ((1, 2, 3), None, (104, 102, 103, 101, 105, 106)),
            ((3, 2, 1), None, (106, 101, 105, 104, 102, 103)),
            ((1, 2, 3), True, (102, 103, 101, 105, 106)),
            ((1, 2, 3), False, (104,)),
            ((2, 1, 2), True, (101, 105, 102, 103)),
            ((999, 2), None, (101, 105)),
            ((999,), None, ()),
            ((), None, ()),
        ],
    )
    def test_the_identifiers_and_their_order(
        self,
        ids_repo: _FullRepository,
        categories: tuple[int, ...],
        enabled: bool | None,
        expected: tuple[int, ...],
    ) -> None:
        answer = ids_repo.list_item_ids_in_categories([_uuid(n) for n in categories], enabled=enabled)
        assert list(answer) == [_uuid(n) for n in expected]

    def test_enabled_is_true_by_default(self, ids_repo: _FullRepository) -> None:
        assert _uuid(104) not in ids_repo.list_item_ids_in_categories([_uuid(1)])


# ---------------------------------------------------------------------------
# The optional members that store many links
# ---------------------------------------------------------------------------


def test_the_backends_that_store_links_in_batches(repo: TaxomeshRepositoryBase) -> None:
    """The three shipped backends implement it, and the in-memory test double does not."""
    assert _has(repo, "save_item_category_links", "save_category_parent_links") is (
        type(repo).__name__ != "InMemoryRepository"
    )


class TestBatchLinks:
    """``save_item_category_links`` and ``save_category_parent_links`` store what one save for each link stores."""

    @pytest.fixture(params=[param for param in BACKEND_PARAMS if param != "in_memory"])
    def stored(self, request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
        """A repository with four categories, four items, and a link of each kind outside the batches below."""
        repo: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
        _store_categories(repo, 1, 2, 3, 4)
        _store_items(repo, 1, 2, 3, 4)
        repo.save_item_category_link(ItemCategoryLink(item_id=_uuid(1), category_id=_uuid(2), sort_index=9))
        repo.save_category_parent_link(
            CategoryParentLink(category_id=_uuid(3), parent_category_id=_uuid(2), sort_index=9)
        )
        return repo

    @staticmethod
    def _batch(repo: TaxomeshRepositoryBase) -> _FullRepository:
        """Return the repository typed with the optional members that it has."""
        assert _has(repo, "save_item_category_links", "save_category_parent_links")
        return repo

    @staticmethod
    def _item_category_links(*positions: tuple[int, int]) -> list[ItemCategoryLink]:
        """Return a category link in category 1 for each ``(item, sort_index)``."""
        return [ItemCategoryLink(item_id=_uuid(n), category_id=_uuid(1), sort_index=index) for n, index in positions]

    @staticmethod
    def _parent_links(*positions: tuple[int, int]) -> list[CategoryParentLink]:
        """Return a link under category 1 for each ``(child, sort_index)``."""
        return [
            CategoryParentLink(category_id=_uuid(n), parent_category_id=_uuid(1), sort_index=index)
            for n, index in positions
        ]

    def test_item_category_links_are_inserted_and_updated_in_one_batch(self, stored: TaxomeshRepositoryBase) -> None:
        stored.save_item_category_link(self._item_category_links((1, 0))[0])
        self._batch(stored).save_item_category_links(self._item_category_links((1, 2), (2, 1), (3, 0)))
        assert stored.list_item_category_links(category_ids=[_uuid(1)]) == self._item_category_links(
            (3, 0), (2, 1), (1, 2)
        )

    def test_parent_links_are_inserted_and_updated_in_one_batch(self, stored: TaxomeshRepositoryBase) -> None:
        stored.save_category_parent_link(self._parent_links((2, 0))[0])
        self._batch(stored).save_category_parent_links(self._parent_links((2, 2), (3, 1), (4, 0)))
        assert stored.list_category_parent_links(parent_category_ids=[_uuid(1)]) == self._parent_links(
            (4, 0), (3, 1), (2, 2)
        )

    def test_the_last_of_two_links_with_the_same_ends_is_stored(self, stored: TaxomeshRepositoryBase) -> None:
        batch = self._batch(stored)
        batch.save_item_category_links(self._item_category_links((1, 0), (2, 1), (1, 2)))
        batch.save_category_parent_links(self._parent_links((2, 0), (3, 1), (2, 2)))
        assert stored.list_item_category_links(category_ids=[_uuid(1)]) == self._item_category_links((2, 1), (1, 2))
        assert stored.list_category_parent_links(parent_category_ids=[_uuid(1)]) == self._parent_links((3, 1), (2, 2))

    def test_the_other_links_stay(self, stored: TaxomeshRepositoryBase) -> None:
        item_category_links, parent_links = stored.list_item_category_links(), stored.list_category_parent_links()
        batch = self._batch(stored)
        batch.save_item_category_links(self._item_category_links((1, 0)))
        batch.save_category_parent_links(self._parent_links((3, 0)))
        assert stored.list_item_category_links(category_ids=[_uuid(2)]) == item_category_links
        assert stored.list_category_parent_links(parent_category_ids=[_uuid(2)]) == parent_links

    def test_an_empty_batch_writes_nothing(self, stored: TaxomeshRepositoryBase) -> None:
        item_category_links, parent_links = stored.list_item_category_links(), stored.list_category_parent_links()
        self._batch(stored).save_item_category_links([])
        self._batch(stored).save_category_parent_links([])
        assert stored.list_item_category_links() == item_category_links
        assert stored.list_category_parent_links() == parent_links


# ---------------------------------------------------------------------------
# The optional members that find the last link
# ---------------------------------------------------------------------------

# The backends that have the members, as ``PAGED_BACKEND_PARAMS`` is for the pages.
LAST_LINK_BACKEND_PARAMS = (DJANGO_PARAM,)


def test_the_backends_that_find_the_last_link(repo: TaxomeshRepositoryBase) -> None:
    assert _has(repo, "get_last_item_category_link", "get_last_category_parent_link") is (
        type(repo).__name__ == "DjangoRepository"
    )


class TestLastItemCategoryLink:
    """``get_last_item_category_link`` returns the category link of one category with the largest sort index."""

    CATEGORY = _uuid(1)
    OTHER = _uuid(2)

    @pytest.fixture(params=LAST_LINK_BACKEND_PARAMS)
    def last_repo(self, request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
        """A repository that has the members, with two categories and four items, none placed."""
        repo = _build_repository(request, tmp_path)
        for n in (1, 2):
            repo.save_category(_category(n))
        for n in range(101, 105):
            repo.save_item(_item(n))
        return repo

    def _last(self, repo: TaxomeshRepositoryBase, category_id: UUID) -> ItemCategoryLink | None:
        assert _has(repo, "get_last_item_category_link", "get_last_category_parent_link")
        return repo.get_last_item_category_link(category_id)

    def _add_to_category(self, repo: TaxomeshRepositoryBase, category_id: UUID, *sort_indexes: int) -> None:
        """Add items 101, 102, … to the category, each at the next of these positions."""
        for n, sort_index in enumerate(sort_indexes, start=101):
            repo.save_item_category_link(
                ItemCategoryLink(item_id=_uuid(n), category_id=category_id, sort_index=sort_index)
            )

    def test_the_largest_sort_index_is_last(self, last_repo: TaxomeshRepositoryBase) -> None:
        self._add_to_category(last_repo, self.CATEGORY, 3, 40, -2)

        last = self._last(last_repo, self.CATEGORY)

        assert last == ItemCategoryLink(item_id=_uuid(102), category_id=self.CATEGORY, sort_index=40)

    def test_of_a_tie_any_item_category_link_is_last(self, last_repo: TaxomeshRepositoryBase) -> None:
        self._add_to_category(last_repo, self.CATEGORY, 5, 5, 0)

        last = self._last(last_repo, self.CATEGORY)

        assert last is not None
        assert last.sort_index == 5
        assert last.item_id in {_uuid(101), _uuid(102)}

    def test_another_category_does_not_count(self, last_repo: TaxomeshRepositoryBase) -> None:
        self._add_to_category(last_repo, self.OTHER, 90, 91)
        self._add_to_category(last_repo, self.CATEGORY, -7)

        last = self._last(last_repo, self.CATEGORY)

        assert last == ItemCategoryLink(item_id=_uuid(101), category_id=self.CATEGORY, sort_index=-7)

    def test_with_no_item_category_link_there_is_none(self, last_repo: TaxomeshRepositoryBase) -> None:
        self._add_to_category(last_repo, self.OTHER, 1)

        assert self._last(last_repo, self.CATEGORY) is None
        assert self._last(last_repo, _uuid(999)) is None

    def test_it_sees_the_writes_of_its_block(self, last_repo: TaxomeshRepositoryBase) -> None:
        with last_repo.atomic():
            self._add_to_category(last_repo, self.CATEGORY, 8)
            last = self._last(last_repo, self.CATEGORY)

        assert last is not None
        assert last.sort_index == 8


class TestLastParentLink:
    """``get_last_category_parent_link`` returns the link of one parent with the largest sort index."""

    PARENT = _uuid(1)
    OTHER = _uuid(2)

    @pytest.fixture(params=LAST_LINK_BACKEND_PARAMS)
    def last_repo(self, request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
        """A repository that has the members, with two parents and three categories, none linked."""
        repo = _build_repository(request, tmp_path)
        for n in (1, 2, 11, 12, 13):
            repo.save_category(_category(n))
        return repo

    def _last(self, repo: TaxomeshRepositoryBase, parent_id: UUID) -> CategoryParentLink | None:
        assert _has(repo, "get_last_item_category_link", "get_last_category_parent_link")
        return repo.get_last_category_parent_link(parent_id)

    def _link(self, repo: TaxomeshRepositoryBase, parent_id: UUID, *sort_indexes: int) -> list[CategoryParentLink]:
        """Put categories 11, 12, … under the parent, each at the next of these positions."""
        links = [
            CategoryParentLink(category_id=_uuid(n), parent_category_id=parent_id, sort_index=sort_index)
            for n, sort_index in enumerate(sort_indexes, start=11)
        ]
        for link in links:
            repo.save_category_parent_link(link)
        return links

    def test_the_largest_sort_index_is_last(self, last_repo: TaxomeshRepositoryBase) -> None:
        links = self._link(last_repo, self.PARENT, 3, 40, -2)
        self._link(last_repo, self.OTHER, 90)
        assert self._last(last_repo, self.PARENT) == links[1]

    def test_of_a_tie_any_link_is_last(self, last_repo: TaxomeshRepositoryBase) -> None:
        links = self._link(last_repo, self.PARENT, 5, 5, 0)
        assert self._last(last_repo, self.PARENT) in links[:2]

    def test_with_no_child_there_is_none(self, last_repo: TaxomeshRepositoryBase) -> None:
        self._link(last_repo, self.OTHER, 1)
        assert self._last(last_repo, self.PARENT) is None
        assert self._last(last_repo, _uuid(999)) is None

    def test_it_sees_the_writes_of_its_block(self, last_repo: TaxomeshRepositoryBase) -> None:
        with last_repo.atomic():
            (link,) = self._link(last_repo, self.PARENT, 8)
            assert self._last(last_repo, self.PARENT) == link


# ---------------------------------------------------------------------------
# The optional member that finds categories by name
# ---------------------------------------------------------------------------

CATEGORY_NAME_BACKEND_PARAMS = (DJANGO_PARAM,)


def test_the_backends_that_find_categories_by_name(repo: TaxomeshRepositoryBase) -> None:
    assert _has(repo, "list_categories_by_name") is (type(repo).__name__ == "DjangoRepository")


@pytest.fixture(params=CATEGORY_NAME_BACKEND_PARAMS)
def named_repo(request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
    """A repository that has the members."""
    return _build_repository(request, tmp_path)


def test_the_categories_of_a_name(named_repo: TaxomeshRepositoryBase) -> None:
    """Every category of the name comes, disabled ones and the implicit root included, by identifier."""
    repo = named_repo
    assert _has(repo, "list_categories_by_name")
    rows = [
        repo.save_category(Category(category_id=_uuid(n), name=name, enabled=enabled))
        for n, name, enabled in (
            (3, "Jazz", True),
            (1, "Jazz", False),
            (2, "Blues", True),
            (4, ROOT_CATEGORY_NAME, True),
        )
    ]

    assert repo.list_categories_by_name("Jazz") == [rows[1], rows[0]]
    assert repo.list_categories_by_name(ROOT_CATEGORY_NAME) == [rows[3]]
    assert repo.list_categories_by_name("Jaz") == []


# ---------------------------------------------------------------------------
# The optional members that count rows
# ---------------------------------------------------------------------------


def test_the_backends_that_implement_the_counts(repo: TaxomeshRepositoryBase) -> None:
    """The three shipped backends implement it, and the in-memory test double does not."""
    assert _has(repo, "count_items", "count_categories", "count_tags") is (type(repo).__name__ != "InMemoryRepository")


class TestCounts:
    """Each count is the number of rows that the 1.0 port's own reads give, without the implicit root."""

    STORE = TestPagedListings
    ABSENT = _uuid(999)

    @pytest.fixture(params=[param for param in BACKEND_PARAMS if param != "in_memory"])
    def stored(self, request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
        """A repository with ties, disabled rows, the implicit root and a category that shares its name."""
        repo: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
        self.STORE.fill(repo)
        return repo

    @pytest.mark.parametrize("enabled", [True, False, None])
    @pytest.mark.parametrize("category_id", [None, STORE.CATEGORY, ABSENT])
    @pytest.mark.parametrize("tag_id", [None, STORE.TAG, ABSENT])
    def test_items(
        self, stored: TaxomeshRepositoryBase, category_id: UUID | None, tag_id: UUID | None, enabled: bool | None
    ) -> None:
        assert _has(stored, "count_items", "count_categories", "count_tags")
        counted = stored.count_items(category_id=category_id, tag_id=tag_id, enabled=enabled)
        assert type(counted) is int
        assert counted == len(_items_reference(stored, category_id=category_id, tag_id=tag_id, enabled=enabled))

    @pytest.mark.parametrize("enabled", [True, False, None])
    @pytest.mark.parametrize(
        ("parent_id", "item_id"),
        [(None, None), (STORE.PARENT, None), (None, STORE.ITEM), (ABSENT, None), (None, ABSENT)],
    )
    def test_categories(
        self, stored: TaxomeshRepositoryBase, parent_id: UUID | None, item_id: UUID | None, enabled: bool | None
    ) -> None:
        assert _has(stored, "count_items", "count_categories", "count_tags")
        counted = stored.count_categories(parent_category_id=parent_id, item_id=item_id, enabled=enabled)
        assert type(counted) is int
        assert counted == len(
            _categories_reference(stored, parent_category_id=parent_id, item_id=item_id, enabled=enabled)
        )

    def test_both_filters_of_the_categories_are_refused(self, stored: TaxomeshRepositoryBase) -> None:
        assert _has(stored, "count_items", "count_categories", "count_tags")
        with pytest.raises(ValueError, match="not both"):
            stored.count_categories(parent_category_id=self.STORE.PARENT, item_id=self.STORE.ITEM)

    def test_the_defaults_keep_the_enabled_rows(self, stored: TaxomeshRepositoryBase) -> None:
        assert _has(stored, "count_items", "count_categories", "count_tags")
        assert stored.count_items() == stored.count_items(enabled=True) == 5
        assert stored.count_categories() == stored.count_categories(enabled=True) == 6

    def test_tags(self, stored: TaxomeshRepositoryBase) -> None:
        assert _has(stored, "count_items", "count_categories", "count_tags")
        assert stored.count_tags() == 1
        stored.save_tag(Tag(tag_id=_uuid(501), name="cold"))
        assert stored.count_tags() == 2
        stored.delete_tag(_uuid(501))
        assert stored.count_tags() == 1

    def test_a_store_with_no_item(self, stored: TaxomeshRepositoryBase) -> None:
        for item in stored.list_items(enabled=None):
            stored.delete_item(item.item_id)
        assert _has(stored, "count_items", "count_categories", "count_tags")
        assert stored.count_items(enabled=None) == stored.count_items(category_id=self.STORE.CATEGORY) == 0
