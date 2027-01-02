# Storage Backends (Repositories)

This page helps you choose where taxomesh stores the taxonomy, and says how to write your own
backend. The service's API is the same on every backend.

Import the three shipped classes from `taxomesh.repositories`. That module imports no Django:
`DjangoRepository` needs the `django` extra only when you build it. A
[`taxomesh.toml`](configuration.md) can name the backend instead, so that the code builds
`TaxomeshService()` with no argument.

| Repository | Stores in | Notes |
|---|---|---|
| `YamlRepository(path="data/taxomesh.yaml")` | one YAML file | the default backend; writes atomically; for development and small deployments, and a diff of the file is easy to read |
| `JsonRepository(path="data/taxomesh.json")` | one JSON file | writes atomically; for when JSON suits your operations |
| `DjangoRepository(using="default")` | the Django ORM | for use inside a Django project, which it needs configured: [Django integration](django-integration.md) |

```python
from pathlib import Path

from taxomesh import TaxomeshService
from taxomesh.repositories import JsonRepository, YamlRepository

svc = TaxomeshService(repository=YamlRepository(Path("data/taxomesh.yaml")))
svc = TaxomeshService(repository=JsonRepository("data/taxomesh.json"))  # a str path works too
```

## File backends

- A YAML or JSON repository reads its file once, when it is built, and writes it whole and atomically.
- So a file has one writer, and processes that share a taxonomy use `DjangoRepository`. When another
  writer changed the file, the repository refuses to write, with a `TaxomeshRepositoryError` that
  says to build a new repository, which reads the change.
- The check runs when a block starts and before it writes. So two repositories that write at the
  same moment, in one process or in two, can still lose one write.
- Threads may share one repository: each call, and each `atomic()` block, runs whole under its lock.
- A block writes the file once, when it ends. If it raises, or that write fails, memory and file are as before it.
- A write keeps the mode of the file, and a new file gets mode `0600`.
- A write stores a marker under `item_parent_links`: 1.x refuses the file, where it would drop its category links.
- With 10,000 items, one write took 0.3 s on YAML, with the libyaml of PyYAML's wheels, and 25 ms
  on JSON, on an Apple M5 Max.

## Write your own backend

A class that implements `TaxomeshRepositoryBase` is a backend. It can keep the taxonomy in a
database, behind a remote API or in memory, if it keeps the contract below. The port is a
`typing.Protocol`, declared in `taxomesh/ports/repository.py` and exported from `taxomesh`, so a
backend inherits nothing.

The docstring of each of the 40 members of the port states its contract. It gives the arguments,
what the member returns, and, for a lookup or a delete, what absence looks like. The service looks
for each member by its name when it is built, so a member that `__getattr__` gives counts. For a
repository that lacks one, it raises `TypeError`, and the message names the missing members.

| Group | Members |
|---|---|
| Single-row lookups, `X \| None` | `get_category_by_id`, `get_category_by_slug`, `get_category_by_external_id`, `get_item_by_id`, `get_item_by_slug`, `get_item_by_external_id`, `get_tag_by_id` |
| Batch lookups, `Mapping` | `get_many_categories_by_id`, `get_many_categories_by_slug`, `get_many_categories_by_external_id`, `get_many_category_ids_by_external_id`, `get_many_items_by_id`, `get_many_items_by_slug`, `get_many_items_by_external_id`, `get_many_item_ids_by_external_id`, `get_many_tags_by_id` |
| Listings, `Sequence` | `list_categories`, `list_items`, `list_tags`, `list_category_parent_links`, `list_item_category_links`, `list_item_tag_links`, `list_item_relation_links` |
| Writes | `save_category`, `save_item`, `save_tag`, `save_category_parent_link`, `save_item_category_link`, `save_item_relation_link`, `save_item_tag_link` |
| Deletes, `bool` | `delete_category`, `delete_item`, `delete_tag`, `delete_category_parent_link`, `delete_item_category_link`, `delete_item_relation_link`, `delete_item_tag_link` |
| Transactions and introspection | `atomic()`, `in_transaction`, `describe()` |

