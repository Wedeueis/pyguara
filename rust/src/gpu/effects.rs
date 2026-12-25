//! Shader steps: a fullscreen pass, or instanced quads with their own shader.

use std::collections::HashMap;

use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;

use crate::sparks::NativeShapeRows;

use super::{MAIN, NativeGpu, TARGET_FORMAT};
use super::arena::{Arena, Binding, Resource};
use super::frame::Step;
use super::pipelines::blend_state;
use super::targets::color;

/// How a fullscreen pass combines with what its target already holds.
const BLEND_REPLACE: u8 = 0;
pub(super) const BLEND_ADD: u8 = 1;
pub(super) const BLEND_ALPHA: u8 = 2;

/// A fullscreen shader and the pipelines built for it, per target format
/// and blend mode, as they are first asked for.
pub(super) struct Effect {
    pub module: wgpu::ShaderModule,
    pub group_layout: wgpu::BindGroupLayout,
    pub layout: wgpu::PipelineLayout,
    pub inputs: usize,
    pub uniform_bytes: usize,
    /// Per-instance attributes, for an instanced effect; empty otherwise.
    pub attributes: Vec<wgpu::VertexAttribute>,
    pub stride: u64,
    pub pipelines: HashMap<(wgpu::TextureFormat, u8), wgpu::RenderPipeline>,
}

impl NativeGpu {
    /// Validate and queue a shader step; what `fullscreen` and `instanced`
    /// share.
    #[allow(clippy::too_many_arguments)]
    fn shader_step(
        &mut self,
        effect: u32,
        target: u32,
        inputs: &[u32],
        uniforms: &[u8],
        blend: u8,
        viewport: Option<(i64, i64, i64, i64)>,
        clear: Option<(f64, f64, f64, f64)>,
        instances: Option<(&[u8], u32)>,
        images: &[u32],
    ) -> PyResult<()> {
        let largest = i64::from(self.device.limits().max_texture_dimension_2d);
        if let Some((_, _, width, height)) = viewport.filter(|(_, _, w, h)| *w > largest || *h > largest) {
            return Err(PyValueError::new_err(format!(
                "a viewport is at most {largest} pixels a side here, got {width}x{height}"
            )));
        }
        let Some(format) = self.targets.get(&target).map(|found| found.format) else {
            return Err(PyKeyError::new_err(format!("no target {target}")));
        };
        let (wanted_inputs, wanted_bytes) = match self.effects.get(&effect) {
            Some(found) => (found.inputs, found.uniform_bytes),
            None => return Err(PyKeyError::new_err(format!("no effect {effect}"))),
        };
        let given = inputs.len() + images.len();
        if given != wanted_inputs {
            return Err(PyValueError::new_err(format!(
                "the effect reads {wanted_inputs} inputs, got {given}"
            )));
        }
        if uniforms.len() != wanted_bytes {
            return Err(PyValueError::new_err(format!(
                "the effect's uniforms are {wanted_bytes} bytes, got {}",
                uniforms.len()
            )));
        }
        if inputs.contains(&target) {
            return Err(PyValueError::new_err(
                "a pass cannot read the target it writes; draw into another and swap",
            ));
        }
        let mut views = Vec::with_capacity(given);
        for input in inputs {
            match self.targets.get(input) {
                Some(found) => views.push(found.view.clone()),
                None => return Err(PyKeyError::new_err(format!("no target {input}"))),
            }
        }
        for image in images {
            match self.images.get(image) {
                Some(found) => views.push(found.view.clone()),
                None => return Err(PyKeyError::new_err(format!("no texture {image}"))),
            }
        }
        let pipeline = self.effect_pipeline(effect, format, blend)?;
        let mut entries = vec![(1, Resource::Sampler(self.input_sampler.clone()))];
        if wanted_bytes > 0 {
            entries.push((0, Resource::Uniforms(Arena::padded(wanted_bytes))));
        }
        entries.extend((2..).zip(views.into_iter().map(Resource::Texture)));
        let binding = Binding { layout: self.effects[&effect].group_layout.clone(), entries };
        let uniforms = (wanted_bytes > 0).then(|| self.arena.push_uniforms(uniforms));
        let instances = instances.map(|(data, count)| (self.arena.push_vertices(data), count));
        let clear = clear.map(|(red, green, blue, alpha)| color(red, green, blue, alpha));
        if target == MAIN
            && let Some(fill) = clear
        {
            self.main_clear = fill;
        }
        self.steps.push(Step::Shader {
            target,
            pipeline,
            binding,
            uniforms,
            viewport: viewport.map(|(x, y, width, height)| [x, y, width, height]),
            clear,
            instances,
        });
        self.faults.check()
    }

