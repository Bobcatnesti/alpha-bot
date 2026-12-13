"""Leader election over the shared DB lease (Phase 2 multi-node).

Model: active–passive. Only the lease holder's bot child connects to Discord.
Standby nodes run leader_watchdog only (no gateway). Killing the leader →
heartbeat expires (~35s) → a standby acquires the lease (fencing token bumps)
and spawns its bot, resuming from shared state.

True multi-machine use requires a *shared* DB (Postgres on the LAN) and shared
upload storage. The SQLite repo here works multi-process on one host and is the
dev/single-node default; see PLAN.md §12.
"""

from __future__ import annotations

import asyncio
import logging
import socket

from .config import Config
from .repo import Repository

log = logging.getLogger(__name__)


def default_node_id(cfg: Config) -> str:
    if cfg.node_id:
        return cfg.node_id
    return socket.gethostname() or "unknown-node"


class LeaseManager:
    def __init__(self, repo: Repository, node_id: str, ttl_seconds: int = 35):
        self.repo = repo
        self.node_id = node_id
        self.ttl = ttl_seconds
        self.token: int | None = None

    async def acquire(self) -> int | None:
        self.token = await self.repo.try_acquire_lease(self.node_id, self.ttl)
        return self.token

    async def heartbeat(self) -> bool:
        if self.token is None:
            return False
        return await self.repo.heartbeat_lease(self.node_id, self.token, self.ttl)

    async def release(self) -> None:
        if self.token is not None:
            await self.repo.release_lease(self.node_id, self.token)
            self.token = None

    async def current_holder(self) -> tuple[str, str, int]:
        return await self.repo.lease_holder()


async def heartbeat_loop(manager: LeaseManager, stop: asyncio.Event, interval: float = 10.0) -> bool:
    """Heartbeat until told to stop or the lease is lost. Returns True if lost."""
    while not stop.is_set():
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return False
        if stop.is_set():
            return False
        if not await manager.heartbeat():
            log.warning("lease lost (node=%s token=%s) — exiting", manager.node_id, manager.token)
            return True
    return False
