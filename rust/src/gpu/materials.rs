//! Sprite materials: the quad pipeline with the author's fragment.

use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;

use super::NativeGpu;
use super::arena::{Arena, Binding, Resource};
use super::frame::Blend;
use super::pipelines::{QuadPipelines, make_quad_pipelines};
use super::shaders::{MATERIAL_FRAGMENT, MATERIAL_PRELUDE, QUAD_VERTEX};

/// A sprite material: the quad pipeline with the author's fragment.
pub(super) struct Material {
    pub group_layout: wgpu::BindGroupLayout,
    pub uniform_bytes: usize,
    pub has_texture: bool,
    pub pipelines: QuadPipelines,
}

/// A material as some sprites are drawn with it.
pub(super) struct MaterialUse {
    pub material: u32,
    pub binding: Binding,
    /// Where its uniforms are, if it has any.
    pub uniforms: Option<u32>,
}

#[pymethods]
impl NativeGpu {
    /// Compile a sprite material and return its id.
    ///
    /// `source` is the author's part of the module: their uniforms as a
    /// `Params` struct at `@group(2) @binding(0)` when `uniform_bytes` is
    /// above zero, `material_texture` and `material_sampler` at bindings 1
    /// and 2 when `has_texture`, and `fn material(sprite: Sprite) ->
    /// vec4<f32>`. The engine's vertex stage, the sprite texture and the
    /// fragment entry point that calls `material` are added here, so a
    /// material sprite is placed exactly as any other sprite.
    ///
    /// A material that does not compile is a `ValueError`, with the
    /// compiler's message.
    #[pyo3(signature = (source, uniform_bytes, has_texture = false))]
    fn create_material(&mut self, source: &str, uniform_bytes: usize, has_texture: bool) -> PyResult<u32> {
        let scope = self.device.push_error_scope(wgpu::ErrorFilter::Validation);
        let module = self.device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("pyguara material"),
            source: wgpu::ShaderSource::Wgsl(
                format!("{QUAD_VERTEX}{MATERIAL_PRELUDE}{source}{MATERIAL_FRAGMENT}").into(),
            ),
        });
        let mut entries = Vec::new();
        if uniform_bytes > 0 {
            entries.push(wgpu::BindGroupLayoutEntry {
                binding: 0,
                visibility: wgpu::ShaderStages::FRAGMENT,
                ty: wgpu::BindingType::Buffer {
                    ty: wgpu::BufferBindingType::Uniform,
                    has_dynamic_offset: true,
                    min_binding_size: None,
                },
                count: None,
            });
        }
        if has_texture {
            entries.push(wgpu::BindGroupLayoutEntry {
                binding: 1,
                visibility: wgpu::ShaderStages::FRAGMENT,
                ty: wgpu::BindingType::Texture {
                    sample_type: wgpu::TextureSampleType::Float { filterable: true },
                    view_dimension: wgpu::TextureViewDimension::D2,
                    multisampled: false,
                },
                count: None,
            });
            entries.push(wgpu::BindGroupLayoutEntry {
                binding: 2,
                visibility: wgpu::ShaderStages::FRAGMENT,
                ty: wgpu::BindingType::Sampler(wgpu::SamplerBindingType::Filtering),
                count: None,
            });
        }
        let group_layout = self.device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("pyguara material"),
            entries: &entries,
        });
        let layout = self.device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("pyguara material"),
            bind_group_layouts: &[Some(&self.globals_layout), Some(&self.image_layout), Some(&group_layout)],
            ..Default::default()
        });
        let pipelines = make_quad_pipelines(&self.device, &layout, &module, &[Blend::Over, Blend::Add]);
        if let Some(error) = pollster::block_on(scope.pop()) {
            return Err(PyValueError::new_err(format!("the material does not compile: {error}")));
        }
        let id = self.next_material;
        self.next_material += 1;
        self.materials.insert(
            id,
            Material {
                group_layout,
                uniform_bytes,
                has_texture,
                pipelines,
            },
        );
        Ok(id)
    }

    /// Draw what is pushed from now on with a material, these uniforms and,
    /// if it takes one, this second texture -- until `clear_material`.
    #[pyo3(signature = (material, uniforms, texture = None))]
    fn set_material(&mut self, material: u32, uniforms: &[u8], texture: Option<u32>) -> PyResult<()> {
        let Some(found) = self.materials.get(&material) else {
            return Err(PyKeyError::new_err(format!("no material {material}")));
        };
        if uniforms.len() != found.uniform_bytes {
            return Err(PyValueError::new_err(format!(
                "the material's uniforms are {} bytes, got {}",
                found.uniform_bytes,
                uniforms.len()
            )));
        }
        let image = match (found.has_texture, texture) {
            (true, Some(id)) => match self.images.get(&id) {
                Some(image) => Some(image),
                None => return Err(PyKeyError::new_err(format!("no texture {id}"))),
            },
            (true, None) => return Err(PyValueError::new_err("the material samples a texture; none given")),
            (false, _) => None,
        };
        let mut entries = Vec::new();
        if found.uniform_bytes > 0 {
            entries.push((0, Resource::Uniforms(Arena::padded(found.uniform_bytes))));
        }
        if let Some(image) = image {
            let sampler = if image.smooth { &self.smooth_sampler } else { &self.sampler };
            entries.push((1, Resource::Texture(image.view.clone())));
            entries.push((2, Resource::Sampler(sampler.clone())));
        }
        let binding = Binding { layout: found.group_layout.clone(), entries };
        // Set again just as it was, the sprites go on in the same run.
        let same = self.material_uses.last().is_some_and(|last| {
            last.material == material
                && last.binding == binding
                && last.uniforms.is_none_or(|at| self.arena.holds_uniforms(at, uniforms))
        });
        if !same {
            let uniforms = (found.uniform_bytes > 0).then(|| self.arena.push_uniforms(uniforms));
            self.material_uses.push(MaterialUse { material, binding, uniforms });
        }
        self.current_material = Some(self.material_uses.len() - 1);
        Ok(())
    }

    /// Draw what is pushed from now on with the default fragment again.
    fn clear_material(&mut self) {
        self.current_material = None;
    }

    /// Free a sprite material. Unknown ids are ignored.
    ///
    /// Sprites already pushed with it this frame are dropped with it.
    fn destroy_material(&mut self, id: u32) {
        self.materials.remove(&id);
    }

    /// How many sprite materials are held.
    #[getter]
    fn material_count(&self) -> usize {
        self.materials.len()
    }
}
