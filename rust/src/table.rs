//! What a columnar table needs done natively: drawing its rows, and finding
//! which of them are near what.
//!
//! The columns are NumPy arrays that Python owns (ADR 0014). They are read
//! here through the buffer protocol, in place, and never kept: a call holds
//! the interpreter for as long as it reads, so nothing can write them
//! meanwhile.

use std::cmp::Ordering;

use pyo3::buffer::{Element, PyBuffer, ReadOnlyCell};
use pyo3::exceptions::{PyIndexError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::Rgba;
use crate::grid::Grid;

/// Centres up to this many are compared with every point.
const FEW_CENTRES: usize = 8;

/// One column read in place: `width` values a row.
struct Column<T: Element> {
    buffer: PyBuffer<T>,
    width: usize,
}

impl<T: Element + Copy> Column<T> {
    fn of(given: &Bound<'_, PyAny>, rows: usize, width: usize, what: &str) -> PyResult<Self> {
        let buffer = PyBuffer::<T>::get(given)?;
        if !buffer.is_c_contiguous() || buffer.item_count() != rows * width {
            return Err(PyValueError::new_err(format!(
                "{what} must be {rows} contiguous rows of {width}, not {} values",
                buffer.item_count()
            )));
        }
        Ok(Self { buffer, width })
    }

    fn optional(
        given: Option<&Bound<'_, PyAny>>,
        rows: usize,
        width: usize,
        what: &str,
    ) -> PyResult<Option<Self>> {
        given.map(|given| Self::of(given, rows, width, what)).transpose()
    }

    fn values<'a>(&'a self, python: Python<'a>) -> PyResult<Values<'a, T>> {
        let cells = self
            .buffer
            .as_slice(python)
            .ok_or_else(|| PyValueError::new_err("a column must be contiguous"))?;
        Ok(Values { cells, width: self.width })
    }
}

/// A column's cells, while the interpreter is held.
struct Values<'a, T: Element> {
    cells: &'a [ReadOnlyCell<T>],
    width: usize,
}

impl<T: Element + Copy> Values<'_, T> {
    #[inline]
    fn at(&self, row: usize, column: usize) -> T {
        self.cells[row * self.width + column].get()
    }
}

/// A part of a texture, in pixels: left, top, width, height.
pub(crate) type Region = (f64, f64, f64, f64);

/// One image a row can show.
#[derive(Clone, Copy)]
struct Frame {
    /// Which of the caller's textures it is on.
    texture: u32,
    /// Its place on that texture, or None for all of it.
    region: Option<Region>,
    width: f64,
    height: f64,
    /// From the row's position to the image's centre, before scale and turn.
    offset: (f64, f64),
    /// Whether the region holds the image turned a quarter clockwise.
    /// `width` and `height` are the image's all the same.
    rotated: bool,
}

/// `(texture, region, width, height, offset x, offset y, rotated)`, as Python
/// gives it.
type FrameArguments = (u32, Option<(f64, f64, f64, f64)>, f64, f64, f64, f64, bool);

/// A row placed on the screen.
#[derive(Clone, Copy)]
pub(crate) struct Placed {
    pub(crate) x: f64,
    pub(crate) y: f64,
    /// Degrees, the camera's included.
    pub(crate) turn: f64,
    pub(crate) scale: (f64, f64),
    pub(crate) color: Rgba,
    frame: u32,
    depth: f64,
}

impl Placed {
    /// The same row, showing one of the regions `by_texture` is given.
    #[inline]
    pub(crate) fn showing(self, region: u32) -> Self {
        Self { frame: region, ..self }
    }
}

/// Where a camera puts the world on the screen: its zoom, the offset and the
/// point it turns about.
#[derive(Clone, Copy)]
pub(crate) struct Screen {
    zoom: f64,
    offset: (f64, f64),
    turn: f64,
    pivot: (f64, f64),
    cos: f64,
    sin: f64,
}

impl Screen {
    /// From zoom, offset x, offset y, rotation in radians, pivot x, pivot y.
    pub(crate) fn of(camera: (f64, f64, f64, f64, f64, f64)) -> Self {
        let (zoom, offset_x, offset_y, turn, pivot_x, pivot_y) = camera;
        let (cos, sin) = ((-turn).cos(), (-turn).sin());
        Self { zoom, offset: (offset_x, offset_y), turn, pivot: (pivot_x, pivot_y), cos, sin }
    }

