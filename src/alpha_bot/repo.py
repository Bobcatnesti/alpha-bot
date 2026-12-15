"""Repository: all SQLite access for verifications, audit, and the leader lease."""

from __future__ import annotations

import json
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from contextlib import asynccontextmanager
from typing import AsyncIterator

import aiosqlite

from . import state as st

UTC = timezone.utc


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def iso_after(**kwargs: Any) -> str:
    return (datetime.now(UTC) + timedelta(**kwargs)).isoformat()


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@dataclass
class Verification:
    id: str
    discord_user_id: int
    guild_id: int
    state: str
    student_name: str = ""
    student_number: str = ""
    school_email: str = ""
    program: str = ""
    school_year_term: str = ""
    branch: str = ""
    ocr_confidence: dict[str, float] | None = None
    image_route: str = ""
    image_path: str = ""
    image_delete_at: str = ""
    image_deleted_at: str = ""
    thread_id: int = 0
    review_channel_id: int = 0
    review_message_id: int = 0
    rejection_reason: str = ""
    reviewed_by: int = 0
    reviewed_at: str = ""
    edited_by_admin: bool = False
    upload_attempts: int = 0
    retake_attempts: int = 0
    code_attempts: int = 0
    code_hash: str = ""
    code_plaintext: str = ""
    code_created_at: str = ""
    code_expires_at: str = ""
    code_executor: str = ""
    code_target: str = "teams"
    code_task_channel_id: int = 0
    code_task_message_id: int = 0
    forum_thread_id: int = 0
    code_sent_at: str = ""
    verified_at: str = ""
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> Verification:
        data = dict(row)
        conf = data.pop("ocr_confidence", "{}") or "{}"
        try:
            confidence = json.loads(conf)
        except (TypeError, ValueError):
            confidence = {}
        data["ocr_confidence"] = confidence
        data["edited_by_admin"] = bool(data.get("edited_by_admin"))
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


UPDATABLE = {
    "state", "student_name", "student_number", "school_email", "program",
    "school_year_term", "branch", "ocr_confidence", "image_route", "image_path",
    "image_delete_at", "image_deleted_at", "thread_id", "review_channel_id",
    "review_message_id", "rejection_reason", "reviewed_by", "reviewed_at",
    "edited_by_admin", "upload_attempts", "retake_attempts", "code_attempts",
    "code_hash", "code_plaintext", "code_created_at", "code_expires_at",
    "code_executor", "code_target", "code_task_channel_id", "code_task_message_id",
    "forum_thread_id", "code_sent_at", "verified_at",
}


def _public_id() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "VFY-" + "".join(secrets.choice(alphabet) for _ in range(6))


