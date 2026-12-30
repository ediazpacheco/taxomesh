"""Resolve the repository that a service uses when the caller gives it none.

``taxomesh.toml`` names the storage backend and where it keeps its data. Without the file, a YAML
file in ``./data/`` holds the taxonomy. This is the one module that reads the file.
``TaxomeshService`` imports this module only when the caller gives it no repository. The command
line reads the file through this module for ``--show-config``.

This module imports every adapter, so it is outside ``taxomesh.application``. The service depends
on the repository port, and this module chooses the adapter that the configuration names.
"""

import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from taxomesh.adapters.repositories.django_repository import DEFAULT_DJANGO_USING, DJANGO_REPO_TYPE, DjangoRepository
from taxomesh.adapters.repositories.json_repository import DEFAULT_JSON_PATH, JSON_REPO_TYPE, JsonRepository
from taxomesh.adapters.repositories.yaml_repository import DEFAULT_YAML_PATH, YAML_REPO_TYPE, YamlRepository
from taxomesh.exceptions import TaxomeshConfigError
from taxomesh.ports.repository import TaxomeshRepositoryBase

CONFIG_FILENAME: Final[str] = "taxomesh.toml"

# Each builder is handed the ``[repository]`` section. A file backend given no path is built
# with none, so its own module's default applies.
# Any: a TOML table's values are whatever the file holds, as tomllib types them.
_BUILDERS: Final[Mapping[str, Callable[[Mapping[str, Any]], TaxomeshRepositoryBase]]] = {
    YAML_REPO_TYPE: lambda section: YamlRepository(Path(section["path"])) if "path" in section else YamlRepository(),
    JSON_REPO_TYPE: lambda section: JsonRepository(Path(section["path"])) if "path" in section else JsonRepository(),
    DJANGO_REPO_TYPE: lambda section: DjangoRepository(using=section.get("using", DEFAULT_DJANGO_USING)),
}

SUPPORTED_REPO_TYPES: Final[tuple[str, ...]] = tuple(_BUILDERS)
"""The values that ``[repository] type`` accepts."""


def config_file(config_path: Path | str | None) -> Path:
    """Return the config file to read: ``config_path``, else ``taxomesh.toml`` in the working directory."""
    return Path(config_path) if config_path is not None else Path.cwd() / CONFIG_FILENAME


# Any: a TOML document's values are whatever the file holds, as tomllib types them.
def _read(path: Path) -> dict[str, Any]:
    """Return the parsed config file, or an empty document when there is no file.

    Raises:
        TaxomeshConfigError: If the file exists but cannot be read or parsed.
    """
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise TaxomeshConfigError(f"Could not parse config file {path}: {exc}") from exc
    except OSError as exc:
        raise TaxomeshConfigError(f"Could not read config file {path}: {exc}") from exc


# Any: a TOML document's values are whatever the file holds, as tomllib types them.
def _document(config_path: Path | str | None) -> tuple[Path, dict[str, Any]]:
    """Return the config file to read and its parsed document.

    A file that the caller names must exist. With no ``config_path``, the file is ``taxomesh.toml``
    in the working directory, which need not exist: the document is then empty.

    Raises:
        TaxomeshConfigError: If ``config_path`` names a file that does not exist, or if the file
            exists but cannot be read or parsed.
    """
    path = config_file(config_path)
    if config_path is not None and not path.exists():
        raise TaxomeshConfigError(f"Config file {path} does not exist")
    return path, _read(path)


# Any: a TOML document's values are whatever the file holds, as tomllib types them.
def _table(document: Mapping[str, Any], name: str, path: Path) -> Mapping[str, Any]:
    """Return the document's table of this name, empty when it has none.

    Raises:
        TaxomeshConfigError: If the document holds something other than a table under the name.
    """
    table = document.get(name, {})
    if not isinstance(table, Mapping):
        raise TaxomeshConfigError(f"Invalid config file {path}: {name} must be a table, not {type(table).__name__}")
    return table


