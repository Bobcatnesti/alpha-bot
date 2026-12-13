import pytest

from alpha_bot import state as st
from alpha_bot.db import init_db
from alpha_bot.repo import Repository, iso_after


@pytest.fixture()
async def repo(tmp_path):
    db_path = tmp_path / "test.db"
    await init_db(db_path)
    return Repository(db_path)


async def test_create_and_get_active(repo):
    v = await repo.create_verification(111, 222)
    assert v.state == st.AWAITING_SAI
    assert v.id.startswith("VFY-")
    again = await repo.get_or_create_active(111, 222)
    assert again.id == v.id
    other = await repo.get_or_create_active(333, 222)
    assert other.id != v.id


def test_state_transitions():
    assert st.can_transition(st.AWAITING_SAI, st.OCR_PROCESSING)
    assert st.can_transition(st.OCR_PROCESSING, st.AWAITING_REVIEW)
    assert st.can_transition(st.AWAITING_REVIEW, st.APPROVED_AWAITING_CODE_TASK)
    assert st.can_transition(st.AWAITING_CODE_REPLY, st.VERIFIED)
    assert not st.can_transition(st.VERIFIED, st.AWAITING_SAI)
    assert not st.can_transition(st.AWAITING_SAI, st.VERIFIED)


async def test_conditional_transition_is_atomic(repo):
    v = await repo.create_verification(111, 222)
    assert await repo.transition(v.id, st.AWAITING_SAI, st.OCR_PROCESSING)
    # Second identical transition must fail (state already moved).
    assert not await repo.transition(v.id, st.AWAITING_SAI, st.OCR_PROCESSING)
    current = await repo.get_verification(v.id)
    assert current is not None and current.state == st.OCR_PROCESSING


async def test_update_and_audit(repo):
    v = await repo.create_verification(111, 222)
    await repo.update(v.id, student_name="DELA CRUZ, JUAN", code_plaintext="123456")
    await repo.add_audit(v.id, "admin", "approved", {"by": 42})
    fetched = await repo.get_verification(v.id)
    assert fetched is not None and fetched.student_name.startswith("DELA CRUZ")
    audit = await repo.list_audit(v.id)
    assert len(audit) == 1 and audit[0]["action"] == "approved"


async def test_cleanup_due(repo):
    v = await repo.create_verification(111, 222)
    await repo.update(v.id, image_path="data/uploads/x.jpg", image_delete_at=iso_after(seconds=-1))
    due = await repo.due_for_cleanup()
    assert [d.id for d in due] == [v.id]


async def test_lease_acquire_heartbeat_release(repo):
    token = await repo.try_acquire_lease("node-a", ttl_seconds=60)
    assert token is not None and token >= 1
    # Another holder cannot steal a live lease.
    assert await repo.try_acquire_lease("node-b", ttl_seconds=60) is None
    assert await repo.heartbeat_lease("node-a", token, ttl_seconds=60)
    assert not await repo.heartbeat_lease("node-b", token, ttl_seconds=60)
    await repo.release_lease("node-a", token)
    token_b = await repo.try_acquire_lease("node-b", ttl_seconds=60)
    assert token_b is not None and token_b > token
