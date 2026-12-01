import asyncio
import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from mcp_probe.auth import endpoint, transport_headers
from mcp_probe.cli import app, preflight
from mcp_probe.config import ConfigError, EnvironmentRef, HeaderAuth
from mcp_probe.demo import FixtureModelError, ollama_follow_up


@pytest.mark.parametrize("url", [
    "http://example.com/mcp", "http://127.1/mcp", "http://[::1]extra/mcp",
    "https://user@example.com/mcp", "https://example.com/mcp?",
])
def test_endpoint_rejects_insecure_or_ambiguous_authority(url):
    with pytest.raises(ConfigError):
        endpoint(url)


def test_endpoint_normalizes_default_port_without_merging_paths():
    assert endpoint("HTTPS://EXAMPLE.COM:443/mcp") == "https://example.com/mcp"
    assert endpoint("https://example.com/mcp/") != endpoint("https://example.com/mcp")


def test_changed_endpoint_accepts_explicit_auth_without_inheriting_file_credentials(tmp_path):
    config = tmp_path / "config.yml"
    config.write_text("server: {url: 'https://example.com/old', auth: {type: bearer}}\nmax_calls: 4")
    settings = preflight(config, "https://example.com/new", auth="none")
    assert settings.server.auth.type == "none"
    assert settings.max_calls == 4


def test_header_resolution_rejects_reserved_case_variants():
    auth = HeaderAuth(type="headers", headers={"mCp-Session-ID": EnvironmentRef(env="CANARY")})
    with pytest.raises(ConfigError, match="reserved"):
        transport_headers(auth, {"CANARY": "fixture-value"})


@pytest.mark.parametrize(("flags", "exit_code"), [([], 1), (["--clean"], 0)])
def test_offline_demo_report_round_trip(tmp_path, flags, exit_code):
    runner = CliRunner()
    demo = runner.invoke(app, ["demo", "--scenario", "route-units", "--output", str(tmp_path), *flags])
    assert demo.exit_code == exit_code, demo.output
    report_dir = Path(demo.output.strip())
    result = runner.invoke(app, ["report", "--run", str(report_dir / "run.json")])
    assert result.exit_code == exit_code, result.output
    assert f"Confirmed failures: {exit_code}" in result.output
    assert len((report_dir / "evidence.jsonl").read_text().splitlines()) == (4 if exit_code else 2)


@pytest.mark.parametrize("decision", [True, False, None])
def test_ollama_fixture_decision_controls_follow_up(monkeypatch, tmp_path, decision):
    calls = []

    async def decide(model, observations):
        trace = next(tmp_path.glob("*/evidence.jsonl"))
        assert len(trace.read_text().splitlines()) == 2
        calls.append((model, [item["result"]["distance_meters"] for item in observations]))
        if decision is None:
            raise FixtureModelError("OLLAMA_INVALID_DECISION")
        return decision

    monkeypatch.setattr("mcp_probe.demo.ollama_follow_up", decide)
    result = CliRunner().invoke(app, ["demo", "--scenario", "route-units", "--provider", "ollama",
                                      "--model", "test-model", "--output", str(tmp_path)])
    assert calls == [("test-model", [5200, 5.2])]
    path = next(tmp_path.glob("*/report.json"))
    report = json.loads(path.read_text())
    expected_exit = 3 if decision is None else int(decision)
    assert result.exit_code == report["exit_code"] == expected_exit
    assert report["counters"]["completed_observations"] == (4 if decision else 2)
    if decision is None:
        assert report["run_status"] == "incomplete"


def test_saved_fixture_report_rejects_fabricated_evidence_reference(tmp_path):
    runner = CliRunner()
    demo = runner.invoke(app, ["demo", "--scenario", "route-units", "--output", str(tmp_path)])
    assert demo.exit_code == 1
    directory = Path(demo.output.strip())
    report_path = directory / "report.json"
    report = json.loads(report_path.read_text())
    report["findings"][0]["evidence_ids"][0] = "E999"
    report_path.write_text(json.dumps(report))
    result = runner.invoke(app, ["report", "--run", str(directory / "run.json")])
    assert result.exit_code == 3
    assert "Cannot verify fixture evidence" in result.output


@pytest.mark.parametrize("content, expected", [
    ('{"follow_up":true}', True), ('{"follow_up":false}', False),
    ('{"follow_up":"true"}', None), ('{"follow_up":true,"tool":"unexpected"}', None),
    ('{"follow_up":false,"follow_up":true}', None),
])
def test_ollama_adapter_uses_only_synthetic_results_and_typed_decision(content, expected):
    def handle(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        body = json.loads(request.content)
        assert body["stream"] is False
        assert json.loads(body["messages"][1]["content"]) == {
            "observed_distances_meters": [5200, 5.2], "comparison": "mismatch",
        }
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"done": True, "message": {"content": content}})

    request = ollama_follow_up("local-model", [{"result": {"distance_meters": 5200}, "id": "E001"},
                                              {"result": {"distance_meters": 5.2}, "id": "E002"}],
                                transport=httpx.MockTransport(handle))
    if expected is None:
        with pytest.raises(FixtureModelError, match="OLLAMA_INVALID_DECISION"):
            asyncio.run(request)
    else:
        assert asyncio.run(request) is expected
