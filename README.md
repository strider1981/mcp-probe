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

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | Completed, no confirmed failure. This does not certify the server. |
| `1` | Completed with a confirmed failure. |
| `2` | Configuration, connection, discovery or allowlist error before the model was involved. No report is written. |
| `3` | Incomplete: a budget, deadline, repeated call, invalid model output, transport or auth failure, detected secret or interrupt stopped the run. The partial report keeps its findings. |

Result quality depends on the model. `llama3.2:3b` drives the loop but repeats calls and stops early; use a larger tool-capable model.
