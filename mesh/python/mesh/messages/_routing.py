"""Shared hop and routing-error rules for Mesh request/reply transport."""

from enum import IntEnum

from ..types import NodeId
from .__base import MeshMsgMeta

MAX_HOPS = 16


class RoutingError(IntEnum):
    """Error codes reserved for relays reporting a failed route."""

    UNREACHABLE = 502
    TIMEOUT = 504
    INVALID_PATH = 508


ROUTING_ERROR_CODES = frozenset(RoutingError)


def message_path(meta: MeshMsgMeta) -> tuple[NodeId, ...] | None:
    """Normalize an empty path and reject invalid or cyclic paths.

    :param meta: Message metadata containing the origin and traversed hops.
    :returns: The path beginning at the origin, or None if it is invalid.
    """
    if len(meta.hops) > MAX_HOPS:
        return None
    path = tuple(meta.hops) or (meta.node_from,)
    if (
        path[0] != meta.node_from
        or any(not hop.strip() for hop in path)
        or len(set(path)) != len(path)
    ):
        return None
    return path
