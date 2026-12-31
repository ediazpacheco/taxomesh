# Changelog

All notable changes to taxomesh are documented here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

The alpha series before 1.0.0, `0.1.0a1` to `0.1.0a50`, is described on the
[GitHub releases page](https://github.com/ediazpacheco/taxomesh/releases), one release per git tag.
The full entries of that series are in
[`CHANGELOG.md` at the tag `v0.1.0a50`](https://github.com/ediazpacheco/taxomesh/blob/v0.1.0a50/CHANGELOG.md).
The changes of 1.0.0 were first dated as 0.2.0 in this file, on 2026-10-12; that version was never
tagged or published.

## [Unreleased]

### Added

- `TaxomeshItemIdsRepositoryBase`, a second optional extension of the port, exported from `taxomesh`.
  Its one member, `list_placed_item_ids`, returns the ordered identifiers of the items placed in a
  list of categories. `DjangoRepository` implements it. A backend of another party needs no change:
  without the member, its recursive pages are read as before.
- `TaxomeshBatchRepositoryBase`, exported from `taxomesh`, is an optional extension of the port. A
  backend that implements it stores many placements or parent links in one write, through
  `save_item_parent_links` and `save_category_parent_links`. The three shipped repositories implement
  it. A backend that does not needs no change: the service stores its links one at a time, as before.
- `TaxomeshLastLinkRepositoryBase`, exported from `taxomesh`, is an optional extension of the port. A
  backend that implements it finds the last item and the last child of a category in storage, through
  `find_last_item_parent_link` and `find_last_category_parent_link`. `DjangoRepository` implements it.
  The port does not change, so a backend written for 1.2.0 keeps working.
- `TaxomeshCountRepositoryBase`, exported from `taxomesh`, is an optional extension of the port. A
  backend that implements it counts items, categories and tags without listing them, through
  `count_items`, `count_categories` and `count_tags`. The three shipped repositories implement it. A
  backend that does not needs no change: the service lists the rows and counts them, as before.
- `TaxomeshCategoryNameRepositoryBase`, exported from `taxomesh`, is an optional extension of the
  port with one member, `list_categories_named`. A service finds the implicit root through it.
  `DjangoRepository` implements it. On any other backend, a service lists every category, as before.

### Renamed

**Breaking.** Each name below is replaced, with no alias. A renamed member keeps its parameters, its
result and its errors. A renamed error keeps its base classes, its message and its HTTP status.

| Where | Before | Now |
|---|---|---|
| `svc.items` | `place_in`, `remove_from` | `add_to_category`, `remove_from_category` |
| | `tag`, `untag`, `relate`, `unrelate` | `add_tag`, `remove_tag`, `add_relation`, `remove_relation` |
| | `list_relations`, `list_related`, `get_many_related` | `list_relation_links`, `list_related_items`, `get_many_related_items` |
| `svc.categories` | `roots` | `list_roots` |
| `svc` | `graph()`, `info.item_corpus_size`, `info.category_corpus_size` | `load_graph()`, `info.item_search_corpus_size`, `info.category_search_corpus_size` |
| Errors | `TaxomeshCyclicDependencyError`, `TaxomeshRelationError` | `TaxomeshCycleError`, `TaxomeshInvalidRelationError` |
| | `TaxomeshExternalIdConflictError` | `TaxomeshDuplicateExternalIdError` |
| | `TaxomeshRootCategoryError` | `TaxomeshReservedNameError` |
| Models | `ItemParentLink`, `RelatedItems.of_type()`, the methods `CategoryNode.ancestors()` and `descendants()` | `ItemCategoryLink`, `RelatedItems.list_items_by_relation_type()`, the properties `CategoryNode.ancestors` and `descendants` |
| Commands | `item place-in`, `remove-from`, `tag`, `untag`, `relate`, `unrelate`, `list-relations`, `list-related`, the output `Stored relation: …` | `item add-to-category`, `remove-from-category`, `add-tag`, `remove-tag`, `add-relation`, `remove-relation`, `list-relation-links`, `list-related-items`, `Added relation: …` |
| | `category roots`, the option `--parent-id` | `category list-roots`, `--parent-category-id` |
| HTTP | `schemas.PlaceItemRequest`, `errors.to_tuple`, the field `parent_id` of two schemas | `schemas.AddItemToCategoryRequest`, `errors.to_status_and_body`, `parent_category_id` |
| Port | `find_category`, `find_item`, `find_tag` | `find_category_by_id`, `find_item_by_id`, `find_tag_by_id` |
| | `save_item_parent_link`, `delete_item_parent_link`, `list_item_parent_links` | `save_item_category_link`, `delete_item_category_link`, `list_item_category_links` |
| Django | `ItemParentLinkModel`, table `taxomesh_item_parent_link`, `DjangoRepository.assignable_categories_qs()` | `ItemCategoryLinkModel`, table `taxomesh_item_category_link`, `DjangoRepository.get_enabled_categories_queryset()` |
| Django admin | `CategoryModelAdmin`, `ItemModelAdmin`, `TagModelAdmin`, `CategoryModelForm`, `TagModelForm`, `CategoryChildLinkForm`, `JsonEditorFormField`<br>`TaxomeshAdminMixin`, `TaxomeshLinkedFKMixin`, `TaxomeshLinkedFKWidget`, `ItemCategoryAssignmentMixin`<br>`CategoryParentLinkInline`, `CategoryChildLinkInline`, `CategoryItemLinkInline`, `ItemParentLinkInline`, `ItemTagLinkInline`, `OutgoingRelationInline`, `IncomingRelationInline`<br>`HasSlugFilter`, `HasLinkedObjectListFilter`, `?has_linked_object=`, `linked_object_url`, `external_id_with_link`, `at_top_level`, `sort_modes`, `taxomesh_external_id_attr`<br>`reorder_view`, `reparent_view`, `GRAPH_REPARENT_URL_NAME`, `GRAPH_REPARENT_PATH`, the URL `graph/reparent/`, named `taxomesh_contrib_django_graph_reparent`<br>`TOP_LEVEL_PARENT`, `TOP_LEVEL_FIELD`, `DRAG_KIND_ITEM`, `DRAG_KIND_CATEGORY`<br>In `graph_sort`: `sort_index_asc`, `sort_index_desc`, `SortModeFn`, `DEFAULT_SORT_MODE`<br>Keys of `GraphEntry`: `uuid`, `parent_uuid`, `linked_url`, `has_descendants`; of `RelationEntry`: `target_uuid`, `target_name`<br>Fields of a graph request: `node_uuid`, `old_parent_uuid`, `new_parent_uuid`, `insert_before_uuid`, `ordered_uuids`, `parent_uuid`<br>Template tags: `get_item`, `taxomesh_version_info` | `CategoryAdmin`, `ItemAdmin`, `TagAdmin`, `CategoryForm`, `TagForm`, `CategoryParentLinkForm` (the form of both inlines), `JsonObjectFormField`<br>`TaxomeshLinkedRecordMixin`, `TaxomeshForeignKeyMixin`, `TaxomeshForeignKeyWidget`, `TaxomeshItemCategoriesMixin`<br>`CategoryParentsInline`, `CategoryChildrenInline`, `CategoryItemsInline`, `ItemCategoriesInline`, `ItemTagsInline`, `ItemOutgoingRelationsInline`, `ItemIncomingRelationsInline`<br>`HasSlugListFilter`, `HasLinkedRecordListFilter`, `?has_linked_record=`, `linked_record_url`, `external_id_with_linked_record_url`, `is_root_category`, `graph_sort_modes`, `taxomesh_external_id_field`<br>`graph_reorder_view`, `graph_move_view`, `GRAPH_MOVE_URL_NAME`, `GRAPH_MOVE_PATH`, `graph/move/`, `taxomesh_contrib_django_graph_move`<br>`NO_PARENT`, a private name, `GRAPH_ENTRY_KIND_ITEM`, `GRAPH_ENTRY_KIND_CATEGORY`<br>`sort_by_sort_index`, `sort_by_sort_index_descending`, `SortModeFunction`, `DEFAULT_SORT_MODE_KEY`<br>`id`, `parent_id`, `linked_record_url`, `has_children`; `target_item_id`, `target_item_name`<br>`id`, `from_parent_id`, `to_parent_id`, `before_id`, `ordered_ids`, `parent_id`<br>`get_value`, `get_taxomesh_version_info` |
| YAML and JSON files | the key `item_parent_links` | `item_category_links` |

- **Why.** One concept has one name: an item in a category is an `ItemCategoryLink`, and the
  identifier of a parent is `parent_category_id`. Every link is added and removed with `add_` and
  `remove_`. A method starts with a verb that tells what it returns, and what a noun names is a
  property. "Conflict" names `TaxomeshVersionConflictError` alone.
- **Django.** Migration `0014_item_category_link` renames the model, the table and the four
  permissions of the model. It keeps every row, and every permission that a user or a group holds: run
  `migrate` when you upgrade. SQL that names the table changes, and so does a check of
  `taxomesh_contrib_django.add_itemparentlinkmodel` or its three siblings. Before you go back to 1.x,
  migrate back to `0013_indexes_end_in_identifier`: 1.x does not find the renamed table.
- **Files.** A store written by an earlier version is read as before. A write stores the new key, and
  under the earlier one a marker that 1.x refuses: without it, 1.x drops every category link.
- **A backend of your own.** A backend that keeps an old name of the port is refused when the
  service is built, with the names that it lacks. Of the optional members added above,
  `list_placed_item_ids` is now `list_item_ids_in_categories`, `list_categories_named` is
  `list_categories_by_name`, and `find_last_item_parent_link` and `save_item_parent_links` say
  `item_category_link`. A backend that keeps one of those names still works, with the slower read.

### Removed

- **Breaking.** `taxomesh.contrib.api.handlers` is removed. Each of its 29 functions called one member
  of the service, so an endpoint now calls the member: `handlers.items_get(service, key)` is
  `service.items.get(key)`. A create request passes as `create(**body.model_dump())`, and an update
  request as `update(key, **body.model_dump(exclude_unset=True))`, which gives only the fields that
  the request set, as the update handlers did. Pass a field that names an entity by its name:
  `category=body.category_id`. `schemas`, `serializers` and `errors` stay
  ([HTTP guide](docs/http-api-integration.md)).
- **Breaking, for a backend of your own and for code that calls the port.** `TaxomeshRepositoryBase`
  has 38 members in place of 40. Nothing changes for a caller of the service.
  - `config_summary` is removed. `describe()` says where the data is: its `path`, or its `diagnostics`
    for a repository with no file. The `--verbose` block of the command line shows them on its
    `Config` line: over Django, `database_alias=default` where it showed `django:sqlite3/default`.
  - `list_item_relation_links(item_id, …)`, for one item, is removed, and
    `list_item_relation_links_batch(item_ids, …)` takes its name. So the member takes a collection
    of identifiers, and one identifier raises `TypeError`. `"outgoing"` and `"incoming"` group the
    links by the queried item and then by relation type, where the listing for one item ordered
    them by sort index. `svc.items.list_relation_links` still returns them by sort index.
  - `add_item_tag_link(item_id, tag_id)` becomes `save_item_tag_link(link)`, which takes an
    `ItemTagLink`, as the other three writes of a link take theirs.

### Changed

- **Breaking.** `svc.items.reorder` and `svc.categories.reorder` raise `TaxomeshValidationError` for a
  list that names an entity twice, as a row or as its identifier, and store nothing. Before, they
  stored the last position of the repeated entity, with no error. Pass each entity once.
- **Breaking.** `TaxomeshService(config_path=…)` raises `TaxomeshConfigError` when the path names no
  file. Before, it used a YAML store at `data/taxomesh.yaml`, and created it, so a misspelled path
  gave an empty store. The `taxomesh` command does the same for `--config`, for a subcommand and for
  `--show-config`, and exits with status 1. With no `config_path` and no `--config`, nothing changes:
  the `taxomesh.toml` of the working directory need not exist.
- **Breaking.** `svc.items.add_relation` on a stored relation keeps its metadata when `metadata` is
  left out (`UNSET`), where it stored `{}`. `{}` clears it, and `None` raises `TypeError`.
- **Breaking.** `TaxomeshOptionalRepositoryBase`, exported from `taxomesh`, replaces the six optional
  extensions of the port: `TaxomeshPagedRepositoryBase`, `TaxomeshItemIdsRepositoryBase`,
  `TaxomeshBatchRepositoryBase`, `TaxomeshLastLinkRepositoryBase`, `TaxomeshCountRepositoryBase` and
  `TaxomeshCategoryNameRepositoryBase`. It declares their 11 members, with the same signatures and
  contracts. The service looks for each member by its name when it is built, so a backend may have any
  member without the others. Code that asked `isinstance` with one of the six names asks
  `hasattr(repository, "list_items_page")`, with the name of the member. A type checker takes as the
  new protocol only a backend that has all 11 members. A class that gives a member through
  `__getattr__` no longer calls `register` for it. A wrapper that forwards every attribute, and a
  backend that had some members of an extension and not all, now get those members called.
- The service looks for each member of `TaxomeshRepositoryBase` by its name when it is built, and no
  longer asks `isinstance`. For a repository that lacks some members, the `TypeError` names them:
  `repository must implement TaxomeshRepositoryBase: MyRepository lacks list_tags, save_tag`. A class
  that gives the members through `__getattr__` is accepted with no call to `register`. A class passed
  to `register` that lacks a member is refused when the service is built. Before, it was accepted,
  and failed at the first call of that member.
- `svc.tags.list()` returns the tags by name, then by identifier, as `svc.tags.list(item=…)` does.
- On Django, a page of `svc.items.list(category=…, recursive=True)`, given `limit` or `offset`, builds
  only the item rows of the page. Before, it built every item row of the subtree, then cut the page.
  The rows and their order are the same. The service caches the ordered identifiers for `cache_ttl`
  and reads the rows of the page on every call. So the same page read twice within `cache_ttl` makes
  one query the second time, where it made none. A page can also hold fewer than `limit` rows before
  the end of the listing, when another writer deletes or disables an item after the service read the
  identifiers. The full listing is read as before.
- `svc.items.count` and `svc.categories.count` without `external_ids`, and `len()` of a collection,
  list no row on the three shipped repositories. On Django, each is one `COUNT` query after the
  lookup of its filters. `svc.items.count(category=…, recursive=True)` reads the ordered identifiers,
  as a page of that listing does. The numbers are the same. Two effects can be visible. A count no
  longer fills the cache for a later `list` with the same filters, which then reads storage. Within
  `cache_ttl`, a count and a listing that were read at different moments can differ when another
  writer changes the store between them.
- On Django, to build a `TaxomeshService` no longer reads every category: it reads the implicit root.
  The admin builds a service on each request, so its pages gain too.
- `svc.categories.add_parent` and `svc.categories.move` no longer read every parent link of the store
  for the cycle check. They read the ancestors of the parent that the category joins, one storage
  read for each level. Past ten levels, one read of every parent link takes the rest. In a store with
  few categories, that can be more queries than before.
- On Django, `svc.categories.create` no longer reads every link of the top level to find the last
  position, and neither do `remove_parent` and `delete`. `add_parent` with no `sort_index` no longer
  reads the links of every child. The positions are the same.
- `reorder`, on `svc.items` and `svc.categories`, reads only the links that it orders. Before, it
  read every link of the category or parent. On Django, a reorder that gives every row of a large
  category takes about a tenth longer than before: 1.2 seconds, not 1.1, for 25,000 items on SQLite.
- `svc.categories.delete` stores in one write the links of the children that it leaves at the top
  level, on a repository that implements `TaxomeshBatchRepositoryBase`. On Django, it no longer sends
  `pre_save` and `post_save` for them.
- On Django, the first `svc.graph()` and the first search of a service take less time, and so do the
  other full listings and large batch lookups. `DjangoRepository` reads the values of the fields,
  and no longer builds a Django model object for each stored row. With 100,000 items in 10,000
  categories on SQLite, the first `svc.graph()` went from 5.7 to 3.1 seconds, and the first item
  search from 3.0 to 2.4. The rows, their order and the number of queries stay the same, and there
  is no migration. Two effects can be visible. These reads no longer send Django's `post_init`
  signal. When a stored row breaks a rule of its model, such as a name that is too long, the text of
  pydantic's `ValidationError` names the row by its position in the read.
- `reorder` and `move`, on `svc.items` and `svc.categories`, store the links that they order in one
  write. On Django, the number of queries no longer grows with the number of links, up to the
  database's limit on parameters: a reorder of 200 items ran 805 queries, and runs 6. A YAML or JSON
  repository writes its file once for the links, not once for each. So a reorder whose file write
  fails leaves the old order. The results and the errors do not change.
- On Django, `reorder` and `move` no longer send `pre_save` and `post_save` for the links that they
  store. Code that listens to these signals of `ItemParentLinkModel` or `CategoryParentLinkModel` does
  not see a reorder.
- On Django, `svc.items.place_in` with no `sort_index` no longer reads every placement of the category
  to find the last one: it builds at most one stored placement, in a category of any size. The
  position is the same as before, and there is no migration. `YamlRepository`, `JsonRepository` and a
  backend without the extension read the placements of the category, as before.

## [1.2.0] — 2026-12-13

1.2.0 lists items and categories in the caller's order of external ids, counts their listings, and
adds `strict` to `list`, `count`, `get_many` and `get_many_by_external_id`. A call without the new
arguments returns what it returned in 1.1.0. The port requires two new members, which a backend of
another party must add.

### Added

- `svc.items.list` and `svc.categories.list` take `external_ids`, keyword-only: a sequence of
  external ids in the caller's order, such as the order of a query in the caller's own database. The
  listing holds the rows whose external id is one of the keys and that `enabled` keeps, in the order
  of the keys, and `limit` and `offset` cut it. A key that no row holds is left out, a repeated key
  keeps its first place, and `None` adds nothing. A `str`, `bytes`, a set, a mapping, an iterator or
  one external id raises `TypeError`. With `category`, `tag`, a true `recursive`, `parent` or
  `item`, `external_ids` raises `TaxomeshValidationError`. The service reads the identifiers of the
  keys in one storage read, and in one more, at most, the rows of the page. On Django, a page of 24
  from 4,000 keys builds 24 rows.
- `svc.items.count` and `svc.categories.count` take the arguments of `list` except `limit` and
  `offset`, and return `len(list(...))`. With `external_ids`, a count builds no row. Without it, a
  count reads the listing, as `list` does.
- `strict`, keyword-only and `False` by default, on `list` and `count` of items and categories, on
  `get_many` of items, categories and tags, and on `get_many_by_external_id` of items and
  categories. With `strict=True`, the member raises the not-found error of its kind for the first
  key that its answer leaves out: no row holds it, the implicit root holds it, or `enabled` leaves
  the row out. The message names the key, and the `enabled` filter when it is not `None`.

### Changed

- The port, `TaxomeshRepositoryBase`, requires `map_item_ids_by_external_id` and
  `map_category_ids_by_external_id`. Each returns the identifier of each row whose external id is
  in its input, keyed by external id, and builds no row. A backend of another party must add both:
  the service refuses a backend that lacks one, with `TypeError`. The three shipped repositories
  implement them.
- The law of the collections: a batch lookup given `strict=True` raises the not-found error for a
  key that it does not return. Without `strict`, the law holds as before.
- Django migration `0013_indexes_end_in_identifier` makes four indexes end in their identifier:
  `taxomesh_itemlink_cat_sort_idx`, `taxomesh_catlink_par_sort_idx`, `taxomesh_item_name_idx` and
  `taxomesh_category_name_idx`. So a page of a category's items or of a parent's children with tied
  sort indexes, and the unfiltered item or category page by name, no longer sorts. The migration
  changes no stored row. On PostgreSQL, the migration runs in one transaction. From the
  `RemoveIndex` of a table to the end of the migration, it blocks reads and writes of that table. So
  run it when the four tables can be unavailable.

## [1.1.0] — 2026-12-08

1.1.0 adds pages to the item and category listings: `limit` and `offset` read one page of a
listing, and on Django a page reads and builds only its rows. A call without them returns what it
returned in 1.0.3. The port does not change, so a backend written for 1.0 keeps working.

### Added

- `svc.items.list` and `svc.categories.list` take `limit` and `offset`, keyword-only. A page is the
  listing that the same call returns without them, sliced: `full[offset:offset + limit]`. The
  filters, `enabled` and the order apply before the cut. A page past the end is `()`, and a filter
  that names an entity that is not stored raises its not-found error, as without a page. `limit` is
  `None` or an `int` from 1, and `offset` is an `int` from 0. A value of the wrong type raises
  `TypeError`, and a value out of range raises `TaxomeshValidationError`.
- `TaxomeshPagedRepositoryBase`, exported from `taxomesh`, is an optional extension of the port. A
  backend that implements it reads one page in storage. `DjangoRepository` implements it, so a
  Django page of six listings is one query, after the check of each filter, and builds only the
  rows of the page, at any size of the listing. The recursive item listing and the item listing
  filtered by a tag alone read their full listing and slice it, because the service makes their
  order. `YamlRepository`, `JsonRepository` and a backend of the 1.0 port slice the full listing,
  so a page costs what the full listing costs.
- The HTTP handlers `items_list` and `categories_list` take `limit` and `offset`, and return the
  page as the service's tuple, as they return a listing. The serializers turn it into the same JSON
  list as before. The commands `taxomesh item list` and `taxomesh category list` take
  `--limit` and `--offset`, and their total line counts the rows printed.

### Changed

- The package description, which PyPI shows, is "Multi-parent category graphs for Python with
  dict-like collections, ordered item placements, and typed relations." It is also the first
  paragraph of the docstring of `taxomesh`, which `help(taxomesh)` shows, above the text it had.
- The docstrings of the package, which `help()` shows, are in shorter sentences with plainer words.
  Sentences that said less or more than the code does are corrected. No signature changes. The
  JSON Schema of a request model of `taxomesh.contrib.api.schemas` gives the class docstring as its
  `description`, so that text changes too.
- The help of the `taxomesh` command has no repeated "(default)", and says "Identifier of the
  category" where it said "Category UUID".
- Five messages have a new text: a negative `--max-depth`, a graph too large to draw, a graph too
  large to serialize, a file that another writer changed, and a file that holds no mapping.

### Fixed

- A YAML or JSON file can hold categories and no implicit root: a file written by hand is such a
  file. The first service that is built over it now lists its top level. In 1.0.0 to 1.0.3,
  `roots()` and `graph().roots` of that service left out the categories of the file. Only a
  repository built later over the same file listed them. The file repository now links each category
  that holds no parent link to the root in the write that stores the root.
- On Django, under a collation that ignores case, such as MySQL's default, a category named like
  the implicit root, such as `__ROOT__`, was taken for it. Each write renamed that category to
  `__root__`. The admin left it out of its category list, of its category choices and of the parent
  links that it shows, and showed its children at the top level. Django now takes for the implicit
  root only the category named `__root__` that holds no parent link. The migrations that store and
  repair the implicit root, `0011` and `0012`, compare its name exactly: under such a collation,
  `0012` could keep `__ROOT__` as the root and delete the real one. They also take off any parent link
  that the root holds: run after the `0011` of 1.0.0 to 1.0.3, they could leave the root and
  `__ROOT__` each under the other. A database that has applied them is not affected. Where the lock of 1.0.0 to 1.0.3 already renamed a category to `__root__`, a
  service now takes for the root the row of that name that holds no parent link, not the first one.
- The categories field that `ItemCategoryAssignmentMixin` adds to an admin page read every placement
  in the database to find the categories of one item, when it showed the field and when it saved it.
  It now reads the placements of that item only.

## [1.0.3] — 2026-10-21

1.0.3 builds a row with metadata in less time. No public name or signature changes.

### Changed

- With metadata of about 100 JSON values, building a row takes about 40 % of the time that it took
  in 1.0.0 to 1.0.2 on Python 3.14, and about half on Python 3.13. The freeze of the metadata made
  two Python calls for each value in it. It now makes one call for each dict and list, and none for
  a value whose type is exactly `str`, `int`, `float`, `bool` or `None`. With 8,353 items on SQLite
  whose metadata holds about 100 JSON values each, `DjangoRepository` built an item row in about
  25 µs on Python 3.14; it now takes about 10 µs. A write and the load of a YAML or JSON file take
  the same freeze. The metadata that 1.0.2 built is built the same, and the queries and the
  signatures stay the same.

## [1.0.2] — 2026-10-18

1.0.2 changes how the code is written, not what it does: each step that the code repeated is
written once. No public name or signature changes.

### Changed

- The collections, the repositories, the Django admin, the command line and the HTTP request
  schemas each write a repeated step once: one builder of a search candidate, one read of a row or
  its not-found error, one versioned save and one query of each shape on Django, one upsert and one
  removal for the four kinds of link in the file repositories, and one handler of a refused write in
  the admin. The answers, the errors and their messages, the order of results, and the reads and
  the number of queries that each member makes stay the same.
- The admin's reparent view reads the one category that it moves to refuse the implicit root, not
  every category, and the admin's version tag reads `taxomesh.__version__`.
- `sort_modes` is an attribute of `CategoryModelAdmin`, where `docs/django-integration.md` documents
  it, and no longer of `TaxomeshAdminMixin`, which every taxomesh admin shares.

## [1.0.1] — 2026-10-18

1.0.1 fixes what a move or a reorder reads, the `before` of a move, the check of the service's
repository, six defects of the Django admin, the opening examples of three documentation pages, and
the statements of the documentation that a user of 1.0.0 found short. No public name or signature
changes.

### Fixed

- `items.move` and `items.reorder` read the placements of the one category that they order, and
  `categories.reorder` the parent links of one parent or of the top level, as `items.place_in` does.
  In 1.0.0 they read every link of the store: with 100,000 placements on SQLite, a move took 0.8 s;
  it now takes 3 ms.
- `items.move` and `categories.move` check `before` before they write. A `before` that names no
  stored row raises the not-found error of its kind, and a row that is not in the destination, the
  moving row included, raises `TaxomeshValidationError`. In 1.0.0 the move took the row from its old
  place and put it last.
- `TaxomeshService(repository)` raises `TypeError` for an object that does not implement
  `TaxomeshRepositoryBase`, such as a path. In 1.0.0 `TaxomeshService("x.yaml")` raised
  `AttributeError: 'str' object has no attribute 'list_categories'`. The port is runtime-checkable,
  so a class that gives the port's members through `__getattr__`, which `isinstance` does not see,
  calls `TaxomeshRepositoryBase.register` on itself.
- `ItemCategoryAssignmentMixin` shows its *categories* field on an admin that declares no `fields`
  or `fieldsets`. A save changes placements only when its page shows the field, and keeps each
  placement in a category that the field does not offer, such as a disabled one. In 1.0.0 the page
  showed no field, and a save of the other fields removed the item from every category.
- The admin's tag pages take no identifier: the service assigns it, as on the category and item
  pages. In 1.0.0 the add page required a UUID that the save replaced, and an edit of it answered 500.
- On the admin graph, opening a branch sets up the drag handles of its entries. In 1.0.0 it showed
  "Loading failed: initHandles is not defined", and the toggle went back to `[+]`.
- Every admin page links a category to the model that `TAXOMESH_CATEGORY_LINKED_MODEL` names, or
  `TAXOMESH_LINKED_MODEL` while that setting is not set; in 1.0.0 the category list and the graph
  read `TAXOMESH_LINKED_MODEL` alone. With neither setting, a change page shows no `↗` row, where it
  showed an empty one, and no page logs a warning for each row.
- The admin shows a tag as its name and identifier, and a link as its two ends and its
  `sort_index`. In 1.0.0 the tag autocomplete showed `TagModel object (…)`.
- In the admin graph's reorder and reparent views, an identifier that is not text, such as a
  number, answers 400 "Invalid UUID format" in JSON, as text that is not a UUID does. A storage
  failure before the move answers the JSON 500 with the generic text, as a failure of the move does.
  Both answered Django's HTML 500.
- The opening examples of `docs/python-api.md`, `docs/http-api-integration.md` and `docs/design.md`
  run again in the same folder: each first empties a store of its own, as the README's quick start
  does. With the default store, a second run raised.
- The documentation says that `node.ancestors()` takes the parents in identifier order; that
  `categories.list()` with no filter returns every enabled category, at every level, by name, then
  identifier; that `parent=None` is no filter there, while `roots()` lists the top level; that an
  unfiltered `tags.list()` has no promised order; that a model's field takes what pydantic's lax
  mode takes; and that a `config_path` naming no file gives the default store.
- The port no longer says that a batch read must not be split: a backend may read one over its
  storage's parameter limit in several queries, as `DjangoRepository` does. The port and
  `docs/repositories.md` state the implicit root's duty: it is a `Category` named `__root__`, and a
  backend that loads a store without it links each category that has no parent to it first.
- `docs/django-integration.md` names the two linked-model settings, the app label, the permissions
  that the graph's moves need, and the graph's and the debug page's URLs.

## [1.0.0] — 2026-10-15

1.0.0 gives taxomesh a Python stdlib-style interface: every operation is a member of
`svc.categories`, `svc.items` or `svc.tags`, or is `svc.graph()` or `svc.info`; rows are frozen; the
command line and the HTTP handlers are named after the member they call. It breaks nearly every
`0.1.0a50` call, with no alias: an old name fails at once with `AttributeError`, which
`mypy --strict` reports first. [`docs/python-api.md`](docs/python-api.md) states the new surface.
From this release, the README's Stability and versioning section is the rule.

### Silent changes

After each call is renamed, these three changes still give no error. The ⚠ entries below name the
other breaking changes.

- `categories.get_by_slug` and `items.get_by_slug` return `None` on a miss, where
  `get_category_by_slug` and `get_item_by_slug` raised not-found. A loop waiting for the raise never
  ends.
- `categories.list()` with no filter returns every enabled category, at every level.
  `list_categories()` returned the top level, which is `categories.roots()` now.
- `svc.categories`, `svc.items` and `svc.tags` are attributes, not methods. A lookup such as
  `getattr(svc, "get_category_by_slug", None)`, or a proxy that wraps only callables, finds nothing
  and raises no error.

### Changed

- ⚠ **The flat service methods are gone.** Each operation is a member of the collection it acts on:
  `svc.get_category(c)` is `svc.categories[c]`, `list_categories_by_item(i)` is
  `categories.list(item=i)`, `reparent_category` is `categories.move`, and
  `list_related_items_for_sources` is `items.get_many_related`, which returns a `RelatedItems` per
  item. `get_graph()` is `svc.graph()`, and `get_debug()` is the `svc.info` property, where
  `repository_type` and `working_path` are `repository.backend` and `.path`.
- ⚠ **One law over the collections.** On an absent key, subscript raises `Taxomesh<X>NotFoundError`,
  and `get(key, default=None, /)` and anything else named `get*` does not. `in`, `len` and `del`
  complete the forms, and a collection does not iterate: `list(...)` enumerates. A listing returns a
  tuple, a `get_many*` a new dict keyed by identifier or by stored external id.
- ⚠ **A parameter that names an entity takes a row or its `UUID`** (`CategoryRef`, `ItemRef`,
  `TagRef`) and is a noun: `parent`, `item`, `before`, `source`. Anything else, a `str` identifier
  included, raises `TypeError` before storage is read. Filters, `sort_index` and `metadata` are
  keyword-only.
- ⚠ **`items.tag(item, tag)` and `untag` take the item first**, where `assign_tag` took the tag
  first, and `tag` returns its `ItemTagLink`. Passed as two `UUID`s, a call left in the old order
  type-checks: edit each by hand.
- ⚠ **Rows are frozen.** Assigning to a field raises pydantic's `ValidationError`, a `ValueError`,
  and changing `metadata` in place `TypeError`. `update` returns a new row; each field defaults to
  `UNSET`, which leaves it, and `None` clears `external_id` and is a `TypeError` for any other.
  `str(row)` is a plain label, `Music (slug: music, id: …)`, and `Category.is_root` is gone.
- ⚠ **Errors are stdlib errors too:** not-found is a `KeyError`, a refused value a `ValueError`, and
  an argument of the wrong type a `TypeError` (`enabled="yes"` matched nothing, `using=None` opened
  `"default"`); the flags `recursive`, `fuzzy` and `include_items` are read as `if flag:`. No
  `pydantic.ValidationError` leaves a member, and on Django every database error, a commit's
  included, is `TaxomeshRepositoryError`: `except django.db.DatabaseError` no longer matches.
  `TaxomeshRootCategoryError`, a validation error, also refuses a rename to the reserved name.
- ⚠ **A category is at the top level exactly when it has no parent:** `add_parent` removes it from
  the top level, removing its last parent puts it back, and `roots()` and `graph().roots` agree.
  `None`, not the identifier of the implicit root, which is not-found everywhere, stands for the top
  level in `move` and `reorder`, and `move` returns `None`. File stores are normalised as they load,
  and on Django `migrate` runs `0011_root_invariant`; both drop an item's placement in the implicit
  root, so `categories.list(item=…)` never returns it. `0012_implicit_root` stores the implicit root,
  and folds a second one, which two services starting at once could store, into the first.
- ⚠ **A new link with no position goes after the last** (API change): `add_parent`, `place_in` and
  `relate` take `sort_index=None`, so a store lists links in the order they were made, where each
  was at 0 and ties fell to the identifier. A stored link keeps its position, a new category goes
  last, and the HTTP bodies and `--sort-index` do the same.
- ⚠ **Relations:** `unrelate` of an absent relation does nothing, and both relation listings raise
  for an item that is not stored. `list_related` and `get_many_related` keep `enabled` items by
  default and skip a relation to an absent item with one `WARNING` from
  `taxomesh.application.collections.items`. `relation_type="x"` is `relation_types="x"`;
  `skip_on_error` is gone.
- ⚠ **Each service caches its own reads** for `cache_ttl` seconds (5 by default; `0` caches
  nothing), `get_many` included, and a write clears only that service's entries; an expired entry
  is dropped when its member stores the next one; a read inside a transaction is neither cached nor
  served from the cache. A YAML or JSON file has one writer, and a repository whose file another
  writer changed refuses to write. `@memoize(ttl)` and `clear_all_caches()` are gone.
- ⚠ **`YAMLRepository` is `YamlRepository`**, and `taxomesh.repositories` holds the three repository
  classes. `Direction` replaces `DIRECTION_OUTGOING` and `DIRECTION_INCOMING`.
- ⚠ **The repository port**, for a custom backend: lookups are `find_*`, keyed batch reads `map_*`,
  `assign_tag` and `remove_tag` `add_item_tag_link` and `delete_item_tag_link`,
  `get_config_summary()` the `config_summary` property, `get_debug_info()` `describe()`, and
  `list_item_relation_links_for_items` `list_item_relation_links_batch`. `save_category` and
  `save_item` return the stored row and take `expected_version`, a delete removes its links,
  listings return `Sequence`, and `list_item_parent_links` takes `item_ids`,
  `list_category_parent_links` `category_ids` too. `atomic()` keeps every other block of the store
  out, the read-only property `in_transaction` (API change) says whether a transaction is open, and
  both relation listings raise `TypeError` for a bare `str` as `relation_types`.
- ⚠ **Each HTTP handler is `<namespace>_<member>`** (`get_category` is `categories_get`,
  `list_categories` `categories_roots`, `get_graph` `graph`) and returns what its member returns, so
  a lookup answers `None` and your application makes the 404. Arguments after the subject are
  keyword-only, `include_disabled` is `enabled`, `AddParentRequest` and `PlaceInCategoryRequest` are
  `AddCategoryParentRequest` and `PlaceItemRequest`, and the search schemas take `query`, not `q`.
- ⚠ **The command line is the `cli` extra** (`pip install "taxomesh[cli]"`), and each command is its
  member, hyphenated: `item add-to-category` is `item place-in`, `item relation add` is `item
  relate`. `category list` lists every category, `category roots` the top level. `create` and
  `update` take no link option; `--include-disabled` is `--state all`, `--type` a repeatable
  `--relation-type`, both updates take `--enable/--disable`, `tag update --name` is optional, and
  `item create` requires `--name`. `item create --external-id ""` stores `""`, where `item add`
  stored none.
- ⚠ **The Django admin is type-checked** against django-stubs, its mixins take Django's signatures,
  and `GraphEntry` and `RelationEntry` import from `taxomesh.contrib.django.graph_types`. Its graph
  skips relations to a disabled item, and a move on it needs the permission to change that kind; a
  category's page shows *At the top level* read-only and saves parents through the service. Its
  debug page names each row as `svc.info` names it. The `django` extra takes Django 6.x.
- ⚠ **`Item.name` is required.** It may be `""`, but a stored item without the key fails to load.
- ⚠ **The graph holds one node per category**, shared by every parent and compared by identity;
  `walk()` enumerates it, and its roots are ordered by sort index, then identifier. The HTTP
  serializer raises `TaxomeshGraphTooLargeError`, from `taxomesh.contrib.api.errors`, past 100,000
  emitted nodes.
- ⚠ **External ids are `ExternalId` everywhere** (`str | int | UUID | None`); a batch lookup drops a
  `None` and keeps surrounding spaces and `""`, as a write does. Another type, such as `bytes` or a
  `bool`, raises `TypeError` where it was stored as its `str()`. `get_by_external_id` replaces
  `list_categories(external_id=…)`.
- ⚠ **`metadata` is plain JSON:** dicts with text keys, lists or tuples, text, finite numbers,
  booleans and `None`; a tuple is taken as a list, and a `StrEnum` or `IntEnum` member as its value.
  A `datetime`, `UUID`, `Decimal` or `NaN` in it, which the file stores wrote as text, and a value
  that contains itself raise `TaxomeshValidationError`.

### Added

- **Tags read back:** `tags.list(item=…)`, `items.list(tag=…)`, and the port's `list_item_tag_links`
  and `map_tags_by_id`.
- **Optimistic concurrency:** `update(…, expected_version=…)` raises `TaxomeshVersionConflictError`,
  which the HTTP edge answers with 409, and a version below 0 `TaxomeshValidationError`.
- **A graph limited to one category and its descendants,** `svc.graph(root=…)`, and
  `include_items=False`, which reads no item rows; a graph has `len`, subscript, `get`, `in` and
  `node.parents`, and a node's `ancestors()` and `descendants()` reach every level up or down.
- **`items.list(category=…, recursive=True)`**, `tags.update(metadata=…)`, `search(enabled=None)`.
- **One value where a lookup takes several:** `get_many(row)`, `get_many_by_external_id("ab")`,
  `get_many_related(item)` and `relation_types="covers"`.
- **Commands:** `category roots`, `add-parent` and `remove-parent`; `item remove-from` and `untag`;
  and `--state` on `item list-related`.
- **`taxomesh` exports the whole surface**, the service, collections, graph and nodes have
  readable reprs, a link's `str()` is a sentence, and [`llms.txt`](llms.txt) states the surface.
- **`YamlRepository` uses libyaml** when PyYAML has it, as its wheels do: one write is about four
  times faster on a large store.

### Fixed

- On JSON and YAML too, a delete removes every link that names the entity, and a load drops a link
  that names an entity that is not stored.
- An update or a `move` refused by any check stores nothing, on every backend. Metadata that is not
  plain JSON is refused before the write.
- Listing a parent's children or an item's categories reads only the rows not already cached.
- `items.search(category=…, enabled=False)` returns the disabled items it asks for, and
  `get_by_slug("")` answers `None` instead of an unrelated row without a slug.
- Building the graph, serializing it and `taxomesh graph` end on a stored cycle and on any depth;
  `taxomesh graph` stops past 100,000 drawn categories and names `--max-depth`, and refuses a
  negative one. `--show-config` writes values that TOML reads back, refuses a repository type that
  every command refuses, a `type` that is not text included, and the command runs over Django.
- The admin's graph views cost a constant number of queries and answer a failure as the HTTP edge
  does, and its forms save every field they show, a tag without metadata and a top-level category.
  An inline saves each row on its own, the new link before the old one goes, so a refused row keeps
  the link it had.
- `--direction` refuses a value other than its three, which used to answer as `both`.
- A failed file write raises `TaxomeshRepositoryError` from every write, not an `OSError`, and no
  later write carries the failed change to disk, while a write stopped after its file is in place
  keeps it; an operation whose later write fails clears its service's cache, so the service reads
  what was stored. A file repository's lock stops two threads passing one `expected_version`, and a
  write keeps the file's mode.
- An update builds on the stored row, so it never undoes a change another service made within
  `cache_ttl`, and a write that names an entity that another service deleted raises its not-found
  error. Two writes at the same moment, through one repository or on Django, run one after the
  other, so neither loses a change or stores a cycle, a deleted row or link, or a slug that the other
  took. On Django, a slug that another row holds raises `TaxomeshDuplicateSlugError`, not
  `TaxomeshExternalIdConflictError`, and a read given more identifiers or external ids than the
  database accepts in one query runs in several queries: a category of 40,000 items lists on SQLite.
- Migrations `0008`, `0011` and `0012` change the database `migrate --database` names.
  `0008`, released in 0.1.0a30, no longer fails on a store holding a row without an external id.
- A category name the model reads as `__root__`, such as `b"__root__"`, is refused as reserved.
