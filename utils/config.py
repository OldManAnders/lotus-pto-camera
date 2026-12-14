"""
Loader for the LOTUS-PTO configuration tree.
The directory gives the kind, the file stem gives the name, and the YAML body gives the values.

    config/rigs/<rig>.yaml                  hardware blocks of one rig
    config/cameras/<model>.yaml             camera defaults and presets
    config/microcontrollers/<model>.yaml    lighting defaults and presets
"""
import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Union
import yaml


class ConfigError(ValueError):
    """Raised when a config file is missing or malformed."""

@dataclass(frozen=True)
class PSUConfig:
    """Switched endpoint PSU settings for one rig."""
    type: str
    host: str
    username: str
    password: str
    switch_mac: str
    port: int
    verify_ssl: bool = False
    warmup_sec: int = 10


@dataclass(frozen=True)
class CameraConfig:
    """Camera hardware settings for one rig."""
    model: str
    ip: Optional[str] = None


@dataclass(frozen=True)
class MicrocontrollerConfig:
    """Microcontroller hardware settings for one rig."""
    model: str
    ip: Optional[str] = None
    port: int = 80


@dataclass(frozen=True)
class RigConfig:
    """Hardware blocks of one rig; an absent block is ``None``."""
    name: str
    camera: Optional[CameraConfig] = None
    microcontroller: Optional[MicrocontrollerConfig] = None
    psu: Optional[PSUConfig] = None


Presets = Dict[str, Dict[str, Any]]


@dataclass(frozen=True)
class Config:
    """Loaded configuration tree, keyed kind, name, then preset."""

    rigs: Dict[str, RigConfig]
    cameras: Dict[str, Presets]
    microcontrollers: Dict[str, Presets]

    def get_rig(self, name: str) -> RigConfig:
        """Return rig ``name``."""
        try:
            return self.rigs[name]
        except KeyError:
            raise ConfigError("Unknown rig '{}'. Available: {}".format(
                name, ", ".join(sorted(self.rigs)) or "none")) from None

    def get_named_config(self, kind: str, name: str,
                         model: str) -> Dict[str, Any]:
        """Return a copy of preset ``name`` for ``model``.

        Args:
            kind: ``camera`` or ``lights``.
            name: Preset name.
            model: Camera or microcontroller model name.
        """
        presets = self.cameras if kind == "camera" else self.microcontrollers
        model_presets = presets.get(model, {})
        if name not in model_presets:
            raise ConfigError(
                "Unknown {} preset '{}' for model '{}'. Available: {}".format(
                    kind, name, model,
                    ", ".join(sorted(model_presets)) or "none"))
        return copy.deepcopy(model_presets[name])


def load_config(path: Union[str, Path] = "config") -> Config:
    """Parse the configuration tree rooted at ``path``."""
    root = Path(path)
    rigs = _load_dir(root / "rigs", _load_rig)
    cameras = _load_dir(root / "cameras", _load_model)
    microcontrollers = _load_dir(root / "microcontrollers", _load_model)
    for rig in rigs.values():
        for part, models in (("camera", cameras),
                             ("microcontroller", microcontrollers)):
            block = getattr(rig, part)
            if block is not None and block.model not in models:
                raise ConfigError(
                    "Rig '{}' references unknown {} model '{}'".format(
                        rig.name, part, block.model))
    return Config(rigs, cameras, microcontrollers)


def _load_dir(directory: Path,
              loader: Callable[[Path], Any]) -> Dict[str, Any]:
    """Load every ``*.yaml`` file in ``directory`` by stem."""
    if not directory.is_dir():
        raise ConfigError("Missing config directory: {}".format(directory))
    loaded = {}
    for path in sorted(directory.glob("*.yaml")):
        if "_" in path.stem:
            raise ConfigError(
                "Config name '{}' must not contain '_' ({})".format(
                    path.stem, path))
        loaded[path.stem] = loader(path)
    return loaded


def _load_yaml(path: Path) -> Dict[str, Any]:
    """Load one YAML file and require a top-level mapping."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError("Invalid YAML in {}: {}".format(path, exc)) from exc
    if not isinstance(data, dict):
        raise ConfigError("{} must be a mapping".format(path))
    return data


def _load_rig(path: Path) -> RigConfig:
    """Parse one rig file; its stem is the rig name."""
    data = _load_yaml(path)
    return RigConfig(
        name=path.stem,
        camera=_block(CameraConfig, data, "camera"),
        microcontroller=_block(MicrocontrollerConfig, data, "microcontroller"),
        psu=_block(PSUConfig, data, "psu"),
    )


def _block(cls: Any, data: Dict[str, Any], key: str) -> Any:
    """Build one hardware block, or return ``None`` when it is absent."""
    if key not in data:
        return None
    try:
        return cls(**data[key])
    except TypeError as exc:
        raise ConfigError("Invalid '{}' block: {}".format(key, exc)) from exc


def _load_model(path: Path) -> Presets:
    """Parse one model file into resolved presets; its stem is the model."""
    data = _load_yaml(path)
    defaults = data.get("defaults") or {}
    presets = data.get("presets") or {}
    if not isinstance(defaults, dict) or not isinstance(presets, dict):
        raise ConfigError(
            "defaults and presets of {} must be mappings".format(path.name))
    resolved: Presets = {}

    def resolve(name: str, chain: tuple = ()) -> Dict[str, Any]:
        if name in resolved:
            return resolved[name]
        if name in chain:
            raise ConfigError("Preset cycle in {}: {}".format(
                path.name, " -> ".join(chain + (name,))))
        if name not in presets:
            raise ConfigError("Unknown base preset '{}' in {}".format(
                name, path.name))
        entry = presets[name] or {}
        if not isinstance(entry, dict):
            raise ConfigError("Preset '{}' in {} must be a mapping".format(
                name, path.name))
        entry = dict(entry)
        base = entry.pop("base", None)
        if base is not None and not isinstance(base, str):
            raise ConfigError("Preset '{}' in {} has a non-string base".format(
                name, path.name))
        parent = resolve(base, chain + (name,)) if base else defaults
        resolved[name] = _merge(parent, entry)
        return resolved[name]

    return {name: resolve(name) for name in presets}


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Return ``override`` merged onto ``base`` recursively."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged
