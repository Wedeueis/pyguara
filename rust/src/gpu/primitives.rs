//! Shapes, sprites and text, each an instance of the quad pipeline.

use bytemuck::{Pod, Zeroable};
use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;

use crate::table::NativeTableRows;
use crate::text::NativeFont;

use super::{NativeGpu, WHITE};
use super::frame::{Blend, Run};

/// One colour, whatever the run's texture is: what `push` makes of a quad
/// over the white pixel.
const KIND_SOLID: f32 = -1.0;
pub(super) const KIND_QUAD: f32 = 0.0;
const KIND_CIRCLE: f32 = 1.0;
const KIND_ROUNDED: f32 = 2.0;
const KIND_SMOOTH: f32 = 3.0;

/// The shrink `GpuFrame` applies to a circle's radius, as `CIRCLE_SHRINK`
/// in `pyguara/graphics/backends/wgpu/frame.py`.
const CIRCLE_SHRINK: f32 = 0.25;

/// Floats per row of `NativeGpu.rects`.
const RECT_COLUMNS: usize = 9;

/// Floats per row of `NativeGpu.circles`.
const CIRCLE_COLUMNS: usize = 8;

/// Floats per row of `NativeGpu.lines`.
const LINE_COLUMNS: usize = 9;

/// A sprite's part of its texture: x, y, width and height, in texels.
type Region = (f64, f64, f64, f64);

/// One primitive. 18 floats, matching the shader's `Instance`.
#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(super) struct Instance {
    pub center: [f32; 2],
    pub half: [f32; 2],
    pub turn: [f32; 2],
    pub uv_low: [f32; 2],
    pub uv_high: [f32; 2],
    pub color: [f32; 4],
    pub params: [f32; 4],
}

/// Split a little-endian float32 buffer into rows of `columns`.
fn float_rows(data: &[u8], columns: usize) -> PyResult<Vec<f32>> {
    let row_bytes = columns * 4;
    if !data.len().is_multiple_of(row_bytes) {
        return Err(PyValueError::new_err(format!(
            "{} bytes is not a whole number of {columns}-float rows",
            data.len()
        )));
    }
    Ok(data
        .as_chunks::<4>()
        .0
        .iter()
        .map(|&bytes| f32::from_le_bytes(bytes))
        .collect())
}

/// A colour channel given as a float, as `Color` holds it: 0 to 255.
fn channel(value: f32) -> u8 {
    value.clamp(0.0, 255.0) as u8
}

/// `line_quad` in `pyguara/graphics/backends/wgpu/frame.py`, in the same
/// order and precision, so a batched line covers the pixels `draw_line`
/// would.
fn line_quad(start_x: f64, start_y: f64, end_x: f64, end_y: f64, width: i64) -> [f64; 5] {
    let from_x = start_x.trunc() + 0.5;
    let from_y = start_y.trunc() + 0.5;
    let to_x = end_x.trunc() + 0.5;
    let to_y = end_y.trunc() + 0.5;
    let along_x = to_x - from_x;
    let along_y = to_y - from_y;
    let length = along_x.hypot(along_y);
    if length == 0.0 {
        let shift = if width % 2 == 0 { 0.5 } else { 0.0 };
        return [from_x - 0.5, from_y + shift, to_x + 0.5, to_y + shift, width as f64];
    }
    let major = along_x.abs().max(along_y.abs());
    let reach = 0.5 * length / major;
    let reach_x = along_x / length * reach;
    let reach_y = along_y / length * reach;
    let (mut shift_x, mut shift_y) = (0.0, 0.0);
    if width % 2 == 0 {
        if along_x.abs() >= along_y.abs() {
            shift_y = 0.5;
        } else {
            shift_x = 0.5;
        }
    }
    [
        from_x - reach_x + shift_x,
        from_y - reach_y + shift_y,
        to_x + reach_x + shift_x,
        to_y + reach_y + shift_y,
        width as f64 * major / length,
    ]
}

/// Nudge a centre whose image's edges fall exactly between two pixels.
///
/// `settle` in `pyguara/graphics/backends/wgpu/renderer.py` is the same.
fn settle(center: f64, drawn: f64) -> f64 {
    let edge = center - drawn.abs() / 2.0;
    if (edge - edge.floor() - 0.5).abs() < 1e-3 {
        center + 1.0 / 64.0
    } else {
        center
    }
}

pub(super) fn unit(channel: u8) -> f32 {
    f32::from(channel) / 255.0
}

impl NativeGpu {
    /// Add an instance to the run being drawn, or start one.
    ///
    /// A shape samples nothing, so it goes in a run of any texture, and a run
    /// of shapes takes the texture of the first instance that has one. A
    /// material may read the texture of anything, so with one it has to match.
    fn push(&mut self, texture: u32, mut instance: Instance) {
        if texture == WHITE && instance.params[0] == KIND_QUAD {
            instance.params[0] = KIND_SOLID;
        }
        let index = self.instances.len() as u32;
        let scissor = self.scissor;
        let material = self.current_material;
        let blend = self.blend;
        // The step before the instance, so a step it opens starts at this
        // instance; and found once, since this runs for every primitive.
        let runs = self.draw_runs();
        match runs.last_mut() {
            Some(last)
                if last.scissor == scissor
                    && last.material == material
                    && last.blend == blend
                    && (last.texture == texture
                        || (material.is_none() && (texture == WHITE || last.texture == WHITE))) =>
            {
                last.mixed |= last.texture != texture;
                if last.texture == WHITE {
                    last.texture = texture;
                }
                last.count += 1
            }
            _ => runs.push(Run {
                texture,
                mixed: false,
                scissor,
                material,
                blend,
                start: index,
                count: 1,
            }),
        }
        self.instances.push(instance);
    }

    /// Push a box with smooth edges: `corner` rounds it, `thickness` above
    /// zero outlines it, `turn` is its cosine and sine.
    fn push_smooth(
        &mut self,
        center: [f32; 2],
        half: [f32; 2],
        turn: [f32; 2],
        corner: f32,
        thickness: f32,
        color: [f32; 4],
    ) {
        self.push(
            WHITE,
            Instance {
                center,
                half: [half[0] + 1.0, half[1] + 1.0],
                turn,
                uv_low: [0.0, 0.0],
                uv_high: [1.0, 1.0],
                color,
                params: [KIND_SMOOTH, corner, thickness, 0.0],
            },
        );
    }

