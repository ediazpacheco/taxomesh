"""The writes of an ``atomic()`` block of a file store reach the file together, in one write, or not at all.

The outermost block writes the file once, when it ends, and only when it changed the store. A block
that raises, or whose one write fails, leaves memory and the file as they were before it. A block
inside another one takes back only its own writes.
"""

import os
import threading
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pytest

from taxomesh.adapters.repositories.json_repository import JsonRepository
from taxomesh.adapters.repositories.yaml_repository import YamlRepository
from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import Category, Item, Tag
from taxomesh.exceptions import TaxomeshDuplicateExternalIdError, TaxomeshRepositoryError

type FileKind = Literal["json", "yaml"]
type FileRepository = JsonRepository | YamlRepository

REPLACE = "taxomesh.adapters.repositories._file.os.replace"

pytestmark = pytest.mark.parametrize("kind", ["json", "yaml"])


class Failed(Exception):
    """Raised inside a block to make it fail."""


def _open(kind: FileKind, path: Path) -> FileRepository:
    return JsonRepository(path) if kind == "json" else YamlRepository(path)


def _item(name: str, *, external_id: str | None = None) -> Item:
    return Item(item_id=uuid4(), name=name, external_id=external_id)


def _names(repo: FileRepository) -> list[str]:
    return [item.name for item in repo.list_items(enabled=None)]


def _count_file_writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each rename that puts a new file in place."""
    rename, renames = os.replace, []

    def replace(source: str, destination: str) -> None:
        renames.append(destination)
        rename(source, destination)

    monkeypatch.setattr(REPLACE, replace)
    return renames


def test_a_block_writes_the_file_once(kind: FileKind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)
    renames = _count_file_writes(monkeypatch)

    with repo.atomic():
        repo.save_item(_item("a"))
        repo.save_item(_item("b"))
        repo.save_tag(Tag(tag_id=uuid4(), name="t"))
        assert renames == []

    assert len(renames) == 1
    assert _names(_open(kind, path)) == ["a", "b"]


def test_a_member_that_stores_a_row_and_its_links_writes_the_file_once(
    kind: FileKind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = TaxomeshService(_open(kind, tmp_path / f"store.{kind}"))
    parent = svc.categories.create("parent")
    renames = _count_file_writes(monkeypatch)

    child = svc.categories.create("child")
    svc.categories.add_parent(child, parent)
    svc.categories.move(child, from_parent=parent, to_parent=None)

    assert len(renames) == 3


def test_a_block_that_changes_nothing_does_not_write(
    kind: FileKind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _open(kind, tmp_path / f"store.{kind}")
    renames = _count_file_writes(monkeypatch)

    with repo.atomic():
        repo.list_items()
        repo.delete_item(uuid4())

    assert renames == []


def test_a_block_that_raises_leaves_memory_and_the_file_as_before(kind: FileKind, tmp_path: Path) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)
    kept = repo.save_item(_item("kept"))
    text = path.read_bytes()

    with pytest.raises(Failed), repo.atomic():
        repo.save_item(_item("lost"))
        repo.delete_item(kept.item_id)
        raise Failed

    assert _names(repo) == ["kept"]
    assert path.read_bytes() == text


def test_a_block_whose_file_write_fails_leaves_memory_and_the_file_as_before(
    kind: FileKind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)
    repo.save_item(_item("kept"))
    text = path.read_bytes()

    with monkeypatch.context() as patch:
        patch.setattr(REPLACE, lambda source, destination: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(TaxomeshRepositoryError, match="disk full"), repo.atomic():
            repo.save_item(_item("lost"))
            repo.save_item(_item("lost too"))

    assert _names(repo) == ["kept"]
    assert path.read_bytes() == text
    repo.save_item(_item("later"))
    assert _names(_open(kind, path)) == ["kept", "later"]


def test_a_block_inside_another_takes_back_only_its_own_writes(kind: FileKind, tmp_path: Path) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)

    with repo.atomic():
        repo.save_category(Category(category_id=uuid4(), name="outer"))
        with pytest.raises(Failed), repo.atomic():
            repo.save_item(_item("inner"))
            raise Failed
        links_inside = repo.list_category_parent_links()
        repo.save_item(_item("outer"))

    assert _names(repo) == _names(_open(kind, path)) == ["outer"]
    # The inner block put back exactly what the store held: it added no link for the new category.
    assert links_inside == []


def test_a_write_that_a_check_refuses_changes_nothing_in_its_block(kind: FileKind, tmp_path: Path) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)

    with repo.atomic():
        repo.save_item(_item("first", external_id="one"))
        with pytest.raises(TaxomeshDuplicateExternalIdError):
            repo.save_item(_item("refused", external_id="one"))
        repo.save_item(_item("second"))

    assert _names(_open(kind, path)) == ["first", "second"]


def test_only_the_thread_of_the_block_is_in_a_transaction(kind: FileKind, tmp_path: Path) -> None:
    repo = _open(kind, tmp_path / f"store.{kind}")
    seen: dict[str, bool] = {"before": repo.in_transaction}

    def look() -> None:
        seen["another thread"] = repo.in_transaction

    with repo.atomic():
        with repo.atomic():
            pass
        seen["inside, after a block inside it"] = repo.in_transaction
        other = threading.Thread(target=look)
        other.start()
        other.join()
    seen["after"] = repo.in_transaction

    assert seen == {
        "before": False,
        "inside, after a block inside it": True,
        "another thread": False,
        "after": False,
    }


def test_a_block_does_not_start_on_a_file_that_another_writer_changed(kind: FileKind, tmp_path: Path) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)
    _open(kind, path).save_item(_item("theirs"))
    entered = False

    with pytest.raises(TaxomeshRepositoryError, match="changed since this repository read it"), repo.atomic():
        entered = True

    assert not entered


def test_a_block_does_not_replace_a_file_that_another_writer_changed_meanwhile(kind: FileKind, tmp_path: Path) -> None:
    path = tmp_path / f"store.{kind}"
    repo = _open(kind, path)

    with pytest.raises(TaxomeshRepositoryError, match="changed since this repository read it"), repo.atomic():
        repo.save_item(_item("mine"))
        _open(kind, path).save_item(_item("theirs"))

    assert _names(repo) == []
    assert _names(_open(kind, path)) == ["theirs"]
