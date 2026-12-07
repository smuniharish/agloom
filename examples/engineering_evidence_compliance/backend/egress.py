"""The outbound URL policy and the egress proxy that enforces it.

Every URL the application opens is untrusted: an audited page can redirect,
embed subresources, or resolve its hostname to an internal address. The policy
therefore decides on the resolved IP addresses, not on the URL text:

- only `http` and `https` URLs without userinfo, on allowed ports;
- hostnames are parsed like a browser parses them, so decimal (`2130706433`),
  octal (`0177.0.0.1`), hexadecimal (`0x7f.1`), and short (`127.1`) IPv4
  forms, bracketed IPv6, and trailing dots name the address they denote;
- every resolved address must be public unicast: loopback, private, CGNAT,
  link-local (including cloud metadata), unique-local, multicast, unspecified,
  reserved, IPv4-mapped, and NAT64/6to4 addresses that embed them are refused;
- hosts the operator lists in `EGRESS_INTERNAL_HOSTS` may resolve to private
  or loopback addresses, never to link-local, metadata, or multicast ones.

`EgressProxy` is the enforcement point. Both Playwright MCP browsers send every
request through it (navigations, redirects, subresources, and WebSockets). It
resolves each destination when it connects, checks all of its addresses, and
connects to a checked address, so a DNS answer that changes between checks
(DNS rebinding) cannot reach a refused address. `UrlPolicy.follow` checks a URL
and each redirect hop before the browser opens it, up to a maximum hop count.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Self
from urllib.parse import urljoin, urlsplit

import httpx

logger = logging.getLogger(__name__)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[Sequence[str]]]
Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]
Connector = Callable[[str, int], Awaitable[Streams]]
# Sends one request and returns its redirect target, or None for a final answer.
Probe = Callable[[str], Awaitable[str | None]]

DEFAULT_PORTS = frozenset({80, 443})
DEFAULT_MAX_REDIRECTS = 5
SCHEMES = {"http": 80, "https": 443}
BLOCKED_HEADER = "X-Egress-Policy"
MAX_REQUEST_BODY = 10 * 1024 * 1024
# Marks the proxy's own refusals, so they are not mistaken for a site's answer.
_OUTCOMES = {403: "blocked", 502: "unreachable"}

_NETWORKS = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.88.99.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "::/128",
    "::1/128",
    "::ffff:0:0/96",
    "64:ff9b:1::/48",
    "100::/64",
    "2001::/23",
    "2001:db8::/32",
    "2002::/16",
    "fc00::/7",
    "fe80::/10",
    "fec0::/10",
    "ff00::/8",
)
# Never reachable, even for hosts listed in EGRESS_INTERNAL_HOSTS.
_ALWAYS = (
    "0.0.0.0/8",
    "100.100.100.200/32",
    "169.254.0.0/16",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "::/128",
    "::ffff:0:0/96",
    "fd00:ec2::254/128",
    "fe80::/10",
    "fec0::/10",
    "ff00::/8",
)
NON_PUBLIC = tuple(ipaddress.ip_network(network) for network in _NETWORKS)
NEVER_ALLOWED = tuple(ipaddress.ip_network(network) for network in _ALWAYS)
NAT64 = ipaddress.ip_network("64:ff9b::/96")

_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")
_HEX = re.compile(r"[0-9a-fA-F]*")
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
    }
)


class UrlRejected(ValueError):
    """A URL or destination the egress policy refuses."""


class UrlUnreachable(Exception):
    """A destination that could not be resolved or connected to."""


@dataclass(frozen=True, slots=True)
class Endpoint:
    """A parsed destination: canonical host, port, and its IP if it is a literal."""

    host: str
    port: int
    address: IPAddress | None = None


def canonical_host(raw: str) -> tuple[str, IPAddress | None]:
    """Return the canonical form of a URL host and the IP address it denotes.

    Raises:
        UrlRejected: If the host is empty or malformed.
    """
    host = raw[1:-1] if raw.startswith("[") and raw.endswith("]") else raw
    if not host or any(char.isspace() or char in "%\\/@" for char in host):
        raise UrlRejected("The URL host is malformed")
    if ":" in host:
        try:
            address = ipaddress.IPv6Address(host)
        except ValueError as error:
            raise UrlRejected("The URL host is malformed") from error
        return str(address), address
    if host.endswith("."):
        host = host[:-1]
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as error:
        raise UrlRejected("The URL host is malformed") from error
    labels = host.split(".")
    ipv4 = _ipv4(labels)
    if ipv4 is not None:
        return str(ipv4), ipv4
    if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in labels):
        raise UrlRejected("The URL host is malformed")
    return host, None


def _ipv4(labels: list[str]) -> ipaddress.IPv4Address | None:
    """Parse a host that ends in a number the way the WHATWG URL standard does."""
    last = labels[-1]
    if not (last.isdigit() or (last[:2] in {"0x", "0X"} and _HEX.fullmatch(last[2:]))):
        return None
    if len(labels) > 4:
        raise UrlRejected("The URL host is not a valid IPv4 address")
    numbers = [_ipv4_number(label) for label in labels]
    if any(number > 255 for number in numbers[:-1]) or numbers[-1] >= 256 ** (
        5 - len(numbers)
    ):
        raise UrlRejected("The URL host is not a valid IPv4 address")
    value = numbers[-1]
    for index, number in enumerate(numbers[:-1]):
        value += number * 256 ** (3 - index)
    return ipaddress.IPv4Address(value)


def _ipv4_number(label: str) -> int:
    if label[:2] in {"0x", "0X"}:
        digits, base = label[2:], 16
    elif len(label) > 1 and label.startswith("0"):
        digits, base = label[1:], 8
    else:
        digits, base = label, 10
    if not digits and base == 16:
        return 0
    if not (digits.isascii() and digits.isalnum()):
        raise UrlRejected("The URL host is not a valid IPv4 address")
    try:
        return int(digits, base)
    except ValueError as error:
        raise UrlRejected("The URL host is not a valid IPv4 address") from error


def is_public(address: IPAddress) -> bool:
    """Return whether `address` is a public unicast address."""
    if isinstance(address, ipaddress.IPv6Address) and address in NAT64:
        embedded = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        return is_public(embedded)
    return (
        address.is_global
        and not address.is_multicast
        and not any(address in network for network in NON_PUBLIC)
    )


def _never_allowed(address: IPAddress) -> bool:
    return address.is_multicast or any(address in network for network in NEVER_ALLOWED)


class UrlPolicy:
    """Decides which URLs and network destinations the application may open.

    Args:
        allowed_ports: Ports public destinations may use.
        internal_hosts: `host` or `host:port` entries that may resolve to
            private or loopback addresses. Entries without a port use
            `allowed_ports`.
        max_redirects: The most redirects `follow` accepts.
        resolver: Resolves a hostname and port to IP address strings; the
            system resolver by default.
    """

    def __init__(
        self,
        *,
        allowed_ports: Iterable[int] = DEFAULT_PORTS,
        internal_hosts: Iterable[str] = (),
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        resolver: Resolver | None = None,
    ) -> None:
        self.allowed_ports = frozenset(allowed_ports)
        self.max_redirects = max_redirects
        self._internal: dict[str, frozenset[int]] = {}
        for entry in internal_hosts:
            host, port = parse_internal_host(entry)
            ports = frozenset({port}) if port is not None else self.allowed_ports
            self._internal[host] = self._internal.get(host, frozenset()) | ports
        self._resolve = resolver if resolver is not None else system_resolver

    def endpoint(self, url: str) -> Endpoint:
        """Parse an http(s) URL into the destination it names.

        Raises:
            UrlRejected: If the URL, its scheme, host, or port is not allowed.
        """
        if any(char.isspace() or ord(char) < 0x20 or char == "\\" for char in url):
            raise UrlRejected("The URL contains whitespace or control characters")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as error:
            raise UrlRejected("The URL is malformed") from error
        scheme = parts.scheme.lower()
        if scheme not in SCHEMES:
            raise UrlRejected("Only http and https URLs are allowed")
        if "@" in parts.netloc:
            raise UrlRejected("URLs with credentials are not allowed")
        host = parts.netloc.rsplit(":", 1)[0] if port is not None else parts.netloc
        if port is None and parts.netloc.endswith(":"):
            host = parts.netloc[:-1]
        return self.authority(host, SCHEMES[scheme] if port is None else port)

    def authority(self, host: str, port: int) -> Endpoint:
        """Check a host and port, as named by a URL or a proxy CONNECT request.

        Raises:
            UrlRejected: If the host is malformed or the port is not allowed.
        """
        canonical, address = canonical_host(host)
        ports = self._internal.get(canonical, self.allowed_ports)
        if port not in ports:
            raise UrlRejected(f"Port {port} is not allowed")
        endpoint = Endpoint(canonical, port, address)
        if address is not None:
            self._check(endpoint, address)
        return endpoint

    async def resolve(self, endpoint: Endpoint) -> tuple[IPAddress, ...]:
        """Resolve `endpoint` and check every address it resolves to.

        Raises:
            UrlRejected: If any address is not allowed.
            UrlUnreachable: If the host does not resolve.
        """
        if endpoint.address is not None:
            return (endpoint.address,)
        try:
            answers = await self._resolve(endpoint.host, endpoint.port)
        except OSError as error:
            raise UrlUnreachable(f"{endpoint.host} does not resolve") from error
        addresses: list[IPAddress] = []
        for answer in answers:
            address = ipaddress.ip_address(answer.split("%", 1)[0])
            self._check(endpoint, address)
            if address not in addresses:
                addresses.append(address)
        if not addresses:
            raise UrlUnreachable(f"{endpoint.host} does not resolve")
        return tuple(addresses)

    async def check(self, url: str) -> tuple[IPAddress, ...]:
        """Check a URL and every address its host resolves to now."""
        return await self.resolve(self.endpoint(url))

    async def follow(self, url: str, probe: Probe) -> str:
        """Check `url` and each redirect hop `probe` reports; return the last URL.

        Raises:
            UrlRejected: If any hop is not allowed or there are too many hops.
            UrlUnreachable: If a hop cannot be resolved or fetched.
        """
        current = url
        for _ in range(self.max_redirects + 1):
            await self.check(current)
            location = await probe(current)
            if location is None:
                return current
            current = urljoin(current, location)
        raise UrlRejected(f"More than {self.max_redirects} redirects")

    def _check(self, endpoint: Endpoint, address: IPAddress) -> None:
        mapped = (
            address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
        )
        if mapped is not None or _never_allowed(address):
            raise UrlRejected(f"{endpoint.host} resolves to a prohibited address")
        if endpoint.host in self._internal:
            return
        if not is_public(address):
            raise UrlRejected(f"{endpoint.host} resolves to a non-public address")


def parse_internal_host(entry: str) -> tuple[str, int | None]:
    """Parse an `EGRESS_INTERNAL_HOSTS` entry: `host`, `host:port`, `[v6]:port`.

    Raises:
        UrlRejected: If the entry is malformed.
    """
    entry = entry.strip()
    host, port = entry, None
    if entry.startswith("["):
        host, _, rest = entry.partition("]")
        host += "]"
        if rest:
            if not rest.startswith(":"):
                raise UrlRejected(f"Invalid internal host {entry!r}")
            port = _port(rest[1:], entry)
    elif entry.count(":") == 1:
        host, raw = entry.split(":")
        port = _port(raw, entry)
    return canonical_host(host)[0], port


def _port(raw: str, entry: str) -> int:
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        raise UrlRejected(f"Invalid port in {entry!r}")
    return int(raw)


async def system_resolver(host: str, port: int) -> list[str]:
    """Resolve `host` with the operating system resolver."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def open_tcp(address: str, port: int) -> Streams:
    """Connect to an already checked IP address."""
    return await asyncio.open_connection(address, port)


