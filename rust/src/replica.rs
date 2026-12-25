//! A guest's view of replicated state: snapshots in, blended values out.
//!
//! `ReplicationClient` hands over each spawn and each snapshot message as the
//! bytes it received, and asks once a frame for the components to be written
//! as they are at the render tick. Which entity a record belongs to, whether it
//! is newer, the history and the blending are all decided here, so a message is
//! one crossing and so is a frame.
//!
//! A record is kept as the bytes that arrived and read when it is drawn. The
//! arithmetic is the Python codecs', in the same order and in f64, so the result
//! is bit for bit what their `decode` and `blend` give. Python's float `%` is
//! floored, not truncated; `py_mod` reproduces it.
//!
//! A field of any other codec -- an integer, a flag, an enum, a name -- is a
//! Python object. Its codec decodes it, once for each different value.

use std::collections::HashMap;
use std::f64::consts::{PI, TAU};

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyTuple};

use crate::vector::Point;

/// Samples kept per remote, as `replication._HISTORY`.
const DEFAULT_HISTORY: usize = 16;
/// Decoded values remembered for each Python field, before they are forgotten.
const VALUES_KEPT: usize = 1024;

#[derive(Clone, Copy)]
enum Int {
    I16,
    I32,
    U8,
    U16,
}

impl Int {
    fn parse(code: &str) -> PyResult<Self> {
        match code {
            "h" => Ok(Int::I16),
            "i" => Ok(Int::I32),
            "B" => Ok(Int::U8),
            "H" => Ok(Int::U16),
            other => Err(PyValueError::new_err(format!(
                "no interpolated field is packed as {other:?}"
            ))),
        }
    }

    fn width(self) -> usize {
        match self {
            Int::U8 => 1,
            Int::I16 | Int::U16 => 2,
            Int::I32 => 4,
        }
    }

    /// Read one little-endian value. The caller has checked it fits.
    fn read(self, bytes: &[u8]) -> f64 {
        match self {
            Int::I16 => f64::from(i16::from_le_bytes([bytes[0], bytes[1]])),
            Int::I32 => f64::from(i32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]])),
            Int::U8 => f64::from(bytes[0]),
            Int::U16 => f64::from(u16::from_le_bytes([bytes[0], bytes[1]])),
        }
    }
}

/// How one field decodes and blends; mirrors a codec in `pyguara/net/schema.py`.
enum Field {
    /// `Quantised`: `packed * step`, blended linearly.
    Scalar { int: Int, step: f64 },
    /// `QuantisedVector`: two of `Scalar`, snapping past `snap_squared`.
    Vector { int: Int, step: f64, snap_squared: Option<f64> },
    /// `Angle`: `packed / steps * tau`, blended the short way round.
    Angle { int: Int, steps: f64 },
    /// Any other codec, called to decode and, if it blends, to blend.
    Python { size: usize, codec: PythonCodec },
}

/// A codec's own functions, and the values they have given.
struct PythonCodec {
    decode: Py<PyAny>,
    blend: Option<Py<PyAny>>,
    known: HashMap<Vec<u8>, Py<PyAny>>,
}

/// How `ComponentSchema.native_spec` describes a field.
#[derive(FromPyObject)]
enum FieldSpec {
    /// `(kind, int_code, parameter, snap_squared)`.
    Native(String, String, f64, Option<f64>),
    /// `(size, decode, blend)`.
    Python(usize, Py<PyAny>, Option<Py<PyAny>>),
}

impl PythonCodec {
    /// The value these bytes stand for. Raises what the codec raises.
    fn value(&mut self, py: Python<'_>, bytes: &[u8]) -> PyResult<Py<PyAny>> {
        if let Some(value) = self.known.get(bytes) {
            return Ok(value.clone_ref(py));
        }
        let value = self.decode.call1(py, (PyBytes::new(py, bytes),))?;
        // One that can change in place has no hash, and is nobody else's.
        if value.bind(py).hash().is_ok() {
            if self.known.len() >= VALUES_KEPT {
                self.known.clear();
            }
            self.known.insert(bytes.to_vec(), value.clone_ref(py));
        }
        Ok(value)
    }
}

