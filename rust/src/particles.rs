//! A particle pool in structure-of-arrays layout.
//!
//! The Python pool holds a `Vec` of dataclass instances, each owning two
//! `Vector2` objects it replaces every tick -- that replacement is where
//! 44% of its update cost goes. Here each field is its own contiguous
//! `Vec`, so a tick is a handful of tight loops over flat memory and
//! nothing is allocated at all.
//!
//! Two things deliberately stay in Python, and they shape this API:
//!
//! **Randomness.** `ParticleSystem.emit` takes at least three draws per
//! particle from the engine's seeded `RandomStream` (angle, speed, initial
//! rotation). Moving those into Rust would put them outside the seed a
//! replay restores, so the caller computes them and hands over whole
//! arrays -- one FFI crossing per burst, not per particle.
//!
//! **Textures.** A `Texture` is a Python object with no place in a float
//! column, so slots carry a `u32` index into a list the caller keeps. A
//! source rect is an index too, where 0 is all of the texture.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

use crate::Rgba;

/// One texture's packed draw data: id, screen positions, tints, rotations
/// in degrees, scales and source rect ids. A column none of the texture's
/// particles needs (all white, all unturned at their own size, all of the
/// texture) comes back empty.
type TextureBatch = (u32, Vec<(f32, f32)>, Vec<Rgba>, Vec<f32>, Vec<(f32, f32)>, Vec<u32>);

/// How many numbers `spawn` reads for each particle.
const FIELDS: usize = 18;

/// The source rect id that stands for the whole texture.
const WHOLE: u32 = 0;

const WHITE: Rgba = (255, 255, 255, 255);

/// A fixed-capacity particle pool, one column per field.
#[pyclass]
pub struct NativeParticlePool {
    capacity: usize,
    next: usize,
    pos_x: Vec<f32>,
    pos_y: Vec<f32>,
    vel_x: Vec<f32>,
    vel_y: Vec<f32>,
    acc_x: Vec<f32>,
    acc_y: Vec<f32>,
    damping: Vec<f32>,
    drag: Vec<f32>,
    delay: Vec<f32>,
    life: Vec<f32>,
    life_total: Vec<f32>,
    rotation: Vec<f32>,
    angular_velocity: Vec<f32>,
    scale_x: Vec<f32>,
    scale_y: Vec<f32>,
    scale_vel_x: Vec<f32>,
    scale_vel_y: Vec<f32>,
    fade_in: Vec<f32>,
    fade_out: Vec<f32>,
    texture_id: Vec<u32>,
    rect_id: Vec<u32>,
    color_start: Vec<Rgba>,
    color_end: Vec<Rgba>,
    has_color: Vec<bool>,
    active: Vec<bool>,
}

impl NativeParticlePool {
    /// The tint a slot shows now, lerped start -> end over its life, with
    /// its fades applied to the alpha.
    ///
    /// Opaque white when the slot has neither, so a particle emitted
    /// without them renders untinted.
    fn tint(&self, i: usize) -> Rgba {
        let (fade_in, fade_out) = (self.fade_in[i], self.fade_out[i]);
        if !self.has_color[i] && fade_in <= 0.0 && fade_out <= 0.0 {
            return WHITE;
        }
        let t = if self.life_total[i] <= 0.0 {
            0.0
        } else {
            (1.0 - self.life[i] / self.life_total[i]).clamp(0.0, 1.0)
        };
        let (r, g, b, a) = if self.has_color[i] {
            let (sr, sg, sb, sa) = self.color_start[i];
            let (er, eg, eb, ea) = self.color_end[i];
            let lerp = |a: u8, b: u8| f32::from(a) + (f32::from(b) - f32::from(a)) * t;
            (lerp(sr, er), lerp(sg, eg), lerp(sb, eb), lerp(sa, ea))
        } else {
            (255.0, 255.0, 255.0, 255.0)
        };
        let mut seen = 1.0f32;
        if fade_in > 0.0 {
            seen = seen.min(t / fade_in);
        }
        if fade_out > 0.0 {
            seen = seen.min((1.0 - t) / fade_out);
        }
        (r.round() as u8, g.round() as u8, b.round() as u8, (a * seen).round() as u8)
    }

    /// Put particles into free slots, and return how many found one.
    ///
    /// Free slots are *searched for*, not overwritten, and the burst stops
    /// when the pool is full, dropping the remainder rather than evicting a
    /// live particle.
    fn place(
        &mut self,
        texture_id: u32,
        rows: impl Iterator<Item = [f32; FIELDS]>,
        rects: &[u32],
        tint: impl Fn(usize) -> Option<(Rgba, Rgba)>,
    ) -> usize {
        let mut spawned = 0usize;
        if self.capacity == 0 {
            return spawned;
        }
        let mut searched = 0usize;
        for row in rows {
            while searched < self.capacity && self.active[self.next] {
                self.next = (self.next + 1) % self.capacity;
                searched += 1;
            }
            if searched >= self.capacity {
                break; // wrapped: the pool is full
            }
            let i = self.next;
            [
                self.pos_x[i],
                self.pos_y[i],
                self.vel_x[i],
                self.vel_y[i],
                self.acc_x[i],
                self.acc_y[i],
                self.damping[i],
                self.drag[i],
                self.life[i],
                self.delay[i],
                self.rotation[i],
                self.angular_velocity[i],
                self.scale_x[i],
                self.scale_y[i],
                self.scale_vel_x[i],
                self.scale_vel_y[i],
                self.fade_in[i],
                self.fade_out[i],
            ] = row;
            self.life_total[i] = self.life[i];
            self.texture_id[i] = texture_id;
            self.rect_id[i] = rects.get(spawned).copied().unwrap_or(WHOLE);
            let tint = tint(spawned);
            self.has_color[i] = tint.is_some();
            (self.color_start[i], self.color_end[i]) = tint.unwrap_or((WHITE, WHITE));
            self.active[i] = true;
            spawned += 1;
            self.next = (self.next + 1) % self.capacity;
            searched += 1;
        }
        spawned
    }
}

