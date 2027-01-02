# Compared with other packages

This page says when taxomesh fits, and when another package fits better. What it says of the other
packages comes from their own documentation.

## When a category needs several parents

In a tree, each category has one parent. Some classifications do not fit a tree, because one
category belongs under two or more others. Information architects name this a polyhierarchy.

A store is an example. Game consoles is one category. It comes first under Video games, and after
TVs under Electronics
([Nielsen Norman Group](https://www.nngroup.com/articles/polyhierarchy/) describes a store that
lists a console under both):

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from taxomesh import TaxomeshService
from taxomesh.repositories import YamlRepository

with TemporaryDirectory() as directory:
    svc = TaxomeshService(YamlRepository(Path(directory) / "taxonomy.yaml"))
    video_games = svc.categories.create(name="Video games")
    electronics = svc.categories.create(name="Electronics")
    consoles = svc.categories.create(name="Game consoles")
    games = svc.categories.create(name="Games")
    tvs = svc.categories.create(name="TVs")

    svc.categories.add_parent(consoles, video_games, sort_index=0)
    svc.categories.add_parent(games, video_games, sort_index=10)
    svc.categories.add_parent(tvs, electronics, sort_index=0)
    svc.categories.add_parent(consoles, electronics, sort_index=10)

    graph = svc.load_graph()
    assert [child.category.name for child in graph[video_games].children] == ["Game consoles", "Games"]
    assert [child.category.name for child in graph[electronics].children] == ["TVs", "Game consoles"]
    assert len(svc.categories) == 5
```

In a tree, the store keeps two Game consoles categories, and their names, items and children can
differ after an edit. Other fields have the same need:

| Where | The category with several parents |
|---|---|
| Courses | Python comes first under Programming, and third under Data science |
| Musical instruments | A piano is a keyboard, a percussion and a string instrument ([Nielsen Norman Group](https://www.nngroup.com/articles/polyhierarchy/)) |
| Biology | In the [Gene Ontology](https://geneontology.org/docs/ontology-relations/), the mitochondrion is an organelle and is part of the cytoplasm |
| Medicine | [SNOMED CT](https://docs.snomed.org/snomed-international-documents/snomed-ct-glossary/p/polyhierarchy) is a hierarchy in which a concept has one or more parents |

A different need looks similar: one product, article or track that appears in several categories.
That is an item with several category links, and the categories can still form a tree. taxomesh stores
both. A category link has its own `sort_index`, so the item has a different position in each category.

## Which package to use

| You need | Use |
|---|---|
| A tree | [django-tree-queries](https://github.com/feincms/django-tree-queries) or [django-treebeard](https://github.com/django-treebeard/django-treebeard). Each is a base class for your Django model, and the database reads a subtree. [django-mptt](https://github.com/django-mptt/django-mptt) recommends django-tree-queries for a new project. |
| Tags on a Django model | [django-taggit](https://github.com/django-commons/django-taggit). It is one manager on the model, and you filter your queryset by tag. |
| A graph of your own Django models on PostgreSQL | [django-postgresql-dag](https://github.com/OmenApps/django-postgresql-dag). It reads the descendants, the ancestors or a path in one query. It supports PostgreSQL only. |
| Graph algorithms on data in memory | [NetworkX](https://networkx.org/). It does not store the graph. |
| Two parents and nothing more, in Django | A `ManyToManyField("self", symmetrical=False)`. You then write the check for cycles, the order and the batch reads. |
| Categories with several parents, items with an order in each category, tags and typed relations | taxomesh |

## What taxomesh adds

- **Several parents, and no cycle.** A category has any number of parents. A parent link that
  closes a cycle raises `TaxomeshCycleError`.
- **An order under each parent.** Each parent link and each category link has its own `sort_index`.
- **Items.** A category is one kind of entity and an item is another. One item has a category link in
  each of its categories.
- **Typed relations.** A relation from one item to another has a type that you name, a `sort_index`
  and `metadata`.
- **One service.** Categories, category links, tags and relations are behind one `TaxomeshService`.
- **Pluggable storage.** The service's API is the same on every storage backend. taxomesh ships
  three: a YAML file, a JSON file and the Django ORM. You can also
  [write your own](repositories.md#write-your-own-backend). `taxomesh` imports no Django, so a
  script or a service of another framework can use it.
- **No change to your tables.** taxomesh stores its own entities. Your model keeps its key, and
  takes no base class and no new column.
- **An admin.** The Django admin has a graph view, in which drag and drop reorders and moves.

## What taxomesh does not do

- **It is not a field on your model.** An item stands for your record through its `external_id`,
  and your code keeps the two in step. [Django integration](django-integration.md) shows how.
- **It does not filter your queryset.** Ask taxomesh for the items of a category, then filter your
  model by their external ids.
- **It does not read the graph in the database.** `svc.load_graph()` builds a graph snapshot in memory.
- **It does not share a file between writers.** A YAML or JSON store has one writer
  ([File backends](repositories.md#file-backends)). Processes share a store through Django.
- **It requires Python 3.13 or later**, and Django 6.x for the Django backend.
