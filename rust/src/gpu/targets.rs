//! Targets: textures a frame is drawn into, and read back or sampled from.

use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use super::{HDR_FORMAT, MAIN, NativeGpu, TARGET_FORMAT, runtime_error};
use super::frame::Step;

/// A texture the frame can be drawn into and then sampled from.
pub(super) struct Target {
    pub texture: wgpu::Texture,
    pub view: wgpu::TextureView,
    pub width: u32,
    pub height: u32,
    pub format: wgpu::TextureFormat,
}

/// The part of a rectangle that is on a target of this size, if any is.
pub(super) fn on_target(x: i64, y: i64, width: i64, height: i64, target: (u32, u32)) -> Option<[u32; 4]> {
    let left = x.clamp(0, i64::from(target.0));
    let top = y.clamp(0, i64::from(target.1));
    let right = x.saturating_add(width).clamp(left, i64::from(target.0));
    let bottom = y.saturating_add(height).clamp(top, i64::from(target.1));
    (right > left && bottom > top)
        .then_some([left as u32, top as u32, (right - left) as u32, (bottom - top) as u32])
}

/// A scissor taken on a target that may have been resized since.
pub(super) fn still_on([x, y, width, height]: [u32; 4], target: &Target) -> Option<[u32; 4]> {
    let size = (target.width, target.height);
    on_target(x.into(), y.into(), width.into(), height.into(), size)
}

pub(super) fn make_target(device: &wgpu::Device, width: u32, height: u32, format: wgpu::TextureFormat) -> Target {
    let texture = device.create_texture(&wgpu::TextureDescriptor {
        label: Some("pyguara target"),
        size: wgpu::Extent3d {
            width,
            height,
            depth_or_array_layers: 1,
        },
        mip_level_count: 1,
        sample_count: 1,
        dimension: wgpu::TextureDimension::D2,
        format,
        usage: wgpu::TextureUsages::RENDER_ATTACHMENT
            | wgpu::TextureUsages::COPY_SRC
            | wgpu::TextureUsages::TEXTURE_BINDING,
        view_formats: &[],
    });
    let view = texture.create_view(&wgpu::TextureViewDescriptor::default());
    Target {
        texture,
        view,
        width,
        height,
        format,
    }
}

pub(super) fn color(red: f64, green: f64, blue: f64, alpha: f64) -> wgpu::Color {
    wgpu::Color {
        r: red,
        g: green,
        b: blue,
        a: alpha,
    }
}

impl NativeGpu {
    pub(super) fn main(&self) -> &Target {
        &self.targets[&MAIN]
    }

    pub(super) fn target_size(&self, id: u32) -> (u32, u32) {
        self.targets.get(&id).map_or((0, 0), |target| (target.width, target.height))
    }
}

#[pymethods]
impl NativeGpu {
    /// Replace the target with one of a new size. Drops the frame in progress.
    fn resize(&mut self, width: u32, height: u32) -> PyResult<()> {
        Self::check_size(width, height)?;
        if let Some(old) = self.targets.insert(MAIN, make_target(&self.device, width, height, TARGET_FORMAT)) {
            self.arena.forget(&old.view);
        }
        if self.presenter.is_some() {
            let group = self.frame_group();
            if let Some(presenter) = &mut self.presenter {
                presenter.group = group;
                presenter.config.width = width;
                presenter.config.height = height;
                presenter.refitted = false;
                presenter.surface.configure(&self.device, &presenter.config);
            }
        }
        self.start_frame();
        self.faults.check()
    }

    /// Clear a target, whatever the scissor, to a colour given in 0-1
    /// floats: the current one, or `target`, which does not become current.
    ///
    /// What was pushed into this target since the last step that did
    /// something else is dropped, since it would all be painted over.
    /// The main target keeps the colour: it is cleared to it at the start
    /// of every frame, until told otherwise, as it always was.
    #[pyo3(signature = (red, green, blue, alpha, target = None))]
    pub(super) fn clear_target(&mut self, red: f64, green: f64, blue: f64, alpha: f64, target: Option<u32>) -> PyResult<()> {
        let cleared = target.unwrap_or(self.current);
        if !self.targets.contains_key(&cleared) {
            return Err(PyKeyError::new_err(format!("no target {cleared}")));
        }
        let fill = color(red, green, blue, alpha);
        if cleared == MAIN {
            self.main_clear = fill;
        }
        if let Some(Step::Draw { target, clear, runs, first }) = self.steps.last_mut()
            && *target == cleared
        {
            self.instances.truncate(*first);
            runs.clear();
            *clear = Some(fill);
            return Ok(());
        }
        self.steps.push(Step::Draw {
            target: cleared,
            clear: Some(fill),
            runs: Vec::new(),
            first: self.instances.len(),
        });
        Ok(())
    }

    /// Make an offscreen target and return its id.
    ///
    /// `hdr` makes it 16-bit float, so values above 1.0 survive -- the
    /// render graph's chain is declared that way. Otherwise 8-bit, like
    /// the main target.
    #[pyo3(signature = (width, height, hdr = false))]
    fn create_target(&mut self, width: u32, height: u32, hdr: bool) -> PyResult<u32> {
        Self::check_size(width, height)?;
        let format = if hdr { HDR_FORMAT } else { TARGET_FORMAT };
        let id = self.next_target;
        self.next_target += 1;
        self.targets.insert(id, make_target(&self.device, width, height, format));
        self.faults.check()?;
        Ok(id)
    }

