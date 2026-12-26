"""The insets that divide an image into nine parts."""

from dataclasses import dataclass


@dataclass
class NinePatchMetrics:
    """Defines the 9-patch division metrics.

    Attributes:
        left: Left edge width in pixels
        right: Right edge width in pixels
        top: Top edge height in pixels
        bottom: Bottom edge height in pixels
    """

    left: int
    right: int
    top: int
    bottom: int

    def __post_init__(self) -> None:
        """Reject negative edges.

        A negative edge produces negative-width source and destination rects,
        which reach the renderer as geometry rather than as an error.

        Raises:
            ValueError: If any edge is negative.
        """
        negative = {
            name: value
            for name, value in (
                ("left", self.left),
                ("right", self.right),
                ("top", self.top),
                ("bottom", self.bottom),
            )
            if value < 0
        }
        if negative:
            raise ValueError(f"Nine-patch edges cannot be negative: {negative}.")

    @classmethod
    def uniform(cls, size: int) -> "NinePatchMetrics":
        """Create uniform metrics (all edges same size).

        Args:
            size: Size in pixels for all edges

        Returns:
            NinePatchMetrics with all edges set to size
        """
        return cls(left=size, right=size, top=size, bottom=size)

    @classmethod
    def symmetric(cls, horizontal: int, vertical: int) -> "NinePatchMetrics":
        """Create symmetric metrics (left/right same, top/bottom same).

        Args:
            horizontal: Size for left and right edges
            vertical: Size for top and bottom edges

        Returns:
            NinePatchMetrics with symmetric edges
        """
        return cls(left=horizontal, right=horizontal, top=vertical, bottom=vertical)
