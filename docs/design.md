# Design

This page describes how taxomesh is built, and why its public surface looks the way it does. It is
for contributors: each rule says what it protects and which test enforces it. When the code or a
test disagrees with this page, the disagreement is a defect to fix, not a new rule. A rule changes on
this page, in the same change as the code.

Other rules have their own pages:

- the code conventions, the checks and what a contribution needs: [CONTRIBUTING.md](../CONTRIBUTING.md);
- each member, its arguments and its errors: the [Python API](python-api.md);
- the tools and the dependencies: `pyproject.toml`.

To learn how to use the library, read the [README](../README.md) first.

The code blocks below run top to bottom as one script, and the documentation tests execute them.

## Architecture

Dependencies point inward: `adapters → application → domain`.

| Module | Holds |
|---|---|
| `domain/` | The models (`Category`, `Item`, `Tag` and the four links), the read models (`graph.py`, `related.py`, `info.py`), cycle detection (`dag.py`), the per-path drawing walk (`paths.py`), the limits (`constants.py`), and the public types (`refs.py`, `types.py`) |
| `ports/repository.py` | `TaxomeshRepositoryBase`, the storage port, a `typing.Protocol`, and `TaxomeshOptionalRepositoryBase`, the members that a backend may have beside it |
| `application/` | `TaxomeshService`, the three collections under `collections/`, and search |
| `adapters/repositories/` | `YamlRepository`, `JsonRepository` and `DjangoRepository` |
| `adapters/cli/` | The `taxomesh` command (Typer); the `cli` extra installs its dependencies |
| `contrib/api/` | HTTP request schemas, serializers and error mapping, which need no web framework |
| `contrib/django/` | The ORM models, migrations and admin behind `DjangoRepository` |
| `exceptions.py` | The error classes |
| `_config.py` | The composition root: reads `taxomesh.toml` and builds the adapter it names |
| `repositories.py` | Re-exports the three adapters |
| `utils/memoize.py` | The read cache |

No module under `application/` imports an adapter or an integration, lazily or not, and
`tests/test_architecture.py` asserts it. `TaxomeshService.__init__` reaches `_config.py`, lazily,
only when it is given no repository.

**One entry point.** `TaxomeshService(repository=None, *, config_path=None, cache_ttl=5.0)` is the
entry point. Apart from a repository, which chooses the storage, it is the only class that a caller
builds to use the Python API. Given no repository, the service takes its storage from
`taxomesh.toml` ([Configuration](configuration.md)), or by default from a YAML file at the YAML
adapter's default path. A `config_path` that names no file raises `TaxomeshConfigError`: only the
`taxomesh.toml` of the working directory may be absent. The members for categories, items and tags
are on `svc.categories`, `svc.items` and `svc.tags`, and the graph snapshot is `svc.load_graph()`.

**An adapter keeps its own defaults.** Only `yaml_repository.py` and `json_repository.py` define a
default file path (`DEFAULT_YAML_PATH`, `DEFAULT_JSON_PATH`). When `taxomesh.toml` names a file
backend and no path, `_config.py` builds the backend with no path argument, so the adapter applies
its own default. `_config.py` imports the two constants only to report which path a configuration
resolves to. It never repeats their values. `tests/service/test_service_config.py` asserts that the
backend gets no path argument and that `_config.py` writes no file path.

**The port.** It reports absence, and the service raises:

