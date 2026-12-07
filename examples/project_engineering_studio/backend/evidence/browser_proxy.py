"""Connection-time outbound policy for the Evidence Lab Chromium process.

Every destination is checked where the connection is made: the proxy
resolves the host once, requires every resolved address to be public (after
unwrapping IPv4 addresses embedded in IPv6 ones), and connects to the checked
numeric address. Each plain-HTTP connection carries exactly one request, so a
client cannot pipeline or keep-alive a second request to a host that was never
checked. Tunnels are allowed only to port 443 and plain HTTP only to port 80;
`target-site` is reachable only at its approved private address on port 80.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import socket
from urllib.parse import SplitResult, urlsplit

MAX_HEADERS = 65536
MAX_REQUEST_BODY = 10_000_000
UNSAFE_TOOL = "browser_run_code_unsafe"
TUNNEL_PORT = 443
HTTP_PORT = 80
_NAT64_NETWORKS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
)
# Request headers the proxy owns: framing, connection management, and proxy
# credentials are never forwarded from the browser.
_PROXY_OWNED_HEADERS = frozenset(
    {
        b"connection",
        b"content-length",
        b"host",
        b"keep-alive",
        b"proxy-authenticate",
        b"proxy-authorization",
        b"proxy-connection",
        b"te",
        b"trailer",
        b"transfer-encoding",
        b"upgrade",
    }
)


def _embedded_ipv4(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses an IPv6 address can route to (mapped, 6to4, Teredo, NAT64)."""
    if isinstance(ip, ipaddress.IPv4Address):
        return []
    embedded = [ip.ipv4_mapped, ip.sixtofour]
    if ip.teredo is not None:
        embedded.extend(ip.teredo)
    if any(ip in network for network in _NAT64_NETWORKS):
        embedded.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return [address for address in embedded if address is not None]


def is_public_address(address: str) -> bool:
    """Whether `address`, and every IPv4 address it embeds, is globally routable."""
    ip = ipaddress.ip_address(address)
    return ip.is_global and all(embedded.is_global for embedded in _embedded_ipv4(ip))


def permitted_address(
    host: str, address: str, port: int, approved_targets: frozenset[str]
) -> bool:
    if host.lower().rstrip(".") == "target-site":
        ip = ipaddress.ip_address(address)
        return (
            port == HTTP_PORT
            and address in approved_targets
            and ip.is_private
            and not (ip.is_loopback or ip.is_link_local)
        )
    return port in {HTTP_PORT, TUNNEL_PORT} and is_public_address(address)


