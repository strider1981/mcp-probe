# MCP Probe

<p align="center">
  <img src="Probe_Droid_SWB.webp" alt="A probe droid" width="180">
</p>

MCP Probe is a command line tool that checks whether the tools of an MCP server behave as they claim. You give it a server, a goal in plain words and the list of tools it may call. A local AI model works out which calls are needed to meet the goal. MCP Probe then runs those calls one by one, records what was sent and what came back, and asks the model to comment on each result. At the end you get a report of every call with its result and the model's observation.

```mermaid
flowchart LR
    You["You<br/>goal + allowed tools"] --> Probe["MCP Probe<br/>(controller)"]
    Probe -- "1. list tools" --> Server["MCP server<br/>under test"]
    Probe -- "2. tools + goal" --> Model["Local model<br/>(Ollama)"]
    Model -- "3. list of calls" --> Probe
    Probe -- "4. one checked call" --> Server
    Server -- "5. result" --> Probe
    Probe -- "6. result" --> Model
    Model -- "7. observation" --> Probe
    Probe -- "8. when done" --> Report["Report<br/>calls + results + observations"]
```

Steps 4 to 7 repeat for each call in the list, in order.

The model plans and comments; MCP Probe runs the calls and decides what counts:

- **Only allowed tools are called.** A planned call to any other tool, or with arguments that do not match the tool's input schema, is refused and logged, and the run moves on to the next call.
- **A failed call does not stop the run.** The error is recorded and the next call is run.
- **Findings need proof.** A finding is raised only by MCP Probe itself, when a tool's result breaks its own declared output schema. The model's observations and summary are reported as the model's opinion.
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

`mcp-probe run` is the main command. You give it a goal in plain words and the tools it may call. A local model decides up front which calls are needed and with which values. MCP Probe runs them one at a time and writes a report of what was called, what came back and what the model made of it.

