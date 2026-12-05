"""Settings for the tool and the reader for the YAML config file.

- `StrictLoader.construct_mapping`: reads YAML but refuses repeated or non-text keys.
- `Settings` and its child classes (`Server`, `NoAuth`, `BearerAuth`, `HeaderAuth`,
  `ModelSettings`, `Configuration`): describe which settings are allowed and their
  default values. Unknown keys and wrong types are rejected.
- `read_config`: loads the YAML file and returns a checked `Configuration`. Any problem
  is raised as a `ConfigError` with a plain message.
"""
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError


ENV_NAME = r"^[A-Za-z_][A-Za-z0-9_]*$"


class ConfigError(ValueError):
    pass


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            name = self.construct_object(key)
            if not isinstance(name, str) or name in seen:
                raise ConfigError("Invalid or duplicate configuration key.")
            seen.add(name)
        return super().construct_mapping(node, deep)


class Settings(BaseModel):
    """Base for all settings classes. Unknown keys and wrong types are not accepted."""
    model_config = ConfigDict(extra="forbid", strict=True)


class EnvironmentRef(Settings):
    """Name of an environment variable (`env`) that holds a secret. The secret itself is never kept here."""
    env: str = Field(pattern=ENV_NAME)


class NoAuth(Settings):
    """Used when the server needs no login. `type` is always `none`."""
    type: Literal["none"] = "none"


class BearerAuth(Settings):
    """Login with a bearer token. `token_env` is the environment variable holding the token
    (`MCP_PROBE_TOKEN` if not given)."""
    type: Literal["bearer"]
    token_env: str = Field(default="MCP_PROBE_TOKEN", pattern=ENV_NAME)


class HeaderAuth(Settings):
    """Login with custom headers. `headers` maps each header name to the environment variable
    holding its value. At least one header is a must."""
    type: Literal["headers"]
    headers: dict[str, EnvironmentRef] = Field(min_length=1)


class Server(Settings):
    """The MCP server to be tested: its `url` and how to log in (`auth`, no login by default)."""
    url: str = Field(min_length=1)
    auth: NoAuth | BearerAuth | HeaderAuth = Field(default_factory=NoAuth, discriminator="type")


class ModelSettings(Settings):
    """Which AI model to use: the `provider` (`ollama` or `scripted`), the `model` name and
    the `base_url` where Ollama is running."""
    provider: Literal["ollama", "scripted"] = "ollama"
    model: str | None = None
    base_url: str = "http://localhost:11434"


class Configuration(Settings):
    """All the settings for one run, put together.

    - `server`, `llm`: the server under test and the model.
    - `allow_tool`: the only tools the model is permitted to call.
    - `max_calls`, `max_steps`: upper limits on tool calls and on model requests.
    - `timeout`, `run_timeout`, `discovery_timeout`, `llm_timeout`: time limits in seconds for
      one tool call, the whole run, tool discovery and one model request.
    - `output`: the folder for the report. A new one is created under `reports/` if not given.
    """
    server: Server
    llm: ModelSettings = Field(default_factory=ModelSettings)
    allow_tool: list[str] = Field(default_factory=list)
    max_calls: PositiveInt = 20
    max_steps: PositiveInt = 30
    timeout: PositiveInt = 15
    run_timeout: PositiveInt = 300
    discovery_timeout: PositiveInt = 30
    llm_timeout: PositiveInt = 60
    output: str | None = None


def read_config(path: Path) -> Configuration:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=StrictLoader)
        return Configuration.model_validate(data)
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError, RecursionError) as exc:
        raise ConfigError("Cannot read or validate configuration.") from None
