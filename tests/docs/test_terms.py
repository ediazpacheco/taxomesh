"""The pages and the library's own text use the term that the terminology list gives.

A category with no parent is a "root category". The earlier term, "top level", named the same
categories with a second word, beside ``list_roots()`` and ``graph.roots``. The pages, the
docstrings, the messages and the help of the commands are read here. The entries of the changelog
are not: a published entry keeps the words of its release. A migration that exists is not edited
either.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EARLIER_TERM = re.compile(r"top[- ]level", re.IGNORECASE)
# The one line that names the earlier term, to say that it is not used.
THE_RULE = 'Never "top level" or "top-level category".'


def _texts() -> list[Path]:
    pages = [REPO_ROOT / name for name in ("README.md", "CONTRIBUTING.md", "CLAUDE.md", "llms.txt")]
    pages += sorted((REPO_ROOT / "docs").glob("*.md"))
    pages += sorted((REPO_ROOT / "examples").rglob("*.yaml"))
    library = [
        path
        for path in sorted((REPO_ROOT / "taxomesh").rglob("*"))
        if path.suffix in {".py", ".html", ".js"} and "migrations" not in path.parts
    ]
    return pages + library


@pytest.mark.parametrize("path", _texts(), ids=lambda path: str(path.relative_to(REPO_ROOT)))
def test_no_text_says_top_level_for_a_root_category(path: Path) -> None:
    offenders = [
        f"{number}: {line.strip()}"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if EARLIER_TERM.search(line.replace(THE_RULE, ""))
    ]

    assert not offenders, f"{path.name} says top level: {offenders}"


def test_the_terminology_list_gives_the_term() -> None:
    glossary = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    assert "| root category | A category that has no parent." in glossary
    assert THE_RULE in glossary
