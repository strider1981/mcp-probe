# Current architecture

`mcp-probe discover` loads strict configuration and validates authentication before I/O. The transport resolves only named credential references. HTTP requests are bound to a single origin and path. For `localhost`, the client pins a literal loopback address and preserves the original HTTP authority. The response hook rejects redirects before SDK processing. Discovery initializes the SDK session and reads the paginated catalog under one deadline. Discovery never dispatches tools.

`mcp-probe demo` runs a bundled `FastMCP` fixture through an in-process Streamable HTTP transport. Only two predetermined routing pairs are available. The controller gathers the first route and matrix result and flushes each observation to JSONL. The scripted adapter compares the first values directly. The Ollama adapter receives those same two synthetic values and returns a typed boolean that decides whether to compare the second pair. Deterministic checks require two distinct, matched disagreements before producing the fixture finding.

`mcp-probe report` checks the saved run status, counters, and exit code. For a routing fixture, it also recomputes the finding from the evidence trace and checks that the saved references agree.

`mcp-probe run` reuses the discovery transport and keeps one SDK session open for the whole investigation. `agent.Controller` owns the loop, budgets and policy; the model only proposes. Each model request counts as a step and gets at most one repair, which carries a fixed error code and a field path, never the invalid text. A `call_tool` attempt is counted, checked against the exact allowlist and the tool's input schema (`checks.validate`), then sent once through `session.send_request` with no retry. The SDK's own `call_tool` is bypassed so that output-schema violations become recorded checks instead of exceptions. A timed-out call is recorded as `outcome_unknown` and ends the run.

Design decisions for `run`:

- Stop reasons beyond the specification's list: `LLM_FAILURE` (provider error), `TRANSPORT_FAILURE` (session lost mid-run) and `INTERNAL_ERROR` (reported with status `error`).
- Schema support: drafts 2020-12 (default), 2019-09 and 07, at most 5000 nodes and depth 64, local `#` references only. Anything else is `unsupported`, which denies dispatch for inputs and yields an inconclusive check for outputs. A declared output schema with no `structuredContent` is a failed check.
- Numbers in model output: at most 17 significant digits and a decimal exponent within ±308; duplicate keys and nonfinite values are rejected.
- Bounds: 8 KiB per stored result or argument set, 64 KiB of observations per model request (newest first), 256 KiB per model response, 5 seconds (or a quarter of a short run) reserved for finalization.
- No-progress: three consecutive identical calls with an identical result or denial stop the run. `record_finding` does not reset the streak.
- Denials are trace records with a sequence number and no evidence ID, so a finding cannot cite them.
- Findings: only a failed `output_schema` check on cited evidence confirms. No fixture or operator rules exist for live runs, so `fixture_rule` bases are dropped. A basis that does not resolve against the catalog snapshot is omitted.
- Secrets: the transport guard scans every HTTP payload; the controller scans each model request and response, each trace line and each final artifact. A hit stops the run with `SECRET_DETECTED`, and a hit in a final artifact suppresses the report.

Release acceptance is tracked in the [implementation plan](../mcp-probe-implementation-plan-v0.1.2.md).