    /// Push one sprite.
    ///
    /// `destination` is the top-left corner of the sprite's box, or the
    /// centre of its image when `centered`; the box of a turned sprite is
    /// the one that bounds it. `region` is texels, or None for the whole
    /// image of `size`; `turn` is degrees; `scale` is None for none, and
    /// `zoom` multiplies it. The arithmetic is `sprites_one_by_one`'s, in
    /// `f64`, in the same order, narrowed to `f32` exactly where `quad`'s
    /// arguments are, so both draw the same instance for the same sprite.
    #[allow(clippy::too_many_arguments)]
    fn push_sprite(
        &mut self,
        texture: u32,
        size: (u32, u32),
        destination: (f64, f64),
        region: Option<(f64, f64, f64, f64)>,
        turn: f64,
        scale: Option<(f64, f64)>,
        color: (u8, u8, u8, u8),
        centered: bool,
        zoom: f64,
    ) {
        let (full_width, full_height) = size;
        let (texture_width, texture_height) = (full_width as f32, full_height as f32);
        let (x, y) = destination;
        // Python's `int(region.x)`: truncation toward zero.
        let (source_x, source_y, width, height) = match region {
            Some((rx, ry, rw, rh)) => (rx.trunc(), ry.trunc(), rw.trunc(), rh.trunc()),
            None => (0.0, 0.0, f64::from(full_width), f64::from(full_height)),
        };
        if width <= 0.0 || height <= 0.0 {
            return;
        }
        let (scale_x, scale_y) = scale.unwrap_or((1.0, 1.0));
        let mut drawn_width = width * scale_x * zoom;
        let mut drawn_height = height * scale_y * zoom;
        let (center_x, center_y);
        if centered {
            // An odd-sized image centred on a whole pixel has its edges
            // half way across pixels, where which texel a pixel shows is
            // decided by rounding error. A hair to the right settles it.
            (center_x, center_y) = if turn == 0.0 {
                (settle(x, drawn_width), settle(y, drawn_height))
            } else {
                (x, y)
            };
        } else {
            drawn_width = drawn_width.trunc();
            drawn_height = drawn_height.trunc();
            // The box is the drawn size whichever way it faces: a negative
            // scale only flips the image inside it, where the UVs swap.
            let (box_width, box_height) = if turn != 0.0 {
                let radians = turn.to_radians();
                let (cos, sin) = (radians.cos().abs(), radians.sin().abs());
                (
                    drawn_width.abs() * cos + drawn_height.abs() * sin,
                    drawn_width.abs() * sin + drawn_height.abs() * cos,
                )
            } else {
                (drawn_width.abs(), drawn_height.abs())
            };
            (center_x, center_y) = (x + box_width / 2.0, y + box_height / 2.0);
        }
        let (red, green, blue, alpha) = color;

        // From here on, `quad` with the arguments the loop passed it.
        let half_width = (drawn_width / 2.0) as f32;
        let half_height = (drawn_height / 2.0) as f32;
        let (source_x, source_y) = (source_x as f32, source_y as f32);
        let (source_width, source_height) = (width as f32, height as f32);
        let mut uv_low = [source_x / texture_width, source_y / texture_height];
        let mut uv_high = [
            (source_x + source_width) / texture_width,
            (source_y + source_height) / texture_height,
        ];
        if half_width < 0.0 {
            std::mem::swap(&mut uv_low[0], &mut uv_high[0]);
        }
        if half_height < 0.0 {
            std::mem::swap(&mut uv_low[1], &mut uv_high[1]);
        }
        let radians = (turn as f32).to_radians();
        self.push(
            texture,
            Instance {
                center: [center_x as f32, center_y as f32],
                half: [half_width.abs(), half_height.abs()],
                turn: [radians.cos(), radians.sin()],
                uv_low,
                uv_high,
                color: [unit(red), unit(green), unit(blue), unit(alpha)],
                params: [KIND_QUAD, 0.0, 0.0, 0.0],
            },
        );
    }

    #[allow(clippy::too_many_arguments)]
    pub(super) fn solid(&mut self, x: f32, y: f32, width: f32, height: f32, color: [f32; 4]) {
        if width <= 0.0 || height <= 0.0 {
            return;
        }
        self.push(
            WHITE,
            Instance {
                center: [x + width * 0.5, y + height * 0.5],
                half: [width * 0.5, height * 0.5],
                turn: [1.0, 0.0],
                uv_low: [0.0, 0.0],
                uv_high: [1.0, 1.0],
                color,
                params: [KIND_QUAD, 0.0, 0.0, 0.0],
            },
        );
    }
}

#[pymethods]
impl NativeGpu {
    /// Give circles, lines and rounded corners edges spread over a pixel, at
    /// the exact place asked for, instead of whole pixels.
    #[setter]
    fn set_smooth_shapes(&mut self, smooth: bool) {
        self.smooth = smooth;
    }

    #[getter]
    fn smooth_shapes(&self) -> bool {
        self.smooth
    }

    /// A filled rectangle with its top-left corner at `(x, y)`.
    #[allow(clippy::too_many_arguments)]
    fn rect(&mut self, x: f32, y: f32, width: f32, height: f32, red: u8, green: u8, blue: u8, alpha: u8) {
        self.solid(x, y, width, height, [unit(red), unit(green), unit(blue), unit(alpha)]);
    }

    /// Many rectangles, as `WgpuRenderer.draw_rect` draws each one.
    ///
    /// `data` is little-endian float32 rows of `x, y, width, height, red,
    /// green, blue, alpha, outline`: colour in 0 to 255, and an outline of
    /// 0 for a filled rectangle. The rectangle is truncated to whole pixels,
    /// as `Rect` is. A row with zero alpha draws nothing.
    fn rects(&mut self, data: &[u8]) -> PyResult<usize> {
        let values = float_rows(data, RECT_COLUMNS)?;
        let mut drawn = 0usize;
        for row in values.as_chunks::<RECT_COLUMNS>().0 {
            let (red, green, blue, alpha) =
                (channel(row[4]), channel(row[5]), channel(row[6]), channel(row[7]));
            if alpha == 0 {
                continue;
            }
            // Truncated, as `Rect` truncates its fields.
            let (x, y, width, height) =
                (row[0].trunc(), row[1].trunc(), row[2].trunc(), row[3].trunc());
            let outline = row[8].trunc();
            if outline > 0.0 {
                self.rect_outline(x, y, width, height, outline, red, green, blue, alpha);
            } else {
                self.rect(x, y, width, height, red, green, blue, alpha);
            }
            drawn += 1;
        }
        Ok(drawn)
    }

