"""The HTTP modules of taxomesh, for an application that has its own web framework.

An endpoint validates its input with a schema, calls the member of ``TaxomeshService``, and gives
the result to a serializer or the error to ``errors.to_status_and_body``. The package has three modules:

- ``schemas``: the pydantic request models, which validate the input.
- ``errors``: the mapping from a taxomesh error to an HTTP status and a body.
- ``serializers``: the conversion of rows and graph snapshots to values that JSON can hold.
"""

from taxomesh.contrib.api import errors, schemas, serializers

__all__ = ["errors", "schemas", "serializers"]
