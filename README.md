# MCP Probe

MCP Probe is a command line tool that checks whether the tools of an MCP server behave as they claim. You give it a server, a goal in plain words and the list of tools it may call. A local AI model then explores those tools the way a tester would: it makes a call, looks at the result and chooses the next call based on what it saw. At the end you get a report with the evidence for every finding.

```mermaid
flowchart LR
    You["You<br/>goal + allowed tools"] --> Probe["MCP Probe<br/>(controller)"]
    Probe -- "1. list tools" --> Server["MCP server<br/>under test"]
    Probe -- "2. what next?" --> Model["Local model<br/>(Ollama)"]
    Model -- "3. suggested action" --> Probe
    Probe -- "4. checked tool call" --> Server
    Server -- "5. result" --> Probe
    Probe -- "6. when done" --> Report["Report<br/>findings + evidence"]
```

Steps 2 to 5 repeat until the model finishes or a limit is reached.

The model only suggests; MCP Probe decides:

- **Only allowed tools are called.** A call to any other tool, or with arguments that do not match the tool's input schema, is refused and logged.
- **Findings need proof.** A finding is marked confirmed only when a tool's result breaks its own declared output schema. Everything else is reported as the model's opinion.
- **Runs are bounded.** Limits on calls, model requests and time stop a run, and a partial report is still written.
- **Secrets stay out.** Credentials are read from environment variables and sent only to the server. They are never shown to the model or written to the report.
- **The model is local.** It runs on your machine through Ollama, so tool results are not sent to a cloud service.

