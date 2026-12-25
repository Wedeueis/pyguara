//! What light reaches: how far each light sees, by angle.
//!
//! One row a light, one column an angle. The light shader compares a pixel's
//! distance with the column its direction falls in.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rayon::prelude::*;

use std::f32::consts::{PI, TAU};
use std::sync::{Arc, Mutex, PoisonError};

/// Floats a point, an outline and a light take in the packed input.
const POINT: usize = 2;
const OUTLINE: usize = 4;
const LIGHT: usize = 3;

/// Lights times outlines from which the rows are shared out among threads:
/// for less, handing them out costs more than it saves.
const SHARED_WORK: usize = 10_000;

type Directions = Arc<[(f32, f32)]>;

/// The cosine and sine of each column's middle, kept from the last call.
fn directions(columns: usize) -> Directions {
    static KEPT: Mutex<Option<Directions>> = Mutex::new(None);
    let mut kept = KEPT.lock().unwrap_or_else(PoisonError::into_inner);
    match &*kept {
        Some(found) if found.len() == columns => found.clone(),
        _ => {
            let made: Directions = (0..columns)
                .map(|column| {
                    let angle = (column as f32 + 0.5) * TAU / columns as f32;
                    (angle.cos(), angle.sin())
                })
                .collect();
            *kept = Some(made.clone());
            made
        }
    }
}

fn floats(data: &[u8], columns: usize, what: &str) -> PyResult<Vec<f32>> {
    if !data.len().is_multiple_of(columns * 4) {
        return Err(PyValueError::new_err(format!(
            "{what} are rows of {columns} floats; {} bytes is not a whole number of them",
            data.len()
        )));
    }
    let values: Vec<f32> = data
        .as_chunks::<4>()
        .0
        .iter()
        .map(|&bytes| f32::from_le_bytes(bytes))
        .collect();
    if values.iter().any(|v| !v.is_finite()) {
        return Err(PyValueError::new_err(format!("{what} must be finite numbers")));
    }
    Ok(values)
}

struct Outline {
    first: usize,
    count: usize,
    closed: bool,
    reach: f32,
    /// Twice the signed area; its sign says which way round the points go.
    area: f32,
    bounds: [f32; 4],
}

fn point(points: &[f32], index: usize) -> (f32, f32) {
    (points[index * POINT], points[index * POINT + 1])
}

fn read_outlines(rows: &[f32], points: &[f32]) -> PyResult<Vec<Outline>> {
    let held = points.len() / POINT;
    rows.as_chunks::<OUTLINE>()
        .0
        .iter()
        .map(|row| {
            let (first, count) = (row[0] as usize, row[1] as usize);
            if row[0] < 0.0 || count < 2 || first + count > held {
                return Err(PyValueError::new_err(format!(
                    "an outline of {} points from {} does not fit the {held} given",
                    row[1], row[0]
                )));
            }
            let mut area = 0.0;
            let mut bounds = [f32::MAX, f32::MAX, f32::MIN, f32::MIN];
            for index in 0..count {
                let (x, y) = point(points, first + index);
                let (next_x, next_y) = point(points, first + (index + 1) % count);
                area += x * next_y - next_x * y;
                bounds = [bounds[0].min(x), bounds[1].min(y), bounds[2].max(x), bounds[3].max(y)];
            }
            Ok(Outline { first, count, closed: row[2] != 0.0, reach: row[3].max(0.0), area, bounds })
        })
        .collect()
}

