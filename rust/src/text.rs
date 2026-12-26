//! Text, rasterised for the wgpu backend: what `pygame.font` did on that path.
//!
//! **Layout follows SDL_ttf**, which is what `pygame.font` is, so a string is
//! the same size on both renderers and a UI laid out on one fits on the
//! other: a size is pixels per em (SDL asks FreeType for 72 dpi, where a
//! point is a pixel), ascent and descent are rounded outwards, a string is
//! `ascent - descent` tall, and the line advance is the font's own. Pen
//! positions carry kerning.
//!
//! **Glyphs are hinted as FreeType hints them**: skrifa runs the font's own
//! TrueType instructions (its `fpgm`/`prep` programs) in FreeType's v40
//! normal mode, which snaps stems to the pixel grid and can widen an
//! advance -- Liberation Sans bold at 27 px turns a 16.49-pixel advance into
//! 17. The hinted outline is then filled by area coverage. What remains
//! different from FreeType is the coverage rasteriser's arithmetic, a shade
//! on an edge pixel; the tests bound it.
//!
//! The default faces are Liberation Sans 2.1.5 (SIL OFL), embedded from
//! `pyguara/graphics/fonts/` -- the same files the pygame renderer opens, so
//! the two backends draw one typeface.

use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, OnceLock};

use ab_glyph_rasterizer::{Rasterizer, point};
use pyo3::exceptions::{PyOSError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use skrifa::instance::{LocationRef, Size};
use skrifa::outline::{DrawSettings, HintingInstance, HintingOptions, OutlinePen};
use skrifa::raw::TableProvider;
use skrifa::raw::tables::kern::SubtableKind;
use skrifa::{FontRef, GlyphId, MetadataProvider};

const REGULAR: &[u8] = include_bytes!("../../pyguara/graphics/fonts/LiberationSans-Regular.ttf");
const BOLD: &[u8] = include_bytes!("../../pyguara/graphics/fonts/LiberationSans-Bold.ttf");
const ITALIC: &[u8] = include_bytes!("../../pyguara/graphics/fonts/LiberationSans-Italic.ttf");
const BOLD_ITALIC: &[u8] = include_bytes!("../../pyguara/graphics/fonts/LiberationSans-BoldItalic.ttf");

/// The four default faces' bytes, shared by every size made of them.
fn defaults() -> &'static [Arc<[u8]>; 4] {
    static FACES: OnceLock<[Arc<[u8]>; 4]> = OnceLock::new();
    FACES.get_or_init(|| [REGULAR, BOLD, ITALIC, BOLD_ITALIC].map(Arc::from))
}

/// What a glyph looks like, worked out only when it is first drawn: a string
/// that is only measured needs its box.
#[derive(Default)]
enum Ink {
    /// Nothing to draw, as for a space.
    #[default]
    None,
    Outline(Path),
    Coverage(Vec<u8>),
}

/// A glyph of a string, where it goes: pixels from the string's top left.
pub(crate) struct Placed {
    pub(crate) x: i32,
    pub(crate) y: i32,
    pub(crate) width: u32,
    pub(crate) height: u32,
    /// Rows of the bitmap above the string's top, which are not drawn.
    pub(crate) skipped: u32,
}

/// One glyph at one size, hinted: where its bitmap sits and what it covers.
#[derive(Default)]
struct Glyph {
    /// The bitmap's left edge, from the pen.
    xmin: i32,
    /// The bitmap's bottom edge, above the baseline.
    ymin: i32,
    width: usize,
    height: usize,
    /// The hinted advance, whole pixels.
    advance: f32,
    ink: Ink,
    /// Which face drew it: 0 the font's own, then its fallbacks in order.
    face: usize,
}

/// One path command, in pixels, y up.
enum Segment {
    Move(f32, f32),
    Line(f32, f32),
    Quad(f32, f32, f32, f32),
    Cubic(f32, f32, f32, f32, f32, f32),
    Close,
}