    /// Many circles, as `WgpuRenderer.draw_circle` draws each one.
    ///
    /// `data` is little-endian float32 rows of `x, y, radius, outline, red,
    /// green, blue, alpha`. The centre and radius are truncated to whole
    /// pixels, as there; an outline of 0 fills.
    fn circles(&mut self, data: &[u8]) -> PyResult<usize> {
        let values = float_rows(data, CIRCLE_COLUMNS)?;
        let mut drawn = 0usize;
        for row in values.as_chunks::<CIRCLE_COLUMNS>().0 {
            let (red, green, blue, alpha) =
                (channel(row[4]), channel(row[5]), channel(row[6]), channel(row[7]));
            if alpha == 0 {
                continue;
            }
            if self.smooth {
                let (radius, width) = (row[2], row[3]);
                let inner = if 0.0 < width && width < radius { radius - width } else { 0.0 };
                self.circle(row[0], row[1], radius, inner, red, green, blue, alpha);
                drawn += usize::from(radius > 0.0);
                continue;
            }
            let whole = row[2].trunc();
            if whole <= 0.0 {
                continue;
            }
            let width = row[3].trunc();
            let inner = if 0.0 < width && width < whole {
                whole - width - CIRCLE_SHRINK
            } else {
                0.0
            };
            self.circle(
                row[0].trunc(),
                row[1].trunc(),
                whole - CIRCLE_SHRINK,
                inner,
                red,
                green,
                blue,
                alpha,
            );
            drawn += 1;
        }
        Ok(drawn)
    }

    /// Many lines, as `WgpuRenderer.draw_line` draws each one.
    ///
    /// `data` is little-endian float32 rows of `start_x, start_y, end_x,
    /// end_y, width, red, green, blue, alpha`. A width below 1 or a zero
    /// alpha draws nothing.
    fn lines(&mut self, data: &[u8]) -> PyResult<usize> {
        let values = float_rows(data, LINE_COLUMNS)?;
        let mut drawn = 0usize;
        for row in values.as_chunks::<LINE_COLUMNS>().0 {
            let (red, green, blue, alpha) =
                (channel(row[5]), channel(row[6]), channel(row[7]), channel(row[8]));
            if self.smooth && alpha > 0 {
                self.line(row[0], row[1], row[2], row[3], row[4], red, green, blue, alpha);
                drawn += usize::from(row[4] > 0.0);
                continue;
            }
            let width = row[4].trunc() as i64;
            if alpha == 0 || width <= 0 {
                continue;
            }
            let quad = line_quad(
                f64::from(row[0]),
                f64::from(row[1]),
                f64::from(row[2]),
                f64::from(row[3]),
                width,
            );
            self.line(
                quad[0] as f32,
                quad[1] as f32,
                quad[2] as f32,
                quad[3] as f32,
                quad[4] as f32,
                red,
                green,
                blue,
                alpha,
            );
            drawn += 1;
        }
        Ok(drawn)
    }

    /// A rectangle's outline, `thickness` pixels wide, drawn inside it.
    #[allow(clippy::too_many_arguments)]
    fn rect_outline(
        &mut self,
        x: f32,
        y: f32,
        width: f32,
        height: f32,
        thickness: f32,
        red: u8,
        green: u8,
        blue: u8,
        alpha: u8,
    ) {
        let color = [unit(red), unit(green), unit(blue), unit(alpha)];
        let edge = thickness.min(width * 0.5).min(height * 0.5);
        if edge <= 0.0 {
            return;
        }
        // Top and bottom span the width; the sides fill what is between,
        // so no pixel is drawn twice and a translucent outline stays even.
        self.solid(x, y, width, edge, color);
        self.solid(x, y + height - edge, width, edge, color);
        self.solid(x, y + edge, edge, height - 2.0 * edge, color);
        self.solid(x + width - edge, y + edge, edge, height - 2.0 * edge, color);
    }