/// Whether an outline holds a point: a ray to the right crosses it oddly.
fn holds(outline: &Outline, points: &[f32], x: f32, y: f32) -> bool {
    let mut inside = false;
    for index in 0..outline.count {
        let (ax, ay) = point(points, outline.first + index);
        let (bx, by) = point(points, outline.first + (index + 1) % outline.count);
        if (ay > y) != (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax {
            inside = !inside;
        }
    }
    inside
}

/// Bring every column an edge covers down to the edge's distance, or to a line
/// `depth` behind it.
fn shade(row: &mut [f32], directions: &[(f32, f32)], a: (f32, f32), b: (f32, f32), depth: f32) {
    let columns = row.len() as f32;
    let step = TAU / columns;
    let mut from = a.1.atan2(a.0);
    let mut turn = b.1.atan2(b.0) - from;
    if turn > PI {
        turn -= TAU;
    } else if turn < -PI {
        turn += TAU;
    }
    if turn < 0.0 {
        from += turn;
        turn = -turn;
    }
    let (edge_x, edge_y) = (b.0 - a.0, b.1 - a.1);
    let across = a.0 * edge_y - a.1 * edge_x;
    let deeper = depth * edge_x.hypot(edge_y);
    let first = (from / step - 0.5).ceil() as i64;
    let last = ((from + turn) / step - 0.5).floor() as i64;
    let mut column = first.rem_euclid(row.len() as i64) as usize;
    for _ in first..=last {
        let here = column;
        column = if here + 1 == row.len() { 0 } else { here + 1 };
        let (x, y) = directions[here];
        let facing = x * edge_y - y * edge_x;
        if facing == 0.0 {
            continue;
        }
        let distance = across / facing;
        if distance >= 0.0 {
            row[here] = row[here].min(distance + deeper / facing.abs());
        }
    }
}

/// One light's row of pixels, or None when nothing is in its way.
fn reach(light: &[f32], outlines: &[Outline], points: &[f32], directions: &[(f32, f32)]) -> Option<Vec<u8>> {
    let (x, y, radius) = (light[0], light[1], light[2]);
    let mut row = Vec::new();
    for outline in outlines {
        let [left, top, right, bottom] = outline.bounds;
        let (away_x, away_y) = (x - x.clamp(left, right), y - y.clamp(top, bottom));
        if away_x * away_x + away_y * away_y >= radius * radius {
            continue;
        }
        if outline.closed && holds(outline, points, x, y) {
            continue;
        }
        if row.is_empty() {
            row = vec![f32::MAX; directions.len()];
        }
        let edges = if outline.closed { outline.count } else { outline.count - 1 };
        for index in 0..edges {
            let a = point(points, outline.first + index);
            let b = point(points, outline.first + (index + 1) % outline.count);
            let (a, b) = ((a.0 - x, a.1 - y), (b.0 - x, b.1 - y));
            // The light is on the outer side of a near edge, so light goes
            // a little way in; it never comes out past the far one.
            let near = (a.0 * b.1 - b.0 * a.1) * outline.area < 0.0;
            let depth = if outline.closed && near { outline.reach } else { 0.0 };
            shade(&mut row, directions, a, b, depth);
        }
    }
    if row.is_empty() {
        return None;
    }
    let mut pixels = Vec::with_capacity(row.len() * 4);
    for distance in row {
        let level = ((distance / radius).clamp(0.0, 1.0) * 65535.0).round() as u16;
        let [high, low] = level.to_be_bytes();
        pixels.extend_from_slice(&[high, low, 0, 255]);
    }
    Some(pixels)
}

/// How far each light reaches in every direction.
///
/// All positions are in one space, y down; angles run clockwise from +x.
///
/// Args:
///     points: float32 rows of x, y.
///     outlines: float32 rows of first point, point count, closed, reach.
///         A closed outline is lit for `reach` past its near side, and does
///         not block a light inside it.
///     lights: float32 rows of x, y, radius.
///     columns: How many directions to look in.
///
/// Returns:
///     `(pixels, rows)`. `pixels` is RGBA, `columns` wide, a row for each
///     light something blocks: the distance over the radius, 0 to 1, in 16
///     bits, high byte in red and low in green. `rows` has, for each light,
///     its row or -1.
#[pyfunction]
pub fn light_reach<'py>(
    py: Python<'py>,
    points: &[u8],
    outlines: &[u8],
    lights: &[u8],
    columns: usize,
) -> PyResult<(Bound<'py, PyBytes>, Vec<i32>)> {
    if !(8..=8192).contains(&columns) {
        return Err(PyValueError::new_err(format!("columns is 8 to 8192, not {columns}")));
    }
    let (found, pixels) = py.detach(|| -> PyResult<_> {
        let points = floats(points, POINT, "points")?;
        let outlines = read_outlines(&floats(outlines, OUTLINE, "outlines")?, &points)?;
        let lights = floats(lights, LIGHT, "lights")?;
        let directions = directions(columns);
        let row = |light: &[f32; LIGHT]| reach(light, &outlines, &points, &directions);
        let found: Vec<Option<Vec<u8>>> = if lights.len() / LIGHT * outlines.len() < SHARED_WORK {
            lights.as_chunks().0.iter().map(row).collect()
        } else {
            lights.as_chunks().0.par_iter().map(row).collect()
        };
        let pixels = found.iter().flatten().map(Vec::as_slice).collect::<Vec<_>>().concat();
        Ok((found, pixels))
    })?;
    let mut next = 0;
    let rows = found
        .iter()
        .map(|row| match row {
            Some(_) => {
                next += 1;
                next - 1
            }
            None => -1,
        })
        .collect();
    Ok((PyBytes::new(py, &pixels), rows))
}