The exit code tells a script or CI job how the run ended (see [Exit codes](#exit-codes)).

## Install and test

You need Python 3.11 or later. CI tests 3.11 and 3.12 on Linux and Windows. [Ollama](https://ollama.com) is needed only for `mcp-probe run` and for the demo's `--provider ollama` option; installing, testing and the scripted demo work without it.

Create a fresh virtual environment in the repository root and install the package with its test dependencies:

```sh
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -e '.[test]'
```

The `-e` flag installs in editable mode, so changes to the source take effect without reinstalling. Check that the command is available:

```sh
mcp-probe --help
```

Run the tests. They need no network, MCP server or model:

```sh
python -m pytest                          # whole suite
python -m pytest tests/test_run.py        # one file
python -m pytest -k secret                # tests whose name matches a word
```

`requirements.txt` is the lock file: every runtime, test and build dependency pinned to an exact version with hashes. CI installs from it. After changing the dependencies in `pyproject.toml`, regenerate it with [uv](https://docs.astral.sh/uv/) and commit the result:

```sh
printf 'setuptools>=77\n' | uv pip compile pyproject.toml - --extra test --universal \
  --generate-hashes --python-version 3.11 -o requirements.txt
```

To install exactly what CI installs:

```sh
python -m pip install --only-binary :all: --require-hashes -r requirements.txt
python -m pip install --only-binary :all: --no-deps --no-index --no-build-isolation .
```

For a quick end-to-end check, run the offline demo described in [Run and inspect the synthetic fixture](#run-and-inspect-the-synthetic-fixture).

Activate the virtual environment in each new terminal before using `mcp-probe`.

## Discover tools

`mcp-probe discover` connects to an MCP server and prints the list of tools it offers. It is the first thing to run against a new server: the output gives you the exact tool names for `--allow-tool` and lets you review each tool's description and schemas before you allow anything to be called.

Discovery only lists. It never calls a tool and needs no model.

What it does, in order:

1. Checks the options, the server address and the credentials. Nothing is sent to the network until these pass.
2. Opens a Streamable HTTP session with the server and reads every page of the tool list, all under one time limit.
3. Prints the result to stdout as JSON: the protocol version and, for each tool, its `name`, `description`, `inputSchema`, `outputSchema` and `annotations`.

```json
{
  "protocol_version": "2025-11-25",
  "tools": [
    {
      "name": "get_route",
      "description": "Return synthetic route distance in meters.",
      "inputSchema": {"type": "object", "properties": {"origin": {"type": "string"}}, "required": ["origin"]},
      "outputSchema": {"type": "object", "properties": {"distance_meters": {"type": "number"}}}
    }
  ]
}
```

(Shortened for the README; the real output is indented and carries the complete schemas.)

On success the exit code is `0`. Any failure prints one short message or code to stderr, such as `AUTH_REQUIRED_OR_INVALID` or `DISCOVERY_TIMEOUT`, and exits with `2`.

### Options

| Option | Meaning |
|---|---|
| `--server URL` | Address of the MCP endpoint. Required unless `--config` supplies one. |
| `--config PATH` | YAML file with the server address, authentication and limits. Options on the command line override it. |
| `--auth MODE` | How to log in: `none`, `bearer` or `headers`. The default is `none`, or whatever the config file says. |
| `--token-env NAME` | For `bearer`: the environment variable that holds the token. Default `MCP_PROBE_TOKEN`. |
| `--header-env HEADER=NAME` | For `headers`: send the header `HEADER` with the value of the environment variable `NAME`. Repeat the option for more headers. |
| `--discovery-timeout SECONDS` | Time limit for the whole discovery. Default `30`. |

You must give `--server` or `--config`, or both.

Rules for the server address:

- Remote servers must use `https://`. Plain `http://` is accepted only for this machine: a loopback address such as `127.0.0.1`, or `localhost` when it resolves only to loopback.
- The address cannot contain a username or password, a query string (`?...`) or a fragment (`#...`).
- Requests go only to that exact address. A redirect from the server stops discovery with `REDIRECT_REJECTED`.

### Authentication

Credentials are never typed on the command line or stored in the config file. You name an environment variable, and MCP Probe reads the value from it when it connects. The value is sent only to the server.

There are three modes.

**`none`** (default) sends no credentials. Use it for local or open servers.

```sh
mcp-probe discover --server http://127.0.0.1:8000/mcp
```

**`bearer`** sends `Authorization: Bearer <token>`. The token is read from `MCP_PROBE_TOKEN`, or from the variable you name with `--token-env`.

```sh
export MCP_PROBE_TOKEN=...
mcp-probe discover --server https://example.com/mcp --auth bearer

export MY_SERVER_TOKEN=...
mcp-probe discover --server https://example.com/mcp --auth bearer --token-env MY_SERVER_TOKEN
```

**`headers`** sends one or more custom headers, for servers that expect an API key header. Each `--header-env` maps a header name to an environment variable, and at least one is required.

```sh
export MCP_PROBE_KEY=...
mcp-probe discover --server https://example.com/mcp \
  --auth headers --header-env X-Api-Key=MCP_PROBE_KEY

# Two headers
mcp-probe discover --server https://example.com/mcp \
  --auth headers --header-env X-Api-Key=MCP_PROBE_KEY --header-env X-Tenant=MCP_PROBE_TENANT
```

Header names that HTTP or MCP itself controls are refused, for example `Authorization`, `Cookie`, `Host`, `Content-Type` and any name starting with `Mcp-`. To send `Authorization`, use `bearer` mode.

OAuth sign-in is not supported.

The modes do not mix, and mistakes are caught before any connection is made:

| Situation | Result |
|---|---|
| `--token-env` or `--header-env` without `--auth` | `Credential options require an explicit auth mode.` |
| `--auth none` with a token or header option, `--auth bearer` with `--header-env`, or `--auth headers` with `--token-env` or with no `--header-env` | `Cannot validate configuration.` |
| The secret itself is given where a variable name is expected, for example `--header-env X-Api-Key=<the key>` | `--header-env expects HEADER=ENV_VAR_NAME: give the name of an environment variable that holds the secret, not the secret itself. ...` |
| The named environment variable is unset or empty | `Missing or invalid environment-backed credential.` |
| A reserved header name, or the same header given twice | `Invalid, reserved or duplicate credential header.` or `Invalid or duplicate credential header.` |

All of these exit with `2`. Once connected, a `401` reply from the server is reported as `AUTH_REQUIRED_OR_INVALID` and a `403` as `ACCESS_DENIED`.

### Using a config file

The same settings can be kept in a YAML file. It holds the names of environment variables, never the secret values.

```yaml
server:
  url: https://example.com/mcp
  auth:
    type: headers
    headers:
      X-Api-Key:
        env: MCP_PROBE_KEY
discovery_timeout: 30
```

```sh
mcp-probe discover --config probe.yaml
```

For `bearer` the block is `auth: {type: bearer, token_env: MY_SERVER_TOKEN}`. Leave `auth` out for `none`.

When the file and the command line are used together:

- `--auth` on the command line replaces the file's whole `auth` block. Nothing from the file's block is kept or merged.
- If `--server` points to a different address from the one in the file, you must also give `--auth`. This stops credentials meant for one server from being sent to another.

```sh
# Same file, different server: authentication has to be stated again
mcp-probe discover --config probe.yaml --server https://staging.example.com/mcp \
  --auth headers --header-env X-Api-Key=MCP_PROBE_STAGING_KEY
```

## Investigate a server

`mcp-probe run` is the main command. You give it a goal in plain words and the tools it may call. A local model then works towards that goal by calling those tools on the server, one call at a time, and MCP Probe writes a report of what was called, what came back and what looked wrong.

It needs [Ollama](https://ollama.com) running on this machine with a model already downloaded (for example `ollama pull qwen3:8b`). The server address and authentication work exactly as described under [Discover tools](#discover-tools).

What it does, in order:

1. **Checks the settings.** Options, server address, credentials, the goal, the allowlist and the model are all checked before anything is sent.
2. **Discovers the tools** on the server, as `discover` does. Every name in the allowlist must exist on the server, otherwise the run stops here with `UNKNOWN_ALLOWED_TOOL`.
3. **Asks the model for a plan**: a short strategy and a few steps.
4. **Loops, one action at a time.** The model sees the goal, the allowed tools, the plan, the results so far and the remaining budget, and picks one of three actions:
   - `call_tool`: call an allowed tool with given arguments. MCP Probe checks the tool name against the allowlist and the arguments against the tool's input schema. If both pass, the call is sent once, with no retry, and the result is recorded as evidence (`E001`, `E002`, ...). If not, the call is refused, logged as a denial and never sent.
   - `record_finding`: report something it noticed, pointing to the evidence.
   - `finish`: stop, because the goal is answered.
5. **Writes the report** when the model finishes or a limit stops the run.

While it runs, progress lines go to stderr. At the end the report folder's path is printed to stdout.

Only allow tools that are read-only and that you have reviewed yourself. A tool's own "read-only" annotation is just a claim made by the server. Each call is a real call on your account.

### Options

`--objective` is always required. `--server`, `--allow-tool` and `--model` are required unless a config file supplies them.

| Option | Meaning |
|---|---|
| `--objective TEXT` | What to investigate, in plain words. Required. |
| `--allow-tool NAME` | A tool the model may call. Use the exact name from `discover` and repeat the option for each tool. At least one is required. |
| `--model NAME` | The Ollama model to use, for example `qwen3:8b`. Required. |
| `--provider NAME` | Model provider. Only `ollama` works for live runs, and it is the default. |
| `--server URL` | Address of the MCP endpoint. Same rules as for `discover`. |
| `--config PATH` | YAML file with any of these settings. Options on the command line override it. |
| `--auth MODE`, `--token-env NAME`, `--header-env HEADER=NAME` | Authentication, exactly as for [`discover`](#authentication). |
| `--max-calls N` | Most tool calls the model may attempt. Refused calls count too. Default `20`. |
| `--max-steps N` | Most requests sent to the model. The plan and any repair of a bad reply count too. Default `30`. |
| `--timeout SECONDS` | Time limit for one tool call. Default `15`. |
| `--llm-timeout SECONDS` | Time limit for one model request. Default `60`. |
| `--run-timeout SECONDS` | Time limit for the whole run. Default `300`. |
| `--discovery-timeout SECONDS` | Time limit for discovering the tools. Default `30`. |
| `--output DIR` | Folder for the report. It must not exist yet. Without it, a new folder is created under `reports/`. |

The Ollama address is `http://localhost:11434` by default. It can be changed only in the config file (`llm.base_url`) and must be on this machine.

### Examples

A local server with no authentication:

```sh
mcp-probe run \
  --server http://127.0.0.1:8000/mcp \
  --objective "Check that get_route returns a distance for valid places" \
  --allow-tool get_route \
  --model qwen3:8b
```

A remote server with an API key header, two tools, a tighter budget and a named report folder:

```sh
export MCP_PROBE_KEY=...
mcp-probe run \
  --server https://example.com/mcp --auth headers --header-env X-Api-Key=MCP_PROBE_KEY \
  --objective "Check that the route and matrix tools report consistent distances" \
  --allow-tool get_route --allow-tool get_distance_matrix \
  --model qwen3:8b --max-calls 10 --run-timeout 120 \
  --output reports/route-check
```

The same run with the settings kept in a file, so that only the goal changes between runs:

```yaml
# probe.yaml
server:
  url: https://example.com/mcp
  auth:
    type: headers
    headers:
      X-Api-Key:
        env: MCP_PROBE_KEY
llm:
  model: qwen3:8b
allow_tool: [get_route, get_distance_matrix]
max_calls: 10
run_timeout: 120
```

```sh
mcp-probe run --config probe.yaml \
  --objective "Check that the route and matrix tools report consistent distances"
```

`--allow-tool` on the command line replaces the file's list. If `--server` points to a different address from the one in the file, both `--auth` and `--allow-tool` must be given again.

Read a finished run again later, without any network call:

```sh
mcp-probe report --run reports/route-check/run.json
```

### What you get

The report folder holds four files:

| File | Content |
|---|---|
| `report.md` | The readable report: plan, findings, a table of the evidence and the limitations. Start here. |
| `report.json` | The same findings and checks for scripts, with the run status and exit code. |
| `run.json` | The settings used (no secrets), the goal, the plan, the tool list and the counters. |
| `evidence.jsonl` | One line per tool call or refusal, written as the run goes. |

MCP Probe, not the model, decides how a finding is classified. A finding is `CONFIRMED_CONTRACT_FAILURE` only when it points to a tool result that broke that tool's own declared output schema. Every other finding (`SUSPECTED_ANOMALY`, `DOCUMENTATION_GAP`, `EXPECTED_BEHAVIOR`, `INCONCLUSIVE`) is the model's reading of the evidence and should be checked by a person. If the model claims a confirmed failure without such proof, the finding is downgraded and the report says so.

A run can stop before the model finishes. The report then shows the reason, for example `MAX_CALLS`, `MAX_STEPS`, `RUN_TIMEOUT`, `TOOL_TIMEOUT`, `LLM_TIMEOUT`, `NO_PROGRESS` (the same call gave the same result three times), `MODEL_OUTPUT_INVALID`, `AUTH_FAILURE`, `TRANSPORT_FAILURE`, `SECRET_DETECTED` or `INTERRUPTED` (Ctrl+C). What was gathered up to that point is kept.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | Completed, no confirmed failure. This does not certify the server. |
| `1` | Completed with a confirmed failure. |
| `2` | Configuration, connection, discovery or allowlist error before the model was involved. No report is written. |
| `3` | Incomplete: a budget, deadline, repeated call, invalid model output, transport or auth failure, detected secret or interrupt stopped the run. The partial report keeps its findings. |

Result quality depends on the model. `llama3.2:3b` drives the loop but repeats calls and stops early; use a larger tool-capable model.

## Run and inspect the synthetic fixture

```sh
mcp-probe demo --scenario route-units
mcp-probe demo --scenario route-units --clean
mcp-probe report --run reports/<run-id>/run.json
```

The scripted demo calls the bundled synthetic MCP server in-process. It needs no external server or model. Each invocation prints its report directory. The faulty case exits `1` with a confirmed fixture failure. The clean case exits `0`. Offline inspection returns the saved run’s validated exit code.

With Ollama running on `127.0.0.1:11434`, add `--provider ollama --model qwen2.5:0.5b` to either demo command. The model sees the first pair of synthetic distances and their comparison result, then chooses whether to request a second predefined comparison. The fixture rule determines the finding. If the model request fails, the demo retains the first two observations and exits `3`. See the [local smoke test results](docs/ollama-smoke-test.md).
