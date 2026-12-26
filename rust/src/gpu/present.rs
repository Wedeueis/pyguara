//! Drawing to a window: its surface, its swapchain, and the copy of a frame
//! onto it.

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;

use super::{NativeGpu, runtime_error};
use super::shaders::PRESENT_SHADER;

/// A window's display connection, in the form wgpu wants at start-up.
#[derive(Debug)]
pub(super) struct Display(pub wgpu::rwh::RawDisplayHandle);

// SAFETY: the handle is a pointer the windowing system owns for the life of
// the window. It is only ever read, and only from the thread that drew.
unsafe impl Send for Display {}

// SAFETY: as `Send`: shared references only read the handle.
unsafe impl Sync for Display {}

impl wgpu::rwh::HasDisplayHandle for Display {
    fn display_handle(&self) -> Result<wgpu::rwh::DisplayHandle<'_>, wgpu::rwh::HandleError> {
        // SAFETY: the caller of `for_window` keeps the window open for as
        // long as this renderer lives.
        Ok(unsafe { wgpu::rwh::DisplayHandle::borrow_raw(self.0) })
    }
}

/// What `for_window` is told about a window: its kind, its native
/// identifiers, and whether to wait for the display's refresh.
pub(super) type WindowSpec = (String, usize, usize, bool);

/// Turn a window's native identifiers into raw handles.
///
/// `window` and `display` are what the windowing library reports: an HWND
/// on Windows, an X11 window id and its display pointer, or a Wayland
/// surface pointer and its display pointer.
pub(super) fn raw_handles(
    kind: &str,
    window: usize,
    display: usize,
) -> PyResult<(wgpu::rwh::RawDisplayHandle, wgpu::rwh::RawWindowHandle)> {
    use std::ptr::NonNull;
    use wgpu::rwh;

    let pointer = |value: usize, what: &str| {
        NonNull::new(value as *mut std::ffi::c_void)
            .ok_or_else(|| PyValueError::new_err(format!("the {what} handle is null")))
    };
    match kind {
        "win32" => {
            let handle = std::num::NonZeroIsize::new(window as isize)
                .ok_or_else(|| PyValueError::new_err("the window handle is null"))?;
            Ok((
                rwh::RawDisplayHandle::Windows(rwh::WindowsDisplayHandle::new()),
                rwh::RawWindowHandle::Win32(rwh::Win32WindowHandle::new(handle)),
            ))
        }
        "x11" => Ok((
            rwh::RawDisplayHandle::Xlib(rwh::XlibDisplayHandle::new(
                Some(pointer(display, "display")?),
                0,
            )),
            rwh::RawWindowHandle::Xlib(rwh::XlibWindowHandle::new(window as std::ffi::c_ulong)),
        )),
        "wayland" => Ok((
            rwh::RawDisplayHandle::Wayland(rwh::WaylandDisplayHandle::new(pointer(
                display, "display",
            )?)),
            rwh::RawWindowHandle::Wayland(rwh::WaylandWindowHandle::new(pointer(
                window, "surface",
            )?)),
        )),
        "appkit" => Ok((
            rwh::RawDisplayHandle::AppKit(rwh::AppKitDisplayHandle::new()),
            rwh::RawWindowHandle::AppKit(rwh::AppKitWindowHandle::new(pointer(window, "view")?)),
        )),
        other => Err(PyValueError::new_err(format!(
            "no window surface for {other:?}; expected win32, x11, wayland or appkit"
        ))),
    }
}

/// The window's swapchain and what copies a frame onto it.
pub(super) struct Presenter {
    pub surface: wgpu::Surface<'static>,
    pub config: wgpu::SurfaceConfiguration,
    pub pipeline: wgpu::RenderPipeline,
    pub group: wgpu::BindGroup,
    /// Whether a swapchain that no longer quite fits was made again already.
    /// Some platforms call every one of them suboptimal.
    pub refitted: bool,
}

fn present_mode(vsync: bool) -> wgpu::PresentMode {
    if vsync {
        wgpu::PresentMode::AutoVsync
    } else {
        wgpu::PresentMode::AutoNoVsync
    }
}

