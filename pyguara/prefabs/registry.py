"""Component registry for the prefab system.

Provides a centralized registry for mapping component names to their types,
enabling dynamic component instantiation from serialized data.
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable
from typing import Any

from pyguara.common.codec import ValueCodec, decode
from pyguara.common.types import Vector2
from pyguara.ecs.component import Component
from pyguara.log import get_logger

logger = get_logger(__name__)


class ComponentRegistry:
    """Registry for component types enabling dynamic instantiation.

    The registry maps component class names to their types, allowing
    components to be created from serialized data (JSON/YAML).

    Example:
        registry = ComponentRegistry()
        registry.register(Transform)
        registry.register(RigidBody)

        # Create component from data
        transform = registry.create("Transform", {"position": {"x": 100, "y": 200}})
    """

    def __init__(self) -> None:
        """Initialize an empty registry."""
        self._parent: ComponentRegistry | None = None
        self._components: dict[str, type[Component]] = {}
        self._deserializers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._codec = _codec()
        # Register built-in deserializers for special components
        self._register_builtin_deserializers()

    def child(self) -> ComponentRegistry:
        """Return a registry that also has what this one has, now or later.

        What is registered on it stays with it. Each application has one of
        the global registry, so that a component is loaded with the resources
        of the application that loads it.
        """
        made = ComponentRegistry()
        made._parent = self
        made._deserializers.clear()
        made._codec = self._codec.child()
        return made

    def register(
        self,
        component_type: type[Component],
        name: str | None = None,
    ) -> None:
        """Register a component type.

        Args:
            component_type: The component class to register.
            name: Optional custom name. Defaults to class name.
        """
        type_name = name or component_type.__name__

        existing = self._components.get(type_name)
        if existing is not None and existing is not component_type:
            logger.warning(f"Overwriting component registration: {type_name}")

        self._components[type_name] = component_type
        logger.debug(f"Registered component: {type_name}")

    def register_deserializer(
        self,
        name: str,
        deserializer: Callable[[dict[str, Any]], Any],
    ) -> None:
        """Register a custom deserializer for a component type.

        Use this for components that need special deserialization logic.

        Args:
            name: Component name this deserializer handles.
            deserializer: Function that takes dict and returns component. It
                is given a copy, which it may keep or change.
        """
        self._deserializers[name] = lambda data: deserializer(copy.deepcopy(data))

    def register_type_converter(
        self,
        target_type: type,
        converter: Callable[[Any], Any],
    ) -> None:
        """Register a converter for a specific type.

        Used for nested types like Vector2 that need special handling.

        Args:
            target_type: The type this converter produces.
            converter: Function that converts raw data to the type. It is
                given a copy, which it may keep or change.
        """
        self._codec.register(target_type, converter)

    def get(self, name: str) -> type[Component] | None:
        """Get a registered component type by name.

        Args:
            name: Component class name.

        Returns:
            The component type, or None if not registered.
        """
        found = self._components.get(name)
        if found is None and self._parent is not None:
            return self._parent.get(name)
        return found

    def has(self, name: str) -> bool:
        """Check if a component is registered.

        Args:
            name: Component class name.

        Returns:
            True if registered.
        """
        return self.get(name) is not None

    def create(self, name: str, data: dict[str, Any]) -> Component:
        """Create a component instance from serialized data.

        Args:
            name: Component class name.
            data: Dictionary of component field values. The component holds
                none of it, only copies, so the same data makes any number.

        Returns:
            Instantiated component.

        Raises:
            KeyError: If component type not registered.
            TypeError: If data doesn't match component fields.
        """
        component_type = self.get(name)
        if component_type is None:
            raise KeyError(f"Component '{name}' not registered")
        deserializer = self._deserializer(name)
        if deserializer is not None:
            result: Component = deserializer(data)
            return result
        return self._instantiate_component(component_type, data)

    def _deserializer(self, name: str) -> Callable[[dict[str, Any]], Any] | None:
        """Return the function that builds a component of this name, if any."""
        found = self._deserializers.get(name)
        if found is None and self._parent is not None:
            return self._parent._deserializer(name)
        return found

    def _instantiate_component(
        self,
        component_type: type[Component],
        data: dict[str, Any],
    ) -> Component:
        """Instantiate a component with type conversion.

        Args:
            component_type: The component class.
            data: Field data dictionary.

        Returns:
            Component instance.
        """
        # Check if dataclass at runtime (avoid mypy's aggressive type narrowing)
        is_dc = dataclasses.is_dataclass(component_type)
        if is_dc:
            built: Component = self._codec.build(component_type, data)
            return built

        # Fallback: try direct instantiation
        return component_type(**copy.deepcopy(data))

    def _register_builtin_deserializers(self) -> None:
        """Register deserializers for built-in components."""
        # Transform has a custom __init__ and needs special handling
        self._deserializers["Transform"] = self._deserialize_transform

    def _deserialize_transform(self, data: dict[str, Any]) -> Any:
        """Deserialize Transform component.

        Args:
            data: Transform data dictionary.

        Returns:
            Transform component instance.

        Raises:
            ValueError: If `data` names a field Transform does not have, or
                a field's value is not of its type.
        """
        from pyguara.common.components import Transform

        if not _TRANSFORM_FIELDS.issuperset(data):
            unknown = set(data) - _TRANSFORM_FIELDS
            raise ValueError(
                f"Transform has no field(s) {sorted(unknown)}; "
                f"valid fields: {sorted(_TRANSFORM_FIELDS)}"
            )
        position = None
        rotation = 0.0
        scale = None

        def read(name: str, kind: Any) -> Any:
            try:
                return decode(data[name], kind)
            except ValueError as error:
                raise ValueError(f"Transform.{name}: {error}") from error

        if "position" in data:
            position = read("position", Vector2)
        if "rotation" in data:
            rotation = read("rotation", float)
        if "scale" in data:
            scale = read("scale", Vector2)

        transform = Transform(position=position, rotation=rotation, scale=scale)
        # Not a constructor argument, so it has to be assigned after. Omitting
        # it meant a saved physics entity reloaded un-interpolated and
        # visibly juddered at any frame rate above the fixed tick --
        # `PhysicsSystem` sets this on every body it creates.
        if "interpolate" in data:
            transform.interpolate = read("interpolate", bool)
        return transform

    def list_components(self) -> list[str]:
        """Get list of all registered component names.

        Returns:
            Sorted list of component names.
        """
        inherited = self._parent.list_components() if self._parent else []
        return sorted({*self._components, *inherited})

    def clear(self) -> None:
        """Forget what was registered here, and go back to the built-ins.

        What a `child()` has from the registry it was made from stays.
        """
        self._components.clear()
        self._deserializers.clear()
        self._codec.clear()
        if self._parent is None:
            self._register_builtin_deserializers()


_TRANSFORM_FIELDS = frozenset({"position", "rotation", "scale", "interpolate"})


def _codec() -> ValueCodec:
    """Return a codec that takes a plain value of another type as it is.

    Python lets a component hold one, so a saved scene may, and the component
    is worth more than the check.
    """
    return ValueCodec(strict=False)


# Global registry instance
_global_registry: ComponentRegistry | None = None


def get_component_registry() -> ComponentRegistry:
    """Get the global component registry instance.

    Creates the registry on first access.

    Returns:
        The global ComponentRegistry.
    """
    global _global_registry
    if _global_registry is None:
        _global_registry = ComponentRegistry()
    return _global_registry


def register_component(
    component_type: type[Component], name: str | None = None
) -> type[Component]:
    """Register a component with the global registry.

    Can be used as a decorator:
        @register_component
        class MyComponent(BaseComponent):
            ...

    Args:
        component_type: The component class.
        name: Optional custom registration name.

    Returns:
        The component class unchanged.
    """
    get_component_registry().register(component_type, name)
    return component_type
