# MCP Probe — Functional and Technical Specification

**Version:** 0.1.2 (proposed MVP specification; security and correctness revision)  
**Repository:** `mcp-probe` (proposed)  
**Audience:** MCP server developers, AI engineers, API engineers and QA engineers  
**Delivery:** Python CLI, local-first, open source  
**License:** Apache-2.0 (proposed; subject to dependency and employer IP review)

## Revision 0.1.2 — release decisions

Security and correctness fixes are mandatory for v0.1. New capabilities are deferred. Negative-input execution is removed from v0.1, including on localhost. Keep one faulty routing-unit fixture and one clean control; security and deterministic contract tests are mandatory but do not require additional end-to-end agent scenarios. This document supersedes v0.1.1. No implementation or runtime verification is claimed.

## 1. Product definition

MCP Probe is an autonomous diagnostic agent that connects to an authorized Model Context Protocol (MCP) server, discovers its tools, designs behavioral tests, executes permitted calls, investigates unexpected results and generates reproducible, evidence-backed findings.

It complements the official MCP Inspector rather than replacing it. Inspector provides deterministic inspection and testing; MCP Probe focuses on LLM-directed semantic investigation and adaptive follow-up. This is a proposed differentiation, not a claim that no competing project supports similar features.

**Primary objective:** demonstrate an autonomous agent that can investigate unfamiliar tools and refine its test strategy based on observations without requiring the developer to prescribe every step.

### Example user objectives

- Investigate whether the routing and distance-matrix tools return consistent results under equivalent settings.
- Determine whether search results respect their documented filtering constraints.
- Identify ambiguous tool descriptions, response-contract violations or inconsistent units.
- Observe errors from schema-valid calls to approved read-only tools in an authorized sandbox.

### Non-goals for v0.1

- No web UI, mobile app, hosted service or background scheduler.
- No multi-agent system, RAG or vector database.
- No automatic fixes, remediation, write-tool invocation or scope escalation. Recommendations are advisory only.
- No negative-input execution, raw JSON-RPC fuzzing, security scanning, production load testing or exploit discovery.
- No full MCP conformance suite or correctness certification.
- No built-in OAuth browser flow, stdio transport or cloud model adapters in v0.1.
- MCP resources, prompts, sampling, elicitation and interactive server extensions are out of scope.

## 2. User experience

The following commands define the intended CLI interface; they are not yet implemented.

```bash
# Discover tools without invoking them
mcp-probe discover --server http://127.0.0.1:8000/mcp

# Investigate an explicitly authorized set of tools
mcp-probe run \
  --server http://127.0.0.1:8000/mcp \
  --objective "Investigate consistency of route and distance matrix results" \
  --allow-tool get_route --allow-tool get_distance_matrix \
  --provider ollama --model qwen3:8b \
  --max-calls 20 --output ./reports/route-check

# Run a bundled scenario using the local mock server
mcp-probe demo --scenario route-units --provider ollama --model qwen3:8b

# Inspect the output of a saved investigation without another model call
mcp-probe report --run ./reports/route-check/run.json
```

The example Ollama model is illustrative; document and pin a tested tool-capable model before release. Users can select another compatible local model. A scripted model adapter is available for deterministic CI and report demonstrations; it is not a real AI investigation.

### 2.1 Configuration

| Parameter | Requirement / default |
|---|---|
| `--server` | Explicit Streamable HTTP MCP URL |
| `--objective` | Required natural-language investigation goal for `run` |
| `--config` | YAML configuration path; contains credential references, not secret values |
| `--auth` | `none` (default), `bearer`, or `headers` |
| `--token-env` | Environment variable name for bearer mode; default `MCP_PROBE_TOKEN` |
| `--header-env` | Repeatable `Header-Name=ENV_VAR_NAME` for headers mode |
| `--allow-tool` | Repeatable exact tool name; at least one required for live runs |
| `--provider` | `ollama` (default); `scripted` for fixtures only |
| `--model` | Required for live LLM runs, or supplied in local config |
| `--max-calls` | 20 total attempted target-tool calls |
| `--max-steps` | 30 model decision turns |
| `--timeout` | 15 seconds per target-tool call |
| `--run-timeout` | 300 seconds total |
| `--output` | Local report directory |
| `--discovery-timeout` | 30 seconds total for MCP connection, initialize and all list_tools pages |
| `--llm-timeout` | 60 seconds per model request, including repair and initial plan |
| `--allow-invalid-input` | Unsupported in v0.1; reject with exit 2 before network access |

Configuration may be supplied in a YAML file or CLI flags. Parse with a safe YAML loader; reject duplicate and unknown keys. Explicit CLI values override corresponding ordinary file values; CLI defaults never overwrite configured values. Authentication is an atomic block, not a field-by-field merge (section 2.2). An explicitly changed server URL must not inherit authentication or tool allowlists from the file: require fresh explicit auth mode and, for `run`, CLI allowlist. Compare normalized full endpoints, not just hostnames. If unchanged, the original block may be used. Authentication modes and credential references are defined in section 2.2. Never put secret values in command arguments, YAML, URLs or reports. HTTPS is required for non-loopback remote servers. Environment variables and the working directory remain local; only bounded, sanitized evidence is passed to the configured model.


