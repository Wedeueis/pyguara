"""The engine configuration, section by section, edited in place.

Every accepted edit becomes the `config` operation, so it lands on the
session's history and journal and obeys the approval mode, and a value
the configuration refuses is reported with the manager's own reason.

A widget is chosen from the setting's current value. A setting holding
None, or pinned by an active profile, is shown and not editable here.
"""

from __future__ import annotations

import dataclasses
import enum
from typing import Any

from imgui_bundle import imgui

from pyguara.studio.agent.journal import Actor
from pyguara.studio.model.values import encode
from pyguara.studio.panels.base import EditorPanel, PanelContext
from pyguara.studio.panels.widgets import ValueEditor

_PINNED_COLOUR = (0.85, 0.75, 0.55, 1.0)


class ConfigPanel(EditorPanel):
    """Shows, edits and saves the engine configuration."""

    def __init__(self, attachment: Any, *, visible: bool = False) -> None:
        """Initialize the panel.

        Args:
            attachment: The `StudioAttachment` whose session and operation
                registry the edits go through. Held rather than unpacked
                because the session is replaced on a scene switch.
            visible: Whether it draws from the first frame.
        """
        super().__init__("Config", visible=visible)
        self._attachment = attachment
        self._filter = ""
        self._editor = ValueEditor()

    def draw(self, context: PanelContext) -> None:
        """Draw every section as a collapsible list of settings.

        Args:
            context: Unused: the configuration belongs to the engine, not
                to a scene.
        """
        imgui.begin(self.title)
        try:
            session = self._attachment.session
            manager = session.config_manager if session is not None else None
            if manager is None:
                imgui.text_disabled("No configuration to edit.")
                return

            if imgui.button("Save"):
                self.save()
            imgui.same_line()
            imgui.text_disabled(str(manager.file_path))
            active = manager.active_profiles
            if active:
                imgui.text_colored(
                    imgui.ImVec4(*_PINNED_COLOUR),
                    f"Active profiles: {', '.join(active)}",
                )

            imgui.set_next_item_width(-1)
            _, self._filter = imgui.input_text("##filter", self._filter)
            needle = self._filter.lower()

            for name, section in manager.config.sections():
                self._draw_section(manager, name, section, needle)
        finally:
            imgui.end()

    def _draw_section(self, manager: Any, name: str, section: Any, needle: str) -> None:
        """Draw one section's settings.

        Args:
            manager: The `ConfigManager`, to ask which settings are pinned.
            name: The section's name.
            section: The live section instance.
            needle: The lowered filter text; a setting is drawn when its
                name or its section's contains it.
        """
        fields = [
            field
            for field in dataclasses.fields(section)
            if not needle or needle in field.name.lower() or needle in name.lower()
        ]
        if not fields:
            return
        flags = imgui.TreeNodeFlags_.default_open.value if needle else 0
        if not imgui.collapsing_header(name, flags):
            return

        imgui.push_id(name)
        try:
            for field in fields:
                value = getattr(section, field.name)
                pinned_by = manager.pinned_by(name, field.name)
                if pinned_by is not None:
                    imgui.text_colored(
                        imgui.ImVec4(*_PINNED_COLOUR),
                        f"{field.name}: {value!r}   (set by profile '{pinned_by}')",
                    )
                    continue
                edited = self._editor.draw(f"{name}.{field.name}", field.name, value)
                if edited is not None:
                    self.write(name, field.name, edited.value, coalesce=edited.coalesce)
        finally:
            imgui.pop_id()

    def write(
        self, section: str, setting: str, value: Any, *, coalesce: bool = False
    ) -> None:
        """Apply one accepted edit through the `config` operation.

        Args:
            section: The section's name.
            setting: The setting within it.
            value: Its new value.
            coalesce: Fold into the previous edit of the same setting.
        """
        result = self._invoke(
            {
                "operation": "set",
                "section": section,
                "setting": setting,
                "value": value.name if isinstance(value, enum.Enum) else encode(value),
                "coalesce": coalesce,
            }
        )
        if result is not None and not result.ok:
            self.report(f"{section}.{setting}: {result.error}")

    def save(self) -> None:
        """Write the configuration file, and say whether it worked."""
        result = self._invoke({"operation": "save"})
        if result is None:
            return
        if result.ok:
            self.report(f"Saved {result.result['saved']}", level="info")
        else:
            self.report(str(result.error))

    def _invoke(self, arguments: dict[str, Any]) -> Any:
        """Call the `config` operation as the person at the keyboard.

        Args:
            arguments: The operation's arguments.

        Returns:
            The `OperationResult`, or None when there is no session.
        """
        session = self._attachment.session
        if session is None:
            return None
        return self._attachment.operations.invoke(
            session, "config", arguments, actor=Actor.HUMAN
        )