class Repository:
    def __init__(self, db_path: Path):
        self.db_path = str(db_path)

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[aiosqlite.Connection]:
        # row_factory can only be set once the connection is active.
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            yield db

    # -- verifications -----------------------------------------------------
    async def create_verification(self, discord_user_id: int, guild_id: int) -> Verification:
        async with self._db() as db:
            for _ in range(10):
                vid = _public_id()
                try:
                    await db.execute(
                        "INSERT INTO verifications (id, discord_user_id, guild_id, state, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (vid, discord_user_id, guild_id, st.AWAITING_SAI, now_iso(), now_iso()),
                    )
                    await db.commit()
                    break
                except aiosqlite.IntegrityError:
                    continue
            else:  # pragma: no cover
                raise RuntimeError("could not allocate a verification id")
        result = await self.get_verification(vid)
        assert result is not None
        return result

    async def get_verification(self, vid: str) -> Verification | None:
        async with self._db() as db:
            cursor = await db.execute("SELECT * FROM verifications WHERE id = ?", (vid,))
            row = await cursor.fetchone()
        return Verification.from_row(row) if row else None

    async def get_active_by_user(
        self, discord_user_id: int, guild_id: int = 0
    ) -> Verification | None:
        placeholders = ",".join("?" for _ in st.PENDING)
        sql = (
            f"SELECT * FROM verifications WHERE discord_user_id = ? AND state IN ({placeholders}) "
        )
        params: list[Any] = [discord_user_id, *st.PENDING]
        if guild_id:
            sql += "AND guild_id = ? "
            params.append(guild_id)
        sql += "ORDER BY created_at DESC LIMIT 1"
        async with self._db() as db:
            cursor = await db.execute(sql, params)
            row = await cursor.fetchone()
        return Verification.from_row(row) if row else None

    async def get_or_create_active(
        self, discord_user_id: int, guild_id: int
    ) -> Verification:
        active = await self.get_active_by_user(discord_user_id, guild_id)
        if active:
            return active
        # A rejected record may retry (state.py allows rejected -> awaiting_sai).
        async with self._db() as db:
            cursor = await db.execute(
                "SELECT * FROM verifications WHERE discord_user_id = ? AND guild_id = ? AND state = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (discord_user_id, guild_id, st.REJECTED),
            )
            row = await cursor.fetchone()
            if row:
                vid = row["id"]
                await db.execute(
                    "UPDATE verifications SET state = ?, rejection_reason = '', updated_at = ? WHERE id = ?",
                    (st.AWAITING_SAI, now_iso(), vid),
                )
                await db.commit()
                result = await self.get_verification(vid)
                assert result is not None
                return result
        return await self.create_verification(discord_user_id, guild_id)

    async def find_duplicates(
        self, vid: str, student_number: str, school_email: str
    ) -> list[Verification]:
        async with self._db() as db:
            cursor = await db.execute(
                "SELECT * FROM verifications WHERE id != ? AND state IN (?, ?) "
                "AND ((? != '' AND student_number = ?) OR (? != '' AND lower(school_email) = lower(?)))",
                (vid, st.AWAITING_REVIEW, st.AWAITING_CODE_REPLY,
                 student_number, student_number, school_email, school_email),
            )
            rows = await cursor.fetchall()
        return [Verification.from_row(r) for r in rows]

    async def update(self, vid: str, **fields: Any) -> None:
        fields = {k: v for k, v in fields.items() if k in UPDATABLE}
        if "ocr_confidence" in fields and isinstance(fields["ocr_confidence"], dict):
            fields["ocr_confidence"] = json.dumps(fields["ocr_confidence"])
        if "edited_by_admin" in fields:
            fields["edited_by_admin"] = 1 if fields["edited_by_admin"] else 0
        fields["updated_at"] = now_iso()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        async with self._db() as db:
            await db.execute(
                f"UPDATE verifications SET {assignments} WHERE id = ?", (*fields.values(), vid)
            )
            await db.commit()

    async def transition(
        self, vid: str, expected: str | tuple[str, ...], target: str, **fields: Any
    ) -> bool:
        """Atomic conditional transition; returns False if state didn't match."""
        expected_tuple = (expected,) if isinstance(expected, str) else expected
        fields = {k: v for k, v in fields.items() if k in UPDATABLE}
        if "ocr_confidence" in fields and isinstance(fields["ocr_confidence"], dict):
            fields["ocr_confidence"] = json.dumps(fields["ocr_confidence"])
        if "edited_by_admin" in fields:
            fields["edited_by_admin"] = 1 if fields["edited_by_admin"] else 0
        fields["state"] = target
        fields["updated_at"] = now_iso()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        placeholders = ",".join("?" for _ in expected_tuple)
        async with self._db() as db:
            cursor = await db.execute(
                f"UPDATE verifications SET {assignments} WHERE id = ? AND state IN ({placeholders})",
                (*fields.values(), vid, *expected_tuple),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def list_by_states(self, states: tuple[str, ...]) -> list[Verification]:
        placeholders = ",".join("?" for _ in states)
        async with self._db() as db:
            cursor = await db.execute(
                f"SELECT * FROM verifications WHERE state IN ({placeholders}) ORDER BY created_at",
                states,
            )
            rows = await cursor.fetchall()
        return [Verification.from_row(r) for r in rows]

    async def due_for_cleanup(self) -> list[Verification]:
        now = now_iso()
        async with self._db() as db:
            cursor = await db.execute(
                "SELECT * FROM verifications WHERE image_delete_at != '' AND image_delete_at <= ? "
                "AND image_deleted_at = '' AND image_path != ''",
                (now,),
            )
            rows = await cursor.fetchall()
        return [Verification.from_row(r) for r in rows]

    # -- audit -------------------------------------------------------------
    async def add_audit(
        self, vid: str, actor: str, action: str, details: dict[str, Any] | None = None
    ) -> None:
        async with self._db() as db:
            await db.execute(
                "INSERT INTO audit_log (verification_id, actor, action, details, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (vid, actor, action, json.dumps(details or {}), now_iso()),
            )
            await db.commit()

    async def list_audit(self, vid: str) -> list[dict[str, Any]]:
        async with self._db() as db:
            cursor = await db.execute(
                "SELECT * FROM audit_log WHERE verification_id = ? ORDER BY id", (vid,)
            )
            rows = await cursor.fetchall()
        return [dict(r) for r in rows]

    # -- leader lease (Phase 2) ---------------------------------------------
    async def try_acquire_lease(
        self, holder: str, ttl_seconds: int = 35
    ) -> int | None:
        """Returns the fencing token on success, None otherwise."""
        now = datetime.now(UTC)
        now_s, expires_s = now.isoformat(), (now + timedelta(seconds=ttl_seconds)).isoformat()
        async with self._db() as db:
            cursor = await db.execute(
                "UPDATE lease SET holder = ?, heartbeat_at = ?, expires_at = ?, "
                "fencing_token = fencing_token + 1 WHERE id = 1 AND (holder = ? OR expires_at <= ?)",
                (holder, now_s, expires_s, holder, now_s),
            )
            await db.commit()
            if cursor.rowcount == 0:
                return None
            row = await (await db.execute("SELECT fencing_token FROM lease WHERE id = 1")).fetchone()
            return int(row["fencing_token"])  # type: ignore[index]

    async def heartbeat_lease(self, holder: str, fencing_token: int, ttl_seconds: int = 35) -> bool:
        now = datetime.now(UTC)
        async with self._db() as db:
            cursor = await db.execute(
                "UPDATE lease SET heartbeat_at = ?, expires_at = ? WHERE id = 1 AND holder = ? AND fencing_token = ?",
                (now.isoformat(), (now + timedelta(seconds=ttl_seconds)).isoformat(), holder, fencing_token),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def release_lease(self, holder: str, fencing_token: int) -> None:
        async with self._db() as db:
            await db.execute(
                "UPDATE lease SET holder = '', expires_at = '' WHERE id = 1 AND holder = ? AND fencing_token = ?",
                (holder, fencing_token),
            )
            await db.commit()

    async def lease_holder(self) -> tuple[str, str, int]:
        async with self._db() as db:
            row = await (await db.execute("SELECT * FROM lease WHERE id = 1")).fetchone()
        if row is None:
            return ("", "", 0)
        return (row["holder"], row["expires_at"], int(row["fencing_token"]))
