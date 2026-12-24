"""Configuration data structures."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from enum import Enum
from types import UnionType
from typing import (
    TYPE_CHECKING,
    Any,
    TypeVar,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from pyguara.common.types import Color
from pyguara.log import get_logger
from pyguara.log.types import LogLevel

if TYPE_CHECKING:
    from pyguara.config.sections import SectionRegistry

SectionT = TypeVar("SectionT")

logger = get_logger(__name__)


class RetiredBackendError(RuntimeError):
    """A configuration names a backend the engine no longer has.

    Not a `ValueError` on purpose: an unknown enum value in a config file
    falls back to the default with a warning, and a failed load is logged
    and survived. A game asking for a backend that was removed should stop
    at startup, saying what to choose instead, rather than quietly running
    on another one.
    """


class RenderingBackend(Enum):
    """Available rendering backend options.

    WGPU: The default. GPU rendering through the native extension, on
          whichever of DX12, Metal, Vulkan or GL the machine has, with the
          render graph and sprite materials. With no usable GPU, startup
          fails (`NoGraphicsAdapterError`) unless `software_fallback` is on.

    PYGAME: Software rendering through pygame: runs anywhere, more slowly,
            without lighting or post-processing. Also the reference the
            wgpu pixel tests are held to.

    Asking for `moderngl`, which is retired, raises `RetiredBackendError`.
    """

    PYGAME = "pygame"
    WGPU = "wgpu"

    @classmethod
    def _missing_(cls, value: object) -> RenderingBackend | None:
        """Refuse the retired ModernGL backend by name, loudly.

        Raises:
            RetiredBackendError: If the value is `moderngl`.
        """
        if isinstance(value, str) and value.strip().lower() == "moderngl":
            raise RetiredBackendError(
                "display.backend is 'moderngl', which was retired: the "
                "rendering backends are 'wgpu' (GPU, with lighting and "
                "post-processing) and 'pygame' (software)."
            )
        return None


@dataclass
class WindowConfig:
    """Display and rendering configuration."""

    screen_width: int = 1200
    screen_height: int = 800
    # 0 is no cap: as fast as the machine, or the monitor with vsync, goes.
    fps_target: int = 60
    fullscreen: bool = False
    # Off by default: a game that lays its UI out for one resolution and
    # never handles a resize is the common case, and a resizable window
    # invites a user to break it. An editor sets it, and so does any game
    # whose UI anchors properly.
    resizable: bool = False
    # Removes the OS title bar so the application can draw its own, the
    # way a modern editor does. Only sensible together with `resizable`:
    # a borderless window whose edges cannot be dragged is one the user
    # cannot size at all.
    borderless: bool = False
    # Draw the game at the aspect ratio of `screen_width` x `screen_height`
    # whatever shape the window takes, with black bars across the
    # remainder. On by default, so every player sees the same framing:
    # without it a wider window simply shows more world, and a level that
    # was composed for one shape reveals whatever lies past its edge.
    # A game that *wants* the extra view -- most ultrawide-aware
    # platformers do -- turns this off.
    keep_aspect: bool = True
    vsync: bool = True
    default_color: Color = field(default_factory=lambda: Color(0, 0, 0))
    title: str = "Pyguara Engine"
    backend: RenderingBackend = RenderingBackend.WGPU
    # Off by default: the software renderer has no lighting or
    # post-processing, so switching to it changes how the game looks, and
    # that is the game's decision, not the engine's. On, a machine where
    # wgpu finds no usable GPU starts on `pygame` instead, which must be
    # installed (`pyguara[pygame]`).
    software_fallback: bool = False
    # Draws circles, lines, rounded corners and shape batches with smooth
    # edges, at the exact place asked for, on the wgpu renderer. Off, they
    # fall on whole pixels, as pixel art wants and as `pygame` draws them.
    smooth_shapes: bool = False


class AudioBackend(Enum):
    """Available audio backends.

    There is no `AUTO`: it would give the same game different capabilities
    on a machine without the extension.

    NATIVE: The default. Decodes and mixes in Rust and owns the output
        device, adding pitch and loop points. Fails at startup if the
        extension cannot be imported; runs silent, and says so, if there is
        no device.

    PYGAME: `pygame.mixer`. Reports no optional capability. Selected by
        `PYGUARA_AUDIO_BACKEND=pygame`.
    """

    PYGAME = "pygame"
    NATIVE = "native"


@dataclass
class AudioConfig:
    """Audio configuration."""

    master_volume: float = 1.0
    sfx_volume: float = 0.8
    music_volume: float = 0.6
    muted: bool = False
    backend: AudioBackend = AudioBackend.NATIVE


@dataclass
class InputConfig:
    """Input configuration."""

    mouse_sensitivity: float = 1.0
    gamepad_enabled: bool = True
    gamepad_deadzone: float = 0.2


class PhysicsBackend(Enum):
    """Which engine simulates physics.

    RAPIER: Rapier, in the native extension; the only one.

    Asking for `pymunk`, which is retired, raises `RetiredBackendError`.
    """

    RAPIER = "rapier"

    @classmethod
    def _missing_(cls, value: object) -> PhysicsBackend | None:
        """Refuse the retired pymunk backend by name, loudly.

        Raises:
            RetiredBackendError: If the value is `pymunk`.
        """
        if isinstance(value, str) and value.strip().lower() == "pymunk":
            raise RetiredBackendError(
                "physics.backend is 'pymunk', which was retired: physics runs "
                "on 'rapier'. Remove the setting, or set it to 'rapier'."
            )
        return None


@dataclass
class PhysicsConfig:
    """Physics simulation configuration."""

    # Fixed timestep for physics updates (Hz)
    # 60 Hz is standard for most games, 120 Hz for precision
    fixed_timestep_hz: int = 60

    # Maximum frame time to prevent spiral of death
    # If a frame takes longer than this, we clamp the accumulator
    max_frame_time: float = 0.25

    # Most fixed updates one frame may run. What a slow frame owes beyond this
    # is dropped, so the game slows down rather than falling further behind.
    # At 60 Hz, 5 keeps real time down to 12 frames a second.
    max_steps_per_frame: int = 5

    backend: PhysicsBackend = PhysicsBackend.RAPIER
    """Which engine simulates physics."""

    # Gravity for platformers (pixels/second^2). Use (0,0) for top-down.
    gravity_x: float = 0.0
    gravity_y: float = 0.0

    # Solver steps per physics tick. Joints are what they hold together: a
    # pinned chain under a heavy weight comes apart at 1. Stacking and thin
    # walls come out the same at any count. More cost more while bodies move;
    # docs/physics/simulation.md has the figures. 1 disables substepping.
    substeps: int = 4

    @property
    def fixed_dt(self) -> float:
        """The fixed timestep in seconds.

        Returns:
            Seconds per physics tick, `1 / fixed_timestep_hz`.

        Raises:
            ValueError: If `fixed_timestep_hz` is not positive. Application.run()
                reads this on every startup, so a zero from a config file used
                to surface as a bare ZeroDivisionError with no mention of
                config.
        """
        if self.fixed_timestep_hz <= 0:
            raise ValueError(
                f"physics.fixed_timestep_hz must be positive, got "
                f"{self.fixed_timestep_hz}."
            )
        return 1.0 / self.fixed_timestep_hz


@dataclass
class PerformanceConfig:
    """Settings that trade memory for steadier frame times."""

    freeze_on_scene_change: bool = True
    """Whether the application settles memory each time the scenes it runs
    change: one full garbage collection, then `gc.freeze()` on what's left,
    so later full collections skip what was loaded. See
    `pyguara.application.memory`. Off leaves the collector alone."""


@dataclass
class DebugConfig:
    """Engine debugging and logging configuration."""

    # Logging
    log_level: LogLevel = LogLevel.INFO
    log_to_file: bool = True
    log_file_path: str = "logs/engine.log"
    console_logging: bool = True

    # Tooling
    enable_profiler: bool = False
    enable_inspector: bool = False

    # Visual Debugging
    show_colliders: bool = False
    show_fps: bool = False

    # Determinism
    rng_seed: int | None = None
    """Root seed for `RandomService`. `None` mints an unpredictable seed
    each run (today's default); set a fixed int for reproducible runs,
    tests, or replays."""


@dataclass
class I18nConfig:
    """Which language player-visible text is shown in. See `pyguara.i18n`."""

    locale: str = ""
    """A BCP 47 tag such as `"pt-BR"`. Empty picks the closest locale to the
    operating system's; a game on Steam sets the one Steam reports."""

    directory: str = "locales"
    """The folder of `<locale>.json` files. Without it, no translator is
    registered and a game shows the text its code holds."""

    source: str = "en"
    """The locale the game is written in, which every other falls back to."""


@dataclass
class GameConfig:
    """Master configuration container.

    The seven engine sections are declared fields. Sections a *game* defines
    live in `custom`, keyed by the name they were registered under, and are
    read, written, coerced and validated by exactly the same machinery --
    see `pyguara.config.sections`. Reach for them through
    `section()`/`get_section()` rather than indexing `custom`, so the
    distinction stops mattering at the call site.
    """

    display: WindowConfig = field(default_factory=WindowConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    input: InputConfig = field(default_factory=InputConfig)
    physics: PhysicsConfig = field(default_factory=PhysicsConfig)
    performance: PerformanceConfig = field(default_factory=PerformanceConfig)
    debug: DebugConfig = field(default_factory=DebugConfig)
    i18n: I18nConfig = field(default_factory=I18nConfig)

    # Metadata
    version: str = "1.0"

    custom: dict[str, Any] = field(default_factory=dict)
    """Game-defined sections, name -> instance. Written to the document at
    the top level, beside the engine's own, so a game's section looks no
    different from `display` in the file."""

    profiles: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    """Named override layers, `profile -> section -> setting -> value`,
    authored in the config file and applied through
    `ConfigManager.push_profile()`. Definitions, not values: nothing here
    affects the config until a profile is pushed."""

    def sections(self) -> Iterator[tuple[str, Any]]:
        """Yield `(name, instance)` for every section, engine and game alike.

        Engine sections come first, in declaration order, then game-defined
        ones in registration order. `version`, `custom` and `profiles` are
        bookkeeping, not sections, and are skipped.

        Yields:
            Each section's registered name and live instance.
        """
        for declared in fields(self):
            value = getattr(self, declared.name)
            if is_dataclass(value) and not isinstance(value, type):
                yield declared.name, value
        yield from self.custom.items()

    def section_names(self) -> list[str]:
        """Return every section name, engine sections first.

        Returns:
            The names accepted by `get_section()` and `update_setting()`.
        """
        return [name for name, _ in self.sections()]

    def get_section(self, name: str) -> Any | None:
        """Look a section up by the name it appears under in the file.

        Args:
            name: Section name, e.g. `"display"` or a registered
                `"balance"`.

        Returns:
            The live section instance, or None if no section has that name.
        """
        declared = getattr(self, name, None)
        if is_dataclass(declared) and not isinstance(declared, type):
            return declared
        return self.custom.get(name)

    def section(self, section_type: type[SectionT]) -> SectionT:
        """Look a section up by its type, keeping the result type-checked.

        The typed counterpart to `get_section()`: game code holds the
        dataclass, not the string it was registered under, and
        `custom["balance"]` is `Any` at every call site that touches it.

        Args:
            section_type: The section's dataclass.

        Returns:
            The live instance of that section.

        Raises:
            KeyError: If no section of that type is present -- for a
                game-defined one, usually because `register_section()` was
                never called.
        """
        for _, value in self.sections():
            if isinstance(value, section_type):
                return value
        raise KeyError(
            f"No config section of type {section_type.__name__} is present. "
            f"Register it with ConfigManager.register_section() before load(). "
            f"Present sections: {', '.join(self.section_names())}."
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize config to dictionary.

        Game-defined sections are hoisted out of `custom` to the top level,
        so the document reads the same whether a section came from the
        engine or the game, and `from_dict()` need not know which it was.

        Enums are reduced to their `.value` throughout. `asdict()` leaves
        `RenderingBackend` as a plain `Enum` instance (unlike `LogLevel`, an
        `IntEnum` that is already JSON-safe) and `json.dump()` then rejects
        it; doing it generically means the next enum field added anywhere,
        including in a game's own section, does not repeat that bug.
        """
        data = asdict(self)
        data.update(data.pop("custom", {}))
        document: dict[str, Any] = _jsonify(data)
        return document

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], registry: SectionRegistry | None = None
    ) -> GameConfig:
        """Build a config from a decoded JSON document.

        Unknown keys are ignored and logged rather than raising, so a config
        written by a newer engine still loads. Nested values are coerced back
        to their declared types -- `Color` from its dict form, enums from their
        string or integer value -- which plain construction would not do.

        The input is never mutated.

        Args:
            data: Decoded configuration document.
            registry: Game-defined sections to build from the document's
                remaining top-level keys. Without it, only the engine's
                sections are read and anything else is reported as unknown.

        Returns:
            The populated config. Sections absent from `data` keep their
            defaults.
        """
        config = cls()
        if registry is not None:
            config.custom = registry.build_defaults()

        for section_name, current in list(config.sections()):
            section_data = data.get(section_name)
            if section_data is None:
                continue
            if not isinstance(section_data, dict):
                logger.warning(
                    f"Config section '{section_name}' should be an object, got "
                    f"{type(section_data).__name__}; keeping defaults."
                )
                continue
            built = _build_section(type(current), section_data, section_name)
            if section_name in config.custom:
                config.custom[section_name] = built
            else:
                setattr(config, section_name, built)

        version = data.get("version")
        if isinstance(version, str):
            config.version = version

        profiles = data.get("profiles")
        if isinstance(profiles, dict):
            config.profiles = profiles

        _report_unknown_sections(data, config)

        return config


def _report_unknown_sections(data: dict[str, Any], config: GameConfig) -> None:
    """Warn about top-level document keys that are not sections.

    The common cause is a game-defined section whose `register_section()`
    call happens after `load()` instead of before it, which otherwise drops
    the whole section in silence.

    Args:
        data: The decoded document.
        config: The config built from it, for the list of known names.
    """
    known = set(config.section_names()) | {"version", "profiles"}
    for key in data:
        if key not in known:
            logger.warning(
                f"Unknown config section '{key}' ignored. Register it with "
                f"ConfigManager.register_section('{key}', ...) before load(), "
                f"or remove it from the file."
            )


def _jsonify(value: Any) -> Any:
    """Reduce enums to their values, recursively, leaving everything else.

    Args:
        value: Any already-`asdict()`-ed structure.

    Returns:
        The same structure with every `Enum` replaced by `member.value`.
    """
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _jsonify(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonify(item) for item in value]
    if isinstance(value, tuple):
        return [_jsonify(item) for item in value]
    return value


def _build_section(
    section_type: type[Any], data: dict[str, Any], section_name: str
) -> Any:
    """Construct one config section, coercing each value to its declared type.

    Args:
        section_type: The dataclass to build.
        data: That section's raw values.
        section_name: Section name, for log messages.

    Returns:
        The constructed section.
    """
    hints = get_type_hints(section_type)
    known = {f.name for f in fields(section_type)}

    kwargs: dict[str, Any] = {}
    for key, value in data.items():
        if key not in known:
            logger.warning(
                f"Unknown config key '{section_name}.{key}' ignored. "
                f"Check for a typo, or a setting from a different engine version."
            )
            continue
        try:
            kwargs[key] = coerce_value(hints[key], value)
        except ValueError as error:
            logger.warning(
                f"Config value for '{section_name}.{key}' ignored, and its default "
                f"kept: {error}."
            )

    return section_type(**kwargs)


def coerce_value(declared: Any, value: Any) -> Any:
    """Convert a decoded JSON value to the type a config field declares.

    JSON has no enums and no dataclasses, so a document holds an enum as its
    value or its member's name, and a `Color` as an object. An annotation
    that is not a plain class, or a union of them, takes the value as it is.

    Args:
        declared: The field's annotation.
        value: The decoded value, or one already of the declared type.

    Returns:
        The value as the declared type.

    Raises:
        ValueError: If it is not one.
    """
    if get_origin(declared) in (Union, UnionType):
        members = get_args(declared)
        if value is None and type(None) in members:
            return None
        for member in members:
            if member is not type(None):
                with contextlib.suppress(ValueError):
                    return coerce_value(member, value)
    elif not isinstance(declared, type):
        return value
    elif issubclass(declared, Enum):
        return _coerce_enum(declared, value)
    # `bool` is an int in Python, and neither is meant where the other is.
    elif declared in (bool, int, float):
        if isinstance(value, bool):
            if declared is bool:
                return value
        elif declared is not bool and isinstance(value, (int, float)):
            if declared is float or isinstance(value, int):
                return value
            if value.is_integer():
                return int(value)
    elif isinstance(value, declared):
        return value
    elif is_dataclass(declared) and isinstance(value, dict):
        hints = get_type_hints(declared)
        try:
            return declared(
                **{
                    f.name: coerce_value(hints[f.name], value[f.name])
                    for f in fields(declared)
                    if f.name in value
                }
            )
        except TypeError as error:
            raise ValueError(str(error)) from error
    raise ValueError(f"expected {type_names(declared)}, got {value!r}")


def type_names(declared: Any) -> str:
    """Name an annotation's types for a message, None left out."""
    members = get_args(declared) or (declared,)
    return " or ".join(
        getattr(member, "__name__", str(member))
        for member in members
        if member is not type(None)
    )


def _coerce_enum(enum_type: type[Enum], value: Any) -> Enum:
    """Resolve an enum from its value, or from its member's name in any case.

    Raises:
        ValueError: If neither matches.
    """
    if isinstance(value, enum_type):
        return value
    # The enum is asked before its members are compared, so one that refuses
    # a retired value by name is heard.
    with contextlib.suppress(ValueError):
        return enum_type(value)
    if isinstance(value, str):
        wanted = value.strip().lower()
        for member in enum_type:
            if wanted in (member.name.lower(), str(member.value).lower()):
                return member
    valid = ", ".join(member.name for member in enum_type)
    raise ValueError(f"{value!r} is not a {enum_type.__name__} ({valid})")