    /// The fullscreen pipeline for an effect, a target format and a blend.
    fn effect_pipeline(&mut self, effect: u32, format: wgpu::TextureFormat, blend: u8) -> PyResult<wgpu::RenderPipeline> {
        let Some(found) = self.effects.get_mut(&effect) else {
            return Err(PyKeyError::new_err(format!("no effect {effect}")));
        };
        if let Some(pipeline) = found.pipelines.get(&(format, blend)) {
            return Ok(pipeline.clone());
        }
        let instance_layout = wgpu::VertexBufferLayout {
            array_stride: found.stride,
            step_mode: wgpu::VertexStepMode::Instance,
            attributes: &found.attributes,
        };
        let buffers = if found.attributes.is_empty() {
            Vec::new()
        } else {
            vec![Some(instance_layout)]
        };
        let pipeline = self.device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("pyguara effect"),
            layout: Some(&found.layout),
            vertex: wgpu::VertexState {
                module: &found.module,
                entry_point: Some("vertex"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                buffers: &buffers,
            },
            fragment: Some(wgpu::FragmentState {
                module: &found.module,
                entry_point: Some("fragment"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: blend_state(blend),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: None,
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });
        found.pipelines.insert((format, blend), pipeline.clone());
        Ok(pipeline)
    }
}

#[pymethods]
impl NativeGpu {
    /// Compile a fullscreen shader and return its id.
    ///
    /// `source` is complete WGSL with a `vertex` and a `fragment` entry
    /// point, binding at group 0: the uniforms at 0 when `uniform_bytes`
    /// is above zero, a sampler at 1, and one texture per input from 2.
    /// `pyguara.graphics.pipeline.device` writes that preamble; this only
    /// compiles it. A shader that does not compile is a `ValueError`
    /// here, with the compiler's message, rather than an abort mid-frame.
    ///
    /// `attributes`, when given, makes it an instanced effect: one float
    /// count (1 to 4) per per-instance attribute, at `@location(0)` on,
    /// tightly packed. Draw it with `instanced`, not `fullscreen`.
    #[pyo3(signature = (source, inputs, uniform_bytes, attributes = None))]
    fn create_effect(
        &mut self,
        source: &str,
        inputs: usize,
        uniform_bytes: usize,
        attributes: Option<Vec<u32>>,
    ) -> PyResult<u32> {
        let mut layout_attributes = Vec::new();
        let mut stride = 0u64;
        for (location, count) in attributes.unwrap_or_default().into_iter().enumerate() {
            let format = match count {
                1 => wgpu::VertexFormat::Float32,
                2 => wgpu::VertexFormat::Float32x2,
                3 => wgpu::VertexFormat::Float32x3,
                4 => wgpu::VertexFormat::Float32x4,
                _ => return Err(PyValueError::new_err(format!("an attribute is 1 to 4 floats, not {count}"))),
            };
            layout_attributes.push(wgpu::VertexAttribute {
                format,
                offset: stride,
                shader_location: location as u32,
            });
            stride += u64::from(count) * 4;
        }
        let scope = self.device.push_error_scope(wgpu::ErrorFilter::Validation);
        let module = self.device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("pyguara effect"),
            source: wgpu::ShaderSource::Wgsl(source.into()),
        });
        let mut entries = Vec::new();
        if uniform_bytes > 0 {
            entries.push(wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::FRAGMENT | wgpu::ShaderStages::VERTEX,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: true,
                    min_binding_size: None,
                },
                count: None,
            });
        }
        entries.push(wgpu::BindGroupLayoutEntry {
            binding: 1,
            visibility: wgpu::ShaderStages::FRAGMENT,
            ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
            count: None,
        });
        for index in 0..inputs {
            entries.push(wgpu::BindGroupLayoutEntry {
                binding: 2 + index as u32,
                visibility: wgpu::ShaderStages::FRAGMENT,
                ty: wgpu::BindingType::Texture {
                    sample_type: wgpu::TextureSampleType::Float { filterable: true },
                    view_dimension: wgpu::TextureViewDimension::D2,
                    multisampled: false,
                },
                count: None,
            });
        }
        let group_layout = self.device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("pyguara effect"),
            entries: &entries,
        });
        let layout = self.device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("pyguara effect"),
            bind_group_layouts: &[Some(&group_layout)],
            ..Default::default()
        });
        let id = self.next_effect;
        self.next_effect += 1;
        self.effects.insert(
            id,
            Effect {
                module,
                group_layout,
                layout,
                inputs,
                uniform_bytes,
                attributes: layout_attributes,
                stride,
                pipelines: HashMap::new(),
            },
        );
        // Built now, inside the scope, so a wrong entry point or binding
        // is reported with the compile errors rather than at first use.
        let built = self.effect_pipeline(id, TARGET_FORMAT, BLEND_REPLACE);
        if let Some(error) = pollster::block_on(scope.pop()) {
            self.effects.remove(&id);
            return Err(PyValueError::new_err(format!("the effect does not compile: {error}")));
        }
        built?;
        Ok(id)
    }

    /// Free an effect. Unknown ids are ignored, and a step already queued
    /// with it is still drawn.
    fn destroy_effect(&mut self, id: u32) {
        self.effects.remove(&id);
    }

    /// How many effects are held.
    #[getter]
    fn effect_count(&self) -> usize {
        self.effects.len()
    }

    /// Queue a fullscreen pass: `effect` reads `inputs` (target ids) and
    /// writes `target`.
    ///
    /// `uniforms` are the bytes of the shader's uniform struct, already
    /// laid out. `blend` is 0 to replace, 1 to add, 2 to alpha-blend.
    /// `viewport` restricts it to a rectangle of the target; `clear`
    /// clears the whole target first, which is how a letterbox's bars are
    /// filled.
    #[pyo3(signature = (effect, target, inputs, uniforms, blend = 0, viewport = None, clear = None))]
    #[allow(clippy::too_many_arguments)]
    fn fullscreen(
        &mut self,
        effect: u32,
        target: u32,
        inputs: Vec<u32>,
        uniforms: &[u8],
        blend: u8,
        viewport: Option<(i64, i64, i64, i64)>,
        clear: Option<(f64, f64, f64, f64)>,
    ) -> PyResult<()> {
        if self.effects.get(&effect).is_some_and(|found| found.stride > 0) {
            return Err(PyValueError::new_err("an instanced effect is drawn with instanced()"));
        }
        self.shader_step(effect, target, &inputs, uniforms, blend, viewport, clear, None, &[])
    }

    /// Queue instanced quads: `effect` draws `count` instances read from
    /// `data`, tightly packed rows of its attributes, into `target`.
    ///
    /// Six vertices an instance; the effect's vertex stage places them.
    /// `images` are uploaded textures its inputs read, in order.
    #[pyo3(signature = (effect, target, data, count, uniforms, blend = 0, images = Vec::new()))]
    #[allow(clippy::too_many_arguments)]
    fn instanced(
        &mut self,
        effect: u32,
        target: u32,
        data: &[u8],
        count: u32,
        uniforms: &[u8],
        blend: u8,
        images: Vec<u32>,
    ) -> PyResult<()> {
        let stride = match self.effects.get(&effect) {
            Some(found) if found.stride > 0 => found.stride,
            Some(_) => return Err(PyValueError::new_err("a fullscreen effect is drawn with fullscreen()")),
            None => return Err(PyKeyError::new_err(format!("no effect {effect}"))),
        };
        if data.len() as u64 != stride * u64::from(count) {
            return Err(PyValueError::new_err(format!(
                "{count} instances of {stride} bytes are {} bytes, got {}",
                stride * u64::from(count),
                data.len()
            )));
        }
        if count == 0 {
            // Nothing to draw, but the target still becomes current, as
            // binding a framebuffer does whether or not anything follows.
            return if self.targets.contains_key(&target) {
                Ok(())
            } else {
                Err(PyKeyError::new_err(format!("no target {target}")))
            };
        }
        self.shader_step(effect, target, &[], uniforms, blend, None, None, Some((data, count)), &images)
    }

    /// `instanced`, with rows packed natively.
    #[pyo3(signature = (effect, target, rows, uniforms, blend = 0))]
    fn shape_rows(
        &mut self,
        effect: u32,
        target: u32,
        rows: PyRef<'_, NativeShapeRows>,
        uniforms: &[u8],
        blend: u8,
    ) -> PyResult<()> {
        let count = rows.rows.len() as u32;
        self.instanced(effect, target, bytemuck::cast_slice(&rows.rows), count, uniforms, blend, Vec::new())
    }
}