/// Collects a hinted outline, and the box around every point of it --
/// control points included, which is how FreeType sizes a glyph's bitmap.
#[derive(Default)]
struct Path {
    segments: Vec<Segment>,
    min: (f32, f32),
    max: (f32, f32),
    any: bool,
}

impl Path {
    fn see(&mut self, x: f32, y: f32) {
        if self.any {
            self.min = (self.min.0.min(x), self.min.1.min(y));
            self.max = (self.max.0.max(x), self.max.1.max(y));
        } else {
            (self.min, self.max, self.any) = ((x, y), (x, y), true);
        }
    }
}

impl OutlinePen for Path {
    fn move_to(&mut self, x: f32, y: f32) {
        self.see(x, y);
        self.segments.push(Segment::Move(x, y));
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.see(x, y);
        self.segments.push(Segment::Line(x, y));
    }
    fn quad_to(&mut self, cx: f32, cy: f32, x: f32, y: f32) {
        self.see(cx, cy);
        self.see(x, y);
        self.segments.push(Segment::Quad(cx, cy, x, y));
    }
    fn curve_to(&mut self, cx0: f32, cy0: f32, cx1: f32, cy1: f32, x: f32, y: f32) {
        self.see(cx0, cy0);
        self.see(cx1, cy1);
        self.see(x, y);
        self.segments.push(Segment::Cubic(cx0, cy0, cx1, cy1, x, y));
    }
    fn close(&mut self) {
        self.segments.push(Segment::Close);
    }
}

/// Fill a path by area coverage into a `width` x `height` bitmap whose
/// bottom-left corner is at `(left, bottom)` in the path's pixels.
fn rasterise(path: &Path, left: f32, bottom: f32, width: usize, height: usize) -> Vec<u8> {
    let mut raster = Rasterizer::new(width, height);
    let at = |x: f32, y: f32| point(x - left, height as f32 - (y - bottom));
    let (mut start, mut pen) = ((0.0, 0.0), (0.0, 0.0));
    for segment in &path.segments {
        match *segment {
            Segment::Move(x, y) => {
                if pen != start {
                    raster.draw_line(at(pen.0, pen.1), at(start.0, start.1));
                }
                (start, pen) = ((x, y), (x, y));
            }
            Segment::Line(x, y) => {
                raster.draw_line(at(pen.0, pen.1), at(x, y));
                pen = (x, y);
            }
            Segment::Quad(cx, cy, x, y) => {
                raster.draw_quad(at(pen.0, pen.1), at(cx, cy), at(x, y));
                pen = (x, y);
            }
            Segment::Cubic(cx0, cy0, cx1, cy1, x, y) => {
                raster.draw_cubic(at(pen.0, pen.1), at(cx0, cy0), at(cx1, cy1), at(x, y));
                pen = (x, y);
            }
            Segment::Close => {
                if pen != start {
                    raster.draw_line(at(pen.0, pen.1), at(start.0, start.1));
                }
                pen = start;
            }
        }
    }
    if pen != start {
        raster.draw_line(at(pen.0, pen.1), at(start.0, start.1));
    }
    let mut coverage = vec![0u8; width * height];
    raster.for_each_pixel(|index, alpha| {
        coverage[index] = (alpha.clamp(0.0, 1.0) * 255.0).round() as u8;
    });
    coverage
}

/// A face at one size.
///
/// Rasterised glyphs are cached, so a HUD redrawing the same digits costs a
/// lookup per character.
/// A font file's bytes, read once and shared by every size made of it.
///
/// A fallback face for CJK is tens of megabytes; a `NativeFont` per size
/// holds a reference to these bytes rather than a copy.
#[pyclass(frozen)]
pub struct NativeFace {
    data: Arc<[u8]>,
    index: u32,
}

