//! The instanced quad pipeline, by target format and by blend.

use std::collections::HashMap;

use super::{HDR_FORMAT, TARGET_FORMAT};
use super::effects::{BLEND_ADD, BLEND_ALPHA};
use super::frame::Blend;
use super::primitives::Instance;

/// The quad pipeline by target format and blend.
pub(super) type QuadPipelines = HashMap<(wgpu::TextureFormat, Blend), wgpu::RenderPipeline>;

/// The quad pipelines over one module: both target formats, these blends.
pub(super) fn make_quad_pipelines(
    device: &wgpu::Device,
    layout: &wgpu::PipelineLayout,
    module: &wgpu::ShaderModule,
    blends: &[Blend],
) -> QuadPipelines {
    let mut pipelines = HashMap::new();
    for format in [TARGET_FORMAT, HDR_FORMAT] {
        for &blend in blends {
            pipelines.insert((format, blend), make_quad_pipeline(device, layout, module, format, blend));
        }
    }
    pipelines
}

/// The instanced quad pipeline over `module`'s `vertex` and `fragment`:
/// the default one, or a material's, which shares the vertex stage.
fn make_quad_pipeline(
    device: &wgpu::Device,
    layout: &wgpu::PipelineLayout,
    module: &wgpu::ShaderModule,
    format: wgpu::TextureFormat,
    blend: Blend,
) -> wgpu::RenderPipeline {
    // Adding scales the source by its alpha too, so a faded glow is faint,
    // and leaves the target's own alpha as it was.
    let (over, own_alpha) = if blend == Blend::Add {
        (wgpu::BlendFactor::One, wgpu::BlendFactor::Zero)
    } else {
        (wgpu::BlendFactor::OneMinusSrcAlpha, wgpu::BlendFactor::One)
    };
    let attributes = wgpu::vertex_attr_array![
        0 => Float32x2, 1 => Float32x2, 2 => Float32x2, 3 => Float32x2,
        4 => Float32x2, 5 => Float32x4, 6 => Float32x4
    ];
    device.create_render_pipeline(&wgpu::RenderPipelineDescriptor {
        label: Some("pyguara quads"),
        layout: Some(layout),
        vertex: wgpu::VertexState {
            module,
            entry_point: Some("vertex"),
            compilation_options: wgpu::PipelineCompilationOptions::default(),
            buffers: &[Some(wgpu::VertexBufferLayout {
                array_stride: std::mem::size_of::<Instance>() as u64,
                step_mode: wgpu::VertexStepMode::Instance,
                attributes: &attributes,
            })],
        },
        fragment: Some(wgpu::FragmentState {
            module,
            entry_point: Some("fragment"),
            compilation_options: wgpu::PipelineCompilationOptions::default(),
            targets: &[Some(wgpu::ColorTargetState {
                format,
                // Straight alpha, which is what the textures hold: a
                // glyph is its colour with coverage in alpha.
                blend: (blend != Blend::Replace).then_some(wgpu::BlendState {
                    color: wgpu::BlendComponent {
                        src_factor: wgpu::BlendFactor::SrcAlpha,
                        dst_factor: over,
                        operation: wgpu::BlendOperation::Add,
                    },
                    alpha: wgpu::BlendComponent {
                        src_factor: own_alpha,
                        dst_factor: over,
                        operation: wgpu::BlendOperation::Add,
                    },
                }),
                write_mask: wgpu::ColorWrites::ALL,
            })],
        }),
        primitive: wgpu::PrimitiveState::default(),
        depth_stencil: None,
        multisample: wgpu::MultisampleState::default(),
        multiview_mask: None,
        cache: None,
    })
}

pub(super) fn blend_state(blend: u8) -> Option<wgpu::BlendState> {
    match blend {
        BLEND_ADD => Some(wgpu::BlendState {
            color: wgpu::BlendComponent {
                src_factor: wgpu::BlendFactor::One,
                dst_factor: wgpu::BlendFactor::One,
                operation: wgpu::BlendOperation::Add,
            },
            alpha: wgpu::BlendComponent {
                src_factor: wgpu::BlendFactor::One,
                dst_factor: wgpu::BlendFactor::One,
                operation: wgpu::BlendOperation::Add,
            },
        }),
        BLEND_ALPHA => Some(wgpu::BlendState::ALPHA_BLENDING),
        _ => None,
    }
}
