from ._forwarding import ForwardableRequest, forward_request, routing_error
from ._tool_models import InvalidModelInput
from .connections import BaseConnection, HandlerProtocol
from .messages import (
    MeshMsg,
    MeshMsgCan,
    MeshMsgCanAck,
    MeshMsgDo,
    MeshMsgDoAck,
    MeshMsgFriends,
    MeshMsgFriendsAck,
    MeshMsgHello,
    MeshMsgHelloAck,
    MeshMsgMeta,
)
from .messages._routing import MAX_HOPS, RoutingError, message_path
from .tool_group import MeshToolGroup
from .types import Error, Friend, Greeting, NodeId, VersionId


class MeshRouter(MeshToolGroup, HandlerProtocol):
    """Track a mesh node's local capabilities, peers, and connections."""

    async def hande_message(self, msg: MeshMsg) -> MeshMsg | MeshMsg.Payload | None:
        """Dispatch local messages and optionally relay requests to other nodes.

        :param msg: Incoming request or acknowledgement.
        :returns: A reply envelope, acknowledgement payload, or None if ignored.
        :raises NotImplementedError: If the message type has no handler.
        """
        destination = msg.meta.node_to
        if isinstance(msg, ForwardableRequest) and destination.strip():
            path = message_path(msg.meta)
            if path is None or self._id in path or destination in path:
                return routing_error(
                    msg, self.__get_msg_meta(msg.meta.node_from),
                    RoutingError.INVALID_PATH, "Invalid request path",
                )
            if destination != self._id:
                meta = self.__get_msg_meta(msg.meta.node_from)
                if not self._forwarding:
                    return routing_error(msg, meta, RoutingError.UNREACHABLE, "Transit is disabled")
                if len(path) == MAX_HOPS:
                    return routing_error(msg, meta, RoutingError.INVALID_PATH, "Hop limit reached")
                return await forward_request(
                    msg, meta, (*path, self._id), self.get_connection,
                    self._friends.get(destination), transit=True,
                )
        elif destination != self._id and not (isinstance(msg, MeshMsgHello) and destination == ""):
            return None

        # hello
        if isinstance(msg, MeshMsgHello):
            return await self._handle_hello_request(msg)
        elif isinstance(msg, MeshMsgHelloAck):
            return await self._handle_hello_ack(msg)

        # can
        elif isinstance(msg, MeshMsgCan):
            return await self._handle_can_request(msg)
        elif isinstance(msg, MeshMsgCanAck):
            return await self._handle_can_ack(msg)

        # do
        elif isinstance(msg, MeshMsgDo):
            return await self._handle_do_request(msg)
        elif isinstance(msg, MeshMsgDoAck):
            return await self._handle_do_ack(msg)

        # friends
        elif isinstance(msg, MeshMsgFriends):
            return await self._handle_friends_request(msg)
        elif isinstance(msg, MeshMsgFriendsAck):
            return await self._handle_friends_ack(msg)

        raise NotImplementedError("Message type not implemented.")


    def __init__(self, *, greeting: Greeting | None = None, forwarding: bool = False) -> None:
        """Initialize local tools, a routing table, and peer connections.

        :param greeting: Optional configured identity to retain across restarts.
        :param forwarding: Allow other nodes to relay requests through this node.
        :raises ValueError: If the configured node ID is empty.
        """
        super().__init__()
        if greeting is not None and not greeting.node_id.strip():
            raise ValueError("A configured node ID must be nonempty")
        if greeting is not None:
            self._id = greeting.node_id
        self._version: VersionId = greeting.version if greeting is not None else 0
        self._name: str = greeting.name if greeting is not None else f"NODE:{self._id}"
        self._forwarding = forwarding

        # known friends routing table
        self._friends: dict[NodeId, Friend] = {}

        # actual connections
        self._connections: dict[NodeId, tuple[Greeting, BaseConnection]] = {}

    async def send(self, msg: ForwardableRequest) -> MeshMsg:
        """Send a locally originated request and await the end-to-end reply.

        A successful direct friends reply also teaches this router new routes.

        :param msg: A can, do, or friends request from this node to another node.
        :returns: The destination's acknowledgement or a routing failure.
        :raises ValueError: If the request lacks a remote destination or a local origin.
        """
        destination = msg.meta.node_to
        if (
            not isinstance(msg, ForwardableRequest)
            or msg.meta.node_from != self._id
            or not destination.strip()
            or destination == self._id
            or msg.meta.hops not in ([], [self._id])
        ):
            raise ValueError("Send requires a locally originated request to a remote node")

        reply = await forward_request(
            msg, self.__get_msg_meta(self._id), (self._id,), self.get_connection,
            self._friends.get(destination), transit=False,
        )
        if (
            isinstance(reply, MeshMsgFriendsAck)
            and reply.payload.error is None
            and reply.meta.node_from == destination
            and message_path(reply.meta) == (destination,)
        ):
            self.__merge_friends([
                friend for friend in reply.payload.friends
                if friend.via == destination and 1 <= friend.distance <= MAX_HOPS
            ])
        return reply

    def get_greeting(self) -> Greeting:
        """Return this node's current identity and protocol version.

        :returns: The greeting advertised to peers.
        """
        return Greeting(node_id=self._id, name=self._name, version=self._version)

    def get_connection(self, node_id: NodeId) -> BaseConnection | None:
        """Return the live connection to a directly connected peer.

        :param node_id: ID of the peer.
        :returns: The connection if its reader is active.
        """
        entry = self._connections.get(node_id)
        return entry[1] if entry is not None and entry[1].is_connected else None

    def list_connections(self) -> list[Greeting]:
        """Return copies of the greetings for the live, managed connections."""
        return [
            greeting.model_copy()
            for greeting, connection in self._connections.values()
            if connection.is_connected
        ]

    def register_connection(self, greeting: Greeting, connection: BaseConnection) -> bool:
        """Register a direct route and associate it with a live session.

        :param greeting: The identity confirmed on this connection.
        :param connection: Open transport to the peer.
        :returns: Whether the session was registered.
        """
        if (
            not connection.is_connected
            or greeting.node_id == self._id
            or self.get_connection(greeting.node_id) is not None
        ):
            return False
        self._connections[greeting.node_id] = (greeting.model_copy(), connection)
        return True

    def unregister_connection(self, node_id: NodeId, connection: BaseConnection) -> None:
        """Remove a session and its direct route if the session still owns the entry.

        :param node_id: ID of the disconnected peer.
        :param connection: Transport associated with the disconnect.
        """
        entry = self._connections.get(node_id)
        if entry is not None and entry[1] is connection:
            del self._connections[node_id]

    def __get_msg_meta(self, to: NodeId) -> MeshMsgMeta:
        """Build message metadata for an outbound reply.

        :param to: Destination node ID.
        :returns: Metadata identifying this node as the sender and first hop.
        """
        return MeshMsgMeta(
            version=self._version, node_from=self._id, node_to=to, hops=[self._id]
        )

    def __merge_friends(self, new_friends: list[Friend]) -> None:
        """Merge peer routes into the local routing table.

        :param new_friends: Peer routes learned from another node.
        """
        for new_friend in new_friends:
            if new_friend.id == self._id:
                continue

            current = self._friends.get(new_friend.id)
            if current is None:
                self._friends[new_friend.id] = new_friend.model_copy(deep=True)
                continue

            primary, alternate = current, new_friend
            if new_friend.distance < current.distance:
                primary, alternate = new_friend, current

            detours = dict.fromkeys(
                [*primary.detours, alternate.via, *alternate.detours]
            )
            detours.pop(primary.via, None)
            self._friends[new_friend.id] = primary.model_copy(
                update={"detours": list(detours)}
            )

    @staticmethod
    def __direct_friend(greeting: Greeting) -> Friend:
        """Describe the direct route to a peer.

        :param greeting: Identity announced by the peer.
        :returns: The peer's one-hop route.
        """
        return Friend(
            id=greeting.node_id,
            name=greeting.name,
            version=greeting.version,
            distance=1,
            via=greeting.node_id,
            detours=[],
        )

    def __merge_greeting(self, greeting: Greeting) -> None:
        """Learn a direct route from an unmanaged hello message.

        :param greeting: Identity and version advertised by the peer.
        """
        self.__merge_friends([self.__direct_friend(greeting)])

    async def _handle_can_request(self, msg: MeshMsgCan) -> MeshMsgCanAck:
        """Advertise this node's registered capabilities to the requester.

        :param msg: Capability discovery request.
        :returns: A reply containing the capability descriptions.
        """
        return MeshMsgCanAck(
            meta=self.__get_msg_meta(msg.meta.node_from),
            payload=MeshMsgCanAck.Payload(
                can=[capability for capability, _ in self._capabilities.values()]
            ),
        )

    async def _handle_do_request(self, msg: MeshMsgDo) -> MeshMsgDoAck:
        """Await the registered capability with the supplied positional inputs.

        :param msg: Invocation request.
        :returns: A result reply, empty outputs for ``None``, or an error reply
            with code 400 for an invalid model input, 404 for an unknown
            capability, or 500 for a failed invocation or invalid output.
        """
        registered = self._capabilities.get(msg.payload.id)
        if registered is None:
            payload = MeshMsgDoAck.Payload(
                outputs=[], error=Error(code=404, message="Unknown capability")
            )
        else:
            _, func = registered
            try:
                result = await func(*msg.payload.input)
                payload = MeshMsgDoAck.Payload.model_validate(
                    {"outputs": [] if result is None else [result]}
                )
            except InvalidModelInput:
                payload = MeshMsgDoAck.Payload(
                    outputs=[], error=Error(code=400, message="Invalid model input")
                )
            except Exception:
                payload = MeshMsgDoAck.Payload(
                    outputs=[],
                    error=Error(code=500, message="Capability invocation failed"),
                )

        return MeshMsgDoAck(
            meta=self.__get_msg_meta(msg.meta.node_from),
            payload=payload,
        )

    async def _handle_friends_request(self, msg: MeshMsgFriends) -> MeshMsgFriendsAck:
        """Advertise known peers within the distance requested by the sender.

        :param msg: Peer discovery request.
        :returns: A reply with peers reachable via this node.
        """
        requester = msg.meta.node_from
        routes = self._friends | {
            greeting.node_id: self.__direct_friend(greeting)
            for greeting in self.list_connections()
        }
        friends = [
            friend.model_copy(
                update={"via": self._id, "distance": friend.distance + 1, "detours": []}
            )
            for friend in routes.values()
            if friend.distance < msg.payload.max_distance and friend.via != requester
        ]
        return MeshMsgFriendsAck(
            meta=self.__get_msg_meta(requester),
            payload=MeshMsgFriendsAck.Payload(friends=friends),
        )

    async def _handle_hello_request(self, msg: MeshMsgHello) -> MeshMsgHelloAck:
        """Respond to a greeting with this node's identity.

        :param msg: Greeting request.
        :returns: A reply containing this node's greeting.
        """
        self.__merge_greeting(msg.payload.greeting)
        return MeshMsgHelloAck(
            meta=self.__get_msg_meta(msg.meta.node_from),
            payload=MeshMsgHelloAck.Payload(greeting=self.get_greeting()),
        )

    async def _handle_can_ack(self, msg: MeshMsgCanAck) -> MeshMsgCanAck.Payload:
        """Return the capability discovery reply to the caller.

        :param msg: Capability discovery reply.
        :returns: The advertised capabilities.
        """
        return msg.payload

    async def _handle_do_ack(self, msg: MeshMsgDoAck) -> MeshMsgDoAck.Payload:
        """Return the capability invocation reply to the caller.

        :param msg: Capability invocation reply.
        :returns: The invocation result payload.
        """
        return msg.payload

    async def _handle_friends_ack(
            self, msg: MeshMsgFriendsAck
    ) -> MeshMsgFriendsAck.Payload:
        """Learn peer routes from a discovery reply.

        :param msg: Peer discovery reply.
        :returns: The peer discovery payload.
        """
        self.__merge_friends(msg.payload.friends)
        return msg.payload

    async def _handle_hello_ack(self, msg: MeshMsgHelloAck) -> MeshMsgHelloAck.Payload:
        """Record the identity of the peer that answered a hello request.

        :param msg: Greeting reply.
        :returns: The peer greeting payload.
        """
        self.__merge_greeting(msg.payload.greeting)
        return msg.payload
