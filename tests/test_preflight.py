import pytest
from typer.testing import CliRunner

from mcp_probe.cli import app
from mcp_probe.config import ConfigError, read_config


@pytest.mark.parametrize("extra", [
    "max_calls: 3\nmax_calls: 4",
    "allow_invalid_input: true",
    "max_calls: 0",
    "llm: {unknown: secret-marker}",
])
def test_invalid_config(tmp_path, extra):
    path = tmp_path / "config.yaml"
    path.write_text("server: {url: 'http://localhost/mcp'}\n" + extra)
    result = CliRunner().invoke(app, ["discover", "--config", str(path)])
    assert result.exit_code == 2
    assert "configuration" in result.output
    assert "secret-marker" not in result.output


def test_auth_modes_are_exclusive(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("server: {url: 'http://localhost/mcp', auth: {type: none, token_env: TOKEN}}")
    with pytest.raises(ConfigError):
        read_config(path)


def test_defaults_and_overrides(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("server: {url: 'http://localhost/mcp'}\nmax_calls: 4")
    config = read_config(path)
    assert config.max_calls == 4
    assert config.max_steps == 30
    assert config.server.auth.type == "none"
