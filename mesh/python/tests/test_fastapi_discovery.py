"""Verify FastAPI discovery against local Mesh listeners."""

import asyncio
from http import HTTPStatus

import httpx2
import pytest
from fastapi import FastAPI, HTTPException, Request as APIRequest
from websockets.asyncio.server import ServerConnection, serve
from websockets.http11 import Request, Response

from mesh.connections.fastapi import DiscoveryConfig, create_mesh_router
from mesh.messages import (
    MeshMsgCan, MeshMsgCanAck, MeshMsgFriends, MeshMsgFriendsAck, MeshMsgHello, MeshMsgMeta,
)
from mesh.router import MeshRouter
from mesh.types import Friend, Greeting


def test_discovery_controls_are_local_by_default() -> None:
    """Keep the management API private while serving the peer greeting."""

    async def run() -> None:
        """Check control requests from a remote client and a foreign origin."""
        app = FastAPI()
        app.include_router(create_mesh_router(MeshRouter()))
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app, client=("192.0.2.1", 123)),
                base_url="http://localhost",
            ) as remote,
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="http://localhost"
            ) as local,
        ):
            assert (await remote.get("/.well-known/mesh")).status_code == 200
            assert (await remote.get("/mesh/connections")).status_code == 403
            assert (await remote.post("/mesh/connections")).status_code == 403
            response = await local.post(
                "/mesh/connections", headers={"Origin": "https://example.test"}
            )
            assert response.status_code == 403

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize(
    "peer_reply", ["matching", "different_id", "inconsistent_version", "not_allowed"]
)
def test_discovery_confirms_and_manages_live_sessions(peer_reply: str) -> None:
    """Require a matching hello, reuse live sessions, and remove a closed peer.

    :param peer_reply: The identity and version behavior of the remote peer.
    """

    async def run() -> None:
        """Start a loopback peer and drive the production endpoints."""
        node = MeshRouter(greeting=Greeting(node_id="local", name="Local", version=0))
        peer = MeshRouter(greeting=Greeting(node_id="peer", name="Peer", version=0))
        if peer_reply == "matching":
            await node.hande_message(MeshMsgFriendsAck(
                meta=MeshMsgMeta(version=0, node_from="relay", node_to="local", hops=["relay"]),
                payload=MeshMsgFriendsAck.Payload(friends=[
                    Friend(id="peer", name="Peer", version=0, distance=2, via="relay", detours=[]),
                ]),
            ))
        allow_http = asyncio.Event()
        close_peer = asyncio.Event()
        received_hellos = 0

        async def advertise(socket: ServerConnection, request: Request) -> Response | None:
            """Pause the HTTP greeting to exercise repeated start requests.

            :param socket: Connection serving the HTTP or WebSocket request.
            :param request: Incoming upgrade or HTTP request.
            :returns: The greeting response, or None to accept an upgrade.
            """
            if request.path != "/.well-known/mesh":
                assert request.path == "/mesh"
                return None
            await allow_http.wait()
            greeting = peer.get_greeting()
            if peer_reply == "different_id":
                greeting.node_id = "different"
            response = socket.respond(HTTPStatus.OK, greeting.model_dump_json())
            response.headers["Content-Type"] = "application/json"
            return response

        async def accept(socket: ServerConnection) -> None:
            """Respond to hello and a capability request on the same connection.

            :param socket: Accepted WebSocket from discovery.
            """
            nonlocal received_hellos
            received_hellos += 1
            hello = MeshMsgHello.model_validate_json(await socket.recv())
            reply = await peer.hande_message(hello)
            if peer_reply == "inconsistent_version":
                reply.meta.version += 1
            await socket.send(reply.model_dump_json())
            if peer_reply != "matching":
                await socket.wait_closed()
                return
            request = MeshMsgCan.model_validate_json(await socket.recv())
            reply = await peer.hande_message(request)
            await socket.send(reply.model_dump_json())
            await close_peer.wait()

        async with serve(accept, "127.0.0.1", 0, process_request=advertise) as listener:
            port = listener.sockets[0].getsockname()[1]
            app = FastAPI()
            app.include_router(create_mesh_router(
                node,
                discovery=DiscoveryConfig(
                    network="127.0.0.1/32", ports=(port,),
                    allowed_node_ids={"another-peer"} if peer_reply == "not_allowed" else None,
                ),
            ))
            async with (
                app.router.lifespan_context(app),
                httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app), base_url="http://localhost"
                ) as client,
            ):
                first = await client.post("/mesh/connections")
                assert first.status_code == 202
                location = first.headers["location"]
                assert (await client.post("/mesh/connections")).headers["location"] == location
                assert (await client.get(location)).json()["status"] == "running"
                allow_http.set()
                while (await client.get(location)).json()["status"] == "running":
                    await asyncio.sleep(.01)
                assert (await client.get(location)).json()["status"] == "completed"
                assert received_hellos == 1
                connections = (await client.get("/mesh/connections")).json()
                if peer_reply != "matching":
                    assert connections == []
                    assert node.get_connection("peer") is None
                    return

                assert connections == [peer.get_greeting().model_dump()]
                connection = node.get_connection("peer")
                assert connection is not None
                friends = MeshMsgFriends(
                    meta=MeshMsgMeta(
                        version=0, node_from="observer", node_to="local", hops=["observer"]
                    ),
                    payload=MeshMsgFriends.Payload(max_distance=3),
                )
                route_reply = await node.hande_message(friends)
                assert isinstance(route_reply, MeshMsgFriendsAck)
                assert [(friend.id, friend.distance) for friend in route_reply.payload.friends] == [
                    ("peer", 2),
                ]
                reply = await connection.send(MeshMsgCan(
                    meta=MeshMsgMeta(version=0, node_from="local", node_to="peer", hops=["local"]),
                    payload=MeshMsgCan.Payload(),
                ))
                assert isinstance(reply, MeshMsgCanAck)
                again = await client.post("/mesh/connections")
                while (await client.get(again.headers["location"])).json()["status"] == "running":
                    await asyncio.sleep(.01)
                assert received_hellos == 1
                close_peer.set()
                while (await client.get("/mesh/connections")).json():
                    await asyncio.sleep(.01)
                assert node.get_connection("peer") is None
                route_reply = await node.hande_message(friends)
                assert isinstance(route_reply, MeshMsgFriendsAck)
                assert [(friend.id, friend.distance) for friend in route_reply.payload.friends] == [
                    ("peer", 3),
                ]

    asyncio.run(asyncio.wait_for(run(), 5))


