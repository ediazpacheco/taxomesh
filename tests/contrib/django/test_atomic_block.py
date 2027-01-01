"""``svc.atomic()`` on a Django database that two threads share.

The database commits when the outermost block ends, and the service then forgets what it cached. So
a row that another thread read during the block, as it was before the block, is not served after it.
The cases run in ``_atomic_block.py``, in a process of its own, on a database of its own.
"""

import pytest

pytest.importorskip("django", reason="Django is not installed")

from tests.contrib.django._process import Printed, run_helper
from tests.service.test_atomic_block import KEYS


@pytest.fixture(scope="module")
def left(tmp_path_factory: pytest.TempPathFactory) -> Printed:
    return run_helper("tests.contrib.django._atomic_block", str(tmp_path_factory.mktemp("atomic_block")))


def test_a_row_that_another_thread_cached_during_the_block_is_not_served_after_it(left: Printed) -> None:
    assert left["cached during the block"] == {
        "B during the block": "before",
        "B found during the block": ["before"],
        "A after the block": "after",
        "A found after the block": ["after"],
    }


def test_two_threads_that_each_change_some_metadata_keys_lose_none(left: Printed) -> None:
    assert left["recipe"] == {"failures": [], "keys": 2 * KEYS}