#[pymethods]
impl NativeFace {
    /// A face from a font file's bytes.
    ///
    /// Args:
    ///     data: The contents of a `.ttf`, `.otf`, `.ttc` or `.otc`.
    ///     index: Which face of a collection; 0 for a single font.
    ///
    /// Raises:
    ///     OSError: If the bytes are not a font, or the collection has no
    ///         such face.
    #[new]
    #[pyo3(signature = (data, index = 0))]
    fn new(data: &[u8], index: u32) -> PyResult<Self> {
        FontRef::from_index(data, index).map_err(|error| PyOSError::new_err(format!("not a font: {error}")))?;
        Ok(Self { data: Arc::from(data), index })
    }

    /// The engine's default face for a style.
    #[staticmethod]
    #[pyo3(signature = (bold = false, italic = false))]
    fn default(bold: bool, italic: bool) -> Self {
        let index = usize::from(bold) | (usize::from(italic) << 1);
        Self { data: defaults()[index].clone(), index: 0 }
    }

    /// For each character, whether this face has a glyph for it.
    fn covers(&self, text: &str) -> Vec<bool> {
        let font = FontRef::from_index(&self.data, self.index).expect("checked when the face was made");
        let charmap = font.charmap();
        text.chars().map(|character| charmap.map(character).is_some()).collect()
    }
}

/// One face at one size: what a glyph is drawn from.
struct Face {
    data: Arc<[u8]>,
    index: u32,
    hinting: HintingInstance,
}

impl Face {
    fn font(&self) -> FontRef<'_> {
        FontRef::from_index(&self.data, self.index).expect("checked when the face was made")
    }

    fn at(data: Arc<[u8]>, index: u32, px: f32) -> PyResult<Self> {
        let font =
            FontRef::from_index(&data, index).map_err(|error| PyOSError::new_err(format!("not a font: {error}")))?;
        let hinting = HintingInstance::new(
            &font.outline_glyphs(),
            Size::new(px),
            LocationRef::default(),
            HintingOptions::default(),
        )
        .map_err(|error| PyOSError::new_err(format!("the font cannot be hinted: {error}")))?;
        Ok(Self { data, index, hinting })
    }
}

/// How many glyphs a font keeps: more than any one language's text is written
/// in at a time.
const GLYPH_LIMIT: usize = 4096;

/// How many pairs of characters a font keeps the kerning of.
const KERNING_LIMIT: usize = 16_384;

/// Tells apart what each font rasterises, for those that keep it elsewhere.
fn next_id() -> u64 {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    NEXT.fetch_add(1, Ordering::Relaxed)
}

#[pyclass(unsendable)]
pub struct NativeFont {
    /// Unlike any other font's, and new whenever the faces change.
    id: u64,
    /// The font's own face first, then its fallbacks in order.
    faces: Vec<Face>,
    px: f32,
    /// Font units to pixels, for kerning.
    scale: f32,
    ascent: i32,
    descent: i32,
    line: i32,
    glyphs: HashMap<char, Glyph>,
    kerning: HashMap<(char, char), f32>,
}

