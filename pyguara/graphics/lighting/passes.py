"""Give a render graph the passes that light a scene."""

from __future__ import annotations

from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.pipeline.passes.composite_pass import CompositePass
from pyguara.graphics.pipeline.passes.final_pass import FinalPass
from pyguara.graphics.pipeline.passes.light_pass import LightPass


def ensure_light_passes(graph: object) -> LightPass | None:
    """Return the graph's light pass, adding what lighting needs if it is missing.

    A graph the game built with a `CompositePass` of its own keeps it. On
    the default one, the lit picture takes the world's place in whatever
    reads it, the final blit or a post-processing chain.

    Args:
        graph: The application's render graph.

    Returns:
        The pass, or None on the software renderer, which draws every scene
        fully lit.
    """
    if not isinstance(graph, RenderGraph):
        return None
    found = graph.get_pass("light")
    if isinstance(found, LightPass):
        return found
    light = LightPass()
    if graph.get_pass("composite") is None:
        composite = CompositePass()
        graph.insert_pass(0, composite)
        for render_pass in graph.passes:
            if isinstance(render_pass, FinalPass) and (
                render_pass.input_fbo_name == "world"
            ):
                render_pass.input_fbo_name = "composite"
    graph.insert_pass(0, light)
    return light
