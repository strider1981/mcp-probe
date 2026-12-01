# MCP Probe

This development build provides MCP tool discovery, an offline routing fixture and saved-run summary inspection. See the [implementation plan](mcp-probe-implementation-plan-v0.1.2.md) for the intended v0.1 release.

## Install and test

Use Python 3.11 or later in a fresh virtual environment.

```sh
python -m pip install -e '.[test]'
python -m pytest
```

## Discover tools

```sh
mcp-probe discover --server http://127.0.0.1:8000/mcp
mcp-probe discover --server https://example.com/mcp --auth bearer --token-env MCP_PROBE_TOKEN
```

Set referenced credentials in your environment. Use `--auth headers --header-env X-Api-Key=MCP_PROBE_KEY` for an environment-backed custom header. Local discovery accepts a literal loopback address or `localhost` when it resolves exclusively to loopback. Discovery lists the catalog without making tool calls.

## Run and inspect the synthetic fixture

```sh
mcp-probe demo --scenario route-units
mcp-probe demo --scenario route-units --clean
mcp-probe report --run reports/<run-id>/run.json
```

The scripted demo calls the bundled synthetic MCP server in-process. It needs no external server or model. Each invocation prints its report directory. The faulty case exits `1` with a confirmed fixture failure. The clean case exits `0`. Offline inspection returns the saved run’s validated exit code.

With Ollama running on `127.0.0.1:11434`, add `--provider ollama --model qwen2.5:0.5b` to either demo command. The model sees the first pair of synthetic distances and their comparison result, then chooses whether to request a second predefined comparison. The fixture rule determines the finding. If the model request fails, the demo retains the first two observations and exits `3`. See the [local smoke test results](docs/ollama-smoke-test.md).

The live investigation command currently validates configuration and exits before execution.
