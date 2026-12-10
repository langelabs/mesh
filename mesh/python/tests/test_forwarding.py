"""Verify Mesh forwarding over registered local WebSocket connections."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from websockets.asyncio.server import ServerConnection, serve

from mesh.connections import WebSocketConnection
from mesh.messages import (
    MeshMsg,
    MeshMsgCan,
    MeshMsgCanAck,
    MeshMsgDo,
    MeshMsgDoAck,
    MeshMsgFriends,
    MeshMsgFriendsAck,
    MeshMsgHello,
    MeshMsgMeta,
)
from mesh.router import MeshRouter
from mesh.types import Friend, Greeting


@asynccontextmanager
async def connect_nodes(
    source: MeshRouter, peer: MeshRouter, received: list[MeshMsg], *, response_timeout: float = 10
) -> AsyncIterator[WebSocketConnection]:
    """Run a local listener for a peer and register the resulting outbound socket.

    :param source: Node dialing the listener.
    :param peer: Node dispatching messages received on the listener.
    :param received: Wire requests observed by the listener.
    :param response_timeout: Seconds the source waits for replies on this link.
    :yields: The active source-to-peer session.
    """

    async def accept(socket: ServerConnection) -> None:
        """Dispatch the requests arriving on an accepted socket.

        :param socket: Local WebSocket connection accepted by the listener.
        """
        connection = await WebSocketConnection(socket).connect()
        try:
            while True:
                try:
                    request = await connection.receive()
                except ConnectionError:
                    return
                received.append(request)
                reply = await peer.hande_message(request)
                if isinstance(reply, MeshMsg) and connection.is_connected:
                    await connection.send_faf(reply)
        finally:
            await connection.disconnect()

    async with serve(accept, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        connection = WebSocketConnection(
            f"ws://127.0.0.1:{port}", response_timeout=response_timeout
        )
        greeting = await connection.connect_peer(source.get_greeting())
        assert source.register_connection(greeting, connection)
        try:
            yield connection
        finally:
            source.unregister_connection(greeting.node_id, connection)
            await connection.disconnect()


def test_relays_requests_and_returns_replies_through_multiple_nodes() -> None:
    """Learn next hops through friends and run a capability at the destination."""

    async def run() -> None:
        """Exercise requests, acknowledgements, and router errors on the wire."""
        origin = MeshRouter(greeting=Greeting(node_id="origin", name="Origin", version=0))
        first = MeshRouter(
            greeting=Greeting(node_id="first", name="First", version=0), forwarding=True
        )
        second = MeshRouter(
            greeting=Greeting(node_id="second", name="Second", version=0), forwarding=True
        )
        target = MeshRouter(greeting=Greeting(node_id="target", name="Target", version=0))
        received: list[MeshMsg] = []
        executions: list[str] = []

        @target.meshed
        async def echo(value: str) -> str:
            """Record and return a value delivered to the target.

            :param value: String supplied by the caller.
            :returns: The same value.
            """
            executions.append(value)
            return value

        request = MeshMsgDo(
            meta=MeshMsgMeta(version=0, node_from="origin", node_to="target", hops=[]),
            payload=MeshMsgDo.Payload(id=f"{echo.__module__}.{echo.__qualname__}", input=["mesh"]),
        )

        async with (
            connect_nodes(origin, first, []),
            connect_nodes(first, second, []),
            connect_nodes(second, target, received),
        ):
            for sender, neighbor in ((first, "second"), (origin, "first")):
                sender_id = sender.get_greeting().node_id
                routes = await sender.send(MeshMsgFriends(
                    meta=MeshMsgMeta(version=0, node_from=sender_id, node_to=neighbor, hops=[]),
                    payload=MeshMsgFriends.Payload(max_distance=4),
                ))
                assert isinstance(routes, MeshMsgFriendsAck)
                assert "target" in {friend.id for friend in routes.payload.friends}

            reply = await origin.send(request)
            assert isinstance(reply, MeshMsgDoAck)
            assert reply.payload.outputs == ["mesh"]
            assert request.meta.hops == []
            assert isinstance(received[-1], MeshMsgDo)
            assert received[-1].meta == request.meta.model_copy(
                update={"hops": ["origin", "first", "second"]}
            )
            assert reply.meta.node_from == "target"
            assert reply.meta.node_to == "origin"
            assert reply.meta.hops == ["target", "second", "first"]

        async with connect_nodes(origin, first, []), connect_nodes(first, second, []):
            reply = await origin.send(request)
            assert isinstance(reply, MeshMsgDoAck)
            assert reply.payload.error is not None and reply.payload.error.code == 502
            assert reply.meta.node_from == "second"
            assert reply.meta.hops == ["second", "first"]
            assert executions == ["mesh"]

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("hops", [["origin", "relay"], ["origin", *map(str, range(15))]])
def test_forwarding_rejects_loops_and_exhausted_hops(hops: list[str]) -> None:
    """Return a routing error before relaying a cycle or an over-budget path.

    :param hops: Request path already including the relay or at its hop limit.
    """
    relay = MeshRouter(
        greeting=Greeting(node_id="relay", name="Relay", version=0), forwarding=True
    )
    request = MeshMsgCan(
        meta=MeshMsgMeta(version=0, node_from="origin", node_to="target", hops=hops),
        payload=MeshMsgCan.Payload(),
    )
    reply = asyncio.run(relay.hande_message(request))
    assert isinstance(reply, MeshMsgCanAck)
    assert reply.payload.error is not None and reply.payload.error.code == 508
    assert reply.meta.node_from == "relay"


def test_forwarding_uses_a_live_detour_and_keeps_transit_opt_in() -> None:
    """Skip an offline primary and keep a node with transit disabled local-only."""

    async def run() -> None:
        """Relay a can request through the live detour in the learned route."""
        relay = MeshRouter(
            greeting=Greeting(node_id="relay", name="Relay", version=0), forwarding=True
        )
        detour = MeshRouter(
            greeting=Greeting(node_id="detour", name="Detour", version=0), forwarding=True
        )
        target = MeshRouter(greeting=Greeting(node_id="target", name="Target", version=0))
        disabled = MeshRouter(greeting=Greeting(node_id="disabled", name="Disabled", version=0))
        request = MeshMsgCan(
            meta=MeshMsgMeta(version=0, node_from="origin", node_to="target", hops=[]),
            payload=MeshMsgCan.Payload(),
        )
        received: list[MeshMsg] = []
        async with (
            connect_nodes(relay, detour, []),
            connect_nodes(detour, target, received),
            connect_nodes(disabled, target, []),
        ):
            await relay.hande_message(MeshMsgFriendsAck(
                meta=MeshMsgMeta(version=0, node_from="primary", node_to="relay", hops=[]),
                payload=MeshMsgFriendsAck.Payload(friends=[
                    Friend(
                        id="target", name="Target", version=0, distance=2, via="primary",
                        detours=["detour"],
                    ),
                ]),
            ))
            reply = await relay.hande_message(request)
            assert isinstance(reply, MeshMsgCanAck)
            assert reply.meta.hops == ["target", "detour", "relay"]
            assert reply.payload.error is None
            assert received[-1].meta.hops == ["origin", "relay", "detour"]

            blocked = await disabled.hande_message(request)
            assert isinstance(blocked, MeshMsgCanAck)
            assert blocked.payload.error is not None and blocked.payload.error.code == 502
            assert blocked.meta.hops == ["disabled"]

    asyncio.run(asyncio.wait_for(run(), 5))


def test_link_local_hello_and_unmatched_reply_do_not_relay() -> None:
    """Keep greetings on their own links and ignore acknowledgements to other nodes."""
    relay = MeshRouter(
        greeting=Greeting(node_id="relay", name="Relay", version=0), forwarding=True
    )
    meta = MeshMsgMeta(version=0, node_from="origin", node_to="target", hops=[])
    hello = MeshMsgHello(
        meta=meta,
        payload=MeshMsgHello.Payload(
            greeting=Greeting(node_id="origin", name="Origin", version=0)
        ),
    )
    ack = MeshMsgCanAck(meta=meta, payload=MeshMsgCanAck.Payload(can=[]))
    assert asyncio.run(relay.hande_message(hello)) is None
    assert asyncio.run(relay.hande_message(ack)) is None


def test_timed_out_invocation_is_not_repeated_on_a_detour() -> None:
    """Return a timeout when an invocation may already have reached its destination."""

    async def run() -> None:
        """Delay the direct target's acknowledgement beyond the transport deadline."""
        relay = MeshRouter(
            greeting=Greeting(node_id="relay", name="Relay", version=0), forwarding=True
        )
        target = MeshRouter(greeting=Greeting(node_id="target", name="Target", version=0))
        detour = MeshRouter(greeting=Greeting(node_id="detour", name="Detour", version=0))
        detour_received: list[MeshMsg] = []
        invoked = asyncio.Event()
        release = asyncio.Event()

        @target.meshed
        async def delay() -> None:
            """Record that the capability started, then hold the reply."""
            invoked.set()
            await release.wait()

        async with (
            connect_nodes(relay, target, [], response_timeout=.2),
            connect_nodes(relay, detour, detour_received),
        ):
            await relay.hande_message(MeshMsgFriendsAck(
                meta=MeshMsgMeta(version=0, node_from="detour", node_to="relay", hops=[]),
                payload=MeshMsgFriendsAck.Payload(friends=[
                    Friend(
                        id="target", name="Target", version=0, distance=2, via="detour",
                        detours=[],
                    ),
                ]),
            ))
            try:
                reply = await relay.hande_message(MeshMsgDo(
                    meta=MeshMsgMeta(version=0, node_from="origin", node_to="target", hops=[]),
                    payload=MeshMsgDo.Payload(
                        id=f"{delay.__module__}.{delay.__qualname__}", input=[]
                    ),
                ))
                assert invoked.is_set()
                assert isinstance(reply, MeshMsgDoAck)
                assert reply.payload.error is not None and reply.payload.error.code == 504
                assert not any(isinstance(message, MeshMsgDo) for message in detour_received)
            finally:
                release.set()

    asyncio.run(asyncio.wait_for(run(), 5))
