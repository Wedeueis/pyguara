//! The renderer's native core: one instanced pipeline on wgpu.
//!
//! Everything the engine draws in 2D -- a filled rectangle, a circle, a
//! line, a sprite, a run of text -- is a quad. So there is one pipeline and
//! one instance layout, and a primitive is a row in an array: where the
//! quad is, how big, how turned, which part of which texture, what colour,
//! and whether the fragment shader should cut a circle out of it. A frame
//! is that array uploaded once and drawn in runs that share a texture and
//! a scissor rectangle.
//!
//! **Order is the caller's.** Runs are drawn in the order primitives were
//! pushed, and a run breaks only when the texture, the scissor, the blending
//! or the material changes. A shape samples no texture, so it breaks none.
//! There is no depth buffer to make order not matter.
//!
//! **Python pushes one primitive per call**, with scalar arguments, except
//! where the lists already exist: a sprite batch, a table's rows, a pool.
//!
//! **The frame is drawn offscreen** and copied to the window, if there is one.
//! `read_pixels` copies it out, so a frame can be checked with no window.
//!
//! `NativeGpu` is declared here, with what opens the device. Its methods are
//! with what they concern:
//!
//! - `frame`: the steps of a frame, and handing them to the GPU
//! - `primitives`: shapes, sprites and text
//! - `materials`, `effects`, `mesh`: what brings its own shader
//! - `targets`, `textures`, `atlas`: what is drawn into, and sampled
//! - `present`: the window
//! - `pipelines`, `shaders`, `arena`: what those are made of

use std::collections::HashMap;
use std::sync::{Arc, Mutex, MutexGuard};
use std::sync::atomic::{AtomicUsize, Ordering};

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;

mod arena;
mod atlas;
mod effects;
mod frame;
mod materials;
mod mesh;
mod pipelines;
mod present;
mod primitives;
mod shaders;
mod targets;
mod textures;

use arena::{Arena, Growing};
use atlas::Atlas;
use effects::Effect;
use frame::{Blend, Step};
use materials::{Material, MaterialUse};
use pipelines::{QuadPipelines, make_quad_pipelines};
use present::{Display, Presenter, WindowSpec, raw_handles};
use primitives::Instance;
use shaders::{QUAD_FRAGMENT, QUAD_IMAGE, QUAD_VERTEX};
use targets::{Target, make_target};
use textures::Image;

/// A white pixel: the texture of a run that samples none.
const WHITE: u32 = 0;
const TARGET_FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba8Unorm;

/// A target that holds values above 1.0, for the render graph's chain.
const HDR_FORMAT: wgpu::TextureFormat = wgpu::TextureFormat::Rgba16Float;

/// The target the frame is presented from, and drawn to by default.
const MAIN: u32 = 0;

/// What went wrong on the GPU since somebody last asked.
///
/// wgpu reports most errors to a callback, not to the call that caused them,
/// and panics when there is none.
#[derive(Default)]
struct Faults {
    /// The first error, and how many followed it.
    seen: Mutex<Option<(String, usize)>>,
    lost: Mutex<Option<String>>,
}

impl Faults {
    fn lock<T>(slot: &Mutex<T>) -> MutexGuard<'_, T> {
        slot.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn note(&self, error: String) {
        match &mut *Self::lock(&self.seen) {
            Some((_, more)) => *more += 1,
            seen => *seen = Some((error, 0)),
        }
    }

    /// Raise what was noted, once; a lost device is raised every time.
    fn check(&self) -> PyResult<()> {
        let seen = Self::lock(&self.seen).take();
        if let Some(reason) = &*Self::lock(&self.lost) {
            return Err(PyRuntimeError::new_err(format!("the graphics device was lost: {reason}")));
        }
        match seen {
            None => Ok(()),
            Some((error, 0)) => Err(PyRuntimeError::new_err(format!("the GPU reported an error: {error}"))),
            Some((error, more)) => Err(PyRuntimeError::new_err(format!(
                "the GPU reported {} errors, the first of them: {error}",
                more + 1
            ))),
        }
    }
}