impl NativeGpu {
    pub(super) fn make_presenter(
        &self,
        surface: wgpu::Surface<'static>,
        adapter: &wgpu::Adapter,
        vsync: bool,
    ) -> PyResult<Presenter> {
        let capabilities = surface.get_capabilities(adapter);
        let mut config = surface
            .get_default_config(adapter, self.main().width, self.main().height)
            .ok_or_else(|| PyRuntimeError::new_err("the adapter cannot draw to this window"))?;
        // The frame's bytes are already display-encoded, as the pygame
        // renderer's are. An sRGB swapchain would encode them a second
        // time and wash the picture out, so prefer a plain one.
        if let Some(plain) = capabilities.formats.iter().find(|format| !format.is_srgb()) {
            config.format = *plain;
        }
        config.present_mode = present_mode(vsync);
        surface.configure(&self.device, &config);

        let shader = self.device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("pyguara present"),
            source: wgpu::ShaderSource::Wgsl(PRESENT_SHADER.into()),
        });
        let layout = self.device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("pyguara present"),
            bind_group_layouts: &[Some(&self.image_layout)],
            ..Default::default()
        });
        let pipeline = self.device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("pyguara present"),
            layout: Some(&layout),
            vertex: wgpu::VertexState {
                module: &shader,
                entry_point: Some("vertex"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                buffers: &[],
            },
            fragment: Some(wgpu::FragmentState {
                module: &shader,
                entry_point: Some("fragment"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format: config.format,
                    blend: None,
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: None,
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });
        let group = self.frame_group();
        Ok(Presenter {
            surface,
            config,
            pipeline,
            group,
            refitted: false,
        })
    }

    /// A bind group over the offscreen target, for the copy to the window.
    pub(super) fn frame_group(&self) -> wgpu::BindGroup {
        self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("pyguara frame"),
            layout: &self.image_layout,
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: wgpu::BindingResource::TextureView(&self.main().view),
                },
                wgpu::BindGroupEntry {
                    binding: 1,
                    resource: wgpu::BindingResource::Sampler(&self.sampler),
                },
            ],
        })
    }
}

#[pymethods]
impl NativeGpu {
    /// Whether frames can be presented to a window.
    #[getter]
    fn has_surface(&self) -> bool {
        self.presenter.is_some()
    }

    /// Let go of the window, before it closes; drawing carries on offscreen.
    ///
    /// `for_window` requires the window to outlive the surface, but the
    /// renderers hold this object, so it outlives the window unless the
    /// surface is dropped first. Waits for the GPU to finish what it was
    /// given, so nothing in flight still targets the surface. Idempotent.
    ///
    /// The wait happens offscreen too. A software driver renders on its
    /// own threads, and a process that exits while one is still running a
    /// submitted frame crashes in the driver.
    fn detach_window(&mut self) -> PyResult<()> {
        self.device
            .poll(wgpu::PollType::wait_indefinitely())
            .map_err(|error| runtime_error("waiting for the GPU before closing the window failed", error))?;
        self.presenter = None;
        Ok(())
    }

    /// Whether the GPU has finished everything submitted to it.
    ///
    /// A diagnostic: false while a submitted frame is still being rendered.
    #[getter]
    fn idle(&self) -> bool {
        self.device
            .poll(wgpu::PollType::Poll)
            .is_ok_and(|status| status.is_queue_empty())
    }

    /// How many frames have reached the window.
    #[getter]
    fn presented(&self) -> u64 {
        self.presented
    }

    /// Copy the last rendered frame to the window and show it.
    ///
    /// Returns False when there was nothing to show it on this time -- no
    /// window, a minimised one, or a swapchain that had to be rebuilt --
    /// which is a frame skipped, not an error.
    ///
    /// Raises:
    ///     RuntimeError: If the GPU reported an error, or was lost.
    fn present(&mut self) -> PyResult<bool> {
        self.faults.check()?;
        let Some(presenter) = &mut self.presenter else {
            return Ok(false);
        };
        let (frame, refit) = match presenter.surface.get_current_texture() {
            wgpu::CurrentSurfaceTexture::Success(frame) => (frame, false),
            wgpu::CurrentSurfaceTexture::Suboptimal(frame) => (frame, !presenter.refitted),
            wgpu::CurrentSurfaceTexture::Outdated | wgpu::CurrentSurfaceTexture::Lost => {
                presenter.surface.configure(&self.device, &presenter.config);
                self.faults.check()?;
                return Ok(false);
            }
            _ => {
                self.faults.check()?;
                return Ok(false);
            }
        };
        let view = frame.texture.create_view(&wgpu::TextureViewDescriptor::default());
        let mut encoder = self
            .device
            .create_command_encoder(&wgpu::CommandEncoderDescriptor { label: Some("pyguara present") });
        {
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("pyguara present"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(wgpu::Color::BLACK),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                ..Default::default()
            });
            pass.set_pipeline(&presenter.pipeline);
            pass.set_bind_group(0, &presenter.group, &[]);
            pass.draw(0..3, 0..1);
        }
        self.queue.submit([encoder.finish()]);
        self.queue.present(frame);
        if refit {
            // After the frame is gone: it belongs to the old swapchain.
            presenter.surface.configure(&self.device, &presenter.config);
            presenter.refitted = true;
        }
        self.presented += 1;
        self.faults.check()?;
        Ok(true)
    }

    /// Wait for the display's refresh when presenting, or do not.
    ///
    /// Does nothing without a window.
    fn set_vsync(&mut self, vsync: bool) {
        if let Some(presenter) = &mut self.presenter {
            presenter.config.present_mode = present_mode(vsync);
            presenter.surface.configure(&self.device, &presenter.config);
        }
    }
}