def test_explicit_seed_closes_at_shutdown_with_host_authorization() -> None:
    """Use a legacy WebSocket seed and release its socket on lifespan exit."""

    async def run() -> None:
        """Check custom management access and shutdown with an active session."""
        node = MeshRouter()
        peer = MeshRouter(greeting=Greeting(node_id="legacy", name="Legacy", version=0))
        socket_closed = asyncio.Event()

        async def authorize(request: APIRequest) -> None:
            """Use the host application's request state for authorization.

            :param request: Incoming management request.
            """
            if not getattr(request.state, "operator", False):
                raise HTTPException(401)

        async def accept(socket: ServerConnection) -> None:
            """Answer hello at the legacy path and observe connection closure.

            :param socket: Accepted discovery connection.
            """
            assert socket.request is not None and socket.request.path == "/"
            hello = MeshMsgHello.model_validate_json(await socket.recv())
            reply = await peer.hande_message(hello)
            await socket.send(reply.model_dump_json())
            await socket.wait_closed()
            socket_closed.set()

        async with serve(accept, "127.0.0.1", 0) as listener:
            port = listener.sockets[0].getsockname()[1]
            app = FastAPI()
            app.include_router(create_mesh_router(
                node,
                discovery=DiscoveryConfig(seeds=(f"ws://127.0.0.1:{port}/",), scan_lan=False),
                authorize_discovery=authorize,
            ))
            async with (
                app.router.lifespan_context(app),
                httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=app, client=("192.0.2.1", 123)),
                    base_url="https://mesh.example.test",
                ) as client,
            ):
                assert (await client.post("/mesh/connections")).status_code == 401

                async def operator() -> None:
                    """Supply a successful host-app authentication result."""

                app.dependency_overrides[authorize] = operator
                response = await client.post("/mesh/connections")
                assert response.status_code == 202
                location = response.headers["location"]
                while (await client.get(location)).json()["status"] == "running":
                    await asyncio.sleep(.01)
                assert (await client.get(location)).json()["connected"] == 1
                assert node.get_connection("legacy") is not None
            await socket_closed.wait()
            assert node.get_connection("legacy") is None

    asyncio.run(asyncio.wait_for(run(), 5))


def test_discovery_run_deadline() -> None:
    """Report partial discovery when the job deadline interrupts a slow peer."""

    async def run() -> None:
        """Hold an HTTP probe open beyond the discovery run's budget."""
        allow_http = asyncio.Event()

        async def advertise(socket: ServerConnection, request: Request) -> Response:
            """Hold the greeting until test cleanup.

            :param socket: TCP connection serving discovery.
            :param request: HTTP greeting request canceled by the deadline.
            :returns: The HTTP response used during cleanup.
            """
            assert request.path == "/.well-known/mesh"
            await allow_http.wait()
            return socket.respond(HTTPStatus.SERVICE_UNAVAILABLE, "")

        async def accept(socket: ServerConnection) -> None:
            """Wait for closure if an upgrade reaches the listener.

            :param socket: WebSocket accepted by the listener.
            """
            await socket.wait_closed()

        async with serve(accept, "127.0.0.1", 0, process_request=advertise) as listener:
            port = listener.sockets[0].getsockname()[1]
            app = FastAPI()
            app.include_router(create_mesh_router(
                MeshRouter(),
                discovery=DiscoveryConfig(
                    seeds=(f"http://127.0.0.1:{port}",), scan_lan=False, run_timeout=.1
                ),
            ))
            try:
                async with (
                    app.router.lifespan_context(app),
                    httpx2.AsyncClient(
                        transport=httpx2.ASGITransport(app=app), base_url="http://localhost"
                    ) as client,
                ):
                    response = await client.post("/mesh/connections")
                    location = response.headers["location"]
                    while (await client.get(location)).json()["status"] == "running":
                        await asyncio.sleep(.01)
                    assert (await client.get(location)).json()["status"] == "timed_out"
                    assert (await client.get("/mesh/connections")).json() == []
            finally:
                allow_http.set()

    asyncio.run(asyncio.wait_for(run(), 5))