impl Field {
    fn parse(spec: FieldSpec) -> PyResult<Self> {
        let (kind, code, parameter, snap_squared) = match spec {
            FieldSpec::Python(size, decode, blend) => {
                let codec = PythonCodec { decode, blend, known: HashMap::new() };
                return Ok(Field::Python { size, codec });
            }
            FieldSpec::Native(kind, code, parameter, snap) => (kind, code, parameter, snap),
        };
        let int = Int::parse(&code)?;
        match kind.as_str() {
            "scalar" => Ok(Field::Scalar { int, step: parameter }),
            "vector" => Ok(Field::Vector { int, step: parameter, snap_squared }),
            "angle" => Ok(Field::Angle { int, steps: parameter }),
            other => Err(PyValueError::new_err(format!("no field kind {other:?}"))),
        }
    }

    fn bytes(&self) -> usize {
        match self {
            Field::Scalar { int, .. } | Field::Angle { int, .. } => int.width(),
            Field::Vector { int, .. } => 2 * int.width(),
            Field::Python { size, .. } => *size,
        }
    }

    /// The field's value from its bytes.
    fn value(&mut self, py: Python<'_>, bytes: &[u8]) -> PyResult<Py<PyAny>> {
        match self {
            Field::Scalar { int, step } => float(py, int.read(bytes) * *step),
            Field::Angle { int, steps } => float(py, int.read(bytes) / *steps * TAU),
            Field::Vector { int, step, .. } => {
                point(py, int.read(bytes) * *step, int.read(&bytes[int.width()..]) * *step)
            }
            Field::Python { codec, .. } => codec.value(py, bytes),
        }
    }

    /// The field's value `amount` of the way from `older` to `newer`. One that
    /// is the same in both is written as it is.
    fn blend(
        &mut self,
        py: Python<'_>,
        older: &[u8],
        newer: &[u8],
        amount: f64,
    ) -> PyResult<Py<PyAny>> {
        if older == newer {
            return self.value(py, older);
        }
        match self {
            Field::Scalar { int, step } => {
                let (old, new) = (int.read(older) * *step, int.read(newer) * *step);
                float(py, old + (new - old) * amount)
            }
            Field::Angle { int, steps } => {
                let old = int.read(older) / *steps * TAU;
                let new = int.read(newer) / *steps * TAU;
                let difference = py_mod(new - old + PI, TAU) - PI;
                float(py, old + difference * amount)
            }
            Field::Vector { int, step, snap_squared } => {
                let lane = int.width();
                let (old_x, old_y) = (int.read(older) * *step, int.read(&older[lane..]) * *step);
                let (new_x, new_y) = (int.read(newer) * *step, int.read(&newer[lane..]) * *step);
                let (delta_x, delta_y) = (new_x - old_x, new_y - old_y);
                if snap_squared.is_some_and(|snap| delta_x * delta_x + delta_y * delta_y > snap) {
                    point(py, new_x, new_y)
                } else {
                    point(py, old_x + delta_x * amount, old_y + delta_y * amount)
                }
            }
            Field::Python { codec, .. } => {
                let old = codec.value(py, older)?;
                if codec.blend.is_none() {
                    return Ok(old);
                }
                let new = codec.value(py, newer)?;
                let blend = codec.blend.as_ref().expect("checked just above");
                blend.call1(py, (old, new, amount))
            }
        }
    }
}

fn float(py: Python<'_>, value: f64) -> PyResult<Py<PyAny>> {
    Ok(value.into_pyobject(py)?.into_any().unbind())
}

fn point(py: Python<'_>, x: f64, y: f64) -> PyResult<Py<PyAny>> {
    Ok(Point::of(x, y).into_pyobject(py)?.into_any().unbind())
}

/// One registered component: its size on the wire, its fields in wire order,
/// and `writer(component, *values)`.
struct Component {
    size: usize,
    fields: Vec<Field>,
    writer: Py<PyAny>,
}

impl Component {
    /// Write the component as it is at one sample, or between two.
    fn write(
        &mut self,
        py: Python<'_>,
        target: &Py<PyAny>,
        older: &[u8],
        newer: &[u8],
        amount: f64,
    ) -> PyResult<()> {
        let mut arguments: Vec<Py<PyAny>> = Vec::with_capacity(self.fields.len() + 1);
        arguments.push(target.clone_ref(py));
        let mut at = 0usize;
        for field in &mut self.fields {
            let end = at + field.bytes();
            arguments.push(field.blend(py, &older[at..end], &newer[at..end], amount)?);
            at = end;
        }
        self.writer.call1(py, PyTuple::new(py, arguments)?)?;
        Ok(())
    }
}

