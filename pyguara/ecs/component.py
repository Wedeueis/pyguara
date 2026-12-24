"""Base component definitions for the Entity Component System.

Components are data-only containers; logic belongs in systems, or in a
free function beside the component (`Transform`/`set_parent`,
`Health`/`apply_damage`). `BaseComponent` raises `TypeError` when a
subclass declares a logic method.

A component may declare lifecycle hooks, dunder methods, `@property`
accessors, methods marked `@pure_query`, and `@classmethod` constructors.
"""

from __future__ import annotations

import inspect
import warnings
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from pyguara.ecs.entity import Entity

ALLOWED_METHODS: frozenset[str] = frozenset(
    {
        # Lifecycle
        "__init__",
        "__post_init__",
        "on_attach",
        "on_detach",
        # Dataclass internals
        "__dataclass_fields__",
        "__dataclass_params__",
        # Standard dunders
        "__repr__",
        "__str__",
        "__eq__",
        "__ne__",
        "__hash__",
        "__lt__",
        "__le__",
        "__gt__",
        "__ge__",
        "__bool__",
        "__len__",
        "__iter__",
        "__getitem__",
        "__setitem__",
        "__delitem__",
        "__contains__",
        "__copy__",
        "__deepcopy__",
        "__reduce__",
        "__reduce_ex__",
        "__getstate__",
        "__setstate__",
        "__sizeof__",
        "__format__",
        # Class infrastructure
        "__new__",
        "__del__",
        "__init_subclass__",
        "__class_getitem__",
        "__set_name__",
    }
)


_PURE_QUERY_FLAG = "__pyguara_pure_query__"


def pure_query[F: Callable[..., Any]](method: F) -> F:
    """Mark a component method as a side-effect-free read of its own fields.

    A method that only reads the component it is called on hides no
    behaviour, so the data-only rule allows it when it is marked.

    A pure query may not mutate anything, may not reach a system, a
    backend or the event dispatcher, and may not touch another entity's
    state. Anything that does is logic and belongs in a system.

    Example:
        ```python
        @dataclass(slots=True)
        class EntityTags(BaseComponent):
            tags: set[str] = field(default_factory=set)

            @pure_query
            def has_tag(self, tag: str) -> bool:
                return tag in self.tags
        ```

    Args:
        method: The method to mark.

    Returns:
        The same method, flagged so the data-only check skips it.
    """
    setattr(method, _PURE_QUERY_FLAG, True)
    return method


def _is_pure_query(cls: type, name: str) -> bool:
    """Report whether `name` resolves to a method marked `@pure_query`.

    Args:
        cls: The class whose MRO is searched.
        name: The attribute name to resolve.

    Returns:
        True if the first definition of `name` in the MRO carries the mark.
    """
    for base in cls.__mro__:
        if name in base.__dict__:
            return getattr(base.__dict__[name], _PURE_QUERY_FLAG, False) is True
    return False


def _is_property(cls: type, name: str) -> bool:
    """Report whether a class attribute resolves to a property descriptor.

    Args:
        cls: The class whose MRO is searched.
        name: The attribute name to resolve.

    Returns:
        True if the first definition of `name` in the MRO is a `property`.
    """
    for base in cls.__mro__:
        if name in base.__dict__:
            return isinstance(base.__dict__[name], property)
    return False


def _is_constructor(cls: type, name: str) -> bool:
    """Report whether `name` is a classmethod, as another constructor is.

    It is given no component, so it hides no behaviour of one.

    Args:
        cls: The class whose MRO is searched.
        name: The attribute name to resolve.

    Returns:
        True if the first definition of `name` in the MRO is a `classmethod`.
    """
    for base in cls.__mro__:
        if name in base.__dict__:
            return isinstance(base.__dict__[name], classmethod)
    return False


def _is_field_default(cls: type, name: str) -> bool:
    """Report whether a class attribute is the default of an annotated field.

    A field may hold a function, and its default then sits in the class body
    just as a method would.

    Args:
        cls: The class whose MRO is searched.
        name: The attribute name to resolve.

    Returns:
        True if the first class of the MRO that has `name` also annotates it.
    """
    for base in cls.__mro__:
        if name in base.__dict__:
            return name in inspect.get_annotations(base)
    return False


