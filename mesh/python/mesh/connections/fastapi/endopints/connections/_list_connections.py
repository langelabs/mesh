"""List live connections owned by Mesh discovery."""

from typing import Annotated

from fastapi import Depends

from .....types import Greeting
from ..._router import MeshAPIRouter, get_mesh_router


async def list_connections(
    router: Annotated[MeshAPIRouter, Depends(get_mesh_router)],
) -> list[Greeting]:
    """Return greetings for the node's currently connected outbound peers.

    :param router: Mesh router bound to the local node.
    :returns: The live peers on this node.
    """
    return router.node.list_connections()
