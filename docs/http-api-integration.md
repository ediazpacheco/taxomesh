# HTTP API Integration

`taxomesh` ships **no HTTP server**. An endpoint of your application calls `TaxomeshService`, as
any other code does. `taxomesh.contrib.api` gives it what HTTP adds: the request models, the JSON
form of rows and graphs, and the error mapping. taxomesh does no authentication, no authorization
and no rate limiting: your application does them. The modules depend on no web framework:

```python
from taxomesh.contrib.api import schemas      # Pydantic request models, search included
from taxomesh.contrib.api import errors       # errors.to_status_and_body(exc) -> (status_code, body)
from taxomesh.contrib.api import serializers  # graph_to_dict, items_to_list, categories_to_list
```

## Call the service from a request

The fields of a request schema are the arguments of the member that it serves, so an endpoint
passes them on:

| Request | Call |
|---|---|
| `CreateCategoryRequest`, `CreateItemRequest`, `CreateTagRequest` | `service.items.create(**body.model_dump())` |
| `UpdateCategoryRequest`, `UpdateItemRequest`, `UpdateTagRequest` | `service.items.update(item_id, **body.model_dump(exclude_unset=True))`, which passes only the fields that the request set |
| `AddCategoryParentRequest`, `AddItemToCategoryRequest` | `service.categories.add_parent(category_id, body.parent_category_id, sort_index=body.sort_index)`, `service.items.add_to_category(item_id, body.category_id, sort_index=body.sort_index)` |
| `SearchItemsRequest`, `SearchCategoriesRequest` | `service.items.search(params.query, limit=params.limit, category=params.category_id)`, with each other field under its own name |

A field that names an entity ends in `_id`, as HTTP names an entity by its identifier: `category_id`
is the member's `category`, and `parent_category_id` its `parent`. A lookup (`get`, `get_by_slug`,
`get_by_external_id`) returns `None` on a miss, which your application turns into its 404. A subject
or a filter that names an entity that is not stored raises the not-found error of that entity. A
member's arguments are typed, so parse what arrives as text: a query string's `enabled="true"` is a
`TypeError`, not a filter. The search schemas parse text:
`SearchItemsRequest(query="blue", enabled="false", limit="5")` holds `False` and `5`. Only the search
schemas bound `query`, at `MAX_SEARCH_QUERY_LENGTH` (500) characters (`taxomesh.domain.constants`).
`categories.list` and `items.list` take `limit` and `offset`, and return one page.
`serializers.items_to_list` and `serializers.categories_to_list` make it the JSON list, with no
total. A client has read the last page when a page holds fewer than `limit` rows: an empty page, when
the number of rows is a multiple of `limit`.

```python
from pathlib import Path

from taxomesh import TaxomeshError, TaxomeshService, TaxomeshVersionConflictError
from taxomesh.repositories import YamlRepository

Path("example.yaml").unlink(missing_ok=True)  # each run starts with an empty store
service = TaxomeshService(YamlRepository("example.yaml"))

# A create request carries the arguments of `create`.
music = service.categories.create(**schemas.CreateCategoryRequest(name="Music", external_id="cat-music").model_dump())
jazz = service.categories.create(**schemas.CreateCategoryRequest(name="Jazz").model_dump())
parent = schemas.AddCategoryParentRequest(parent_category_id=music.category_id)
service.categories.add_parent(jazz, parent.parent_category_id, sort_index=parent.sort_index)
item = service.items.create(**schemas.CreateItemRequest(name="Kind of Blue", slug="kind-of-blue").model_dump())
link = schemas.AddItemToCategoryRequest(category_id=jazz.category_id)
service.items.add_to_category(item, link.category_id, sort_index=link.sort_index)

# An update passes only the fields that the request set: an omitted field is left as it is stored.
body = schemas.UpdateCategoryRequest(name="Modal Jazz")
renamed = service.categories.update(jazz, **body.model_dump(exclude_unset=True))
assert renamed.enabled and renamed.name == "Modal Jazz"

# A lookup answers None on a miss.
assert service.categories.get_by_external_id("cat-music") == music
assert service.items.get_by_slug("no-such-slug") is None

# Search takes the fields of its request; serializers turn rows and graphs into JSON-ready values.
params = schemas.SearchItemsRequest(query="blue", category_id=music.category_id, recursive=True)
found = service.items.search(params.query, limit=params.limit, category=params.category_id, recursive=params.recursive)
assert serializers.items_to_list(found)[0]["name"] == "Kind of Blue"
assert [root["category"]["name"] for root in serializers.graph_to_dict(service.load_graph())["roots"]] == ["Music"]

# A refused write maps to a status: a cycle is a validation error, 422.
try:
    service.categories.add_parent(music, jazz)
except TaxomeshError as exc:
    assert errors.to_status_and_body(exc)[0] == 422
else:
    raise AssertionError("a cycle is refused")
assert errors.to_status_and_body(TaxomeshVersionConflictError("stale"))[0] == 409
```

