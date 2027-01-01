# Contributing

`taxomesh` is a personal open-source project. Issues and pull requests are
welcome. There is no guaranteed response time.

## What a change needs

- New behavior needs a test.
- The four quality gates below pass.
- Discuss a substantial change to the public API with the maintainer before you write it: open an
  issue first.
- The maintainer decides whether a change is accepted.

## Development setup

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-extras
```

This installs the `cli` and `django` extras beside the `dev` dependency group. The `dev` group in
`pyproject.toml` lists the tools below. Both extras are optional for using the library. The test
suite covers the command line and the Django backend, so it needs both.

## Quality gates

All four must pass before a change is merged to `main`. CI runs ruff and mypy on Python 3.13. It
runs the tests on Python 3.13 and 3.14 with the Django version that `uv.lock` pins (6.0), and on
Python 3.13 with the latest Django 6.x. CI also builds the wheel and checks that it installs and
imports.

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict .
uv run pytest
```

No test runs the scripts of the Django admin. After a change to `graph.js` or `json_editor.js`, try the
page in a browser: open a branch, reorder, move an entry to another category, and try a move that is
refused.

`uv run pre-commit install` installs a hook that runs `ruff check --fix`, `ruff format` and mypy
before each commit. The hook's ruff is the lowest version that the `dev` group allows.

## Design first

Feature work is designed before it is written. [`docs/design.md`](docs/design.md) holds the
architecture and API-design rules, the reason for each, and the test that enforces it. A change
keeps those rules, or changes a rule on that page in the same pull request. A change to the public
API also keeps the signature ledger (`tests/surface/public_surface.txt`) and `llms.txt` in step.

## Code conventions

- **Types.** `mypy --strict` checks `taxomesh/` and `tests/`. Use `Any` only where a comment
  `# Any: <reason>` above it says why. Write an optional type as `X | None`.
- **Constants.** A value with a meaning in the domain or in the configuration is a named constant,
  `UPPER_SNAKE_CASE: Final[T]`, defined once and imported where it is used. A self-evident literal,
  such as `""`, `0`, `1` or `True`, needs no name.
- **Classes and functions.** State lives in a class, and no module holds mutable state.
  Near-identical classes share an ABC or a mixin; a `Protocol` stays structural, with no
  implementation. A module-level function is correct for pure logic, a CLI command or the composition
  root.
- **Style.** Line length 119, never 88, as `pyproject.toml` sets it. Target Python 3.13. ruff's `I`
  rules sort the imports.
- **Docstrings.** Use Google style. Every module starts with a module docstring, except an empty
  `__init__.py` and a Django migration. A public function or method has a one-line summary, then
  `Args:`, `Returns:` and `Raises:` as needed. Add an `Example::` block where the shape of the
  return value is not obvious. A private member, whose name starts with `_`, needs no docstring, but
  complex logic deserves one.
- **Simplicity.** Keep it simple (KISS), say each thing once (DRY), and build only what is needed
  now (YAGNI). Prefer flat code to nested code, and small functions with one purpose.
- **History.** Code and tests say what is true now, and `CHANGELOG.md` holds the history.
  `tests/test_no_process_ids.py` refuses ticket, task and specification identifiers in `taxomesh/`
  and `tests/`.
