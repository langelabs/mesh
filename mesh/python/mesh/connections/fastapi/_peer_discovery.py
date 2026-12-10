"""Verify HTTP Mesh advertisements against a WebSocket hello."""

import asyncio
from urllib.parse import urlsplit, urlunsplit

import httpx2
from websockets.exceptions import WebSocketException

from ...router import MeshRouter
from ...types import Greeting
from .._web_socket import WebSocketConnection

_MAX_GREETING_BYTES = 16 * 1024


async def probe_peer(
    target: str, node: MeshRouter, client: httpx2.AsyncClient, *, timeout: float
) -> WebSocketConnection | None:
    """Open and verify a peer at a configured origin or WebSocket URL.

    :param target: The origin or explicit WebSocket URL to contact.
    :param node: Local node supplying the greeting and known live sessions.
    :param client: Discovery HTTP client with proxies and redirects disabled.
    :param timeout: Time budget for the complete probe.
    :returns: The verified connection, if the caller should adopt it.
    """
    local = node.get_greeting()
    url = urlsplit(target)
    advertised: Greeting | None = None
    connection: WebSocketConnection | None = None
    adopted = False
    try:
        async with asyncio.timeout(timeout):
            if url.scheme in {"http", "https"}:
                greeting_url = urlunsplit((url.scheme, url.netloc, "/.well-known/mesh", "", ""))
                async with client.stream(
                    "GET", greeting_url, headers={"Accept-Encoding": "identity"}
                ) as response:
                    if (
                        response.status_code != 200
                        or response.headers.get("content-encoding", "identity") != "identity"
                    ):
                        return None
                    body = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(body) + len(chunk) > _MAX_GREETING_BYTES:
                            return None
                        body.extend(chunk)
                advertised = Greeting.model_validate_json(body, strict=True)
                if (
                    not advertised.node_id.strip()
                    or advertised.node_id == local.node_id
                    or advertised.version != local.version
                    or node.get_connection(advertised.node_id) is not None
                ):
                    return None
                scheme = "wss" if url.scheme == "https" else "ws"
                target = urlunsplit((scheme, url.netloc, "/mesh", "", ""))

            connection = WebSocketConnection(target)
            peer = await connection.connect_peer(local, timeout=timeout)
            if (
                peer.version != local.version
                or (advertised is not None and peer.node_id != advertised.node_id)
            ):
                return None
            adopted = True
            return connection
    except (OSError, ValueError, httpx2.HTTPError, WebSocketException):
        return None
    finally:
        if connection is not None and not adopted:
            await connection.disconnect()
