"""SQLite schema + initialization/migration helpers."""

from __future__ import annotations

import aiosqlite

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verifications (
    id TEXT PRIMARY KEY,
    discord_user_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL,
    student_name TEXT NOT NULL DEFAULT '',
    student_number TEXT NOT NULL DEFAULT '',
    school_email TEXT NOT NULL DEFAULT '',
    program TEXT NOT NULL DEFAULT '',
    school_year_term TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    ocr_confidence TEXT NOT NULL DEFAULT '{}',
    image_route TEXT NOT NULL DEFAULT '',
    image_path TEXT NOT NULL DEFAULT '',
    image_delete_at TEXT NOT NULL DEFAULT '',
    image_deleted_at TEXT NOT NULL DEFAULT '',
    thread_id INTEGER NOT NULL DEFAULT 0,
    review_channel_id INTEGER NOT NULL DEFAULT 0,
    review_message_id INTEGER NOT NULL DEFAULT 0,
    rejection_reason TEXT NOT NULL DEFAULT '',
    reviewed_by INTEGER NOT NULL DEFAULT 0,
    reviewed_at TEXT NOT NULL DEFAULT '',
    edited_by_admin INTEGER NOT NULL DEFAULT 0,
    upload_attempts INTEGER NOT NULL DEFAULT 0,
    retake_attempts INTEGER NOT NULL DEFAULT 0,
    code_attempts INTEGER NOT NULL DEFAULT 0,
    code_hash TEXT NOT NULL DEFAULT '',
    code_plaintext TEXT NOT NULL DEFAULT '',
    code_created_at TEXT NOT NULL DEFAULT '',
    code_expires_at TEXT NOT NULL DEFAULT '',
    code_executor TEXT NOT NULL DEFAULT '',
    code_target TEXT NOT NULL DEFAULT 'teams',
    code_task_channel_id INTEGER NOT NULL DEFAULT 0,
    code_task_message_id INTEGER NOT NULL DEFAULT 0,
    forum_thread_id INTEGER NOT NULL DEFAULT 0,
    code_sent_at TEXT NOT NULL DEFAULT '',
    verified_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_verifications_user
    ON verifications (discord_user_id, guild_id, state);
CREATE INDEX IF NOT EXISTS idx_verifications_cleanup
    ON verifications (image_delete_at, state);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    verification_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_verification ON audit_log (verification_id, id);

CREATE TABLE IF NOT EXISTS lease (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    holder TEXT NOT NULL DEFAULT '',
    heartbeat_at TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL DEFAULT '',
    fencing_token INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO lease (id) VALUES (1);
"""


async def init_db(db_path: str) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA foreign_keys=ON")
        await db.executescript(SCHEMA)
        # Migration for DBs created before forum tracking existed.
        columns = [row[1] for row in await (await db.execute("PRAGMA table_info(verifications)")).fetchall()]
        if "forum_thread_id" not in columns:
            await db.execute("ALTER TABLE verifications ADD COLUMN forum_thread_id INTEGER NOT NULL DEFAULT 0")
        await db.execute(
            "INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )
        await db.commit()
