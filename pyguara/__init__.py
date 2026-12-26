"""PyGuara -- a modular, ECS-based 2D game engine for Python 3.12+.

The names most games use are here: `from pyguara import Scene, Sprite,
Transform, Vector2, run`. Everything else is imported from its own package.
"""

from __future__ import annotations

from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

try:
    __version__ = version("pyguara")
except PackageNotFoundError:  # pragma: no cover - source tree without an install
    __version__ = "0.0.0"

if TYPE_CHECKING:
    from pyguara.application.application import Application
    from pyguara.application.bootstrap import Configure, RegisterSections, Setup
    from pyguara.audio.components import AudioSource
    from pyguara.bundle import build_info
    from pyguara.common.components import Transform
    from pyguara.common.types import Color, Rect, Vector2
    from pyguara.config.manager import ConfigManager
    from pyguara.config.types import GameConfig
    from pyguara.ecs.component import BaseComponent
    from pyguara.ecs.entity import Entity
    from pyguara.ecs.manager import EntityManager
    from pyguara.ecs.relations import ChildOf
    from pyguara.events.dispatcher import EventDispatcher
    from pyguara.events.protocols import Event
    from pyguara.graphics.components.animation import AnimationClip, Animator
    from pyguara.graphics.components.camera import Camera2D
    from pyguara.graphics.components.sprite import Sprite
    from pyguara.graphics.lighting import AmbientLight, LightOccluder, LightSource
    from pyguara.graphics.protocols import IRenderer, UIRenderer
    from pyguara.input import keys
    from pyguara.input.types import ActionType, InputDevice
    from pyguara.physics.character_mover import CharacterMover
    from pyguara.physics.components import Collider, RigidBody
    from pyguara.physics.events import OnVolumeEnter, OnVolumeExit
    from pyguara.physics.trigger_volume import EntityTags, TriggerVolume
    from pyguara.physics.types import BodyType, ShapeType
    from pyguara.resources.types import AudioClip, Texture
    from pyguara.scene.base import Scene
    from pyguara.scene.manager import SceneManager
    from pyguara.systems.manager import SystemManager
    from pyguara.systems.phases import Phase
    from pyguara.tilemap import TileCollision, Tilemap, TilemapView
    from pyguara.ui import Button, Label, Panel

__all__ = [
    "ActionType",
    "AmbientLight",
    "AnimationClip",
    "Animator",
    "Application",
    "AudioClip",
    "AudioSource",
    "BaseComponent",
    "BodyType",
    "Button",
    "Camera2D",
    "CharacterMover",
    "ChildOf",
    "Collider",
    "Color",
    "ConfigManager",
    "Entity",
    "EntityManager",
    "EntityTags",
    "Event",
    "EventDispatcher",
    "GameConfig",
    "IRenderer",
    "InputDevice",
    "Label",
    "LightOccluder",
    "LightSource",
    "OnVolumeEnter",
    "OnVolumeExit",
    "Panel",
    "Phase",
    "Rect",
    "RigidBody",
    "Scene",
    "SceneManager",
    "ShapeType",
    "Sprite",
    "SystemManager",
    "Texture",
    "TileCollision",
    "Tilemap",
    "TilemapView",
    "Transform",
    "TriggerVolume",
    "UIRenderer",
    "Vector2",
    "keys",
    "__version__",
    "build_info",
    "run",
]

_EXPORTS = {
    "ActionType": "pyguara.input.types",
    "AmbientLight": "pyguara.graphics.lighting",
    "AnimationClip": "pyguara.graphics.components.animation",
    "Animator": "pyguara.graphics.components.animation",
    "Application": "pyguara.application.application",
    "AudioClip": "pyguara.resources.types",
    "AudioSource": "pyguara.audio.components",
    "BaseComponent": "pyguara.ecs.component",
    "BodyType": "pyguara.physics.types",
    "Button": "pyguara.ui",
    "Camera2D": "pyguara.graphics.components.camera",
    "CharacterMover": "pyguara.physics.character_mover",
    "ChildOf": "pyguara.ecs.relations",
    "Collider": "pyguara.physics.components",
    "Color": "pyguara.common.types",
    "ConfigManager": "pyguara.config.manager",
    "Entity": "pyguara.ecs.entity",
    "EntityManager": "pyguara.ecs.manager",
    "EntityTags": "pyguara.physics.trigger_volume",
    "Event": "pyguara.events.protocols",
    "EventDispatcher": "pyguara.events.dispatcher",
    "GameConfig": "pyguara.config.types",
    "IRenderer": "pyguara.graphics.protocols",
    "InputDevice": "pyguara.input.types",
    "Label": "pyguara.ui",
    "LightOccluder": "pyguara.graphics.lighting",
    "LightSource": "pyguara.graphics.lighting",
    "OnVolumeEnter": "pyguara.physics.events",
    "OnVolumeExit": "pyguara.physics.events",
    "Panel": "pyguara.ui",
    "Phase": "pyguara.systems.phases",
    "Rect": "pyguara.common.types",
    "RigidBody": "pyguara.physics.components",
    "Scene": "pyguara.scene.base",
    "SceneManager": "pyguara.scene.manager",
    "ShapeType": "pyguara.physics.types",
    "Sprite": "pyguara.graphics.components.sprite",
    "SystemManager": "pyguara.systems.manager",
    "Texture": "pyguara.resources.types",
    "TileCollision": "pyguara.tilemap",
    "Tilemap": "pyguara.tilemap",
    "TilemapView": "pyguara.tilemap",
    "Transform": "pyguara.common.components",
    "TriggerVolume": "pyguara.physics.trigger_volume",
    "UIRenderer": "pyguara.graphics.protocols",
    "Vector2": "pyguara.common.types",
    "build_info": "pyguara.bundle",
    "keys": "pyguara.input",
}
"""Where each name is defined. Loaded when first used, so `import pyguara`
alone stays cheap."""


def __getattr__(name: str) -> Any:
    """Import one of the names in `__all__` the first time it is used.

    Raises:
        AttributeError: If the engine exports no such name.
    """
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    found = getattr(import_module(module), name)
    globals()[name] = found
    return found


def __dir__() -> list[str]:
    """List what the module exports, imported yet or not."""
    return sorted({*globals(), *__all__})


def run(
    scene: Scene | type[Scene],
    *,
    configure: Configure | None = None,
    register_sections: RegisterSections | None = None,
    setup: Setup | None = None,
    app_name: str | None = None,
    app_author: str | None = None,
) -> None:
    """Build the engine, run `scene` until the window closes, and shut down.

    `pyguara.application.bootstrap.run` under its short name. The engine is
    imported when this is called, so `import pyguara` alone stays cheap.

    Args:
        scene: The first scene: an instance, or a `Scene` subclass that is
            built with no arguments.
        configure: Optional hook to adjust configuration before the window
            and backends are built from it.
        register_sections: Optional hook to register game-defined config
            sections before the configuration loads.
        setup: Optional hook to add to the container before the
            application is built from it.
        app_name: The game's name. With one, its settings, saves, logs and
            crash reports go in the player's data folder.
        app_author: Vendor name, used only on Windows.
    """
    from pyguara.application import bootstrap

    bootstrap.run(
        scene,
        configure=configure,
        register_sections=register_sections,
        setup=setup,
        app_name=app_name,
        app_author=app_author,
    )
