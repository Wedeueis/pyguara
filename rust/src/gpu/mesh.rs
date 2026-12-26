//! Dear ImGui's draw lists: indexed triangles, each command with its own
//! texture and clip rectangle.

use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;

use super::NativeGpu;
use super::arena::{Binding, Resource};
use super::frame::Step;
use super::shaders::MESH_SHADER;
use super::targets::on_target;

/// Bytes in one ImGui vertex: two f32 pairs and four colour bytes.
const MESH_VERTEX: usize = 20;

impl NativeGpu {
    /// The mesh pipeline for a target format.
    fn mesh_pipeline(&mut self, format: wgpu::TextureFormat) -> wgpu::RenderPipeline {
        if let Some(pipeline) = self.mesh_pipelines.get(&format) {
            return pipeline.clone();
        }
        let module = self.device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("pyguara mesh"),
            source: wgpu::ShaderSource::Wgsl(MESH_SHADER.into()),
        });
        let layout = self.device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("pyguara mesh"),
            bind_group_layouts: &[Some(&self.globals_layout), Some(&self.image_layout)],
            ..Default::default()
        });
        let attributes = wgpu::vertex_attr_array![0 => Float32x2, 1 => Float32x2, 2 => Unorm8x4];
        let pipeline = self.device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
            label: Some("pyguara mesh"),
            layout: Some(&layout),
            vertex: wgpu::VertexState {
                module: &module,
                entry_point: Some("vertex"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                buffers: &[Some(wgpu::VertexBufferLayout {
                    array_stride: MESH_VERTEX as u64,
                    step_mode: wgpu::VertexStepMode::Vertex,
                    attributes: &attributes,
                })],
            },
            fragment: Some(wgpu::FragmentState {
                module: &module,
                entry_point: Some("fragment"),
                compilation_options: wgpu::PipelineCompilationOptions::default(),
                targets: &[Some(wgpu::ColorTargetState {
                    format,
                    blend: Some(wgpu::BlendState::ALPHA_BLENDING),
                    write_mask: wgpu::ColorWrites::ALL,
                })],
            }),
            primitive: wgpu::PrimitiveState::default(),
            depth_stencil: None,
            multisample: wgpu::MultisampleState::default(),
            multiview_mask: None,
            cache: None,
        });
        self.mesh_pipelines.insert(format, pipeline.clone());
        pipeline
    }
}

#[pymethods]
impl NativeGpu {
    /// Queue an indexed triangle list into a target: Dear ImGui's output.
    ///
    /// `vertices` are ImGui's own 20-byte vertices -- position and uv as
    /// f32 pairs, then the colour as four bytes -- and `indices` are u32.
    /// `display` is `(x, y, width, height)`: the rectangle of ImGui's
    /// coordinates that covers the target. Each command is `(kind, id, x,
    /// y, width, height, first, count)`: the texture (`kind` 0 an uploaded
    /// texture, 1 a render target), the clip rectangle in target pixels,
    /// and which indices to draw. A command naming a texture that no
    /// longer exists is skipped, as is one clipped to nothing.
    #[allow(clippy::type_complexity)]
    fn mesh(
        &mut self,
        target: u32,
        vertices: &[u8],
        indices: &[u8],
        commands: Vec<(u8, u32, i64, i64, i64, i64, u32, u32)>,
        display: (f32, f32, f32, f32),
    ) -> PyResult<()> {
        let Some((format, target_width, target_height)) =
            self.targets.get(&target).map(|found| (found.format, found.width, found.height))
        else {
            return Err(PyKeyError::new_err(format!("no target {target}")));
        };
        if !vertices.len().is_multiple_of(MESH_VERTEX) || !indices.len().is_multiple_of(4) {
            return Err(PyValueError::new_err(
                "vertices are 20 bytes each and indices 4; the lengths do not divide",
            ));
        }
        if vertices.is_empty() || !(display.2 > 0.0 && display.3 > 0.0) {
            // A minimised window's display has no size.
            return Ok(());
        }
        let index_count = (indices.len() / 4) as u32;
        let pipeline = self.mesh_pipeline(format);
        let mut draws = Vec::with_capacity(commands.len());
        for (kind, id, x, y, width, height, first, count) in commands {
            if count == 0 || first.saturating_add(count) > index_count {
                continue;
            }
            let Some(scissor) = on_target(x, y, width, height, (target_width, target_height)) else {
                continue;
            };
            let group = match kind {
                0 => match self.images.get(&id) {
                    Some(image) => image.bind_group.clone(),
                    None => continue,
                },
                _ => match self.targets.get(&id) {
                    Some(source) if id != target => {
                        let entries = vec![
                            (0, Resource::Texture(source.view.clone())),
                            (1, Resource::Sampler(self.smooth_sampler.clone())),
                        ];
                        let binding = Binding { layout: self.image_layout.clone(), entries };
                        self.arena.group(&self.device, &binding)
                    }
                    _ => continue,
                },
            };
            draws.push((group, scissor, first, count));
        }
        if draws.is_empty() {
            return Ok(());
        }
        let display = [display.0, display.1, display.2, display.3];
        self.steps.push(Step::Mesh {
            target,
            pipeline,
            display: self.arena.push_uniforms(bytemuck::cast_slice(&display)),
            vertices: self.arena.push_vertices(vertices),
            indices: self.arena.push_indices(indices),
            draws,
            clear: None,
        });
        self.faults.check()
    }
}
