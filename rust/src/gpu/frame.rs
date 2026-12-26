//! The frame: the steps it is made of, and handing them to the GPU.

use pyo3::prelude::*;
use pyo3::types::PyBytes;

use super::{MAIN, NativeGpu};
use super::arena::{Binding, Resource, Span};
use super::primitives::unit;
use super::targets::{on_target, still_on};

/// How quads combine with what their target holds.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub(super) enum Blend {
    /// Cover it, by alpha.
    Over,
    /// Add to it.
    Add,
    /// Put the colour there, alpha and all: a clear.
    Replace,
}

/// A run of instances sharing a texture and a scissor rectangle.
pub(super) struct Run {
    /// What its textured instances sample, `WHITE` while it has none.
    pub texture: u32,
    /// Whether shapes, which sample nothing, are among textured instances.
    pub mixed: bool,
    pub scissor: Option<[u32; 4]>,
    /// Index into the frame's material uses, or None for the default
    /// fragment.
    pub material: Option<usize>,
    pub blend: Blend,
    pub start: u32,
    pub count: u32,
}

/// One thing the frame does, in the order the caller asked for it.
pub(super) enum Step {
    /// Instanced quads into a target. `first` is the index of its first
    /// instance; a step's instances are contiguous, because only the last
    /// step ever receives pushes.
    Draw {
        target: u32,
        clear: Option<wgpu::Color>,
        runs: Vec<Run>,
        first: usize,
    },
    /// An indexed triangle list -- Dear ImGui's draw lists -- drawn as a
    /// series of commands, each with its own texture and clip rectangle.
    Mesh {
        target: u32,
        pipeline: wgpu::RenderPipeline,
        /// Where the display rectangle is in the frame's uniforms.
        display: u32,
        vertices: Span,
        indices: Span,
        draws: Vec<(wgpu::BindGroup, [u32; 4], u32, u32)>,
        clear: Option<wgpu::Color>,
    },
    /// A shader step: a fullscreen pass (one triangle), or instanced
    /// quads read from `instances` (six vertices each).
    Shader {
        target: u32,
        pipeline: wgpu::RenderPipeline,
        binding: Binding,
        /// Where its uniforms are, if it has any.
        uniforms: Option<u32>,
        viewport: Option<[i64; 4]>,
        clear: Option<wgpu::Color>,
        instances: Option<(Span, u32)>,
    },
}

impl NativeGpu {
    /// Forget the frame being built, and everything set for drawing it.
    pub(super) fn start_frame(&mut self) {
        self.instances.clear();
        self.steps.clear();
        self.material_uses.clear();
        self.arena.clear();
        for page in self.atlas.overflow() {
            self.images.remove(&page);
        }
        self.current_material = None;
        self.blend = Blend::Over;
        self.current = MAIN;
        self.scissor = None;
    }

    /// The runs of the draw step pushes go to, opening one if the last
    /// step is not a draw into the current target.
    pub(super) fn draw_runs(&mut self) -> &mut Vec<Run> {
        let reuse = matches!(self.steps.last(), Some(Step::Draw { target, .. }) if *target == self.current);
        if !reuse {
            self.steps.push(Step::Draw {
                target: self.current,
                clear: None,
                runs: Vec::new(),
                first: self.instances.len(),
            });
        }
        match self.steps.last_mut() {
            Some(Step::Draw { runs, .. }) => runs,
            _ => unreachable!("a draw step was just ensured"),
        }
    }
}

#[pymethods]
impl NativeGpu {
    /// Clear the target to a colour.
    ///
    /// With no scissor set this discards everything pushed so far, since
    /// it would all be painted over. With one set it clears only that
    /// rectangle, which is what `IRenderer.clear` means inside a viewport.
    fn clear(&mut self, red: u8, green: u8, blue: u8, alpha: u8) -> PyResult<()> {
        match self.scissor {
            None => self.clear_target(
                f64::from(red) / 255.0,
                f64::from(green) / 255.0,
                f64::from(blue) / 255.0,
                f64::from(alpha) / 255.0,
                None,
            )?,
            Some([x, y, width, height]) => {
                // Whatever sprites are being drawn with meanwhile.
                let material = self.current_material.take();
                let blend = std::mem::replace(&mut self.blend, Blend::Replace);
                self.solid(
                    x as f32,
                    y as f32,
                    width as f32,
                    height as f32,
                    [unit(red), unit(green), unit(blue), unit(alpha)],
                );
                self.current_material = material;
                self.blend = blend;
            }
        }
        Ok(())
    }

    /// Restrict what follows to a rectangle, clamped to the target.
    fn set_scissor(&mut self, x: i64, y: i64, width: i64, height: i64) {
        let on = on_target(x, y, width, height, self.target_size(self.current));
        // Wholly outside it, nothing may be drawn.
        self.scissor = Some(on.unwrap_or([0; 4]));
    }

    /// Draw to the whole target again.
    fn clear_scissor(&mut self) {
        self.scissor = None;
    }

    /// How many frames `end_frame` has rendered.
    #[getter]
    fn frames(&self) -> u64 {
        self.frames
    }

    /// How many primitives the frame being built holds.
    #[getter]
    fn pending(&self) -> usize {
        self.instances.len()
    }

    /// How many draw calls the frame being built would issue.
    #[getter]
    fn pending_runs(&self) -> usize {
        self.steps
            .iter()
            .map(|step| match step {
                Step::Draw { runs, .. } => runs.len(),
                Step::Shader { .. } => 1,
                Step::Mesh { draws, .. } => draws.len(),
            })
            .sum()
    }

    /// How many steps -- draws into a target, fullscreen passes -- the
    /// frame being built holds.
    #[getter]
    fn pending_steps(&self) -> usize {
        self.steps.len()
    }

    /// How many bind groups are kept from one frame to the next.
    #[getter]
    fn bind_group_count(&self) -> usize {
        self.arena.kept_groups()
    }