/// How many bytes a record with this mask holds, or None if it names a
/// component there is not.
fn record_size(components: &[Component], mask: u64) -> Option<usize> {
    if mask >> components.len() != 0 {
        return None;
    }
    let carried = components.iter().enumerate().filter(|(index, _)| mask >> index & 1 == 1);
    Some(carried.map(|(_, component)| component.size).sum())
}

/// One accepted record: the tick it is the state at, and its bytes.
struct Sample {
    tick: i64,
    mask: u64,
    record: Box<[u8]>,
}

impl Sample {
    /// The bytes of one component, or None if the record does not carry it.
    fn part(&self, components: &[Component], index: usize) -> Option<&[u8]> {
        if self.mask >> index & 1 == 0 {
            return None;
        }
        let before = record_size(&components[..index], self.mask & ((1 << index) - 1))?;
        Some(&self.record[before..before + components[index].size])
    }
}

/// A component being written, and the bytes it was last written from, unless
/// that was from between two samples.
struct Written {
    index: usize,
    target: Py<PyAny>,
    from: Option<Vec<u8>>,
}

struct Remote {
    net_id: u32,
    history: Vec<Sample>,
    /// What to write, once the entity exists.
    writes: Vec<Written>,
}

impl Remote {
    fn keep(&mut self, sample: Sample, limit: usize) {
        self.history.push(sample);
        if self.history.len() > limit {
            self.history.remove(0);
        }
    }
}

/// A record of a message, read and not yet kept.
struct Arrived<'a> {
    net_id: u32,
    mask: u64,
    record: &'a [u8],
    /// The tick up to which the entity had stayed as the last record had it.
    held_until: Option<i64>,
}

/// Python's float `%`: the result takes the divisor's sign.
fn py_mod(value: f64, divisor: f64) -> f64 {
    let remainder = value % divisor;
    if remainder != 0.0 {
        if (divisor < 0.0) != (remainder < 0.0) {
            return remainder + divisor;
        }
        return remainder;
    }
    0.0f64.copysign(divisor)
}

/// Keeps every remote's recent states, and writes them as they were.
#[pyclass]
pub struct NativeInterpolator {
    components: Vec<Component>,
    remotes: HashMap<u64, Remote>,
    /// The remote that takes each network id's records.
    listening: HashMap<u32, u64>,
    history_limit: usize,
    mask_bytes: usize,
}

impl NativeInterpolator {
    /// Check that every value of a record can be decoded.
    fn check(&mut self, py: Python<'_>, record: &[u8], mask: u64) -> PyResult<()> {
        if record_size(&self.components, mask) != Some(record.len()) {
            return Err(PyValueError::new_err("a record does not fit its mask"));
        }
        let mut at = 0usize;
        for (index, component) in self.components.iter_mut().enumerate() {
            if mask >> index & 1 == 0 {
                continue;
            }
            for field in &mut component.fields {
                let end = at + field.bytes();
                // Any integer is a value of the others.
                if let Field::Python { codec, .. } = field {
                    codec.value(py, &record[at..end])?;
                }
                at = end;
            }
        }
        Ok(())
    }

    /// Split a message's sections into records, each checked to fit.
    fn read<'a>(&self, sections: &'a [u8], tick: i64) -> PyResult<Vec<Arrived<'a>>> {
        let short = || PyValueError::new_err("a snapshot ends in the middle of a record");
        let mut arrived = Vec::new();
        let mut rest = sections;
        while !rest.is_empty() {
            let (&[still, count], after) = rest.split_first_chunk::<2>().ok_or_else(short)?;
            rest = after;
            for _ in 0..count {
                let (id, after) = rest.split_first_chunk::<2>().ok_or_else(short)?;
                let (mask, after) = after.split_at_checked(self.mask_bytes).ok_or_else(short)?;
                let mask = mask.iter().rev().fold(0u64, |sum, &byte| sum << 8 | u64::from(byte));
                let size = record_size(&self.components, mask).ok_or_else(|| {
                    PyValueError::new_err("a record names a component that does not exist")
                })?;
                let (record, after) = after.split_at_checked(size).ok_or_else(short)?;
                rest = after;
                arrived.push(Arrived {
                    net_id: u32::from(u16::from_le_bytes(*id)),
                    mask,
                    record,
                    held_until: (still > 0).then(|| tick - i64::from(still)),
                });
            }
        }
        Ok(arrived)
    }
}