async def connect_target(
    host: str, port: int, approved_targets: frozenset[str] = frozenset()
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if not host or not 1 <= port <= 65535:
        raise ValueError("invalid destination")
    if host.lower().rstrip(".") == "target-site" and port != HTTP_PORT:
        raise ValueError("target-site is approved only on port 80")
    try:
        addresses = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError("destination cannot be resolved") from exc
    candidates = {item[4][0] for item in addresses}
    if not candidates or any(
        not permitted_address(host, address, port, approved_targets)
        for address in candidates
    ):
        raise ValueError("destination is not permitted")
    last_error: OSError | None = None
    for address in candidates:
        try:
            # Connect to the checked numeric peer, never resolve the hostname again.
            reader, writer = await asyncio.open_connection(address, port)
            peer = writer.get_extra_info("peername")
            if peer is None or peer[0] != address:
                writer.close()
                await writer.wait_closed()
                raise ValueError("connected peer differs from approved address")
            return reader, writer
        except OSError as exc:
            last_error = exc
    raise ConnectionError("approved destination could not be connected") from last_error


async def _relay(
    source: asyncio.StreamReader, destination: asyncio.StreamWriter
) -> None:
    try:
        while data := await source.read(65536):
            destination.write(data)
            await destination.drain()
    finally:
        if destination.can_write_eof():
            destination.write_eof()


def _forwarded_request(
    method: str, parsed: SplitResult, header_lines: list[bytes]
) -> tuple[bytes, int]:
    """The origin-form request to send upstream and its body length.

    The browser's framing and connection headers are dropped and replaced:
    `Host` names the checked authority, the body length comes from a single
    `Content-Length`, and the upstream connection closes after one response.
    """
    lengths: set[bytes] = set()
    connection_tokens: set[bytes] = set()
    kept: list[tuple[bytes, bytes]] = []
    for line in header_lines:
        name, separator, value = line.partition(b":")
        if not separator or not name or name != name.strip() or b" " in name:
            raise ValueError("malformed request header")
        lowered = name.lower()
        value = value.strip()
        if lowered == b"transfer-encoding":
            raise ValueError("chunked request bodies are not supported")
        if lowered == b"content-length":
            lengths.add(value)
        elif lowered == b"connection":
            connection_tokens.update(
                token.strip().lower() for token in value.split(b",")
            )
        kept.append((lowered, line))
    if len(lengths) > 1 or any(not value.isdigit() for value in lengths):
        raise ValueError("invalid Content-Length")
    body_length = int(next(iter(lengths))) if lengths else 0
    if body_length > MAX_REQUEST_BODY:
        raise ValueError("request body too large")
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    lines = [
        f"{method} {path} HTTP/1.1".encode("ascii"),
        b"Host: " + parsed.netloc.encode("ascii"),
        *(
            line
            for lowered, line in kept
            if lowered not in _PROXY_OWNED_HEADERS and lowered not in connection_tokens
        ),
    ]
    if lengths:
        lines.append(f"Content-Length: {body_length}".encode("ascii"))
    lines.append(b"Connection: close")
    return b"\r\n".join(lines) + b"\r\n\r\n", body_length


async def handle_proxy(
    client: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    approved_targets: frozenset[str] = frozenset(),
) -> None:
    upstream: asyncio.StreamWriter | None = None
    try:
        headers = await client.readuntil(b"\r\n\r\n")
        if len(headers) > MAX_HEADERS:
            raise ValueError("request headers too large")
        lines = headers.split(b"\r\n")
        method, target, version = lines[0].decode("ascii").split(" ")
        if version != "HTTP/1.1" or method not in {
            "CONNECT",
            "GET",
            "HEAD",
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "OPTIONS",
        }:
            raise ValueError("unsupported proxy request")
        if method == "CONNECT":
            parsed = urlsplit("//" + target)
            if (
                parsed.username
                or parsed.password
                or not parsed.hostname
                or parsed.path
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("invalid CONNECT authority")
            port = parsed.port
            if port != TUNNEL_PORT:
                raise ValueError("tunnels are allowed only to port 443")
        else:
            parsed = urlsplit(target)
            if (
                parsed.scheme != "http"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.fragment
            ):
                raise ValueError(
                    "only unauthenticated HTTP proxy requests are supported"
                )
            port = parsed.port or HTTP_PORT
            if port != HTTP_PORT:
                raise ValueError("plain HTTP is allowed only to port 80")
            request, body_length = _forwarded_request(
                method, parsed, [line for line in lines[1:] if line]
            )
            body = await client.readexactly(body_length)
        upstream_reader, upstream = await connect_target(
            parsed.hostname, port, approved_targets
        )
        if method == "CONNECT":
            client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await client_writer.drain()
            await asyncio.gather(
                _relay(client, upstream), _relay(upstream_reader, client_writer)
            )
        else:
            # One request per connection: bytes the browser sends after it
            # (pipelined or keep-alive requests) are never relayed upstream.
            upstream.write(request + body)
            await upstream.drain()
            await _relay(upstream_reader, client_writer)
    except ConnectionError:
        client_writer.write(
            b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await client_writer.drain()
    except (
        ValueError,
        UnicodeError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
    ):
        client_writer.write(
            b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        )
        await client_writer.drain()
    finally:
        if upstream is not None:
            upstream.close()
            await upstream.wait_closed()
        client_writer.close()
        await client_writer.wait_closed()


def filter_mcp_message(
    data: bytes, pending_lists: set[str], *, from_browser: bool
) -> bytes:
    message = json.loads(data)
    if from_browser:
        if str(message.get("id")) in pending_lists:
            pending_lists.remove(str(message["id"]))
            result = message.get("result")
            if isinstance(result, dict) and isinstance(result.get("tools"), list):
                result["tools"] = [
                    item for item in result["tools"] if item.get("name") != UNSAFE_TOOL
                ]
    elif message.get("method") == "tools/list":
        pending_lists.add(str(message.get("id")))
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def blocked_mcp_call(data: bytes) -> bytes | None:
    message = json.loads(data)
    if (
        message.get("method") != "tools/call"
        or message.get("params", {}).get("name") != UNSAFE_TOOL
    ):
        return None
    return (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32602, "message": "Tool not permitted"},
            }
        ).encode()
        + b"\n"
    )