impl NativeFont {
    fn font(&self) -> FontRef<'_> {
        self.faces[0].font()
    }

    fn at(data: Arc<[u8]>, size: u32) -> PyResult<Self> {
        if size == 0 {
            return Err(PyValueError::new_err("a font size must be at least 1"));
        }
        let px = size as f32;
        let face = Face::at(data, 0, px)?;
        let font = face.font();
        let metrics = font.metrics(Size::new(px), LocationRef::default());
        // SDL_ttf's FT_CEIL on the ascent; the height is the whole extent
        // rounded up once, not the two halves each rounded: `ascent -
        // descent` below is what `TTF_FontHeight` returns.
        let ascent = metrics.ascent.ceil() as i32;
        let descent = ascent - (metrics.ascent - metrics.descent).ceil() as i32;
        let line = (metrics.ascent - metrics.descent + metrics.leading).ceil() as i32;
        let scale = px / f32::from(metrics.units_per_em.max(1));
        Ok(Self {
            id: next_id(),
            faces: vec![face],
            px,
            scale,
            ascent,
            descent,
            line,
            glyphs: HashMap::new(),
            kerning: HashMap::new(),
        })
    }

    fn glyph_id(&self, character: char) -> GlyphId {
        self.font().charmap().map(character).unwrap_or_default()
    }

    /// The first face with a glyph for `character`, and that glyph; the
    /// font's own `.notdef` box when none has one.
    fn face_for(&self, character: char) -> (usize, GlyphId) {
        for (index, face) in self.faces.iter().enumerate() {
            if let Some(id) = face.font().charmap().map(character) {
                return (index, id);
            }
        }
        (0, GlyphId::default())
    }

    fn measure_glyph(&self, character: char) -> Glyph {
        let (face_index, id) = self.face_for(character);
        let face = &self.faces[face_index];
        let font = face.font();
        let advance_unhinted = font
            .glyph_metrics(Size::new(self.px), LocationRef::default())
            .advance_width(id)
            .unwrap_or(0.0);
        let Some(outline) = font.outline_glyphs().get(id) else {
            return Glyph { advance: advance_unhinted.round(), face: face_index, ..Glyph::default() };
        };
        let mut path = Path::default();
        let adjusted = outline.draw(DrawSettings::hinted(&face.hinting, false), &mut path).ok();
        let advance = adjusted
            .and_then(|metrics| metrics.advance_width)
            .unwrap_or(advance_unhinted)
            .round();
        if !path.any {
            return Glyph { advance, face: face_index, ..Glyph::default() };
        }
        let (left, bottom) = (path.min.0.floor(), path.min.1.floor());
        let (right, top) = (path.max.0.ceil(), path.max.1.ceil());
        let (width, height) = ((right - left) as usize, (top - bottom) as usize);
        if width == 0 || height == 0 {
            return Glyph { advance, face: face_index, ..Glyph::default() };
        }
        Glyph {
            xmin: left as i32,
            ymin: bottom as i32,
            width,
            height,
            advance,
            ink: Ink::Outline(path),
            face: face_index,
        }
    }

    fn glyph(&mut self, character: char) -> &Glyph {
        if !self.glyphs.contains_key(&character) {
            if self.glyphs.len() >= GLYPH_LIMIT {
                self.glyphs.clear();
            }
            let made = self.measure_glyph(character);
            self.glyphs.insert(character, made);
        }
        &self.glyphs[&character]
    }

    /// Which font this is, for keeping its glyphs by.
    pub(crate) fn id(&self) -> u64 {
        self.id
    }

    /// A glyph's size and its coverage, top row first.
    pub(crate) fn coverage(&mut self, character: char) -> (u32, u32, &[u8]) {
        self.glyph(character);
        let Some(glyph) = self.glyphs.get_mut(&character) else {
            unreachable!("the glyph was just measured");
        };
        if let Ink::Outline(path) = &glyph.ink {
            // The box starts at the outline's lowest corner, in whole pixels.
            let (left, bottom) = (glyph.xmin as f32, glyph.ymin as f32);
            glyph.ink = Ink::Coverage(rasterise(path, left, bottom, glyph.width, glyph.height));
        }
        let drawn: &[u8] = match &glyph.ink {
            Ink::Coverage(coverage) => coverage,
            _ => &[],
        };
        (glyph.width as u32, glyph.height as u32, drawn)
    }

    /// Where each glyph of a string that has pixels goes.
    pub(crate) fn placed(&mut self, text: &str) -> Vec<(char, Placed)> {
        let (places, left, _) = self.layout(text);
        let ascent = self.ascent;
        places
            .into_iter()
            .filter_map(|(character, x)| {
                let glyph = self.glyph(character);
                // `ymin` is the bitmap's bottom edge above the baseline.
                let top = ascent - (glyph.ymin + glyph.height as i32);
                let bottom = top + glyph.height as i32;
                if glyph.width == 0 || bottom <= top.max(0) {
                    return None;
                }
                let placed = Placed {
                    x: x - left,
                    y: top.max(0),
                    width: glyph.width as u32,
                    height: (bottom - top.max(0)) as u32,
                    skipped: (-top).max(0) as u32,
                };
                Some((character, placed))
            })
            .collect()
    }

    /// Kerning between two characters, in pixels.
    fn kerning(&mut self, left: char, right: char) -> f32 {
        if let Some(&known) = self.kerning.get(&(left, right)) {
            return known;
        }
        if self.kerning.len() >= KERNING_LIMIT {
            self.kerning.clear();
        }
        let found = self.read_kerning(left, right);
        self.kerning.insert((left, right), found);
        found
    }

    /// Kerning between two characters, from the `kern` table.
    fn read_kerning(&mut self, left: char, right: char) -> f32 {
        // Kerning pairs are per face: none across a change of face.
        if self.glyph(left).face != 0 || self.glyph(right).face != 0 {
            return 0.0;
        }
        let (left, right) = (self.glyph_id(left), self.glyph_id(right));
        let font = self.font();
        let Ok(kern) = font.kern() else {
            return 0.0;
        };
        let mut total = 0;
        for subtable in kern.subtables().flatten() {
            if !subtable.is_horizontal() {
                continue;
            }
            if let Ok(SubtableKind::Format0(pairs)) = subtable.kind() {
                total += pairs.kerning(left, right).unwrap_or(0);
            }
        }
        total as f32 * self.scale
    }

    /// Lay a string out: each glyph's left edge on the pen, and the extent.
    ///
    /// Returns the glyphs' left edges, the leftmost pixel (negative when a
    /// glyph overhangs the start, as an italic can) and the rightmost.
    fn layout(&mut self, text: &str) -> (Vec<(char, i32)>, i32, i32) {
        let mut placed = Vec::with_capacity(text.len());
        let mut pen = 0.0f32;
        let mut previous: Option<char> = None;
        let (mut left, mut right) = (0i32, 0i32);
        for character in text.chars() {
            if let Some(before) = previous {
                pen += self.kerning(before, character);
            }
            let origin = pen.floor() as i32;
            let glyph = self.glyph(character);
            let (xmin, width, advance) = (glyph.xmin, glyph.width, glyph.advance);
            let x = origin + xmin;
            if width > 0 {
                left = left.min(x);
                right = right.max(x + width as i32);
            }
            placed.push((character, x));
            // A hinted advance is whole pixels; kerning stays fractional,
            // as HarfBuzz positions it.
            pen += advance;
            previous = Some(character);
        }
        right = right.max(pen.floor() as i32);
        (placed, left, right)
    }

    /// How many rows a string needs: the font's height, or more when a glyph
    /// reaches below it, as a hinted `g` does at some sizes. SDL_ttf makes
    /// its surfaces taller for the same reason.
    fn extent(&mut self, text: &str) -> i32 {
        let deepest = text.chars().map(|character| self.ascent - self.glyph(character).ymin).max();
        self.height().max(deepest.unwrap_or(0))
    }
}

