"""Configuration and status models for FastAPI Mesh discovery."""

from ipaddress import IPv4Network
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator

from ..__base import MESH_BASE_PORT


class DiscoveryConfig(BaseModel):
    """Configure discovery targets and limits on the server."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    seeds: tuple[str, ...] = ()
    allowed_node_ids: frozenset[str] | None = None
    scan_lan: bool = True
    network: IPv4Network | None = None
    ports: tuple[Annotated[int, Field(ge=1, le=65535)], ...] = (MESH_BASE_PORT, 8080)
    max_candidates: int = Field(default=512, gt=0, le=4096)
    max_connections: int = Field(default=64, gt=0, le=512)
    concurrency: int = Field(default=32, gt=0, le=64)
    probe_timeout: FiniteFloat = Field(default=1, gt=0, le=30)
    run_timeout: FiniteFloat = Field(default=20, gt=0, le=300)

    @field_validator("seeds")
    @classmethod
    def _validate_seeds(cls, seeds: tuple[str, ...]) -> tuple[str, ...]:
        """Require complete origins or WebSocket endpoints supplied by the host.

        :param seeds: Configured HTTP origins and WebSocket endpoints.
        :returns: The validated URLs in their configured order.
        """
        for seed in seeds:
            url = urlsplit(seed)
            if (
                url.scheme not in {"http", "https", "ws", "wss"}
                or not url.hostname
                or url.port == 0
                or url.username is not None
                or url.fragment
                or any(c.isspace() for c in seed)
                or (url.scheme in {"http", "https"} and (url.path not in {"", "/"} or url.query))
            ):
                raise ValueError("Use HTTP origins or WebSocket URLs without credentials")
        return seeds


class DiscoveryRun(BaseModel):
    """Describe the latest discovery run and how many peers it connected."""

    id: UUID
    status: Literal["running", "completed", "timed_out", "failed"] = "running"
    connected: int = 0
    candidate_limit_reached: bool = False