    /// Instance bytes of the frame being built, in draw order.
    ///
    /// Seven `vec2`/`vec4` fields per instance, as the sprite shader reads
    /// them. For comparing two ways of building the same frame without
    /// rendering it.
    fn pending_instance_bytes<'py>(&self, python: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(python, bytemuck::cast_slice(&self.instances))
    }

    /// Render the frame's steps in order, and start a new frame.
    ///
    /// Each step is one render pass: a draw step loads its target (or
    /// clears it, if it was cleared) and draws its runs; a fullscreen step
    /// runs its shader over the target. The main target is cleared to its
    /// colour by whichever step reaches it first, or on its own if none
    /// does, so a frame that draws nothing still shows the clear colour.
    ///
    /// Raises:
    ///     RuntimeError: If the GPU reported an error, or was lost. The next
    ///         frame starts empty all the same.
    fn end_frame(&mut self) -> PyResult<()> {
        self.instance_buffer
            .write(&self.device, &self.queue, bytemuck::cast_slice(&self.instances));
        // Where each draw step's globals are: the size of what it draws into.
        let mut sizes = Vec::new();
        for step in &self.steps {
            if let Step::Draw { target, .. } = step {
                let (width, height) = self.target_size(*target);
                let size: [f32; 4] = [width as f32, height as f32, 0.0, 0.0];
                sizes.push(self.arena.push_uniforms(bytemuck::cast_slice(&size)));
            }
        }
        let mut sizes = sizes.into_iter();
        self.arena.upload(&self.device, &self.queue);
        let globals = Binding { layout: self.globals_layout.clone(), entries: vec![(0, Resource::Uniforms(16))] };
        let globals = self.arena.group(&self.device, &globals);
        let materials: Vec<wgpu::BindGroup> =
            self.material_uses.iter().map(|used| self.arena.group(&self.device, &used.binding)).collect();

        let mut encoder = self
            .device
            .create_command_encoder(&wgpu::CommandEncoderDescriptor { label: Some("pyguara frame") });
        let mut main_cleared = false;
        for step in &self.steps {
            let (target_id, own_clear) = match step {
                Step::Draw { target, clear, .. }
                | Step::Shader { target, clear, .. }
                | Step::Mesh { target, clear, .. } => (*target, *clear),
            };
            let size_at = match step {
                Step::Draw { .. } => sizes.next().unwrap_or_default(),
                _ => 0,
            };
            let Some(target) = self.targets.get(&target_id) else {
                continue;
            };
            let load = match own_clear {
                Some(fill) => wgpu::LoadOp::Clear(fill),
                None if target_id == MAIN && !main_cleared => wgpu::LoadOp::Clear(self.main_clear),
                None => wgpu::LoadOp::Load,
            };
            if target_id == MAIN {
                main_cleared = true;
            }
            let mut pass = encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("pyguara step"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &target.view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load,
                        store: wgpu::StoreOp::Store,
                    },
                })],
                ..Default::default()
            });
            match step {
                Step::Draw { runs, .. } => {
                    if runs.is_empty() {
                        continue;
                    }
                    pass.set_vertex_buffer(0, self.instance_buffer.buffer().slice(..));
                    // The pipeline changes only where a run's material or
                    // blending does.
                    let mut drawing: Option<(Option<usize>, Blend)> = None;
                    for run in runs {
                        let Some(image) = self.images.get(&run.texture) else {
                            continue;
                        };
                        if drawing != Some((run.material, run.blend)) {
                            match run.material {
                                None => pass.set_pipeline(&self.pipelines[&(target.format, run.blend)]),
                                Some(binding) => {
                                    let used = &self.material_uses[binding];
                                    let Some(found) = self.materials.get(&used.material) else {
                                        continue;
                                    };
                                    pass.set_pipeline(&found.pipelines[&(target.format, run.blend)]);
                                    pass.set_bind_group(2, &materials[binding], used.uniforms.as_slice());
                                }
                            }
                            pass.set_bind_group(0, &globals, &[size_at]);
                            drawing = Some((run.material, run.blend));
                        }
                        let whole = [0, 0, target.width, target.height];
                        let Some([x, y, width, height]) = still_on(run.scissor.unwrap_or(whole), target) else {
                            continue;
                        };
                        pass.set_scissor_rect(x, y, width, height);
                        pass.set_bind_group(1, &image.bind_group, &[]);
                        pass.draw(0..6, run.start..run.start + run.count);
                    }
                }
                Step::Mesh {
                    pipeline,
                    display,
                    vertices,
                    indices,
                    draws,
                    ..
                } => {
                    pass.set_pipeline(pipeline);
                    pass.set_bind_group(0, &globals, &[*display]);
                    pass.set_vertex_buffer(0, vertices.of(&self.arena.vertices));
                    pass.set_index_buffer(indices.of(&self.arena.indices), wgpu::IndexFormat::Uint32);
                    for (group, scissor, first, count) in draws {
                        let Some([x, y, width, height]) = still_on(*scissor, target) else {
                            continue;
                        };
                        pass.set_scissor_rect(x, y, width, height);
                        pass.set_bind_group(1, group, &[]);
                        pass.draw_indexed(*first..*first + *count, 0, 0..1);
                    }
                }
                Step::Shader {
                    pipeline,
                    binding,
                    uniforms,
                    viewport,
                    instances,
                    ..
                } => {
                    if let Some([x, y, width, height]) = *viewport {
                        let size = (target.width, target.height);
                        let Some([left, top, wide, high]) = on_target(x, y, width, height, size) else {
                            continue;
                        };
                        // All of it, so what shows keeps its scale: the GPU
                        // takes one that hangs over the target's edge.
                        pass.set_viewport(x as f32, y as f32, width as f32, height as f32, 0.0, 1.0);
                        pass.set_scissor_rect(left, top, wide, high);
                    }
                    pass.set_pipeline(pipeline);
                    let group = self.arena.group(&self.device, binding);
                    pass.set_bind_group(0, &group, uniforms.as_slice());
                    match instances {
                        Some((rows, count)) => {
                            pass.set_vertex_buffer(0, rows.of(&self.arena.vertices));
                            pass.draw(0..6, 0..*count);
                        }
                        None => pass.draw(0..3, 0..1),
                    }
                }
            }
        }
        if !main_cleared {
            let main = self.main();
            encoder.begin_render_pass(&wgpu::RenderPassDescriptor {
                label: Some("pyguara clear"),
                color_attachments: &[Some(wgpu::RenderPassColorAttachment {
                    view: &main.view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: wgpu::Operations {
                        load: wgpu::LoadOp::Clear(self.main_clear),
                        store: wgpu::StoreOp::Store,
                    },
                })],
                ..Default::default()
            });
        }
        self.queue.submit([encoder.finish()]);
        self.start_frame();
        self.frames += 1;
        self.faults.check()
    }
}