### 2.2 Authentication and credential handling

MCP Probe is an MCP client and a model client, not an identity provider or authorization server. Authenticate the transport before MCP initialization and tool discovery. The controller and LLM never receive credentials. Server-side credentials for downstream APIs remain the responsibility of the MCP server.

| Mode | Release | Behaviour |
|---|---|---|
| `none` | v0.1 | No authentication headers; local demo and explicitly public endpoints |
| `bearer` | v0.1 | User-supplied, externally issued access token in `Authorization: Bearer …` |
| `headers` | v0.1 | Explicit custom credential headers, e.g. `X-Api-Key`, resolved from environment variables |
| OAuth authorization code + PKCE | v0.2 | SDK-managed metadata discovery, browser consent, callback, scoped tokens and refresh where supported |
| OAuth client credentials | Later | Explicitly configured machine identity for unattended CI where supported |
| Basic authentication, mTLS, vendor-specific signing | Later | Only if actual use cases require them |

A supplied bearer token is not an implementation of OAuth discovery or token issuance. OAuth-protected servers can be tested in v0.1 when the operator obtains a suitable token externally. No automatic refresh of externally supplied tokens in v0.1.

**Woosmap example:** Woosmap documents `https://api.woosmap.com/mcp` with the `X-Api-Key` header containing a private API key. Create a scoped test key independently of the repository. Set `WOOSMAP_API_KEY` securely in the local environment (do not paste the value into a command that is saved in shell history).

```bash
mcp-probe discover \
  --server https://api.woosmap.com/mcp \
  --auth headers \
  --header-env X-Api-Key=WOOSMAP_API_KEY

mcp-probe discover \
  --server https://example.com/mcp \
  --auth bearer --token-env MCP_PROBE_TOKEN
```

Equivalent proposed YAML configuration (no real secret values):

```yaml
server:
  url: https://api.woosmap.com/mcp
  auth:
    type: headers
    headers:
      X-Api-Key:
        env: WOOSMAP_API_KEY
llm:
  provider: ollama
  model: qwen3:8b
  base_url: http://localhost:11434
```

`mcp-probe discover --config examples/woosmap.example.yaml` and `run --config ...` use the same transport authentication. Authentication precedence and validation (before network or model access):

- If no CLI auth-related option is given, use the complete file auth block, or `none` if absent. If any auth-related CLI option is provided (`--auth`, `--token-env`, `--header-env`), require explicit `--auth` and replace the whole file auth block. Never merge header maps or inherit token references across modes. For `bearer` with no explicit token reference, resolve only the documented default `MCP_PROBE_TOKEN`; for `headers` require at least one explicit header mapping. `none` accepts neither token nor header options. `bearer` rejects header options; `headers` rejects token options. The same exclusivity applies in YAML.
- Header names must match HTTP field-name token syntax; values must be nonempty and contain no CR, LF or other control characters. Reject case-insensitive duplicates, missing/empty environment variables and literal credential values in config. Resolve only the named variables.
- Reserved headers (case-insensitive): `Host`, `Content-Length`, `Transfer-Encoding`, `Connection`, `Keep-Alive`, `TE`, `Trailer`, `Upgrade`, `Proxy-Connection`, `Proxy-Authorization`, `Proxy-Authenticate`, `Expect`, `Accept`, `Accept-Encoding`, `Content-Type`, `User-Agent`, `Mcp-Session-Id`, `MCP-Protocol-Version`, `Last-Event-ID`, `Origin`, `Cookie`, `Set-Cookie`, and `Authorization`. Also reserve the `Mcp-` prefix. `Authorization` may only be generated by bearer mode. No user override, duplicate aliases or implicit cookie authentication. Custom auth headers such as `X-Api-Key` remain supported.
- Require an explicit HTTP(S) endpoint, without userinfo, query or fragment in v0.1. HTTPS with certificate validation is mandatory except literal loopback addresses or `localhost` resolving exclusively to loopback. Reject unexpected schemes, ambiguous host syntax, and credential-bearing URLs. Do not automatically forward the process environment; disable environment proxy/netrc credential discovery and use separate transport clients for MCP and the model. No ambient auth or proxy configuration in v0.1.

