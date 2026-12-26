"""Pygame implementation of the Audio System with spatial audio and bus support."""

import contextlib
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass

import pygame

from pyguara import assets
from pyguara.audio.audio_system import require_capability, resolve_loop_points
from pyguara.audio.types import (
    AudioBusManager,
    AudioBusType,
    AudioCapability,
    AudioEffect,
    AudioPriority,
    PlayingSoundInfo,
    SoundHandle,
    SpatialAudioConfig,
    clamp_volume,
    new_sound_handle,
)
from pyguara.common.types import Vector2
from pyguara.log import get_logger
from pyguara.resources.meta import AudioMeta
from pyguara.resources.types import AudioClip

logger = get_logger(__name__)

_DRIVER_VARIABLE = "SDL_AUDIODRIVER"


def _open_mixer(frequency: int, size: int, channels: int, buffer: int) -> None:
    """Open the mixer, running silently if this machine has no audio output.

    A disabled or missing sound device shouldn't stop a game from starting, so this
    falls back to SDL's dummy driver. The rest of the audio system works as normal, and
    what's played just isn't heard. The variable is only needed while opening.

    Args:
        frequency: Sample rate.
        size: Sample size.
        channels: Number of audio channels.
        buffer: Buffer size.

    Raises:
        pygame.error: If even the dummy driver can't open.
    """
    try:
        pygame.mixer.init(frequency, size, channels, buffer)
        return
    except pygame.error as error:
        logger.warning("No audio output, so the game will be silent: %s", error)

    configured = os.environ.get(_DRIVER_VARIABLE)
    os.environ[_DRIVER_VARIABLE] = "dummy"
    try:
        pygame.mixer.init(frequency, size, channels, buffer)
    finally:
        if configured is None:
            del os.environ[_DRIVER_VARIABLE]
        else:
            os.environ[_DRIVER_VARIABLE] = configured


@dataclass(slots=True)
class _Mix:
    """What a sound was started with, so its volume can be worked out again."""

    sound: pygame.mixer.Sound
    """Told apart from whatever its channel is recycled for."""
    gain: float
    """Base volume times the import gain: all but the bus and the distance."""
    attenuation: float
    pan: float


