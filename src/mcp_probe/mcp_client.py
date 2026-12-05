"""Safe connection to the MCP server and reading of its tool list.

- `secret_patterns`: prepares the different forms (plain, hex, URL-encoded, base64) in
  which a credential could show up, so that leaks can be caught.
- `DiscoveryGuard`: watches every request and response. `request` allows only the
  configured address, `response` rejects redirects, login failures and compressed
  replies, `scan` looks for secrets and `error` remembers the first failure code.
- `InspectedStream`: reads a response body within the size limit and scans it.
- `RejectCookies.set_ok`: refuses all cookies.
- `pin_localhost`: makes sure `localhost` really points to this machine only.
- `transport_guard`: builds the credential headers and the guard together.
- `open_session`: opens the guarded MCP session.
- `read_catalog`: lists all the tools page by page, without calling any tool.
- `scan_catalog`: converts the tool list to text and fails if it contains a secret.
- `discover_tools`: does the complete discovery under one time limit.
- `failure_code`: converts any error into a fixed, safe code.
- `quiet_transport_logging`: switches off the noisy logs of the HTTP and MCP libraries.
"""
import asyncio
import base64
import ipaddress
import json
import logging
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import quote, quote_plus

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .auth import transport_headers
from .config import Configuration


MAX_PAYLOAD = 1024 * 1024
MAX_PAGES = 64
MAX_TOOLS = 512


class DiscoveryError(ValueError):
    pass


class RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


def secret_patterns(headers: dict[str, str]) -> set[bytes]:
    patterns = set()
    for name, value in headers.items():
        if name == "Authorization":
            value = value.removeprefix("Bearer ")
        for variant in {value, value.lower(), value.upper()}:
            data = variant.encode()
            patterns.update({data, data.hex().encode(), data.hex().upper().encode()})
            patterns.update({quote(variant, safe="").encode(), quote_plus(variant, safe="").encode()})
            for encode in (base64.b64encode, base64.urlsafe_b64encode):
                patterns.add(encode(data).rstrip(b"="))
    return patterns


class InspectedStream(httpx.AsyncByteStream):
    def __init__(self, stream, guard):
        self.stream = stream
        self.guard = guard

    async def __aiter__(self):
        payload = bytearray()
        async for chunk in self.stream:
            if len(payload) + len(chunk) > MAX_PAYLOAD:
                raise self.guard.error("RESPONSE_TOO_LARGE")
            payload.extend(chunk)
        self.guard.scan(payload)
        yield bytes(payload)

    async def aclose(self):
        await self.stream.aclose()


class DiscoveryGuard:
    def __init__(self, endpoint: httpx.URL, headers: dict[str, str]):
        self.endpoint = endpoint
        self.patterns = secret_patterns(headers)
        self.diagnostic = None
        self.localhost_authority = None
        self.failed = asyncio.Event()

    def error(self, code: str) -> DiscoveryError:
        if self.diagnostic is None or code == "SECRET_DETECTED":
            self.diagnostic = code
        self.failed.set()
        return DiscoveryError(code)

    def scan(self, payload: bytes | bytearray) -> None:
        if any(pattern in payload for pattern in self.patterns):
            raise self.error("SECRET_DETECTED")

    async def request(self, request: httpx.Request) -> None:
        if self.diagnostic is not None:
            raise DiscoveryError(self.diagnostic)
        if request.url != self.endpoint or request.method not in {"POST", "GET", "DELETE"}:
            raise self.error("UNEXPECTED_DESTINATION")
        request.headers.pop("Cookie", None)
        if self.localhost_authority is not None:
            request.headers["Host"] = self.localhost_authority
            request.extensions["sni_hostname"] = "localhost"
        if "Last-Event-ID" in request.headers:
            raise self.error("UNEXPECTED_RESUME")

    async def response(self, response: httpx.Response) -> None:
        encoding = response.headers.get("Content-Encoding", "identity").lower()
        if response.status_code in {301, 302, 303, 307, 308}:
            await response.aclose()
            raise self.error("REDIRECT_REJECTED")
        if response.status_code in {401, 403}:
            code = "AUTH_REQUIRED_OR_INVALID" if response.status_code == 401 else "ACCESS_DENIED"
            await response.aclose()
            raise self.error(code)
        if encoding != "identity":
            await response.aclose()
            raise self.error("UNSUPPORTED_RESPONSE_ENCODING")
        try:
            for _, value in response.headers.raw:
                self.scan(value)
        except DiscoveryError:
            await response.aclose()
            raise
        if response.is_stream_consumed:
            if len(response.content) > MAX_PAYLOAD:
                raise self.error("RESPONSE_TOO_LARGE")
            self.scan(response.content)
        else:
            response.stream = InspectedStream(response.stream, self)


