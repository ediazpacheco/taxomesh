"""A reorder and a move give a repository all their links in one call, when it takes a batch.

``items.reorder``, ``items.move``, ``categories.reorder`` and ``categories.move`` store the links that
they order through ``TaxomeshBatchRepositoryBase`` on a repository that implements it. On any other
repository, they store the links one at a time, with the same result.
"""

import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from taxomesh.adapters.repositories.json_repository import JsonRepository
from taxomesh.adapters.repositories.yaml_repository import YamlRepository
from taxomesh.application.service import TaxomeshService
from taxomesh.exceptions import TaxomeshRepositoryError
from taxomesh.ports.repository import TaxomeshBatchRepositoryBase, TaxomeshRepositoryBase
from tests.service.conftest import BACKEND_PARAMS, _build_repository

SIZE = 4


@TaxomeshRepositoryBase.register
class LinkWriteRecorder:
    """Forward the port to a repository, and count the calls that store links.

    The class registers with the port only, so the service stores links through it one at a time.
    """

    def __init__(self, wrapped: TaxomeshRepositoryBase) -> None:
        self._wrapped = wrapped
        self.calls: Counter[str] = Counter()
        self.failure: TaxomeshRepositoryError | None = None

    # Any: a proxy forwards whatever attribute the wrapped repository has.
    def __getattr__(self, name: str) -> Any:
        if name.startswith("save_") and "_link" in name:
            self.calls[name] += 1
        if name.endswith("_links") and name.startswith("save_") and self.failure is not None:
            raise self.failure
        return getattr(self._wrapped, name)


@TaxomeshBatchRepositoryBase.register
class BatchLinkWriteRecorder(LinkWriteRecorder):
    """A recorder that also claims the extension, for a repository that implements it."""


class Scene:
    """A parent that holds ``SIZE`` items and ``SIZE`` categories, and one entity of each kind outside it."""

    def __init__(self, repository: LinkWriteRecorder) -> None:
        self.repository = repository
        self.svc = TaxomeshService(repository, cache_ttl=0)
        self.parent, self.other = self.svc.categories.create("Parent"), self.svc.categories.create("Other")
        self.items = [self.svc.items.create(f"i{n}") for n in range(SIZE)]
        self.children = [self.svc.categories.create(f"c{n}") for n in range(SIZE)]
        for item, child in zip(self.items, self.children, strict=True):
            self.svc.items.place_in(item, self.parent)
            self.svc.categories.add_parent(child, self.parent)
        self.item, self.child = self.svc.items.create("moved"), self.svc.categories.create("moved")
        self.svc.items.place_in(self.item, self.other)
        self.svc.categories.add_parent(self.child, self.other)
        repository.calls.clear()

    def order(self) -> list[tuple[str, int]]:
        """Return the name and the sort index of each link of the parent, items first."""
        items, categories = self.svc.items.get_many, self.svc.categories.get_many
        placements = self.repository.list_item_parent_links(category_ids=[self.parent.category_id])
        links = self.repository.list_category_parent_links(parent_category_ids=[self.parent.category_id])
        names = {key: row.name for key, row in items([lnk.item_id for lnk in placements]).items()}
        names |= {key: row.name for key, row in categories([lnk.category_id for lnk in links]).items()}
        return [(names[lnk.item_id], lnk.sort_index) for lnk in placements] + [
            (names[lnk.category_id], lnk.sort_index) for lnk in links
        ]


KEPT_ITEMS = [(f"i{n}", n) for n in range(SIZE)]
KEPT_CHILDREN = [(f"c{n}", n) for n in range(SIZE)]

