//! Where glyphs are on the GPU: packed on shelves into a few textures.
//!
//! A glyph is put there the first time its font draws it, white, its coverage
//! in alpha, so all the text of a frame is quads from one or two textures.

use std::collections::HashMap;

/// Pixels a side of a page, unless a glyph needs a larger one.
const PAGE: u32 = 1024;

/// Pages kept from one frame to the next: 32 MB of them. A frame that needs
/// more gets them, and the next one starts again with none.
const KEPT_PAGES: usize = 8;

/// Clear pixels right of and below a glyph, so none samples its neighbour.
const GAP: u32 = 1;

struct Shelf {
    top: u32,
    height: u32,
    used: u32,
}

/// Rows of glyphs of about one height, each filled from the left.
struct Shelves {
    size: u32,
    rows: Vec<Shelf>,
}

impl Shelves {
    fn new(size: u32) -> Self {
        Self { size, rows: Vec::new() }
    }

    /// The top-left corner of a free box of this size, now taken.
    fn take(&mut self, width: u32, height: u32) -> Option<(u32, u32)> {
        let (wide, high) = (width + GAP, height + GAP);
        // The lowest shelf it fits on, unless that wastes half of it.
        let shelf = self
            .rows
            .iter_mut()
            .filter(|row| row.height >= high && row.height < 2 * high && row.used + wide <= self.size)
            .min_by_key(|row| row.height);
        if let Some(row) = shelf {
            let at = (row.used, row.top);
            row.used += wide;
            return Some(at);
        }
        let top = self.rows.last().map_or(0, |row| row.top + row.height);
        if wide > self.size || top + high > self.size {
            return None;
        }
        self.rows.push(Shelf { top, height: high, used: wide });
        Some((0, top))
    }
}

/// A glyph's place: which texture, and its top-left corner there.
#[derive(Clone, Copy)]
pub(super) struct Place {
    pub(super) texture: u32,
    /// Pixels a side of that texture.
    pub(super) size: u32,
    pub(super) x: u32,
    pub(super) y: u32,
}

#[derive(Default)]
pub(super) struct Atlas {
    pages: Vec<(u32, Shelves)>,
    /// By font and character.
    places: HashMap<(u64, char), Place>,
}

impl Atlas {
    pub(super) fn find(&self, font: u64, character: char) -> Option<Place> {
        self.places.get(&(font, character)).copied()
    }

    /// Room for a glyph on the pages there are.
    pub(super) fn take(&mut self, font: u64, character: char, width: u32, height: u32) -> Option<Place> {
        // The last page first: the others are about full.
        for (texture, shelves) in self.pages.iter_mut().rev() {
            if let Some((x, y)) = shelves.take(width, height) {
                let place = Place { texture: *texture, size: shelves.size, x, y };
                self.places.insert((font, character), place);
                return Some(place);
            }
        }
        None
    }

    /// Pixels a side of a page that has room for a glyph of this size.
    pub(super) fn page_for(width: u32, height: u32) -> u32 {
        PAGE.max(width.max(height) + GAP)
    }

    pub(super) fn add_page(&mut self, texture: u32, size: u32) {
        self.pages.push((texture, Shelves::new(size)));
    }

    /// The pages to free, if there are too many to keep. Every glyph is then
    /// packed again when it is next drawn.
    pub(super) fn overflow(&mut self) -> Vec<u32> {
        if self.pages.len() <= KEPT_PAGES {
            return Vec::new();
        }
        self.places.clear();
        self.pages.drain(..).map(|(texture, _)| texture).collect()
    }

    /// Whether a texture is one of its pages.
    pub(super) fn owns(&self, texture: u32) -> bool {
        self.pages.iter().any(|(page, _)| *page == texture)
    }
}

#[cfg(test)]
mod tests {
    use super::{GAP, PAGE, Shelves};

    #[test]
    fn boxes_never_overlap_nor_leave_the_page() {
        let mut shelves = Shelves::new(256);
        let mut taken: Vec<(u32, u32, u32, u32)> = Vec::new();
        for index in 0u32.. {
            let (width, height) = (3 + index * 7 % 23, 4 + index * 5 % 19);
            let Some((x, y)) = shelves.take(width, height) else { break };
            assert!(x + width <= 256 && y + height <= 256);
            for &(left, top, wide, high) in &taken {
                let apart = x >= left + wide + GAP
                    || left >= x + width + GAP
                    || y >= top + high + GAP
                    || top >= y + height + GAP;
                assert!(apart, "({x}, {y}) is on ({left}, {top})");
            }
            taken.push((x, y, width, height));
        }
        let area: u32 = taken.iter().map(|(_, _, width, height)| width * height).sum();
        assert!(area * 2 > 256 * 256, "only {area} pixels of it are used");
    }

    #[test]
    fn a_tall_shelf_is_not_wasted_on_a_small_box() {
        let mut shelves = Shelves::new(PAGE);
        assert_eq!(shelves.take(50, 100), Some((0, 0)));
        assert_eq!(shelves.take(5, 10), Some((0, 100 + GAP)));
        assert_eq!(shelves.take(50, 90), Some((50 + GAP, 0)));
    }

    #[test]
    fn what_does_not_fit_is_refused() {
        assert_eq!(Shelves::new(64).take(64, 10), None);
        assert_eq!(Shelves::new(64).take(63, 63), Some((0, 0)));
    }
}