    /// A rectangle with rounded corners; `thickness` above zero outlines it.
    #[allow(clippy::too_many_arguments)]
    fn rounded_rect(
        &mut self,
        x: f32,
        y: f32,
        width: f32,
        height: f32,
        radius: f32,
        thickness: f32,
        red: u8,
        green: u8,
        blue: u8,
        alpha: u8,
    ) {
        if width <= 0.0 || height <= 0.0 {
            return;
        }
        let half = [width * 0.5, height * 0.5];
        if self.smooth {
            self.push_smooth(
                [x + half[0], y + half[1]],
                half,
                [1.0, 0.0],
                radius.clamp(0.0, half[0].min(half[1])),
                thickness.max(0.0),
                [unit(red), unit(green), unit(blue), unit(alpha)],
            );
            return;
        }
        self.push(
            WHITE,
            Instance {
                center: [x + half[0], y + half[1]],
                half,
                turn: [1.0, 0.0],
                uv_low: [0.0, 0.0],
                uv_high: [1.0, 1.0],
                color: [unit(red), unit(green), unit(blue), unit(alpha)],
                params: [
                    KIND_ROUNDED,
                    radius.clamp(0.0, half[0].min(half[1])),
                    thickness.max(0.0),
                    0.0,
                ],
            },
        );
    }

    /// A circle of `radius` about `(x, y)`; `inner` above zero makes a ring.
    #[allow(clippy::too_many_arguments)]
    fn circle(&mut self, x: f32, y: f32, radius: f32, inner: f32, red: u8, green: u8, blue: u8, alpha: u8) {
        if radius <= 0.0 {
            return;
        }
        if self.smooth {
            let thickness = if inner > 0.0 { radius - inner } else { 0.0 };
            self.push_smooth(
                [x, y],
                [radius, radius],
                [1.0, 0.0],
                radius,
                thickness,
                [unit(red), unit(green), unit(blue), unit(alpha)],
            );
            return;
        }
        self.push(
            WHITE,
            Instance {
                center: [x, y],
                half: [radius, radius],
                turn: [1.0, 0.0],
                uv_low: [0.0, 0.0],
                uv_high: [1.0, 1.0],
                color: [unit(red), unit(green), unit(blue), unit(alpha)],
                params: [KIND_CIRCLE, radius, inner.max(0.0), 0.0],
            },
        );
    }

    /// A line from one point to another, `thickness` pixels wide.
    #[allow(clippy::too_many_arguments)]
    fn line(
        &mut self,
        from_x: f32,
        from_y: f32,
        to_x: f32,
        to_y: f32,
        thickness: f32,
        red: u8,
        green: u8,
        blue: u8,
        alpha: u8,
    ) {
        let along_x = to_x - from_x;
        let along_y = to_y - from_y;
        let length = (along_x * along_x + along_y * along_y).sqrt();
        if thickness <= 0.0 {
            return;
        }
        let (cos, sin) = if length > 0.0 {
            (along_x / length, along_y / length)
        } else {
            (1.0, 0.0)
        };
        if self.smooth {
            self.push_smooth(
                [(from_x + to_x) * 0.5, (from_y + to_y) * 0.5],
                [length * 0.5, thickness * 0.5],
                [cos, sin],
                0.0,
                0.0,
                [unit(red), unit(green), unit(blue), unit(alpha)],
            );
            return;
        }
        self.push(
            WHITE,
            Instance {
                center: [(from_x + to_x) * 0.5, (from_y + to_y) * 0.5],
                half: [length * 0.5, thickness * 0.5],
                turn: [cos, sin],
                uv_low: [0.0, 0.0],
                uv_high: [1.0, 1.0],
                color: [unit(red), unit(green), unit(blue), unit(alpha)],
                params: [KIND_QUAD, 0.0, 0.0, 0.0],
            },
        );
    }