async def approved_target_addresses() -> frozenset[str]:
    try:
        resolved = await asyncio.get_running_loop().getaddrinfo(
            "target-site", 80, type=socket.SOCK_STREAM
        )
    except socket.gaierror:
        approved_targets: frozenset[str] = frozenset()
    else:
        approved_targets = frozenset(item[4][0] for item in resolved)
        if not approved_targets or any(
            not permitted_address("target-site", address, 80, approved_targets)
            for address in approved_targets
        ):
            raise RuntimeError("target-site resolved outside its approved network")
    return approved_targets


async def handle_mcp_bridge(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    approved_targets: frozenset[str],
    token: str,
) -> None:
    child: asyncio.subprocess.Process | None = None
    try:
        supplied = await asyncio.wait_for(reader.readline(), timeout=5)
        if len(supplied) > 4096 or not hmac.compare_digest(
            supplied.rstrip(b"\r\n"), token.encode()
        ):
            return
        server = await asyncio.start_server(
            lambda proxy_reader, proxy_writer: handle_proxy(
                proxy_reader, proxy_writer, approved_targets
            ),
            "127.0.0.1",
            0,
            limit=MAX_HEADERS,
        )
        port = server.sockets[0].getsockname()[1]
        env = os.environ.copy()
        env.pop("BROWSER_BRIDGE_TOKEN", None)
        env["EVIDENCE_BROWSER_PROXY"] = f"http://127.0.0.1:{port}"
        async with server:
            child = await asyncio.create_subprocess_exec(
                "node",
                "/opt/browser/node_modules/@playwright/mcp/cli.js",
                "--headless",
                "--isolated",
                "--block-service-workers",
                "--no-webmcp",
                "--executable-path",
                "/usr/local/bin/agloom-chromium",
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
            )
            assert child.stdin is not None
            assert child.stdout is not None
            pending_lists: set[str] = set()

            async def forward_requests() -> None:
                while line := await reader.readline():
                    if response := blocked_mcp_call(line):
                        writer.write(response)
                        await writer.drain()
                        continue
                    child.stdin.write(
                        filter_mcp_message(line, pending_lists, from_browser=False)
                    )
                    await child.stdin.drain()
                child.stdin.close()

            async def forward_responses() -> None:
                while line := await child.stdout.readline():
                    writer.write(
                        filter_mcp_message(line, pending_lists, from_browser=True)
                    )
                    await writer.drain()

            request_task = asyncio.create_task(forward_requests())
            response_task = asyncio.create_task(forward_responses())
            child_task = asyncio.create_task(child.wait())
            done, _ = await asyncio.wait(
                {request_task, child_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if request_task in done:
                request_task.result()
            if child_task not in done:
                child.terminate()
            await child_task
            await response_task
    except (TimeoutError, ConnectionError, json.JSONDecodeError):
        pass
    finally:
        if child is not None and child.returncode is None:
            child.kill()
            await child.wait()
        writer.close()
        await writer.wait_closed()


async def serve_mcp() -> int:
    token = os.environ.get("BROWSER_BRIDGE_TOKEN", "")
    if len(token) < 32:
        raise RuntimeError("BROWSER_BRIDGE_TOKEN must contain at least 32 characters")
    approved_targets = await approved_target_addresses()
    server = await asyncio.start_server(
        lambda reader, writer: handle_mcp_bridge(
            reader, writer, approved_targets, token
        ),
        "0.0.0.0",
        8931,
        limit=MAX_HEADERS,
    )
    async with server:
        await server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(serve_mcp()))
