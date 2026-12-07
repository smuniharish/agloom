"""The outbound URL policy and the egress proxy that enforces it."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from backend.egress import (
    BLOCKED_HEADER,
    EgressProxy,
    ProxiedProbe,
    Streams,
    UrlPolicy,
    UrlRejected,
    UrlUnreachable,
    canonical_host,
)

from .support import PUBLIC_ADDRESS, FakeDns

PUBLIC_V6 = "2606:4700:4700::1111"

LOOPBACK_SPELLINGS = [
    "127.0.0.1",
    "2130706433",
    "0177.0.0.1",
    "0x7f.1",
    "0x7f000001",
    "017700000001",
    "127.1",
    "127.0.1",
    "127.0.0.1.",
    "0x7F.0.0.0x1",
    "[::ffff:127.0.0.1]",
    "[::ffff:7f00:1]",
]


@pytest.mark.parametrize("host", LOOPBACK_SPELLINGS)
def test_alternate_ipv4_spellings_name_the_address_they_denote(host: str) -> None:
    _, address = canonical_host(host)

    assert address is not None
    mapped = getattr(address, "ipv4_mapped", None)
    assert (mapped or address) == ipaddress.IPv4Address("127.0.0.1")


@pytest.mark.parametrize(
    "url",
    [
        *(f"http://{host}/" for host in LOOPBACK_SPELLINGS),
        "http://[::1]/",
        "http://[0:0:0:0:0:0:0:1]/",
        "http://0/",
        "http://0.0.0.0/",
        "http://[::]/",
        "http://10.0.0.1/",
        "http://172.16.5.4/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://2852039166/",
        "http://0xa9.0xfe.0xa9.0xfe/",
        "http://[fd00:ec2::254]/",
        "http://100.100.100.200/",
        "http://[fc00::1]/",
        "http://[fd12:3456::1]/",
        "http://[fe80::1]/",
        "http://[fec0::1]/",
        "http://224.0.0.1/",
        "http://[ff02::1]/",
        "http://240.0.0.1/",
        "http://255.255.255.255/",
        "http://198.18.0.1/",
        "http://192.0.2.1/",
        "http://[2001:db8::1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[2002:7f00:1::]/",
    ],
)
async def test_non_public_addresses_are_refused(url: str) -> None:
    dns = FakeDns()

    with pytest.raises(UrlRejected):
        await UrlPolicy(resolver=dns).check(url)
    assert dns.queries == []


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/",
        "gopher://example.com/",
        "javascript:alert(1)",
        "data:text/html,hi",
        "http://user:secret@example.com/",
        "http://example.com@127.0.0.1/",
        "http://@example.com/",
        "http://example.com\\@127.0.0.1/",
        "http://exa mple.com/",
        "http://example.com\t/",
        "http:///path",
        "http://example..com/",
        "http://256.0.0.1/",
        "http://1.2.3.4.5/",
        "http://08.0.0.1/",
        "http://[fe80::1%25eth0]/",
        "http://[::1/",
        "http://example.com:22/",
        "http://example.com:8080/",
        "http://example.com:99999/",
        "http://example.com:0/",
    ],
)
async def test_malformed_urls_schemes_credentials_and_ports_are_refused(
    url: str,
) -> None:
    dns = FakeDns({"example.com": [PUBLIC_ADDRESS]})

    with pytest.raises(UrlRejected):
        await UrlPolicy(resolver=dns).check(url)


@pytest.mark.parametrize(
    "url",
    [
        f"http://{PUBLIC_ADDRESS}/",
        f"https://[{PUBLIC_V6}]/",
        "https://example.com/",
        "HTTPS://EXAMPLE.COM.:443/path?q=1",
        "http://example.com:80/",
    ],
)
async def test_public_destinations_on_allowed_ports_are_accepted(url: str) -> None:
    policy = UrlPolicy(resolver=FakeDns({"example.com": [PUBLIC_ADDRESS]}))

    addresses = await policy.check(url)

    assert {str(address) for address in addresses} <= {PUBLIC_ADDRESS, PUBLIC_V6}


async def test_allowed_ports_are_configurable() -> None:
    policy = UrlPolicy(
        allowed_ports={8443}, resolver=FakeDns({"example.com": [PUBLIC_ADDRESS]})
    )

    await policy.check("https://example.com:8443/")
    with pytest.raises(UrlRejected, match="Port 443"):
        await policy.check("https://example.com/")


@pytest.mark.parametrize(
    "answers",
    [
        ["127.0.0.1"],
        ["10.1.2.3"],
        ["169.254.169.254"],
        ["::1"],
        ["fd00:ec2::254"],
        ["fe80::1%eth0"],
        ["::ffff:10.0.0.1"],
        [PUBLIC_ADDRESS, "192.168.0.10"],
        [PUBLIC_V6, "fc00::5"],
    ],
)
async def test_every_resolved_address_must_be_public(answers: list[str]) -> None:
    policy = UrlPolicy(resolver=FakeDns({"rebind.example": answers}))

    with pytest.raises(UrlRejected, match=r"rebind\.example"):
        await policy.check("https://rebind.example/")


async def test_unresolvable_hosts_are_unreachable() -> None:
    with pytest.raises(UrlUnreachable):
        await UrlPolicy(resolver=FakeDns()).check("https://missing.example/")


async def test_listed_internal_hosts_may_resolve_to_private_addresses() -> None:
    dns = FakeDns(
        {"target-site": ["10.89.0.5"], "other-site": ["10.89.0.6"], "127.0.0.1": []}
    )
    policy = UrlPolicy(internal_hosts=["target-site", "127.0.0.1:8080"], resolver=dns)

    await policy.check("http://target-site/changes")
    await policy.check("http://TARGET-SITE./changes")
    await policy.check("http://127.0.0.1:8080/")
    with pytest.raises(UrlRejected, match="Port 8080"):
        await policy.check("http://target-site:8080/")
    with pytest.raises(UrlRejected, match="Port 80"):
        await policy.check("http://127.0.0.1/")
    with pytest.raises(UrlRejected, match="non-public"):
        await policy.check("http://other-site/")
    with pytest.raises(UrlRejected, match="Port 8080"):
        await policy.check("http://127.0.0.2:8080/")
    # An allowlisted address matches however it is spelled.
    assert await policy.check("http://2130706433:8080/") == (
        ipaddress.IPv4Address("127.0.0.1"),
    )


@pytest.mark.parametrize("answer", ["169.254.169.254", "fe80::1", "224.0.0.1"])
async def test_internal_hosts_never_reach_metadata_or_multicast(answer: str) -> None:
    policy = UrlPolicy(
        internal_hosts=["target-site"], resolver=FakeDns({"target-site": [answer]})
    )

    with pytest.raises(UrlRejected, match="prohibited"):
        await policy.check("http://target-site/")


def redirects(hops: dict[str, str]) -> Callable[[str], Awaitable[str | None]]:
    async def probe(url: str) -> str | None:
        return hops.get(url)

    return probe


async def test_each_redirect_hop_is_checked() -> None:
    policy = UrlPolicy(
        resolver=FakeDns({"a.example": [PUBLIC_ADDRESS], "b.example": [PUBLIC_ADDRESS]})
    )
    hops = {
        "https://a.example/": "/next",
        "https://a.example/next": "https://b.example/final",
    }

    assert await policy.follow("https://a.example/", redirects(hops)) == (
        "https://b.example/final"
    )


@pytest.mark.parametrize(
    "location",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://0x7f.1/",
        "https://internal.example/",
        "http://a.example:6379/",
        "file:///etc/passwd",
    ],
)
async def test_redirects_to_refused_destinations_are_refused(location: str) -> None:
    policy = UrlPolicy(
        resolver=FakeDns(
            {"a.example": [PUBLIC_ADDRESS], "internal.example": ["10.0.0.7"]}
        )
    )

    with pytest.raises(UrlRejected):
        await policy.follow(
            "https://a.example/", redirects({"https://a.example/": location})
        )


async def test_redirect_chains_are_limited() -> None:
    policy = UrlPolicy(
        max_redirects=2, resolver=FakeDns({"a.example": [PUBLIC_ADDRESS]})
    )

    async def forever(url: str) -> str:
        return f"{url}x"

    with pytest.raises(UrlRejected, match="More than 2 redirects"):
        await policy.follow("https://a.example/", forever)


class Upstream:
    """A local HTTP server standing in for a public site."""

    def __init__(self, response: bytes) -> None:
        self.response = response
        self.requests: list[bytes] = []
        self.server: asyncio.Server | None = None

    @property
    def port(self) -> int:
        assert self.server is not None
        return self.server.sockets[0].getsockname()[1]

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        self.requests.append(head)
        if head.startswith(b"TUNNEL"):
            writer.write(b"tunnelled:" + head)
        else:
            writer.write(self.response)
        await writer.drain()
        writer.close()


class Connector:
    """Records the pinned addresses the proxy connects to; reaches `upstream`."""

    def __init__(self, upstream: Upstream) -> None:
        self.upstream = upstream
        self.connected: list[tuple[str, int]] = []

    async def __call__(self, address: str, port: int) -> Streams:
        self.connected.append((address, port))
        return await asyncio.open_connection("127.0.0.1", self.upstream.port)


OK = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello"


@pytest.fixture
async def upstream() -> AsyncIterator[Upstream]:
    site = Upstream(OK)
    site.server = await asyncio.start_server(site.handle, "127.0.0.1", 0)
    async with site.server:
        yield site


def proxy_for(dns: FakeDns, upstream: Upstream) -> tuple[EgressProxy, Connector]:
    connector = Connector(upstream)
    return EgressProxy(UrlPolicy(resolver=dns), connector=connector), connector


async def raw(proxy: EgressProxy, request: bytes) -> bytes:
    host, port = proxy.url.removeprefix("http://").split(":")
    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(request)
    await writer.drain()
    response = await reader.read()
    writer.close()
    return response


async def test_proxy_forwards_allowed_requests_to_the_checked_address(
    upstream: Upstream,
) -> None:
    proxy, connector = proxy_for(FakeDns({"site.example": [PUBLIC_ADDRESS]}), upstream)
    async with (
        proxy,
        httpx.AsyncClient(proxy=proxy.url, trust_env=False) as client,
    ):
        response = await client.get(
            "http://site.example/page?q=1",
            headers={"Proxy-Authorization": "Basic c2VjcmV0"},
        )

    assert response.status_code == 200
    assert response.text == "hello"
    assert connector.connected == [(PUBLIC_ADDRESS, 80)]
    [request] = upstream.requests
    assert request.startswith(b"GET /page?q=1 HTTP/1.1\r\nHost: site.example\r\n")
    assert b"Proxy-Authorization" not in request


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://2130706433/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://private.example/",
        "http://site.example:8080/",
    ],
)
async def test_proxy_refuses_requests_to_refused_destinations(
    upstream: Upstream, url: str
) -> None:
    dns = FakeDns({"site.example": [PUBLIC_ADDRESS], "private.example": ["10.0.0.9"]})
    proxy, connector = proxy_for(dns, upstream)
    async with (
        proxy,
        httpx.AsyncClient(proxy=proxy.url, trust_env=False) as client,
    ):
        response = await client.get(url)

    assert response.status_code == 403
    assert response.headers[BLOCKED_HEADER] == "blocked"
    assert connector.connected == []
    assert upstream.requests == []


@pytest.mark.parametrize(
    "authority",
    [
        "169.254.169.254:443",
        "127.0.0.1:443",
        "[::1]:443",
        "0x7f.1:443",
        "private.example:443",
        "site.example:22",
    ],
)
async def test_proxy_refuses_tunnels_to_refused_destinations(
    upstream: Upstream, authority: str
) -> None:
    dns = FakeDns({"site.example": [PUBLIC_ADDRESS], "private.example": ["10.0.0.9"]})
    proxy, connector = proxy_for(dns, upstream)
    async with proxy:
        response = await raw(
            proxy, f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode()
        )

    assert response.startswith(b"HTTP/1.1 403 Forbidden")
    assert b"X-Egress-Policy: blocked" in response
    assert connector.connected == []


async def test_proxy_tunnels_to_allowed_destinations(upstream: Upstream) -> None:
    proxy, connector = proxy_for(FakeDns({"site.example": [PUBLIC_V6]}), upstream)
    async with proxy:
        response = await raw(
            proxy,
            b"CONNECT site.example:443 HTTP/1.1\r\n\r\nTUNNEL bytes\r\n\r\n",
        )

    assert response.startswith(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    assert response.endswith(b"tunnelled:TUNNEL bytes\r\n\r\n")
    assert connector.connected == [(PUBLIC_V6, 443)]


async def test_dns_rebinding_after_the_check_is_refused_at_connect_time(
    upstream: Upstream,
) -> None:
    class Rebinding(FakeDns):
        async def __call__(self, host: str, port: int) -> list[str]:
            answer = await super().__call__(host, port)
            self.answers[host] = ["127.0.0.1"]
            return answer

    dns = Rebinding({"rebind.example": [PUBLIC_ADDRESS]})
    proxy, connector = proxy_for(dns, upstream)
    async with (
        proxy,
        httpx.AsyncClient(proxy=proxy.url, trust_env=False) as client,
    ):
        await proxy.policy.check("http://rebind.example/")
        response = await client.get("http://rebind.example/")

    assert response.status_code == 403
    assert dns.queries == ["rebind.example", "rebind.example"]
    assert connector.connected == []


@pytest.mark.parametrize(
    "request_bytes",
    [
        b"GET /relative HTTP/1.1\r\nHost: site.example\r\n\r\n",
        b"GET http://site.example/ SPDY/3\r\n\r\n",
        b"NONSENSE\r\n\r\n",
        b"CONNECT site.example HTTP/1.1\r\n\r\n",
        b"POST http://site.example/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
        b"GET http://site.example/ HTTP/1.1\r\nBad Header\r\n\r\n",
    ],
)
async def test_proxy_answers_malformed_requests_with_400(
    upstream: Upstream, request_bytes: bytes
) -> None:
    proxy, connector = proxy_for(FakeDns({"site.example": [PUBLIC_ADDRESS]}), upstream)
    async with proxy:
        response = await raw(proxy, request_bytes)

    assert response.startswith(b"HTTP/1.1 400 Bad Request")
    assert connector.connected == []


async def test_probe_reports_redirects_and_refusals_through_the_proxy(
    upstream: Upstream,
) -> None:
    upstream.response = (
        b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/latest/\r\n"
        b"Content-Length: 0\r\nConnection: close\r\n\r\n"
    )
    proxy, _ = proxy_for(FakeDns({"site.example": [PUBLIC_ADDRESS]}), upstream)
    async with proxy:
        probe = ProxiedProbe(proxy.url)
        location = await probe("http://site.example/")
        with pytest.raises(UrlRejected, match="refused"):
            await probe("http://10.0.0.1/")
        with pytest.raises(UrlRejected, match=r"prohibited|non-public"):
            await proxy.policy.follow("http://site.example/", probe)

    assert location == "http://169.254.169.254/latest/"


async def test_proxy_reports_unreachable_destinations(upstream: Upstream) -> None:
    async def refuse(address: str, port: int) -> Streams:
        raise ConnectionRefusedError(address, port)

    proxy = EgressProxy(
        UrlPolicy(resolver=FakeDns({"down.example": [PUBLIC_ADDRESS]})),
        connector=refuse,
    )
    async with proxy:
        response = await raw(proxy, b"GET http://down.example/ HTTP/1.1\r\n\r\n")
        with pytest.raises(UrlUnreachable):
            await ProxiedProbe(proxy.url)("http://missing.example/")
        with pytest.raises(UrlUnreachable):
            await ProxiedProbe(proxy.url)("http://down.example/")

    assert response.startswith(b"HTTP/1.1 502 Bad Gateway")
    assert b"X-Egress-Policy: unreachable" in response
