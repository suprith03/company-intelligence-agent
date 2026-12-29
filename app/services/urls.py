import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit


def normalize_url(value: str) -> tuple[str, str]:
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Website must be an HTTP(S) URL")
    if parts.username or parts.password or parts.port not in (None, 80, 443):
        raise ValueError("Credentials and nonstandard ports are not allowed")
    host = parts.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if host == "localhost" or host.endswith((".localhost", ".local")) or "." not in host:
        raise ValueError("Website must be a public domain")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("IP literal URLs are not allowed")
    domain = host.removeprefix("www.")
    return urlunsplit((parts.scheme.lower(), host, parts.path or "/", parts.query, "")), domain


async def validate_public_url(url: str) -> None:
    normalized, _ = normalize_url(url)
    host = urlsplit(normalized).hostname
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    if not infos or any(not ipaddress.ip_address(info[4][0]).is_global for info in infos):
        raise ValueError("Host does not resolve exclusively to public addresses")