/// Refuse a column that is neither empty nor one entry for each particle.
fn same_length(name: &str, given: usize, wanted: usize) -> PyResult<()> {
    if given == 0 || given == wanted {
        return Ok(());
    }
    Err(PyValueError::new_err(format!("{name} has {given} entries for {wanted} particles")))
}

#[pymethods]
impl NativeParticlePool {
    /// Pre-allocate every column to `capacity`.
    #[new]
    fn new(capacity: usize) -> Self {
        Self {
            capacity,
            next: 0,
            pos_x: vec![0.0; capacity],
            pos_y: vec![0.0; capacity],
            vel_x: vec![0.0; capacity],
            vel_y: vec![0.0; capacity],
            acc_x: vec![0.0; capacity],
            acc_y: vec![0.0; capacity],
            damping: vec![1.0; capacity],
            drag: vec![0.0; capacity],
            delay: vec![0.0; capacity],
            life: vec![0.0; capacity],
            life_total: vec![1.0; capacity],
            rotation: vec![0.0; capacity],
            angular_velocity: vec![0.0; capacity],
            scale_x: vec![1.0; capacity],
            scale_y: vec![1.0; capacity],
            scale_vel_x: vec![0.0; capacity],
            scale_vel_y: vec![0.0; capacity],
            fade_in: vec![0.0; capacity],
            fade_out: vec![0.0; capacity],
            texture_id: vec![0; capacity],
            rect_id: vec![WHOLE; capacity],
            color_start: vec![WHITE; capacity],
            color_end: vec![WHITE; capacity],
            has_color: vec![false; capacity],
            active: vec![false; capacity],
        }
    }

    /// How many slots the pool holds.
    #[getter]
    fn capacity(&self) -> usize {
        self.capacity
    }