fn runtime_error(context: &str, error: impl std::fmt::Display) -> PyErr {
    PyRuntimeError::new_err(format!("{context}: {error}"))
}

/// How many `NativeGpu` devices are alive in this process.
///
/// Each one owns its own wgpu instance, adapter and device. Drivers cap how
/// many of those can coexist, and some segfault past the cap rather than
/// refusing: Mesa's GL-on-D3D12 under WSLg does at the tenth. A game holds
/// one; a process that creates applications without shutting them down
/// (a test suite) can reach the cap before the garbage collector frees them.
static LIVE_DEVICES: AtomicUsize = AtomicUsize::new(0);

/// A wgpu device, one offscreen target and the frame being built for it.
// `unsendable`: wgpu's handles are not all `Sync` on every backend, and
// the engine only ever draws from the thread that made the window.
#[pyclass(unsendable)]
pub struct NativeGpu {
    device: wgpu::Device,
    queue: wgpu::Queue,
    faults: Arc<Faults>,
    adapter: String,
    /// The instanced quad pipeline.
    pipelines: QuadPipelines,
    image_layout: wgpu::BindGroupLayout,
    sampler: wgpu::Sampler,
    /// Bilinear, for a texture whose meta asks for `filter: linear`.
    smooth_sampler: wgpu::Sampler,
    /// Linear and wrapping, as ModernGL samples a framebuffer's texture:
    /// what a fullscreen pass reads its inputs through.
    input_sampler: wgpu::Sampler,
    /// The size of what a step draws into, in its vertex stage.
    globals_layout: wgpu::BindGroupLayout,
    /// The frame's uniforms and geometry.
    arena: Arena,
    /// Where drawn glyphs are.
    atlas: Atlas,
    /// Every target, the main one under `MAIN`.
    targets: HashMap<u32, Target>,
    next_target: u32,
    /// Where pushes go.
    current: u32,
    effects: HashMap<u32, Effect>,
    next_effect: u32,
    materials: HashMap<u32, Material>,
    next_material: u32,
    /// The mesh pipeline per target format, built the first time one is drawn.
    mesh_pipelines: HashMap<wgpu::TextureFormat, wgpu::RenderPipeline>,
    /// This frame's material uses. A run names one by index.
    material_uses: Vec<MaterialUse>,
    /// Whether circles, lines and rounded corners have smooth edges.
    smooth: bool,
    /// The material use pushes are made with, if any.
    current_material: Option<usize>,
    /// How pushes combine with the target.
    blend: Blend,
    instances: Vec<Instance>,
    instance_buffer: Growing,
    steps: Vec<Step>,
    scissor: Option<[u32; 4]>,
    /// What the main target is cleared to at the start of a frame.
    main_clear: wgpu::Color,
    images: HashMap<u32, Image>,
    next_image: u32,
    /// Frames rendered, for callers that want to know one happened.
    frames: u64,
    /// Set when drawing to a window rather than only offscreen.
    presenter: Option<Presenter>,
    /// Frames that reached the window.
    presented: u64,
}

