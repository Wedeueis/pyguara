//! What a frame's steps read: uniforms, vertices and indices.
//!
//! Each kind is gathered in memory while the frame is built and sent in one
//! write to one buffer, which is kept for the next frame. Only a frame that
//! holds more than any before it makes a buffer. The bind groups over them are
//! kept too, by what they bind.

use std::collections::HashMap;

/// Where one step's uniforms may start: a multiple every adapter accepts.
const UNIFORM_STRIDE: usize = 256;

/// How many frames a bind group nothing uses is kept.
const KEPT_FRAMES: u64 = 8;

/// A buffer that is made again, twice the size, when it is too small.
pub(super) struct Growing {
    label: &'static str,
    usage: wgpu::BufferUsages,
    buffer: wgpu::Buffer,
}

impl Growing {
    pub(super) fn new(device: &wgpu::Device, label: &'static str, usage: wgpu::BufferUsages, bytes: usize) -> Self {
        let usage = usage | wgpu::BufferUsages::COPY_DST;
        Self { label, usage, buffer: Self::make(device, label, usage, bytes) }
    }

    fn make(device: &wgpu::Device, label: &'static str, usage: wgpu::BufferUsages, bytes: usize) -> wgpu::Buffer {
        device.create_buffer(&wgpu::BufferDescriptor {
            label: Some(label),
            size: bytes.next_power_of_two() as u64,
            usage,
            mapped_at_creation: false,
        })
    }

    /// Put these bytes at the start. Whether that took a new buffer.
    pub(super) fn write(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, bytes: &[u8]) -> bool {
        if bytes.is_empty() {
            return false;
        }
        let small = bytes.len() as u64 > self.buffer.size();
        if small {
            self.buffer = Self::make(device, self.label, self.usage, bytes.len());
        }
        queue.write_buffer(&self.buffer, 0, bytes);
        small
    }

    pub(super) fn buffer(&self) -> &wgpu::Buffer {
        &self.buffer
    }
}

/// Bytes of a frame's geometry: where they start, and how many.
#[derive(Clone, Copy)]
pub(super) struct Span {
    first: u64,
    bytes: u64,
}

impl Span {
    pub(super) fn of<'buffer>(self, buffer: &'buffer Growing) -> wgpu::BufferSlice<'buffer> {
        buffer.buffer.slice(self.first..self.first + self.bytes)
    }
}

/// One thing a bind group binds.
#[derive(Clone, PartialEq, Eq, Hash)]
pub(super) enum Resource {
    /// This many bytes of the frame's uniforms, from the offset given when
    /// the group is set.
    Uniforms(u64),
    Texture(wgpu::TextureView),
    Sampler(wgpu::Sampler),
}

/// What a bind group is made of, which is also what it is kept under.
#[derive(Clone, PartialEq, Eq, Hash)]
pub(super) struct Binding {
    pub(super) layout: wgpu::BindGroupLayout,
    /// Binding numbers and what is at each.
    pub(super) entries: Vec<(u32, Resource)>,
}

pub(super) struct Arena {
    uniform_bytes: Vec<u8>,
    vertex_bytes: Vec<u8>,
    index_bytes: Vec<u8>,
    uniforms: Growing,
    pub(super) vertices: Growing,
    pub(super) indices: Growing,
    /// Each with the frame it was last used in.
    groups: HashMap<Binding, (wgpu::BindGroup, u64)>,
    frame: u64,
}

impl Arena {
    pub(super) fn new(device: &wgpu::Device) -> Self {
        let make = |label, usage| Growing::new(device, label, usage, 16 * 1024);
        Self {
            uniform_bytes: Vec::new(),
            vertex_bytes: Vec::new(),
            index_bytes: Vec::new(),
            uniforms: make("pyguara uniforms", wgpu::BufferUsages::UNIFORM),
            vertices: make("pyguara vertices", wgpu::BufferUsages::VERTEX),
            indices: make("pyguara indices", wgpu::BufferUsages::INDEX),
            groups: HashMap::new(),
            frame: 0,
        }
    }

