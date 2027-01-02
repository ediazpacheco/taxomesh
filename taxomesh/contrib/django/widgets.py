"""The widgets and the form field of the taxomesh admin: the JSON editor and the linked select."""

import json
from typing import Any, ClassVar, Final

from django import forms
from django.contrib.admin.widgets import AutocompleteSelect
from django.forms.renderers import BaseRenderer
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

from taxomesh.application.collections.base import _require_plain_json
from taxomesh.exceptions import TaxomeshValidationError

ACE_EDITOR_CDN_URL: Final[str] = "https://cdn.jsdelivr.net/npm/ace-builds@1.43.3/src-min-noconflict/ace.js"
ACE_EDITOR_BASE_PATH: Final[str] = "https://cdn.jsdelivr.net/npm/ace-builds@1.43.3/src-min-noconflict/"


class JsonEditorWidget(forms.Textarea):
    """A text area for a ``JSONField`` that becomes the Ace editor where the page has the Ace library.

    Its HTML is a ``<textarea>`` with the JSON, indented, which the form submits. The page loads the
    Ace library from the jsDelivr CDN, so it is not a Python dependency, and then the widget's own
    script, a static file. Where Ace loaded, the script hides the text area and shows the editor in
    its place. The editor highlights and indents the JSON, and its web worker marks invalid JSON as
    you type. A ``submit`` listener stops the submission while the editor holds invalid JSON.

    Where Ace did not load, the page edits the text area. That is so with no access to the CDN, and
    under a Content Security Policy that allows no script of another host.

    Args:
        attrs: The HTML attributes of the text area.
        height: The height of the editor, as a CSS length.
    """

    class Media:
        css: ClassVar = {"all": ("taxomesh_contrib_django/json_editor.css",)}
        js = (ACE_EDITOR_CDN_URL, "taxomesh_contrib_django/json_editor.js")

    # Any: an override takes what django-stubs' Widget.__init__ takes, whose attrs are dict[str, Any].
    def __init__(self, attrs: dict[str, Any] | None = None, height: str = "300px") -> None:
        self.height = height
        # The script finds the text area by its ``data-ace-base-path``.
        editor_attrs = {"class": "vLargeTextField", "data-ace-base-path": ACE_EDITOR_BASE_PATH, "data-height": height}
        super().__init__(attrs={**editor_attrs, **(attrs or {})})

    def format_value(self, value: object) -> str:
        """Return the JSON that the text area shows, indented.

        Args:
            value: The value of the field: ``None``, JSON text, or a value that JSON can hold.

        Returns:
            ``{}`` for ``None``. Text that is not JSON as it is, so that the user can correct it.
        """
        if value is None:
            return "{}"
        if not isinstance(value, str):
            return json.dumps(value, indent=2, ensure_ascii=False)
        try:
            return json.dumps(json.loads(value), indent=2, ensure_ascii=False)  # a form field gives compact text
        except ValueError:
            return value


class JsonObjectFormField(forms.JSONField):
    """The form field of ``metadata``: an empty submission is ``{}``, and it accepts what the service stores."""

    def clean(self, value: object) -> object:
        """Convert an empty or blank submission to ``{}``, and refuse JSON that the service would refuse.

        Metadata is a dict, so ``null``, a list, a number or a string is an error of the field. So is
        ``NaN``, which Python reads although JSON has no such number, and an object nested deeper than
        ``MAX_METADATA_DEPTH``. The form then comes back with the text that the user typed.
        """
        if value is None or (isinstance(value, str) and not value.strip()):
            value = "{}"
        cleaned = super().clean(value)
        if not isinstance(cleaned, dict):
            raise forms.ValidationError('Metadata must be a JSON object, such as {"key": "value"}.')
        try:
            _require_plain_json(cleaned)
        except TaxomeshValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc
        return cleaned


class TaxomeshForeignKeyWidget(AutocompleteSelect):
    """An ``AutocompleteSelect`` that adds a '↗' link to the admin page of the selected object.

    Its HTML is the Select2 autocomplete of a foreign key, and a link to the admin change page of
    the selected object. The widget builds the change URL from the ``_meta`` of the related model.
    So it works for any model that the admin registers, and its code names no model.

    The server builds the link: it shows the value that was stored when the page loaded, and
    changes after the form is saved. When no value is selected, or when the widget cannot build
    the change URL, it returns what the standard ``AutocompleteSelect`` returns.

    Usage (per-field widget override)::

        from taxomesh.contrib.django.widgets import TaxomeshForeignKeyWidget

        class MyForm(forms.ModelForm):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.fields["item"].widget = TaxomeshForeignKeyWidget(
                    field=MyModel._meta.get_field("item"),
                    admin_site=admin.site,
                )

    To use it on every taxomesh foreign key of an admin, with no code for each field, use
    ``taxomesh.contrib.django.admin.TaxomeshForeignKeyMixin``.
    """

    # Any: an override takes what django-stubs' Widget.render takes, whose attrs are dict[str, Any].
    def render(
        self,
        name: str,
        value: object,
        attrs: dict[str, Any] | None = None,
        renderer: BaseRenderer | None = None,
    ) -> SafeString:
        """Return the autocomplete select and, when a value is selected, the '↗' change link.

        Args:
            name: The ``name`` attribute of the HTML input.
            value: The value of the field, the primary key of the related object, or ``None`` or
                empty when no value is selected.
            attrs: The HTML attributes, passed to the parent widget.
            renderer: The Django form renderer, passed to the parent widget.

        Returns:
            Safe HTML: the Select2 widget, then the link to the admin change page of the selected
            object. The link is present only when a value is selected and the widget can build its
            change URL.
        """
        output = super().render(name, value, attrs, renderer)
        if not value:
            return output
        try:
            opts = self.field.remote_field.model._meta
            url = reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=[value])
            link = format_html(
                ' <a href="{}" title="View in admin">&#8599;</a>',
                url,
            )
            return mark_safe(output + link)
        except NoReverseMatch:
            return output