- The port, `TaxomeshRepositoryBase`, is a `typing.Protocol`, so a backend inherits nothing. mypy
  checks that a backend has the members of the port. The service looks for each of them by its name
  when it is built, and its `TypeError` names the ones that a repository lacks
  ([Write your own backend](repositories.md#write-your-own-backend)).
  `tests/service/test_required_members.py` asserts it.
- `TaxomeshOptionalRepositoryBase` is a second `Protocol`, with the 11 members that a backend may
  have beside the port. With a member, the service does that work in storage: it reads a page, orders
  the identifiers of a recursive item page, stores many links in one write, finds the last link of a
  category, counts, or finds the implicit root by its name. Without the member, the service does the
  same work through the port, and gives the same result
  ([Optional members](repositories.md#optional-members)).
- The service looks for each optional member by its name too, once, when it is built. So a backend
  may have any member without the others, and a new optional member changes nothing for a backend
  that lacks it. The service never asks `isinstance`: it does not see a member that `__getattr__`
  gives, and it needs every member of a `Protocol`. `tests/service/test_optional_members.py` asserts it.
- A port lookup is `get_*` and returns `None` on a miss. A batch lookup is `get_many_*`, a listing
  is `list_*`, and a count is `count_*`: the verbs of the collections, with the entity named after
  them. So `items.get_by_slug` reads through `get_item_by_slug`. No name means one thing on the port and another on the service.
- `save_category` and `save_item` return the stored row.
- `atomic()` stores the writes of its block together, or none of them when the block raises. Django
  runs the block as one transaction. A file backend writes its file once, when the outermost block
  ends, and puts its memory back when a block raises. `svc.atomic()` is the same block for a caller.
  `tests/adapters/repositories/test_repository_contract.py` and `tests/service/test_atomic_block.py`
  assert it.
- A block keeps out every other block of the same repository object. On Django, it keeps out every
  block on the database: its first statement locks the implicit root's row, or on SQLite the whole
  database.
- Each member that writes runs in one block and makes its reads inside it. So no other write lands
  between its checks and its writes. `tests/service/test_concurrent_writes.py` asserts it.
- Cascades on delete are part of the port contract. `tests/service/test_delete_cascade.py` holds the
  four implementations to them: `YamlRepository`, `JsonRepository`, `DjangoRepository` and the
  tests' `InMemoryRepository`.

## Names

A type's name says what kind of thing it is:

| Kind | Name | Example |
|---|---|---|
| A public `Protocol` or `ABC` | ends in `Base` | `TaxomeshRepositoryBase` |
| A domain model | the noun, with no suffix | `Category`, `Item`, `Tag` |
| A link between two entities | ends in `Link` | `CategoryParentLink` |
| The collection of one kind of entity | ends in `Collection` | `CategoryCollection` |
| A storage adapter | ends in `Repository`; an acronym is written as a word | `YamlRepository`, `JsonRepository` |
| The service | ends in `Service` | `TaxomeshService` |
| An error | `Taxomesh`, what failed, then `Error` | `TaxomeshCycleError` |
| An HTTP request schema | ends in `Request` | `CreateCategoryRequest` |

`tests/test_architecture.py` asserts the `Base` suffix. `tests/test_packaging.py` asserts that
`YamlRepository` has no alias spelled `YAMLRepository`.

These rules apply to the name of a member:

- No public name of the service, its collections or the port contains `_for_`.
- `_by_` names the field of the row that a member finds rows by. For a lookup it is a unique key:
  `_by_id`, `_by_slug` or `_by_external_id`. A field that several rows can share, the name, is
  for a listing alone: the port's `list_categories_by_name`. `_by_` never names a filter over a
  relation: the categories an item is in are `categories.list(item=…)`.
- The first word of a name tells what the member returns. `list` returns a sequence. `get` returns
  one row or `None`, and `get_many` a mapping, on the collections and on the port. `count` returns an `int`. A sequence of rows comes from a `list` member alone, or from `search`:
  the root categories are `categories.list_roots()`. The one exception is outside the port:
  `DjangoRepository.get_enabled_categories_queryset()` returns a `QuerySet`, as Django's
  `get_queryset()` does.

- A method starts with a verb, and what a noun names is a property. `node.ancestors`, `graph.roots`
  and `svc.info` are properties. `svc.load_graph()`, `related.list_items_by_relation_type()` and
  `graph.walk()` are methods. `load` reads a whole snapshot from storage, as `json.load` reads a
  whole document. The one exception is `atomic()`, the name that Django gives the same block.
- A link is added and removed: `add_parent` and `remove_parent`, `add_to_category` and
  `remove_from_category`, `add_tag` and `remove_tag`, `add_relation` and `remove_relation`. Each
  `add_` member has its `remove_`. The words after the verb give the direction: the item goes into
  the category, so the member is `add_to_category`, and the tag goes onto the item, so it is
  `add_tag`.
- One concept has one name, in the service, the port, the models, the Django integration, the
  commands, the HTTP schemas and the docs. An item in a category is an `ItemCategoryLink`, a
  "category link" in the docs, stored in `taxomesh_item_category_link` and under `item_category_links`.
  "Parent" is for the parent of a category alone, and its identifier is `parent_category_id` in the
  port, the link model, a request schema and a command option. A category with no parent is a root
  category, which `list_roots()` and `graph.roots` list.

`tests/surface/test_api_law.py` asserts the first three rules, and `tests/surface/test_names.py` and
`tests/surface/test_item_category_link_names.py` the last three.

### Choosing a name

Before a public name is added or changed:

1. Write the call as a sentence, with its arguments. `items.add_to_category(item, category)` reads
   "add the item to the category". `items.add_category(item, category)` would read "add a category
   to the item", which is the other direction, so that name is wrong. A name is not right because
   it has the shape of its neighbors.
2. Compare it with the name that Python and Django give the same thing: `set.add` and
   `list.remove`, `QuerySet.order_by`, `SimpleListFilter`.
3. Prefer the explicit name to the short one: `_in_`, `_to_`, `_from_`, `_by_<field>`.
   `list_item_ids_in_categories` needs no glossary. A participle such as "placed" or "named" does.
4. Check the family and the [terminology](../CONTRIBUTING.md#terminology): the concept keeps the
   name that it already has, everywhere.
5. A name that fails these steps is renamed in a major release, and the changelog gives the old
   name and the new one. The cost of the rename to callers is not a reason to keep it.

<a id="the-law-subscript-raises-get-never-does"></a>

## The law: subscript raises, `get*` does not unless `strict`

A member's name predicts what it returns, what it does when the thing is absent, and what its
arguments mean. The three collections and the graph are containers, and
[The container law](python-api.md#the-container-law) lists every form a collection supports, with
an example.

- **The law is about absence.** A `get*` member does not raise for the key it was asked about. A
  miss is `None`, the supplied default, or a key left out of the returned dict. That answer is
  documented, so it is not a hidden failure. A listing that matches nothing returns an empty tuple.
  A batch lookup, or a `list` or `count` given `external_ids`, that the caller gives `strict=True`
  raises the not-found error for a key that it does not return, as `zip(strict=True)` raises for
  iterables of different lengths. The caller asks for the error, so it is not a hidden failure
  either.
- A subject or a filter that names an entity that is not stored is a wrong address, not a miss.
  Every member that takes one raises the not-found error of that entity.
- `list*` returns a tuple and `get_many*` a new dict, so a name never hides the container type.
  `get_by_<key>` names a unique key and returns the row or `None`.
- **Filters and options are keyword-only.** A positional parameter is an entity that the member
  acts on, as in `items.add_tag(item, tag)`. It can also be a key, the `name` of a new row, a search
  `query` or the type of a relation. `get` takes its default positionally, as `dict.get` does.
- **The member is on the collection of the entity it changes.** An operation that joins two
  entities is a member of the collection of the entity that it changes, and that entity comes
  first: `items.add_tag(item, tag)`.
- `enabled` is one filter with one meaning on every member that takes it as a filter.
  [The enabled filter](python-api.md#the-enabled-filter) says what each value selects and which
  default each member has.
- Every not-found error is a `KeyError` and every validation error a `ValueError`, so a caller who
  knows only the standard library catches them. [Errors](#errors) gives the rule for an argument of
  the wrong type.
- A collection does not iterate, and is not a `collections.abc.Mapping`, which builds `keys()`,
  `values()` and `==` on iteration. Iterating would read every row in a loop that hides that cost. It
  would also have to choose a meaning for `enabled` without telling the caller. So `iter()` and
  `reversed()` raise `TypeError`, and `list()` lists the rows instead. `len()` counts in storage, and a
  truth test calls it too.

## Errors

Every error class of the library inherits `TaxomeshError`, so one `except` clause catches every
failure that a member reports. No member hides a failure: a failure that the caller is not told
about is a defect. One case is documented instead of raised: `list_related_items` and `get_many_related_items`
skip a relation whose other end is not stored, with a `WARNING`.

For an argument of the wrong type, a member raises `TypeError`, as `int(None)` does. `TypeError` is
not a `TaxomeshError`: it is a mistake to fix, not a failure to handle. For a model field,
pydantic's lax mode decides what a wrong type is. Only the flags `recursive`, `fuzzy`,
`include_items` and `strict` are read as `if flag:`. A value of the right type that a check refuses
raises `TaxomeshValidationError`, as `int("ten")` raises `ValueError`. No `pydantic.ValidationError`
from a value that the caller passes leaves the service, its collections or the graph.

You can import every error class from `taxomesh`, except `TaxomeshGraphTooLargeError`. Only the HTTP
serializer raises that error, so `taxomesh.contrib.api.errors` defines it, beside the serializer.
[Errors](python-api.md#errors) shows the tree. `tests/test_exceptions.py` asserts the bases, and
`tests/test_packaging.py` asserts where each class is importable from.

## The public surface

`taxomesh/__init__.py` exports six groups of the public surface:

- the service, `TaxomeshService`;
- the errors;
- the seven models: `Category`, `Item`, `Tag` and the four links;
- the read models: `TaxomeshGraph`, `CategoryNode`, `RelatedItems`, `TaxomeshInfo` and
  `RepositoryInfo`;
- the storage port, `TaxomeshRepositoryBase`, and the members that a backend may have beside it,
  `TaxomeshOptionalRepositoryBase`;
- the public types: `ExternalId`, `UnsetType`, `UNSET`, `CategoryRef`, `ItemRef`, `TagRef` and
  `Direction`.

A type that a public signature uses is exported, so a caller can write the same annotation:
`external_id: ExternalId | UnsetType = UNSET` needs all three names. `ModelBase`, the models'
shared base, and `normalise_external_id`, the conversion behind `ExternalId`, are in no public
signature, so they are not exported. The collection classes are not exported either: a caller
reaches them through the service.

The storage adapters are imported from `taxomesh.repositories`, and importing that module imports
no Django. The HTTP modules are imported from `taxomesh.contrib.api`. `taxomesh` itself re-exports
neither. [`llms.txt`](../llms.txt) names every export. `tests/test_packaging.py` asserts the list
and each import, and `tests/docs/test_reference_pages.py` that `llms.txt` names them.

## Frozen rows

A row never changes in place. The models are frozen, `metadata` is frozen all the way down
(`FrozenDict` and `FrozenList` in `domain/types.py`), and `update` builds a new, validated row:

```python
from pathlib import Path

from taxomesh import TaxomeshService, TaxomeshVersionConflictError
from taxomesh.repositories import YamlRepository

Path("example.yaml").unlink(missing_ok=True)  # each run starts with an empty store
svc = TaxomeshService(YamlRepository("example.yaml"))
music = svc.categories.create("Music")
renamed = svc.categories.update(music, name="Recorded music", expected_version=music.version)
assert music.name == "Music" and renamed.name == "Recorded music"
try:
    music.name = "Sound"
except ValueError:
    pass
else:
    raise AssertionError("a row refuses assignment")
try:
    svc.categories.update(music, name="Again", expected_version=music.version)
except TaxomeshVersionConflictError:
    pass
else:
    raise AssertionError("a stale version is refused")
```

**Why:** a memoized read returns the same object to every caller within the cache's lifetime. If
rows were mutable, one caller's edit would change what the next caller reads, and change the
cache with it. With frozen rows, the mistake raises an error where it is made.

For the same reason, a sequence comes back as a tuple. A mapping comes back as a new dict on every
call, or as a read-only mapping in `RelatedItems.by_type`. A graph is a snapshot on every backend.
No row is hashable, since each holds a `metadata` dict.

`expected_version` is optimistic concurrency: the repository compares the stored version and writes
`version + 1` in one step. [Writing](python-api.md#writing) says what the caller sees.

`metadata` is plain JSON. taxomesh checks it where a caller's value comes in, not on the model. So
every backend stores the same values, and a store that holds another value still loads.
[Writing](python-api.md#writing) says what plain JSON accepts.

The freeze builds the `FrozenDict` and `FrozenList` objects of a model's `metadata`. It makes one
Python call for each dict and each list. It keeps a value of exactly `str`, `int`, `float`, `bool`
or `None`, not a subclass, where it reads it, with no call.

The shipped backends read the metadata that taxomesh wrote back as dicts and lists of such values.
So when a shipped backend reads a row or a link, the freeze cost grows with the dicts and lists in
its metadata. It does not grow with the number of values.
`tests/domain/test_metadata_freeze_cost.py` asserts the cost for a model built from such values.

Every `str` field of a model declares a `max_length`, as `Annotated[str, Field(max_length=N)]`, and
`domain/constants.py` names each limit. A model therefore refuses an oversized value when it is
built, whichever backend stores it. The text inside `metadata` has no such limit.
`tests/domain/test_models.py` and `tests/domain/test_constants.py` assert the limits field by
field. No test checks that a new field declares one.

## The root invariant

Storage keeps the implicit root, a category that no member of the service returns. A category is a
root category exactly when it has no other parent. Storage holds that as a parent link to the
implicit root:

```python
jazz = svc.categories.create("Jazz")
assert {c.name for c in svc.categories.list_roots()} == {"Recorded music", "Jazz"}

svc.categories.add_parent(jazz, renamed)
assert [c.name for c in svc.categories.list_roots()] == ["Recorded music"]
assert [node.category.name for node in svc.load_graph().roots] == ["Recorded music"]

svc.categories.remove_parent(jazz, renamed)
assert {c.name for c in svc.categories.list_roots()} == {"Recorded music", "Jazz"}
```

- `add_parent` deletes the link to the implicit root inside the same `atomic()` block, which on
  Django is one transaction. When a category loses its last parent, through `remove_parent`, `move`
  or the deletion of the parent, the link to the implicit root is stored again.
- `list_roots()` and `load_graph().roots` read the same links. So, on a store that keeps the port contract,
  they list the same categories for the same `enabled`.
- No signature names the implicit root: `None` stands for no parent in `move` and `reorder`.
  Every member treats the identifier of the implicit root as that of a category that is not
  stored. `get` answers `None`, and subscript or a filter raises not-found.
- A store that breaks the invariant is repaired. A file repository repairs it when it loads its
  file, or, in a file that holds no implicit root, in the write that stores the root. Django
  migration `0011_root_invariant` repairs it once, and `0012_implicit_root` stores the implicit root
  once and merges any duplicates.

**Why:** "root category" has one meaning, which every read agrees on. To list the root categories, a member
reads the links to the implicit root, then the rows that they name. It does not read the parents of
every category.

## The per-service cache

Each `TaxomeshService` owns one `ReadCache` (`utils/memoize.py`) and gives it to the three
collections it builds. A `@memoize` method reaches its owner's cache at call time.

- `cache_ttl` (5 seconds by default) is how long an entry is served, from the read that made it. An
  expired entry is dropped when its member stores the next one.
- A write through a service clears that service's entries, and no other service's. Each search
  corpus is held for the same lifetime.
- An item page cut from cached identifiers is not cached itself: its entry would outlive theirs, and
  the page would be older than `cache_ttl`. So the rows of an item page given `external_ids`, and of
  a recursive page on Django, come from storage on every call. `tests/service/test_list_pages.py`
  asserts it for the recursive page.
- There is no module-level cache registry. Nothing outside the objects that hold a cache keeps an
  entry alive.
- A read may be stale within `cache_ttl`. A write is not, since it reads what it changes from
  storage, never from the cache. So threads may share a service.
- A read inside a transaction is not cached and not served from the cache, whether the caller or the
  repository opened the transaction. The read sees the transaction's writes before they commit, and
  a rollback takes them back. The port's `in_transaction` says when an `atomic()` block, or a
  transaction of the database, is open on the calling thread. With Django's `ATOMIC_REQUESTS`, every
  read of a view is inside one. `tests/contrib/django/test_transaction_cache.py` asserts it.
- Each member that writes clears the cache when its own block ends. Inside a caller's
  `svc.atomic()` block that is before the commit, and another thread can then cache a row as it was
  before the block. So `svc.atomic()` clears the cache and both search corpora again when it ends,
  whether it raises or not. A read that started before the commit and stores its row after the clear
  still leaves the old row for up to `cache_ttl`. Inside a Django transaction that the caller opened around the block, the
  commit comes later still, and the service does not see it: such a row can be served for up to
  `cache_ttl`. `tests/contrib/django/test_atomic_block.py` asserts the first case.
- Code never builds a collection directly. A collection built another way would hold its own cache,
  and miss every entry that the service's collections primed.

**Why:** a cache shared across services would let one service's write clear another's entries,
and would make staleness depend on who else is running. Owned by one service, `cache_ttl` is the
only bound on staleness on Django: another process's write is seen once the entry expires. A file
repository reads its file once, so it never sees another writer's change
([one writer](repositories.md#file-backends)).

### Why category listings prime the cache and item listings do not

A category listing *primes* the per-row cache: it puts each row that it reads into the cache that
subscript, `get` and `in` read. It primes a row before it applies the `enabled` filter, so the
cached row is the stored row. A filtered listing reads, in one batch, only the rows that the cache
does not hold. So a tree walk, which passes each child as the `parent` of its next call, reads one
category through `get_category_by_id`: the category it starts at.

Item listings do not prime, because the cache has no size bound. An entry for each item would make
it grow with every item that a listing reads. So an item read after a listing costs one read.
`tests/service/test_memoize_priming.py` asserts both results and measures that cost.

## Entity or identifier

Every parameter that names a category, an item or a tag takes a row or its `UUID`, container keys
included. The aliases are `CategoryRef`, `ItemRef` and `TagRef`, and the parameter is a noun
(`category`, `parent`, `item`), never `…_id`:

```python
assert svc.categories[jazz] == svc.categories[jazz.category_id]

kind_of_blue = svc.items.create("Kind of Blue")
for wrong in ("Jazz", kind_of_blue):
    try:
        svc.categories[wrong]
    except TypeError:
        pass
    else:
        raise AssertionError("only a Category or a UUID names a category")
```

- Any value that is neither a row of that kind nor a `UUID` raises `TypeError` before storage is
  read, as `os.fspath` does for a path. A row of another kind raises too.
- The conversion happens once, at the collection boundary (`category_id_of` and its siblings in
  `domain/refs.py`). So the cache keys a read by the `UUID`, whichever form the caller passed.
- A batch lookup takes one key or a collection of them, as `str.startswith` takes one prefix or a
  tuple, and so does `relation_types`. The port takes a collection. `reorder` and a listing's
  `external_ids` take a sequence, because one row, or one key, is not an order.
- The port and the HTTP request schemas keep `UUID` and `…_id`.

**Why:** callers hold rows. A caller passes the row it holds, and does not take out its identifier
at every call site. The one conversion point keeps the cache from seeing two keys for one row.

## HTTP

taxomesh ships no HTTP server. An endpoint of an application calls `TaxomeshService`, and
`taxomesh.contrib.api` gives it what HTTP adds: the request schemas, the serializers and the error
mapping ([HTTP guide](http-api-integration.md)). No module of it imports a web framework: pydantic,
its one HTTP-related dependency, is a core dependency.

- There is no function between an endpoint and the service. A second name for each member would
  be a second thing to learn, to document and to keep in step.
- A request schema carries the arguments of the member that it serves, in the member's order. So an
  endpoint passes a create request with `**body.model_dump()`, and an update request with
  `**body.model_dump(exclude_unset=True)`, which gives only the fields that the request set.
- A field that names an entity is its identifier, under the name that the port gives it:
  `category_id`, `parent_category_id`. The member's parameter is the noun, `category` or `parent`,
  so an endpoint passes such a field by its name: `parent=body.parent_category_id`.
- The service returns domain models. `serializers` turns them into JSON-ready values, and
  `errors.to_status_and_body(exc)` is the one error mapping.

`tests/contrib/test_api_schema_service_parity.py` asserts that each request schema carries the
arguments of its member. `tests/service/test_api_patch_parity.py` asserts, on every backend, that an
update passed this way leaves an omitted field as stored. `tests/test_packaging.py` asserts the three
modules. No test checks the imports of `contrib/api`.

## Other rules

- **`update` keeps a field by default.** Every `update` field defaults to `UNSET`, which keeps the
  stored value. `None` clears a nullable field.
- **Removing an absent link is a no-op**, as `set.discard` is. Deleting an absent row raises.
- **Cycles are refused in the domain.** `domain/dag.py` checks every new parent link before it is
  written, and no adapter repeats the check. The check needs the ancestors of the parent that a
  category joins, so `add_parent` and `categories.move` read them, one level in each read. Past ten
  levels, one read of every parent link takes the rest, so a deep graph does not make many reads.
- **An order holds each entity once.** `reorder` raises `TaxomeshValidationError` for an entity that
  its list names twice, as a row or as an identifier, before it reads storage.
  `tests/service/test_reorder_refusals.py` asserts it.
- **A move or a reorder reads only the links it orders.** `reorder` reads the links of the rows that
  it is given. `move` reads the links of the category or parent that it joins, because it stores each
  of them again. `tests/service/test_ordering_reads.py` asserts it, and the ancestors above.
- **A new link with no position reads one link at most, when the backend can find the last one.**
  `items.add_to_category` and `add_parent` read the stored link of the pair or, when there is none, the last
  one of the category. A write that makes a category a root category reads the last link to the implicit root. On a
  backend without `get_last_item_category_link` or `get_last_category_parent_link`, they read the
  links of the category.
  `tests/service/test_add_item_last.py` and `tests/contrib/django/test_django_category_writes.py` assert it.
- **A count lists no row when the backend can count.** `count` and `len()` use `count_items`,
  `count_categories` and `count_tags`. The recursive item count reads the identifiers of the listing, as a
  recursive page does, because an item in two of the categories counts once. A `count` whose listing the cache
  holds reads nothing. `tests/service/test_counts.py` asserts it, and
  `tests/contrib/django/test_django_counts.py` asserts one query on Django at any size.
- **A parent link carries its own order.** A parent link is `(category_id, parent_category_id,
  sort_index)`, so a category under several parents has a position under each one. A new link with
  no position goes after the last link of its parent, as `list.append` does. So a store lists links
  in the order they were made. `tests/service/test_default_order.py` asserts it.
- **A Django read of many rows builds no Django model object.** Such an object for each stored row
  takes a large part of the time of a large read. So the listings, the batch lookups and the pages
  by name read the values of the fields, and pydantic validates them as rows. A lookup of one row,
  and a page of one category's items, of one parent's children or of one item's categories, build
  the objects of the rows that they return. `tests/contrib/django/test_django_row_reads.py` asserts
  that the reads of many rows build none.
- **An index that serves an ordered listing ends in the identifier that the order ends in.** So a
  page that such an index serves, with tied sort indexes or names, reads its rows in the order of
  the index, and the database does not sort them. `tests/contrib/django/test_django_ordering_indexes.py`
  checks, on SQLite, the plan of each page query that one of these indexes serves.

## Where the rules are enforced

| Rule | Test |
|---|---|
| The layers, and the `Base` suffix | `tests/test_architecture.py` |
| An adapter keeps its own defaults, and a named config file must exist | `tests/service/test_service_config.py` |
| A reorder refuses an entity given twice | `tests/service/test_reorder_refusals.py` |
| Member names, and no collection is a `Mapping` | `tests/surface/test_api_law.py` |
| The signatures of the service, its three collections and the port, keyword-only filters included | `tests/surface/public_surface.txt`, a ledger edited only on purpose, which `tests/surface/test_public_surface.py` checks |
| The `enabled` defaults | `tests/service/test_enabled_defaults.py` |
| Stdlib error bases, and the wrong type's `TypeError` | `tests/test_exceptions.py`, `tests/service/test_stdlib_errors.py` |
| The exports | `tests/test_packaging.py` |
| Frozen rows and tuples, and the cost of the freeze | `tests/domain/test_frozen_models.py`, `tests/service/test_immutable_rows.py`, `tests/surface/test_sequence_returns.py`, `tests/domain/test_metadata_freeze_cost.py` |
| Plain-JSON metadata | `tests/service/test_metadata_json.py` |
| `UNSET` defaults | `tests/service/test_update_unset.py` |
| String lengths | `tests/domain/test_models.py`, `tests/domain/test_constants.py` |
| Entity or identifier | `tests/service/test_entity_or_id.py` |
| One value where a lookup takes several | `tests/service/test_single_values.py` |
| Idempotent removal, and unstored subjects | `tests/service/test_removal_idempotent.py`, `tests/service/test_unknown_subjects.py` |
| A listing's wrong address | `tests/service/test_batch_item_category_link_reads.py`, `tests/service/test_unknown_subjects.py` |
| The root invariant | `tests/service/test_root_invariant.py`, `tests/service/test_root_invisible.py` |
| The per-service cache | `tests/service/test_service_cache.py`, `tests/utils/test_memoize.py` |
| A reorder, and an item move, read only the links they order | `tests/service/test_ordering_reads.py` |
| Category listings prime the cache, item listings do not | `tests/service/test_memoize_priming.py` |
| The port contract, and the contracts of the optional members | `tests/adapters/repositories/test_repository_contract.py` |
| A reorder, and a move, store their links in one batch | `tests/service/test_batch_link_writes.py`, `tests/contrib/django/test_django_order_queries.py` |
| A page is a slice of its listing | `tests/service/test_list_pages.py` |
| A Django read of many rows builds no Django model object | `tests/contrib/django/test_django_row_reads.py` |
| A Django page builds only its rows | `tests/contrib/django/test_django_page_queries.py` |
| A category link with no position gives the same position on every backend, and on Django costs the same in a category of any size | `tests/service/test_add_item_last.py`, `tests/contrib/django/test_django_add_item_last.py` |
| An index that serves an ordered listing ends in its identifier | `tests/contrib/django/test_django_ordering_indexes.py` |
| `strict` raises for a key that the answer leaves out | `tests/service/test_strict.py`, `tests/surface/test_api_law.py` |
| Cascades on delete | `tests/service/test_delete_cascade.py` |
| A block stores its writes together or not at all, and ends with no cached read | `tests/adapters/repositories/test_repository_contract.py`, `tests/adapters/repositories/test_file_blocks.py`, `tests/service/test_atomic_block.py`, `tests/contrib/django/test_atomic_block.py` |
| A write's checks and writes are one step | `tests/service/test_concurrent_writes.py`, `tests/contrib/django/test_concurrent_writes.py` |
| A request schema carries the arguments of its member | `tests/contrib/test_api_schema_service_parity.py` |

Tests enforce the rules listed here, so a change that breaks one of them fails the build. The tests
of the behavior behind the names run on every backend. They check the port's `None` on a miss, the
answer of each `get*` member to an absent key, and what each `enabled` value selects. The port
contract suite runs on the three adapters and the tests' `InMemoryRepository`, and so does each
service test that uses the shared `service` fixture. Its part on each optional member runs on the
adapters that have it: the three for batches of links and for counts, and `DjangoRepository` for the
others.