It needs [Ollama](https://ollama.com) running on this machine with a model already downloaded (for example `ollama pull qwen3:8b`). The server address and authentication work exactly as described under [Discover tools](#discover-tools).

What it does, in order:

1. **Checks the settings.** Options, server address, credentials, the goal, the allowlist and the model are all checked before anything is sent.
2. **Gets the tool list** from the server, as `discover` does. Every name in the allowlist must exist on the server, otherwise the run stops here with `UNKNOWN_ALLOWED_TOOL`.
3. **Asks the model for the list of calls.** The model is given the allowed tools and your goal, and replies with a short strategy and every call it wants made: the tool, the argument values and the purpose. This list is fixed; the model cannot add calls later.
4. **Runs the calls one by one**, in the order given. For each call MCP Probe:
   - checks the tool name against the allowlist and the arguments against the tool's input schema, and refuses an exact repeat of an earlier call;
   - sends the call once, with no retry, and logs the arguments and the result as evidence (`E001`, `E002`, ...);
   - sends the result to the model, which judges the result itself (not only whether the call went through) and replies with a verdict (`ok`, `suspect` or `unclear`) and a short observation giving the reason; both are logged;
   - moves on to the next call.
5. **Carries on after a failure.** A refused call, a tool error, a protocol error or a call that times out is logged and the next call is run. The same goes for a model that gives no usable observation.
6. **Asks the model for a summary**: one short conclusion that answers your goal. This is one extra request, not counted in `--max-steps`.
7. **Writes the report.**

While it runs, progress lines go to stderr. At the end the Calls table from the report (one row per call: status, duration, checks and the model's verdict) is also printed to stderr, and the report folder's path is printed to stdout.

Because all calls are planned before the first one is made, the model cannot follow up on a surprising result with a new call. To dig further, run again with a goal that names the extra case.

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
| `--max-calls N` | Most planned calls that are run. Refused calls count too. The model is told this limit; if its list is longer, the rest are not run and the run ends as incomplete (`MAX_CALLS`). Default `20`. |
| `--max-steps N` | Most requests sent to the model: one for the plan, one per result, plus any retry of a bad reply. Default `30`. |
| `--timeout SECONDS` | Time limit for one tool call. Default `15`. |
| `--llm-timeout SECONDS` | Time limit for one model request. Default `60`. |
| `--run-timeout SECONDS` | Time limit for the whole run. Default `300`. |
| `--discovery-timeout SECONDS` | Time limit for discovering the tools. Default `30`. |
| `--output DIR` | Folder for the report. If it already holds an earlier run, that run's files are overwritten. A folder with other content and no earlier run is refused. Without this option, a new folder is created under `reports/`. |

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
| `report.md` | The readable report: the model's summary, the plan, the findings, then every call with its arguments, result and the model's observation, followed by refused calls and the limitations. Start here. |
| `report.json` | The same content for scripts: run status, exit code, findings, calls with the model's observations, refused calls and checks. |
| `run.json` | The settings used (no secrets), the goal, the plan, the tool list and the counters. |
| `evidence.jsonl` | One line per call, refusal, model observation or rejected model reply, written as the run goes. |

Two kinds of statement appear in the report, and they carry different weight:

- **Findings** come only from MCP Probe's own check: a successful call whose result does not match the tool's declared output schema. Each is a `CONFIRMED_CONTRACT_FAILURE` and makes the run exit with `1`.
- **The model's verdicts, observations and summary** are the model's own reading. Results the model marked `suspect` are listed at the top of the report and in `suspect_results` in `report.json`, but they do not change the exit code. MCP Probe does not check them, so confirm them against the recorded arguments and results. The model never sees images or other binary results, only their type and size.

A tool error does not by itself raise a finding. It is shown in the call's status and result, and the model is asked to comment on it.

When the model gives a reply that MCP Probe cannot use, it gets one chance to correct it. If the plan is unusable twice, the run stops with `MODEL_OUTPUT_INVALID` before any call is made. If an observation is unusable twice, or the model fails or times out, the call is marked as having no observation and the run moves on. The report lists what was wrong with each rejected reply (the reason and the field, never the reply text).

A run can stop before all the planned calls are made. The report then shows the reason: `MAX_CALLS`, `MAX_STEPS`, `RUN_TIMEOUT`, `AUTH_FAILURE`, `TRANSPORT_FAILURE`, `SECRET_DETECTED`, `INTERRUPTED` (Ctrl+C), or a plan that could not be obtained (`MODEL_OUTPUT_INVALID`, `LLM_FAILURE`, `LLM_TIMEOUT`). What was gathered up to that point is kept.

### Exit codes

| Exit | Meaning |
|---|---|
| `0` | Completed, no confirmed failure. This does not certify the server. |
| `1` | Completed with a confirmed failure. |
| `2` | Configuration, connection, discovery or allowlist error before the model was involved. No report is written. |
| `3` | Incomplete: a budget, a deadline, an unusable plan, a transport or auth failure, a detected secret or an interrupt stopped the run before all planned calls were made. The partial report keeps what was gathered. |

Result quality depends on the model, which must produce the whole list of calls with valid arguments in one reply. Small models such as `llama3.2:3b` tend to repeat calls or add fields a tool does not have; use a larger model.

## Run and inspect the synthetic fixture

```sh
mcp-probe demo --scenario route-units
mcp-probe demo --scenario route-units --clean
mcp-probe report --run reports/<run-id>/run.json
```

The scripted demo calls the bundled synthetic MCP server in-process. It needs no external server or model. Each invocation prints its report directory. The faulty case exits `1` with a confirmed fixture failure. The clean case exits `0`. Offline inspection returns the saved run’s validated exit code.

With Ollama running on `127.0.0.1:11434`, add `--provider ollama --model qwen2.5:0.5b` to either demo command. The model sees the first pair of synthetic distances and their comparison result, then chooses whether to request a second predefined comparison. The fixture rule determines the finding. If the model request fails, the demo retains the first two observations and exits `3`. See the [local smoke test results](docs/ollama-smoke-test.md).

## Licence

MCP Probe is released under the [MIT licence](LICENSE). The licence covers the code and documentation, not the probe droid image.