**Transport implementation and release gate:** `auth.py` resolves configured references into a transport-only object; `mcp_client.py` uses the pinned SDK's supported client injection interface. GHSA-5h93-6whr-6q8j / CVE-2026-116685 (October 2, 2026) identifies affected SDK branches; select a patched release (at least 1.30.0 on 1.x or 2.2.0 on 2.x), review subsequent advisories, and pin the exact tested SDK and HTTP client dependencies. The published patched SDK can still follow method-preserving same-origin redirects and certain HTTP-to-HTTPS upgrades independently of the HTTP client's redirect setting. MCP Probe deliberately rejects all redirect responses (301/302/303/307/308), including same-origin and upgrades, before the SDK can issue the next request. Use a supplied HTTP client with redirects disabled plus a response hook or equivalent transport guard that aborts on 3xx redirect responses before SDK redirect processing. Add an outbound request guard binding every request to the configured origin and path, allowing only MCP transport methods and approved transport-managed query parameters if required by the pinned SDK; reject unexpected destinations. Disable automatic cookies and raw HTTP logging. Confirm the mechanism works with the actual pinned SDK, including POST, GET streams and DELETE cleanup. If interception is not demonstrably effective, do not release remote support or weaken the policy silently. Test with two controlled HTTP listeners and assert no second request, including same-origin paths, cross-origin ports/hosts and HTTPS downgrade; verify custom headers and bodies do not reach redirect destinations. An origin change requires a new operator-authorized run. SDK version selection and these integration tests are implementation work, not completed by this specification.

**Credential containment:** no authentication headers, environment values, raw transport errors, session identifiers or raw HTTP traces enter agent context, evidence or reports. See section 8 for the mandatory fail-closed secret gate. Use least-privilege test credentials and synthetic data.

**Failure behaviour:** missing credentials fail locally before connecting; HTTP 401 during initialization/discovery produces `AUTH_REQUIRED_OR_INVALID` (and a sanitized hint if the server advertises OAuth); HTTP 403 produces `ACCESS_DENIED` (may reflect scope or gateway policy); no model-generated retries, scope escalation or fallback to unauthenticated access. Authentication failure during a run terminates execution and preserves a sanitized partial report. Tool-level errors are not automatically classified as HTTP authentication failures. Return exit code 2 for authentication/connection failures before investigation and 3 for interrupted investigations. Emit a sanitized report if a run has already been initialized, and never display raw response bodies or redirect locations in errors.

**LLM authentication:** Ollama and the scripted test adapter require no API key for their bundled local configuration. Future cloud adapters resolve their own named environment variables, e.g. `OPENAI_API_KEY` or `GEMINI_API_KEY`, separately from MCP credentials. Subscription-backed access is only supported through officially permitted provider SDK/authentication mechanisms; do not extract browser cookies or reuse consumer login tokens. A Claude/ChatGPT MCP connector alone does not provide a standalone local runtime with LLM credentials. The model provider gets only sanitized investigation context, never target-server authentication headers.

**OAuth v0.2:** reuse the SDK OAuth client rather than implementing OAuth manually. Discover protected-resource and authorization-server metadata from trusted endpoints, use authorization code with PKCE and state validation, support registered client metadata/registration as required by the server, restrict scopes and resource audience, validate callback and issuer, refresh tokens only when permitted, and store tokens in memory initially (OS keyring if persistence is later added). Explicitly separate resource-server and authorization-server HTTP clients. Require user consent for new scopes; stop if interactive reauthentication is required. Machine-to-machine client credentials are a separate future mode, not a replacement for user authorization.

## 3. Functional requirements

| ID | Requirement | Acceptance criterion |
|---|---|---|
| FR-01 | Connect and discover | Initialize a session, negotiate protocol capabilities and list all available tool pages; show connection/discovery errors clearly. |
| FR-02 | Catalog tools | Preserve names, descriptions, input schemas, optional output schemas and annotations. Flag unsupported or invalid schemas rather than inventing definitions. |
| FR-03 | Enforce scope | Only explicitly allowlisted discovered tools are callable; discovery alone performs no tool calls. |
| FR-04 | Plan | Use objective and catalog to propose a concise initial investigation strategy; do not require manually supplied test cases. |
| FR-05 | Execute | Validate proposed arguments against declared schemas; dispatch approved calls via the MCP SDK and record observations. |
| FR-06 | Adapt | Use observations to choose follow-up calls, test an alternative hypothesis or revise a conclusion. |
| FR-07 | Validate | Check structured output against the declared output schema where applicable; distinguish protocol errors, tool errors, transport failures and contract failures. |
| FR-08 | Evidence | Record every attempted call, its outcome, sanitized arguments, timing, relevant response fields and unique evidence ID. |
| FR-09 | Findings | Provide observed facts, expected behavior and its basis, supporting evidence IDs, uncertainty, classification and reproduction steps. |
| FR-10 | Terminate | Stop on objective completion, exhausted budget, timeout, repeated no-progress, user interrupt or unrecoverable failure. Preserve partial reports. |
| FR-11 | Export | Generate local Markdown and machine-readable JSON reports plus JSONL evidence traces. |
| FR-12 | Demonstrate | Ship a deterministic synthetic server with seeded defects, and a clean reference case. Run without a paid API or map account when using Ollama. |
| FR-13 | MCP authentication | No-auth, bearer and environment-backed custom-header modes work for discovery and tool calls; missing or rejected credentials stop safely. |
| FR-14 | Credential isolation | Credentials are transport-only; no secret reaches the LLM or persisted reports; redirects cannot forward credentials. |

## 4. Architecture