#[pymethods]
impl NativeFont {
    /// The engine's default face at a size.
    ///
    /// Args:
    ///     size: Pixels per em, as a `pygame.font` size.
    ///     bold: The bold face.
    ///     italic: The italic face.
    #[new]
    #[pyo3(signature = (size, bold=false, italic=false))]
    fn new(size: u32, bold: bool, italic: bool) -> PyResult<Self> {
        let index = usize::from(bold) | (usize::from(italic) << 1);
        Self::at(defaults()[index].clone(), size)
    }

    /// A face from a font file's bytes, at a size.
    ///
    /// Args:
    ///     data: The contents of a `.ttf` or `.otf`.
    ///     size: Pixels per em.
    ///
    /// Raises:
    ///     OSError: If the bytes are not a font.
    #[staticmethod]
    fn from_bytes(data: &[u8], size: u32) -> PyResult<Self> {
        Self::at(Arc::from(data), size)
    }

    /// Faces to draw a character from when this font has no glyph for it.
    ///
    /// Tried in order; the first with a glyph draws it. Line metrics stay
    /// this font's own, so a string's height does not change with the
    /// characters in it. Replaces any earlier fallbacks.
    ///
    /// Raises:
    ///     OSError: If a face cannot be hinted at this size.
    fn set_fallbacks(&mut self, faces: Vec<PyRef<'_, NativeFace>>) -> PyResult<()> {
        let mut built = Vec::with_capacity(faces.len());
        for face in &faces {
            built.push(Face::at(face.data.clone(), face.index, self.px)?);
        }
        self.faces.truncate(1);
        self.faces.extend(built);
        self.glyphs.clear();
        self.kerning.clear();
        self.id = next_id();
        Ok(())
    }