`get_many_item_ids_by_external_id` and `get_many_category_ids_by_external_id` return identifiers
and build no row, so a listing in your order builds only the rows of its page. A backend must keep these rules.
[Design](design.md#where-the-rules-are-enforced) names the tests that check them on the shipped
backends.

- **Absence is not an error.** A lookup that finds nothing returns `None`, a batch leaves the key
  out, and a delete returns `False`. The service raises where its own contract calls for it.
- **A delete cascades.** In the same write, it removes every link that names the entity:
  - for a category, its parent links at either end and its category links;
  - for an item, its category links, its tag links and its relation links at either end;
  - for a tag, its tag links.
- **Rows are frozen.** `save_category` and `save_item` return the row as stored. On an update, its
  `version` is the replaced row's plus one. When `expected_version` is given and no stored row is at
  that version, the save raises `TaxomeshVersionConflictError` and writes nothing. The comparison
  and the write are one atomic step.
- **An external id is unique within its kind.** `save_category` and `save_item` raise
  `TaxomeshDuplicateExternalIdError` when another entity of that kind holds the external id.
- **A storage failure raises `TaxomeshRepositoryError`**, from a read or a write, and a failed write
  writes nothing.
- **`atomic()` stores the writes of its block together, or none of them when it raises**, and a
  block inside another one rolls back only its own writes. It keeps every other block of the store
  out: a block that another thread opens on the same repository, or another process on a shared
  database, waits until this one ends. On SQLite, a block inside a caller's transaction that has
  read already waits only with the setting that [Django integration](django-integration.md#get-the-service)
  gives. Entering a block may wait, and raises only `TaxomeshRepositoryError`. `in_transaction` is
  `True` only while this thread is in a block, or in a transaction of the database.
- **`relation_types` is a collection.** The two relation listings raise `TypeError` for a `str`.
- **The port stores the links it is given.** The implicit root is a `Category` row named `__root__`,
  which the service stores when none is stored. A category holds a link to it exactly when it holds
  no other parent link. A category with no link is not a root category, and nothing raises. So a
  custom backend that loads a store written without these links first stores the root, then links
  each such category to it. The file backends link them when they load a file that holds the root,
  or in the write that stores it, and Django's migrations `0011` and `0012` do it once.

## Optional members

A backend may also have any of the 11 members of `TaxomeshOptionalRepositoryBase`, each one without
the others. The port does not require them. With a member, the service does that work in storage.
Without it, the service does it through the port: it lists and slices, stores the links one at a
time, or lists and counts, and gives the same result.

| Members | The service uses them for | Shipped in |
|---|---|---|
| `list_items_page`, `list_categories_page` | A page of a listing whose order comes from storage | Django |
| `list_item_ids_in_categories` | A page, or the count, of `items.list(category=…, recursive=True)` | Django |
| `save_item_category_links`, `save_category_parent_links` | The links that `reorder` and `move` store | Django, YAML, JSON |
| `get_last_item_category_link`, `get_last_category_parent_link` | A new link with no `sort_index` | Django |
| `count_items`, `count_categories`, `count_tags` | `count` and `len()` | Django, YAML, JSON |
| `list_categories_by_name` | The implicit root, when a service is built | Django |

The service looks for each member by its name, once, when it is built. A callable attribute of that name is
the member, as for the members of the port. The docstring of each member states its contract.
`TaxomeshOptionalRepositoryBase` is a `typing.Protocol`: `isinstance` does not accept it, and a type checker
takes only a backend with all 11 members as one. So `cast` a repository to it to call an optional member.

### Read a page in storage

A backend that can read one page of a listing in storage has `list_items_page`,
`list_categories_page` or both:

| Member | Rows and order |
|---|---|
| `list_items_page(*, category_id=None, tag_id=None, enabled=True, offset=0, limit=None)` | As `list_items`, by name, then identifier. With `category_id`, the items in that category, by the sort index of the category link, then identifier. `tag_id` keeps the items that have the tag. |
| `list_categories_page(*, parent_category_id=None, item_id=None, enabled=True, offset=0, limit=None)` | As `list_categories`, by name, then identifier. With a filter, the children of the parent or the categories of the item, by the sort index of the link, then identifier. |

- A member applies the filters and `enabled`, then the order, then the cut:
  `rows[offset:offset + limit]`.
- A page never holds the implicit root: the category named `__root__` that holds no parent link.
  Leave it out by both, not by the name alone. Under a collation that ignores case, the name of a
  valid category, `__ROOT__`, matches the root's name too.
- It accepts any `int` from 0 as `offset`. A page past the end, or a filter that names no stored
  entity, is empty.
- The service calls a member only for a page of a listing whose order comes from storage. It makes
  the order of `items.list(category=…, recursive=True)` and of `items.list(tag=…)` without
  `category` itself, so it calls neither member for them.

`list_item_ids_in_categories(category_ids, *, enabled=True)` serves a page of
`items.list(category=…, recursive=True)`. It returns the identifiers of the items in the
categories: in the order of `category_ids`, then by the sort index of the category link, then identifier.
An item in two of the categories comes once, at its first category link, and `enabled` applies. The service gives it
the categories in walk order, cuts the page from the answer and reads the rows of that page. Without
it, the service reads the full listing and slices it.

YAML and JSON have none of the three: their store is in memory, so a page costs what the full listing
costs.

### Store many links in one write

A backend that can store many links in one write has `save_item_category_links(links)`,
`save_category_parent_links(links)` or both:

- A member stores each link as `save_item_category_link` or `save_category_parent_link` does. Of two
  links with the same two ends, it stores the last. It stores all the links or none.
- The service calls a member from `reorder` and `move`, inside `atomic()`. Without the member, it
  stores the links of that kind one at a time, with the same result.

On Django, a batch is one statement, or as many as the database's limit on parameters needs. A file
backend writes its file once for a batch.

### Find the last link in storage

A new category link or parent link with no `sort_index` goes after the last one. A backend that can find
that link in storage has one of these members, or both.

`get_last_item_category_link(category_id)` returns the category link of the category with the largest
`sort_index`, any one of them on a tie, or `None` when there is none.
`get_last_category_parent_link(parent_category_id)` does the same for the children of a parent. The
service calls them inside `atomic()`, so they must see the writes of the block.

### Count rows in storage

Without a filter by external id, `svc.items.count` and `svc.categories.count` need a number and no
row. A backend that can count has `count_items`, `count_categories` or `count_tags`. The three shipped
repositories have the three, each in its own way: Django runs one `COUNT` query, and a file backend
counts what it holds in memory.

- A count is the number of rows that the listing with the same filters returns. `count_categories`
  never counts the implicit root.
- The service checks that a filter names a stored entity before the call.
- `len()` of a collection calls a member with `enabled=None`. The recursive item count calls none: it
  uses `list_item_ids_in_categories` when the backend has it, and the listing when it does not.

### Find a category by name

A service finds the implicit root by its reserved name, once, when it is built. A backend that can
look up a name has `list_categories_by_name(name)`. It returns the categories of that name, enabled or
not, by identifier. It may also return a name that matches only when case is ignored: the service
compares the names again. On a backend without it, the service lists every category.

← [Back to README](../README.md)
