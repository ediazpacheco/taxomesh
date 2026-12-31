"""The app registry as the migrations before 0014 see it.

Those migrations ask for the model of an item in a category under the name that it had at their
state, ``ItemParentLinkModel``. A test that runs one of their functions over the test database has
the models of today, so this registry answers that name with the model that replaced it.
"""

from typing import Any

from django.apps import apps

RENAMED = {"ItemParentLinkModel": "ItemCategoryLinkModel"}


class AppsBefore0014:
    """``get_model`` of the live registry, with the earlier name of the renamed model."""

    # Any: the model class, as ``Apps.get_model`` returns it.
    def get_model(self, app_label: str, model_name: str) -> Any:
        """Return the model, given under the name that it had before migration 0014."""
        return apps.get_model(app_label, RENAMED.get(model_name, model_name))


apps_before_0014 = AppsBefore0014()