class EgressProxy:
    """An HTTP forward proxy that lets traffic reach allowed destinations only.

    Plain HTTP requests are forwarded one per connection; `CONNECT` tunnels
    (HTTPS and WebSockets) are opened only to allowed hosts and ports. Refused
    requests get `403` with an `X-Egress-Policy: blocked` header, unreachable
    destinations `502` with `X-Egress-Policy: unreachable`.
    """

    def __init__(
        self,
        policy: UrlPolicy,
        *,
        connector: Connector = open_tcp,
        host: str = "127.0.0.1",
        port: int = 0,
        timeout: float = 15.0,
    ) -> None:
        self.policy = policy
        self._connect = connector
        self._host = host
        self._port = port
        self._timeout = timeout
        self._server: asyncio.Server | None = None
        self._connections: set[asyncio.StreamWriter] = set()

    @property
    def url(self) -> str:
        """The proxy URL browsers are configured with."""
        if self._server is None:
            raise RuntimeError("The egress proxy is not running")
        host, port = self._server.sockets[0].getsockname()[:2]
        return f"http://{host}:{port}"

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(
            self._handle, self._host, self._port, limit=65536
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._server is None:
            return
        self._server.close()
        for writer in list(self._connections):
            writer.close()
        await self._server.wait_closed()
        self._server = None

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._connections.add(writer)
        try:
            await self._serve(reader, writer)
        except UrlRejected as error:
            logger.warning("Egress refused: %s", error)
            await _respond(
                writer, 403, "Forbidden", f"Blocked by egress policy: {error}"
            )
        except UrlUnreachable as error:
            await _respond(writer, 502, "Bad Gateway", str(error))
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
            await _respond(writer, 400, "Bad Request", "Malformed proxy request")
        except (ConnectionError, TimeoutError):
            logger.debug("Egress connection closed early")
        finally:
            self._connections.discard(writer)
            writer.close()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), self._timeout)
        lines = head.decode("latin-1").split("\r\n")
        method, target, version = lines[0].split(" ")
        if not version.startswith("HTTP/1."):
            raise ValueError("unsupported HTTP version")
        headers = [_header(line) for line in lines[1:] if line]
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            if not port.isdigit():
                raise ValueError("CONNECT needs host:port")
            endpoint = self.policy.authority(host, int(port))
            upstream_reader, upstream = await self._open(endpoint)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await _tunnel(reader, writer, upstream_reader, upstream)
            return
        if not target.lower().startswith("http://"):
            raise ValueError("only absolute http:// targets can be proxied")
        endpoint = self.policy.endpoint(target)
        names = {name.lower() for name, _ in headers}
        if "transfer-encoding" in names:
            raise ValueError("chunked request bodies are not supported")
        length = next(
            (int(value) for name, value in headers if name.lower() == "content-length"),
            0,
        )
        if not 0 <= length <= MAX_REQUEST_BODY:
            raise ValueError("unsupported request body length")
        body = (
            await asyncio.wait_for(reader.readexactly(length), self._timeout)
            if length
            else b""
        )
        parts = urlsplit(target)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        upstream_reader, upstream = await self._open(endpoint)
        try:
            request = [f"{method} {path} HTTP/1.1", f"Host: {parts.netloc}"]
            request += [
                f"{name}: {value}"
                for name, value in headers
                if name.lower() not in _HOP_BY_HOP
                and not name.lower().startswith("proxy-")
            ]
            request.append("Connection: close")
            upstream.write("\r\n".join(request).encode("latin-1") + b"\r\n\r\n" + body)
            await upstream.drain()
            await _pipe(upstream_reader, writer)
        finally:
            upstream.close()

    async def _open(self, endpoint: Endpoint) -> Streams:
        # Resolve again at connect time and connect only to a checked address,
        # so a rebinding DNS answer cannot redirect the connection.
        addresses = await self.policy.resolve(endpoint)
        for address in addresses:
            try:
                return await asyncio.wait_for(
                    self._connect(str(address), endpoint.port), self._timeout
                )
            except (OSError, TimeoutError):
                continue
        raise UrlUnreachable(f"{endpoint.host}:{endpoint.port} is unreachable")