#[pymethods]
impl NativeInterpolator {
    /// Describe the schema.
    ///
    /// Args:
    ///     components: One entry per registered component, in mask order:
    ///         `(size_in_bytes, fields)`. A field is either
    ///         `(kind, int_code, parameter, snap_squared)`, with `kind` one of
    ///         "scalar" (parameter is the step), "vector" (the step) and
    ///         "angle" (the number of steps in a turn), or
    ///         `(size, decode, blend)` for any other codec, where
    ///         `decode(bytes)` gives the value and `blend(older, newer, amount)`
    ///         is None for one that holds.
    ///     writers: Per component, `writer(component, *values)`.
    ///     history: Samples kept per remote.
    #[new]
    #[pyo3(signature = (components, writers, history = DEFAULT_HISTORY))]
    fn new(
        components: Vec<(usize, Vec<FieldSpec>)>,
        writers: Vec<Py<PyAny>>,
        history: usize,
    ) -> PyResult<Self> {
        if writers.len() != components.len() {
            return Err(PyValueError::new_err("one writer entry per component"));
        }
        if components.len() > 32 {
            return Err(PyValueError::new_err("a record mask holds at most 32 components"));
        }
        let mut parsed = Vec::with_capacity(components.len());
        for ((size, specs), writer) in components.into_iter().zip(writers) {
            let fields = specs.into_iter().map(Field::parse).collect::<PyResult<Vec<_>>>()?;
            let bytes: usize = fields.iter().map(Field::bytes).sum();
            if bytes != size {
                return Err(PyValueError::new_err(format!(
                    "fields take {bytes} bytes but the component is {size}"
                )));
            }
            parsed.push(Component { size, fields, writer });
        }
        Ok(Self {
            // As `ReplicationSchema.mask_format`.
            mask_bytes: if parsed.len() <= 16 { 2 } else { 4 },
            components: parsed,
            remotes: HashMap::new(),
            listening: HashMap::new(),
            history_limit: history.max(1),
        })
    }

    /// Start keeping a remote, from the record its spawn carried. Records for
    /// `net_id` go to it from here on.
    ///
    /// Raises:
    ///     ValueError: If the record does not match its mask, or a value is
    ///         invalid. Nothing is kept.
    fn begin(
        &mut self,
        py: Python<'_>,
        handle: u64,
        net_id: u16,
        tick: i64,
        record: &[u8],
        mask: u64,
    ) -> PyResult<()> {
        self.check(py, record, mask)?;
        let net_id = u32::from(net_id);
        let first = Sample { tick, mask, record: record.into() };
        self.remotes.insert(handle, Remote { net_id, history: vec![first], writes: Vec::new() });
        self.listening.insert(net_id, handle);
        Ok(())
    }

    /// Take a snapshot message's records: sections of `still`, `count` and
    /// `count` records, each an id, a mask and its bytes.
    ///
    /// Args:
    ///     sections: The message, after its header.
    ///     tick: The tick it is the state at. Where a section's `still` is not
    ///         0, its entities had not changed until that many ticks before.
    ///
    /// Returns:
    ///     How many records had nobody to go to, and how many were older than
    ///     one already here.
    ///
    /// Raises:
    ///     ValueError: If anything in it cannot be read. Nothing is kept.
    fn snapshot(&mut self, py: Python<'_>, sections: &[u8], tick: i64) -> PyResult<(usize, usize)> {
        let arrived = self.read(sections, tick)?;
        for one in &arrived {
            self.check(py, one.record, one.mask)?;
        }
        let (mut unknown, mut stale) = (0usize, 0usize);
        for one in arrived {
            let handle = self.listening.get(&one.net_id);
            let Some(remote) = handle.and_then(|handle| self.remotes.get_mut(handle)) else {
                unknown += 1;
                continue;
            };
            let last = remote.history.last().expect("a remote has its spawn's record");
            if tick < last.tick {
                stale += 1;
                continue;
            }
            if tick == last.tick {
                // Its spawn may be stamped with the tick it was in the middle of.
                remote.history.pop();
            }
            if let Some((until, last)) = one.held_until.zip(remote.history.last()) {
                if until > last.tick {
                    let held = Sample { tick: until, mask: last.mask, record: last.record.clone() };
                    remote.keep(held, self.history_limit);
                }
            }
            let sample = Sample { tick, mask: one.mask, record: one.record.into() };
            remote.keep(sample, self.history_limit);
        }
        Ok((unknown, stale))
    }