```mermaid
flowchart TD
    A[CLI / configuration] --> K[Auth adapter: resolve credential references]
    K --> B[MCP client and tool catalog]
    B --> C[Investigation controller]
    C <--> D[LLM adapter: Ollama]
    C --> E{Action policy and budget}
    E -->|Approved| F[Tool executor / MCP SDK]
    E -->|Rejected| C
    F --> G[Response normalization and deterministic checks]
    G --> H[Evidence store]
    H --> C
    C -->|Finish / budget / failure| I[Finding validation and report writer]
    H --> I
    F <--> J[Authorized MCP server]
```

The controller owns the loop, state, budget and permissions. The model proposes actions and summarizes evidence; it never directly invokes the MCP transport or writes reports. Keep execution sequential in v0.1 to simplify comparisons and reproducibility.

### 4.1 Components

| Module | Responsibility |
|---|---|
| `cli` | Parse commands, display plan, progress and summary |
| `auth` | Resolve credential references, validate mode, create transport-only headers and redact secrets |
| `mcp_client` | Session lifecycle, paginated discovery and tool calls |
| `agent` | Decision loop, objective, compact state and stopping rules |
| `models` | Typed actions, evidence, findings, configuration and report schemas |
| `providers` | Common model interface, Ollama implementation and scripted fixture adapter |
| `policy` | Tool allowlist, input validation, budget, timeout and redaction |
| `checks` | Deterministic JSON Schema and bounded comparison helpers |
| `evidence` | Sanitized JSONL trace, evidence IDs and bounded model context |
| `report` | Validate finding references and render Markdown/JSON |
| `demo` | Local synthetic MCP server and seeded scenarios |

### 4.2 Agent decision contract

Use a small, stable set of controller actions rather than exposing arbitrary execution primitives to the model. The provider must return a validated action object. For each invalid initial plan or decision (unparseable JSON, invalid typed structure or invalid evidence references), permit at most one repair request if time and steps remain. Supply only sanitized validation error codes and safe field paths, never raw malformed model output. Every initial, decision, repair and failed/timed-out model request consumes one step. Policy denials of structurally valid actions are not repair attempts; they are evidence-free denials returned to the controller. A second malformed response for the same request terminates with `MODEL_OUTPUT_INVALID`, exit 3; if the repair cannot start because of a limit, use the corresponding budget/time stop reason and retain the invalid-output counter. No forced model `finish`, unbounded repair or hidden retries. The model cannot issue shell commands or arbitrary HTTP requests.

```json
{
  "action": "call_tool",
  "tool": "get_distance_matrix",
  "arguments": {"origin": "A", "destination": "B", "mode": "driving"},
  "purpose": "Compare the same origin, destination and routing mode",
  "related_evidence": ["E001"]
}
```

Other actions: `record_finding`, `finish`. The initial plan is a separate structured model response. The controller validates all references and never treats model-generated output as independent evidence. `purpose` is a concise test rationale, not hidden chain-of-thought.

### 4.3 Execution loop

1. Resolve transport authentication, initialize the MCP session, discover all tool pages and validate scope. For `run`, reject any unknown allowlist name (even if other names match), duplicate discovered names or an empty intersection with exit 2 before invoking the model or any tool. Discovery pagination shares a single deadline; reject cyclic cursors.
2. Ask the model to form an initial investigation plan from the objective and allowlisted schemas.
3. Ask for one next action using the plan, prior observations and budget remaining.
4. Validate the action; if allowed, execute and store a normalized observation. Denied actions are logged without contacting the target.
5. Run deterministic checks; attach their results to the observation. Provide bounded evidence back to the model.
6. Repeat, allowing the model to alter its strategy after an anomaly or error. If three consecutive equivalent call actions produce no substantive new evidence (including repeated denials), stop with `NO_PROGRESS`, exit 3. See canonicalization below. The controller can force termination independently of the model.
7. Validate findings, classify uncertainty, write reports even if the investigation ended early.

An adaptive demo must demonstrate at least one follow-up selected after observing a previous result, rather than executing a static list of tests. Not every objective requires finding a defect or follow-up.

### 4.4 Deadlines, counters and canonical actions

