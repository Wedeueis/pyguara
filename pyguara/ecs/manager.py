"""EntityManager: registration, lifecycle and querying for the ECS world."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from itertools import filterfalse
from typing import TypeVar, overload

from pyguara.ecs.component import Component
from pyguara.ecs.entity import Entity
from pyguara.ecs.query_cache import QueryCache
from pyguara.ecs.relations import ChildOf

C1 = TypeVar("C1", bound=Component)
C2 = TypeVar("C2", bound=Component)
C3 = TypeVar("C3", bound=Component)
C4 = TypeVar("C4", bound=Component)

_EMPTY_IDS: frozenset[str] = frozenset()

EntityRemovedCallback = Callable[[Entity], object]
"""Called synchronously with an entity at the moment it is soft-removed.

What it returns is ignored. Typed `object` rather than `None` so a function
that happens to return something -- `dispatcher.dispatch`, a list's `append`
-- can be passed as it is, without a wrapper to satisfy the checker.
"""

ComponentCallback = Callable[[Entity, Component], object]
"""Called synchronously with the entity and the component involved.

Both are passed because neither is reliably reachable from the other at
the moment it fires: on removal the component is already detached, so
`entity.get_component(...)` would return nothing. What it returns is
ignored, as for `EntityRemovedCallback`.
"""


class EntityManager:
    """Central database for the entities in one world.

    Queries are backed by an inverted index (`ComponentType -> {EntityID}`), so
    matching entities are found by set intersection rather than by scanning
    every entity.

    Entity removal is a two-step process. `remove_entity()` makes an entity
    soft-dead immediately; `flush_pending_removals()` physically cleans up its
    index entries at the frame boundary. Keeping the index stable for the whole
    frame is what makes every query safe to iterate while systems destroy
    entities.
    """

    def __init__(self) -> None:
        """Initialise an empty world."""
        self._entities: dict[str, Entity] = {}

        # The inverted index: ComponentType -> Set[EntityID].
        #
        # Each entry is a dict used as an ordered set, because **query order
        # is part of the simulation**: a Gauss-Seidel system's result depends
        # on who goes first, and a `set` of uuid4 strings iterates differently
        # in every process. Insertion order makes the same sequence of
        # operations produce the same order anywhere. It is also faster to
        # read than the sets were; see `docs/guides/performance.md`.
        self._component_index: dict[type[Component], dict[str, None]] = defaultdict(
            dict
        )

        # id() of each collection a query is reading -> how many queries are.
        # An index among them is replaced by a copy before it changes; see
        # `_index_to_change()`.
        self._readers: dict[int, int] = {}
        # Count the components taken off entities, and those put on or taken
        # off, so that a query under way notices. A reused id counts in both,
        # and so does the first entity to be disabled.
        self._detached = 0
        self._changes = 0
        self._query_cache: QueryCache = QueryCache(self)

        # Entities that exist and keep every component, but are excluded
        # from every query. See `set_entity_enabled()`.
        self._disabled: set[str] = set()

        # Entities removed this frame: their id is already gone from
        # _entities (soft-dead), but their component-index entries linger
        # until flush_pending_removals() runs at the frame boundary, so that
        # destroying many costs one copy of an index at most.
        # Keyed by id, so an id reused before the flush can be settled alone.
        self._pending_index_cleanup: dict[str, tuple[type[Component], ...]] = {}

        # Subscribers notified synchronously in remove_entity(), at the moment
        # of soft-death, with the (still component-intact) removed Entity.
        # A list rather than a single slot: EntityManager stays decoupled from
        # the event system (Scene subscribes to dispatch EntityDestroyed), but
        # tools such as the editor inspector need to observe removals too, and
        # a single slot would let whichever registered last silently displace
        # the others.
        self._entity_removed_callbacks: list[EntityRemovedCallback] = []
        self._notifications_suppressed = False

        # Per-component-type observers. Keyed by the exact type subscribed
        # to, not by subclass: a HUD watching `Health` wants `Health`, and
        # resolving an MRO on every component change would put a loop in
        # the hottest path in the engine to serve a case nothing has asked
        # for yet.
        self._component_added_callbacks: dict[
            type[Component], list[ComponentCallback]
        ] = defaultdict(list)
        self._component_removed_callbacks: dict[
            type[Component], list[ComponentCallback]
        ] = defaultdict(list)
        self._component_changed_callbacks: dict[
            type[Component], list[ComponentCallback]
        ] = defaultdict(list)

        # The `ChildOf` relation, both ways. `_parent_of` is the authority
        # -- it is what lets the component-removed hook know which parent
        # to detach from, since the component is already gone by then --
        # and `_children` is the reverse index that makes a cascade O(its
        # own subtree) rather than a scan of the world.
        self._parent_of: dict[str, str] = {}
        self._children: dict[str, dict[str, None]] = defaultdict(dict)

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------

    def create_entity(self, entity_id: str | None = None) -> Entity:
        """Create an entity and register it with this manager.

        Args:
            entity_id: Explicit id. Defaults to a fresh UUID4 string.

        Returns:
            The newly registered entity.

        Raises:
            ValueError: If a live entity already has `entity_id`.
        """
        entity = Entity(entity_id)
        self.add_entity(entity)
        return entity

    def create_entities(self, count: int) -> list[Entity]:
        """Create and register `count` empty entities in one call.

        For spawning a wave at once (a burst of projectiles, a room's props),
        where the caller then attaches components to each.

        A convenience, not a speed-up: it costs the same as a
        `create_entity()` loop. The entities come back registered and
        queryable.

        Args:
            count: How many entities to create. Zero returns an empty list.

        Returns:
            The new entities, in creation order.

        Raises:
            ValueError: If `count` is negative.
        """
        if count < 0:
            raise ValueError(f"count must not be negative, got {count}")

        entities = [Entity() for _ in range(count)]
        for entity in entities:
            self.add_entity(entity)
        return entities

    def add_entity(self, entity: Entity) -> None:
        """Register an entity that was built outside this manager.

        Components already attached to the entity — the usual case for clones,
        prefabs and deserialised scenes — are indexed through the same path as
        components added later, so cached queries see them too.

        Args:
            entity: An entity to bring into this world.

        Raises:
            RuntimeError: If the entity has already been removed. Removal is
                terminal; re-registering a soft-dead entity would produce one
                that is reachable by id but invisible to every query.
            ValueError: If a live entity already has this id, the same object
                included. Replacing it would leave the old one in every
                component index, returned by queries but not by id. Or if its
                `ChildOf` names itself.
            KeyError: If its `ChildOf` names no entity of this world.
        """
        if entity._is_removed:
            raise RuntimeError(
                f"Entity {entity.id} has been removed; cannot add_entity() a dead "
                f"entity. Removal is terminal -- use Entity.clone() to make a "
                f"fresh, re-addable entity instead."
            )
        if entity.id in self._entities:
            raise ValueError(
                f"an entity with id {entity.id!r} already exists in this world; "
                f"remove it first, or use another id"
            )
        if entity.has_component(ChildOf):
            self._check_parent(entity.id, entity.get_component(ChildOf).parent_id)
        if entity.id in self._pending_index_cleanup:
            self._forget_removed(entity.id)
        self._entities[entity.id] = entity

        # Observer hookup: the entity notifies us of component changes without
        # holding a reference to the manager itself.
        entity._on_component_added = self._on_entity_component_added
        entity._on_component_removed = self._on_entity_component_removed

        for component_type in entity._components:
            self._on_entity_component_added(entity.id, component_type)

    def remove_entity(self, entity_id: str) -> None:
        """Soft-destroy an entity: immediate, terminal, not reusable.

        The entity leaves the registry and its manager callbacks are detached
        before this returns; further mutation of it raises. Physical index
        cleanup is deferred to `flush_pending_removals()`. Subscribers from
        `subscribe_entity_removed()` are notified here, while the entity's
        components can still be read.

        Destruction cascades: every entity whose `ChildOf` points at this one
        is removed too, each owner before what it owns. Removing an unknown
        id is a no-op.

        Args:
            entity_id: The id of the entity to destroy.
        """
        # A stack rather than recursion: ownership can chain deeper than the
        # interpreter's recursion limit. Reversed, so siblings go in order.
        waiting = [entity_id]
        while waiting:
            waiting.extend(reversed(self._remove_one(waiting.pop())))

    def _remove_one(self, entity_id: str) -> tuple[str, ...]:
        """Soft-destroy one entity, and return the ids it owned.

        Args:
            entity_id: The entity to destroy. Unknown ids own nothing.

        Returns:
            Its children, still alive, for the caller to remove next.
        """
        entity = self._entities.get(entity_id)
        if entity is None:
            return ()

        # Soft-dead first, before the hook below can run any user code, so no
        # reentrant mutation can resurrect this id -- and before the cascade,
        # so that a removal subscriber cannot `set_parent()` something onto
        # this entity while it is being torn down. By now it is gone from
        # `_entities`, so that call raises instead of attaching a child to a
        # corpse that will never cascade again.
        entity._on_component_added = None
        entity._on_component_removed = None
        entity._is_removed = True
        del self._entities[entity_id]

        # Detach from this entity's own parent. `_unlink` would otherwise
        # run from the component-removed hook, which a soft-dead entity
        # never fires.
        self._unlink(entity_id)
        # A destroyed entity is not a parked one. Leaving its id behind
        # would disable whatever reused that id later, and `create_entity`
        # takes an explicit id.
        self._disabled.discard(entity_id)

        # Iterate a copy: a subscriber may unsubscribe itself, or tear down a
        # subsystem that unsubscribes, while it is being notified.
        if not self._notifications_suppressed:
            for callback in list(self._entity_removed_callbacks):
                callback(entity)

        # Not when a subscriber has already put a new entity under this id:
        # `add_entity` had nothing pending to settle then, so do it here.
        if entity_id in self._entities:
            self._pending_index_cleanup[entity_id] = tuple(entity._components)
            self._forget_removed(entity_id)
            replacement = self._entities[entity_id]
            for component_type in replacement._components:
                self._index_to_change(component_type)[entity_id] = None
                self._query_cache.on_component_added(entity_id, component_type)
        else:
            self._pending_index_cleanup[entity_id] = tuple(entity._components)

        # A snapshot: each child's own removal detaches it from this set.
        return tuple(self.children_of(entity_id))

    def flush_pending_removals(self) -> None:
        """Clean up index entries for entities soft-removed since the last flush.

        Call once per frame at the frame boundary, so that a frame that
        destroys many entities settles their indexes once.
        """
        for entity_id, component_types in self._pending_index_cleanup.items():
            for component_type in component_types:
                self._index_to_change(component_type).pop(entity_id, None)
                self._query_cache.on_component_removed(entity_id, component_type)

        self._pending_index_cleanup.clear()

    def _forget_removed(self, entity_id: str) -> None:
        """Drop a removed entity's index entries now, because its id is reused.

        Waiting for the flush would leave the new entity in the old one's
        indexes, and then take it out of its own.

        Args:
            entity_id: The id about to belong to another entity.
        """
        self._detached += 1
        self._changes += 1
        for component_type in self._pending_index_cleanup.pop(entity_id):
            self._index_to_change(component_type).pop(entity_id, None)
            self._query_cache.on_component_removed(entity_id, component_type)

    def clear(self) -> None:
        """Remove every entity from the world, then flush the indexes.

        Each entity is taken through `remove_entity()`, so
        `subscribe_entity_removed()` callbacks fire and downstream state
        (physics bodies, render batches, spatial indexes) is torn down, then
        `flush_pending_removals()` empties the inverted index and every cached
        query. The world is left empty and safe to repopulate -- the intended
        entry point for reloading a scene from disk, instead of clearing the
        internal dicts by hand (which leaves cached queries and subscribers
        out of sync).
        """
        for entity_id in list(self._entities):
            self.remove_entity(entity_id)
        self.flush_pending_removals()

    def subscribe_entity_removed(self, callback: EntityRemovedCallback) -> None:
        """Register a callback to run when an entity is removed from this world.

        The callback fires synchronously from `remove_entity()`, at the moment
        of soft-death and before index cleanup, so it can still read the
        removed entity's components. Exceptions propagate to the caller of
        `remove_entity()`; a subscriber that may fail should handle its own
        errors.

        Subscribing a callback that is already subscribed is a no-op, so a
        scene whose dependencies are resolved twice does not double-notify.

        Args:
            callback: Receives the entity being removed.
        """
        if callback not in self._entity_removed_callbacks:
            self._entity_removed_callbacks.append(callback)

    def unsubscribe_entity_removed(self, callback: EntityRemovedCallback) -> None:
        """Stop notifying a callback registered via `subscribe_entity_removed()`.

        Unsubscribing a callback that is not subscribed is a no-op.

        Args:
            callback: The callback to remove.
        """
        if callback in self._entity_removed_callbacks:
            self._entity_removed_callbacks.remove(callback)

    def subscribe_component_added(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Register a callback for when a component type is attached.

        Fires synchronously from `Entity.add_component()`, after the
        indexes are updated, so a callback can already query for what it
        was just told about.

        Matched on the exact type, not on subclasses. Subscribing the same
        callback twice is a no-op, matching
        `subscribe_entity_removed()`.

        Args:
            component_type: The class to watch.
            callback: Receives the entity and the component.
        """
        callbacks = self._component_added_callbacks[component_type]
        if callback not in callbacks:
            callbacks.append(callback)

    def subscribe_component_removed(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Register a callback for when a component type is detached.

        Fires synchronously from `Entity.remove_component()`, with the
        component that was removed, since the entity no longer carries it.

        Not fired when the whole entity is removed; use
        `subscribe_entity_removed()`, which hands over the entity with its
        components intact.

        Args:
            component_type: The class to watch.
            callback: Receives the entity and the detached component.
        """
        callbacks = self._component_removed_callbacks[component_type]
        if callback not in callbacks:
            callbacks.append(callback)

    def subscribe_component_changed(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Register a callback for when a component's data is changed.

        A change is not detected: a component is a plain dataclass and a
        field write is an ordinary attribute write. The writer reports it
        through `notify_component_changed()`, once, when its change is
        complete.

        Args:
            component_type: The class to watch.
            callback: Receives the entity and the changed component.
        """
        callbacks = self._component_changed_callbacks[component_type]
        if callback not in callbacks:
            callbacks.append(callback)

    def unsubscribe_component_added(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Stop notifying a callback registered for component attachment.

        Args:
            component_type: The class it was registered against.
            callback: The callback to remove. Not being subscribed is a
                no-op.
        """
        self._drop(self._component_added_callbacks, component_type, callback)

    def unsubscribe_component_removed(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Stop notifying a callback registered for component detachment.

        Args:
            component_type: The class it was registered against.
            callback: The callback to remove. Not being subscribed is a
                no-op.
        """
        self._drop(self._component_removed_callbacks, component_type, callback)

    def unsubscribe_component_changed(
        self, component_type: type[Component], callback: ComponentCallback
    ) -> None:
        """Stop notifying a callback registered for component changes.

        Args:
            component_type: The class it was registered against.
            callback: The callback to remove. Not being subscribed is a
                no-op.
        """
        self._drop(self._component_changed_callbacks, component_type, callback)

    def notify_component_changed(
        self, entity_id: str, component_type: type[Component]
    ) -> None:
        """Report that a component's data has changed.

        The other half of `subscribe_component_changed()`: call it after
        mutating a component that something may be mirroring, once the
        change is complete.

        Does nothing for an unknown entity, or one that does not carry the
        type -- a caller reporting a change to something it just removed
        should not have to guard the call.

        Args:
            entity_id: The entity whose component changed.
            component_type: The class that changed.
        """
        callbacks = self._component_changed_callbacks.get(component_type)
        if not callbacks:
            return
        entity = self._entities.get(entity_id)
        if entity is None or not entity.has_component(component_type):
            return
        self._notify(callbacks, entity, entity.get_component(component_type))

    @staticmethod
    def _drop(
        registry: dict[type[Component], list[ComponentCallback]],
        component_type: type[Component],
        callback: ComponentCallback,
    ) -> None:
        """Remove one callback from one of the component registries.

        Args:
            registry: The registry to edit.
            component_type: The class it was registered against.
            callback: The callback to remove.
        """
        callbacks = registry.get(component_type)
        if callbacks is not None and callback in callbacks:
            callbacks.remove(callback)

    def _notify(
        self, callbacks: list[ComponentCallback], entity: Entity, component: Component
    ) -> None:
        """Run every callback, over a copy of the list.

        A subscriber may unsubscribe itself, or tear down a subsystem that
        unsubscribes, while it is being notified -- the same reason
        `remove_entity()` iterates a copy of its own subscribers.

        Does nothing inside `suppress_notifications()`.

        Args:
            callbacks: The callbacks to run.
            entity: The entity involved.
            component: The component involved.
        """
        if self._notifications_suppressed:
            return
        for callback in list(callbacks):
            callback(entity, component)

    @contextmanager
    def suppress_notifications(self) -> Iterator[None]:
        """Run a block without telling observers anything changed.

        For an edit that is undone inside the same block, such as Studio's
        plan mode, which applies a command, diffs the result and reverts it.
        Observers end up holding the world they were last told about.

        Not for muting an edit that stands: an observer that misses a real
        change stays wrong.

        Yields:
            None. Notifications resume on exit, including after an
            exception, so a command that raises mid-apply cannot leave the
            manager permanently silent.
        """
        previous = self._notifications_suppressed
        self._notifications_suppressed = True
        try:
            yield
        finally:
            self._notifications_suppressed = previous

    # -------------------------------------------------------------------------
    # Lookup
    # -------------------------------------------------------------------------

    def set_entity_enabled(self, entity_id: str, enabled: bool) -> None:
        """Include or exclude an entity from every query, without changing it.

        A disabled entity still exists, still answers `get_entity()`, and
        keeps every component it had. It stops matching `get_entities_with()`
        and the other queries until it is enabled again.

        `EntityPool` uses this to park an idle entity, so systems do not pay
        for pooled entities that are not in play.

        Args:
            entity_id: The entity to enable or disable. Unknown ids are
                ignored, so a caller need not check first.
            enabled: True to include it in queries again, False to park it.
        """
        if entity_id not in self._entities:
            self._disabled.discard(entity_id)
            return

        if enabled:
            self._disabled.discard(entity_id)
        else:
            # A query that began with something disabled looks at the set as it
            # goes. One that began with nothing disabled has to be told.
            if not self._disabled:
                self._detached += 1
                self._changes += 1
            self._disabled.add(entity_id)

    def is_entity_enabled(self, entity_id: str) -> bool:
        """Whether `entity_id` currently matches queries.

        Unknown and removed entities report False -- they match nothing
        either way, and reporting True for something that does not exist
        would be the more surprising answer.
        """
        return entity_id in self._entities and entity_id not in self._disabled

    # -------------------------------------------------------------------------
    # Relations
    # -------------------------------------------------------------------------

    def set_parent(self, child_id: str, parent_id: str | None) -> None:
        """Make one entity own another, or detach it.

        Ownership means destruction cascades: removing the parent removes
        the child. It says nothing about position -- a child that should
        also *move* with its parent sets its `Transform` parent too. See
        `ecs.relations` for why those are separate.

        Args:
            child_id: The entity to be owned.
            parent_id: The owning entity, or None to detach and leave the
                child standing on its own.

        Raises:
            KeyError: If either entity is unknown. Silently doing nothing
                would leave a caller believing a cascade is wired up when
                it is not, and the symptom would be a leak much later.
            ValueError: If the link would make an entity its own ancestor.
                A cycle makes the cascade unbounded, and the natural
                mistake -- re-parenting a node under its own descendant --
                is easy to make and invisible until something is destroyed.
        """
        child = self._entities.get(child_id)
        if child is None:
            raise KeyError(f"Unknown child entity '{child_id}'")

        if parent_id is None:
            if child.has_component(ChildOf):
                child.remove_component(ChildOf)
            return

        self._check_parent(child_id, parent_id)

        # Replace rather than mutate: the component add/remove hooks are
        # what keep the reverse index true, and assigning `parent_id` in
        # place runs neither.
        if child.has_component(ChildOf):
            child.remove_component(ChildOf)
        child.add_component(ChildOf(parent_id=parent_id))

    def _check_parent(self, child_id: str, parent_id: str) -> None:
        """Refuse a link to an unknown owner, or one that closes a circle.

        Raises:
            KeyError: If there is no such owner.
            ValueError: If the child is the owner, or owns it.
        """
        if parent_id == child_id:
            raise ValueError(f"Entity '{child_id}' cannot be its own parent")
        if parent_id not in self._entities:
            raise KeyError(f"Unknown parent entity '{parent_id}'")
        ancestor: str | None = parent_id
        while ancestor is not None:
            if ancestor == child_id:
                raise ValueError(
                    f"Parenting '{child_id}' to '{parent_id}' would make it its "
                    "own ancestor; the destroy cascade would not terminate."
                )
            ancestor = self._parent_of.get(ancestor)

    def parent_of(self, child_id: str) -> str | None:
        """Return the id of the entity owning `child_id`, if any.

        Args:
            child_id: The entity to look up.

        Returns:
            The parent's id, or None if the entity has no parent or does
            not exist.
        """
        return self._parent_of.get(child_id)

    def children_of(self, parent_id: str) -> list[str]:
        """Return the ids of the entities `parent_id` owns, directly.

        Direct children only -- walk it yourself for a whole subtree.

        Args:
            parent_id: The owning entity.

        Returns:
            A snapshot list, safe to iterate while destroying what is in
            it. The live set is mutated by every detach.
        """
        return list(self._children.get(parent_id, ()))

    def _link(self, child_id: str, parent_id: str) -> None:
        """Record a parent-child relation in both directions.

        Called from the component-added hook, which fires only once the
        relation is attached -- and `set_parent()` detaches any previous
        one first, so there is never a stale link to clear here.

        Args:
            child_id: The owned entity.
            parent_id: The owning entity.
        """
        self._parent_of[child_id] = parent_id
        self._children[parent_id][child_id] = None

    def _unlink(self, child_id: str) -> None:
        """Drop whatever relation `child_id` had, if any.

        Args:
            child_id: The entity to release from its owner.
        """
        previous = self._parent_of.pop(child_id, None)
        if previous is None:
            return
        siblings = self._children.get(previous)
        if siblings is not None:
            siblings.pop(child_id, None)
            if not siblings:
                del self._children[previous]

    def get_entity(self, entity_id: str) -> Entity | None:
        """Retrieve a live entity by id.

        Args:
            entity_id: The id to look up.

        Returns:
            The entity, or None if it is unknown or already removed.
        """
        return self._entities.get(entity_id)

    def get_all_entities(self) -> Iterator[Entity]:
        """Iterate every live entity in the world.

        Entities may be created and destroyed meanwhile. One created is not
        iterated, and neither is one destroyed before its turn.

        Yields:
            Each registered entity.
        """
        for entity in tuple(self._entities.values()):
            if not entity._is_removed:
                yield entity

    def get_entities_with(
        self,
        *component_types: type[Component],
        without: tuple[type[Component], ...] = (),
        any_of: tuple[type[Component], ...] = (),
    ) -> Iterator[Entity]:
        """Iterate entities matching a component query.

        The positional types are an all-of: an entity must carry every one.
        `without` and `any_of` narrow that further. Each term is resolved
        through the inverted index, not by filtering the results.

        `without` on its own has no positive term to start from, so it scans
        every entity.

        The world may change while the query is iterated. An entity that starts
        to match is left for the next query, and one that is destroyed or
        disabled, or no longer matches, before its turn is skipped.

        Args:
            *component_types: Classes the entity must all carry.
            without: Classes the entity must carry none of.
            any_of: Classes the entity must carry at least one of. Given
                alongside positional types it narrows them; given alone it
                is the whole query.

        Yields:
            Each matching entity. Yields nothing when no term is given at
            all.

        Example:
            for enemy in manager.get_entities_with(Enemy, without=(Stunned,)):
                ...
            for burning in manager.get_entities_with(any_of=(OnFire, Scalded)):
                ...
        """
        if not component_types and not without and not any_of:
            return

        # Filtered in C, and only when there is anything to filter -- the
        # `if` is where most of the win is, since nothing is disabled in a
        # game that does not pool, and the test was being paid per entity
        # regardless. `filterfalse` over an eager `ids - self._disabled`
        # on purpose: see `_matching_entity_ids` on why that set must not
        # be mutated, and note the lazy form also keeps the original
        # semantics of consulting `_disabled` as iteration proceeds rather
        # than snapshotting it up front. Measured in
        # `docs/guides/performance.md`; the eager difference was slower.
        matching = self._matching_entity_ids(component_types, without, any_of)
        entity_ids: Iterable[str] = matching
        if self._disabled:
            entity_ids = filterfalse(self._disabled.__contains__, entity_ids)

        detached, changes = self._detached, self._changes
        self._start_reading(matching)
        try:
            if without or any_of:
                for entity_id in entity_ids:
                    entity = self._entities.get(entity_id)
                    if entity is not None and (
                        changes == self._changes
                        or (
                            entity_id not in self._disabled
                            and _matches(entity, component_types, without, any_of)
                        )
                    ):
                        yield entity
                return
            for entity_id in entity_ids:
                entity = self._entities.get(entity_id)
                if entity is not None and (
                    detached == self._detached
                    or (
                        entity_id not in self._disabled
                        and _carries(entity, component_types)
                    )
                ):
                    yield entity
        finally:
            self._stop_reading(matching)

    # -------------------------------------------------------------------------
    # Cached queries
    # -------------------------------------------------------------------------

    def register_cached_query(self, *component_types: type[Component]) -> None:
        """Mark a component combination as hot-path so its result set is cached.

        Register during system initialisation, for queries that run every
        frame. The cache is maintained incrementally as components are added
        and removed, trading a little bookkeeping for a query that skips the
        set intersection entirely. Do not register one-off queries.

        Args:
            *component_types: The component classes forming the query.

        Example:
            ```python
            class PhysicsSystem:
                def __init__(self, entity_manager: EntityManager) -> None:
                    entity_manager.register_cached_query(Transform, RigidBody)
            ```
        """
        self._query_cache.register_query(*component_types)

    def get_entities_with_cached(
        self, *component_types: type[Component]
    ) -> Iterator[Entity]:
        """Iterate entities for a query registered via `register_cached_query()`.

        Falls back to `get_entities_with()` when the exact combination was
        never registered. A registered query that currently matches nothing
        yields nothing — it does not fall back.

        Args:
            *component_types: The component classes forming the query.

        Yields:
            Each matching entity.
        """
        cached = self._query_cache.get_cached(*component_types)

        if cached is None:
            yield from self.get_entities_with(*component_types)
            return

        cached_ids: Iterable[str] = cached

        if self._disabled:
            cached_ids = filterfalse(self._disabled.__contains__, cached_ids)

        detached = self._detached
        for entity_id in cached_ids:
            entity = self._entities.get(entity_id)
            if entity is not None and (
                detached == self._detached
                or (
                    entity_id not in self._disabled
                    and _carries(entity, component_types)
                )
            ):
                yield entity

    # -------------------------------------------------------------------------
    # Fast-path tuple queries
    # -------------------------------------------------------------------------
    # These bypass the Entity wrapper and yield components directly. Use them in
    # hot systems (physics, rendering) that never need the entity itself.

    @overload
    def get_components(
        self, c1: type[C1], c2: type[C2], /
    ) -> Iterator[tuple[C1, C2]]: ...

    @overload
    def get_components(
        self, c1: type[C1], c2: type[C2], c3: type[C3], /
    ) -> Iterator[tuple[C1, C2, C3]]: ...

    @overload
    def get_components(
        self, c1: type[C1], c2: type[C2], c3: type[C3], c4: type[C4], /
    ) -> Iterator[tuple[C1, C2, C3, C4]]: ...

    @overload
    def get_components(
        self, *component_types: type[Component]
    ) -> Iterator[tuple[Component, ...]]: ...

    def get_components(
        self, *component_types: type[Component]
    ) -> Iterator[tuple[Component, ...]]:
        """Iterate component tuples for entities carrying all the given types.

        A combination given to `register_cached_query()` is read from the
        cache.

        Args:
            *component_types: Component classes the entity must all carry.
                Overloads give precise tuple types for two to four arguments.

        Yields:
            One tuple per matching entity, with components in the order the
            types were given.

        Example:
            ```python
            for transform, body in manager.get_components(Transform, RigidBody):
                transform.position += body.velocity * dt
            ```
        """
        if not component_types:
            return

        # Filtered in C, and only when there is anything to filter -- the
        # `if` is where most of the win is, since nothing is disabled in a
        # game that does not pool, and the test was being paid per entity
        # regardless. `filterfalse` over an eager `ids - self._disabled`
        # on purpose: see `_matching_entity_ids` on why that set must not
        # be mutated, and note the lazy form also keeps the original
        # semantics of consulting `_disabled` as iteration proceeds rather
        # than snapshotting it up front. Measured in
        # `docs/guides/performance.md`; the eager difference was slower.
        cached = self._query_cache.get_cached(*component_types)
        matching = (
            self._matching_entity_ids(component_types) if cached is None else cached
        )
        entity_ids: Iterable[str] = matching
        if self._disabled:
            entity_ids = filterfalse(self._disabled.__contains__, entity_ids)

        detached = self._detached
        self._start_reading(matching)
        try:
            for entity_id in entity_ids:
                entity = self._entities.get(entity_id)
                if entity is None or (
                    detached != self._detached
                    and (
                        entity_id in self._disabled
                        or not _carries(entity, component_types)
                    )
                ):
                    continue
                held = entity._components
                # A list first: a generator is started and stopped for each.
                yield tuple([held[c_type] for c_type in component_types])
        finally:
            self._stop_reading(matching)

    def get_components_with_entity(
        self, *component_types: type[Component]
    ) -> Iterator[tuple[Entity, tuple[Component, ...]]]:
        """Iterate `(entity, components)` pairs for entities carrying all types.

        Use instead of `get_components()` when the loop body also needs the
        entity — its id, its tags, or to attach and detach components. It reads
        the same cache.

        Args:
            *component_types: Component classes the entity must all carry.

        Yields:
            `(entity, components)` pairs, with components in the order the
            types were given.
        """
        if not component_types:
            return

        # Filtered in C, and only when there is anything to filter -- the
        # `if` is where most of the win is, since nothing is disabled in a
        # game that does not pool, and the test was being paid per entity
        # regardless. `filterfalse` over an eager `ids - self._disabled`
        # on purpose: see `_matching_entity_ids` on why that set must not
        # be mutated, and note the lazy form also keeps the original
        # semantics of consulting `_disabled` as iteration proceeds rather
        # than snapshotting it up front. Measured in
        # `docs/guides/performance.md`; the eager difference was slower.
        cached = self._query_cache.get_cached(*component_types)
        matching = (
            self._matching_entity_ids(component_types) if cached is None else cached
        )
        entity_ids: Iterable[str] = matching
        if self._disabled:
            entity_ids = filterfalse(self._disabled.__contains__, entity_ids)

        detached = self._detached
        self._start_reading(matching)
        try:
            for entity_id in entity_ids:
                entity = self._entities.get(entity_id)
                if entity is None or (
                    detached != self._detached
                    and (
                        entity_id in self._disabled
                        or not _carries(entity, component_types)
                    )
                ):
                    continue
                held = entity._components
                yield entity, tuple([held[c_type] for c_type in component_types])
        finally:
            self._stop_reading(matching)

    # -------------------------------------------------------------------------
    # Index maintenance
    # -------------------------------------------------------------------------

    def entity_ids_with(
        self,
        component_types: tuple[type[Component], ...],
        without: tuple[type[Component], ...] = (),
        any_of: tuple[type[Component], ...] = (),
    ) -> Iterator[str]:
        """Iterate live entity ids carrying every given component type.

        Unlike `get_entities_with()`, this does not skip disabled entities.
        It backs the query cache, which mirrors the component index;
        dormancy is applied when a query is iterated, not when its cache is
        built.

        Args:
            component_types: Classes an entity must all carry.
            without: Classes an entity must carry none of.
            any_of: Classes an entity must carry at least one of.

        Yields:
            Matching entity ids, excluding entities already removed.
        """
        if not component_types and not without and not any_of:
            return
        entities = self._entities
        matching = self._matching_entity_ids(component_types, without, any_of)
        self._start_reading(matching)
        try:
            for entity_id in matching:
                if entity_id in entities:
                    yield entity_id
        finally:
            self._stop_reading(matching)

    def _matching_entity_ids(
        self,
        component_types: tuple[type[Component], ...],
        without: tuple[type[Component], ...] = (),
        any_of: tuple[type[Component], ...] = (),
    ) -> Collection[str]:
        """Resolve a query against the inverted index, in a reproducible order.

        Smallest index first, and the result keeps that index's insertion
        order, so the same sequence of operations gives the same order in any
        process.

        For a single component type and no other terms the result is the index
        itself, so a caller must never mutate what this returns, must hold it
        with `_start_reading()` while the world can change, and must skip ids
        whose entity is already soft-removed. Any additional term produces a
        new collection.

        Args:
            component_types: Classes an entity must all carry. May be empty
                if `any_of` or `without` is given.
            without: Classes an entity must carry none of.
            any_of: Classes an entity must carry at least one of.

        Returns:
            The ids of entities satisfying every term, possibly empty.
        """
        result: Collection[str]

        if component_types:
            indexes = []
            for component_type in component_types:
                index = self._component_index.get(component_type)
                if not index:
                    return _EMPTY_IDS
                indexes.append(index)

            # A stable sort, so a tie falls to the order the caller named the
            # types in, which is itself reproducible.
            indexes.sort(key=len)
            result = indexes[0]
            for other in indexes[1:]:
                result = list(filter(other.__contains__, result))
        elif any_of:
            result = self._union_of(any_of)
        elif without:
            # No positive term at all: the candidate set is the whole world,
            # which is the only honest answer to "everything that is not X".
            # It costs a full scan, unlike every other shape here.
            result = tuple(self._entities)
        else:
            return _EMPTY_IDS

        if component_types and any_of:
            result = list(filter(self._union_of(any_of).__contains__, result))

        if without:
            excluded = self._union_of(without)
            if excluded:
                result = list(filterfalse(excluded.__contains__, result))

        return result

    def _index_to_change(self, component_type: type[Component]) -> dict[str, None]:
        """Return a type's index, safe to edit.

        A query reads the index itself. One that is part of the way through
        keeps it as it was, and a copy takes its place, so a burst of changes
        inside a query copies once, and a change outside one copies nothing.

        Args:
            component_type: The class whose index is about to change.
        """
        index = self._component_index[component_type]
        if id(index) in self._readers:
            index = dict(index)
            self._component_index[component_type] = index
        return index

    def _start_reading(self, entity_ids: Collection[str]) -> None:
        """Keep a collection of ids as it is until `_stop_reading()`."""
        key = id(entity_ids)
        self._readers[key] = self._readers.get(key, 0) + 1

    def _stop_reading(self, entity_ids: Collection[str]) -> None:
        """Give back what `_start_reading()` held."""
        key = id(entity_ids)
        left = self._readers[key] - 1
        if left:
            self._readers[key] = left
        else:
            del self._readers[key]

    def _union_of(
        self, component_types: tuple[type[Component], ...]
    ) -> dict[str, None]:
        """Union the indexes for several component types, keeping their order.

        Args:
            component_types: The classes whose indexes to combine.

        Returns:
            A new ordered set of every id carrying at least one of them.
        """
        union: dict[str, None] = {}
        for component_type in component_types:
            index = self._component_index.get(component_type)
            if index:
                union.update(index)
        return union

    def _on_entity_component_added(
        self, entity_id: str, component_type: type[Component]
    ) -> None:
        """Index an entity under a component type it just gained.

        Args:
            entity_id: The id of the entity that gained the component.
            component_type: The component class that was attached.

        Raises:
            KeyError: If it is a `ChildOf` that names no entity of this world.
            ValueError: If it is a `ChildOf` that closes a circle. Either way
                the entity does not keep it.
        """
        entity = self._entities.get(entity_id)
        if component_type is ChildOf and entity is not None:
            relation = entity.get_component(ChildOf)
            try:
                self._check_parent(entity_id, relation.parent_id)
            except (KeyError, ValueError):
                entity._drop_component(ChildOf)
                raise
            self._link(entity_id, relation.parent_id)
        self._changes += 1
        self._index_to_change(component_type)[entity_id] = None
        self._query_cache.on_component_added(entity_id, component_type)
        if entity is None:
            return

        # After the indexes, so a subscriber can already query for what it
        # was just told about.
        callbacks = self._component_added_callbacks.get(component_type)
        if callbacks:
            self._notify(callbacks, entity, entity.get_component(component_type))

    def _on_entity_component_removed(
        self, entity_id: str, component_type: type[Component], component: Component
    ) -> None:
        """Drop an entity from the index for a component type it just lost.

        Args:
            entity_id: The id of the entity that lost the component.
            component_type: The component class that was detached.
            component: The detached instance, which the entity no longer
                holds and an observer therefore cannot fetch back.
        """
        self._detached += 1
        self._changes += 1
        self._index_to_change(component_type).pop(entity_id, None)
        self._query_cache.on_component_removed(entity_id, component_type)
        if component_type is ChildOf:
            self._unlink(entity_id)

        callbacks = self._component_removed_callbacks.get(component_type)
        if callbacks:
            entity = self._entities.get(entity_id)
            if entity is not None:
                self._notify(callbacks, entity, component)


def _carries(entity: Entity, component_types: tuple[type[Component], ...]) -> bool:
    """Whether an entity still has every component a query asked for."""
    return all(map(entity._components.__contains__, component_types))


def _matches(
    entity: Entity,
    component_types: tuple[type[Component], ...],
    without: tuple[type[Component], ...],
    any_of: tuple[type[Component], ...],
) -> bool:
    """Whether an entity still satisfies every term of a narrowed query."""
    has = entity._components.__contains__
    return (
        all(map(has, component_types))
        and not any(map(has, without))
        and (not any_of or any(map(has, any_of)))
    )
