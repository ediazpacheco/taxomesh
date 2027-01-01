"""The linked record of a category or an item: the settings that name its model, and its admin URL."""

import logging
from typing import Final

from django.apps import apps
from django.conf import settings
from django.urls import reverse

logger = logging.getLogger(__name__)

TAXOMESH_LINKED_MODEL_SETTING: Final[str] = "TAXOMESH_LINKED_MODEL"
TAXOMESH_CATEGORY_LINKED_MODEL_SETTING: Final[str] = "TAXOMESH_CATEGORY_LINKED_MODEL"


def _linked_model_label(setting_name: str) -> str | None:
    """Return the ``"app_label.ModelName"`` that a linked-model setting holds, or ``None`` when it is not set or empty.

    Args:
        setting_name: The Django setting.
    """
    label: str | None = getattr(settings, setting_name, None)
    return label or None


def _category_linked_model_setting() -> str:
    """Return the setting that names the linked model of a category.

    It is ``TAXOMESH_CATEGORY_LINKED_MODEL`` when that setting is set, and ``TAXOMESH_LINKED_MODEL``
    otherwise. The category pages, the category list and the graph use this rule.
    """
    if _linked_model_label(TAXOMESH_CATEGORY_LINKED_MODEL_SETTING):
        return TAXOMESH_CATEGORY_LINKED_MODEL_SETTING
    return TAXOMESH_LINKED_MODEL_SETTING


def _resolve_linked_url(external_id: str | None, setting_name: str = TAXOMESH_LINKED_MODEL_SETTING) -> str | None:
    """Return the admin change URL of the record that an external id names in the linked model.

    The Django setting ``setting_name`` names the linked model, as ``"app_label.ModelName"``. The
    function builds the URL of that model's admin change page with the external id as the primary
    key. It does not check that a record with that key exists. When the setting is not set, it
    returns ``None``, since the setting is optional. When it cannot build the URL, it logs a warning
    and returns ``None``.

    Args:
        external_id: The external id, which the function uses as the primary key in the linked
            model. An empty value or ``None`` returns ``None``.
        setting_name: The Django setting that names the linked model. The default is
            ``TAXOMESH_LINKED_MODEL``.

    Returns:
        The admin change URL, or ``None``.
    """
    linked_model_label = _linked_model_label(setting_name)
    if not external_id or linked_model_label is None:
        return None
    try:
        linked_model = apps.get_model(linked_model_label)
        app_label = linked_model._meta.app_label
        model_name = linked_model._meta.model_name
        return reverse(f"admin:{app_label}_{model_name}_change", args=[external_id])
    except Exception as exc:
        logger.warning("_resolve_linked_url(%r, %r) failed: %s", external_id, setting_name, exc)
        return None
