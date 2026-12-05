"""The bundled demo: a small sample server and the fixed checks run against it.

- `fixture_server`: builds a sample MCP server with two tools, `get_route` and
  `get_distance_matrix`. In the faulty version the matrix tool returns kilometres
  in place of metres.
- `collect_route_observations`: calls both tools for the fixed pairs of places and
  records each result. After the first pair it decides whether to check the second one.
- `is_local_model_name`: checks that the model name looks like a local Ollama model.
- `ollama_follow_up`: asks a local Ollama model for a yes/no on doing the second
  comparison.
- `route_finding`: compares the recorded distances and reports a finding only when two
  different pairs disagree.
"""
import asyncio
import json
import math
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal, TypedDict

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP

from .mcp_client import quiet_transport_logging


PAIRS = {("A", "B"): 5200, ("C", "D"): 8700}
LOCAL_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?(?::[A-Za-z0-9][A-Za-z0-9._-]*)?")


class Distance(TypedDict):
    """Reply of the sample tools: one distance value, `distance_meters`."""
    distance_meters: float


def fixture_server(clean: bool) -> FastMCP:
    server = FastMCP("route-units", stateless_http=True, json_response=True)

    @server.tool()
    def get_route(origin: str, destination: str, mode: Literal["driving"]) -> Distance:
        """Return synthetic route distance in meters."""
        return {"distance_meters": PAIRS[origin, destination]}

    @server.tool()
    def get_distance_matrix(origin: str, destination: str, mode: Literal["driving"]) -> Distance:
        """Return synthetic matrix distance in meters for the same driving request."""
        meters = PAIRS[origin, destination]
        return {"distance_meters": meters if clean else meters / 1000}

    return server


async def collect_route_observations(clean: bool, model: str | None, observations: list[dict],
                                     record: Callable[[dict], None]) -> str:
    """Run only the fixed fixture calls through the SDK and return the protocol version."""
    server = fixture_server(clean)
    quiet_transport_logging()
    transport = httpx.ASGITransport(app=server.streamable_http_app())
    url = "http://127.0.0.1:8000/mcp"
    async with server.session_manager.run(), httpx.AsyncClient(
        transport=transport, trust_env=False, follow_redirects=False,
    ) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                async with asyncio.timeout(15):
                    initialized = await session.initialize()
                    catalog = await session.list_tools()
                    if {tool.name for tool in catalog.tools} != {"get_route", "get_distance_matrix"}:
                        raise FixtureModelError("FIXTURE_CATALOG_INVALID")
                for origin, destination in PAIRS:
                    arguments = {"origin": origin, "destination": destination, "mode": "driving"}
                    for tool in ("get_route", "get_distance_matrix"):
                        start = time.monotonic()
                        async with asyncio.timeout(15):
                            reply = await session.call_tool(tool, arguments)
                        if reply.isError or reply.structuredContent is None:
                            raise FixtureModelError("FIXTURE_TOOL_FAILED")
                        distance = reply.structuredContent.get("distance_meters")
                        if (reply.structuredContent.keys() != {"distance_meters"}
                                or type(distance) not in {int, float} or not math.isfinite(distance)):
                            raise FixtureModelError("FIXTURE_OUTPUT_INVALID")
                        sequence = len(observations) + 1
                        observation = {
                            "id": f"E{sequence:03}",
                            "sequence": sequence,
                            "timestamp": datetime.now(UTC).isoformat(),
                            "duration_ms": round((time.monotonic() - start) * 1000, 3),
                            "tool": tool,
                            "arguments": arguments,
                            "result": reply.structuredContent,
                            "status": "ok",
                            "truncated": False,
                        }
                        record(observation)
                        observations.append(observation)
                    if len(observations) == 2:
                        if model:
                            follow_up = await ollama_follow_up(model, observations)
                        else:
                            follow_up = observations[0]["result"] != observations[1]["result"]
                        if not follow_up:
                            break
    return initialized.protocolVersion


class FixtureModelError(ValueError):
    pass