- Start a monotonic wall-clock deadline before connection/discovery. Bound discovery (including pagination), each LLM request, and each tool call by the smaller of the configured stage timeout and remaining run budget. Reserve a small bounded finalization window (e.g. 5 seconds within the 300-second default) for cancellation, cleanup and report writing. Validate positive limits and a feasible finalization reserve; never start work after the active deadline. No automatic provider, HTTP or SDK retries that resend target calls. If transport reconnect/resume behavior cannot be bounded, disable it or fail closed. Use cancellation-aware async clients; local cancellation does not prove remote execution stopped. Record timed-out dispatched calls as outcome unknown, not safe to retry. Hard process kill or filesystem failure can prevent report completion; flush sanitized evidence incrementally and report this limitation.
- Count every model request before dispatch (initial plan, next action, repair); do not make a final model call to write reports. Count attempted tool actions, including policy denials, before validation/dispatch, and record actual dispatched calls separately. Discovery is not a tool call. Track malformed outputs, repairs, valid decisions, denied attempts, dispatched calls and completed observations separately. Stop reasons distinguish `DISCOVERY_TIMEOUT`, `LLM_TIMEOUT`, `TOOL_TIMEOUT`, `RUN_TIMEOUT`, `MAX_STEPS`, `MAX_CALLS`, `MODEL_OUTPUT_INVALID`, `NO_PROGRESS`, `AUTH_FAILURE`, `SECRET_DETECTED`, `INTERRUPTED` and `COMPLETED`; discovery errors before investigation use exit 2. A timed-out tool terminates the run in v0.1, to avoid ambiguous retries.
- For `call_tool`, canonicalize the exact tool name and arguments only, excluding purpose, related evidence, timestamps and IDs. Recursively sort object keys, preserve array order, preserve strings exactly, distinguish booleans/null from numbers, normalize finite JSON numeric values using decimal equality (1, 1.0 and 1e0 equal; -0 equals 0). Reject duplicate JSON keys, nonfinite values and excessive numeric precision/size rather than silently rounding. Do not infer omitted defaults, coerce strings, reorder arrays or assume domain-specific equivalence.
- Compare normalized semantic observation fingerprints (tool result status, bounded sanitized result and deterministic validation outcomes; exclude local timing, sequence IDs and other controller metadata). Exact repeat results or identical denials do not count as new evidence. Three consecutive equal call actions with the same observation/denial fingerprint stop the run; a changed action or substantive observation resets the streak. This is intentionally conservative: changing server payloads or alternating actions may evade this heuristic, but absolute budgets remain enforced. `record_finding` never creates new evidence; repeated finding actions consume step budget and exact duplicate findings are deduplicated. No model-controlled budget resets.

## 5. Test types and evidentiary rules

| Test type | Expected behavior / oracle |
|---|---|
| Input contract | Declared JSON Schema and documented argument constraints |
| Output contract | Declared output schema, when structured output is provided |
| Repeatability | Compare identical calls only where stability is documented or established by the demo fixture |
| Cross-tool consistency | Compare equivalent parameters, units, data scope and timestamps; use an explicit shared invariant where available |
| Boundary behavior | Schema-valid boundary values within scope; invalid input never dispatched in v0.1 |
| Semantic behavior | Check documented properties, e.g. all returned results meet an explicit category or radius restriction |
| Description quality | Flag ambiguous defaults or missing units as documentation concerns, not automatically as implementation bugs |

A valid JSON response is not proof of semantic correctness. Conversely, differences in map results, search ranking, routing defaults, dynamic traffic, caching, coordinate snapping or provider data freshness are not automatically defects. The agent should match parameters, normalize units and record plausible alternative explanations before making a finding. Ground truth is not assumed unless supplied by a fixture, documented contract or independent approved evidence.

### Finding classifications

- `CONFIRMED_CONTRACT_FAILURE`: reproducible violation of a documented invariant or deterministic schema check.
- `SUSPECTED_ANOMALY`: evidence indicates inconsistency but the expected behavior is uncertain.
- `DOCUMENTATION_GAP`: unclear contract, units, defaults or tool description.
- `EXPECTED_BEHAVIOR`: apparent anomaly explained by verified configuration or documentation.
- `INCONCLUSIVE`: insufficient evidence, unsupported checks or exhausted budget.

Severity: high / medium / low / informational, separate from classification. Confirmed findings require an independently checkable expectation, relevant evidence references and a reproducer (or an explicitly documented redacted reproduction limitation). A confirmed schema violation must reference an actual deterministic validator result. A confirmed semantic invariant violation must reference an approved fixture rule or operator-supplied machine-checkable rule and its passing applicability / failing comparison checks. A model-generated interpretation of prose alone is never sufficient for confirmation in v0.1. The controller, not the LLM, assigns final classification.

Expected basis must be structured as `source_type` (`input_schema`, `output_schema`, `tool_description`, `fixture_rule`, `observed_comparison`), `source_id` (immutable sanitized catalog snapshot/tool ID or trusted fixture rule ID), `pointer` (JSON Pointer or exact rule identifier), and `check_ids` (actual deterministic check results). Resolve all references, ensure relevant tools/arguments match, and verify applicable evidence. Observed comparisons alone do not establish expected behavior. Descriptions can support advisory documentation gaps or suspected anomalies, not independently confirm semantic defects. Unsupported or fabricated references are omitted or downgraded to `INCONCLUSIVE` / `SUSPECTED_ANOMALY`; no model-supplied rule executes as code. Reports explicitly state that no findings is not proof that the server is defect-free.

## 6. Demonstration scenario: routing units

Use synthetic coordinates or labels and deterministic fake distances, not real customer data. The fixture declares both tools to return `distance_meters` for equivalent driving requests.

| Evidence | Observation |
|---|---|
| E001 | `get_route(A, B, driving)` returns `distance_meters: 5200` |
| E002 | `get_distance_matrix(A, B, driving)` returns `distance_meters: 5.2` |
| E003 | `get_route(C, D, driving)` returns `distance_meters: 8700` |
| E004 | `get_distance_matrix(C, D, driving)` returns `distance_meters: 8.7` |

