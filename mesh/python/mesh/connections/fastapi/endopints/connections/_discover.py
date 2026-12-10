"""Start a Mesh peer discovery run."""

from typing import Annotated

from fastapi import Depends, Request, Response

from ..._discovery_models import DiscoveryRun
from ..._router import MeshAPIRouter, get_mesh_router


async def discover_connections(
    request: Request,
    response: Response,
    router: Annotated[MeshAPIRouter, Depends(get_mesh_router)],
) -> DiscoveryRun:
    """Queue discovery and return the URL for its status.

    :param request: Incoming discovery request.
    :param response: Response whose Location points to the status resource.
    :param router: Mesh router bound to the local node.
    :returns: The queued or already-running discovery run.
    """
    run = router.discovery.start()
    response.headers["Location"] = str(request.url_for("mesh_discovery_run", run_id=run.id))
    return run