    /// Forget the frame's data. The buffers and the groups stay.
    pub(super) fn clear(&mut self) {
        self.uniform_bytes.clear();
        self.vertex_bytes.clear();
        self.index_bytes.clear();
        self.frame += 1;
        let frame = self.frame;
        self.groups.retain(|_, (_, used)| frame - *used <= KEPT_FRAMES);
    }

    /// The bytes a uniform block of this size takes in its buffer.
    pub(super) fn padded(bytes: usize) -> u64 {
        bytes.next_multiple_of(16) as u64
    }

    /// Add uniforms; the offset to set their group with.
    pub(super) fn push_uniforms(&mut self, bytes: &[u8]) -> u32 {
        let first = self.uniform_bytes.len();
        self.uniform_bytes.extend_from_slice(bytes);
        self.uniform_bytes.resize(first + bytes.len().next_multiple_of(UNIFORM_STRIDE), 0);
        first as u32
    }

    /// Whether the uniforms at an offset are these.
    pub(super) fn holds_uniforms(&self, offset: u32, bytes: &[u8]) -> bool {
        self.uniform_bytes[offset as usize..].starts_with(bytes)
    }

    pub(super) fn push_vertices(&mut self, bytes: &[u8]) -> Span {
        Self::push(&mut self.vertex_bytes, bytes)
    }

    pub(super) fn push_indices(&mut self, bytes: &[u8]) -> Span {
        Self::push(&mut self.index_bytes, bytes)
    }

    fn push(held: &mut Vec<u8>, bytes: &[u8]) -> Span {
        let first = held.len() as u64;
        held.extend_from_slice(bytes);
        Span { first, bytes: bytes.len() as u64 }
    }

    /// Send what the frame gathered. Groups are asked for after this: one
    /// over the uniforms is good only for the buffer they are in now.
    pub(super) fn upload(&mut self, device: &wgpu::Device, queue: &wgpu::Queue) {
        if self.uniforms.write(device, queue, &self.uniform_bytes) {
            let over_uniforms = |(_, bound): &(u32, Resource)| matches!(bound, Resource::Uniforms(_));
            self.groups.retain(|binding, _| !binding.entries.iter().any(over_uniforms));
        }
        self.vertices.write(device, queue, &self.vertex_bytes);
        self.indices.write(device, queue, &self.index_bytes);
    }

    /// The bind group over these, made the first time it is asked for.
    pub(super) fn group(&mut self, device: &wgpu::Device, binding: &Binding) -> wgpu::BindGroup {
        if let Some((group, used)) = self.groups.get_mut(binding) {
            *used = self.frame;
            return group.clone();
        }
        let entries: Vec<wgpu::BindGroupEntry> = binding
            .entries
            .iter()
            .map(|(number, bound)| wgpu::BindGroupEntry {
                binding: *number,
                resource: match bound {
                    Resource::Uniforms(bytes) => wgpu::BindingResource::Buffer(wgpu::BufferBinding {
                        buffer: self.uniforms.buffer(),
                        offset: 0,
                        size: wgpu::BufferSize::new(*bytes),
                    }),
                    Resource::Texture(view) => wgpu::BindingResource::TextureView(view),
                    Resource::Sampler(sampler) => wgpu::BindingResource::Sampler(sampler),
                },
            })
            .collect();
        let group = device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("pyguara step"),
            layout: &binding.layout,
            entries: &entries,
        });
        self.groups.insert(binding.clone(), (group.clone(), self.frame));
        group
    }

    /// Let go of the groups that read a texture about to be freed, which
    /// would otherwise keep its memory for a few frames more.
    pub(super) fn forget(&mut self, view: &wgpu::TextureView) {
        let reads = |(_, bound): &(u32, Resource)| matches!(bound, Resource::Texture(held) if held == view);
        self.groups.retain(|binding, _| !binding.entries.iter().any(reads));
    }

    /// How many bind groups are kept.
    pub(super) fn kept_groups(&self) -> usize {
        self.groups.len()
    }
}
