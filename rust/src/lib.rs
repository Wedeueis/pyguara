//! The engine's native half.
//!
//! What lives here, by the kind of boundary it has
//! (`docs/adr/0004-the-native-boundary.md` and `0011-one-rust-engine-python-interface.md`):
//!
//! - **Pools and tables**, `particles`, `sparks`, `table` and `swarm`: rows of
//!   numbers no Python object refers to, drawn without passing through Python.
//! - **Solvers**, `flowfield`, `flocking`, `physics` and `shadow`: a whole
//!   problem goes in and a whole answer comes out.
//! - **A spatial index**, `grid` and `spatialhash`, which hands back the
//!   Python keys it was given.
//! - **The platform**, `window`, `gamepad`, `gpu`, `text`, `imaging`, `audio`,
//!   `mixer` and `steam`: what nothing in Python does.
//! - **The network**, `net` and `replica`: transports, and snapshots as a
//!   client keeps them.
//!
//! The extension is required: `pyguara/native.py` loads it, and bootstrap stops
//! with an error naming where it looked when it is absent.
//!
//! Two things stay in Python, and shape every interface here: the seeded draws
//! an emission takes, because a replay restores that seed, and any Python
//! object a slot refers to, such as a texture.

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
