from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError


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
    model_config = ConfigDict(extra="forbid", strict=True)


class EnvironmentRef(Settings):
    env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")


class NoAuth(Settings):
    type: Literal["none"] = "none"


class BearerAuth(Settings):
    type: Literal["bearer"]
    token_env: str = Field(default="MCP_PROBE_TOKEN", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")


class HeaderAuth(Settings):
    type: Literal["headers"]
    headers: dict[str, EnvironmentRef] = Field(min_length=1)


class Server(Settings):
    url: str = Field(min_length=1)
    auth: NoAuth | BearerAuth | HeaderAuth = Field(default_factory=NoAuth, discriminator="type")


class ModelSettings(Settings):
    provider: Literal["ollama", "scripted"] = "ollama"
    model: str | None = None
    base_url: str = "http://localhost:11434"


class Configuration(Settings):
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
