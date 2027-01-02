# taxomesh

taxomesh is a Python library that stores categories with more than one parent, and a separate order under each parent.
It also puts one item in several categories, and relates one item to another by a type that you name.
Its collections support operations familiar from Python's built-in containers.
Store the taxonomy in YAML, JSON or the Django ORM, or supply your own backend.

[![CI](https://github.com/ediazpacheco/taxomesh/actions/workflows/ci.yml/badge.svg)](https://github.com/ediazpacheco/taxomesh/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/taxomesh.svg)](https://pypi.org/project/taxomesh/)
[![Python versions](https://img.shields.io/pypi/pyversions/taxomesh.svg)](https://pypi.org/project/taxomesh/)
[![Typed](https://img.shields.io/badge/types-mypy--strict-blue.svg)](https://github.com/ediazpacheco/taxomesh)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/ediazpacheco/taxomesh/blob/main/LICENSE)

## When to use it

Use it when a category needs several parents, an item belongs in several categories, or the order
depends on where it appears. The categories and their parent links form a directed acyclic graph (DAG), not a tree. Such a classification is also named a polyhierarchy.

![Music has Jazz and Favorites as children. Jazz also has Genres as a parent. One Kind of Blue item has separate category links in Jazz and Favorites, with sort_index 0 and 10.](https://raw.githubusercontent.com/ediazpacheco/taxomesh/603a920164858b03784b55061e17eaf17e10db22/docs/images/category-graph.svg)

The quick start below builds this example. Music has two children, and Jazz has two parents. Kind of Blue is one item
with two category links. Each category link has its own `sort_index`; lower values come first within that category.

| Example | What taxomesh stores |
|---|---|
| Jazz appears under both Music and Genres | One category with two parent links |
| An article appears in several editorial collections | One item with a category link and an order in each category |
| A recording is a cover of another recording | A directed item-to-item relation named `covers` |

An item or category can stand for one of your records, such as a product, article or track,
through its optional `external_id`. For a tree or for flat tags, another package is simpler: see [Compared with other packages](https://github.com/ediazpacheco/taxomesh/blob/main/docs/comparison.md).

## Installation

Requires **Python 3.13+**.

```bash
pip install taxomesh             # the library
pip install "taxomesh[cli]"      # with the taxomesh command (typer, rich)
pip install "taxomesh[django]"   # with the Django ORM backend and admin
```

## Quick start

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from taxomesh import TaxomeshService
from taxomesh.repositories import YamlRepository

# Temporary storage for this example.
with TemporaryDirectory() as directory:
    svc = TaxomeshService(YamlRepository(Path(directory) / "taxonomy.yaml"))

    # Jazz is one category with two parents.
    music = svc.categories.create(name="Music")
    genres = svc.categories.create(name="Genres")
    jazz = svc.categories.create(name="Jazz")
    favorites = svc.categories.create(name="Favorites")
    svc.categories.add_parent(jazz, music)
    svc.categories.add_parent(jazz, genres)
    svc.categories.add_parent(favorites, music)

    # Your catalog keeps the album record.
    album = svc.items.create(name="Kind of Blue", external_id="catalog:42")
    jazz_link = svc.items.add_to_category(album, jazz, sort_index=0)
    favorites_link = svc.items.add_to_category(album, favorites, sort_index=10)
    featured = svc.tags.create(name="featured")
    svc.items.add_tag(album, featured)

    # Read through the graph and the collection interface.
    graph = svc.load_graph()
    node = graph[jazz]
    assert sorted(parent.category.name for parent in node.parents) == ["Genres", "Music"]
    assert [item.name for item in node.items] == ["Kind of Blue"]
    assert {child.category.name for child in graph[music].children} == {"Jazz", "Favorites"}
    assert graph[favorites].items[0].item_id == album.item_id
    assert (jazz_link.sort_index, favorites_link.sort_index) == (0, 10)
    assert svc.items.get_by_external_id("catalog:42").item_id == album.item_id
    assert svc.items[album.item_id].name == "Kind of Blue"
    assert svc.items.get_by_slug("no-such-slug") is None
    assert [item.name for item in svc.items.list(tag=featured)] == ["Kind of Blue"]
```

## The collection interface

Categories, items and tags take subscript, `get`, `in`, `len` and `del` as a `dict` does.
`coll` is `svc.categories`, `svc.items` or `svc.tags`. A row is the stored value of a category,
an item or a tag. A key is a row or its `UUID`. Tags have no slug, no external id and no search.

| Form | Returns | On a miss |
|---|---|---|
| `coll[key]` | the row | raises `Taxomesh<X>NotFoundError`, a `KeyError` |
| `coll.get(key, default=None, /)` | the row | `default` |
| `key in coll` | `bool` | `False` |
| `len(coll)` | `int` | `0` |
| `del coll[key]` | `None` | raises |
| `coll.get_by_slug(s)`, `coll.get_by_external_id(x)` | the row | `None` |
| `coll.get_many(keys)` | a new `dict` | the key is left out; with `strict=True`, raises |
| `coll.list(...)`, `coll.search(...)` | a `tuple` | `()`; a filter naming an entity that is not stored raises; a key of `external_ids` is left out, or raises with `strict=True` |

The collections are not mappings and do not iterate ([why](https://github.com/ediazpacheco/taxomesh/blob/main/docs/design.md#the-law-subscript-raises-get-never-does)):
`coll.list(...)` lists the rows, and `len()` counts them all. `svc.items.list` and `svc.categories.list`
also take `limit` and `offset`, and return one page: the listing sliced, `full[offset:offset + limit]`
([Pages](https://github.com/ediazpacheco/taxomesh/blob/main/docs/python-api.md#pages)). They also take
`external_ids`, a sequence of your external ids, and then list the rows that hold them, in your order.
`svc.items.count(...)` and `svc.categories.count(...)` return `len(list(...))` for the same arguments
([Your order, counts and `strict`](https://github.com/ediazpacheco/taxomesh/blob/main/docs/python-api.md#your-order-counts-and-strict)).

## What it does

- **Multi-parent categories**: a category has any number of parents, and a cycle raises
  `TaxomeshCycleError`.
- **An order under each parent**: every parent link and category link carries its own `sort_index`,
  which `reorder` and `move` change.
- **External ids**: a `str`, an `int` or a `UUID`, stored as text and unique within its kind. You
  look them up one at a time or in bulk.
- **Tags and typed relations**: free-form tags, and directed item-to-item relations of types that
  you name, such as `covers` or `version_of`. `get_many_related_items` reads the relations of many items
  in two storage reads, in one direction or both.
- **Fuzzy search**: ranked, typo-tolerant and accent-insensitive, on names and slugs. An external id
  matches as a substring only. It uses rapidfuzz and needs no search server.
- **Graph snapshots**: `svc.load_graph()` holds one node per category, however many paths reach it.
- **Frozen rows**: `update` returns a new row. For a category or an item, `expected_version` makes
  it conditional.
- **A cache per service**: a service caches most reads for `cache_ttl` seconds, 5 by default, and a
  write clears the cache of its own service only.
- **Storage**: YAML, JSON or the Django ORM, chosen in code or in a `taxomesh.toml`, or your own
  backend implementing `TaxomeshRepositoryBase`. With no argument, `TaxomeshService()` takes its
  storage from `taxomesh.toml` in the working directory. The default store is `data/taxomesh.yaml`.
- **Integrations**: the `taxomesh` command, the Django admin with its graph view, and HTTP request
  schemas, serializers and an error mapping that need no web framework.
- **Errors**: every error class inherits `TaxomeshError`. A not-found error is also a `KeyError`,
  and a validation error also a `ValueError`.

## Design and checks

The [design notes](https://github.com/ediazpacheco/taxomesh/blob/main/docs/design.md) explain the decisions and name the tests that enforce them.
The three shipped storage backends share a [contract suite](https://github.com/ediazpacheco/taxomesh/blob/main/tests/adapters/repositories/test_repository_contract.py).
CI also runs [runnable documentation examples](https://github.com/ediazpacheco/taxomesh/blob/main/tests/docs/test_doc_examples.py) and [query-count tests for bulk category links](https://github.com/ediazpacheco/taxomesh/blob/main/tests/contrib/django/test_django_item_category_link_queries.py).

[File backends](https://github.com/ediazpacheco/taxomesh/blob/main/docs/repositories.md#file-backends) have one writer and rewrite the whole store on each write, or once for a `svc.atomic()` block.
Use the Django backend when processes share a taxonomy.

## Used in production

[LetrasTango](https://letrastango.com/contacto/) is a project by the same author.
It uses the Django backend to organize tango works and artists.
It keeps editorial content in its own models, linked through `external_id`.
Named relations such as `lyrics_by`, `music_by` and `interpreter_by` supply credits and related-work lists.
LetrasTango reads relations in batches to find works by the same creators and to add artist names
to its search index. Fuzzy search supplies candidates for search and autocomplete;
LetrasTango applies its own ranking.
Category links supply curated sections, such as the home page's essential artists.
LetrasTango draws its [artist graph](https://letrastango.com/grafo/) from those relations. The page is its own code, not a part of taxomesh.

## Documentation

| Page | Covers |
|---|---|
| [Compared with other packages](https://github.com/ediazpacheco/taxomesh/blob/main/docs/comparison.md) | When taxomesh fits, and when a tree or tag package fits better |
| [Python API](https://github.com/ediazpacheco/taxomesh/blob/main/docs/python-api.md) | Every member, with runnable examples |
| [`llms.txt`](https://github.com/ediazpacheco/taxomesh/blob/main/llms.txt) | The whole Python API on one page, for an AI coding agent |
| [Repositories](https://github.com/ediazpacheco/taxomesh/blob/main/docs/repositories.md) | The three backends, and writing your own |
| [Configuration](https://github.com/ediazpacheco/taxomesh/blob/main/docs/configuration.md) | `taxomesh.toml` |
| [CLI reference](https://github.com/ediazpacheco/taxomesh/blob/main/docs/cli.md) | Every command and global option |
| [Django integration](https://github.com/ediazpacheco/taxomesh/blob/main/docs/django-integration.md) | The app, the admin, and bridging your models |
| [HTTP API integration](https://github.com/ediazpacheco/taxomesh/blob/main/docs/http-api-integration.md) | Request schemas, serializers and error mapping |
| [Design](https://github.com/ediazpacheco/taxomesh/blob/main/docs/design.md) | The architecture and the decisions behind the surface, for contributors |
| [Changelog](https://github.com/ediazpacheco/taxomesh/blob/main/CHANGELOG.md) | What each release changed |

## Stability and versioning

taxomesh uses [Semantic Versioning](https://semver.org/): what `taxomesh`, `taxomesh.repositories`,
`taxomesh.contrib.api` and `taxomesh.contrib.django` export, and the repository port, change
incompatibly only in a major release. A minor release adds only optional members to the port, so your
backend keeps working. The [changelog](https://github.com/ediazpacheco/taxomesh/blob/main/CHANGELOG.md) names every breaking change.

taxomesh supports Python 3.13 and 3.14, and Django 6.x on SQLite and PostgreSQL.

## Development

Contributions are welcome: see [CONTRIBUTING.md](https://github.com/ediazpacheco/taxomesh/blob/main/CONTRIBUTING.md) for the setup and the quality gates.
Licensed under [MIT](https://github.com/ediazpacheco/taxomesh/blob/main/LICENSE).
