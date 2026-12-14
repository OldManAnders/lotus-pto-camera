"""
Loader for the LOTUS-PTO configuration tree.

Rigs and models are one file per name: the directory gives the kind, the file
stem gives the name, and the YAML body gives the values. Presets differ: their
kind comes from one of the two fixed file names below, and their names are the
top-level keys of that file.

    config/rigs/<rig>.yaml                 hardware blocks of one rig
    config/cameras/<model>.yaml            camera defaults, nothing else
    config/microcontrollers/<model>.yaml   lighting defaults, nothing else
    config/presets/camera_configs.yaml     camera presets, keyed by preset name
    config/presets/lighting_configs.yaml   lighting presets, keyed by name

A preset is a flat overwrite mapping merged onto the ``defaults:`` of every
model it lists in ``compatible_models:``. A child preset carries ``base:``
instead and inherits its root's list; ``base:`` resolves within the same preset
file only. Every loaded model also gets a ``default`` preset equal to its
defaults.

YAML merge keys (``<<:``) are accepted and expanded before validation. A preset
body must stay flat: a value that is itself a mapping is an error, because an
overwrite is a leaf value that every compatible model would share by reference.
"""
import copy
from dataclasses import dataclass
from pathlib import Path
from typing import (Any, Callable, Dict, List, NamedTuple, Optional, Tuple,
                    Union)
import yaml


class ConfigError(ValueError):
    """Raised when a config file is missing or malformed."""


_MERGE_KEY_TAGS = frozenset(("tag:yaml.org,2002:merge",
                             "tag:yaml.org,2002:value"))


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects a repeated key in one mapping."""

    def construct_mapping(self, node: Any, deep: bool = False) -> Any:
        """Build one mapping, raising ``ConfigError`` on a repeated key.

        Only keys written out in this mapping are compared, so a ``<<:`` merge
        anchor is allowed, as is an explicit key that overrides a merged one.
        """
        seen: List[Any] = []
        for key_node, _ in node.value:
            if key_node.tag in _MERGE_KEY_TAGS:
                continue
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ConfigError("Duplicate key '{}' at line {}".format(
                    key, key_node.start_mark.line + 1))
            seen.append(key)
        return super().construct_mapping(node, deep=deep)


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


class _Kind(NamedTuple):
    """Files and store of one preset kind."""
    preset_file: str
    defaults_dir: str
    store: Callable[["Config"], Dict[str, Presets]]


_KINDS = {"camera": _Kind("camera_configs.yaml", "cameras",
                          lambda config: config.cameras),
          "lights": _Kind("lighting_configs.yaml", "microcontrollers",
                          lambda config: config.microcontrollers)}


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

        Returns:
            The preset values merged onto the model's defaults, without the
            ``compatible_models`` and ``base`` meta keys.

        Raises:
            ConfigError: If ``kind`` is unknown, or ``model`` does not list
                ``name``.
        """
        entry = _KINDS.get(kind)
        if entry is None:
            raise ConfigError(
                "Unknown preset kind '{}'. Available: {}".format(
                    kind, ", ".join(sorted(_KINDS))))
        model_presets = entry.store(self).get(model, {})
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
    defaults = {kind: _load_dir(root / spec.defaults_dir,
                                _load_model_defaults)
                for kind, spec in _KINDS.items()}
    presets = root / "presets"
    _check_preset_dir(presets)
    cameras = _build_preset_store(presets, "camera", defaults["camera"])
    microcontrollers = _build_preset_store(presets, "lights",
                                           defaults["lights"])
    for rig in rigs.values():
        for part, models in (("camera", cameras),
                             ("microcontroller", microcontrollers)):
            block = getattr(rig, part)
            if block is not None and block.model not in models:
                raise ConfigError(
                    "Rig '{}' references unknown {} model '{}'".format(
                        rig.name, part, block.model))
    return Config(rigs, cameras, microcontrollers)


def _check_name(name: str, what: str, where: Any) -> None:
    """Reject ``_`` in a name the capture filename format reserves."""
    if "_" in name:
        raise ConfigError(
            "{} '{}' in {} must not contain '_'".format(what, name, where))


def _load_dir(directory: Path,
              loader: Callable[[Path], Any]) -> Dict[str, Any]:
    """Load every ``*.yaml`` file in ``directory`` by stem."""
    if not directory.is_dir():
        raise ConfigError("Missing config directory: {}".format(directory))
    loaded = {}
    for path in sorted(directory.glob("*.yaml")):
        _check_name(path.stem, "Config name", path)
        loaded[path.stem] = loader(path)
    return loaded


def _load_yaml(path: Path) -> Dict[str, Any]:
    """Load one YAML file and require a top-level mapping with unique keys."""
    try:
        data = yaml.load(path.read_text(encoding="utf-8"),
                         Loader=_UniqueKeyLoader)
    except ConfigError as exc:
        raise ConfigError("{}: {}".format(path, exc)) from exc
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


def _load_model_defaults(path: Path) -> Dict[str, Any]:
    """Parse one model file; only its ``defaults:`` block is allowed."""
    data = _load_yaml(path)
    for key in data:
        if key != "defaults":
            raise ConfigError(
                "Unknown key '{}' in {}; a model file holds only "
                "'defaults'".format(key, path.name))
    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ConfigError(
            "'defaults' of {} must be a mapping".format(path.name))
    return defaults


