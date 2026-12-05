"""Model adapters. A provider returns raw response text; the controller validates it.

Every provider has one method, `complete`, which takes the prompt and returns the reply.

- `Provider.complete`: the common interface that every adapter follows.
- `ScriptedProvider.complete`: gives back pre-decided replies one by one. Used in tests,
  so no real model is required.
- `OllamaProvider.complete`: sends the request to an Ollama server running on the same
  machine, limits the reply size and returns the reply text. Any failure comes out as
  a fixed `ModelError` code.
"""
import asyncio
import inspect
import json
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from .mcp_client import DiscoveryError, pin_localhost

MAX_MODEL_RESPONSE = 256 * 1024


class ModelError(Exception):
    """A fixed diagnostic; never carries provider text."""


class Provider(Protocol):
    async def complete(self, system: str, content: str, schema: dict[str, Any]) -> str: ...


class ScriptedProvider:
    """Replays fixed responses for deterministic tests; not an AI investigation.

    Each step is response text, a JSON-serializable value, an exception to raise, or a
    callable receiving the decoded request that returns (or awaits) one of those.
    """

    def __init__(self, steps: list[Any]) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    async def complete(self, system: str, content: str, schema: dict[str, Any]) -> str:
        request = json.loads(content)
        self.requests.append(request)
        if not self.steps:
            raise ModelError("LLM_FAILURE")
        step: Any = self.steps.pop(0)
        if isinstance(step, Callable):
            step = step(request)
            if inspect.isawaitable(step):
                step = await step
        if isinstance(step, BaseException):
            raise step
        return step if isinstance(step, str) else json.dumps(step)


class OllamaProvider:
    """Structured chat requests to a loopback Ollama server through its own HTTP client."""

    def __init__(self, base_url: str, model: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.base_url = httpx.URL(base_url)
        self.model = model
        self.transport = transport

    async def complete(self, system: str, content: str, schema: dict[str, Any]) -> str:
        body = {
            "model": self.model, "format": schema, "stream": False, "think": False,
            "options": {"temperature": 0, "num_predict": 1024},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        }
        try:
            target, authority = await pin_localhost(self.base_url)
            headers = {"Host": authority} if authority else {}
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=None,
                                         transport=self.transport) as client:
                async with client.stream("POST", target.join("api/chat"), json=body,
                                         headers=headers) as response:
                    if response.status_code != 200:
                        raise ModelError("LLM_FAILURE")
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(data) + len(chunk) > MAX_MODEL_RESPONSE:
                            raise ModelError("LLM_FAILURE")
                        data.extend(chunk)
            envelope = json.loads(data)
            text = envelope["message"]["content"]
            if envelope.get("done") is not True or not isinstance(text, str):
                raise ModelError("LLM_FAILURE")
            return text
        except (asyncio.CancelledError, ModelError):
            raise
        except (httpx.HTTPError, DiscoveryError, ValueError, KeyError, TypeError):
            raise ModelError("LLM_FAILURE") from None