def _get_logic_methods(cls: type, base_cls: type) -> list[str]:
    """Find methods on a component class that violate the data-only rule.

    Args:
        cls: The component subclass being validated.
        base_cls: The component base class whose own methods are exempt.

    Returns:
        Sorted names of callables declared by `cls` (or by a parent other
        than `base_cls`) that are neither allowed lifecycle hooks,
        properties, constructors, nor what a field starts as.
    """
    logic_methods = []

    for name in dir(cls):
        # Underscore-prefixed names are exempt: unrecognised dunders belong to
        # Python or to @dataclass, and a private helper is a deliberate opt-out.
        if name in ALLOWED_METHODS or name.startswith("_"):
            continue

        if _is_property(cls, name) or _is_pure_query(cls, name):
            continue
        if _is_field_default(cls, name) or _is_constructor(cls, name):
            continue

        try:
            attr = getattr(cls, name)
        except AttributeError:
            continue

        if not callable(attr):
            continue

        for base in cls.__mro__:
            if base is base_cls or base is object:
                continue
            if name in base.__dict__:
                logic_methods.append(name)
                break

    return sorted(logic_methods)


class Component(Protocol):
    """Structural interface that every component satisfies."""

    entity: Entity | None

    def on_attach(self, entity: Entity) -> None:
        """Bind the component to the entity that now owns it."""
        ...

    def on_detach(self) -> None:
        """Unbind the component from its owning entity."""
        ...


class BaseComponent:
    """Reference implementation of the `Component` protocol.

    Subclasses that declare logic methods raise `TypeError` at class
    definition time. Set `_allow_methods = True` on a subclass to opt out --
    debt to migrate rather than a supported answer.

    `__slots__` keeps per-instance overhead low. Dataclass subclasses should
    declare `@dataclass(slots=True)`, and need nothing else; non-dataclass
    subclasses should declare their own `__slots__`.
    """

    __slots__ = ("_entity",)

    _allow_methods: bool = False

    def __init__(self) -> None:
        """Take no arguments. There is nothing to set up.

        A dataclass writes its own `__init__`, which need not call this one.
        """

    @property
    def entity(self) -> Entity | None:
        """The owning entity, or None while detached."""
        # Unset until it is first attached, so that creating one costs nothing.
        try:
            return self._entity
        except AttributeError:
            return None

    @entity.setter
    def entity(self, entity: Entity | None) -> None:
        self._entity: Entity | None = entity

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Reject a subclass that declares logic methods.

        Args:
            **kwargs: Class keyword arguments, forwarded to `super()`.

        Raises:
            TypeError: If the subclass declares a method that is not a
                lifecycle hook, a dunder, a property, a classmethod or a
                `@pure_query`.
        """
        super().__init_subclass__(**kwargs)

        if getattr(cls, "_allow_methods", False):
            return

        logic_methods = _get_logic_methods(cls, BaseComponent)
        if logic_methods:
            raise TypeError(
                f"Component '{cls.__name__}' has logic methods: "
                f"{', '.join(logic_methods)}. Components must be data-only. "
                f"Move the behaviour to a System, or to a free function "
                f"beside the component as `Transform`, `StatBlock` and "
                f"`Health` do. If it only reads this component's own "
                f"fields, mark it @pure_query. `_allow_methods = True` "
                f"still opts out, and is debt rather than an answer."
            )

    def on_attach(self, entity: Entity) -> None:
        """Bind the component to the entity that now owns it.

        Args:
            entity: The owning entity.
        """
        self._entity = entity

    def on_detach(self) -> None:
        """Unbind the component from its owning entity."""
        self._entity = None


class StrictComponent(BaseComponent):
    """`BaseComponent` under another name. Deprecated: use `BaseComponent`."""

    __slots__ = ()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Warn that the name is going away, and check as the base does.

        Args:
            **kwargs: Class keyword arguments, forwarded to `super()`.
        """
        warnings.warn(
            f"{cls.__name__} derives from StrictComponent, which is only "
            f"another name for BaseComponent. Use BaseComponent.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init_subclass__(**kwargs)


def instance_attributes(component: object) -> dict[str, Any]:
    """Return what is set on a component itself, whether or not in slots.

    Names starting with `_` are left out. Declared slots come first, a base
    class's before its subclass's, and then what is in `__dict__`.
    """
    names: list[str] = []
    for cls in reversed(type(component).__mro__):
        slots = cls.__dict__.get("__slots__", ())
        names += [slots] if isinstance(slots, str) else slots
    names += getattr(component, "__dict__", ())
    return {
        name: getattr(component, name)
        for name in names
        if not name.startswith("_") and hasattr(component, name)
    }
