"""Default access policy for local discovery management."""

from ipaddress import ip_address

from fastapi import HTTPException, Request, status


def _is_loopback(host: str | None) -> bool:
    """Check whether a numeric host denotes a loopback address.

    :param host: Host or client address from the request.
    :returns: Whether the address is loopback.
    """
    try:
        return host is not None and ip_address(host).is_loopback
    except ValueError:
        return False


async def require_local_discovery(request: Request) -> None:
    """Allow local management requests from the host or a same-origin browser.

    :param request: Incoming management request.
    :raises HTTPException: If the client, host, or browser origin is untrusted.
    """
    url = request.url
    origin = request.headers.get("origin")
    if (
        request.client is None
        or not _is_loopback(request.client.host)
        or (url.hostname != "localhost" and not _is_loopback(url.hostname))
        or (origin is not None and origin != f"{url.scheme}://{url.netloc}")
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Mesh discovery requires local access")
