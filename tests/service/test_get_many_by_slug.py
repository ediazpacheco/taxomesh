"""``items.get_many_by_slug`` and ``categories.get_many_by_slug``: the rows of many slugs, in one read."""

from collections.abc import Callable
from typing import Any

import pytest

from taxomesh import TaxomeshCategoryNotFoundError, TaxomeshItemNotFoundError, TaxomeshService
from taxomesh.domain.models import Category, Item

type Members = tuple[Any, Callable[..., Item | Category], type[Exception], str]


@pytest.fixture(params=["items", "categories"])
def kind(request: pytest.FixtureRequest, service: TaxomeshService) -> Members:
    """The collection, a function that stores a row of its kind, its not-found error and its name in a message."""
    if request.param == "items":
        return service.items, service.items.create, TaxomeshItemNotFoundError, "Item"
    return service.categories, service.categories.create, TaxomeshCategoryNotFoundError, "Category"


def test_each_row_found_is_keyed_by_its_slug(kind: Members) -> None:
    collection, create, _, _ = kind
    jazz, blues = create("Jazz", slug="jazz"), create("Blues", slug="blues")
    create("Soul", slug="soul")
    assert collection.get_many_by_slug(["blues", "missing", "jazz", "blues"]) == {"jazz": jazz, "blues": blues}


def test_one_slug_is_one_key_and_not_its_letters(kind: Members) -> None:
    collection, create, _, _ = kind
    create("A", slug="a")
    ab = create("Ab", slug="ab")
    assert collection.get_many_by_slug("ab") == {"ab": ab}


def test_an_empty_slug_is_no_slug(kind: Members) -> None:
    collection, create, _, _ = kind
    create("Without a slug")
    assert collection.get_many_by_slug(["", "missing"]) == {}
    assert collection.get_many_by_slug([""], strict=True) == {}
    assert collection.get_many_by_slug([]) == {}


def test_enabled_filters_and_defaults_to_every_row(kind: Members) -> None:
    collection, create, _, _ = kind
    on, off = create("On", slug="on"), create("Off", slug="off")
    off = collection.update(off, enabled=False)
    slugs = ["on", "off"]
    assert collection.get_many_by_slug(slugs) == {"on": on, "off": off}
    assert collection.get_many_by_slug(slugs, enabled=True) == {"on": on}
    assert collection.get_many_by_slug(slugs, enabled=False) == {"off": off}


def test_strict_raises_for_the_first_slug_left_out(kind: Members) -> None:
    collection, create, error, name = kind
    off = create("Off", slug="off")
    collection.update(off, enabled=False)
    with pytest.raises(error, match=f"^{name} not found: slug 'zz'$"):
        collection.get_many_by_slug(["off", "zz", "yy"], strict=True)
    with pytest.raises(error, match=f"^Enabled {name.lower()} not found: slug 'off'$"):
        collection.get_many_by_slug(["off"], enabled=True, strict=True)


@pytest.mark.parametrize(
    ("wrong", "named"),
    [
        ([1], "slug .* int"),
        (["a", None], "slug .* None"),
        (5, "slugs .* int"),
        (None, "slugs .* None"),
        (b"ab", "bytes"),
    ],
    ids=repr,
)
def test_a_slug_is_text(kind: Members, wrong: object, named: str) -> None:
    with pytest.raises(TypeError, match=named):
        kind[0].get_many_by_slug(wrong)


def test_a_slug_of_the_implicit_root_finds_nothing(service: TaxomeshService) -> None:
    root = service.repository.find_category_by_id(service._root_id)
    assert root is not None
    service.repository.save_category(root.model_copy(update={"slug": "root"}))
    assert service.categories.get_many_by_slug(["root"]) == {}
    with pytest.raises(TaxomeshCategoryNotFoundError, match="^Category not found: slug 'root'$"):
        service.categories.get_many_by_slug(["root"], strict=True)