async def pin_localhost(target: httpx.URL) -> tuple[httpx.URL, str | None]:
    if target.host != "localhost":
        return target, None
    port = target.port or (443 if target.scheme == "https" else 80)
    try:
        records = await asyncio.get_running_loop().getaddrinfo("localhost", port, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(record[4][0]) for record in records]
    except (OSError, ValueError):
        raise DiscoveryError("LOCALHOST_RESOLUTION_FAILED") from None
    if not addresses or any(not address.is_loopback for address in addresses):
        raise DiscoveryError("LOCALHOST_NOT_LOOPBACK")
    address = next((address for address in addresses if address.version == 4), addresses[0])
    return target.copy_with(host=str(address)), target.netloc.decode("ascii")


def failure_code(exc: BaseException, guard: DiscoveryGuard, default: str = "DISCOVERY_FAILED") -> str:
    """Reduce any transport or SDK failure to a fixed sanitized diagnostic."""
    leaf = exc
    while isinstance(leaf, BaseExceptionGroup) and len(leaf.exceptions) == 1:
        leaf = leaf.exceptions[0]
    return guard.diagnostic or (str(leaf) if isinstance(leaf, DiscoveryError) else default)


def transport_guard(settings: Configuration) -> tuple[DiscoveryGuard, dict[str, str]]:
    """Resolve credentials into transport-only headers and the guard that contains them."""
    endpoint = httpx.URL(settings.server.url)
    headers = transport_headers(settings.server.auth)
    guard = DiscoveryGuard(endpoint, headers)
    guard.scan(str(endpoint).encode())
    headers["Accept-Encoding"] = "identity"
    return guard, headers


@asynccontextmanager
async def open_session(guard: DiscoveryGuard, headers: dict[str, str], *,
                       transport=None) -> AsyncIterator[ClientSession]:
    """Open an uninitialized SDK session bound to the guarded endpoint."""
    target, authority = await pin_localhost(guard.endpoint)
    guard.endpoint = target
    guard.localhost_authority = authority
    async with httpx.AsyncClient(
        headers=headers, trust_env=False, follow_redirects=False,
        cookies=CookieJar(policy=RejectCookies()), transport=transport,
        event_hooks={"request": [guard.request], "response": [guard.response]},
    ) as client:
        async with streamable_http_client(str(target), http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                yield session


async def read_catalog(session: ClientSession) -> tuple[str, list[dict]]:
    """Initialize the session and list every tool page without calling a tool."""
    initialized = await session.initialize()
    tools: dict[str, dict] = {}
    catalog_size = 0
    cursors: set[str] = set()
    cursor = None
    for _ in range(MAX_PAGES):
        page = await session.list_tools(cursor=cursor)
        for tool in page.tools:
            if tool.name in tools or len(tools) >= MAX_TOOLS:
                raise DiscoveryError("INVALID_TOOL_CATALOG")
            entry = tool.model_dump(
                mode="json", by_alias=True, exclude_none=True,
                include={"name", "description", "inputSchema", "outputSchema", "annotations"},
            )
            catalog_size += len(json.dumps(entry))
            if catalog_size > MAX_PAYLOAD:
                raise DiscoveryError("CATALOG_TOO_LARGE")
            tools[tool.name] = entry
        cursor = page.nextCursor
        if cursor is None:
            return initialized.protocolVersion, list(tools.values())
        if cursor in cursors:
            raise DiscoveryError("INVALID_DISCOVERY_CURSOR")
        cursors.add(cursor)
    raise DiscoveryError("DISCOVERY_PAGE_LIMIT")


def scan_catalog(guard: DiscoveryGuard, summary: dict) -> str:
    """Serialize the catalog and fail closed when it carries a configured secret."""
    result = json.dumps(summary, indent=2)
    if len(result) > MAX_PAYLOAD:
        raise DiscoveryError("CATALOG_TOO_LARGE")
    guard.scan(json.dumps(summary, ensure_ascii=False).encode())
    guard.scan(result.encode())
    if guard.diagnostic:
        raise DiscoveryError(guard.diagnostic)
    return result


async def discover_tools(settings: Configuration, *, transport=None) -> str:
    guard, headers = transport_guard(settings)
    try:
        async with asyncio.timeout(min(settings.discovery_timeout, settings.run_timeout)):
            async with open_session(guard, headers, transport=transport) as session:
                protocol_version, tools = await read_catalog(session)
    except TimeoutError:
        raise DiscoveryError(guard.diagnostic or "DISCOVERY_TIMEOUT") from None
    except Exception as exc:
        raise DiscoveryError(failure_code(exc, guard)) from None
    return scan_catalog(guard, {"protocol_version": protocol_version, "tools": tools})


def quiet_transport_logging() -> None:
    for name in ("mcp", "httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.handlers[:] = [logging.NullHandler()]
        logger.propagate = False