An update request is partial. The JSON Schema publishes no default for a stored field. The schema
refuses a `null` on a field that cannot be `None`, and `"external_id": null` clears the external id.
`expected_version` is a condition and not a stored field: given, the update succeeds only if the
stored row is at that version.

## Serialize a result

A row is a pydantic model: `row.model_dump(mode="json")` is its JSON form. `serializers.items_to_list`
and `serializers.categories_to_list` do that for a listing or a search.
`serializers.graph_to_dict` starts at `graph.roots`, the root categories. So a category that no
root category reaches is not in the document, though the graph holds it and `walk()` yields it.
A category with several parents is written once for each path to it. Past
`serializers.MAX_EMITTED_NODES` (100,000) nodes, `graph_to_dict` raises `TaxomeshGraphTooLargeError`.

## FastAPI example

```python notest
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

from taxomesh import TaxomeshError, TaxomeshService
from taxomesh.contrib.api import errors, schemas, serializers

app = FastAPI()
service = TaxomeshService()  # taxomesh.toml in the working directory, else data/taxomesh.yaml


@app.exception_handler(TaxomeshError)
def taxomesh_error(request, exc):
    status, body = errors.to_status_and_body(exc)
    return JSONResponse(body, status_code=status)


@app.post("/categories", status_code=201)
def create_category(body: schemas.CreateCategoryRequest):
    return service.categories.create(**body.model_dump())


@app.get("/categories/{category_id}")
def get_category(category_id: UUID):
    category = service.categories.get(category_id)
    if category is None:
        raise HTTPException(status_code=404, detail=f"Category not found: {category_id}")
    return category


@app.patch("/categories/{category_id}")
def update_category(category_id: UUID, body: schemas.UpdateCategoryRequest):
    return service.categories.update(category_id, **body.model_dump(exclude_unset=True))


@app.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: UUID):
    service.categories.delete(category_id)


@app.get("/search/items")  # ?query=blue&limit=5: the schema is the query string, in FastAPI 0.115 or later
def search_items(params: Annotated[schemas.SearchItemsRequest, Query()]):
    fields = params.model_dump(exclude={"category_id"})
    return serializers.items_to_list(service.items.search(category=params.category_id, **fields))


@app.get("/categories/{category_id}/items")
def list_category_items(category_id: UUID, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    # FastAPI refuses a value out of range with 422. A page of fewer than `limit` items is the last.
    page = service.items.list(category=category_id, limit=limit, offset=offset)
    return serializers.items_to_list(page)


@app.get("/graph")
def get_graph():
    return serializers.graph_to_dict(service.load_graph())
```

A Django view makes the same calls. For a row, it returns
`JsonResponse(row.model_dump(mode="json"))`. For a listing, a search or the graph, it returns the
serializers' output. `graph_to_dict` returns a dict, and `items_to_list` and `categories_to_list` a
list, which needs `JsonResponse(..., safe=False)`.

A request schema refuses bad input with `pydantic.ValidationError`, and so a field that it does not have:
a misspelled filter is an error, and never a search without it. Neither that error nor a
`TypeError` is a `TaxomeshError`, so `errors.to_status_and_body` would answer 500 for them. FastAPI answers 422
itself when the schema is a parameter of the endpoint: a body, or the query string of `search_items`.
Where your own code builds the schema, as a Django view does, catch the error and answer 422.

## Error mapping

| Exception | HTTP status | `detail` |
|-----------|-------------|----------|
| `TaxomeshDuplicateSlugError`, `TaxomeshDuplicateExternalIdError`, `TaxomeshVersionConflictError` | 409 | the exception's message |
| `TaxomeshNotFoundError` and its subclasses | 404 | the exception's message |
| `TaxomeshValidationError` and its other subclasses | 422 | the exception's message |
| any other `TaxomeshError`, `TaxomeshRepositoryError` and `TaxomeshGraphTooLargeError` included | 500 | `errors.GENERIC_SERVER_ERROR_DETAIL` |

taxomesh writes the message of a client error from the caller's own input, so it is safe to show.
The message of a server error is not: `TaxomeshRepositoryError` carries the backend's message as it
is, table names and file paths included. So the body of a 500 is a fixed string.

The original exception and its traceback go to one `ERROR` log record on the
`taxomesh.contrib.api.errors` logger. That log record reaches your handlers as any log record does
([Logging](python-api.md#logging)). On Django, the `django.request` log record of the same 500
carries no traceback. For the taxomesh log record, see
[Send the server errors by email](django-integration.md#send-the-server-errors-by-email).

← [Back to README](../README.md)
