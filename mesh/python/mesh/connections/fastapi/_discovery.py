"""Own discovery runs and verified outbound sessions for a mounted node."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from itertools import chain
from uuid import uuid4

import httpx2
from fastapi import FastAPI

from ...router import MeshRouter
from ...types import NodeId
from .._lan import lan_addresses
from .._web_socket import WebSocketConnection
from ._discovery_models import DiscoveryConfig, DiscoveryRun
from ._peer_discovery import probe_peer

_LOG = logging.getLogger(__name__)


class DiscoveryService:
    """Run at most one discovery job and retain its verified sessions."""

    def __init__(self, node: MeshRouter, config: DiscoveryConfig) -> None:
        """Bind the service to its Mesh node and immutable configuration.

        :param node: Mesh router receiving the verified live connections.
        :param config: Network scope and resource limits for discovery.
        """
        self.node = node
        self.config = config
        self.run: DiscoveryRun | None = None
        self._job: asyncio.Task[None] | None = None
        self._sessions: dict[WebSocketConnection, asyncio.Task[None]] = {}

    def start(self) -> DiscoveryRun:
        """Queue discovery or return the run already in progress."""
        if self._job is not None and not self._job.done():
            assert self.run is not None
            return self.run
        self.run = DiscoveryRun(id=uuid4())
        self._job = asyncio.create_task(self._discover(self.run))
        return self.run

    @asynccontextmanager
    async def lifespan(self, app: FastAPI) -> AsyncIterator[None]:
        """Cancel scans and close discovered sockets when the app shuts down.

        :param app: Host app whose lifespan owns this service.
        :yields: Control to the running application.
        """
        try:
            yield
        finally:
            if self._job is not None:
                self._job.cancel()
                await asyncio.gather(self._job, return_exceptions=True)
            sessions = tuple(self._sessions.items())
            await asyncio.gather(
                *(connection.disconnect() for connection, _ in sessions), return_exceptions=True
            )
            await asyncio.gather(*(task for _, task in sessions), return_exceptions=True)
            self.run = None

    async def _discover(self, run: DiscoveryRun) -> None:
        """Try configured peers, then bounded local HTTP discovery targets.

        :param run: Status record updated by this job.
        """
        config = self.config
        try:
            async with asyncio.timeout(config.run_timeout), httpx2.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=config.probe_timeout,
            ) as client:
                ports = tuple(dict.fromkeys(config.ports))
                lan = (
                    f"http://{address}:{port}"
                    for address in lan_addresses(config.network, minimum_prefix=24)
                    for port in ports
                ) if config.scan_lan else ()
                targets: dict[str, None] = {}
                for target in chain(config.seeds, lan):
                    targets[target] = None
                    if len(targets) > config.max_candidates:
                        del targets[target]
                        run.candidate_limit_reached = True
                        break
                pending = iter(targets)

                async def worker() -> None:
                    """Probe successive targets and transfer live sockets to the node."""
                    for target in pending:
                        if len(self._sessions) >= config.max_connections:
                            return
                        connection = await probe_peer(
                            target, self.node, client, timeout=config.probe_timeout
                        )
                        if connection is None:
                            continue
                        peer = connection.peer_greeting
                        if (
                            peer is None
                            or len(self._sessions) >= config.max_connections
                            or (
                                config.allowed_node_ids is not None
                                and peer.node_id not in config.allowed_node_ids
                            )
                            or not self.node.register_connection(peer, connection)
                        ):
                            await connection.disconnect()
                            continue
                        self._sessions[connection] = asyncio.create_task(
                            self._watch_peer(peer.node_id, connection)
                        )
                        run.connected += 1

                async with asyncio.TaskGroup() as group:
                    for _ in range(min(config.concurrency, len(targets))):
                        group.create_task(worker())
        except TimeoutError:
            run.status = "timed_out"
        except asyncio.CancelledError:
            run.status = "failed"
            raise
        except Exception as error:
            _LOG.warning("Mesh discovery failed (%s)", type(error).__name__)
            run.status = "failed"
        else:
            run.status = "completed"

    async def _watch_peer(self, node_id: NodeId, connection: WebSocketConnection) -> None:
        """Remove a peer from the node and release its socket on disconnect.

        :param node_id: Identity verified on the socket.
        :param connection: Transport to monitor and close.
        """
        try:
            await connection.wait_closed()
        finally:
            self.node.unregister_connection(node_id, connection)
            try:
                await connection.disconnect()
            finally:
                self._sessions.pop(connection, None)
