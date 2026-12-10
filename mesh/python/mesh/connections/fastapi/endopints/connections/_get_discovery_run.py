"""Read the status of the latest discovery run."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status

from ..._discovery_models import DiscoveryRun
from ..._router import MeshAPIRouter, get_mesh_router


async def get_discovery_run(
    run_id: UUID,
    router: Annotated[MeshAPIRouter, Depends(get_mesh_router)],
) -> DiscoveryRun:
    """Return the requested run as long as it remains the latest run.

    :param run_id: Identifier supplied by the discovery start endpoint.
    :param router: Mesh router bound to the local node.
    :returns: The matching discovery run.
    :raises HTTPException: If the run is unknown or has been superseded.
    """
    run = router.discovery.run
    if run is None or run.id != run_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mesh discovery run not found")
    return run