impl NativeGpu {
    fn open(width: u32, height: u32, window: Option<WindowSpec>) -> PyResult<Self> {
        let handles = match &window {
            Some((kind, native, display, _)) => Some(raw_handles(kind, *native, *display)?),
            None => None,
        };
        let instance = wgpu::Instance::new(match handles {
            // The GL backend has to know the display before it can make
            // a context that is able to draw to one of its windows.
            Some((display, _)) => {
                wgpu::InstanceDescriptor::new_with_display_handle(Box::new(Display(display)))
            }
            None => wgpu::InstanceDescriptor::new_without_display_handle(),
        });
        let surface = match handles {
            Some((display, native)) => Some(
                // SAFETY: the handles name a live window, which the caller
                // keeps open for as long as this renderer lives.
                unsafe {
                    instance.create_surface_unsafe(wgpu::SurfaceTargetUnsafe::RawHandle {
                        raw_display_handle: Some(display),
                        raw_window_handle: native,
                    })
                }
                .map_err(|error| runtime_error("the window cannot be drawn to", error))?,
            ),
            None => None,
        };
        let adapter = pollster::block_on(instance.request_adapter(&wgpu::RequestAdapterOptions {
            power_preference: wgpu::PowerPreference::HighPerformance,
            compatible_surface: surface.as_ref(),
            ..Default::default()
        }))
        .map_err(|error| runtime_error("no graphics adapter is available", error))?;
        let info = adapter.get_info();
        let (device, queue) = pollster::block_on(adapter.request_device(&wgpu::DeviceDescriptor {
            label: Some("pyguara"),
            ..Default::default()
        }))
        .map_err(|error| runtime_error("the graphics device could not be opened", error))?;
        let faults = Arc::new(Faults::default());
        let noting = Arc::clone(&faults);
        device.on_uncaptured_error(Arc::new(move |error: wgpu::Error| noting.note(error.to_string())));
        let losing = Arc::clone(&faults);
        device.set_device_lost_callback(move |reason, message| {
            // Dropping the device ends it too, and that is no fault.
            if reason != wgpu::DeviceLostReason::Destroyed {
                *Faults::lock(&losing.lost) = Some(message);
            }
        });

        let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("pyguara quads"),
            source: wgpu::ShaderSource::Wgsl(format!("{QUAD_VERTEX}{QUAD_IMAGE}{QUAD_FRAGMENT}").into()),
        });
        let globals_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("pyguara globals"),
            entries: &[wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::VERTEX,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    // Its place in the frame's uniforms: targets differ in size.
                    has_dynamic_offset: true,
                    min_binding_size: None,
                },
                count: None,
            }],
        });
        let image_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("pyguara image"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Texture {
                        sample_type: wgpu::TextureSampleType::Float { filterable: true },
                        view_dimension: wgpu::TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::FRAGMENT,
                    ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                    count: None,
                },
            ],
        });
        let layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("pyguara quads"),
            bind_group_layouts: &[Some(&globals_layout), Some(&image_layout)],
            ..Default::default()
        });
        let pipelines =
            make_quad_pipelines(&device, &layout, &shader, &[Blend::Over, Blend::Add, Blend::Replace]);
        // Nearest, as pygame scales: a pixel-art sprite stays pixel art,
        // and text drawn at its own size samples texel for texel.
        let sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("pyguara nearest"),
            mag_filter: wgpu::FilterMode::Nearest,
            min_filter: wgpu::FilterMode::Nearest,
            ..Default::default()
        });
        // Bilinear, as the ModernGL backend samples a texture whose meta
        // says `linear`: "linear for HD", per `TextureMeta`.
        let smooth_sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("pyguara linear"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        // Linear, and clamped: an effect that offsets its UVs near an edge
        // reads the edge, not the far side of the screen.
        let input_sampler = device.create_sampler(&wgpu::SamplerDescriptor {
            label: Some("pyguara inputs"),
            mag_filter: wgpu::FilterMode::Linear,
            min_filter: wgpu::FilterMode::Linear,
            ..Default::default()
        });
        let arena = Arena::new(&device);
        let main = make_target(&device, width, height, TARGET_FORMAT);
        let instance_capacity = 4096;
        let instance_buffer = Growing::new(
            &device,
            "pyguara instances",
            wgpu::BufferUsages::VERTEX,
            instance_capacity * std::mem::size_of::<Instance>(),
        );

        let mut gpu = Self {
            device,
            queue,
            faults,
            adapter: format!("{:?}: {}", info.backend, info.name),
            pipelines,
            image_layout,
            sampler,
            smooth_sampler,
            input_sampler,
            globals_layout,
            arena,
            atlas: Atlas::default(),
            targets: HashMap::from([(MAIN, main)]),
            next_target: 1,
            current: MAIN,
            effects: HashMap::new(),
            next_effect: 1,
            materials: HashMap::new(),
            next_material: 1,
            mesh_pipelines: HashMap::new(),
            material_uses: Vec::new(),
            smooth: false,
            current_material: None,
            blend: Blend::Over,
            instances: Vec::with_capacity(instance_capacity),
            instance_buffer,
            steps: Vec::new(),
            scissor: None,
            main_clear: wgpu::Color::BLACK,
            images: HashMap::new(),
            next_image: 1,
            frames: 0,
            presenter: None,
            presented: 0,
        };
        // Counted from here: a failure below drops `gpu`, and `Drop` uncounts it.
        LIVE_DEVICES.fetch_add(1, Ordering::Relaxed);
        let white = gpu.upload_image(1, 1, &[255, 255, 255, 255], false)?;
        gpu.images.insert(WHITE, white);
        if let Some(surface) = surface {
            let vsync = window.is_some_and(|(_, _, _, vsync)| vsync);
            gpu.presenter = Some(gpu.make_presenter(surface, &adapter, vsync)?);
        }
        gpu.faults.check()?;
        Ok(gpu)
    }

    fn guarded(width: u32, height: u32, window: Option<WindowSpec>) -> PyResult<Self> {
        // wgpu's GL backend unwraps EGL errors while it opens a device. The
        // one seen in practice is `BadAccess`, raised when another OpenGL
        // context is already current in this process -- a ModernGL context
        // from earlier in a test run, never a game, which has one backend.
        // A panic would surface in Python as a `BaseException`; this makes
        // it the `RuntimeError` the caller is told to expect.
        match std::panic::catch_unwind(|| Self::open(width, height, window)) {
            Ok(opened) => opened,
            Err(panic) => {
                let reason = panic
                    .downcast_ref::<String>()
                    .cloned()
                    .or_else(|| panic.downcast_ref::<&str>().map(|text| (*text).to_owned()))
                    .unwrap_or_else(|| "unknown".to_owned());
                Err(PyRuntimeError::new_err(format!(
                    "the graphics device could not be opened: {reason}. If this \
                     process already holds an OpenGL context, wgpu's GL backend \
                     cannot open a second one"
                )))
            }
        }
    }

    fn check_size(width: u32, height: u32) -> PyResult<()> {
        if width == 0 || height == 0 || width > 16_384 || height > 16_384 {
            return Err(PyValueError::new_err(format!(
                "a render target must be between 1 and 16384 pixels a side, got {width}x{height}"
            )));
        }
        Ok(())
    }
}

