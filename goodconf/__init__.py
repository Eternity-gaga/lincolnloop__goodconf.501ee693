"""
Transparently load variables from environment or JSON/YAML file.
"""

# Note: the following line is included to ensure Python3.9 compatibility.
from __future__ import annotations

import errno
import json
import logging
import os
import sys
from functools import partial
from io import StringIO
from types import GenericAlias
from typing import TYPE_CHECKING, cast, get_args

from pydantic._internal._config import config_keys
from pydantic.fields import Field, PydanticUndefined
from pydantic.main import _object_setattr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

if TYPE_CHECKING:
    from typing import Any

    from pydantic.fields import FieldInfo


__all__ = ["GoodConf", "GoodConfConfigDict", "Field"]

log = logging.getLogger(__name__)


class GoodConfConfigDict(SettingsConfigDict):
    # configuration file to load
    file_env_var: str | None
    # if no file is given, try to load a configuration from these files in order
    default_files: list[str] | None


# Note: code from pydantic-settings/pydantic_settings/main.py:
# Extend `config_keys` by pydantic settings config keys to
# support setting config through class kwargs.
# Pydantic uses `config_keys` in `pydantic._internal._config.ConfigWrapper.for_model`
# to extract config keys from model kwargs, So, by adding pydantic settings keys to
# `config_keys`, they will be considered as valid config keys and will be collected
# by Pydantic.
config_keys |= set(GoodConfConfigDict.__annotations__.keys())


def _load_config(path: str) -> dict[str, Any]:
    """
    Given a file path, parse it based on its extension (YAML, TOML or JSON)
    and return the values as a Python dictionary. JSON is the default if an
    extension can't be determined.
    """
    __, ext = os.path.splitext(path)
    if ext in [".yaml", ".yml"]:
        import ruamel.yaml

        yaml = ruamel.yaml.YAML(typ="safe", pure=True)
        loader = yaml.load
    elif ext == ".toml":
        try:
            import tomllib

            def load(stream):
                return tomllib.loads(f.read())
        except ImportError:  # Fallback for Python < 3.11
            import tomlkit

            def load(stream):
                return tomlkit.load(f).unwrap()

        loader = load

    else:
        loader = json.load
    with open(path) as f:
        config = loader(f)
    return config or {}


def _find_file(filename: str, require: bool = True) -> str | None:
    if not os.path.exists(filename):
        if not require:
            return None
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), filename)
    return os.path.abspath(filename)


def _fieldinfo_to_str(field_info: FieldInfo) -> str:
    """
    Return the string representation of a pydantic.fields.FieldInfo.
    """
    if isinstance(field_info.annotation, type) and not isinstance(
        field_info.annotation, GenericAlias
    ):
        # For annotation like <class 'int'>, we use its name ("int").
        field_type = field_info.annotation.__name__
    else:
        if str(field_info.annotation).startswith("typing."):
            # For annotation like typing.Literal['a', 'b'], we use
            # its string representation, but without "typing." ("Literal['a', 'b']").
            field_type = str(field_info.annotation)[len("typing.") :]
        else:
            # For annotation like list[str], we use its string
            # representation ("list[str]").
            field_type = field_info.annotation
    return field_type


def initial_for_field(name: str, field_info: FieldInfo) -> Any:
    try:
        json_schema_extra = field_info.json_schema_extra or {}
        if not callable(json_schema_extra["initial"]):
            raise ValueError(f"Initial value for `{name}` must be a callable.")
        return field_info.json_schema_extra["initial"]()
    except KeyError:
        if (
            field_info.default is not PydanticUndefined
            and field_info.default is not ...
        ):
            return field_info.default
        if field_info.default_factory is not None:
            return field_info.default_factory()
    if type(None) in get_args(field_info.annotation):
        return None
    return ""


