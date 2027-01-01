"""The service looks for each required member of the port by its name, and names the ones that are missing."""

from typing import Any, Final, get_protocol_members

import pytest

from taxomesh.application.required_members import missing_members
from taxomesh.application.service import TaxomeshService
from taxomesh.exceptions import TaxomeshError
from taxomesh.ports.repository import TaxomeshRepositoryBase
from tests.service.conftest import InMemoryRepository

REQUIRED: Final = sorted(get_protocol_members(TaxomeshRepositoryBase))


def _without(*members: str) -> type:
    """Return a class named ``Lacking`` with the members of ``InMemoryRepository`` but the named ones."""
    return type(
        "Lacking", (), {name: value for name, value in vars(InMemoryRepository).items() if name not in members}
    )


class ForwardingRepository:
    """Give every member of the port through ``__getattr__``, with no ``register``."""

    def __init__(self) -> None:
        self._wrapped = InMemoryRepository()

    # Any: the proxy forwards whatever attribute the wrapped repository has.
    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)


class TestAMissingMemberIsNamed:
    def test_the_in_memory_repository_defines_every_member_itself(self) -> None:
        """The classes below are built from its own attributes, so each must be there."""
        assert set(REQUIRED) <= set(vars(InMemoryRepository))

    @pytest.mark.parametrize("member", REQUIRED)
    def test_a_class_without_one_member_is_refused_by_the_name_of_that_member(self, member: str) -> None:
        lacking = _without(member)()

        with pytest.raises(TypeError) as caught:
            TaxomeshService(repository=lacking)

        assert str(caught.value) == f"repository must implement TaxomeshRepositoryBase: Lacking lacks {member}"
        assert not isinstance(caught.value, TaxomeshError)

    def test_several_missing_members_are_named_in_alphabetical_order(self) -> None:
        lacking = _without("save_tag", "atomic", "in_transaction", "find_item_by_id")()

        with pytest.raises(TypeError) as caught:
            TaxomeshService(repository=lacking)

        missing = "atomic, find_item_by_id, in_transaction, save_tag"
        assert str(caught.value) == f"repository must implement TaxomeshRepositoryBase: Lacking lacks {missing}"

    def test_a_method_member_that_is_not_callable_is_missing(self) -> None:
        lacking = _without()
        lacking.save_tag = None  # type: ignore[attr-defined]

        with pytest.raises(TypeError, match=r": Lacking lacks save_tag$"):
            TaxomeshService(repository=lacking())

    def test_a_registered_class_that_lacks_a_member_is_refused(self) -> None:
        """``register`` makes ``isinstance`` true, and the service does not ask ``isinstance``."""
        lacking = _without("list_tags")
        TaxomeshRepositoryBase.register(lacking)
        assert isinstance(lacking(), TaxomeshRepositoryBase)

        with pytest.raises(TypeError, match=r": Lacking lacks list_tags$"):
            TaxomeshService(repository=lacking())

    def test_the_service_checks_the_repository_before_the_lifetime(self) -> None:
        with pytest.raises(TypeError, match=r": Lacking lacks list_tags$"):
            TaxomeshService(repository=_without("list_tags")(), cache_ttl=-1)

    def test_a_refused_repository_is_not_read(self) -> None:
        """Every member of the class raises when it is called, and the refusal calls none."""

        def fail(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("the refusal read the repository")

        members = dict.fromkeys(REQUIRED, fail)
        del members["list_tags"]
        lacking = type("Lacking", (), members)

        with pytest.raises(TypeError, match=r": Lacking lacks list_tags$"):
            TaxomeshService(repository=lacking())


class TestThePortHasNoDuplicate:
    def test_the_port_has_40_members(self) -> None:
        assert len(REQUIRED) == 40
        assert not {"config_summary", "list_item_relation_links_batch", "add_item_tag_link"} & set(REQUIRED)
        assert {"describe", "list_item_relation_links", "save_item_tag_link"} <= set(REQUIRED)

    def test_every_write_of_a_link_is_a_save_that_takes_the_link(self) -> None:
        writes = {name for name in REQUIRED if name.endswith("_link") and not name.startswith("delete_")}
        assert writes == {
            "save_category_parent_link",
            "save_item_category_link",
            "save_item_relation_link",
            "save_item_tag_link",
        }

    def test_a_backend_of_the_1_x_port_is_told_what_it_lacks(self) -> None:
        """Such a backend has ``add_item_tag_link``, a relation listing of each kind, and lookups by ``find_item``."""
        members = dict(vars(InMemoryRepository))
        members["add_item_tag_link"] = members.pop("save_item_tag_link")
        members["list_item_relation_links_batch"] = members["list_item_relation_links"]
        members["config_summary"] = "in memory"
        for entity in ("category", "item", "tag"):
            members[f"find_{entity}"] = members.pop(f"find_{entity}_by_id")
        for name in ("save_item_parent_link", "delete_item_parent_link", "list_item_parent_links"):
            members[name] = members.pop(name.replace("_parent_", "_category_"))
        old = type("OldRepository", (), members)

        with pytest.raises(TypeError) as caught:
            TaxomeshService(repository=old())

        missing = (
            "delete_item_category_link, find_category_by_id, find_item_by_id, find_tag_by_id, "
            "list_item_category_links, save_item_category_link, save_item_tag_link"
        )
        assert str(caught.value) == f"repository must implement TaxomeshRepositoryBase: OldRepository lacks {missing}"


class TestALookupNamesItsKey:
    """A lookup of the port says ``_by_<key>``, with the unique key that it addresses rows by."""

    def test_the_lookups_by_identifier_say_by_id(self) -> None:
        assert {"find_category_by_id", "find_item_by_id", "find_tag_by_id"} <= set(REQUIRED)
        assert not {"find_category", "find_item", "find_tag"} & set(REQUIRED)

    @pytest.mark.parametrize("prefix", ["find_", "map_"])
    def test_every_lookup_of_the_port_names_its_key(self, prefix: str) -> None:
        lookups = [name for name in REQUIRED if name.startswith(prefix)]

        assert lookups
        assert [name for name in lookups if "_by_" not in name] == []


class TestTheMembersAreFoundByName:
    def test_the_service_looks_for_exactly_the_members_of_the_protocol(self) -> None:
        assert missing_members(object()) == tuple(REQUIRED)
        assert len(REQUIRED) == len(set(REQUIRED))

    def test_a_repository_with_every_member_lacks_none(self) -> None:
        assert missing_members(InMemoryRepository()) == ()

    def test_a_class_that_forwards_the_port_needs_no_register(self) -> None:
        repository = ForwardingRepository()
        assert not isinstance(repository, TaxomeshRepositoryBase)

        svc = TaxomeshService(repository=repository)
        music = svc.categories.create("Music")
        svc.items.add_to_category(svc.items.create("Kind of Blue"), music)

        assert [item.name for item in svc.items.list(category=music)] == ["Kind of Blue"]
        assert svc.repository is repository

    def test_the_check_reads_no_property_that_the_class_defines(self) -> None:
        reads: list[str] = []

        class Recording(InMemoryRepository):
            @property
            def in_transaction(self) -> bool:
                reads.append("in_transaction")
                return False

        assert missing_members(Recording()) == ()
        assert reads == []

    def test_a_property_member_may_be_a_plain_attribute(self) -> None:
        lacking = _without("in_transaction")()
        lacking.in_transaction = False

        assert missing_members(lacking) == ()

    def test_the_port_is_still_runtime_checkable(self) -> None:
        """A caller's own ``isinstance`` answers as before, for a class that defines the members."""
        assert isinstance(InMemoryRepository(), TaxomeshRepositoryBase)
        assert not isinstance(_without("list_tags")(), TaxomeshRepositoryBase)