# Any: a TOML table's values are whatever the file holds, as tomllib types them.
def _check_text(table: Mapping[str, Any], table_name: str, key: str, path: Path) -> None:
    """Refuse a value under ``key`` that is not a string.

    Raises:
        TaxomeshConfigError: If the table holds the key with a value other than a string.
    """
    value = table.get(key)
    if value is not None and not isinstance(value, str):
        raise TaxomeshConfigError(
            f"Invalid config file {path}: {table_name}.{key} must be a string, not {type(value).__name__}"
        )


# Any: a TOML document's values are whatever the file holds, as tomllib types them.
def _repository_section(document: Mapping[str, Any], path: Path) -> tuple[Mapping[str, Any], str]:
    """Return the document's ``[repository]`` section and the type it names, YAML when it names none.

    Raises:
        TaxomeshConfigError: If the section holds a ``type``, a ``path`` or a ``using`` that is not a
            string. Also if the section names a repository type that taxomesh does not support.
    """
    section = _table(document, "repository", path)
    _check_text(section, "repository", "type", path)
    repo_type = section.get("type", YAML_REPO_TYPE)
    if repo_type not in _BUILDERS:
        supported = ", ".join(f"'{name}'" for name in SUPPORTED_REPO_TYPES)
        raise TaxomeshConfigError(
            f"Unsupported repository type '{repo_type}' in {path}: the supported types are {supported}"
        )
    _check_text(section, "repository", "path", path)
    _check_text(section, "repository", "using", path)
    return section, repo_type


# Any: a TOML document's values are whatever the file holds, as tomllib types them.
def _name(document: Mapping[str, Any], path: Path) -> str | None:
    """Return the document's ``[taxomesh] name``, or ``None`` when it declares none.

    Raises:
        TaxomeshConfigError: If the name is not a string, or ``[taxomesh]`` is not a table.
    """
    taxomesh = _table(document, "taxomesh", path)
    _check_text(taxomesh, "taxomesh", "name", path)
    name: str | None = taxomesh.get("name")
    return name


def resolve_repository(config_path: Path | str | None) -> tuple[TaxomeshRepositoryBase, str | None]:
    """Build the repository that the config file names, and return it with the name that the file declares.

    Args:
        config_path: The config file to read, which must exist. When it is ``None``, the function
            reads ``taxomesh.toml`` in the working directory, which need not exist.

    Returns:
        The repository, and the file's ``[taxomesh] name``, or ``None`` when it declares none.
        With no ``config_path`` and no file, or without a ``[repository]`` section, the repository
        is a YAML file at its default path.

    Raises:
        TaxomeshConfigError: If ``config_path`` names a file that does not exist. Also if the file
            cannot be read or parsed, or names a repository type that taxomesh does not support.
        TaxomeshRepositoryError: If the build of the repository fails.
    """
    path, document = _document(config_path)
    section, repo_type = _repository_section(document, path)
    return _BUILDERS[repo_type](section), _name(document, path)


def effective_config(config_path: Path | str | None) -> tuple[str, str, str | None]:
    """Return what the config file resolves to: the repository type, its path or alias, and the name.

    The function builds nothing, and does not read or write storage. A file backend given no path
    reports the default path of its adapter. A Django backend given no alias reports the default
    alias.

    Args:
        config_path: The config file to read, which must exist. When it is ``None``, the function
            reads ``taxomesh.toml`` in the working directory, which need not exist.

    Returns:
        ``(repository type, path or alias, name)``, as the file states them or as they default. The
        name is the file's ``[taxomesh] name``, or ``None`` when it declares none.

    Raises:
        TaxomeshConfigError: If ``config_path`` names a file that does not exist. Also if the file
            cannot be read or parsed, names a repository type that taxomesh does not support, or
            holds a name that is not text.
    """
    path, document = _document(config_path)
    section, repo_type = _repository_section(document, path)
    name = _name(document, path)
    if repo_type == DJANGO_REPO_TYPE:
        return repo_type, str(section.get("using", DEFAULT_DJANGO_USING)), name
    if "path" in section:
        return repo_type, str(section["path"]), name
    return repo_type, str(DEFAULT_JSON_PATH if repo_type == JSON_REPO_TYPE else DEFAULT_YAML_PATH), name
