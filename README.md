# Mesh

Mesh is a high-level messaging standard for the agentic era. The Mesh protocol is transport-layer agnostic and is already used to connect large numbers of sensors to an agentic runtime platform.

## Container

The Linux `amd64` image runs a standalone Mesh node on port `2047`. Pushes to
`main` publish `ghcr.io/langelabs/mesh:latest`. Pushes of Git tags such as `v0.1.0`
publish the matching image tag. Both publish a `sha-<commit>` tag.

```bash
docker run --rm -p 127.0.0.1:2047:2047 ghcr.io/langelabs/mesh:latest
```

Get the node greeting at `http://localhost:2047/.well-known/mesh` or connect to
`ws://localhost:2047/mesh` to exchange Mesh messages.

## Python

Install the [Python implementation](mesh/python/) with `pip install lange-mesh`.

To publish a Python release, push a `python-vX.Y.Z` tag on the release commit.
GitHub Actions uses the tag version to build and publish the wheel and source
distribution to PyPI through Trusted Publishing.

## TypeScript

Mesh is available for [TypeScript](mesh/typescript/).

```typescript
```

## Go

Mesh is available for [Go](mesh/go/).

```go
```

## Rust

Mesh is available for [Rust](mesh/rust/).

```rust
```

## C++

Mesh is available for [C++](mesh/cpp/).

```cpp
```
