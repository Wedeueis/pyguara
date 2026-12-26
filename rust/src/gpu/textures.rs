//! Images: what is uploaded from memory, and the pages glyphs are packed on.

use pyo3::exceptions::{PyKeyError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;

use crate::text::NativeFont;

use super::{NativeGpu, WHITE};
use super::atlas::{Atlas, Place};
use super::frame::Step;
use super::primitives::KIND_QUAD;

pub(super) struct Image {
    pub texture: wgpu::Texture,
    /// For a material that samples this image as its second texture.
    pub view: wgpu::TextureView,
    pub smooth: bool,
    pub bind_group: wgpu::BindGroup,
    pub width: u32,
    pub height: u32,
}

/// Refuse pixels that are not a whole RGBA image of this size.
fn check_pixels(width: u32, height: u32, pixels: &[u8]) -> PyResult<()> {
    let expected = width as usize * height as usize * 4;
    if pixels.len() != expected {
        return Err(PyValueError::new_err(format!(
            "a {width}x{height} RGBA image is {expected} bytes, got {}",
            pixels.len()
        )));
    }
    Ok(())
}

/// Write RGBA pixels into part of an image.
fn write_pixels(queue: &wgpu::Queue, image: &Image, at: (u32, u32), size: (u32, u32), pixels: &[u8]) {
    queue.write_texture(
        wgpu::TexelCopyTextureInfo {
            texture: &image.texture,
            mip_level: 0,
            origin: wgpu::Origin3d { x: at.0, y: at.1, z: 0 },
            aspect: wgpu::TextureAspect::All,
        },
        pixels,
        wgpu::TexelCopyBufferLayout {
            offset: 0,
            bytes_per_row: Some(size.0 * 4),
            rows_per_image: Some(size.1),
        },
        wgpu::Extent3d { width: size.0, height: size.1, depth_or_array_layers: 1 },
    );
}

impl NativeGpu {
    pub(super) fn upload_image(&self, width: u32, height: u32, pixels: &[u8], smooth: bool) -> PyResult<Image> {
        Self::check_size(width, height)?;
        check_pixels(width, height, pixels)?;
        let image = self.make_image(width, height, smooth);
        write_pixels(&self.queue, &image, (0, 0), (width, height), pixels);
        Ok(image)
    }

    /// An image of this size, clear.
    fn make_image(&self, width: u32, height: u32, smooth: bool) -> Image {
        let size = wgpu::Extent3d {
            width,
            height,
            depth_or_array_layers: 1,
        };
        let texture = self.device.create_texture(&wgpu::TextureDescriptor {
            label: Some("pyguara image"),
            size,
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format: wgpu::TextureFormat::Rgba8Unorm,
            usage: wgpu::TextureUsages::TEXTURE_BINDING | wgpu::TextureUsages::COPY_DST,
            view_formats: &[],
        });
        let view = texture.create_view(&wgpu::TextureViewDescriptor::default());
        let bind_group = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("pyguara image"),
            layout: &self.image_layout,
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: wgpu::BindingResource::TextureView(&view),
                },
                wgpu::BindGroupEntry {
                    binding: 1,
                    resource: wgpu::BindingResource::Sampler(if smooth {
                        &self.smooth_sampler
                    } else {
                        &self.sampler
                    }),
                },
            ],
        });
        Image { texture, view, smooth, bind_group, width, height }
    }

    /// An uploaded image's width and height, or `KeyError`.
    pub(super) fn image_size(&self, texture: u32) -> PyResult<(u32, u32)> {
        self.images
            .get(&texture)
            .map(|image| (image.width, image.height))
            .ok_or_else(|| PyKeyError::new_err(format!("no texture {texture}")))
    }

    /// Put a glyph on a page of the atlas, a new one if none has room.
    pub(super) fn upload_glyph(&mut self, font: &mut NativeFont, character: char) -> PyResult<Place> {
        let id = font.id();
        let (width, height, coverage) = font.coverage(character);
        let place = match self.atlas.take(id, character, width, height) {
            Some(place) => place,
            None => {
                let size = Atlas::page_for(width, height);
                Self::check_size(size, size)?;
                let page = self.next_image;
                let image = self.make_image(size, size, false);
                self.next_image += 1;
                self.images.insert(page, image);
                self.atlas.add_page(page, size);
                self.atlas
                    .take(id, character, width, height)
                    .ok_or_else(|| PyRuntimeError::new_err("a glyph does not fit the page made for it"))?
            }
        };
        let mut pixels = vec![255u8; coverage.len() * 4];
        for (pixel, &alpha) in pixels.as_chunks_mut::<4>().0.iter_mut().zip(coverage) {
            pixel[3] = alpha;
        }
        write_pixels(&self.queue, &self.images[&place.texture], (place.x, place.y), (width, height), &pixels);
        Ok(place)
    }
}