# Each write, the member of the extension that stores its links, and the order that it gives.
WRITES: dict[str, tuple[Callable[[Scene], object], str, list[tuple[str, int]]]] = {
    "items.reorder": (
        lambda s: s.svc.items.reorder(s.parent, s.items[::-1]),
        "save_item_parent_links",
        [("i3", 0), ("i2", 1), ("i1", 2), ("i0", 3), *KEPT_CHILDREN],
    ),
    "items.reorder, an item given twice": (
        lambda s: s.svc.items.reorder(s.parent, [s.items[3], s.items[0], s.items[1], s.items[2], s.items[3]]),
        "save_item_parent_links",
        [("i0", 1), ("i1", 2), ("i2", 3), ("i3", 4), *KEPT_CHILDREN],
    ),
    "items.move": (
        lambda s: s.svc.items.move(s.item, from_category=s.other, to_category=s.parent, before=s.items[1]),
        "save_item_parent_links",
        [("i0", 0), ("moved", 1), ("i1", 2), ("i2", 3), ("i3", 4), *KEPT_CHILDREN],
    ),
    "categories.reorder": (
        lambda s: s.svc.categories.reorder(s.parent, s.children[::-1]),
        "save_category_parent_links",
        [*KEPT_ITEMS, ("c3", 0), ("c2", 1), ("c1", 2), ("c0", 3)],
    ),
    "categories.move": (
        lambda s: s.svc.categories.move(s.child, from_parent=s.other, to_parent=s.parent, before=s.children[1]),
        "save_category_parent_links",
        [*KEPT_ITEMS, ("c0", 0), ("moved", 1), ("c1", 2), ("c2", 3), ("c3", 4)],
    ),
}


@pytest.fixture(params=BACKEND_PARAMS)
def repository(request: pytest.FixtureRequest, tmp_path: Path) -> TaxomeshRepositoryBase:
    """A fresh repository of each backend."""
    repo: TaxomeshRepositoryBase = _build_repository(request, tmp_path)
    return repo


@pytest.mark.parametrize("write", WRITES)
def test_the_links_go_in_one_batch_when_the_repository_takes_it(
    write: str, repository: TaxomeshRepositoryBase
) -> None:
    call, member, order = WRITES[write]
    takes_batches = isinstance(repository, TaxomeshBatchRepositoryBase)
    scene = Scene(BatchLinkWriteRecorder(repository) if takes_batches else LinkWriteRecorder(repository))

    call(scene)

    assert scene.order() == order
    if takes_batches:
        assert scene.repository.calls == {member: 1}
    else:
        assert set(scene.repository.calls) == {member.removesuffix("s")}


@pytest.mark.parametrize("write", WRITES)
def test_a_repository_without_the_extension_gets_the_links_one_at_a_time(
    write: str, repository: TaxomeshRepositoryBase
) -> None:
    call, member, order = WRITES[write]
    scene = Scene(LinkWriteRecorder(repository))

    call(scene)

    assert scene.order() == order
    assert set(scene.repository.calls) == {member.removesuffix("s")}


def test_an_empty_order_makes_no_write(tmp_path: Path) -> None:
    scene = Scene(BatchLinkWriteRecorder(JsonRepository(tmp_path / "store.json")))
    order = scene.order()

    scene.svc.items.reorder(scene.parent, [])
    scene.svc.categories.reorder(scene.parent, [])

    assert not scene.repository.calls
    assert scene.order() == order


@pytest.mark.django_db
@pytest.mark.parametrize("write", WRITES)
def test_a_batch_that_fails_on_django_leaves_the_old_order(write: str) -> None:
    pytest.importorskip("django", reason="django not installed")
    from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

    scene = Scene(BatchLinkWriteRecorder(DjangoRepository()))
    links = scene.repository.list_item_parent_links(), scene.repository.list_category_parent_links()
    scene.repository.failure = TaxomeshRepositoryError("The batch failed")

    with pytest.raises(TaxomeshRepositoryError, match="The batch failed"):
        WRITES[write][0](scene)

    assert (scene.repository.list_item_parent_links(), scene.repository.list_category_parent_links()) == links


# The file writes of each member: one for the links, and one for each link that a move deletes.
FILE_WRITES = {
    "items.reorder": 1,
    "items.reorder, an item given twice": 1,
    "items.move": 2,
    "categories.reorder": 1,
    "categories.move": 2,
}


@pytest.mark.parametrize("backend", [JsonRepository, YamlRepository])
@pytest.mark.parametrize("write", WRITES)
def test_a_file_backend_writes_its_file_once_for_the_links(
    write: str,
    backend: type[JsonRepository] | type[YamlRepository],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene = Scene(BatchLinkWriteRecorder(backend(tmp_path / "store")))
    writes: list[object] = []
    replace = os.replace

    def counted(source: str, target: Path) -> None:
        writes.append(target)
        replace(source, target)

    monkeypatch.setattr("taxomesh.adapters.repositories._file.os.replace", counted)
    WRITES[write][0](scene)

    assert len(writes) == FILE_WRITES[write]
    reopened = backend(tmp_path / "store")
    assert reopened.list_item_parent_links() == scene.repository.list_item_parent_links()
    assert reopened.list_category_parent_links() == scene.repository.list_category_parent_links()
