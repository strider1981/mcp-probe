# Current architecture

`mcp-probe discover` loads strict configuration and validates authentication before I/O. The transport resolves only named credential references. HTTP requests are bound to a single origin and path. For `localhost`, the client pins a literal loopback address and preserves the original HTTP authority. The response hook rejects redirects before SDK processing. Discovery initializes the SDK session and reads the paginated catalog under one deadline. Discovery never dispatches tools.

`mcp-probe demo` runs a bundled `FastMCP` fixture through an in-process Streamable HTTP transport. Only two predetermined routing pairs are available. The controller gathers the first route and matrix result and flushes each observation to JSONL. The scripted adapter compares the first values directly. The Ollama adapter receives those same two synthetic values and returns a typed boolean that decides whether to compare the second pair. Deterministic checks require two distinct, matched disagreements before producing the fixture finding.

`mcp-probe report` checks the saved run status, counters, and exit code. For a routing fixture, it also recomputes the finding from the evidence trace and checks that the saved references agree.

The current `run` entry point implements preflight. General live investigation and release acceptance are tracked in the [implementation plan](../mcp-probe-implementation-plan-v0.1.2.md).