    /// Spawn a burst of particles that are alike but for a few values.
    ///
    /// `shared` is one row as `spawn` reads it. Each particle has its own
    /// velocity and rotation; `lives` and `delays` too, unless they are
    /// empty and the row's stand for all. Otherwise as `spawn`, with one
    /// tint for all.
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (
        texture_id, shared, vel_x, vel_y, rotations,
        lives=Vec::new(), delays=Vec::new(), rects=Vec::new(), tint=None,
    ))]
    fn emit(
        &mut self,
        texture_id: u32,
        shared: [f32; FIELDS],
        vel_x: Vec<f32>,
        vel_y: Vec<f32>,
        rotations: Vec<f32>,
        lives: Vec<f32>,
        delays: Vec<f32>,
        rects: Vec<u32>,
        tint: Option<(Rgba, Rgba)>,
    ) -> PyResult<usize> {
        let count = vel_x.len().min(vel_y.len()).min(rotations.len());
        same_length("lives", lives.len(), count)?;
        same_length("delays", delays.len(), count)?;
        same_length("rects", rects.len(), count)?;
        let rows = (0..count).map(|index| {
            let mut row = shared;
            (row[2], row[3], row[10]) = (vel_x[index], vel_y[index], rotations[index]);
            row[8] = lives.get(index).copied().unwrap_or(row[8]);
            row[9] = delays.get(index).copied().unwrap_or(row[9]);
            row
        });
        Ok(self.place(texture_id, rows, &rects, |_| tint))
    }

    /// Spawn particles into free slots, one crossing for the whole burst.
    ///
    /// Each of `rows` is one particle: x, y, velocity x and y, acceleration
    /// x and y, damping, drag, life, delay, rotation, angular velocity,
    /// scale x and y, scale velocity x and y, fade in, fade out. `rects` has
    /// a source rect id for each, or is empty when all show the whole
    /// texture. `tints` has a start and an end colour for each, or is empty
    /// for no tint.
    ///
    /// Returns how many were spawned: those the pool had no room for are
    /// dropped.
    #[pyo3(signature = (texture_id, rows, rects=Vec::new(), tints=Vec::new()))]
    fn spawn(
        &mut self,
        texture_id: u32,
        rows: Vec<[f32; FIELDS]>,
        rects: Vec<u32>,
        tints: Vec<(Rgba, Rgba)>,
    ) -> PyResult<usize> {
        same_length("rects", rects.len(), rows.len())?;
        same_length("tints", tints.len(), rows.len())?;
        Ok(self.place(texture_id, rows.into_iter(), &rects, |index| tints.get(index).copied()))
    }

    /// Advance every live particle by `dt`.
    ///
    /// In this order: wait out the delay, expire, accelerate, damp, drag,
    /// integrate, rotate, scale. A delay that ends inside the tick leaves
    /// the rest of the tick to move in. The GIL is released -- nothing in
    /// here touches a Python object, which is the point.
    fn update(&mut self, py: Python<'_>, dt: f32) {
        py.detach(|| {
            for i in 0..self.capacity {
                if !self.active[i] {
                    continue;
                }
                let mut dt = dt;
                if self.delay[i] > 0.0 {
                    self.delay[i] -= dt;
                    if self.delay[i] > 0.0 {
                        continue;
                    }
                    dt = -self.delay[i];
                    self.delay[i] = 0.0;
                }
                self.life[i] -= dt;
                if self.life[i] <= 0.0 {
                    self.active[i] = false;
                    continue;
                }
                self.vel_x[i] = (self.vel_x[i] + self.acc_x[i] * dt) * self.damping[i];
                self.vel_y[i] = (self.vel_y[i] + self.acc_y[i] * dt) * self.damping[i];
                if self.drag[i] > 0.0 {
                    // A share lost each second, so any frame rate loses as much.
                    let kept = (1.0 - self.drag[i]).max(0.0).powf(dt);
                    self.vel_x[i] *= kept;
                    self.vel_y[i] *= kept;
                }
                self.pos_x[i] += self.vel_x[i] * dt;
                self.pos_y[i] += self.vel_y[i] * dt;
                self.rotation[i] += self.angular_velocity[i] * dt;
                self.scale_x[i] += self.scale_vel_x[i] * dt;
                self.scale_y[i] += self.scale_vel_y[i] * dt;
            }
        });
    }

    /// Group live particles by texture, placed in screen space.
    ///
    /// One entry per texture: positions as `world * zoom + offset`, tints,
    /// rotations, scales and source rect ids. The scale is the particle's
    /// own; the camera's zoom is the batch's, not multiplied in here.
    ///
    /// The slot spawned longest ago comes first, so a newer particle covers
    /// an older one. One still waiting out its delay is left out.
    fn pack_for_render(
        &self,
        py: Python<'_>,
        zoom: f32,
        offset_x: f32,
        offset_y: f32,
    ) -> Vec<TextureBatch> {
        py.detach(|| {
            let mut order: Vec<u32> = Vec::new();
            let mut batches: Vec<TextureBatch> = Vec::new();
            let mut tinted: Vec<bool> = Vec::new();
            let mut shaped: Vec<bool> = Vec::new();

            for step in 0..self.capacity {
                let i = if step < self.capacity - self.next {
                    self.next + step
                } else {
                    step - (self.capacity - self.next)
                };
                if !self.active[i] || self.delay[i] > 0.0 {
                    continue;
                }
                let id = self.texture_id[i];
                let slot = match order.iter().position(|candidate| *candidate == id) {
                    Some(found) => found,
                    None => {
                        order.push(id);
                        batches.push((id, Vec::new(), Vec::new(), Vec::new(), Vec::new(), Vec::new()));
                        tinted.push(false);
                        shaped.push(false);
                        order.len() - 1
                    }
                };
                let tint = self.tint(i);
                let turn = self.rotation[i];
                // A scale that has shrunk past zero is gone, not mirrored.
                let scale = (self.scale_x[i].max(0.0), self.scale_y[i].max(0.0));
                let entry = &mut batches[slot];
                entry.1.push((
                    self.pos_x[i] * zoom + offset_x,
                    self.pos_y[i] * zoom + offset_y,
                ));
                entry.2.push(tint);
                entry.3.push(turn);
                entry.4.push(scale);
                if self.rect_id[i] != WHOLE || !entry.5.is_empty() {
                    // The first to show a part makes room for those before it.
                    entry.5.resize(entry.1.len() - 1, WHOLE);
                    entry.5.push(self.rect_id[i]);
                }
                tinted[slot] |= tint != WHITE;
                shaped[slot] |= turn != 0.0 || scale != (1.0, 1.0);
            }
            for (slot, batch) in batches.iter_mut().enumerate() {
                if !tinted[slot] {
                    batch.2.clear();
                }
                if !shaped[slot] {
                    batch.3.clear();
                    batch.4.clear();
                }
            }
            batches
        })
    }

    /// How many slots are live.
    fn live_count(&self) -> usize {
        self.active.iter().filter(|slot| **slot).count()
    }

    /// One slot's state, for parity tests against the Python pool.
    fn slot(&self, index: usize) -> (f32, f32, f32, f32, f32, f32, bool) {
        (
            self.pos_x[index],
            self.pos_y[index],
            self.vel_x[index],
            self.vel_y[index],
            self.life[index],
            self.rotation[index],
            self.active[index],
        )
    }

    /// Deactivate every slot.
    fn clear(&mut self) {
        self.active.iter_mut().for_each(|slot| *slot = false);
        self.next = 0;
    }
}
