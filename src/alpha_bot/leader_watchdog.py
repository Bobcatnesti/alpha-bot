"""Multi-node supervisor: `uv run alpha-bot-leader` on every node.

Standby loop (no Discord gateway):
- polls the DB lease; when this node is leader, spawns the bot child
  (`python -m alpha_bot.main` with ALPHA_LEADER_CHILD=1 + fencing token env);
- heartbeats the lease while the child runs; respawns a crashed child;
- if the lease is lost, terminates the child;
- if the watchdog itself dies gracefully, it terminates the child and
  releases the lease. If killed -9, the bot child's own heartbeat keeps the
  lease (it is still serving) and it exits itself if it ever loses it.

Start this on any number of machines: exactly one bot child serves Discord at
a time; kill any node and another standby takes over within ~35–60s.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import sys

from .config import load_config
from .db import init_db
from .leader import LeaseManager, default_node_id
from .repo import Repository

log = logging.getLogger("alpha_bot.leader")


class LeaderWatchdog:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.repo = Repository(self.cfg.db_path)
        self.node_id = default_node_id(self.cfg)
        self.manager = LeaseManager(self.repo, self.node_id)
        self.child: subprocess.Popen | None = None
        self.stop = asyncio.Event()

    def _spawn(self) -> None:
        env = dict(os.environ)
        env["ALPHA_LEADER_CHILD"] = "1"
        env["ALPHA_NODE_ID"] = self.node_id
        env["ALPHA_LEASE_TOKEN"] = str(self.manager.token)
        env["NODE_MODE"] = "auto"
        log.info("spawning bot child (node=%s token=%s)", self.node_id, self.manager.token)
        self.child = subprocess.Popen(
            [sys.executable, "-m", "alpha_bot.main"], env=env
        )

    def _terminate_child(self) -> None:
        if self.child is not None and self.child.poll() is None:
            log.info("terminating bot child pid=%s", self.child.pid)
            self.child.terminate()
            try:
                self.child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.child.kill()
        self.child = None

    async def run(self) -> None:
        self.cfg.ensure_dirs()
        await init_db(self.cfg.db_path)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:  # Windows: no add_signal_handler
                signal.signal(sig, lambda *_: self.stop.set())

        log.info("leader watchdog started node=%s mode standby-poll", self.node_id)
        last_heartbeat = 0.0
        import time

        while not self.stop.is_set():
            token = await self.manager.acquire() if self.manager.token is None else self.manager.token
            # Re-acquire path: manager.acquire() above only runs when tokenless.
            if self.manager.token is not None:
                token = self.manager.token
            if token is None:
                self._terminate_child()
                holder, _exp, _tok = await self.manager.current_holder()
                log.debug("standby; leader=%s", holder or "-")
                await self._sleep(5)
                continue

            # We hold the lease.
            now = time.monotonic()
            if now - last_heartbeat >= 10:
                if not await self.manager.heartbeat():
                    log.warning("lease lost; terminating child")
                    self.manager.token = None
                    self._terminate_child()
                    await self._sleep(2)
                    continue
                last_heartbeat = now

            if self.child is None or self.child.poll() is not None:
                if self.child is not None:
                    log.warning("bot child exited rc=%s; respawning", self.child.returncode)
                self._spawn()
            await self._sleep(2)

        log.info("watchdog stopping; terminating child and releasing lease")
        self._terminate_child()
        await self.manager.release()

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(LeaderWatchdog().run())


if __name__ == "__main__":
    run()
