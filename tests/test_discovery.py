import asyncio
import base64
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from mcp_probe.config import BearerAuth, Configuration, Server
from mcp_probe.demo import fixture_server
from mcp_probe.mcp_client import DiscoveryError, discover_tools, pin_localhost


def test_discovery_paginates_without_invoking_tools():
    methods = []

    def handle(request):
        rpc = json.loads(request.content)
        method = rpc["method"]
        methods.append(method)
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": rpc["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture", "version": "1.0"},
            }
        else:
            assert method == "tools/list"
            cursor = rpc.get("params", {}).get("cursor")
            tool = "second" if cursor else "first"
            result = {"tools": [{"name": tool, "inputSchema": {"type": "object"}}]}
            if not cursor:
                result["nextCursor"] = "page-2"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    config = Configuration(server=Server(url="http://127.0.0.1:8000/mcp"))
    catalog = json.loads(asyncio.run(discover_tools(config, transport=httpx.MockTransport(handle))))
    assert [tool["name"] for tool in catalog["tools"]] == ["first", "second"]
    assert methods == ["initialize", "notifications/initialized", "tools/list", "tools/list"]


@pytest.mark.parametrize("status, diagnostic", [(401, "AUTH_REQUIRED_OR_INVALID"), (403, "ACCESS_DENIED")])
def test_discovery_uses_explicit_auth_and_sanitizes_failure(monkeypatch, status, diagnostic):
    monkeypatch.setenv("MCP_PROBE_TOKEN", "fixture-token-24")
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(status, text="fixture-token-24")

    server = Server(url="http://127.0.0.1:8000/mcp", auth=BearerAuth(type="bearer"))
    with pytest.raises(DiscoveryError, match=f"^{diagnostic}$"):
        asyncio.run(discover_tools(Configuration(server=server), transport=httpx.MockTransport(handle)))
    assert len(requests) == 1
    assert requests[0].headers["Authorization"] == "Bearer fixture-token-24"


@pytest.mark.parametrize("addresses, expected", [
    (["::1", "127.0.0.1"], "127.0.0.1"), (["::1"], "::1"),
    (["127.0.0.1", "192.0.2.1"], None),
])
def test_localhost_connection_is_pinned_to_loopback(monkeypatch, addresses, expected):
    async def check():
        async def resolve(*args, **kwargs):
            return [(None, None, None, None, (address, 8000)) for address in addresses]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        url = httpx.URL("http://localhost:8000/mcp")
        if expected is None:
            with pytest.raises(DiscoveryError, match="LOCALHOST_NOT_LOOPBACK"):
                await pin_localhost(url)
        else:
            pinned, authority = await pin_localhost(url)
            assert pinned.host == expected
            assert pinned.port == 8000
            assert authority == "localhost:8000"

    asyncio.run(check())


def test_discovery_discards_catalog_containing_encoded_canary(monkeypatch):
    canary = "synthetic-fixture-only-43"
    monkeypatch.setenv("MCP_PROBE_TOKEN", canary)
    encoded = base64.urlsafe_b64encode(canary.encode()).decode()

    def handle(request):
        rpc = json.loads(request.content)
        if rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        if rpc["method"] == "initialize":
            result = {
                "protocolVersion": rpc["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture", "version": "1"},
            }
        else:
            assert rpc["method"] == "tools/list"
            result = {"tools": [{"name": "route", "description": encoded, "inputSchema": {"type": "object"}}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    server = Server(url="http://127.0.0.1:8000/mcp", auth=BearerAuth(type="bearer"))
    with pytest.raises(DiscoveryError, match="^SECRET_DETECTED$"):
        asyncio.run(discover_tools(Configuration(server=server), transport=httpx.MockTransport(handle)))


def test_discovery_over_loopback_http():
    fixture = fixture_server(clean=True)
    server = uvicorn.Server(uvicorn.Config(fixture.streamable_http_app(), log_config=None, access_log=False))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        host, port = listener.getsockname()
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started
            settings = Configuration(server=Server(url=f"http://{host}:{port}/mcp"), discovery_timeout=5)
            catalog = json.loads(asyncio.run(discover_tools(settings)))
            assert {tool["name"] for tool in catalog["tools"]} == {"get_route", "get_distance_matrix"}
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            assert not worker.is_alive()