- **Language.** Code, comments, docstrings, documentation and messages are in English, written as
  [Writing](#writing) says.

## Writing

The project's English text is inspired by
[ASD-STE100 Simplified Technical English](https://www.asd-ste100.org/). These rules cover the README,
the guides under `docs/`, `llms.txt`, docstrings, comments, error messages, the command's help and
output, and the Django admin's text. They do not cover user data, test fixture values, `LICENSE`,
the entries of published releases, or messages that another library writes.

### Rules

1. Write one main idea in each sentence. Name who acts: the caller, the service, a collection, the
   repository or the command.
2. Use active, literal words, with no idiom, metaphor, rhetorical question or filler. Put a condition
   before its result when that is clearer.
3. Write a procedure as instructions in the imperative, and behavior as statements of fact.
4. Use one term for one concept, as the terminology list gives it, and define a technical term before
   you use it. Keep a familiar Python term where it is precise, such as subscript or `KeyError`.
   Never rename a Python name to fit a term: the port's `find_item_by_id` is a lookup.
5. Keep each qualification, exception, scope and unit. Do not make a claim simpler if the simpler
   claim is false.
6. Use a list or a table for parallel facts. Keep the reasons and the examples that a reader needs.
7. In a docstring, keep the Google structure ([Code conventions](#code-conventions)). Start an error
   message with a capital letter, a parameter name or a value, and end it with no period.

No tool checks these rules: read your change against them and against the terminology list.
`tests/test_error_messages.py` checks only the form of each error message.

### Terminology

Each term has one meaning in the project's text.

| Term | Meaning | Use |
|---|---|---|
| entity | A category, an item or a tag. An entity keeps its identifier when it is updated. | "An entity of another kind". Never for an object of your own system, which is a record. |
| row | The stored values of one entity at one version: a frozen `Category`, `Item` or `Tag`. `update` stores a new row of the same entity. | A member returns rows. A parameter that names an entity takes a row or a `UUID`. |
| category | An entity that can have parents and children, and that holds items. | |
| item | An entity that you add to categories, and to which you add tags and relations to other items. | |
| tag | An entity with a name, which you attach to items. A tag has no slug, no external id and no `enabled` field. | |
| record | An object that your own system stores, such as a product, an article or a track. taxomesh does not store it. A category or an item can stand for it through its external id. | "Your record", "a record of yours". |
| log record | One entry that a logger emits, a `logging.LogRecord`. | Always "log record", never "record" alone. |
| identifier | The `UUID` of an entity: `category_id`, `item_id` or `tag_id`. `create` assigns it. | "Identifier". "id" only in the term "external id" and in code names. |
| external id | The key of your record, stored on a category or an item as `external_id`. It is given as a `str`, an `int` or a `UUID`, stored as text, and unique within its kind. | "External id", not "external identifier". |
| slug | A text key for URLs, on a category or an item, unique within its kind. `""` is no slug. | |
| link | A stored connection between two entities, by their identifiers. A link is frozen, as a row is. | A link is not a row. |
| parent link | A `CategoryParentLink`: one category under one parent, with its own `sort_index`. | "Add a parent", "remove a parent". |
| category link | An `ItemCategoryLink`: one item in one category, with its own `sort_index`. | "Add an item to a category", "remove an item from a category", "the items in a category". Never "parent" for the category of an item, and never "place" or "placement". |
| relation | An `ItemRelationLink`: a directed, typed link from a source item to a target item. | "Item-to-item relation" when the text also names other links. "Relation link" only in the member that lists them, `items.list_relation_links`. |
| tag link | An `ItemTagLink`: one tag on one item. | "Add a tag to an item", "remove a tag from an item". |
| root category | A category that has no parent. `list_roots()` and `load_graph().roots` list the root categories, and `None` stands for no parent in `move` and `reorder`. | "A root category", "the root categories". Never "top level" or "top-level category". |
| implicit root | The stored category named `__root__`. In storage, each root category has a parent link to it. No member returns it, and every member treats its identifier as that of a category that is not stored. | Always "the implicit root", in full: it is not a root category, and "root" alone names neither. In `svc.load_graph(root=…)`, `root` is the category that a smaller graph starts at. |
| collection | `svc.categories`, `svc.items` or `svc.tags`: the object that has the members for one kind of entity. The service builds the three. | "Container" only for the forms that the collections share with the graph snapshot. |
| subject | The entity that a member acts on, given positionally, such as the item of `items.add_tag(item, tag)`. | A filter is not a subject. |
| lookup | A member that finds rows, or their identifiers, by key and answers a miss without raising, unless a batch lookup is given `strict=True`: `get`, `get_by_*` and `get_many*`, and on the port `find_*` and `map_*`. | "Batch lookup" for `get_many*` and `map_*`. |
| listing | A `list*` member, or the tuple that it returns. | |
| page | The rows of one listing from position `offset`, at most `limit` of them: the listing sliced, `full[offset:offset + limit]`. | A page is a tuple, as a listing is. |
| sort index | The position of a parent link, a category link or a relation, lower first: its `sort_index`. | |
| category graph | The stored categories and their parent links. | |
| graph snapshot | The `TaxomeshGraph` that `svc.load_graph()` returns: a read-only copy of the category graph. A later write does not change it. | "The graph" when the text is about `svc.load_graph()`. |
| graph node | A `CategoryNode`: one category in a graph snapshot, with its parents, children and items. | One node for each category, however many paths reach it. |
| prime | What a category listing does to the per-row cache: it puts each row that it reads into the cache that subscript, `get` and `in` read. | Only for that cache. |
| storage backend | A kind of storage: a YAML file, a JSON file, the Django ORM, or your own class that implements the port. | "Backend", "file backend". |
| port | `TaxomeshRepositoryBase`, the `Protocol` that a backend implements. | |
| repository | One object of a backend class, such as `YamlRepository("data/taxomesh.yaml")`. `svc.repository` is the repository of a service. | "Adapter" only for the three shipped repository classes, in the architecture. |
| storage read | One call to the repository. On Django, a call with more keys than the database takes in one query runs as several queries. | For the cost of a member. |
| service | One `TaxomeshService` object. It owns one repository, one cache and the three collections. | |
| absent, a miss | A key that names no stored entity. A `get*` member answers a miss with `None`, with its default, or by leaving the key out. A batch lookup, or a `list` or `count` given `external_ids`, raises its not-found error instead when it is given `strict=True`. | "Absent", "a miss". Not "missing". |
| wrong address | A subject or a filter that names an entity that is not stored. The member raises the not-found error of that entity. | A wrong address is not a miss. |
| `None` | A Python value whose meaning each parameter sets: no value (`external_id`), every row (`enabled`), no parent (`move`, `reorder`), or no filter (`parent`, `item`, `category`, `tag`, `external_ids`). A `get*` member returns it for a miss. | Say what `None` means at that parameter. "Null" only for JSON. |
| `UNSET` | The default of each `update` field. It keeps the stored value. | `UNSET` is not `None`: `external_id=None` clears the external id. |
| default | The value that a parameter takes when the call omits it, as the signature shows. | |
| omitted argument | An argument that a call does not give, so that it takes its default. An HTTP update request keeps the stored value of an omitted field. | "Omit", "omitted". |
| atomic file replacement | How a file repository writes: the whole store goes to a temporary file, and `os.replace` puts it over the old file. The file is never partly written. | "Writes atomically". Not "transaction". |
| block | The body of `with svc.atomic():`, or of the port's `with repository.atomic():`. Its writes are stored together, or none of them when it raises, on every backend. Each member that writes runs in one. | "A block", "the outermost block". |
| transaction | A transaction of a database. The `atomic()` block of `DjangoRepository` is one, and a block inside it is a savepoint. A file repository has none: its block writes the file once, and puts memory back when it raises. | Only for a database, and for the port's `in_transaction`. |
| conditional update | An `update` given `expected_version`. The repository compares the stored version and writes `version + 1` in one step. When the stored version is different, the update raises `TaxomeshVersionConflictError` and stores nothing. When the row is no longer stored, it raises the not-found error of its kind. This is optimistic concurrency. | "Conditional update". |

## Tests

The suite lives in `tests/`, and its folders follow the package layout. `pytest` fails when the
tests cover less than 80% of the package (`--cov-fail-under=80` in `pyproject.toml`).

The suite runs on SQLite. CI also runs `tests/contrib/django/` on PostgreSQL, where writers wait for
one row and not for the whole database. To do the same, set `TAXOMESH_TEST_DATABASE=postgresql` and
the variables that `psql` reads, such as `PGHOST`, `PGUSER` and `PGPASSWORD`.

`tests/docs/test_doc_examples.py` runs every `python` block of `README.md` and of the pages under
`docs/`, so an example that stops working fails the suite. Tag a block that does not run
` ```python notest `. The test pins how many blocks each page runs: when you add a page or a runnable
block, update `RUNNABLE_BLOCKS` there. Each user page, except `docs/cli.md` and `docs/design.md`, has
a line budget in `tests/docs/test_page_budgets.py`.

A script generates the command table in `docs/cli.md` and the signatures in `llms.txt`. After you
change a command or a public signature, regenerate them as `tests/docs/_reference.py` explains, and
read the diff.

## Pull requests

[`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md) lists the
quality gates. Please fill it in.

## Security

Report a vulnerability privately, as [`SECURITY.md`](SECURITY.md) says, and not in a public issue.
