# Mesh Python reference implementation

Install the Python distribution from PyPI. The import package is `mesh`.

```sh
pip install lange-mesh
```

The `mesh.connections` package provides two asyncio implementations of
`BaseConnection`. Call `connect()` before transferring messages and
`disconnect()` when finished. Use the connection methods on the same event
loop.

| Connection | Endpoint | Wire format |
| --- | --- | --- |
| `WebSocketConnection("wss://host/path")` | A configured `ws://` or `wss://` URL. A server can pass an accepted `websockets` `ServerConnection` instead. | One JSON envelope per WebSocket text message. |
| `UsbCdcAcmConnection("/dev/ttyACM0")` | An OS serial path or COM port. The default is 115200 baud, 8 data bits, no parity, and one stop bit. | One UTF-8 JSON envelope per line. Sends LF and accepts LF or CRLF. |

Both transports limit the JSON body to 1 MiB. On a WebSocket server, set
`max_size=1048576` on `websockets.asyncio.server.serve` to enforce the same
limit during WebSocket message assembly.

`UsbCdcAcmConnection.discover()` returns unopened local USB serial candidates
with vendor and product IDs. `WebSocketConnection(url).discover()` returns the
configured outbound endpoint without probing it.

## Pydantic models in Mesh tools

Annotate an async tool's arguments, return value, or both with Pydantic models.
`@node.meshed`, `@group.meshed`, and `add_to_mesh()` use the annotations when
a peer invokes the tool. Direct Python calls use the original function.

```python
from pydantic import BaseModel

from mesh.router import MeshRouter

node = MeshRouter()


class Person(BaseModel):
    """The person to greet."""

    name: str


class GreetingResult(BaseModel):
    """The greeting text sent back to the caller."""

    message: str


@node.meshed
async def greet(person: Person) -> GreetingResult:
    """Greet a person by name.

    :param person: The person to greet.
    :returns: The generated greeting.
    """
    return GreetingResult(message=f"Hello, {person.name}!")
```

For `do`, send one JSON string per model argument, such as
`Person(name="Ada").model_dump_json()`. Flat objects like `{"name": "Ada"}`
also work as arguments. JSON strings carry nested models and collections such
as `list[Person]` through the same Mesh message format. The `-do` reply puts
the JSON-encoded result in `outputs[0]`. An invalid model argument returns
error `400` before the tool runs.

For model annotations, `-can` advertises a parameter type descriptor with
`name`, `encoding` set to `"json"`, and `schema` as a JSON string when Pydantic
can generate one. Input schemas describe validation and output schemas describe
serialization.

## FastAPI

Install `lange-mesh[fastapi]` and include the router on your existing FastAPI
app. Pass the `MeshRouter` that owns the node's identity and registered tools.

```python
from mesh.connections.fastapi import create_mesh_router
from mesh.router import MeshRouter

node = MeshRouter()
app.include_router(create_mesh_router(node))
```

`GET /.well-known/mesh` returns the node's `Greeting` as JSON. WebSocket clients
connect to `/mesh` and exchange one Mesh JSON envelope per text message, up to
1 MiB. The host ASGI server can enforce the same limit during frame assembly.
Peers can invoke tools registered on the node. Apply the host app's access
controls when exposing the WebSocket to untrusted clients.

### Managed discovery

`POST /mesh/connections` starts a discovery run and returns `202 Accepted`.
Repeated starts during a run return the same run and `Location`. Fetch that
location to read the latest run's status and the number of sessions it opened.
`GET /mesh/connections` lists the greetings of live outbound peers.

By default, the run checks `/.well-known/mesh` on TCP ports 2047 and 8080
on active IPv4 subnets. Automatic discovery uses at most the local /24
around each interface. Each run defaults to 512 candidates, 32 concurrent
probes, a one-second probe deadline, a 20-second overall deadline, and 64
retained connections. A matching WebSocket hello on `/mesh` confirms the
advertised node ID and protocol version. The host app closes sockets at
shutdown. Use `node.get_connection(peer_id)` to send requests to a listed peer.

The management routes default to same-origin access from a loopback client and
host. An app that serves these routes through a proxy or over the network can
pass its own FastAPI `authorize_discovery` dependency. The dependency is
responsible for authorizing the caller and protecting browser requests.
Run discovery in one ASGI worker so its in-memory run status and connections
are available across requests.