def _check_preset_dir(directory: Path) -> None:
    """Require ``directory`` to hold exactly the two known preset files."""
    if not directory.is_dir():
        raise ConfigError("Missing presets directory: {}".format(directory))
    expected = sorted(kind.preset_file for kind in _KINDS.values())
    for entry in sorted(directory.iterdir()):
        if entry.name not in expected:
            raise ConfigError(
                "Unknown preset file: {} (only {} allowed)".format(
                    entry, ", ".join(expected)))
    for name in expected:
        if not (directory / name).is_file():
            raise ConfigError(
                "Missing preset file: {}".format(directory / name))


def _build_preset_store(
        directory: Path, kind: str,
        defaults: Dict[str, Dict[str, Any]]) -> Dict[str, Presets]:
    """Expand one preset file onto every compatible model's defaults.

    Args:
        directory: The ``presets`` folder.
        kind: ``camera`` or ``lights``; selects the preset file.
        defaults: Model name to its defaults, read from the model files.

    Returns:
        Model name to preset name to resolved values, including the
        synthesized ``default`` preset.
    """
    path = directory / _KINDS[kind].preset_file
    expanded = _expand_presets(_load_yaml(path), path, defaults)
    store: Dict[str, Presets] = {
        model: {"default": copy.deepcopy(values)}
        for model, values in defaults.items()}
    for model, model_presets in expanded.items():
        store[model].update(model_presets)
    return store


def _expand_presets(
        data: Dict[str, Any], path: Path,
        defaults: Dict[str, Dict[str, Any]]) -> Dict[str, Presets]:
    """Resolve each preset's ``base:`` chain onto the models its root lists."""
    overwrites: Dict[str, Dict[str, Any]] = {}
    bases: Dict[str, Optional[str]] = {}
    owners: Dict[str, List[str]] = {}
    for name, entry in data.items():
        _check_preset_name(name, path)
        if entry is None:
            entry = {}
        if not isinstance(entry, dict):
            raise ConfigError("Preset '{}' in {} must be a mapping".format(
                name, path.name))
        entry = dict(entry)
        base = entry.pop("base", None)
        if base is not None and not isinstance(base, str):
            raise ConfigError(
                "Preset '{}' in {} has a non-string base: {!r}".format(
                    name, path.name, base))
        compatible = entry.pop("compatible_models", None)
        for key, value in entry.items():
            if isinstance(value, dict):
                raise ConfigError(
                    "Preset '{}' in {} has a nested mapping at '{}'; a preset "
                    "is a flat overwrite".format(name, path.name, key))
        if base is None:
            owners[name] = _check_compatible_models(name, compatible, defaults,
                                                    path)
        elif compatible is not None:
            raise ConfigError(
                "Preset '{}' in {} has a base and must not declare "
                "compatible_models".format(name, path.name))
        overwrites[name] = entry
        bases[name] = base

    store: Dict[str, Presets] = {}
    resolved: Dict[str, Dict[str, Any]] = {}

    def resolve(name: str, chain: Tuple[str, ...] = ()) -> None:
        if name in resolved:
            return
        if name in chain:
            raise ConfigError("Preset cycle in {}: {}".format(
                path.name, " -> ".join(chain + (name,))))
        base = bases[name]
        if base is None:
            parent: Dict[str, Any] = {}
            models = owners[name]
        elif base not in bases:
            raise ConfigError(
                "Unknown base preset '{}' in {}; a base resolves within the "
                "same file".format(base, path.name))
        else:
            resolve(base, chain + (name,))
            parent = resolved[base]
            models = owners[base]
        values = _merge(parent, overwrites[name])
        resolved[name] = values
        owners[name] = models
        for model in models:
            store.setdefault(model, {})[name] = _merge(defaults[model], values)

    for name in overwrites:
        resolve(name)
    return store


def _check_preset_name(name: Any, path: Path) -> None:
    """Validate one preset name of ``path``."""
    if not isinstance(name, str):
        raise ConfigError("Preset name {!r} in {} must be a string".format(
            name, path.name))
    _check_name(name, "Preset name", path.name)
    if name == "default":
        raise ConfigError(
            "Preset name 'default' in {} is reserved".format(path.name))


def _check_compatible_models(name: str, compatible: Any,
                             defaults: Dict[str, Dict[str, Any]],
                             path: Path) -> List[str]:
    """Validate a root preset's model list and return it."""
    if not isinstance(compatible, list) or not compatible:
        raise ConfigError(
            "Root preset '{}' in {} must declare a non-empty "
            "compatible_models list".format(name, path.name))
    models: List[str] = []
    for model in compatible:
        if not isinstance(model, str):
            raise ConfigError(
                "Preset '{}' in {} has a non-string model in "
                "compatible_models".format(name, path.name))
        if model in models:
            raise ConfigError(
                "Preset '{}' in {} lists model '{}' twice".format(
                    name, path.name, model))
        if model not in defaults:
            raise ConfigError(
                "Preset '{}' in {} lists unknown model '{}'. Available: "
                "{}".format(name, path.name, model,
                            ", ".join(sorted(defaults)) or "none"))
        models.append(model)
    return models


def _merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Return ``override`` merged onto ``base`` recursively."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged
