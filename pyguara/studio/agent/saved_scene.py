"""A scene with no code of its own, to open saved scenes into."""

from __future__ import annotations

from pyguara.graphics.lighting.components import AmbientLight, LightSource
from pyguara.graphics.lighting.light_system import LightingSystem
from pyguara.scene.base import Scene


class SavedScene(Scene):
    """Runs whatever its world holds, with no game around it.

    It has what every scene of data needs: physics, and lighting once there
    is a light. The game's own systems are not here, so what they do does
    not happen.
    """

    def on_enter(self) -> None:
        """Ask for physics. An empty world costs nothing to simulate."""
        self.use_physics()

    def update(self, dt: float) -> None:
        """Ask for lighting when a light appears, by an edit or a scene opened.

        Args:
            dt: Seconds since the last frame.
        """
        super().update(dt)
        if self.system_manager.get_system(LightingSystem) is not None:
            return
        if any(
            next(iter(self.entity_manager.get_entities_with(kind)), None) is not None
            for kind in (LightSource, AmbientLight)
        ):
            self.use_lighting()
