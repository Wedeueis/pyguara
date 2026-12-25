"""Scene serialization logic.

A scene file holds everything needed to rebuild an authored world, in
a shape a person could have typed. Beyond components, it stores each
entity's tags, its enabled state, its `ChildOf` owner and its spatial
`Transform` parent.

Resources are written as `{"__resource__": path}` and resolved on load
by the `texture_resolver` the bootstrap injects. A path that will not
resolve skips the component with a warning.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from enum import Enum
from typing import Any

from pyguara.columnar.view import TableView
from pyguara.common.components import Transform, set_parent
from pyguara.common.modifiers import ModifiableValue
from pyguara.common.types import Vector2
from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.manager import EntityManager
from pyguara.log import get_logger
from pyguara.persistence.manager import PersistenceManager
from pyguara.prefabs.registry import ComponentRegistry
from pyguara.resources.types import Resource
from pyguara.scene.base import Scene

logger = get_logger(__name__)

RESOURCE_KEY = "__resource__"
"""Marks an encoded resource reference, holding the resource's path.

A dunder-ish key rather than a plain `"path"`: component fields are written
under their own names, and a component with a genuine `path: str` field
would otherwise be indistinguishable from a resource handle.
"""

TextureResolver = Callable[[str], Resource | None]
"""Turns a stored resource path back into a live resource, or None."""


@dataclasses.dataclass
class _LoadedEntity:
    """One entity of a scene file, built but not yet in a world."""

    id: str | None
    tags: list[str]
    enabled: bool
    components: list[Component]
    owner: str
    """The entity it is a `ChildOf`, or an empty string."""
    spatial_parent: str
    """The entity its `Transform` is parented to, or an empty string."""


class SceneSerializer:
    """Handles saving and loading full scenes."""

    def __init__(
        self,
        persistence: PersistenceManager,
        component_registry: ComponentRegistry | None = None,
        texture_resolver: TextureResolver | None = None,
    ) -> None:
        """Initialize the serializer.

        Args:
            persistence: PersistenceManager for storage operations.
            component_registry: Optional ComponentRegistry for component
                instantiation. If not provided, uses global registry.
            texture_resolver: Turns a stored texture path back into a
                `Texture`. The bootstrap wires this to the
                `ResourceManager`. Without it, a component holding a
                texture is skipped on load and says so -- saving still
                records the path either way, so a scene saved by a
                resolver-less serializer loses nothing permanently.
        """
        self.persistence = persistence

        # Use provided registry or get global
        if component_registry is not None:
            self._registry = component_registry
        else:
            from pyguara.prefabs.registry import get_component_registry

            self._registry = get_component_registry()

        self._texture_resolver = texture_resolver
        self._left_out: list[str] = []

    @property
    def left_out(self) -> tuple[str, ...]:
        """What the last load skipped, as `entity.Component` or `.field` of one.

        Saving over the same file would lose it.
        """
        return tuple(self._left_out)

    def save_scene(self, scene: Scene, filename: str) -> bool:
        """Serialize the current state of a scene to storage.

        Args:
            scene: The scene instance to save.
            filename: The identifier for the save file.

        Returns:
            True when the data reached storage.
        """
        manager = scene.entity_manager
        entities_data: list[dict[str, Any]] = []
        for entity in manager.get_all_entities():
            entities_data.append(self._serialize_entity(entity, manager))

        scene_data: dict[str, Any] = {"name": scene.name, "entities": entities_data}

        return self.persistence.save_data(filename, scene_data)

    def load_scene(self, scene: Scene, filename: str) -> bool:
        """Populate a scene with entities from a save file.

        The scene's world is replaced, not merged with. The whole file is read
        first, so one that makes no sense leaves the world as it was. A
        component that cannot be built is skipped with a warning.

        Args:
            scene: The scene to populate.
            filename: The identifier of the save data.

        Returns:
            True when the file was found and applied.
        """
        self._left_out = []
        data = self.persistence.load_data(filename)
        if not data:
            return False
        try:
            loaded = self._read_entities(data)
        except ValueError as problem:
            logger.error(f"Scene file '{filename}' was not loaded: {problem}")
            return False

        manager = scene.entity_manager
        manager.clear()

        # Two passes. Both kinds of parent are restored only once every
        # entity exists: `set_parent` raises KeyError for a parent it cannot
        # find, and a child may appear before its parent in the file.
        #
        # The two kinds are separate on purpose, and both have to be here.
        # `ChildOf` is *ownership* and cascades on destroy; `Transform`
        # parenting is *spatial* and is what makes a child's stored position
        # local.
        owners: dict[str, str] = {}
        transform_parents: dict[str, str] = {}
        for stored in loaded:
            entity = manager.create_entity(stored.id)
            entity.tags.update(stored.tags)
            for component in stored.components:
                entity.add_component(component)
            if stored.owner:
                owners[entity.id] = stored.owner
            if stored.spatial_parent:
                transform_parents[entity.id] = stored.spatial_parent
            stored.id = entity.id

        for child_id, parent_id in owners.items():
            try:
                manager.set_parent(child_id, parent_id)
            except (KeyError, ValueError) as exc:
                logger.warning(
                    f"Could not restore parent of '{child_id}': {exc}. "
                    f"The entity is loaded, unparented."
                )

        self._restore_transform_parents(manager, transform_parents)

        for stored in loaded:
            if not stored.enabled and stored.id is not None:
                manager.set_entity_enabled(stored.id, False)

        return True

    def _read_entities(self, data: Any) -> list[_LoadedEntity]:
        """Check a scene file's shape, and build every entity it describes.

        Raises:
            ValueError: If the file is not a scene, or two entities share an id.
        """
        entities = data.get("entities", []) if isinstance(data, dict) else None
        if not isinstance(entities, list):
            raise ValueError("it has no list of entities")
        loaded: list[_LoadedEntity] = []
        ids: set[str] = set()
        for index, stored in enumerate(entities):
            if not isinstance(stored, dict):
                raise ValueError(f"entity {index} is not a mapping")
            eid, tags = stored.get("id"), stored.get("tags", [])
            components = stored.get("components", {})
            if eid is not None and (not isinstance(eid, str) or not eid):
                raise ValueError(f"entity {index} has the id {eid!r}, not a name")
            if eid in ids:
                raise ValueError(f"two entities have the id '{eid}'")
            if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                raise ValueError(f"entity {eid or index} has tags that are not names")
            if not isinstance(components, dict) or not all(
                isinstance(fields, dict) for fields in components.values()
            ):
                raise ValueError(
                    f"entity {eid or index} has components that are not mappings"
                )
            if eid is not None:
                ids.add(eid)
            called = str(eid or index)
            entity = _LoadedEntity(eid, tags, stored.get("enabled", True), [], "", "")
            for name, fields in components.items():
                # Ownership is a relation, not a component to attach by hand:
                # `set_parent` maintains the parent -> children index.
                if name == "ChildOf":
                    entity.owner = fields.get("parent_id", "")
                    continue
                if name == "Transform":
                    entity.spatial_parent = fields.get("parent", "")
                    fields = {k: v for k, v in fields.items() if k != "parent"}
                component = self._build_component(called, name, fields)
                if component is None:
                    self._left_out.append(f"{called}.{name}")
                else:
                    entity.components.append(component)
            loaded.append(entity)
        return loaded

    def _restore_transform_parents(
        self, manager: EntityManager, links: dict[str, str]
    ) -> None:
        """Re-link spatial `Transform` hierarchies after every entity exists.

        Links with `keep_world_transform=False`: the stored `position` of a
        parented transform is already local to its parent, and the default
        would treat it as a world coordinate. `PrefabFactory._create_children`
        does the same. The order of linking within the pass does not matter.

        Args:
            manager: The entity manager holding every loaded entity.
            links: Child entity id -> parent entity id.
        """
        for child_id, parent_id in links.items():
            child = manager.get_entity(child_id)
            parent = manager.get_entity(parent_id)
            if child is None or parent is None:
                logger.warning(
                    f"Could not restore the spatial parent of '{child_id}': "
                    f"no entity '{parent_id}' in the file. The entity is "
                    f"loaded, unparented -- so its stored position, which is "
                    f"local to that parent, is now being read as a world one."
                )
                continue
            # `has_component` rather than a None check: `get_component`
            # raises KeyError for a type that is not attached, so testing
            # its result would have let a hand-written file -- or a
            # component the registry declined to build -- abort the whole
            # load instead of dropping one link.
            if not (child.has_component(Transform) and parent.has_component(Transform)):
                missing = parent_id if not parent.has_component(Transform) else child_id
                logger.warning(
                    f"Could not restore the spatial parent of '{child_id}': "
                    f"'{missing}' has no Transform. The entity is loaded, "
                    f"unparented."
                )
                continue
            child_transform = child.get_component(Transform)
            parent_transform = parent.get_component(Transform)
            try:
                set_parent(child_transform, parent_transform, False)
            except ValueError as exc:
                # A cycle. `set_parent` refuses it rather than building a
                # hierarchy whose `world_*` reads recurse until the stack
                # runs out, which is what a hand-edited file could ask for.
                logger.warning(
                    f"Could not restore the spatial parent of '{child_id}': "
                    f"{exc} The entity is loaded, unparented."
                )

    def _build_component(
        self, called: str, name: str, stored: dict[str, Any]
    ) -> Component | None:
        """Build one component from its stored fields.

        Args:
            called: What to call the entity: its id, or its place in the file.
            name: The component's registered name.
            stored: Its stored fields.

        Returns:
            The component, or None when it is skipped, which is logged.
        """
        label = f"Entity '{called}'"
        cls = self._registry.get(name)
        if cls is None:
            logger.warning(
                f"{label}: component '{name}' is not registered, skipping. "
                f"Register it with "
                f"`container.get(ComponentRegistry).register({name})`."
            )
            return None
        # Any: `is_dataclass` would narrow a component type to nothing.
        made_of: Any = cls
        if dataclasses.is_dataclass(made_of):
            known = {
                f.name
                for f in dataclasses.fields(made_of)
                if f.init and not f.name.startswith("_")
            }
            unknown = sorted(set(stored) - known)
            if unknown:
                logger.warning(
                    f"{label}: {name} has no field(s) {unknown} any more; what "
                    f"the file holds for them is left out."
                )
                self._left_out += [f"{called}.{name}.{key}" for key in unknown]
                stored = {key: stored[key] for key in stored if key in known}
        try:
            fields = {k: self._resolve_resources(v) for k, v in stored.items()}
            return self._registry.create(name, fields)
        except (ValueError, TypeError, LookupError) as problem:
            logger.warning(f"{label}: component '{name}' is skipped: {problem}")
            return None

    def _resolve_resources(self, value: Any) -> Any:
        """Replace encoded resource references with live resources, at any depth.

        Raises:
            LookupError: If one cannot be resolved. A component attached
                without it would fail later, in the renderer.
        """
        if isinstance(value, list):
            return [self._resolve_resources(item) for item in value]
        if not isinstance(value, dict):
            return value
        if RESOURCE_KEY not in value:
            return {k: self._resolve_resources(v) for k, v in value.items()}
        path = value[RESOURCE_KEY]
        resolve = self._texture_resolver
        resource = None if resolve is None else resolve(path)
        if resource is None:
            raise LookupError(f"the resource '{path}' could not be resolved")
        return resource

    def _serialize_entity(
        self, entity: Entity, manager: EntityManager
    ) -> dict[str, Any]:
        """Convert an entity to a dictionary.

        Args:
            entity: The entity to serialize.
            manager: Its world, for the state held outside the entity --
                the disabled set lives on the manager, not the entity.

        Returns:
            The entity's stored form.
        """
        components_data = {}
        for component in entity.get_all_components():
            name = type(component).__name__
            if isinstance(component, TableView):
                logger.warning(
                    f"Entity '{entity.id}': a scene file does not hold a table's "
                    f"rows, so its TableView is not saved. Save them with "
                    f"`table.to_dict()`."
                )
                continue
            components_data[name] = self._serialize_component(component)

        return {
            "id": entity.id,
            # Sorted so a scene file is stable across runs: `tags` is a set,
            # and an unordered dump makes every save a spurious diff.
            "tags": sorted(entity.tags),
            "enabled": manager.is_entity_enabled(entity.id),
            "components": components_data,
        }

    def _serialize_component(self, component: Any) -> dict[str, Any]:
        """Convert a component to a JSON-serializable dictionary.

        Args:
            component: The component to serialize.

        Returns:
            Its stored form.
        """
        if isinstance(component, Transform):
            data: dict[str, Any] = {
                "position": {"x": component.position.x, "y": component.position.y},
                "rotation": component.rotation,
                "scale": {"x": component.scale.x, "y": component.scale.y},
                "interpolate": component.interpolate,
            }
            parent_id = self._transform_parent_id(component)
            # Omitted when there is no parent, so a scene with no spatial
            # hierarchy writes exactly the file it wrote before.
            if parent_id is not None:
                data["parent"] = parent_id
            return data

        if dataclasses.is_dataclass(component) and not isinstance(component, type):
            result: dict[str, Any] = {}
            for field in dataclasses.fields(component):
                value = getattr(component, field.name)
                # Skip private fields, and state a system keeps, which no
                # constructor takes.
                if field.name.startswith("_") or not field.init:
                    continue
                result[field.name] = self._serialize_value(value)
            return result

        # Fallback: try to convert to dict
        if hasattr(component, "__dict__"):
            return {
                k: self._serialize_value(v)
                for k, v in component.__dict__.items()
                if not k.startswith("_")
            }

        return {}

    def _transform_parent_id(self, component: Transform) -> str | None:
        """Name `component`'s spatial parent by its owning entity's id.

        A `Transform` points at its parent `Transform`, not at an entity, so
        the link has to be turned into something a file can hold. Every
        attached component knows its owner, which is what makes that
        possible without a reverse index.

        Args:
            component: The child transform.

        Returns:
            The parent's entity id, or None when there is no parent -- or
            when the parent is a `Transform` that belongs to no entity,
            which is a link nothing can name.
        """
        parent = component.parent
        if parent is None:
            return None
        owner = parent.entity
        if owner is None:
            logger.warning(
                "A Transform is parented to one that belongs to no entity, so "
                "the link cannot be written to the file and is dropped. A "
                "bare Transform used as a pivot has no id to refer to; "
                "attach it to an entity to make the hierarchy saveable."
            )
            return None
        return owner.id

    def _serialize_value(self, value: Any) -> Any:
        """Convert a value to a JSON-serializable form.

        Args:
            value: The value to encode.

        Returns:
            Its JSON-serializable form.
        """
        if isinstance(value, Vector2):
            return {"x": value.x, "y": value.y}
        # Every enum, not a list of the two the engine happened to ship
        # first. A `LightType` -- or any enum a game declares -- took the
        # dataclass arm below, came out as `{}`, and then failed the JSON
        # encode outright: saving `guara_falcao` raised "Object of type
        # LightType is not JSON serializable".
        if isinstance(value, Enum):
            return value.value
        # Its base, which is the authored number. The modifiers stacked on
        # top are runtime state -- a buff, a ring being worn -- put there
        # by whatever applied them and re-applied the same way; writing
        # them into a scene file would make a snapshot of one playthrough
        # part of the level.
        if isinstance(value, ModifiableValue):
            return value.base
        # Before the dataclass arm: a `Resource` subclass may well be one,
        # and encoding a texture field by field would store a backend
        # surface rather than the path needed to load it again.
        if isinstance(value, Resource):
            return {RESOURCE_KEY: value.path}
        if isinstance(value, (list, tuple)):
            return [self._serialize_value(v) for v in value]
        if isinstance(value, (set, frozenset)):
            # Sorted, so the same scene writes the same file.
            return sorted((self._serialize_value(v) for v in value), key=repr)
        if isinstance(value, dict):
            return {k: self._serialize_value(v) for k, v in value.items()}
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return self._serialize_component(value)
        return value
