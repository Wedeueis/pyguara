"""`Scene.use_lighting()`: one call lights a scene, on whatever graph there is."""

from __future__ import annotations

import numpy as np
import pytest

from pyguara.application.bootstrap import create_headless_application
from pyguara.common.components import Transform
from pyguara.common.types import Color, Vector2
from pyguara.graphics.backends.pygame.stubs import PygameRenderGraph
from pyguara.graphics.backends.wgpu import WgpuRenderer
from pyguara.graphics.components.sprite import Sprite
from pyguara.graphics.lighting.components import AmbientLight, LightSource
from pyguara.graphics.pipeline.device import WgpuDevice
from pyguara.graphics.pipeline.graph import RenderGraph
from pyguara.graphics.pipeline.passes.final_pass import FinalPass
from pyguara.graphics.pipeline.render_system import RenderSystem
from pyguara.scene.base import Scene
from pyguara.scene.manager import SceneManager
from tests.integration.test_default_path import HEIGHT, WIDTH, ImageTexture, _image

DARK = AmbientLight(color=Color(255, 255, 255), intensity=0.1)


class _Lit:
    """Two scenes on an application with the default render graph."""

    def __init__(self, make_frame) -> None:  # type: ignore[no-untyped-def]
        self.app = create_headless_application()
        self.frame = make_frame(WIDTH, HEIGHT)
        self.graph = RenderGraph(WgpuDevice(self.frame), WIDTH, HEIGHT)
        self.graph.add_pass(FinalPass())
        self.app.container.register_instance(RenderGraph, self.graph)
        self.renderer = WgpuRenderer(self.frame)
        self.manager = self.app.container.get(SceneManager)
        self.scenes = {name: self._scene(name) for name in ("cave", "menu")}

    def _scene(self, name: str) -> Scene:
        scene = Scene(name)
        self.manager.register(scene)
        return scene

    def enter(self, name: str) -> Scene:
        self.manager.switch_to(name)
        scene = self.scenes[name]
        scene.render_system = RenderSystem(self.renderer)
        assert scene.camera is not None
        scene.camera.set_viewport_size(WIDTH, HEIGHT)
        scene.camera.position = Vector2(WIDTH / 2, HEIGHT / 2)
        wall = scene.entity_manager.create_entity()
        wall.add_component(Transform(position=Vector2(WIDTH / 2, HEIGHT / 2)))
        pixels = _image(WIDTH, HEIGHT, half=False)
        wall.add_component(Sprite(texture=ImageTexture("w", pixels, WIDTH, HEIGHT)))
        return scene

    def shoot(self, scene: Scene) -> np.ndarray:
        world = self.graph.fbo_manager.get_or_create("world")
        world.bind()
        world.clear(Color(0, 0, 0))
        scene.render(self.renderer, None)  # type: ignore[arg-type]
        self.graph.execute()
        self.frame.gpu.end_frame()
        self.frame.after_frame()
        data = bytes(self.frame.gpu.read_pixels())
        return np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 4)[..., :3].max(2)


@pytest.fixture
def lit(wgpu_frame):  # type: ignore[no-untyped-def]
    setup = _Lit(wgpu_frame)
    yield setup
    setup.app.shutdown()


def _torch(scene: Scene, x: float, y: float) -> None:
    torch = scene.entity_manager.create_entity("torch")
    torch.add_component(Transform(position=Vector2(x, y)))
    torch.add_component(LightSource(radius=30, intensity=1.0))


def test_a_torch_lights_what_is_near_it(lit: _Lit) -> None:
    scene = lit.enter("cave")
    before = lit.shoot(scene)
    _torch(scene, 40, 60)
    scene.use_lighting(DARK)
    after = lit.shoot(scene)

    assert (before == 255).all()
    assert after[60, 40] > 200
    assert after[60, 140] == pytest.approx(26, abs=2)


def test_a_scene_without_lighting_stays_bright_beside_a_lit_one(lit: _Lit) -> None:
    lit.enter("cave").use_lighting(DARK)
    lit.shoot(lit.scenes["cave"])
    menu = lit.enter("menu")

    assert (lit.shoot(menu) == 255).all()


def test_a_lit_scene_entered_again_is_lit_by_its_new_lights(lit: _Lit) -> None:
    cave = lit.enter("cave")
    _torch(cave, 40, 60)
    cave.use_lighting(DARK)
    lit.shoot(cave)
    lit.enter("menu")
    cave.entity_manager.clear()
    cave = lit.enter("cave")
    _torch(cave, 120, 60)
    cave.use_lighting(DARK)
    shot = lit.shoot(cave)

    assert shot[60, 120] > 200
    assert shot[60, 40] < 40
    assert [p.name for p in lit.graph.passes] == ["light", "composite", "final"]


def test_the_light_follows_a_body_within_the_tick(lit: _Lit) -> None:
    """Lights run after physics, so they are where the step left the body."""
    from pyguara.physics.components import Collider, RigidBody

    scene = lit.enter("cave")
    scene.use_physics(Vector2(0, 3600))
    lighting = scene.use_lighting(DARK)
    _torch(scene, 40, 20)
    torch = scene.entity_manager.get_entity("torch")
    assert torch is not None
    torch.add_component(RigidBody())
    torch.add_component(Collider(dimensions=[4, 4]))
    for _ in range(3):
        scene.system_manager.update(1 / 60)

    where = torch.get_component(Transform).position
    assert where.y > 22
    (light,) = lighting.collect_lights_screen_space(1.0, Vector2(0, 0))
    assert (light.position.x, light.position.y) == pytest.approx((where.x, where.y))


def test_the_software_renderer_draws_a_lit_scene_plainly() -> None:
    app = create_headless_application()
    app.container.register_instance(RenderGraph, PygameRenderGraph(8, 8))  # type: ignore[arg-type]
    scene = Scene("cave")
    app.container.get(SceneManager).register(scene)
    scene.use_lighting(DARK)
    assert scene.camera is not None

    scene.light(scene.camera)
    app.shutdown()