    /// Place an image at a world position, turned by `degrees`.
    #[inline]
    pub(crate) fn place(
        &self,
        world: (f64, f64),
        mut degrees: f64,
        scale: (f64, f64),
        color: Rgba,
    ) -> Placed {
        let (mut x, mut y) = (world.0 * self.zoom + self.offset.0, world.1 * self.zoom + self.offset.1);
        if self.turn != 0.0 {
            let (across, down) = (x - self.pivot.0, y - self.pivot.1);
            x = self.pivot.0 + across * self.cos - down * self.sin;
            y = self.pivot.1 + across * self.sin + down * self.cos;
            degrees -= self.turn.to_degrees();
        }
        Placed { x, y, turn: degrees, scale, color, frame: 0, depth: 0.0 }
    }
}

/// Consecutive rows drawn from one texture.
struct Run {
    texture: u32,
    start: usize,
    end: usize,
}

/// One run as Python lists: destinations, regions, turns, scales, colours.
type RunColumns = (
    Vec<(f64, f64)>,
    Vec<Option<(f64, f64, f64, f64)>>,
    Vec<f64>,
    Vec<(f64, f64)>,
    Vec<Rgba>,
);

/// Rows of images placed and grouped by texture, ready to draw: a table's
/// visible rows, or a pool's live particles.
#[pyclass(module = "pyguara.pyguara_core_rs", frozen)]
pub struct NativeTableRows {
    placed: Vec<Placed>,
    runs: Vec<Run>,
    frames: Vec<Frame>,
    zoom: f64,
}

impl NativeTableRows {
    /// Rows grouped by texture already, each `showing` one of `regions`.
    pub(crate) fn by_texture(
        groups: Vec<(u32, Vec<Placed>)>,
        regions: &[Option<Region>],
        screen: Screen,
    ) -> Self {
        let mut rows = Self { placed: Vec::new(), runs: Vec::new(), frames: Vec::new(), zoom: screen.zoom };
        for (texture, mut placed) in groups {
            let (first, start) = (rows.frames.len() as u32, rows.placed.len());
            rows.frames.extend(regions.iter().map(|&region| Frame {
                texture,
                region,
                width: 0.0,
                height: 0.0,
                offset: (0.0, 0.0),
                rotated: false,
            }));
            placed.iter_mut().for_each(|row| row.frame += first);
            rows.placed.append(&mut placed);
            rows.runs.push(Run { texture, start, end: rows.placed.len() });
        }
        rows
    }

    /// The rows of one run, each with its frame's region.
    #[allow(clippy::type_complexity)]
    pub(crate) fn run(
        &self,
        index: usize,
    ) -> PyResult<impl Iterator<Item = (&Placed, Option<(f64, f64, f64, f64)>)>> {
        let run = self.runs.get(index).ok_or_else(|| {
            PyIndexError::new_err(format!("no run {index}; there are {}", self.runs.len()))
        })?;
        Ok(self.placed[run.start..run.end]
            .iter()
            .map(|placed| (placed, self.frames[placed.frame as usize].region)))
    }

    pub(crate) fn zoom(&self) -> f64 {
        self.zoom
    }
}

#[pymethods]
impl NativeTableRows {
    /// How many rows are drawn.
    fn count(&self) -> usize {
        self.placed.len()
    }

    /// The texture of each run and how many rows it has, in draw order.
    fn runs(&self) -> Vec<(u32, usize)> {
        self.runs.iter().map(|run| (run.texture, run.end - run.start)).collect()
    }

    /// One run as lists, for a renderer that takes no native rows.
    fn columns(&self, run: usize) -> PyResult<RunColumns> {
        let (mut at, mut regions, mut turns, mut scales, mut colors) =
            (Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for (placed, region) in self.run(run)? {
            at.push((placed.x, placed.y));
            regions.push(region);
            turns.push(placed.turn);
            scales.push(placed.scale);
            colors.push(placed.color);
        }
        Ok((at, regions, turns, scales, colors))
    }
}

/// Place a table's visible rows on the screen.
///
/// Each column is one value a row, or two for `position`, `previous` and
/// `scale`, and four for `color`; None stands for a column the table does
/// not have. A row sits at `position`, or between `previous` and it by
/// `alpha`. `rotation` is radians. `frame` indexes `frames`. `view` is the
/// world rectangle to keep, as left, top, right, bottom, or None for all;
/// `camera` is zoom, offset x, offset y, rotation, pivot x, pivot y.
///
/// Rows are grouped by texture, each group in row order. With `y_sort` they
/// are in the order of their drawn y instead, and grouped only where
/// neighbours share a texture.
///
/// Raises:
///     ValueError: For a drawn row whose position, scale or rotation is not
///         finite, or whose frame does not exist.
#[pyfunction]
#[pyo3(signature = (rows, frames, position, previous, rotation, scale, frame, color, flip_x, flip_y, visible, alpha, size, view, camera, y_sort))]
#[allow(clippy::too_many_arguments)]
pub fn place_table_rows(
    python: Python<'_>,
    rows: usize,
    frames: Vec<FrameArguments>,
    position: &Bound<'_, PyAny>,
    previous: Option<&Bound<'_, PyAny>>,
    rotation: Option<&Bound<'_, PyAny>>,
    scale: Option<(Bound<'_, PyAny>, usize)>,
    frame: Option<&Bound<'_, PyAny>>,
    color: Option<&Bound<'_, PyAny>>,
    flip_x: Option<&Bound<'_, PyAny>>,
    flip_y: Option<&Bound<'_, PyAny>>,
    visible: Option<&Bound<'_, PyAny>>,
    alpha: f64,
    size: (f64, f64),
    view: Option<(f64, f64, f64, f64)>,
    camera: (f64, f64, f64, f64, f64, f64),
    y_sort: bool,
) -> PyResult<NativeTableRows> {
    let frames: Vec<Frame> = frames
        .into_iter()
        .map(|(texture, region, width, height, x, y, rotated)| Frame {
            texture,
            region,
            width,
            height,
            offset: (x, y),
            rotated,
        })
        .collect();
    let position = Column::<f64>::of(position, rows, 2, "position")?;
    let previous = Column::<f64>::optional(previous, rows, 2, "previous_position")?;
    let rotation = Column::<f64>::optional(rotation, rows, 1, "rotation")?;
    let scale = scale
        .map(|(given, width)| Column::<f64>::of(&given, rows, width, "scale"))
        .transpose()?;
    let frame = Column::<i64>::optional(frame, rows, 1, "frame")?;
    let color = Column::<u8>::optional(color, rows, 4, "color")?;
    let flip_x = Column::<u8>::optional(flip_x, rows, 1, "flip_x")?;
    let flip_y = Column::<u8>::optional(flip_y, rows, 1, "flip_y")?;
    let visible = Column::<u8>::optional(visible, rows, 1, "visible")?;

    let position = position.values(python)?;
    let previous = previous.as_ref().map(|column| column.values(python)).transpose()?;
    let rotation = rotation.as_ref().map(|column| column.values(python)).transpose()?;
    let scale = scale.as_ref().map(|column| column.values(python)).transpose()?;
    let frame = frame.as_ref().map(|column| column.values(python)).transpose()?;
    let color = color.as_ref().map(|column| column.values(python)).transpose()?;
    let flip_x = flip_x.as_ref().map(|column| column.values(python)).transpose()?;
    let flip_y = flip_y.as_ref().map(|column| column.values(python)).transpose()?;
    let visible = visible.as_ref().map(|column| column.values(python)).transpose()?;

    let screen = Screen::of(camera);
    let set = |column: &Option<Values<'_, u8>>, row: usize, otherwise: bool| {
        column.as_ref().map_or(otherwise, |values| values.at(row, 0) != 0)
    };

    let mut placed: Vec<Placed> = Vec::with_capacity(rows);
    for row in 0..rows {
        if !set(&visible, row, true) {
            continue;
        }
        let index = frame.as_ref().map_or(0, |values| values.at(row, 0));
        let Some(image) = usize::try_from(index).ok().and_then(|at| frames.get(at)) else {
            return Err(PyValueError::new_err(format!(
                "row {row} shows frame {index}, and the view has {}",
                frames.len()
            )));
        };
        let (mut x, mut y) = (position.at(row, 0), position.at(row, 1));
        if let Some(previous) = &previous {
            // `Vector2.lerp`, term for term.
            let (from_x, from_y) = (previous.at(row, 0), previous.at(row, 1));
            x = from_x + (x - from_x) * alpha;
            y = from_y + (y - from_y) * alpha;
        }
        let depth = y;
        let (mut scale_x, mut scale_y) = size;
        if let Some(scale) = &scale {
            scale_x *= scale.at(row, 0);
            scale_y *= scale.at(row, scale.width - 1);
        }
        let turn = rotation.as_ref().map_or(0.0, |values| values.at(row, 0));
        if !(x.is_finite() && y.is_finite() && turn.is_finite() && scale_x.is_finite() && scale_y.is_finite()) {
            return Err(PyValueError::new_err(format!(
                "row {row} cannot be drawn at ({x}, {y}), turned {turn} and scaled ({scale_x}, {scale_y})"
            )));
        }
        if set(&flip_x, row, false) {
            scale_x = -scale_x;
        }
        if set(&flip_y, row, false) {
            scale_y = -scale_y;
        }
        if image.offset != (0.0, 0.0) {
            // A trimmed region's centre, moved as the whole image is.
            let (across, down) = (image.offset.0 * scale_x, image.offset.1 * scale_y);
            let (cos, sin) = (turn.cos(), turn.sin());
            x += across * cos - down * sin;
            y += across * sin + down * cos;
        }
        if let Some((left, top, right, bottom)) = view {
            let reach = (image.width * scale_x).hypot(image.height * scale_y) / 2.0;
            if x + reach < left || x - reach > right || y + reach < top || y - reach > bottom {
                continue;
            }
        }
        let color = color.as_ref().map_or((255, 255, 255, 255), |values| {
            (values.at(row, 0), values.at(row, 1), values.at(row, 2), values.at(row, 3))
        });
        let mut degrees = turn.to_degrees();
        if image.rotated {
            // Turned back, which swaps the way each scale and flip applies.
            degrees -= 90.0;
            (scale_x, scale_y) = (scale_y, scale_x);
        }
        placed.push(Placed {
            frame: index as u32,
            depth,
            ..screen.place((x, y), degrees, (scale_x, scale_y), color)
        });
    }

    let texture_of = |placed: &Placed| frames[placed.frame as usize].texture;
    // Both sorts are stable, so rows that tie keep their order.
    if y_sort {
        placed.sort_by(|a, b| a.depth.partial_cmp(&b.depth).unwrap_or(Ordering::Equal));
    } else if frames.iter().any(|frame| frame.texture != frames[0].texture) {
        placed.sort_by_key(texture_of);
    }
    let mut runs: Vec<Run> = Vec::new();
    for (index, row) in placed.iter().enumerate() {
        let texture = texture_of(row);
        match runs.last_mut() {
            Some(last) if last.texture == texture => last.end = index + 1,
            _ => runs.push(Run { texture, start: index, end: index + 1 }),
        }
    }
    Ok(NativeTableRows { placed, runs, frames, zoom: screen.zoom })
}

/// The most a coordinate may be. Past this a cell number would not fit, and
/// no game is there.
const FARTHEST: f64 = 1e15;

/// Two columns of positions as an array of each coordinate.
fn split(
    python: Python<'_>,
    given: &Bound<'_, PyAny>,
    count: usize,
    what: &str,
) -> PyResult<(Vec<f64>, Vec<f64>)> {
    let column = Column::<f64>::of(given, count, 2, what)?;
    let values = column.values(python)?;
    let (mut xs, mut ys) = (Vec::with_capacity(count), Vec::with_capacity(count));
    for row in 0..count {
        let (x, y) = (values.at(row, 0), values.at(row, 1));
        if !(x.abs() < FARTHEST && y.abs() < FARTHEST) {
            return Err(PyValueError::new_err(format!("{what} {row} is at ({x}, {y})")));
        }
        xs.push(x);
        ys.push(y);
    }
    Ok((xs, ys))
}

/// Points read once, to ask many times which of them are near what.
///
/// The grid over them is built by the first question with enough centres to
/// be worth it, and kept.
#[pyclass(module = "pyguara.pyguara_core_rs")]
pub struct NativePoints {
    xs: Vec<f64>,
    ys: Vec<f64>,
    grid: Grid,
    /// The size of the grid's cells, or 0 before there is one.
    cell: f64,
    near: Vec<u32>,
}

#[pymethods]
impl NativePoints {
    /// Copy `count` points, two `f64` a row.
    ///
    /// Raises:
    ///     ValueError: For a coordinate that is not finite.
    #[new]
    fn new(python: Python<'_>, points: &Bound<'_, PyAny>, count: usize) -> PyResult<Self> {
        let (xs, ys) = split(python, points, count, "point")?;
        Ok(Self { xs, ys, grid: Grid::default(), cell: 0.0, near: Vec::new() })
    }

    /// How many points there are.
    fn __len__(&self) -> usize {
        self.xs.len()
    }

    /// Which points lie within reach of which centres.
    ///
    /// `centres` are two `f64` a row, and `radii` one a centre. A distance
    /// equal to the radius counts. Returns two arrays of `i64` as bytes, the
    /// point and the centre of each pair, ordered by centre and then by
    /// point.
    ///
    /// Raises:
    ///     ValueError: For a coordinate that is not finite, or a radius that
    ///         is negative or not finite.
    fn near<'py>(
        &mut self,
        python: Python<'py>,
        centres: &Bound<'py, PyAny>,
        radii: &Bound<'py, PyAny>,
        count: usize,
    ) -> PyResult<(Bound<'py, PyBytes>, Bound<'py, PyBytes>)> {
        let (centre_x, centre_y) = split(python, centres, count, "centre")?;
        let column = Column::<f64>::of(radii, count, 1, "radius")?;
        let values = column.values(python)?;
        let radii: Vec<f64> = (0..count).map(|row| values.at(row, 0)).collect();
        if let Some(row) = radii.iter().position(|radius| !(radius.is_finite() && *radius >= 0.0)) {
            return Err(PyValueError::new_err(format!("centre {row} has a radius of {}", radii[row])));
        }

        let (mut found, mut of): (Vec<i64>, Vec<i64>) = (Vec::new(), Vec::new());
        if count <= FEW_CENTRES {
            // Measuring every point costs less than indexing them.
            for centre in 0..count {
                let (x, y, reach) = (centre_x[centre], centre_y[centre], radii[centre] * radii[centre]);
                for (point, (at_x, at_y)) in self.xs.iter().zip(&self.ys).enumerate() {
                    let (across, down) = (at_x - x, at_y - y);
                    if across * across + down * down <= reach {
                        found.push(point as i64);
                    }
                }
                of.resize(found.len(), centre as i64);
            }
        } else if !self.xs.is_empty() {
            self.index(&radii);
            for centre in 0..count {
                self.grid.neighbours(
                    centre_x[centre], centre_y[centre], radii[centre], &self.xs, &self.ys, &mut self.near,
                );
                self.near.sort_unstable();
                found.extend(self.near.iter().map(|&point| i64::from(point)));
                of.resize(found.len(), centre as i64);
            }
        }
        Ok((
            PyBytes::new(python, bytemuck::cast_slice(&found)),
            PyBytes::new(python, bytemuck::cast_slice(&of)),
        ))
    }
}

impl NativePoints {
    /// Build the grid, unless the one there suits these radii.
    fn index(&mut self, radii: &[f64]) {
        let widest = radii.iter().copied().fold(0.0, f64::max);
        // Cells the size of a typical radius, and never so small that the
        // widest one spans hundreds of them.
        let mut sorted = radii.to_vec();
        sorted.sort_by(f64::total_cmp);
        let cell = sorted[sorted.len() / 2].max(widest / 16.0).max(1e-3);
        if self.cell < cell / 4.0 || self.cell > cell * 4.0 || self.cell < widest / 16.0 {
            self.grid.build(&self.xs, &self.ys, cell);
            self.cell = cell;
        }
    }
}