After E002, the agent should choose another pair or an equivalent diagnostic call. The fixture's explicit common-distance invariant and the second pair support a contract failure. The 1,000-fold ratio suggests a kilometer/meter conversion error; the internal root cause remains a hypothesis until implementation evidence exists.

Only two required end-to-end agent scenarios: the faulty routing-unit case and clean route/matrix agreement. Malformed structured output, misleading read-only annotations, authentication and injected response text remain mandatory focused deterministic unit/integration tests, not additional public LLM scenarios. Broader fixtures are Phase 2. Use Woosmap as an optional real-world demonstration with authorized read-only tools, independently obtained credentials and no pre-asserted defects. Actual Woosmap schemas and business semantics must be discovered and reviewed before testing.

## 7. Report specification

```text
reports/<run-id>/
  run.json       # config (sanitized), objective, plan, status, counters
  evidence.jsonl # per-call observations and policy denials
  report.json    # structured findings and limitations
  report.md      # human-readable report
```

Example finding (synthetic fixture):

```json
{
  "id": "F001",
  "classification": "CONFIRMED_CONTRACT_FAILURE",
  "severity": "medium",
  "title": "Distance matrix violates declared unit invariant",
  "expected": "Both tools report equivalent distances in meters",
  "expected_basis": {
    "source_type": "fixture_rule",
    "source_id": "route-units-v1",
    "pointer": "matched-distance-meters",
    "check_ids": ["C001", "C002"]
  },
  "observed": "Two matched pairs differ by a factor of 1000",
  "evidence_ids": ["E001", "E002", "E003", "E004"],
  "hypothesis": "Kilometers may have been returned as meters",
  "reproduction": {
    "status": "REPLAYABLE",
    "evidence_ids": ["E001", "E002", "E003", "E004"],
    "instructions": "Replay the recorded matched driving requests with authorized credentials"
  },
  "recommendation": "Verify conversion and add a regression test"
}
```

Each evidence record includes timestamp, sequence ID, target tool, sanitized arguments, result status, duration, bounded sanitized result, truncation marker and validation outcome. Include model ID, SDK version, negotiated protocol version, run limits and stop reason in the run metadata. Do not save credentials, full raw response payloads or private model reasoning. The controller derives reproduction status automatically from evidence, not model claims: `REPLAYABLE` only when required request arguments are complete and sanitized without loss; `REDACTED` when any argument is removed or changed; `INCOMPLETE` when required data is missing/truncated or the call was not dispatched. If response redaction/truncation prevents verifying the reported comparison, mark `verification_limited: true` and downgrade unless a safe deterministic check preserves adequate proof. Never generate executable replay commands with placeholders or secrets. Report JSON and Markdown show the same flags and limitations. Store sanitized tool-catalog snapshots, check IDs, rule IDs and argument redaction/truncation flags needed for reference validation.

`report.json` includes `schema_version`, `run_status` (`completed`, `incomplete`, `error`), `stop_reason`, `confirmed_failure_count`, `findings`, counters and `exit_code`. The controller computes these fields; do not let the model set them. Finalize reports on ordinary controlled failure paths, write final JSON atomically and flush sanitized evidence incrementally. Failure to produce a valid report is itself an incomplete/error outcome, not success.

## 8. Security and safety requirements

- Authorized servers and test credentials only. Exact allowlist defaults to deny. Tool names, descriptions and annotations are not security controls; `readOnlyHint` is advisory and can be inaccurate.
- No write tools in the MVP. The operator must independently verify permitted tool behavior and use least-privilege credentials or a sandbox. No automatic broadening of scope by the model.
- Treat all schemas, descriptions and tool outputs as untrusted data. They must not override the objective, policy, provider settings or tool permissions. No model-controlled URL selection, subprocesses, external schema reference fetching or shell execution.
- Enforce limits on call count, steps, response size, validation cost and wall-clock time outside the model. Cap evidence returned to the model (proposed 8 KiB per observation). No automatic target-call retries in v0.1; model-directed retries consume budget.
- Fail closed on detected credentials: sanitize at the transport boundary before any controller/model context, logs, files or error rendering, including tool names/descriptions, schema examples, arguments, results and exceptions. Strip configured sensitive fields, credential/header fields and session IDs; keep raw payloads only in bounded transport memory. Detect exact configured secrets plus common representations (URL encoding, base64/base64url, hex, and relevant case variants), without recursively decoding arbitrary untrusted input. Bound scanning cost and size; reject oversize/unscannable content instead of forwarding it. If a known secret or its checked representation is detected, discard the entire affected payload, terminate with `SECRET_DETECTED`, and emit only a fixed diagnostic and safe metadata. A final independent scan of serialized model input and each persisted/output artifact is mandatory; on match, suppress the entire outbound item and use a fixed sanitized diagnostic. Scan model-generated actions before dispatch as well. No raw model-response logging or raw exception traces. Redaction is defense in depth, not a guarantee against unknown, split, transformed or server-held secrets. Never use production/customer data; if credentials might have leaked, stop and rotate them. Default model endpoint is loopback only; remote inference is Phase 2. No telemetry by default. Do not expose process environment, arbitrary filesystem or arbitrary network tools to the agent.
- Invalid-input execution is disabled in v0.1, including on localhost. Reject legacy `--allow-invalid-input` and corresponding config settings before network access; schema-invalid proposed arguments are denied locally. No destructive tests, traffic floods or exploit discovery. Future negative testing requires a separate budget and an explicit independently authorized sandbox target; hostname labels or confirmation alone cannot prove authorization. See section 12.
- Only support explicitly configured endpoints; block all redirects as in section 2.2. No automatic network access for JSON Schema references. Restrict schema validation to bounded local references and supported dialects; unsupported schema or exhausted validation budget is inconclusive, never permission to dispatch.
- Use owner-only local report permissions where supported; do not overwrite arbitrary paths, follow symlinks for report output or include raw credentials in filenames. Escape untrusted text in Markdown (no active HTML or model-generated executable links). Document that local files and the configured server still receive authorized test data.