    /// For each character, which face draws it: 0 this font, then each
    /// fallback in order.
    fn faces_used(&mut self, text: &str) -> Vec<usize> {
        text.chars().map(|character| self.glyph(character).face).collect()
    }

    /// The pixel height of any string: ascent minus descent.
    #[getter]
    fn height(&self) -> i32 {
        self.ascent - self.descent
    }

    /// The distance from one baseline to the next, leading included.
    #[getter]
    fn line_height(&self) -> i32 {
        self.line
    }

    /// The baseline's distance below the top of a rendered string.
    #[getter]
    fn ascent(&self) -> i32 {
        self.ascent
    }

    /// Each character's hinted metrics, for checking layout against
    /// another rasteriser: `(xmin, width, advance, kerning before it)`.
    fn glyph_metrics(&mut self, text: &str) -> Vec<(i32, usize, f32, f32)> {
        let mut out = Vec::new();
        let mut previous: Option<char> = None;
        for character in text.chars() {
            let kern = previous.map_or(0.0, |before| self.kerning(before, character));
            let glyph = self.glyph(character);
            out.push((glyph.xmin, glyph.width, glyph.advance, kern));
            previous = Some(character);
        }
        out
    }

    /// The size `render` would make, without rasterising anything new.
    fn size(&mut self, text: &str) -> (i32, i32) {
        let (_, left, right) = self.layout(text);
        (right - left, self.extent(text))
    }

    /// Rasterise a string, white, its coverage in the alpha channel.
    ///
    /// Returns:
    ///     `(pixels, width, height)`: RGBA, top row first. The width is 0
    ///     for a string with nothing to draw.
    fn render<'py>(&mut self, py: Python<'py>, text: &str) -> (Bound<'py, PyBytes>, i32, i32) {
        let (width, height) = self.size(text);
        if width <= 0 || height <= 0 {
            return (PyBytes::new(py, &[]), 0, height.max(0));
        }
        let width_u = width as usize;
        let mut alpha = vec![0u8; width_u * height as usize];
        for (character, place) in self.placed(text) {
            let (_, _, coverage) = self.coverage(character);
            let wide = place.width as usize;
            for row in 0..place.height as usize {
                let from = (row + place.skipped as usize) * wide;
                let to = (row + place.y as usize) * width_u + place.x as usize;
                for (drawn, &over) in alpha[to..to + wide].iter_mut().zip(&coverage[from..from + wide]) {
                    // Overlapping glyphs keep the stronger coverage, as
                    // SDL_ttf's blended renderer does.
                    *drawn = (*drawn).max(over);
                }
            }
        }
        let mut pixels = Vec::with_capacity(alpha.len() * 4);
        for value in alpha {
            pixels.extend_from_slice(&[255, 255, 255, value]);
        }
        (PyBytes::new(py, &pixels), width, height)
    }
}

#[cfg(test)]
mod tests {
    use super::{Ink, NativeFont};

    #[test]
    fn measuring_draws_nothing_and_drawing_does_it_once() {
        let mut font = NativeFont::new(20, false, false).expect("the default face opens");
        assert!(font.size("Ag").0 > 0);
        assert!(font.glyphs.values().all(|glyph| matches!(glyph.ink, Ink::Outline(_))));

        let (width, height, coverage) = font.coverage('A');
        assert_eq!(coverage.len() as u32, width * height);
        assert!(matches!(font.glyphs[&'A'].ink, Ink::Coverage(_)));
        assert!(matches!(font.glyphs[&'g'].ink, Ink::Outline(_)));
    }
}
