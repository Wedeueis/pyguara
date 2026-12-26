//! Where glyphs are on the GPU: packed on shelves into a few textures.
//!
//! A glyph is put there the first time its font draws it, white, its coverage
//! in alpha, so all the text of a frame is quads from one or two textures.

use std::collections::HashMap;

/// Pixels a side of a page, unless a glyph needs a larger one.
const PAGE: u32 = 1024;

/// Pages kept from one frame to the next, 32 MB of them, whether or not
/// anything is drawn from them. A frame that draws from more keeps those too.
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

struct Page {
    texture: u32,
    shelves: Shelves,
    /// The last frame something was drawn from it.
    drawn: u64,
}

pub(super) struct Atlas {
    pages: Vec<Page>,
    /// By font and character.
    places: HashMap<(u64, char), Place>,
    frame: u64,
    /// More pages than this, all in use, are packed again: most of what is on
    /// them may be long unused.
    most: usize,
}

impl Default for Atlas {
    fn default() -> Self {
        Self { pages: Vec::new(), places: HashMap::new(), frame: 0, most: 2 * KEPT_PAGES }
    }
}

impl Atlas {
    /// Where a glyph is, to draw it this frame.
    pub(super) fn find(&mut self, font: u64, character: char) -> Option<Place> {
        let place = self.places.get(&(font, character)).copied()?;
        if let Some(page) = self.pages.iter_mut().find(|page| page.texture == place.texture) {
            page.drawn = self.frame;
        }
        Some(place)
    }

    /// Room for a glyph on the pages there are, to draw it this frame.
    pub(super) fn take(&mut self, font: u64, character: char, width: u32, height: u32) -> Option<Place> {
        // The last page first: the others are about full.
        for page in self.pages.iter_mut().rev() {
            if let Some((x, y)) = page.shelves.take(width, height) {
                page.drawn = self.frame;
                let place = Place { texture: page.texture, size: page.shelves.size, x, y };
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
        self.pages.push(Page { texture, shelves: Shelves::new(size), drawn: self.frame });
    }

    /// End a frame, and return the pages to free, if there are too many.
    ///
    /// Those nothing was drawn from go, the longest unused first. A glyph that
    /// was on one is packed again when it is next drawn.
    pub(super) fn overflow(&mut self) -> Vec<u32> {
        let frame = self.frame;
        self.frame += 1;
        let spare = self.pages.len().saturating_sub(KEPT_PAGES);
        if spare == 0 {
            return Vec::new();
        }
        if self.pages.iter().filter(|page| page.drawn == frame).count() > self.most {
            // What one frame needs may be that much, so ask for more next time.
            self.most = 2 * self.pages.len();
            self.places.clear();
            return self.pages.drain(..).map(|page| page.texture).collect();
        }
        let mut idle: Vec<(u64, u32)> =
            self.pages.iter().filter(|page| page.drawn < frame).map(|page| (page.drawn, page.texture)).collect();
        idle.sort_unstable();
        idle.truncate(spare);
        let freed: Vec<u32> = idle.into_iter().map(|(_, texture)| texture).collect();
        self.pages.retain(|page| !freed.contains(&page.texture));
        self.places.retain(|_, place| !freed.contains(&place.texture));
        freed
    }

    /// Whether a texture is one of its pages.
    pub(super) fn owns(&self, texture: u32) -> bool {
        self.pages.iter().any(|page| page.texture == texture)
    }
}

#[cfg(test)]
mod tests {
    use super::{Atlas, GAP, KEPT_PAGES, PAGE, Shelves};

    /// Draw one glyph, on a page of its own if it is new.
    fn draw(atlas: &mut Atlas, next: &mut u32, character: char) {
        if atlas.find(0, character).is_none() {
            *next += 1;
            atlas.add_page(*next, 64);
            assert!(atlas.take(0, character, 60, 60).is_some());
        }
    }

    fn letters(count: u32) -> impl Iterator<Item = char> {
        (0..count).map(|index| char::from_u32(0x4E00 + index).expect("they are all letters"))
    }

    #[test]
    fn what_is_drawn_every_frame_is_never_packed_again() {
        let (mut atlas, mut pages) = (Atlas::default(), 0);
        for character in letters(100) {
            draw(&mut atlas, &mut pages, 'a');
            draw(&mut atlas, &mut pages, character);
            atlas.overflow();
            assert!(atlas.pages.len() <= KEPT_PAGES);
        }
        assert_eq!(pages, 101);
        assert_eq!(atlas.places.len(), atlas.pages.len());
    }

    #[test]
    fn a_frame_that_needs_many_pages_comes_to_keep_them() {
        for count in [KEPT_PAGES as u32 + 1, 100] {
            let (mut atlas, mut pages) = (Atlas::default(), 0);
            for _ in 0..4 {
                letters(count).for_each(|character| draw(&mut atlas, &mut pages, character));
                atlas.overflow();
            }
            let settled = pages;
            letters(count).for_each(|character| draw(&mut atlas, &mut pages, character));
            assert_eq!(pages, settled, "{count} pages are packed again every frame");
            // Once it no longer draws them they go.
            atlas.overflow();
            atlas.overflow();
            assert_eq!(atlas.pages.len(), KEPT_PAGES);
        }
    }

    #[test]
    fn pages_that_are_nearly_unused_do_not_pile_up() {
        let (mut atlas, mut page) = (Atlas::default(), 0);
        // Of the four on each page, one goes on being drawn.
        for (index, character) in letters(600).enumerate() {
            let lasting = letters(index as u32 + 1).step_by(4).filter(|last| *last != character);
            for character in lasting.chain([character]) {
                if atlas.find(0, character).is_none() && atlas.take(0, character, 30, 30).is_none() {
                    page += 1;
                    atlas.add_page(page, 64);
                    assert!(atlas.take(0, character, 30, 30).is_some());
                }
            }
            atlas.overflow();
            let needed = index / 16 + 1;
            assert!(atlas.pages.len() <= 2 * KEPT_PAGES.max(2 * needed) + 1);
        }
    }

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