    /// Give an offscreen target a new size. Its contents are lost.
    fn resize_target(&mut self, id: u32, width: u32, height: u32) -> PyResult<()> {
        Self::check_size(width, height)?;
        if id == MAIN {
            return Err(PyValueError::new_err("resize the main target with resize()"));
        }
        let Some(format) = self.targets.get(&id).map(|target| target.format) else {
            return Err(PyKeyError::new_err(format!("no target {id}")));
        };
        if let Some(old) = self.targets.insert(id, make_target(&self.device, width, height, format)) {
            self.arena.forget(&old.view);
        }
        self.faults.check()
    }

    /// Free an offscreen target. Unknown ids, and the main one, are ignored.
    ///
    /// A step already queued into it, or reading it, is skipped.
    fn destroy_target(&mut self, id: u32) {
        if id != MAIN
            && let Some(old) = self.targets.remove(&id)
        {
            self.arena.forget(&old.view);
        }
        if self.current == id {
            self.current = MAIN;
            self.scissor = None;
        }
    }

    /// Send what is pushed from now on to a target; 0 is the main one.
    ///
    /// The scissor is dropped: it was a rectangle on the other target.
    fn set_target(&mut self, id: u32) -> PyResult<()> {
        if !self.targets.contains_key(&id) {
            return Err(PyKeyError::new_err(format!("no target {id}")));
        }
        self.current = id;
        self.scissor = None;
        Ok(())
    }

    /// Which target pushes go to.
    #[getter]
    fn current_target(&self) -> u32 {
        self.current
    }

    /// The size of the target pushes go to, in pixels.
    #[getter]
    fn current_size(&self) -> (u32, u32) {
        self.target_size(self.current)
    }

    /// How many targets exist, the main one included.
    #[getter]
    fn target_count(&self) -> usize {
        self.targets.len()
    }

    /// Copy a target out as tightly packed rows: the main one by default.
    ///
    /// Four bytes a pixel, RGBA, for an 8-bit target; eight for an HDR
    /// one, RGBA as little-endian 16-bit floats.
    #[pyo3(signature = (target = MAIN))]
    fn read_pixels<'py>(&self, python: Python<'py>, target: u32) -> PyResult<Bound<'py, PyBytes>> {
        let Some(found) = self.targets.get(&target) else {
            return Err(PyKeyError::new_err(format!("no target {target}")));
        };
        let (width, height) = (found.width, found.height);
        let texel = if found.format == HDR_FORMAT { 8 } else { 4 };
        // A copy's rows must be padded to a multiple of 256 bytes.
        let row = width as usize * texel;
        let padded = row.div_ceil(256) * 256;
        let buffer = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("pyguara readback"),
            size: (padded * height as usize) as u64,
            usage: wgpu::BufferUsages::COPY_DST | wgpu::BufferUsages::MAP_READ,
            mapped_at_creation: false,
        });
        let mut encoder = self
            .device
            .create_command_encoder(&wgpu::CommandEncoderDescriptor { label: Some("pyguara readback") });
        encoder.copy_texture_to_buffer(
            wgpu::TexelCopyTextureInfo {
                texture: &found.texture,
                mip_level: 0,
                origin: wgpu::Origin3d::ZERO,
                aspect: wgpu::TextureAspect::All,
            },
            wgpu::TexelCopyBufferInfo {
                buffer: &buffer,
                layout: wgpu::TexelCopyBufferLayout {
                    offset: 0,
                    bytes_per_row: Some(padded as u32),
                    rows_per_image: Some(height),
                },
            },
            wgpu::Extent3d {
                width,
                height,
                depth_or_array_layers: 1,
            },
        );
        self.queue.submit([encoder.finish()]);
        let slice = buffer.slice(..);
        slice.map_async(wgpu::MapMode::Read, |_| {});
        self.device
            .poll(wgpu::PollType::wait_indefinitely())
            .map_err(|error| runtime_error("waiting for the frame to be copied out failed", error))?;
        self.faults.check()?;
        let mapped = slice
            .get_mapped_range()
            .map_err(|error| runtime_error("the copied frame could not be read", error))?;
        let height = height as usize;
        PyBytes::new_with(python, row * height, |out| {
            for line in 0..height {
                out[line * row..(line + 1) * row]
                    .copy_from_slice(&mapped[line * padded..line * padded + row]);
            }
            Ok(())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_rectangle_is_cut_to_its_target() {
        assert_eq!(on_target(-5, 10, 20, 20, (100, 100)), Some([0, 10, 15, 20]));
        assert_eq!(on_target(90, 90, 50, 50, (100, 100)), Some([90, 90, 10, 10]));
        assert_eq!(on_target(0, 0, i64::MAX, i64::MAX, (100, 50)), Some([0, 0, 100, 50]));
    }

    #[test]
    fn what_is_off_the_target_or_has_no_size_is_nothing() {
        for (x, y, width, height) in [(100, 0, 5, 5), (-9, 0, 9, 5), (5, 5, 0, 5), (5, 5, 5, -5)] {
            assert_eq!(on_target(x, y, width, height, (100, 100)), None);
        }
        assert_eq!(on_target(i64::MAX, i64::MIN, i64::MAX, i64::MIN, (100, 100)), None);
    }
}
