# MCP Probe

This development build provides MCP tool discovery, model-directed live investigation, an offline routing fixture and saved-run inspection. See the [implementation plan](mcp-probe-implementation-plan-v0.1.2.md) for the intended v0.1 release.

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

## Investigate a server

```sh
mcp-probe run \
  --server https://example.com/mcp --auth headers --header-env X-Api-Key=MCP_PROBE_KEY \
  --objective "Check that the route and matrix tools report consistent distances" \
  --allow-tool get_route --allow-tool get_distance_matrix \
  --model qwen3:8b --max-calls 20 --output reports/route-check
mcp-probe report --run reports/route-check/run.json
```

`run` needs a local Ollama server and a downloaded model. It discovers the catalog, asks the model for a plan, then executes one model-chosen action at a time: `call_tool`, `record_finding` or `finish`. Only allowlisted tools are callable, and only with arguments that pass the tool's input schema; everything else is logged as a denial and never sent. Allowlist read-only tools you have reviewed yourself: annotations are advisory.

The run directory holds `run.json`, `evidence.jsonl`, `report.json` and `report.md`. `--output` must name a directory that does not exist yet; without it a unique directory is created under `reports/`. Progress goes to stderr and the directory path to stdout.

The controller, not the model, classifies findings. A finding is confirmed only when it cites a failed output-schema check on its own evidence. Every other finding is an advisory model interpretation, and an unsupported confirmation is downgraded.

| Exit | Meaning |
|---|---|
| `0` | Completed, no confirmed failure. This does not certify the server. |
| `1` | Completed with a confirmed failure. |
| `2` | Configuration, connection, discovery or allowlist error before the model was involved. No report is written. |
| `3` | Incomplete: a budget, deadline, repeated call, invalid model output, transport or auth failure, detected secret or interrupt stopped the run. The partial report keeps its findings. |

Result quality depends on the model. `llama3.2:3b` drives the loop but repeats calls and stops early; use a larger tool-capable model.