def is_local_model_name(model: str) -> bool:
    return len(model) <= 128 and bool(LOCAL_MODEL_NAME.fullmatch(model)) and "cloud" not in model.lower()


async def ollama_follow_up(model: str, observations: list[dict], *, transport=None) -> bool:
    """Choose between stopping and one predefined comparison using synthetic data."""
    if not is_local_model_name(model):
        raise FixtureModelError("Supply an installed local Ollama model.")
    schema = {
        "type": "object",
        "properties": {"follow_up": {"type": "boolean"}},
        "required": ["follow_up"],
        "additionalProperties": False,
    }
    body = {
        "model": model,
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "num_predict": 64},
        "messages": [{
            "role": "system",
            "content": ("You choose whether to compare another synthetic routing pair. "
                        "For a mismatch, return {\"follow_up\":true}. For a match, return "
                        "{\"follow_up\":false}. Output exactly one JSON object."),
        }, {
            "role": "user", "content": json.dumps({
                "observed_distances_meters": [item["result"]["distance_meters"] for item in observations],
                "comparison": "match" if observations[0]["result"] == observations[-1]["result"] else "mismatch",
            }),
        }],
    }
    try:
        async with asyncio.timeout(60), httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=60, transport=transport,
        ) as client:
            async with client.stream("POST", "http://127.0.0.1:11434/api/chat", json=body) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    if len(data) + len(chunk) > 65536:
                        raise FixtureModelError("OLLAMA_RESPONSE_TOO_LARGE")
                    data.extend(chunk)
        envelope = json.loads(data)
        pairs = json.loads(envelope["message"]["content"], object_pairs_hook=list)
        if envelope.get("done") is not True or pairs not in ([('follow_up', True)], [('follow_up', False)]):
            raise FixtureModelError("OLLAMA_INVALID_DECISION")
        decision = pairs[0][1]
        if type(decision) is not bool:
            raise FixtureModelError("OLLAMA_INVALID_DECISION")
        return decision
    except (TimeoutError, httpx.TimeoutException):
        raise FixtureModelError("OLLAMA_TIMEOUT") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, FixtureModelError):
            raise
        raise FixtureModelError("OLLAMA_REQUEST_FAILED") from None


def route_finding(observations: list[dict]) -> dict | None:
    checks = []
    compared_pairs = set()
    for route, matrix in zip(observations[::2], observations[1::2]):
        if (route["tool"] != "get_route" or matrix["tool"] != "get_distance_matrix"
                or route["status"] != "ok" or matrix["status"] != "ok"
                or route["truncated"] or matrix["truncated"]
                or route["arguments"] != matrix["arguments"]):
            continue
        args = route["arguments"]
        pair = args["origin"], args["destination"]
        if pair not in PAIRS or args["mode"] != "driving" or pair in compared_pairs:
            continue
        compared_pairs.add(pair)
        if route["result"]["distance_meters"] == matrix["result"]["distance_meters"]:
            continue
        checks.append({
            "id": f"C{len(checks) + 1:03}",
            "rule": "matched-distance-meters",
            "applicable": True,
            "passed": False,
            "evidence_ids": [route["id"], matrix["id"]],
        })
    if len(checks) < 2:
        return None
    evidence_ids = [evidence_id for check in checks for evidence_id in check["evidence_ids"]]
    return {
        "id": "F001",
        "title": "Distance matrix violates the shared meter invariant",
        "classification": "CONFIRMED_CONTRACT_FAILURE",
        "severity": "medium",
        "expected": "The route and matrix return the same distance in meters for matched inputs.",
        "observed": "The distances differ for two matched driving requests.",
        "expected_basis": {
            "source_type": "fixture_rule",
            "source_id": "route-units-v1",
            "pointer": "matched-distance-meters",
            "check_ids": [check["id"] for check in checks],
        },
        "checks": checks,
        "evidence_ids": evidence_ids,
        "hypothesis": "The matrix may return kilometers as meters.",
        "reproduction": {
            "status": "REPLAYABLE",
            "evidence_ids": evidence_ids,
            "instructions": "Repeat the bundled faulty synthetic fixture.",
        },
    }