Configure explicit targets, an on-link subnet, or different limits by passing
`DiscoveryConfig`. HTTP seeds are origins. An explicit `ws://` or `wss://`
seed runs the hello exchange at that exact entry point. Set `scan_lan=False`
to use configured seeds alone. Set `allowed_node_ids` to limit which announced
node IDs can be registered. For authenticated endpoints use trusted HTTPS or
WSS seeds. A configured `Greeting` keeps the local node ID stable across app
restarts.

```python
from mesh.connections.fastapi import DiscoveryConfig, create_mesh_router
from mesh.router import MeshRouter
from mesh.types import Greeting

node = MeshRouter(greeting=Greeting(node_id="lab-gateway", name="Lab Gateway", version=0))
discovery = DiscoveryConfig(seeds=("http://192.168.1.25:2047",), scan_lan=False)
app.include_router(create_mesh_router(node, discovery=discovery))
```

## WebSocket LAN discovery

Pass the local node's `Greeting` to discover Mesh peers on active IPv4 subnets.
Discovery tries `ws://<address>:2047/` on each candidate and sends `hello` after
the WebSocket upgrade. It returns one open connection per node ID that answers
with a matching `-hello`. The peer supplies the identity exposed as
`peer_greeting`. The caller owns the returned connections and closes them with
`disconnect()`.

Use `network="192.168.1.0/24"` to select an on-link IPv4 subnet, or pass
`port` and `path` to match the peer's listener. On the listening side, wrap
accepted sockets in `WebSocketConnection`, dispatch `hello` through the
router, and send the resulting `-hello` with `send_faf()`.

```python
from mesh.connections import WebSocketConnection
from mesh.types import Greeting


async def discover_peers(identity: Greeting) -> None:
    """Print the Mesh identities announced by peers on this LAN.

    :param identity: Identity of the local Mesh node.
    """
    peers = await WebSocketConnection().discover(identity)
    try:
        for peer in peers:
            print(peer.endpoint, peer.peer_greeting)
    finally:
        for peer in peers:
            await peer.disconnect()
```

## Message exchange

`receive()` returns typed peer messages and unmatched acknowledgements.
`send(request)` waits for the corresponding acknowledgement, matching the
message type and reversed node IDs. The default response timeout is ten
seconds. The wire envelope has no request ID, so each connection allows
one request awaiting a response at a time and closes the session on a
response timeout. Use `send_faf()` to transmit acknowledgements or
messages for which the peer will send no reply.

For example, request capabilities from a known peer over WebSocket.

```python
from mesh.connections import WebSocketConnection
from mesh.messages import MeshMsg, MeshMsgCan, MeshMsgMeta


async def request_capabilities(url: str, local_id: str, peer_id: str) -> MeshMsg:
    """Request a peer's registered capabilities.

    :param url: WebSocket endpoint for the peer.
    :param local_id: ID of the requesting node.
    :param peer_id: ID of the peer node.
    :returns: The peer's capability acknowledgement.
    """
    connection = await WebSocketConnection(url).connect()
    try:
        return await connection.send(
            MeshMsgCan(
                meta=MeshMsgMeta(
                    version=0, node_from=local_id, node_to=peer_id, hops=[local_id],
                ),
                payload=MeshMsgCan.Payload(),
            )
        )
    finally:
        await connection.disconnect()
```

## Forwarding between nodes

Set `MeshRouter(forwarding=True)` on a node that should relay requests from
other nodes. Enable it where the host app's WebSocket access policy permits
callers to reach the connected Mesh peers.

Use `await node.send(request)` to originate a `can`, `do`, or `friends`
request. Set `meta.node_from` to the local node ID and `meta.node_to` to
the final destination. A router uses a live direct connection first, then
the next hop and detours learned from `friends`. A successful
`node.send(friends_request)` to a direct neighbor imports its routes. Each
relay needs a registered outbound connection to its next hop. Managed
discovery registers these connections.

For example, if A connects to B and B connects to C, A can send `friends`
to B and then use `node.send()` to address C. With transit enabled on B,
the request reaches C with hops `[A, B]` and the acknowledgement returns to
A with hops `[C, B]`. Clients using a transport directly can pass
`connection.send(request, via=peer_id)` to recognize errors from a relay.

The router limits paths to 16 hops. A relay allows up to five seconds for
its next-hop exchange, including time spent waiting for that connection.
Routing errors are returned in the usual acknowledgement payload.
[Mesh routing and error codes](../../reference_documentation/messages/README.md#routing)
