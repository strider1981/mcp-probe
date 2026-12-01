# Local Ollama fixture smoke test

On December 1, 2026, both routing fixtures completed on Windows with Python 3.12, MCP SDK 1.30.0 and negotiated protocol `2025-11-25`. Ollama 0.40.19 served `qwen2.5:0.5b` (model ID `a8b0c5157701`) on loopback. The adapter used a structured boolean response, temperature 0, a 64-token generation cap and a 60-second request deadline.

| Fixture | Tool calls in order | Elapsed | Confirmed findings | Exit |
|---|---|---:|---:|---:|
| Faulty | Route A→B, matrix A→B, route C→D, matrix C→D | 813 ms | 1 | 1 |
| Clean | Route A→B, matrix A→B | 610 ms | 0 | 0 |

The first real-model attempt stopped after the first faulty comparison. After the adapter included the observed comparison result alongside the two distances, the model requested the second pair for the faulty fixture and stopped after the first pair for the clean fixture. The fixture rule confirmed the failure from both mismatches. The result covers the bundled fixture workflow.