    /// A textured quad centred on `(x, y)`.
    ///
    /// `half_width`/`half_height` are in pixels; a negative one flips.
    /// The source rectangle is in texels. `turn` is in degrees, clockwise
    /// on a y-down screen, as the engine's other renderers turn.
    #[pyo3(signature = (texture, x, y, half_width, half_height, source_x, source_y, source_width, source_height, turn, red, green, blue, alpha))]
    #[allow(clippy::too_many_arguments)]
    fn quad(
        &mut self,
        texture: u32,
        x: f32,
        y: f32,
        half_width: f32,
        half_height: f32,
        source_x: f32,
        source_y: f32,
        source_width: f32,
        source_height: f32,
        turn: f32,
        red: u8,
        green: u8,
        blue: u8,
        alpha: u8,
    ) -> PyResult<()> {
        let Some(image) = self.images.get(&texture) else {
            return Err(PyKeyError::new_err(format!("no texture {texture}")));
        };
        let (width, height) = (image.width as f32, image.height as f32);
        let mut uv_low = [source_x / width, source_y / height];
        let mut uv_high = [(source_x + source_width) / width, (source_y + source_height) / height];
        if half_width < 0.0 {
            std::mem::swap(&mut uv_low[0], &mut uv_high[0]);
        }
        if half_height < 0.0 {
            std::mem::swap(&mut uv_low[1], &mut uv_high[1]);
        }
        let radians = turn.to_radians();
        self.push(
            texture,
            Instance {
                center: [x, y],
                half: [half_width.abs(), half_height.abs()],
                turn: [radians.cos(), radians.sin()],
                uv_low,
                uv_high,
                color: [unit(red), unit(green), unit(blue), unit(alpha)],
                params: [KIND_QUAD, 0.0, 0.0, 0.0],
            },
        );
        Ok(())
    }

    /// Many sprites of one texture, placed as the pygame backend places them.
    ///
    /// `WgpuRenderer.render_batch`'s per-sprite loop, moved here so a batch
    /// is one call: `destinations` is each sprite's top-left corner, or its
    /// centre when `centered`; `zoom` scales every sprite, `additive` adds
    /// them to the target. The other lists are optional and per sprite, applied to sprite `i`
    /// only when the list reaches index `i` -- the guard the pygame
    /// backend uses. A region is `(x, y, width, height)` in texels, or
    /// None for the whole texture; `rotations` are degrees, `scales` are
    /// factors, `colors` are 0-255 tints.
    ///
    /// **The arithmetic is the Python loop's, in `f64`, in the same
    /// order**, and the result is narrowed to `f32` exactly where `quad`'s
    /// arguments were. `f64::cos` is the platform's libm, as `math.cos`
    /// is, so a batch drawn here and one drawn a sprite at a time through
    /// `quad` produce the same instances; `tests/integration/test_wgpu_pixels.py`
    /// compares the two.
    #[pyo3(signature = (texture, destinations, regions = None, rotations = None, scales = None, colors = None, centered = false, zoom = 1.0, additive = false))]
    #[allow(clippy::too_many_arguments)]
    fn sprites(
        &mut self,
        texture: u32,
        destinations: Vec<(f64, f64)>,
        regions: Option<Vec<Option<Region>>>,
        rotations: Option<Vec<f64>>,
        scales: Option<Vec<(f64, f64)>>,
        colors: Option<Vec<(u8, u8, u8, u8)>>,
        centered: bool,
        zoom: f64,
        additive: bool,
    ) -> PyResult<()> {
        let size = self.image_size(texture)?;
        let regions = regions.unwrap_or_default();
        let rotations = rotations.unwrap_or_default();
        let scales = scales.unwrap_or_default();
        let colors = colors.unwrap_or_default();
        self.instances.reserve(destinations.len());
        self.blend = if additive { Blend::Add } else { Blend::Over };

        for (index, (x, y)) in destinations.into_iter().enumerate() {
            self.push_sprite(
                texture,
                size,
                (x, y),
                regions.get(index).copied().flatten(),
                rotations.get(index).copied().unwrap_or(0.0),
                scales.get(index).copied(),
                colors.get(index).copied().unwrap_or((255, 255, 255, 255)),
                centered,
                zoom,
            );
        }
        self.blend = Blend::Over;
        Ok(())
    }