#[pymethods]
impl NativeGpu {
    /// Open a device and an offscreen target of the given size.
    #[new]
    fn new(width: u32, height: u32) -> PyResult<Self> {
        Self::check_size(width, height)?;
        Self::guarded(width, height, None)
    }

    /// Open a device that draws to a window as well as offscreen.
    ///
    /// `kind` is `win32`, `x11` or `wayland`; `window` and `display` are
    /// the native identifiers the windowing library reports for it. The
    /// window must stay open for as long as the returned object lives.
    #[staticmethod]
    #[pyo3(signature = (kind, window, display, width, height, vsync = true))]
    fn for_window(
        kind: String,
        window: usize,
        display: usize,
        width: u32,
        height: u32,
        vsync: bool,
    ) -> PyResult<Self> {
        Self::check_size(width, height)?;
        Self::guarded(width, height, Some((kind, window, display, vsync)))
    }

    /// How many devices are alive in this process, this one included.
    ///
    /// A diagnostic: see `LIVE_DEVICES` for why the number matters.
    #[staticmethod]
    fn live_devices() -> usize {
        LIVE_DEVICES.load(Ordering::Relaxed)
    }

    /// Why the device was lost, or None while it is there.
    #[getter]
    fn lost(&self) -> Option<String> {
        Faults::lock(&self.faults.lost).clone()
    }

    /// Which backend and adapter the device is on, for the boot log.
    #[getter]
    fn adapter(&self) -> &str {
        &self.adapter
    }

    #[getter]
    fn width(&self) -> u32 {
        self.main().width
    }

    #[getter]
    fn height(&self) -> u32 {
        self.main().height
    }
}

impl Drop for NativeGpu {
    fn drop(&mut self) {
        LIVE_DEVICES.fetch_sub(1, Ordering::Relaxed);
    }
}