def _header(line: str) -> tuple[str, str]:
    name, separator, value = line.partition(":")
    if not separator or not name or name != name.strip():
        raise ValueError("malformed header")
    return name, value.strip()


async def _respond(
    writer: asyncio.StreamWriter, status: int, reason: str, detail: str
) -> None:
    if writer.is_closing():
        return
    body = detail.encode("utf-8")
    head = (
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n"
    )
    if status in _OUTCOMES:
        head += f"{BLOCKED_HEADER}: {_OUTCOMES[status]}\r\n"
    writer.write(head.encode("latin-1") + b"\r\n" + body)
    try:
        await writer.drain()
    except ConnectionError:
        logger.debug("Egress client left before the response")


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def _tunnel(
    client_reader: asyncio.StreamReader,
    client: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader,
    upstream: asyncio.StreamWriter,
) -> None:
    tasks = {
        asyncio.create_task(_pipe(client_reader, upstream)),
        asyncio.create_task(_pipe(upstream_reader, client)),
    }
    try:
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in pending:
            task.cancel()
        for task in tasks:
            if not task.cancelled() and task.done() and task.exception() is not None:
                logger.debug(
                    "Egress tunnel closed: %s", type(task.exception()).__name__
                )
    finally:
        for task in tasks:
            task.cancel()
        upstream.close()


class ProxiedProbe:
    """Requests a URL through the egress proxy and reports its redirect target."""

    def __init__(self, proxy_url: str, *, timeout: float = 15.0) -> None:
        self._proxy_url = proxy_url
        self._timeout = timeout

    async def __call__(self, url: str) -> str | None:
        """Return the `Location` of a redirect response, or None."""
        try:
            async with (
                httpx.AsyncClient(
                    proxy=self._proxy_url,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=self._timeout,
                ) as client,
                client.stream("GET", url) as response,
            ):
                outcome = response.headers.get(BLOCKED_HEADER)
                if outcome == "blocked":
                    raise UrlRejected("The egress proxy refused the URL")
                if outcome == "unreachable":
                    raise UrlUnreachable("The egress proxy could not reach the URL")
                if response.is_redirect:
                    return response.headers["location"]
                return None
        except httpx.HTTPError as error:
            raise UrlUnreachable(type(error).__name__) from error
