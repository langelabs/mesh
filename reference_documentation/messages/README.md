# Mesh messages

Mesh nodes use a common envelope for requests and acknowledgements. The `msg`
field identifies the payload shape. A leading `-` identifies an acknowledgement.

| Field | Type | Required | Content |
| --- | --- | --- | --- |
| `meta` | object | Yes | Sender, destination, version, and hop information. |
| `meta.version` | integer | Yes | Version ID supplied by the sending node. |
| `meta.node_from` | string | Yes | Sender node ID. |
| `meta.node_to` | string | Yes | Destination node ID. |
| `meta.hops` | array of strings | Yes | Ordered node IDs along the message path. The Python router starts replies with its own ID. |
| `msg` | string | Yes | One of `hello`, `-hello`, `friends`, `-friends`, `can`, `-can`, `do`, or `-do`. |
| `payload` | object | Yes | Fields defined by the message type. |
| `payload.error` | object or `null` | No | Error details when present. Defaults to `null`. |
| `payload.error.code` | integer | If `error` is an object | Error code. |
| `payload.error.message` | string | If `error` is an object | Error description. |

Each concrete Python message model fills in its own `msg` value by default.

| Request | Acknowledgement | Purpose |
| --- | --- | --- |
| [`hello`](hello.md) | `-hello` | Exchange node identity and version. |
| [`friends`](friends.md) | `-friends` | Discover reachable nodes and routes. |
| [`can`](can.md) | `-can` | Discover capabilities and their parameters. |
| [`do`](do.md) | `-do` | Invoke a capability and return its result. |

`NodeId` and `CmdId` are strings. `VersionId` is an integer. A base value is an
integer, floating-point number, string, boolean, array of those scalar types,
or object with string keys and scalar values.

## Routing

The Python router delivers `can`, `do`, and `friends` locally when
`meta.node_to` names the recipient. A forwarding-enabled router can relay
these requests using an existing session to a next hop. A `hello` applies
to the directly connected peer and can use an empty destination during
discovery.

Requests retain their original sender and destination IDs. Each relay
appends its ID to `meta.hops`. The destination's acknowledgement starts its
own path and returns over the same sequence of connections in reverse.
Each relay appends its ID to that reply path. The Python router lets a
legacy empty path stand for its sender and rejects cyclic paths and paths
over 16 hops.

A router can acknowledge a failed route with its own ID in `meta.node_from`
and the original sender in `meta.node_to`. The acknowledgement keeps the
request's normal reply type, with an empty result and a routing error.

| Code | Routing error |
| --- | --- |
| `502` | Transit is disabled, there is no live next hop, or the next-hop exchange failed. |
| `504` | The next hop did not acknowledge the request within the deadline. |
| `508` | The request or reply path was invalid, cyclic, or exhausted the hop limit. |

A failed exchange may already have reached its destination. Relays avoid
retrying it after sending it to a next hop.