class FileConfigSettingsSource(PydanticBaseSettingsSource):
    """
    Source class for loading values provided during settings class initialization.
    """

    def __init__(self, settings_cls: type[BaseSettings]):
        super().__init__(settings_cls)

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        # Nothing to do here. Only implement the return statement to make mypy happy
        return None, "", False

    def __call__(self) -> dict[str, Any]:
        settings = cast(GoodConf, self.settings_cls)
        selected_config_file = None
        if cfg_file := self.current_state.get("_config_file"):
            selected_config_file = cfg_file
        elif (file_env_var := settings.model_config.get("file_env_var")) and (
            cfg_file := os.environ.get(file_env_var)
        ):
            selected_config_file = _find_file(cfg_file)
        else:
            for filename in settings.model_config.get("default_files") or []:
                selected_config_file = _find_file(filename, require=False)
                if selected_config_file:
                    break
        if selected_config_file:
            values = _load_config(selected_config_file)
            log.info("Loading config from %s", selected_config_file)
        else:
            values = {}
            log.info("No config file specified. Loading with environment variables.")
        return values

    def __repr__(self) -> str:
        return "FileConfigSettingsSource()"


class GoodConf(BaseSettings):

    def __init__(self, load: bool=False, config_file: (str | None)=None, **kwargs) ->None:
        """
        :param load: load config file on instantiation [default: False].
        :param config_file: path to config file to load [default: None].
        
        A docstring defined on the class should be a plain-text description
        used as a header when generating a configuration file.
        """
        self._config_file = config_file
        if load:
            self.load(config_file)
        super().__init__(**kwargs)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Load environment variables before init"""
        return (
            FileConfigSettingsSource(settings_cls),
            env_settings,
            init_settings,
            dotenv_settings,
            file_secret_settings,
        )

    model_config = GoodConfConfigDict()

    def _settings_build_values(self, init_kwargs: dict[str, Any], **kwargs) -> dict[str, Any]:
        """Build values for settings, including config file if specified."""
        values = super()._settings_build_values(init_kwargs, **kwargs)
        if self._config_file:
            file_values = _load_config(self._config_file)
            values.update(file_values)
        return values

    def _load(self, _config_file: (str | None)=None, _init_config_file: (str | None)=None, **kwargs):
        """Internal method to load configuration."""
        if _config_file:
            self._config_file = _config_file
        if self._config_file:
            values = _load_config(self._config_file)
            for key, value in values.items():
                _object_setattr(self, key, value)

    def load(self, filename: (str | None)=None) -> None:
        """Load configuration from file."""
        if filename:
            self._config_file = filename
        if self._config_file:
            self._load()

    @classmethod
    def get_initial(cls, **override) -> dict:
        """Get initial configuration values with optional overrides."""
        initial = {}
        for name, field in cls.model_fields.items():
            initial[name] = override.get(name, initial_for_field(name, field))
        return initial

    @classmethod
    def generate_yaml(cls, **override) -> str:
        """Dumps initial config in YAML"""
        import ruamel.yaml
        yaml = ruamel.yaml.YAML()
        yaml.indent(mapping=2, sequence=4, offset=2)
        string_stream = StringIO()
        yaml.dump(cls.get_initial(**override), string_stream)
        return string_stream.getvalue()

    @classmethod
    def generate_json(cls, **override) -> str:
        """Dumps initial config in JSON"""
        return json.dumps(cls.get_initial(**override), indent=2)

    @classmethod
    def generate_toml(cls, **override) -> str:
        """Dumps initial config in TOML"""
        import tomlkit
        return tomlkit.dumps(cls.get_initial(**override))

    @classmethod
    def generate_markdown(cls) -> str:
        """Documents values in markdown"""
        output = [f"# {cls.__name__} Configuration"]
        if cls.__doc__:
            output.append(cls.__doc__.strip())
        output.append("\n## Configuration Options\n")
        
        for name, field in cls.model_fields.items():
            field_type = _fieldinfo_to_str(field)
            default = initial_for_field(name, field)
            output.append(
                f"### `{name}`\n"
                f"- **Type**: `{field_type}`\n"
                f"- **Default**: `{default}`\n"
            )
            if field.description:
                output.append(f"- **Description**: {field.description}\n")
        return "\n".join(output)

    def django_manage(self, args: (list[str] | None)=None):
        """Run Django management command with current configuration."""
        if args is None:
            args = sys.argv[1:]
        from django.core.management import execute_from_command_line
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django.conf.global_settings")
        execute_from_command_line(["manage.py"] + args)