#[pymethods]
impl NativeGpu {
    /// Make a texture of an RGBA image, or a clear one, and return its id.
    ///
    /// `smooth` samples it bilinearly when it is drawn scaled or turned;
    /// otherwise texel for texel, as pygame scales.
    #[pyo3(signature = (width, height, pixels = None, smooth = false))]
    fn create_texture(&mut self, width: u32, height: u32, pixels: Option<&[u8]>, smooth: bool) -> PyResult<u32> {
        let image = match pixels {
            Some(pixels) => self.upload_image(width, height, pixels, smooth)?,
            None => {
                Self::check_size(width, height)?;
                self.make_image(width, height, smooth)
            }
        };
        let id = self.next_image;
        self.next_image += 1;
        self.images.insert(id, image);
        self.faults.check()?;
        Ok(id)
    }

    /// Write RGBA pixels, top row first, into part of a texture.
    ///
    /// What is queued to read it this frame reads what it holds at the end.
    fn write_texture(&mut self, id: u32, x: u32, y: u32, width: u32, height: u32, pixels: &[u8]) -> PyResult<()> {
        let Some(image) = self.images.get(&id).filter(|_| id != WHITE && !self.atlas.owns(id)) else {
            return Err(PyKeyError::new_err(format!("no texture {id}")));
        };
        check_pixels(width, height, pixels)?;
        let inside = |at: u32, size: u32, whole: u32| at.checked_add(size).is_some_and(|end| end <= whole);
        if !(inside(x, width, image.width) && inside(y, height, image.height)) {
            return Err(PyValueError::new_err(format!(
                "{width}x{height} at ({x}, {y}) is not inside a {}x{} texture",
                image.width, image.height
            )));
        }
        if width > 0 && height > 0 {
            write_pixels(&self.queue, image, (x, y), (width, height), pixels);
        }
        self.faults.check()
    }

    /// Replace a texture's pixels, keeping its id and filter.
    ///
    /// Written in place when the size is unchanged; otherwise the texture
    /// is made again at the new size. What Dear ImGui asks for when its
    /// font atlas gains glyphs.
    fn update_texture(&mut self, id: u32, width: u32, height: u32, pixels: &[u8]) -> PyResult<()> {
        if id == WHITE {
            return Err(PyValueError::new_err("the white pixel cannot be replaced"));
        }
        let Some(image) = self.images.get(&id).filter(|_| !self.atlas.owns(id)) else {
            return Err(PyKeyError::new_err(format!("no texture {id}")));
        };
        if (image.width, image.height) != (width, height) {
            let smooth = image.smooth;
            let replaced = self.upload_image(width, height, pixels, smooth)?;
            if let Some(old) = self.images.insert(id, replaced) {
                self.arena.forget(&old.view);
            }
            return self.faults.check();
        }
        check_pixels(width, height, pixels)?;
        write_pixels(&self.queue, image, (0, 0), (width, height), pixels);
        self.faults.check()
    }

    /// Free a texture. Unknown ids are ignored, so a cache can evict freely.
    ///
    /// Primitives already pushed with it this frame are dropped with it:
    /// a run naming a missing texture is skipped at draw time.
    fn destroy_texture(&mut self, id: u32) {
        if id == WHITE || self.atlas.owns(id) {
            return;
        }
        if let Some(image) = self.images.remove(&id) {
            self.arena.forget(&image.view);
        }
        // The shapes in its runs are still drawn.
        for step in &mut self.steps {
            let Step::Draw { runs, .. } = step else { continue };
            for run in runs.iter_mut().filter(|run| run.mixed && run.texture == id) {
                run.texture = WHITE;
                for instance in &mut self.instances[run.start as usize..(run.start + run.count) as usize] {
                    if instance.params[0] == KIND_QUAD {
                        instance.half = [0.0, 0.0];
                    }
                }
            }
        }
    }

    /// How many textures are held, the white pixel included.
    #[getter]
    fn texture_count(&self) -> usize {
        self.images.len()
    }
}
