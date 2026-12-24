//! The engine's optional native half.
//!
//! Five kinds of thing live here, and the differences between the first
//! four are the whole of `docs/adr/0004-the-native-boundary.md`:
//!
//! **Structure-of-arrays pools** -- `particles` and `sparks`. Fixed
//! capacity, flat numeric state, no Python object a game holds a reference
//! to. A 1000-particle frame goes 2.574 ms -> 0.126 ms (20.5x), 4000 goes
//! 7.843 -> 0.537 (14.6x). Cosmetic, so a last-bit float difference
//! between the two stores is a tolerance in a test rather than a bug.
//!
//! **A grid flow field** -- `flowfield`. Not cosmetic: it steers gameplay,
//! so it is bit-exact with the Python implementation rather than close to
//! it, and `tests/test_native_flow_field_parity.py` asserts that on every
//! cell. 85 ms -> 1.3 ms at 96x96, which turns five dropped frames per
//! recompute into a tenth of one.
//!
//! **A whole-flock solver** -- `flocking`. The first port of something
//! that is *not* opaque: every agent is an ECS entity, so the entire flock
//! crosses the boundary every tick and the crossing is 63% of the native
//! tick rather than a rounding error. 16.6 ms -> 1.9 ms at 1000 agents,
//! and the first store where bit-exactness was **unavailable** -- Python
//! sums forces in `set` iteration order, so there is no single Python
//! answer to be exact to. Its parity suite has one permitted cause and
//! pins everything else with `==`.
//!
//! **A shared spatial index** -- `grid` and `spatialhash`. `grid` is the
//! uniform grid both the flocking solver and the index use; `spatialhash`
//! is the one class here that hands Python objects back, which ADR 0004
//! had ruled out and Decision 7 corrects with the measurement. 17x on the
//! index, 1.3-4.3x for the consumers that sit on top of it, and the only
//! store that is *worse* than Python at anything: an alternating
//! insert/query loop rebuilds the grid per query, 0.13x over 4000 keys.
//!
//! **An audio backend** -- `audio` decodes and resamples, `mixer` mixes and
//! owns the output device. Not an accelerator: nothing in Python does what
//! it does, so it is chosen by `AudioConfig.backend` rather than by the
//! switch below. `window`, `imaging` and `text` are the wgpu backend's
//! platform layer -- window and input, images, fonts -- and the same kind.
//! `net`, the network transport, is the same kind of thing.
//!
//! The extension is **required**: `pyguara/native.py` is the seam, and
//! bootstrap stops with an error naming where it looked when it is absent.
//!
//! Two things deliberately stay in Python throughout, and they shape every
//! API here: the seeded RNG draws an emission takes (a replay restores
//! that seed, so drawing in Rust would stop a recording reproducing), and
//! any Python object a slot refers to, such as a texture.

// Every unsafe operation sits in its own `unsafe` block, and each block and
// `unsafe impl` says which invariant makes it sound (`make lint-rust`).
#![deny(unsafe_op_in_unsafe_fn)]
#![warn(clippy::undocumented_unsafe_blocks)]

use pyo3::prelude::*;

mod audio;
mod drag;
mod flocking;
mod flowfield;
mod gamepad;
mod gpu;
mod grid;
mod imaging;
mod mixer;
mod net;
mod particles;
mod physics;
mod shadow;
mod replica;
mod sparks;
mod spatialhash;
mod steam;
mod swarm;
mod table;
mod text;
mod vector;
mod window;

/// An RGBA tint as the renderer wants it.
pub type Rgba = (u8, u8, u8, u8);

/// Register the module's classes.
#[pymodule]
fn pyguara_core_rs(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("__version__", env!("PYGUARA_VERSION"))?;
    module.add_class::<vector::Vector2>()?;
    vector::install_component_members(module.py())?;
    module.add_class::<flocking::NativeFlockingSolver>()?;
    module.add_class::<flowfield::NativeFlowField>()?;
    module.add_class::<gpu::NativeGpu>()?;
    module.add_class::<particles::NativeParticlePool>()?;
    module.add_class::<physics::NativePhysicsWorld>()?;
    module.add_class::<replica::NativeInterpolator>()?;
    module.add_class::<sparks::NativeSparkPool>()?;
    module.add_class::<swarm::NativeSwarm>()?;
    module.add_class::<table::NativeTableRows>()?;
    module.add_class::<table::NativePoints>()?;
    module.add_class::<sparks::NativeShapeRows>()?;
    module.add_function(wrap_pyfunction!(table::place_table_rows, module)?)?;
    module.add_class::<spatialhash::NativeSpatialHash>()?;
    module.add_class::<text::NativeFont>()?;
    module.add_class::<text::NativeFace>()?;
    module.add_class::<mixer::NativeMixer>()?;
    module.add_class::<mixer::MixerClip>()?;
    module.add_class::<gamepad::NativeGamepads>()?;
    module.add_class::<window::NativeWindow>()?;
    module.add_class::<window::NativeClipboard>()?;
    module.add_class::<steam::NativeSteam>()?;
    module.add_function(wrap_pyfunction!(shadow::light_reach, module)?)?;
    module.add_function(wrap_pyfunction!(steam::steam_library_name, module)?)?;
    module.add_function(wrap_pyfunction!(window::keycode_table, module)?)?;
    module.add_function(wrap_pyfunction!(window::x11_keyboard_available, module)?)?;
    module.add_function(wrap_pyfunction!(window::window_system, module)?)?;
    module.add_function(wrap_pyfunction!(imaging::decode_image, module)?)?;
    module.add_function(wrap_pyfunction!(imaging::decode_image_bytes, module)?)?;
    module.add_function(wrap_pyfunction!(imaging::premultiply_rgba, module)?)?;
    module.add_function(wrap_pyfunction!(imaging::encode_png, module)?)?;
    net::register(module)?;
    module.add_function(wrap_pyfunction!(audio::decode_audio, module)?)?;
    module.add_function(wrap_pyfunction!(audio::decode_audio_bytes, module)?)?;
    module.add_function(wrap_pyfunction!(audio::resample_pcm, module)?)?;
    Ok(())
}

/// Counts what each thread allocates and frees, for the tests of code that
/// runs where neither is allowed.
#[cfg(test)]
mod counting {
    use std::alloc::{GlobalAlloc, Layout, System};
    use std::cell::Cell;

    thread_local! {
        static TOUCHED: Cell<usize> = const { Cell::new(0) };
    }

    struct Counting;

    // SAFETY: every call goes to the system allocator unchanged.
    unsafe impl GlobalAlloc for Counting {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            TOUCHED.with(|touched| touched.set(touched.get() + 1));
            // SAFETY: the caller's own contract.
            unsafe { System.alloc(layout) }
        }

        unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
            TOUCHED.with(|touched| touched.set(touched.get() + 1));
            // SAFETY: the caller's own contract.
            unsafe { System.dealloc(pointer, layout) }
        }
    }

    #[global_allocator]
    static COUNTING: Counting = Counting;

    /// How many times `work` allocated or freed on this thread.
    pub fn allocations(work: impl FnOnce()) -> usize {
        let before = TOUCHED.with(Cell::get);
        work();
        TOUCHED.with(Cell::get) - before
    }
}

#[cfg(test)]
use counting::allocations;
