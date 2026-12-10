"""Mount Mesh discovery and WebSocket routes on an existing FastAPI app."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ._discovery_models import DiscoveryConfig as DiscoveryConfig

if TYPE_CHECKING:
    from ...router import MeshRouter
    from ._router import MeshAPIRouter


def create_mesh_router(
    node: MeshRouter,
    *,
    discovery: DiscoveryConfig | None = None,
    authorize_discovery: Callable[..., object] | None = None,
) -> MeshAPIRouter:
    """Create a FastAPI router bound to a configured Mesh node.

    :param node: Mesh node that supplies the greeting and handles messages.
    :param discovery: Configure discovery targets and resource limits.
    :param authorize_discovery: Optional FastAPI dependency authorizing management
        routes. Defaults to same-origin access from a loopback client and host.
    :returns: The router to pass to ``FastAPI.include_router``.
    """
    from fastapi import Depends, status

    from ._authorization import require_local_discovery
    from ._router import MeshAPIRouter
    from .endopints._websocket import mesh_websocket
    from .endopints._well_known import mesh_greeting
    from .endopints.connections._discover import discover_connections
    from .endopints.connections._get_discovery_run import get_discovery_run
    from .endopints.connections._list_connections import list_connections

    router = MeshAPIRouter(node, discovery)
    router.add_api_route("/.well-known/mesh", mesh_greeting, methods=["GET"])
    router.add_api_websocket_route("/mesh", mesh_websocket, name="mesh")
    control = [Depends(authorize_discovery or require_local_discovery)]
    router.add_api_route(
        "/mesh/connections", discover_connections, methods=["POST"],
        status_code=status.HTTP_202_ACCEPTED, dependencies=control,
    )
    router.add_api_route(
        "/mesh/connections", list_connections, methods=["GET"], dependencies=control,
    )
    router.add_api_route(
        "/mesh/discovery-runs/{run_id}", get_discovery_run, methods=["GET"],
        name="mesh_discovery_run", dependencies=control,
    )
    return router