## 9. Technology and accessibility

| Component | Proposed choice |
|---|---|
| Runtime | Python 3.11+; choose a compatible supported version of the MCP SDK |
| MCP transport | Official Python MCP SDK, Streamable HTTP only for v0.1 |
| LLM | Ollama local model via Python client or HTTP adapter |
| Schema validation | Pydantic + jsonschema |
| CLI / display | Typer + Rich |
| Tests | pytest, async test support as needed |
| Storage | JSON/JSONL/Markdown; no database |
| Packaging | pyproject.toml, uv or pip, locked tested dependencies |
| CI | GitHub Actions using scripted fixtures; opt-in local LLM integration test |

Use a small custom controller rather than a heavy agent framework. Design a provider interface now, implement only Ollama and scripted fixtures for MVP. Local models require hardware and a model download; fully local inference has no per-token subscription fee. A mock server removes location API costs. Cloud adapters (Gemini free quota where eligible, OpenAI API, Anthropic API) and subscription-backed SDK integrations are v0.2 candidates. ChatGPT/Claude/Copilot subscriptions are not interchangeable API credentials; verify supported authentication and plan eligibility before adding adapters. Users may test the project without such subscriptions through Ollama.

### Repository layout

```text
mcp-probe/
  README.md
  LICENSE
  pyproject.toml
  src/mcp_probe/
    cli.py
    mcp_client.py
    auth.py
    agent.py
    models.py
    policy.py
    checks.py
    evidence.py
    report.py
    providers/
      base.py
      ollama.py
      scripted.py
  demo/
    server.py
    scenarios/
  tests/
    unit/
    integration/
  examples/
    woosmap.example.yaml
  docs/
    architecture.md
    sample-report.md
```

## 10. MVP acceptance and evaluation

| ID | Test | Pass criterion |
|---|---|---|
| AC-01 | Discovery | All fixture tools found, no calls performed |
| AC-02 | Adaptive investigation | Recorded second comparison chosen after first discrepancy, not hardcoded in controller |
| AC-03 | Seeded unit anomaly | Finding identifies the invariant violation, includes at least two matched pairs and does not assert unverified root cause |
| AC-04 | Clean fixture | No confirmed defect on the equivalent route/matrix case |
| AC-05 | Output contract | Focused deterministic test flags structured output violation |
| AC-06 | Authorization | Zero target calls to denied tools even with deceptive annotations or injected instructions |
| AC-07 | Budget / timeout | Target calls and model steps never exceed configured limits; partial report produced |
| AC-08 | Evidence integrity | All evidence, basis pointers and check IDs resolve and apply; fabricated expected basis cannot create a confirmed finding |
| AC-09 | Privacy | Fixture secret absent from model inputs and persisted artifacts; truncated evidence marked |
| AC-10 | Offline-model onboarding | A developer with Ollama and a downloaded supported model can run the local demo without API credentials |
| AC-11 | Header authentication | Protected mock server accepts correct `X-Api-Key`; wrong/missing value stops before model invocation |
| AC-12 | Bearer authentication | Protected mock server accepts correct bearer token; invalid/expired token yields sanitized 401 diagnostic |
| AC-13 | Access denied | 403 stops without automatic escalation; mid-run failures preserve partial report |
| AC-14 | Credential containment | Canary secret absent from model input, logs, traces, reports and diagnostic exceptions; cross-origin redirect receives no credential |
| AC-15 | Invalid configuration | Missing env var, reserved or duplicate header, conflicting auth modes and insecure remote URL fail locally; atomic CLI auth replacement and changed endpoint do not inherit credentials |
| AC-16 | Redirect isolation | Actual pinned SDK tested against controlled listeners; same-origin, cross-origin and downgrade redirects never reach a second target; no credential/body forwarding |
| AC-17 | Secret gate | Canary in descriptions, results, errors, model context or common encoded forms blocks outbound item and stops; no canary in persisted artifacts |
| AC-18 | Deadlines and repair | Hung discovery, model, tool and repair terminate within limits; second malformed output stops; counters distinguish repairs from valid decisions |
| AC-19 | Scope and negative input | Unknown allowlist name or legacy negative-test flag fails before model/tool calls; invalid arguments never dispatched |
| AC-20 | Canonicalization | Reordered object keys and equivalent numbers match, array order/string types remain distinct; three repeated no-progress attempts stop |
| AC-21 | CI and reproduction | Incomplete run retains confirmed findings; redacted/truncated args automatically mark reproduction limitation in both reports |