    /// Send a network id's records to nobody. What its remote has is still
    /// drawn, until it is forgotten.
    fn end(&mut self, net_id: u16) {
        self.listening.remove(&u32::from(net_id));
    }

    /// Write components of a remote, given as `(index, component)`, as its
    /// oldest kept record has them.
    fn place(
        &mut self,
        py: Python<'_>,
        handle: u64,
        components: Vec<(usize, Py<PyAny>)>,
    ) -> PyResult<()> {
        self.check_indices(&components)?;
        let Some(remote) = self.remotes.get(&handle) else { return Ok(()) };
        for (index, target) in components {
            if let Some(part) = remote.history[0].part(&self.components, index) {
                let part = part.to_vec();
                self.components[index].write(py, &target, &part, &part, 0.0)?;
            }
        }
        Ok(())
    }

    /// Start writing these components of a remote, given as
    /// `(index, component)`.
    fn activate(&mut self, handle: u64, components: Vec<(usize, Py<PyAny>)>) -> PyResult<()> {
        self.check_indices(&components)?;
        if let Some(remote) = self.remotes.get_mut(&handle) {
            remote.writes = components
                .into_iter()
                .map(|(index, target)| Written { index, target, from: None })
                .collect();
        }
        Ok(())
    }

    /// Forget a remote and everything kept for it.
    fn forget(&mut self, handle: u64) {
        if let Some(remote) = self.remotes.remove(&handle) {
            if self.listening.get(&remote.net_id) == Some(&handle) {
                self.listening.remove(&remote.net_id);
            }
        }
    }

    /// How many remotes are kept. For tests.
    fn __len__(&self) -> usize {
        self.remotes.len()
    }

    /// The newest record of every remote still being sent, as `(net_id, bytes)`
    /// by id.
    fn records<'py>(&self, py: Python<'py>) -> Vec<(u32, Bound<'py, PyBytes>)> {
        let mut newest: Vec<_> = self
            .listening
            .iter()
            .filter_map(|(&net_id, handle)| {
                let sample = self.remotes.get(handle)?.history.last()?;
                Some((net_id, PyBytes::new(py, &sample.record)))
            })
            .collect();
        newest.sort_unstable_by_key(|(net_id, _)| *net_id);
        newest
    }

    /// Write every active remote's components as they are at `render`.
    ///
    /// Past the newest sample they stay at it, before the oldest they stay at
    /// that, and between two they are blended. A component that is the same in
    /// both is written once, not every frame.
    ///
    /// Returns:
    ///     How many components were written.
    fn interpolate(&mut self, py: Python<'_>, render: f64) -> PyResult<usize> {
        let mut written = 0usize;
        let components = &mut self.components;
        for remote in self.remotes.values_mut() {
            let history = &remote.history;
            let newer = history.partition_point(|sample| sample.tick as f64 <= render);
            let between = newer > 0 && newer < history.len();
            let older = newer.saturating_sub(1);
            let amount = if between {
                let (from, to) = (history[older].tick, history[newer].tick);
                (render - from as f64) / (to - from) as f64
            } else {
                0.0
            };
            for write in &mut remote.writes {
                // Without one, it begins with the newer sample.
                let Some(old) = history[older].part(components, write.index) else { continue };
                let new = if between { history[newer].part(components, write.index) } else { None };
                // One that ends with the older sample stays as it last was.
                let new = new.filter(|new| *new != old);
                if new.is_none() && write.from.as_deref() == Some(old) {
                    continue;
                }
                let component = &mut components[write.index];
                component.write(py, &write.target, old, new.unwrap_or(old), amount)?;
                write.from = if new.is_none() { Some(old.to_vec()) } else { None };
                written += 1;
            }
            if between {
                remote.history.drain(..older.saturating_sub(1));
            }
        }
        Ok(written)
    }
}

impl NativeInterpolator {
    fn check_indices(&self, components: &[(usize, Py<PyAny>)]) -> PyResult<()> {
        match components.iter().find(|(index, _)| *index >= self.components.len()) {
            Some((index, _)) => Err(PyValueError::new_err(format!("there is no component {index}"))),
            None => Ok(()),
        }
    }
}