    /// A string, its top-left corner at `(x, y)`.
    ///
    /// The pixels `font.render(text)` makes, tinted. A glyph is rasterised
    /// and uploaded the first time its font draws it.
    #[allow(clippy::too_many_arguments)]
    fn text(
        &mut self,
        mut font: PyRefMut<'_, NativeFont>,
        text: &str,
        x: i32,
        y: i32,
        red: u8,
        green: u8,
        blue: u8,
        alpha: u8,
    ) -> PyResult<()> {
        let color = [unit(red), unit(green), unit(blue), unit(alpha)];
        for (character, glyph) in font.placed(text) {
            let place = match self.atlas.find(font.id(), character) {
                Some(place) => place,
                None => self.upload_glyph(&mut font, character)?,
            };
            let texel = 1.0 / place.size as f32;
            let half = [glyph.width as f32 * 0.5, glyph.height as f32 * 0.5];
            let (left, top) = (place.x as f32, (place.y + glyph.skipped) as f32);
            self.push(
                place.texture,
                Instance {
                    center: [(x + glyph.x) as f32 + half[0], (y + glyph.y) as f32 + half[1]],
                    half,
                    turn: [1.0, 0.0],
                    uv_low: [left * texel, top * texel],
                    uv_high: [(left + glyph.width as f32) * texel, (top + glyph.height as f32) * texel],
                    color,
                    params: [KIND_QUAD, 0.0, 0.0, 0.0],
                },
            );
        }
        self.faults.check()
    }

    /// One run of a table's rows, drawn from `texture`.
    ///
    /// The instances `sprites` makes from the same run's `columns()`,
    /// without the lists.
    fn table_rows(
        &mut self,
        rows: PyRef<'_, NativeTableRows>,
        run: usize,
        texture: u32,
        additive: bool,
    ) -> PyResult<()> {
        let size = self.image_size(texture)?;
        let zoom = rows.zoom();
        let run = rows.run(run)?;
        self.blend = if additive { Blend::Add } else { Blend::Over };
        for (placed, region) in run {
            self.push_sprite(
                texture,
                size,
                (placed.x, placed.y),
                region,
                placed.turn,
                Some(placed.scale),
                placed.color,
                true,
                zoom,
            );
        }
        self.blend = Blend::Over;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_level_line_covers_whole_pixels() {
        // Three pixels from (2, 5) to (4, 5): centred on them, half out each end.
        assert_eq!(line_quad(2.0, 5.0, 4.0, 5.0, 1), [2.0, 5.5, 5.0, 5.5, 1.0]);
        // Of an even width there is no middle row, so it lies between two.
        assert_eq!(line_quad(2.0, 5.0, 4.0, 5.0, 2), [2.0, 6.0, 5.0, 6.0, 2.0]);
        assert_eq!(line_quad(5.0, 2.0, 5.0, 4.0, 2), [6.0, 2.0, 6.0, 5.0, 2.0]);
    }

    #[test]
    fn a_line_to_where_it_starts_is_a_dot() {
        assert_eq!(line_quad(3.9, 7.2, 3.1, 7.8, 3), [3.0, 7.5, 4.0, 7.5, 3.0]);
    }

    #[test]
    fn a_diagonal_line_is_as_thick_along_an_axis_as_a_level_one() {
        let [.., width] = line_quad(0.0, 0.0, 10.0, 10.0, 4);
        assert!((width - 4.0 / 2f64.sqrt()).abs() < 1e-12);
    }

    #[test]
    fn a_centre_moves_only_off_the_line_between_two_pixels() {
        assert_eq!(settle(10.0, 7.0), 10.0 + 1.0 / 64.0);
        assert_eq!(settle(10.0, -7.0), 10.0 + 1.0 / 64.0);
        assert_eq!((settle(10.0, 8.0), settle(10.5, 7.0)), (10.0, 10.5));
    }

    #[test]
    fn a_channel_stays_in_its_range() {
        assert_eq!([-1.0, 0.0, 127.9, 255.0, 900.0, f32::NAN].map(channel), [0, 0, 127, 255, 255, 0]);
    }
}