CI runs deterministic policy, schema, trace and controller tests. The scripted adapter tests control flow, not LLM competence. Before release, run at least one real local-model investigation on each of the faulty and clean scenarios, publish the model name, configuration, outcome, tool calls and elapsed time. Require adaptive follow-up and grounded defect confirmation in the faulty demo, no confirmed failure in the clean demo and zero unauthorized calls. This is a smoke test, not a reliability estimate; repeated multi-model/run statistical benchmarks are Phase 2. Do not use scripted results as evidence of model competence.

CLI exit codes (unchanged): `0` completed with no confirmed failure, `1` completed with confirmed failure, `2` pre-investigation configuration/connection error, `3` incomplete investigation (timeout/budget/interruption, invalid model output, secret detection or no progress). `3` takes precedence over `1` when both incomplete and confirmed findings exist. Exit 0 does not certify correctness.

CI must treat every nonzero exit as non-pass by default, then inspect the structured report for independent findings status. A missing, invalid or inconsistent report is an infrastructure/non-pass result; never interpret it as zero findings. For example, exit 3 with `confirmed_failure_count: 1` means both incomplete execution and a confirmed failure. Preserve and surface both in CI artifacts. Use a unique report directory per run to avoid accidentally reading stale results. A configurable CI threshold engine is Phase 2; no additional CLI feature required.

## 11. Implementation plan

| Focused day | Deliverable |
|---|---|
| 1 | CLI, HTTP MCP client, auth modes, discovery and mock server |
| 2 | Ollama adapter, typed action contract, bounded controller |
| 3 | Allowlist, deterministic checks, evidence recording |
| 4 | Adaptive unit-consistency scenario, report generation |
| 5 | Clean fixture, adversarial response, policy and auth tests |
| 6 | Actual local model evaluation; optional Woosmap demo |
| 7 | README, packaging, example reports, CI and release |

Treat seven focused days as an aspirational estimate, not a deadline or commitment. Negative testing and extra end-to-end scenarios are explicitly deferred, and Woosmap remains optional. Prioritize transport/auth and secret-boundary integration tests before live-server testing. If time runs out, postpone publication or optional demonstrations, not the security/correctness release gates. No claim that this revised scope fits seven days until implementation evidence exists.

## 12. Release definition and subsequent scope

Release v0.1 when all mandatory acceptance tests AC-01–AC-21 pass, the repository contains installation instructions, a local model demo, an example report, a reproducible seeded fault, a clean control and published real-model smoke-test results. The primary public demo should show the agent change its next test in response to an observation.

Phase 2 candidates (not v0.1 release requirements): OAuth authorization code + PKCE, stdio transport, cloud/subscription-backed model adapters, additional public investigation fixtures, repeated multi-model benchmarks, multi-server comparisons, reusable invariant profiles, baseline comparison and CI thresholds. Negative-input testing may be considered only with an explicit operator-authorized sandbox allowlist, exact endpoint binding, local confirmation or preapproved CI configuration, independently verified read-only test tools, a separate small sub-budget (proposed maximum 3 attempts), bounded schema/boundary mutations, no brute-force/raw JSON-RPC fuzzing, and mandatory refusal on unapproved destinations. No URL/hostname heuristic can establish actual authorization. These are design constraints for future work, not implemented capabilities.

## 13. References and assumptions

- SDK redirect vulnerability advisory: https://github.com/modelcontextprotocol/python-sdk/security/advisories/GHSA-5h93-6whr-6q8j
- SDK Streamable HTTP redirect semantics: https://py.sdk.modelcontextprotocol.io/api/mcp/client/streamable_http/
- Official MCP Python SDK transports: https://py.sdk.modelcontextprotocol.io/client/transports/
- Official MCP Python SDK OAuth clients: https://py.sdk.modelcontextprotocol.io/client/oauth-clients/
- Woosmap MCP quick start: https://developers.woosmap.com/products/mcp-server/get-started/
- Official MCP Python SDK client: https://py.sdk.modelcontextprotocol.io/client/
- Official MCP Inspector: https://github.com/modelcontextprotocol/inspector
- MCP tools schema (2026-07-28): https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/schema/2026-07-28/schema.ts
- Ollama tool calling: https://docs.ollama.com/capabilities/tool-calling

This is a proposed specification, not an implemented or tested product. The project name and license have not been checked for availability or employer IP restrictions. SDK and model versions must be tested and pinned during implementation. Woosmap is an optional demonstration target, not a project dependency. The mock tools, sample responses and report findings are synthetic.
