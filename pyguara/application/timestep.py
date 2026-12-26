"""The accumulator that turns frames of any length into updates of one."""

from collections.abc import Callable


class FixedTimestep:
    """Runs as many fixed updates as the time that has passed buys.

    Attributes:
        dt: Seconds each update simulates. 0 until the application begins,
            and then no update runs.
        accumulator: Simulated seconds no update has covered yet.
        max_steps: How many updates one frame may run.
        tick: How many updates have run.
        dropped: How many were skipped because a frame owed more than
            `max_steps`.
    """

    def __init__(self) -> None:
        """Create a timestep that runs nothing until `dt` is set."""
        self.dt = 0.0
        self.accumulator = 0.0
        self.max_steps = 0
        self.tick = 0
        self.dropped = 0

    @property
    def alpha(self) -> float:
        """How far the present is between the last two updates, 0 to 1."""
        return self.accumulator / self.dt if self.dt > 0 else 0.0

    def run(self, update: Callable[[float], None]) -> None:
        """Call `update` with `dt` for each whole step in the accumulator.

        Updates that cost more than they simulate would owe the next frame
        even more, so past `max_steps` the rest is dropped: the game slows
        down instead of stopping.

        Args:
            update: One fixed update.
        """
        steps = 0
        while self.dt > 0 and self.accumulator >= self.dt:
            if steps == self.max_steps:
                owed = int(self.accumulator / self.dt)
                self.dropped += owed
                self.accumulator = max(0.0, self.accumulator - owed * self.dt)
                break
            update(self.dt)
            self.accumulator -= self.dt
            self.tick += 1
            steps += 1
