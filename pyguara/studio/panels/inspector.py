"""Reflection-based component editing for the selected entity.

The fields are the ones `describe_component` reports, so what is shown
here is what an agent is told: a class with properties is included, and
private state is not. A field with no JSON form is drawn read-only.

Where an accepted edit goes depends on who attached the panel. Under
`attach_studio` it becomes the `set_field` operation, with history,
journal and approval mode. Under `attach_editor`, which has no
session, it is a direct write followed by `notify_component_changed()`.
A refused or failed edit is reported.
"""

from __future__ import annotations

import enum
import weakref
from typing import Any

from imgui_bundle import imgui

from pyguara.ecs.component import Component
from pyguara.ecs.manager import EntityManager
from pyguara.log import get_logger
from pyguara.studio.agent.journal import Actor
from pyguara.studio.model.schema import ComponentSchema, describe_component
from pyguara.studio.model.values import encode
from pyguara.studio.panels.base import EditorPanel, PanelContext
from pyguara.studio.panels.widgets import ValueEditor

logger = get_logger(__name__)


class InspectorPanel(EditorPanel):
    """Shows, and edits, the components of the selected entity."""

    def __init__(self, *, attachment: Any = None, visible: bool = True) -> None:
        """Initialize the panel.

        Args:
            attachment: The `StudioAttachment` to apply edits through, or
                None to write straight onto the component. Held rather
                than unpacked because the session is replaced on a scene
                switch, and a held one would edit a world that is no
                longer on screen.
            visible: Whether it draws from the first frame.
        """
        super().__init__("Inspector", visible=visible)
        self._attachment = attachment
        self._editor = ValueEditor()
        # Reflecting over a class each frame costs more than drawing it.
        self._schemas: weakref.WeakKeyDictionary[type[Component], ComponentSchema] = (
            weakref.WeakKeyDictionary()
        )

    def draw(self, context: PanelContext) -> None:
        """Draw the selected entity's components.

        Args:
            context: The world and selection to read.
        """
        imgui.begin(self.title)
        try:
            manager = context.entity_manager
            if manager is None:
                imgui.text_disabled("No active scene.")
                return

            entity_id = context.selection.entity_id
            if entity_id is None:
                imgui.text_disabled("Nothing selected.")
                return

            entity = manager.get_entity(entity_id)
            if entity is None:
                # Selected, then destroyed. Saying so beats an empty panel
                # that looks identical to "selected something with no
                # components".
                imgui.text_disabled(f"Entity '{entity_id}' no longer exists.")
                return

            imgui.text(entity_id)
            if entity.tags:
                imgui.text_disabled("tags: " + ", ".join(sorted(entity.tags)))
            imgui.separator()

            components = entity.get_all_components()
            if not components:
                imgui.text_disabled("No components.")
                return

            playing = self._is_playing()
            if playing:
                imgui.text_disabled("Playing. Press Stop to edit.")
            imgui.begin_disabled(playing)
            try:
                for component in sorted(components, key=lambda c: type(c).__name__):
                    self._draw_component(manager, entity_id, component)
            finally:
                imgui.end_disabled()
        finally:
            imgui.end()

    def _is_playing(self) -> bool:
        """Whether the session would refuse an edit because the game plays."""
        session = None if self._attachment is None else self._attachment.session
        return session is not None and getattr(session, "playing", False)

    def _draw_component(
        self, manager: EntityManager, entity_id: str, component: Component
    ) -> None:
        """Draw one component as a collapsible section of fields.

        Args:
            manager: The world, for change notification.
            entity_id: The owning entity.
            component: The component to draw.
        """
        schema = self._schema_of(type(component))
        name = schema.name
        if not imgui.collapsing_header(f"{name}  [frozen]" if schema.frozen else name):
            return

        imgui.push_id(name)
        try:
            if not schema.fields:
                imgui.text_disabled("No fields.")
                return

            for field in schema.fields:
                value = getattr(component, field.name, None)
                if not field.editable:
                    imgui.text_disabled(f"{field.name}: {value!r}")
                    continue
                edited = self._editor.draw(
                    f"{entity_id}.{name}.{field.name}",
                    field.name,
                    value,
                    real=field.type_name == "float",
                )
                if edited is not None:
                    self.write(
                        manager,
                        entity_id,
                        component,
                        field.name,
                        edited.value,
                        coalesce=edited.coalesce,
                    )
        finally:
            imgui.pop_id()

    def _schema_of(self, component_type: type[Component]) -> ComponentSchema:
        """Return a component's schema, reflecting over each class once."""
        schema = self._schemas.get(component_type)
        if schema is None:
            schema = describe_component(component_type)
            self._schemas[component_type] = schema
        return schema

    def write(
        self,
        manager: EntityManager,
        entity_id: str,
        component: Component,
        field_name: str,
        value: Any,
        *,
        coalesce: bool = False,
    ) -> None:
        """Apply one accepted field edit.

        With an attachment the edit becomes a `set_field` operation, so it
        lands on the same history, in the same journal and under the same
        approval mode as an agent's. Without one, it is a direct write plus
        `notify_component_changed()`.

        It must never write directly while a session exists: that edit would
        reach no history or journal and would apply even in `plan` mode.

        Args:
            manager: The world the component belongs to. Unused on the
                operation path, which reaches the world through the
                session.
            entity_id: The owning entity.
            component: The component being edited.
            field_name: The field that changed.
            value: Its new value.
            coalesce: Fold into the previous edit of the same field, for one
                step of a drag.
        """
        if self._attachment is None:
            setattr(component, field_name, value)
            manager.notify_component_changed(entity_id, type(component))
            return

        session = self._attachment.session
        if session is None:
            logger.debug("No Studio session yet; the edit was dropped.")
            return

        result = self._attachment.operations.invoke(
            session,
            "set_field",
            {
                "entity_id": entity_id,
                "component": type(component).__name__,
                "field": field_name,
                # Through the same encoder the operation surface uses, so a
                # `Vector2` or a `Color` crosses as the object shape an
                # agent would send rather than as a Python instance the
                # schema does not describe. An enum goes by name, as the
                # schema lists it.
                "value": value.name if isinstance(value, enum.Enum) else encode(value),
                "coalesce": coalesce,
            },
            actor=Actor.HUMAN,
        )
        if not result.ok:
            self.report(
                f"{entity_id}.{type(component).__name__}.{field_name}: {result.error}"
            )