class PygameAudioSystem:
    """Pygame implementation for the PyGuara AudioSystem.

    Provides spatial audio with distance attenuation and stereo panning,
    a bus hierarchy (Master -> SFX/Music/Voice), priority-based channel
    management, and volume control per bus and globally.

    Reports `AudioCapability.NONE`: `pygame.mixer` has no per-play pitch,
    no loop points and no per-bus processing. A request for one raises;
    see `AudioCapability`.
    """

    def __init__(
        self,
        frequency: int = 44100,
        size: int = -16,
        channels: int = 2,
        buffer: int = 512,
        num_channels: int = 32,
    ):
        """Initialize the Pygame mixer with advanced audio features.

        Args:
            frequency: Sample rate (44100 Hz is CD quality).
            size: Sample size (-16 is 16-bit signed).
            channels: Number of audio channels (2 for stereo).
            buffer: Buffer size (512 is low latency).
            num_channels: Number of mixer channels for simultaneous sounds.
        """
        _open_mixer(frequency, size, channels, buffer)
        pygame.mixer.set_num_channels(num_channels)
        self._num_channels = num_channels

        # Bus management
        self._bus_manager = AudioBusManager()

        # Spatial audio configuration
        self._spatial_config = SpatialAudioConfig()
        self._listener_position = Vector2(0, 0)

        # Sound tracking for priority management, keyed by the handle the
        # caller holds. `_mixes` mirrors `_playing_sounds` with what each was
        # started with.
        self._playing_sounds: dict[SoundHandle, PlayingSoundInfo] = {}
        self._mixes: dict[SoundHandle, _Mix] = {}
        self._shut_down = False

        # Clip paths already warned about for loop points this backend
        # cannot honour, so a looping sound warns once rather than on
        # every play.
        self._warned_loop_points: set[str] = set()

        # Apply initial music volume
        pygame.mixer.music.set_volume(self._get_effective_music_volume())

    @property
    def capabilities(self) -> AudioCapability:
        """Report that none of the optional capabilities are available."""
        return AudioCapability.NONE

    # ========== Spatial Audio ==========

    def play_sfx(
        self,
        clip: AudioClip,
        volume: float = 1.0,
        loops: int = 0,
        priority: AudioPriority = AudioPriority.NORMAL,
        bus: AudioBusType = AudioBusType.SFX,
        pitch: float = 1.0,
        loop_start: float | None = None,
        loop_end: float | None = None,
    ) -> SoundHandle | None:
        """Play a sound effect with priority and bus routing."""
        self._decline_unsupported(clip, loops, pitch, loop_start, loop_end)
        return self._play_sound(
            clip=clip,
            volume=volume,
            loops=loops,
            priority=priority,
            bus=bus,
            position=None,
            pitch=pitch,
            loop_start=loop_start,
            loop_end=loop_end,
        )

    def _decline_unsupported(
        self,
        clip: AudioClip,
        loops: int,
        pitch: float,
        loop_start: float | None,
        loop_end: float | None,
    ) -> None:
        """Refuse the parts of a play request this mixer cannot honour.

        Called before anything else a play does, so a bad request is reported
        wherever the listener is.

        Loop points passed as arguments raise. Loop points read from a clip's
        `.meta` sidecar warn once and the clip loops whole. Neither applies to
        a one-shot (`loops=0`). A malformed range is always rejected.

        Args:
            clip: The clip about to play.
            loops: The requested loop count; 0 makes loop points moot.
            pitch: The requested playback rate.
            loop_start: Explicit loop start, if any.
            loop_end: Explicit loop end, if any.

        Raises:
            UnsupportedAudioCapability: For a pitch other than 1.0, or
                for loop points passed as arguments.
            ValueError: If the loop range is negative or inverted.
        """
        if pitch != 1.0:
            require_capability(self, AudioCapability.PITCH)

        # Called for its validation even when `loops` is 0, so an inverted
        # range is reported rather than quietly dropped.
        start, _end, explicit = resolve_loop_points(clip, loop_start, loop_end)
        if start is None or loops == 0:
            return
        if explicit:
            require_capability(self, AudioCapability.LOOP_POINTS)
        elif clip.path not in self._warned_loop_points:
            self._warned_loop_points.add(clip.path)
            logger.warning(
                "'%s' declares loop points its backend cannot honour "
                "(%s does not support LOOP_POINTS); looping the whole clip",
                clip.path,
                type(self).__name__,
            )

    def play_sfx_at_position(
        self,
        clip: AudioClip,
        source_pos: Vector2,
        listener_pos: Vector2,
        volume: float = 1.0,
        loops: int = 0,
        priority: AudioPriority = AudioPriority.NORMAL,
        bus: AudioBusType = AudioBusType.SFX,
        pitch: float = 1.0,
        loop_start: float | None = None,
        loop_end: float | None = None,
        spatial: SpatialAudioConfig | None = None,
    ) -> SoundHandle | None:
        """Play a sound effect with spatial positioning."""
        heard = spatial if spatial is not None else self._spatial_config
        self._decline_unsupported(clip, loops, pitch, loop_start, loop_end)

        # Calculate distance-based attenuation
        distance = math.sqrt(
            (source_pos.x - listener_pos.x) ** 2 + (source_pos.y - listener_pos.y) ** 2
        )
        attenuation = heard.calculate_attenuation(distance)

        # Don't play if too far away
        if attenuation <= 0.001:
            return None

        # Calculate stereo panning
        pan = heard.calculate_pan(source_pos, listener_pos)

        return self._play_sound(
            clip=clip,
            volume=volume,
            attenuation=attenuation,
            loops=loops,
            priority=priority,
            bus=bus,
            position=source_pos,
            pan=pan,
            pitch=pitch,
            loop_start=loop_start,
            loop_end=loop_end,
        )

    def _play_sound(
        self,
        clip: AudioClip,
        volume: float,
        loops: int,
        priority: AudioPriority,
        bus: AudioBusType,
        position: Vector2 | None,
        attenuation: float = 1.0,
        pan: float = 0.0,
        pitch: float = 1.0,
        loop_start: float | None = None,
        loop_end: float | None = None,
        sound: pygame.mixer.Sound | None = None,
    ) -> SoundHandle | None:
        """Play a sound with all available options.

        Args:
            clip: The clip being played.
            volume: Base volume before the distance, bus and import gains.
            loops: Times to loop, -1 for forever.
            priority: Priority for channel stealing.
            bus: The bus to route through.
            position: World position, for a spatial sound.
            attenuation: How much of it the distance leaves, 0 to 1.
            pan: Stereo pan.
            pitch: Already declined unless a subclass honours it.
            loop_start: Already declined unless a subclass honours it.
            loop_end: Already declined unless a subclass honours it.
            sound: What to play in place of the clip's own sound, for a
                subclass that has rendered a variant of it.

        Returns:
            A handle, or None if no channel was available.
        """
        native_sound = sound if sound is not None else clip.native_handle

        if not (hasattr(native_sound, "set_volume") and hasattr(native_sound, "play")):
            logger.error("Resource '%s' is not a valid Sound", clip.path)
            return None

        base_volume = clamp_volume(volume)

        # Per-asset import gain from an AudioMeta sidecar (volume_db), if any.
        import_meta = clip.import_meta
        import_gain = (
            import_meta.get_volume_multiplier()
            if isinstance(import_meta, AudioMeta)
            else 1.0
        )

        mix = _Mix(native_sound, base_volume * import_gain, attenuation, pan)

        # Find available channel or steal one
        channel = self._get_available_channel(priority)
        if channel is None:
            logger.debug("No available channels for sound '%s'", clip.path)
            return None

        try:
            # Loudness and stereo pan go on the CHANNEL, never the Sound: the
            # Sound object is shared by every concurrent play of the same clip
            # (ResourceManager caches it), so `sound.set_volume()` for one
            # spatial instance silently rewrites every other one.
            channel.play(native_sound, loops=loops)
            self._apply_mix(channel, mix, bus)
            if self._bus_manager.is_bus_paused(bus):
                channel.pause()
            channel_id: int = channel.id
        except pygame.error as e:
            logger.error("Error playing sound '%s': %s", clip.path, e, exc_info=True)
            return None

        # Track playing sound
        handle = new_sound_handle()
        self._playing_sounds[handle] = PlayingSoundInfo(
            handle=handle,
            channel_id=channel_id,
            clip_path=clip.path,
            priority=priority,
            bus=bus,
            base_volume=base_volume,
            position=position,
            is_spatial=position is not None,
        )
        self._mixes[handle] = mix

        return handle

    def _get_available_channel(
        self, priority: AudioPriority
    ) -> pygame.mixer.Channel | None:
        """Get an available channel, potentially stealing from lower priority sounds."""
        # First, try to find a free channel
        # Note: pygame.mixer.find_channel() can return None if no channels available
        channel: pygame.mixer.Channel | None = pygame.mixer.find_channel()
        if channel is not None:
            return channel

        # No free channels - try priority-based stealing
        return self._steal_channel(priority)

    def _steal_channel(self, priority: AudioPriority) -> pygame.mixer.Channel | None:
        """Steal a channel from a lower priority sound."""
        # Find the lowest priority sound that's lower than our priority
        lowest_priority = priority.value
        lowest: PlayingSoundInfo | None = None
        finished: list[PlayingSoundInfo] = []

        for info in self._playing_sounds.values():
            # Check if channel is still playing
            try:
                channel = pygame.mixer.Channel(info.channel_id)
                if not channel.get_busy():
                    # Channel finished, mark for cleanup
                    finished.append(info)
                    continue
            except pygame.error:
                finished.append(info)
                continue

            # Check priority for stealing
            if info.priority.value < lowest_priority:
                lowest_priority = info.priority.value
                lowest = info

        # Clean up finished sounds
        for info in finished:
            self._forget(info.handle)

        # Return a finished channel if available
        if finished:
            try:
                return pygame.mixer.Channel(finished[0].channel_id)
            except pygame.error:
                pass

        # Steal if we found a lower priority sound
        if lowest is not None:
            try:
                channel = pygame.mixer.Channel(lowest.channel_id)
                channel.stop()
                self._forget(lowest.handle)
                logger.debug(
                    "Stole channel %d from lower priority sound", lowest.channel_id
                )
                return channel
            except pygame.error:
                pass

        return None

    @staticmethod
    def _channel_stereo(volume: float, pan: float) -> tuple[float, float]:
        """Split a mono volume into (left, right) channel gains for a pan.

        Args:
            volume: Mono loudness (0.0 to 1.0).
            pan: -1.0 = full left, 0.0 = centred, 1.0 = full right.

        Returns:
            (left, right) gains, each `volume` scaled by that side's share.
        """
        pan = max(-1.0, min(1.0, pan))
        if pan >= 0.0:
            return volume * (1.0 - pan), volume
        return volume, volume * (1.0 + pan)

    @classmethod
    def _set_channel_volume(
        cls, channel: pygame.mixer.Channel, volume: float, pan: float
    ) -> None:
        """Apply loudness + pan to a channel.

        A centred sound uses single-argument ``set_volume``, which also clears
        any left/right split the channel kept from a previous, panned sound --
        channels are recycled, so without this a centred sound inherits the
        last one's hard pan.
        """
        if abs(pan) < 1e-3:
            channel.set_volume(volume)
        else:
            left, right = cls._channel_stereo(volume, pan)
            channel.set_volume(left, right)

    def _apply_mix(
        self, channel: pygame.mixer.Channel, mix: _Mix, bus: AudioBusType
    ) -> None:
        """Set a channel to its sound's loudness on a bus, and its pan."""
        name = self._bus_manager.get_bus_for_type(bus)
        bus_volume = self._bus_manager.get_effective_volume(name)
        loudness = min(1.0, mix.gain * mix.attenuation * bus_volume)
        self._set_channel_volume(channel, loudness, mix.pan)

    def _remix(self) -> None:
        """Apply the buses' current volumes to everything playing."""
        for handle, info in list(self._playing_sounds.items()):
            if self.is_sound_active(handle):
                with contextlib.suppress(pygame.error):
                    self._apply_mix(
                        pygame.mixer.Channel(info.channel_id),
                        self._mixes[handle],
                        info.bus,
                    )
        pygame.mixer.music.set_volume(self._get_effective_music_volume())

    def _forget(self, sound: SoundHandle) -> None:
        """Drop all tracking for a sound that is no longer ours."""
        self._playing_sounds.pop(sound, None)
        self._mixes.pop(sound, None)

    def is_sound_active(self, sound: SoundHandle) -> bool:
        """Return True only while the sound this handle refers to is playing.

        Reaps the tracking tables as a side effect when the sound has ended or
        its channel has been recycled by an unrelated one.
        """
        mix = self._mixes.get(sound)
        info = self._playing_sounds.get(sound)
        if mix is not None and info is not None:
            try:
                pg_channel = pygame.mixer.Channel(info.channel_id)
                if pg_channel.get_busy() and pg_channel.get_sound() is mix.sound:
                    return True
            except pygame.error:
                pass
        self._forget(sound)
        return False

    def set_sound_mix(self, sound: SoundHandle, attenuation: float, pan: float) -> None:
        """Update volume attenuation and stereo pan for an already-playing sound."""
        info = self._playing_sounds.get(sound)
        if info is None or not self.is_sound_active(sound):
            return
        mix = self._mixes[sound]
        mix.attenuation = clamp_volume(attenuation)
        mix.pan = pan
        with contextlib.suppress(pygame.error):
            self._apply_mix(pygame.mixer.Channel(info.channel_id), mix, info.bus)

    # ========== Basic SFX Control ==========

    def stop_sfx(self, sound: SoundHandle) -> None:
        """Stop one playing sound.

        A handle this system never issued, or one whose sound has already
        ended, is a no-op -- and, unlike a channel number, cannot stop
        whatever is playing there now.
        """
        info = self._playing_sounds.get(sound)
        if info is None:
            return
        with contextlib.suppress(pygame.error):
            pygame.mixer.Channel(info.channel_id).stop()
        self._forget(sound)

    def pause_bus(self, bus: AudioBusType) -> None:
        """Hold everything on a bus where it is; the master bus holds all."""
        self._set_paused(bus, True)

    def resume_bus(self, bus: AudioBusType) -> None:
        """Let what `pause_bus` held go on."""
        self._set_paused(bus, False)

    def is_bus_paused(self, bus: AudioBusType) -> bool:
        """Whether a bus is held, by itself or by the master bus."""
        return self._bus_manager.is_bus_paused(bus)

    def _set_paused(self, bus: AudioBusType, paused: bool) -> None:
        self._bus_manager.set_bus_paused(bus, paused)
        for handle, info in list(self._playing_sounds.items()):
            if self.is_sound_active(handle):
                channel = pygame.mixer.Channel(info.channel_id)
                if self._bus_manager.is_bus_paused(info.bus):
                    channel.pause()
                else:
                    channel.unpause()
        if self._bus_manager.is_bus_paused(AudioBusType.MUSIC):
            pygame.mixer.music.pause()
        else:
            pygame.mixer.music.unpause()

    def pause_sfx(self) -> None:
        """Pause the SFX bus."""
        self.pause_bus(AudioBusType.SFX)

    def resume_sfx(self) -> None:
        """Resume the SFX bus."""
        self.resume_bus(AudioBusType.SFX)

    # ========== Music Control ==========

    def play_music(
        self, path: str, loop: bool = True, fade_ms: int = 1000, crossfade: bool = False
    ) -> None:
        """Stream background music from disk.

        Raises:
            UnsupportedAudioCapability: If `crossfade` is asked for:
                `pygame.mixer.music` plays one track.
        """
        if crossfade:
            require_capability(self, AudioCapability.INTERACTIVE_MUSIC)
        try:
            if assets.in_pack(path):
                # From memory, the format named by the extension.
                pygame.mixer.music.load(assets.open(path), path.rsplit(".", 1)[-1])
            else:
                pygame.mixer.music.load(path)  # streamed from disk
            loops = -1 if loop else 0
            pygame.mixer.music.play(loops=loops, fade_ms=fade_ms)
            pygame.mixer.music.set_volume(self._get_effective_music_volume())
            if self._bus_manager.is_bus_paused(AudioBusType.MUSIC):
                pygame.mixer.music.pause()
        except pygame.error as e:
            logger.error("Failed to play music '%s': %s", path, e, exc_info=True)

    def play_music_layers(
        self,
        paths: Sequence[str],
        levels: Sequence[float],
        loop: bool = True,
        fade_ms: int = 1000,
        crossfade: bool = False,
    ) -> None:
        """Refuse: `pygame.mixer.music` plays one track.

        Raises:
            UnsupportedAudioCapability: Always.
        """
        require_capability(self, AudioCapability.INTERACTIVE_MUSIC)

    def set_music_layer(self, layer: int, level: float, fade_ms: int = 500) -> None:
        """Refuse: `pygame.mixer.music` plays one track.

        Raises:
            UnsupportedAudioCapability: Always.
        """
        require_capability(self, AudioCapability.INTERACTIVE_MUSIC)

    def duck_music(
        self,
        sound: SoundHandle,
        depth: float,
        attack_ms: int = 50,
        release_ms: int = 500,
    ) -> None:
        """Refuse: `pygame.mixer` has no envelope to dip the music with.

        Raises:
            UnsupportedAudioCapability: Always.
        """
        require_capability(self, AudioCapability.DUCKING)

    def stop_music(self, fade_ms: int = 1000) -> None:
        """Stop the currently playing music."""
        pygame.mixer.music.fadeout(fade_ms)

    def pause_music(self) -> None:
        """Pause the currently playing music."""
        self.pause_bus(AudioBusType.MUSIC)

    def resume_music(self) -> None:
        """Resume the paused music."""
        self.resume_bus(AudioBusType.MUSIC)

    def is_music_playing(self) -> bool:
        """Check if music is currently playing."""
        return bool(pygame.mixer.music.get_busy())

    # ========== Volume Control (Legacy API) ==========

    def set_master_volume(self, volume: float) -> None:
        """Set the global master volume."""
        self.set_bus_volume(AudioBusType.MASTER, volume)

    def set_sfx_volume(self, volume: float) -> None:
        """Set the sound effects volume."""
        self.set_bus_volume(AudioBusType.SFX, volume)

    def set_music_volume(self, volume: float) -> None:
        """Set the music volume."""
        self.set_bus_volume(AudioBusType.MUSIC, volume)

    def get_master_volume(self) -> float:
        """Get the master volume."""
        return self.get_bus_volume(AudioBusType.MASTER)

    def get_sfx_volume(self) -> float:
        """Get the sound effects volume."""
        return self.get_bus_volume(AudioBusType.SFX)

    def get_music_volume(self) -> float:
        """Get the music volume."""
        return self.get_bus_volume(AudioBusType.MUSIC)

    def _get_effective_music_volume(self) -> float:
        """Calculate effective music volume from bus hierarchy."""
        return self._bus_manager.get_effective_volume("music")

    # ========== Bus Management ==========

    def set_bus_volume(self, bus: AudioBusType, volume: float) -> None:
        """Set a bus's volume; sounds already playing on it follow."""
        bus_name = self._bus_manager.get_bus_for_type(bus)
        self._bus_manager.set_bus_volume(bus_name, volume)
        self._remix()

    def get_bus_volume(self, bus: AudioBusType) -> float:
        """Get the volume of a specific audio bus."""
        bus_name = self._bus_manager.get_bus_for_type(bus)
        bus_obj = self._bus_manager.get_bus(bus_name)
        return bus_obj.volume if bus_obj else 1.0

    def set_bus_muted(self, bus: AudioBusType, muted: bool) -> None:
        """Mute or unmute a bus; sounds already playing on it follow."""
        bus_name = self._bus_manager.get_bus_for_type(bus)
        self._bus_manager.set_bus_muted(bus_name, muted)
        self._remix()

    def is_bus_muted(self, bus: AudioBusType) -> bool:
        """Check if a bus is muted."""
        bus_name = self._bus_manager.get_bus_for_type(bus)
        bus_obj = self._bus_manager.get_bus(bus_name)
        return bus_obj.muted if bus_obj else False

    def set_bus_effects(
        self, bus: AudioBusType, effects: Sequence[AudioEffect]
    ) -> None:
        """Decline a DSP chain; accept clearing one.

        A `pygame.mixer` channel's only processing is its left/right gain
        pair, so there is nowhere to put a filter. The chain is not stored
        either: holding one this backend will never apply would make
        `get_bus_effects` report an effect that is not being heard.
        """
        if effects:
            require_capability(self, AudioCapability.BUS_EFFECTS)

    def get_bus_effects(self, bus: AudioBusType) -> tuple[AudioEffect, ...]:
        """Return an empty chain; this backend cannot hold one."""
        return ()

    # ========== Listener Management ==========

    def set_listener_position(self, position: Vector2) -> None:
        """Set the listener position for spatial audio."""
        self._listener_position = position

    def get_listener_position(self) -> Vector2:
        """Get the current listener position."""
        return self._listener_position

    # ========== Spatial Config ==========

    def set_spatial_config(self, config: SpatialAudioConfig) -> None:
        """Set spatial audio configuration."""
        self._spatial_config = config

    def get_spatial_config(self) -> SpatialAudioConfig:
        """Get current spatial audio configuration."""
        return self._spatial_config

    # ========== Channel Cleanup ==========

    def cleanup_finished_channels(self) -> None:
        """Remove tracking for sounds that have finished playing."""
        for handle in list(self._playing_sounds):
            self.is_sound_active(handle)  # reaps as a side effect

    def shutdown(self) -> None:
        """Stop all audio and release the mixer device. Idempotent."""
        if self._shut_down:
            return
        self._shut_down = True
        try:
            pygame.mixer.stop()
            pygame.mixer.music.stop()
            pygame.mixer.quit()
        except pygame.error:
            logger.debug("pygame.mixer already torn down", exc_info=True)
        self._playing_sounds.clear()
        self._mixes.clear()

    def update(self) -> None:
        """Do nothing: this mixer needs no attention between plays."""

    def get_active_sound_count(self) -> int:
        """Get number of currently playing sounds."""
        self.cleanup_finished_channels()
        return len(self._playing_sounds)
