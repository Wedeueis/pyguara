"""Audio source system for processing entity audio components.

Updates spatial audio positions and handles audio lifecycle.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pyguara.audio.audio_system import IAudioSystem
from pyguara.audio.components import AudioEmitter, AudioListener, AudioSource, play
from pyguara.audio.types import SpatialAudioConfig
from pyguara.common.components import Transform
from pyguara.common.types import Vector2
from pyguara.log import get_logger

if TYPE_CHECKING:
    from pyguara.ecs.component import Component
    from pyguara.ecs.entity import Entity
    from pyguara.ecs.manager import EntityManager
    from pyguara.resources.manager import ResourceManager
    from pyguara.resources.types import AudioClip

logger = get_logger(__name__)


def _is_spatial(source: AudioSource, entity: Entity) -> bool:
    """Whether a source is heard from somewhere: an entity with no place is not."""
    return source.spatial and entity.has_component(Transform)


class AudioSourceSystem:
    """System that processes AudioSource components.

    Responsibilities:
    - Play/stop audio based on component state
    - Update spatial audio positions each frame
    - Handle auto-play on component attach
    - Clean up audio when entities are destroyed

    Example:
        system = AudioSourceSystem(entity_manager, audio_system, resource_manager)

        # In game loop
        system.update(dt)
    """

    def __init__(
        self,
        entity_manager: EntityManager,
        audio_system: IAudioSystem,
        resource_manager: ResourceManager | None = None,
    ) -> None:
        """Initialize the audio source system.

        Args:
            entity_manager: Entity manager to query for components.
            audio_system: Audio system for playback.
            resource_manager: Optional resource manager for loading clips.
        """
        self._entity_manager = entity_manager
        self._audio_system = audio_system
        self._resource_manager = resource_manager
        # None follows the audio system's own.
        self._spatial_config: SpatialAudioConfig | None = None
        self._listener_position = Vector2(0, 0)
        self._clip_cache: dict[str, AudioClip] = {}
        # The spatial configuration for each `max_distance` in use, and what
        # they were made from.
        self._ranges: dict[float, SpatialAudioConfig] = {}
        self._ranged: SpatialAudioConfig | None = None

        entity_manager.subscribe_entity_removed(self._on_entity_removed)
        entity_manager.subscribe_component_removed(AudioSource, self._on_source_removed)

    def _on_entity_removed(self, entity: Entity) -> None:
        """Stop the sound of an entity that is gone."""
        if entity.has_component(AudioSource):
            self._stop_source(entity.get_component(AudioSource))

    def _on_source_removed(self, _: Entity, source: Component) -> None:
        """Stop the sound of a source taken off its entity."""
        assert isinstance(source, AudioSource)
        self._stop_source(source)

    @property
    def listener_position(self) -> Vector2:
        """Get the current listener position."""
        return self._listener_position

    def set_spatial_config(self, config: SpatialAudioConfig) -> None:
        """Set how this scene's sources and emitters fade with distance.

        Args:
            config: What to use in place of the audio system's own.
        """
        self._spatial_config = config

    def update(self, dt: float) -> None:
        """Update all audio sources.

        Args:
            dt: Delta time since last update.
        """
        # Update listener position from AudioListener entities
        self._update_listener_position()

        shared = self._spatial_config or self._audio_system.get_spatial_config()
        if shared is not self._ranged:
            self._ranged = shared
            self._ranges.clear()

        # Process AudioSource components
        self._process_audio_sources()

        # Process AudioEmitter components
        self._process_audio_emitters()

    def _update_listener_position(self) -> None:
        """Find and update listener position from AudioListener entity."""
        for entity in self._entity_manager.get_entities_with(AudioListener, Transform):
            listener = entity.get_component(AudioListener)
            if listener and listener.active:
                transform = entity.get_component(Transform)
                if transform:
                    self._listener_position = transform.world_position
                    self._audio_system.set_listener_position(self._listener_position)
                    break  # Only one active listener

    def _process_audio_sources(self) -> None:
        """Process all AudioSource components."""
        for entity in self._entity_manager.get_entities_with(AudioSource):
            source = entity.get_component(AudioSource)
            if not source:
                continue

            # Reconcile against reality first. A one-shot sound finishes
            # with no callback, so without this `is_playing` stays True
            # forever and the source can never be replayed. A looping sound
            # stays active until it is explicitly stopped.
            if (
                source._handle is not None
                and not source._stop_requested
                and not self._audio_system.is_sound_active(source._handle)
            ):
                source._handle = None
                source._is_playing = False

            # Handle stop requests
            if source._stop_requested:
                self._stop_source(source)
                continue

            # Auto-play fires exactly once, the first frame the source is
            # eligible; `_auto_played` latches so an ended one-shot is not
            # immediately restarted here.
            if source.auto_play and not source._auto_played and source._handle is None:
                source._auto_played = True
                play(source)

            # Handle play requests
            if source._is_playing and source._handle is None:
                self._play_source(source, entity)

            # Update spatial position for playing sources
            if source._handle is not None and _is_spatial(source, entity):
                position = entity.get_component(Transform).world_position
                self._update_spatial_position(source, position)

    def _process_audio_emitters(self) -> None:
        """Process AudioEmitter components for one-shot sounds."""
        entities_to_remove_emitter = []

        for entity in self._entity_manager.get_entities_with(AudioEmitter):
            emitter = entity.get_component(AudioEmitter)
            if not emitter or emitter.played:
                if emitter and emitter.remove_after_play and emitter.played:
                    entities_to_remove_emitter.append((entity, emitter))
                continue

            # Play the sound
            clip = self._get_clip(emitter.clip_path)
            if clip:
                transform = (
                    entity.get_component(Transform)
                    if entity.has_component(Transform)
                    else None
                )
                if transform:
                    self._audio_system.play_sfx_at_position(
                        clip,
                        transform.world_position,
                        self._listener_position,
                        volume=emitter.volume,
                        spatial=self._ranged,
                    )
                else:
                    self._audio_system.play_sfx(clip, volume=emitter.volume)

            emitter.played = True

        # Remove emitters that should be removed after playing
        for entity, emitter in entities_to_remove_emitter:
            entity.remove_component(type(emitter))

    def _play_source(self, source: AudioSource, entity: Entity) -> None:
        """Start playing an audio source.

        Args:
            source: The AudioSource component.
            entity: The entity with the source.
        """
        if not source.clip_path:
            source._is_playing = False
            return

        clip = self._get_clip(source.clip_path)
        if not clip:
            logger.warning(f"Could not load audio clip: {source.clip_path}")
            source._is_playing = False
            return

        loops = -1 if source.loop else 0

        if _is_spatial(source, entity):
            source._handle = self._audio_system.play_sfx_at_position(
                clip,
                entity.get_component(Transform).world_position,
                self._listener_position,
                volume=source.volume,
                loops=loops,
                priority=source.priority,
                pitch=source.pitch,
                spatial=self._range(source.max_distance),
            )
        else:
            source._handle = self._audio_system.play_sfx(
                clip,
                volume=source.volume,
                loops=loops,
                priority=source.priority,
                pitch=source.pitch,
            )

        if source._handle is not None:
            logger.debug(f"Started audio source: {source.clip_path}")
        elif not source.loop:
            # Out of earshot, or no voice free. A loop is tried again until it
            # can be heard; a one-shot's moment has passed.
            source._is_playing = False

    def _stop_source(self, source: AudioSource) -> None:
        """Stop an audio source.

        Args:
            source: The AudioSource component to stop.
        """
        if source._handle is not None:
            self._audio_system.stop_sfx(source._handle)
            logger.debug(f"Stopped audio source: {source.clip_path}")

        source._handle = None
        source._is_playing = False
        source._stop_requested = False

    def _update_spatial_position(self, source: AudioSource, position: Vector2) -> None:
        """Update the spatial position of a playing source.

        Args:
            source: The AudioSource component.
            position: Current world position.
        """
        handle = source._handle
        if handle is None:
            return

        # Calculate attenuation and panning
        distance = position.distance_to(self._listener_position)
        config = self._range(source.max_distance)
        attenuation = config.calculate_attenuation(distance)
        pan = config.calculate_pan(position, self._listener_position)

        self._audio_system.set_sound_mix(handle, attenuation, pan)

    def _range(self, max_distance: float) -> SpatialAudioConfig:
        """Return the spatial configuration for a source's `max_distance`.

        A source heard no further than the shared reference distance gets a
        closer one, so it still fades rather than cutting off.
        """
        found = self._ranges.get(max_distance)
        if found is None:
            shared = self._ranged or SpatialAudioConfig()
            found = self._ranges[max_distance] = replace(
                shared,
                max_distance=max_distance,
                reference_distance=min(shared.reference_distance, max_distance / 2.0),
            )
        return found

    def _get_clip(self, path: str) -> AudioClip | None:
        """Get or load an audio clip.

        Args:
            path: Path to the audio file.

        Returns:
            The AudioClip, or None if loading failed.
        """
        if path in self._clip_cache:
            return self._clip_cache[path]

        if self._resource_manager:
            try:
                from pyguara.resources.types import AudioClip

                clip = self._resource_manager.load(path, AudioClip)  # type: ignore[type-abstract]
                self._clip_cache[path] = clip
                return clip
            except Exception as e:
                logger.error(f"Failed to load audio clip '{path}': {e}")
                return None

        return None

    def cleanup(self) -> None:
        """Stop all playing audio sources, and stop watching the entities."""
        manager = self._entity_manager
        manager.unsubscribe_entity_removed(self._on_entity_removed)
        manager.unsubscribe_component_removed(AudioSource, self._on_source_removed)
        for entity in self._entity_manager.get_entities_with(AudioSource):
            source = entity.get_component(AudioSource)
            if source and source._handle is not None:
                self._stop_source(source)

        self._clip_cache.clear()
