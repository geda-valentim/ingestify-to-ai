"""Pages whose files are removed while they wait for an upload slot: not the engine's failure"""

import contextlib
import shutil

from tests.test_remote_docling import (  # noqa: F401
    LOCAL,
    MODAL,
    TOKEN_ID,
    add_document,
    add_modal,
    add_page_item,
    feature_state,
    route,
    run,
    world,
)
from workers.engines import remote


def test_pages_removed_while_they_wait_for_a_slot_do_not_count_against_the_engine(world, monkeypatch):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    for _ in range(3):
        job_id, numbers = add_document(world, pages=1)
        item = add_page_item(world, job_id, numbers[1], 1)
        assert (item, "modal_1", 1) in world.tick().placed  # the page before goes on to the local step

        @contextlib.contextmanager
        def slot():
            shutil.rmtree(world.tmp / job_id)
            yield

        monkeypatch.setattr(remote, "_upload_slot", slot)
        usage_id = world.item(item).usage_id
        assert run(world, usage_id) == "failed:TRANSIENT"
        assert not world.usage(usage_id).counts_toward_attempts

    state = feature_state(world)
    assert state is None or (state.consecutive_failures == 0 and state.unhealthy_until is None)
    assert world.fake.account(TOKEN_ID).spawned == []
