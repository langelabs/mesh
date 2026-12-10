"""Enumerate IPv4 addresses reachable on directly attached networks."""

from collections.abc import Iterator
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from socket import AF_INET

import psutil


def lan_addresses(
    network: IPv4Network | str | None, *, minimum_prefix: int = 0
) -> Iterator[IPv4Address]:
    """Return candidate addresses on active IPv4 interfaces.

    :param network: Explicit on-link subnet, including loopback if requested.
    :param minimum_prefix: Limit automatic discovery to this prefix or narrower.
    :returns: The addresses to check in subnet order.
    :raises ValueError: If the requested subnet is outside the active interfaces.
    """
    stats = psutil.net_if_stats()
    interfaces = {
        IPv4Interface(f"{address.address}/{address.netmask}")
        for name, addresses in psutil.net_if_addrs().items()
        if name in stats and stats[name].isup
        for address in addresses
        if address.family == AF_INET and address.netmask and not address.ptp
    }
    if network is not None:
        requested = IPv4Network(network)
        if not any(requested.subnet_of(interface.network) for interface in interfaces):
            raise ValueError("network must be on an active local IPv4 interface")
        return iter(requested.hosts())

    subnets = {
        IPv4Network((interface.ip, max(interface.network.prefixlen, minimum_prefix)), strict=False)
        for interface in interfaces
        if not interface.ip.is_loopback
    }
    excluded = {interface.ip for interface in interfaces}
    return (
        address
        for subnet in sorted(subnets)
        for address in subnet.hosts()
        if address not in excluded
    )
