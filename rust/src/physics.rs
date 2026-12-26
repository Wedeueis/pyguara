//! A Rapier world behind `RapierEngine` (`pyguara/physics/backends/rapier_impl.py`).
//!
//! The engine's physics, built to the contract `IPhysicsEngine` documents,
//! in pixels and seconds. Bodies and colliders carry an
//! owner slot that Python maps to an entity id, so nothing here knows what
//! an entity is.
//!
//! Two places where Chipmunk's behaviour is reproduced on purpose:
//!
//! - Friction and restitution combine by multiplying, as Chipmunk does, not
//!   by Rapier's default average.
//! - Two shapes in the same non-zero group never touch, which Rapier's
//!   group bits cannot say, so a hook filters those pairs.
//!
//! Queries read the broad phase, which only a step refreshes. A change since
//! the last step -- a body created, moved or removed -- is flushed with a
//! collision pass before the next query, so a query sees the world as it
//! now is, as Chipmunk's does.

use std::collections::{HashMap, HashSet};

use pyo3::exceptions::{PyKeyError, PyValueError};
use pyo3::prelude::*;
use rapier2d_f64::parry::bounding_volume::Aabb;
use rapier2d_f64::parry::query::intersection_test;
use rapier2d_f64::parry::shape::{Ball, Capsule, Cuboid, TriMesh};
use rapier2d_f64::parry::transformation::hertel_mehlhorn;
use rapier2d_f64::prelude::*;

/// Mask that a query accepts everything with.
const FULL_MASK: u32 = u32::MAX;

/// Who is asking a query: its category, its mask, and its group.
type Layer = (u32, u32, u32);

/// A query by nobody in particular, which finds everything `mask` names.
fn anyone(mask: u32) -> Layer {
    (FULL_MASK, mask, 0)
}

/// How much of a gear's accumulated error each solver step takes out.
const GEAR_CORRECTION: f64 = 0.2;

/// Refuse a number that would spread through the world and never leave it.
fn finite(what: &str, values: &[f64]) -> PyResult<()> {
    match values.iter().find(|value| !value.is_finite()) {
        Some(value) => Err(PyValueError::new_err(format!("{what} must be finite, got {value}"))),
        None => Ok(()),
    }
}

/// Refuse a number below zero, or not finite.
fn not_negative(what: &str, value: f64) -> PyResult<()> {
    if value.is_finite() && value >= 0.0 {
        return Ok(());
    }
    Err(PyValueError::new_err(format!("{what} must be 0 or more, got {value}")))
}

/// Refuse a size that is not above zero, or not finite.
fn positive(what: &str, value: f64) -> PyResult<()> {
    if value.is_finite() && value > 0.0 {
        return Ok(());
    }
    Err(PyValueError::new_err(format!("{what} must be above 0, got {value}")))
}

/// The angle a rotation went through, by the shorter way round.
fn turned(from: f64, to: f64) -> f64 {
    let turn = std::f64::consts::TAU;
    let delta = (to - from).rem_euclid(turn);
    if delta > turn / 2.0 { delta - turn } else { delta }
}

/// Pixels in one of Rapier's length units: its tolerances are tuned for
/// metre-sized bodies, and the engine's are tens of pixels.
const PIXELS_PER_UNIT: f64 = 100.0;

fn pack(id: u32, generation: u32) -> u64 {
    (u64::from(generation) << 32) | u64::from(id)
}

fn unpack(handle: u64) -> (u32, u32) {
    (handle as u32, (handle >> 32) as u32)
}

fn owner_of(user_data: u128) -> u64 {
    user_data as u64
}

fn group_of(user_data: u128) -> u32 {
    (user_data >> 64) as u32
}

/// A pair of colliders, smaller handle first.
type Pair = (ColliderHandle, ColliderHandle);

fn pair(first: ColliderHandle, second: ColliderHandle) -> Pair {
    if first.into_raw_parts() <= second.into_raw_parts() {
        (first, second)
    } else {
        (second, first)
    }
}

fn collider_key(handle: ColliderHandle) -> u64 {
    let (id, generation) = handle.into_raw_parts();
    pack(id, generation)
}

/// A swept move: `(x, y, remainder_x, remainder_y, blocker_x, blocker_y)`,
/// blockers as owner slots.
type Swept = (f64, f64, f64, f64, Option<u64>, Option<u64>);

/// One body for `step_bodies`: box centre, collider offset, half extents
/// before the skin, velocity, remainder, the body's own owner slot, and
/// its layer.
type StepRow = (f64, f64, f64, f64, f64, f64, f64, f64, f64, f64, Option<u64>, Layer);

/// A capsule filling a `width` by `height` box, along its longer side.
fn capsule(width: f64, height: f64) -> Capsule {
    let radius = width.min(height) / 2.0;
    let reach = width.max(height) / 2.0 - radius;
    let end = if height >= width { Vector::new(0.0, reach) } else { Vector::new(reach, 0.0) };
    Capsule::new(-end, end, radius)
}

/// A solid polygon from its outline, split into convex pieces if it needs it.
fn polygon(points: &[(f64, f64)]) -> PyResult<SharedShape> {
    if points.len() < 3 {
        return Err(PyValueError::new_err("a polygon needs at least three points"));
    }
    let mut outline: Vec<Vector> = points.iter().map(|&(x, y)| Vector::new(x, y)).collect();
    let count = outline.len();
    let cross = |i: usize| {
        let (a, b, c) = (outline[i], outline[(i + 1) % count], outline[(i + 2) % count]);
        (b - a).perp_dot(c - b)
    };
    let turns: Vec<f64> = (0..count).map(cross).collect();
    if turns.iter().all(|turn| turn.abs() < 1e-9) {
        return Err(PyValueError::new_err("a polygon's points are all on one line"));
    }
    let convex = turns.iter().all(|turn| *turn >= 0.0) || turns.iter().all(|turn| *turn <= 0.0);
    if convex {
        return SharedShape::convex_hull(&outline)
            .ok_or_else(|| PyValueError::new_err("a polygon's points enclose no area"));
    }
    let area: f64 = (0..count).map(|i| outline[i].perp_dot(outline[(i + 1) % count])).sum();
    if area < 0.0 {
        // The decomposition expects a counter-clockwise outline.
        outline.reverse();
    }
    // Exact: triangles, then merged back into as few convex pieces as fit.
    let crossed = || PyValueError::new_err("a polygon's outline crosses itself");
    let mesh = TriMesh::from_polygon(outline.clone()).ok_or_else(crossed)?;
    let pieces: Option<Vec<(Pose, SharedShape)>> = hertel_mehlhorn(&outline, mesh.indices())
        .into_iter()
        .map(|piece| SharedShape::convex_polyline(piece).map(|shape| (Pose::IDENTITY, shape)))
        .collect();
    pieces.filter(|pieces| !pieces.is_empty()).map(SharedShape::compound).ok_or_else(crossed)
}

/// Drops contacts between shapes in the same non-zero group, pairs the
/// collision system asked not to resolve, and a one-way surface's contacts
/// from its pass-through side.
struct Filter<'a> {
    suppressed: &'a HashSet<Pair>,
    /// One-way colliders, by the world-space normal of their solid face.
    one_way: &'a HashMap<ColliderHandle, Vector>,
}

impl Filter<'_> {
    fn allows(&self, context: &PairFilterContext) -> bool {
        let first = group_of(context.colliders[context.collider1].user_data);
        let second = group_of(context.colliders[context.collider2].user_data);
        if first != 0 && first == second {
            return false;
        }
        !self.suppressed.contains(&pair(context.collider1, context.collider2))
    }
}

impl PhysicsHooks for Filter<'_> {
    fn filter_contact_pair(&self, context: &PairFilterContext) -> Option<SolverFlags> {
        self.allows(context).then_some(SolverFlags::COMPUTE_RIGID_IMPULSES)
    }

    /// The one-way rule, every solver step: a contact
    /// whose normal does not point from the platform out of its solid face
    /// is dropped for that step. The normal, not a velocity, because a
    /// body at the top of a jump has none while it still overlaps.
    fn modify_solver_contacts(&self, context: &mut ContactModificationContext) {
        let ModifiableContacts::Rigid(manifold) = &mut context.contacts else {
            return;
        };
        for (handle, sign) in [(context.collider1, 1.0), (context.collider2, -1.0)] {
            let Some(solid) = self.one_way.get(&handle) else {
                continue;
            };
            // The normal runs from collider1 to collider2: platform to the
            // other body when the platform is first, flipped when second.
            let towards_other = *manifold.normal * sign;
            if towards_other.dot(*solid) <= 0.0 {
                manifold.solver_contacts.clear();
                return;
            }
        }
    }

    fn filter_intersection_pair(&self, context: &PairFilterContext) -> bool {
        // A sensor reports its overlaps whatever the collision system said.
        let first = group_of(context.colliders[context.collider1].user_data);
        let second = group_of(context.colliders[context.collider2].user_data);
        first == 0 || first != second
    }
}

/// One pair touching during a step: where and how hard, and which sides
/// are sensors.
#[derive(Clone, Copy)]
struct Touch {
    /// Where the hardest of the step's contacts was, and its normal.
    point: Vector,
    normal: Vector,
    hardest: f64,
    /// Over the whole step.
    impulse: f64,
    /// The two colliders' owners, kept so an end can still name them after
    /// a collider is removed.
    owners: (u64, u64),
    sensors: (bool, bool),
}

impl Touch {
    /// An overlap with no contact point: a sensor, or a declined pair.
    fn still(owners: (u64, u64), sensors: (bool, bool)) -> Self {
        Touch {
            point: Vector::ZERO,
            normal: Vector::new(0.0, 1.0),
            hardest: 0.0,
            impulse: 0.0,
            owners,
            sensors,
        }
    }

    /// Take in the same pair as a later substep left it.
    fn add(&mut self, later: &Touch) {
        self.impulse += later.impulse;
        if later.hardest > self.hardest {
            (self.point, self.normal, self.hardest) = (later.point, later.normal, later.hardest);
        }
    }
}

/// Two bodies whose rotations are geared: as the first turns by an angle,
/// the second turns by `ratio` times it.
///
/// Rapier has no such joint. The velocities are put right before each solver
/// step, with what is still off taken out over the next ones.
struct Gear {
    /// The joint that holds the pair, free on every axis.
    joint: ImpulseJointHandle,
    first: RigidBodyHandle,
    second: RigidBodyHandle,
    ratio: f64,
    /// Their angles when last looked at, and how far the second is ahead.
    angles: (f64, f64),
    ahead: f64,
}

/// One collision event for Python: kind (0 begin, 1 persist, 2 end), the
/// two colliders and their owners, the contact point, normal and impulse,
/// and the sensor's owner, if a sensor is involved.
type Event = (u8, u64, u64, u64, u64, f64, f64, f64, f64, f64, Option<u64>);

/// A Rapier world, its bodies and colliders, and the contacts between them.
#[pyclass]
pub struct NativePhysicsWorld {
    world: PhysicsWorld,
    substeps: usize,
    /// A change since the broad phase was last brought up to date.
    stale: bool,
    /// Bodies whose force was applied since the last step, to clear after it.
    forced: Vec<RigidBodyHandle>,
    /// Mass a dynamic body was given before it had a collider; Chipmunk
    /// replaces it with the colliders' own mass once one has density.
    pending_mass: HashMap<RigidBodyHandle, f64>,
    /// Pairs the collision system asked not to resolve, while they overlap.
    suppressed: HashSet<Pair>,
    /// One-way colliders and the normal of their solid face.
    one_way: HashMap<ColliderHandle, Vector>,
    /// Where each dynamic body was when `take_moved` last reported it.
    reported: HashMap<RigidBodyHandle, (f64, f64, f64)>,
    /// What touched after the last substep.
    touching: HashMap<Pair, Touch>,
    /// In the order they were made, so a world repeats itself exactly.
    gears: Vec<Gear>,
    /// Events since Python last took them.
    events: Vec<Event>,
    /// Whether anyone takes the events. Diffing every pair after every
    /// substep is the cost of reporting, and is skipped when nobody listens.
    reporting: bool,
}

impl NativePhysicsWorld {
    fn body_handle(handle: u64) -> RigidBodyHandle {
        let (id, generation) = unpack(handle);
        RigidBodyHandle::from_raw_parts(id, generation)
    }

    fn body(&self, handle: u64) -> PyResult<&RigidBody> {
        self.world
            .bodies
            .get(Self::body_handle(handle))
            .ok_or_else(|| PyKeyError::new_err("no such body"))
    }

    fn body_mut(&mut self, handle: u64) -> PyResult<&mut RigidBody> {
        self.world
            .bodies
            .get_mut(Self::body_handle(handle))
            .ok_or_else(|| PyKeyError::new_err("no such body"))
    }

    /// Bring the broad phase up to date if anything moved since it was.
    fn fresh(&mut self) {
        if self.stale {
            let filter = Filter { suppressed: &self.suppressed, one_way: &self.one_way };
            self.world.detect_collisions(&filter, &());
            self.stale = false;
        }
    }

    /// Whether a collider takes part: it is on, and so is its body.
    fn is_on(&self, collider: &Collider) -> bool {
        collider.is_enabled()
            && collider.parent().and_then(|parent| self.world.bodies.get(parent)).is_none_or(RigidBody::is_enabled)
    }

    /// Whether two colliders are on, and their shapes overlap where they now are.
    fn overlap(&self, first: ColliderHandle, second: ColliderHandle) -> bool {
        let (Some(a), Some(b)) = (self.world.colliders.get(first), self.world.colliders.get(second))
        else {
            return false;
        };
        self.is_on(a)
            && self.is_on(b)
            && intersection_test(a.position(), a.shape(), b.position(), b.shape())
                .is_ok_and(|hit| hit.intersecting)
    }

    /// What touches now: solid contacts, sensor overlaps, and suppressed
    /// pairs that still overlap, which Chipmunk keeps reporting.
    fn touching_now(&self) -> HashMap<Pair, Touch> {
        let mut now = HashMap::new();
        for contact in self.world.narrow_phase.contact_pairs() {
            if !contact.has_any_active_contact() {
                continue;
            }
            let Some((manifold, deepest)) = contact.find_deepest_contact() else {
                continue;
            };
            let point = self
                .world
                .colliders
                .get(contact.collider1)
                .map_or(Vector::ZERO, |c| c.position().transform_point(deepest.local_p1));
            let key = pair(contact.collider1, contact.collider2);
            let Some(owners) = self.owners(key) else { continue };
            // The normal points from collider1 to collider2; flip it when the
            // pair is stored the other way round.
            let normal = if key.0 == contact.collider1 {
                manifold.data.normal
            } else {
                -manifold.data.normal
            };
            now.insert(
                key,
                Touch {
                    point,
                    normal,
                    hardest: contact.total_impulse_magnitude(),
                    impulse: contact.total_impulse_magnitude(),
                    owners,
                    sensors: (false, false),
                },
            );
        }
        for (first, second, intersecting) in self.world.narrow_phase.intersection_pairs() {
            if !intersecting {
                continue;
            }
            let key = pair(first, second);
            let Some(owners) = self.owners(key) else { continue };
            let sensor = |handle| self.world.colliders.get(handle).is_some_and(|c| c.is_sensor());
            now.insert(key, Touch::still(owners, (sensor(key.0), sensor(key.1))));
        }
        for &suppressed in &self.suppressed {
            if !now.contains_key(&suppressed) && self.overlap(suppressed.0, suppressed.1)
                && let Some(owners) = self.owners(suppressed)
            {
                now.insert(suppressed, Touch::still(owners, (false, false)));
            }
        }
        now
    }

    fn owner_of_collider(&self, handle: ColliderHandle) -> Option<u64> {
        self.world.colliders.get(handle).map(|c| owner_of(c.user_data))
    }

    /// Whether neither collider of a pair belongs to an awake moving body.
    fn asleep(&self, key: Pair) -> bool {
        [key.0, key.1].into_iter().all(|handle| {
            self.world
                .colliders
                .get(handle)
                .and_then(|collider| collider.parent())
                .and_then(|parent| self.world.bodies.get(parent))
                .is_none_or(|body| body.is_fixed() || body.is_sleeping())
        })
    }

    fn owners(&self, key: Pair) -> Option<(u64, u64)> {
        Some((self.owner_of_collider(key.0)?, self.owner_of_collider(key.1)?))
    }

    /// Report a step's contacts against what touched before it.
    ///
    /// One event per pair and step, whatever the number of substeps, save
    /// that a pair that met and parted within the step begins and ends.
    ///
    /// Args:
    ///     met: Every pair that touched during the step.
    ///     now: Those that still do.
    fn record_events(&mut self, met: HashMap<Pair, Touch>, now: HashMap<Pair, Touch>) {
        let before = std::mem::replace(&mut self.touching, now);
        let mut began: Vec<(&Pair, &Touch)> = met.iter().collect();
        // A fixed order, so a seeded world reports its events the same way
        // every run; a `HashMap` iterates in a different order each time.
        began.sort_by_key(|(key, _)| (key.0.into_raw_parts(), key.1.into_raw_parts()));
        // A volume several shapes of one body are in says so once.
        let mut inside = HashSet::new();
        for (key, touch) in began {
            let persisting = before.contains_key(key);
            // As Chipmunk: a pair whose bodies are all asleep still touches,
            // and is not reported again until one of them wakes.
            if persisting && (!self.touching.contains_key(key) || self.asleep(*key)) {
                continue;
            }
            self.report(if persisting { 1 } else { 0 }, *key, touch, &mut inside);
        }
        let mut ended: Vec<(Pair, Touch)> = before
            .into_iter()
            .chain(met)
            .filter(|(key, _)| !self.touching.contains_key(key))
            .collect();
        ended.sort_by_key(|(key, _)| (key.0.into_raw_parts(), key.1.into_raw_parts()));
        ended.dedup_by_key(|(key, _)| *key);
        for (key, touch) in ended {
            self.suppressed.remove(&key);
            let parted = Touch { point: Vector::ZERO, normal: Vector::ZERO, impulse: 0.0, ..touch };
            self.report(2, key, &parted, &mut inside);
        }
    }

    /// Queue one event, or one for each of two sensors that overlap.
    fn report(&mut self, kind: u8, key: Pair, touch: &Touch, inside: &mut HashSet<(u64, u64)>) {
        let (first, second) = touch.owners;
        for (is_sensor, sensor, other) in [(touch.sensors.0, first, second), (touch.sensors.1, second, first)] {
            if is_sensor && (kind != 1 || inside.insert((sensor, other))) {
                self.events.push(Self::event(kind, key, touch, Some(sensor)));
            }
        }
        if touch.sensors == (false, false) {
            self.events.push(Self::event(kind, key, touch, None));
        }
    }

    /// Bring each gear's two bodies to the speeds its ratio asks for.
    fn turn_gears(&mut self, dt: f64) {
        let world = &mut self.world;
        // Rapier drops a joint with either of its bodies.
        self.gears.retain(|gear| world.impulse_joints.get(gear.joint).is_some());
        for gear in &mut self.gears {
            let (Some(first), Some(second)) = (world.bodies.get(gear.first), world.bodies.get(gear.second)) else {
                continue;
            };
            let angles = (first.rotation().angle(), second.rotation().angle());
            gear.ahead += turned(gear.angles.1, angles.1) - gear.ratio * turned(gear.angles.0, angles.0);
            gear.angles = angles;
            if first.is_sleeping() && second.is_sleeping() {
                continue;
            }
            // How readily each turns: not at all, for one nothing can push.
            let ease = |body: &RigidBody| {
                if body.is_dynamic() && body.is_enabled() && !body.is_rotation_locked() {
                    body.mass_properties().effective_world_inv_inertia
                } else {
                    0.0
                }
            };
            let (ease_first, ease_second) = (ease(first), ease(second));
            let shared = ease_second + gear.ratio * gear.ratio * ease_first;
            let off = second.angvel() - gear.ratio * first.angvel() + GEAR_CORRECTION * gear.ahead / dt;
            if shared <= 0.0 || off.abs() < 1e-9 {
                continue;
            }
            let impulse = -off / shared;
            let speeds = (
                first.angvel() - gear.ratio * impulse * ease_first,
                second.angvel() + impulse * ease_second,
            );
            for (handle, speed, ease) in [(gear.first, speeds.0, ease_first), (gear.second, speeds.1, ease_second)] {
                if let Some(body) = world.bodies.get_mut(handle).filter(|_| ease > 0.0) {
                    let asleep = body.is_sleeping();
                    body.set_angvel(speed, asleep);
                }
            }
        }
    }

    /// Forget what was said about colliders that are going away.
    fn forget_colliders(&mut self, colliders: &[ColliderHandle]) {
        for collider in colliders {
            self.one_way.remove(collider);
        }
        self.suppressed
            .retain(|(first, second)| !colliders.contains(first) && !colliders.contains(second));
    }

    fn event(kind: u8, key: Pair, touch: &Touch, sensor_owner: Option<u64>) -> Event {
        (
            kind,
            collider_key(key.0),
            collider_key(key.1),
            touch.owners.0,
            touch.owners.1,
            touch.point.x,
            touch.point.y,
            touch.normal.x,
            touch.normal.y,
            touch.impulse,
            sensor_owner,
        )
    }

    /// Solid shapes that collide with a layer, its group apart.
    fn filter(layer: Layer) -> QueryFilter<'static> {
        QueryFilter::default().exclude_sensors().groups(InteractionGroups::new(
            Group::from_bits_truncate(layer.0),
            Group::from_bits_truncate(layer.1),
            InteractionTestMode::And,
        ))
    }

    /// The owner of a collider's body, unless it is the ignored one.
    fn owner(&self, collider: &Collider, ignore: Option<u64>) -> Option<u64> {
        let owner = owner_of(collider.user_data);
        if ignore == Some(owner) { None } else { Some(owner) }
    }

    /// Distinct owners, first seen first.
    fn distinct(owners: impl Iterator<Item = u64>) -> Vec<u64> {
        let mut seen = Vec::new();
        for owner in owners {
            if !seen.contains(&owner) {
                seen.push(owner);
            }
        }
        seen
    }

    /// The owners of solid shapes overlapping a box that got there by
    /// `moving`, or by no move in particular: what `overlap_box` answers.
    ///
    /// A one-way shape stops only a move into its solid face, by a box that
    /// was not in it already. Without a move it counts as any other.
    fn blockers<'a>(
        &'a self,
        shape: &'a Cuboid,
        centre: Vector,
        moving: Option<Vector>,
        layer: Layer,
        ignore: Option<u64>,
    ) -> impl Iterator<Item = u64> + 'a {
        self.world
            .intersect_shape(Pose::from_translation(centre), shape, Self::filter(layer))
            .filter(move |(handle, collider)| {
                if layer.2 != 0 && group_of(collider.user_data) == layer.2 {
                    return false;
                }
                let (Some(step), Some(face)) = (moving, self.one_way.get(handle)) else {
                    return true;
                };
                let before = Pose::from_translation(centre - step);
                step.dot(*face) < 0.0
                    && !intersection_test(&before, shape, collider.position(), collider.shape())
                        .is_ok_and(|hit| hit.intersecting)
            })
            .filter_map(move |(_, collider)| self.owner(collider, ignore))
    }

    /// One axis of `CharacterMover._move_axis`, on the same doubles in the
    /// same order: whole pixels, ties to even, the remainder dropped on a
    /// block. None for a move no loop should run: non-finite, or past ten
    /// million pixels.
    #[allow(clippy::too_many_arguments)]
    fn sweep_axis(
        &mut self,
        mut current: f64,
        fixed: f64,
        half_x: f64,
        half_y: f64,
        distance: f64,
        mut remainder: f64,
        horizontal: bool,
        layer: Layer,
        ignore: Option<u64>,
    ) -> Option<(f64, f64, Option<u64>)> {
        remainder += distance;
        let amount = remainder.round_ties_even();
        if !amount.is_finite() || amount.abs() > 1e7 {
            return None;
        }
        remainder -= amount;
        let mut amount = amount as i64;
        if amount == 0 {
            return Some((current, remainder, None));
        }
        let step: i64 = if amount > 0 { 1 } else { -1 };
        let stride = step as f64;
        self.fresh();
        let shape = Cuboid::new(Vector::new(half_x, half_y));
        while amount != 0 {
            let candidate = current + stride;
            let (centre, moving) = if horizontal {
                (Vector::new(candidate, fixed), Vector::new(stride, 0.0))
            } else {
                (Vector::new(fixed, candidate), Vector::new(0.0, stride))
            };
            let found = self.blockers(&shape, centre, Some(moving), layer, ignore).next();
            if found.is_some() {
                return Some((current, 0.0, found));
            }
            current = candidate;
            amount -= step;
        }
        Some((current, remainder, None))
    }

    /// `CharacterMover.move`: x, then y from where x ended.
    #[allow(clippy::too_many_arguments)]
    fn sweep_box(
        &mut self,
        x: f64,
        y: f64,
        half_x: f64,
        half_y: f64,
        delta_x: f64,
        delta_y: f64,
        remainder_x: f64,
        remainder_y: f64,
        layer: Layer,
        ignore: Option<u64>,
    ) -> Option<Swept> {
        let (new_x, rem_x, block_x) =
            self.sweep_axis(x, y, half_x, half_y, delta_x, remainder_x, true, layer, ignore)?;
        let (new_y, rem_y, block_y) =
            self.sweep_axis(y, new_x, half_x, half_y, delta_y, remainder_y, false, layer, ignore)?;
        Some((new_x, new_y, rem_x, rem_y, block_x, block_y))
    }

    fn overlapping(&mut self, shape: &dyn Shape, pose: Pose, mask: u32, ignore: Option<u64>) -> Vec<u64> {
        self.fresh();
        let found: Vec<u64> = self
            .world
            .intersect_shape(pose, shape, Self::filter(anyone(mask)))
            .filter_map(|(_, collider)| self.owner(collider, ignore))
            .collect();
        Self::distinct(found.into_iter())
    }
}

#[pymethods]
impl NativePhysicsWorld {
    /// An empty world.
    ///
    /// Args:
    ///     gravity_x: Gravity, in pixels per second squared.
    ///     gravity_y: Likewise; positive is down the screen.
    ///     substeps: Solver steps per `step` call, each of `dt / substeps`.
    #[new]
    fn new(gravity_x: f64, gravity_y: f64, substeps: usize) -> PyResult<Self> {
        if substeps == 0 {
            return Err(PyValueError::new_err("substeps must be at least 1"));
        }
        finite("gravity", &[gravity_x, gravity_y])?;
        let mut world = PhysicsWorld::new();
        world.gravity = Vector::new(gravity_x, gravity_y);
        world.integration_parameters.length_unit = PIXELS_PER_UNIT;
        Ok(Self {
            world,
            substeps,
            stale: true,
            forced: Vec::new(),
            pending_mass: HashMap::new(),
            suppressed: HashSet::new(),
            one_way: HashMap::new(),
            reported: HashMap::new(),
            touching: HashMap::new(),
            gears: Vec::new(),
            events: Vec::new(),
            reporting: false,
        })
    }

    /// Change gravity.
    fn set_gravity(&mut self, x: f64, y: f64) -> PyResult<()> {
        finite("gravity", &[x, y])?;
        self.world.gravity = Vector::new(x, y);
        Ok(())
    }

    /// Add a body.
    ///
    /// Args:
    ///     kind: 0 static, 1 kinematic (moved by its velocity), 2 dynamic.
    ///     x: World position.
    ///     y: World position.
    ///     mass: A dynamic body's mass until a collider with density gives it one.
    ///     fixed_rotation: Never let it turn.
    ///     gravity_scale: Multiplier on world gravity.
    ///     owner: The slot Python maps back to an entity.
    ///
    /// Returns:
    ///     The body's handle.
    #[allow(clippy::too_many_arguments)]
    fn create_body(
        &mut self,
        kind: u8,
        x: f64,
        y: f64,
        mass: f64,
        fixed_rotation: bool,
        gravity_scale: f64,
        owner: u64,
    ) -> PyResult<u64> {
        let builder = match kind {
            0 => RigidBodyBuilder::fixed(),
            1 => RigidBodyBuilder::kinematic_velocity_based(),
            2 => RigidBodyBuilder::dynamic(),
            other => return Err(PyValueError::new_err(format!("no body kind {other}"))),
        };
        finite("a position", &[x, y])?;
        finite("gravity_scale", &[gravity_scale])?;
        not_negative("mass", mass)?;
        let mut builder = builder
            .translation(Vector::new(x, y))
            .gravity_scale(gravity_scale)
            .user_data(u128::from(owner));
        if fixed_rotation {
            builder = builder.lock_rotations();
        }
        if kind == 2 && mass > 0.0 {
            builder = builder.additional_mass(mass);
        }
        let handle = self.world.insert_body(builder);
        if kind == 2 && mass > 0.0 {
            self.pending_mass.insert(handle, mass);
        }
        self.stale = true;
        let (id, generation) = handle.into_raw_parts();
        Ok(pack(id, generation))
    }

    /// Remove a body and its colliders. A no-op for an unknown handle.
    fn remove_body(&mut self, handle: u64) {
        let body = Self::body_handle(handle);
        if let Some(rigid) = self.world.bodies.get(body) {
            let colliders = rigid.colliders().to_vec();
            self.forget_colliders(&colliders);
        }
        self.world.remove_body(body);
        self.pending_mass.remove(&body);
        self.reported.remove(&body);
        self.forced.retain(|forced| *forced != body);
        self.stale = true;
    }

    /// Remove a body's colliders and keep the body, for giving it others.
    ///
    /// Args:
    ///     handle: The body's handle.
    ///     mass: The body's mass until a collider with density gives it one.
    fn clear_colliders(&mut self, handle: u64, mass: f64) -> PyResult<()> {
        not_negative("mass", mass)?;
        let colliders = self.body(handle)?.colliders().to_vec();
        self.forget_colliders(&colliders);
        for collider in colliders {
            self.world.remove_collider(collider);
        }
        let body = Self::body_handle(handle);
        if let Some(rigid) = self.world.bodies.get_mut(body)
            && rigid.is_dynamic() && mass > 0.0
        {
            rigid.set_additional_mass(mass, true);
            self.pending_mass.insert(body, mass);
        }
        self.stale = true;
        Ok(())
    }

    /// Change what a body is, keeping its position, velocity and joints.
    ///
    /// Args:
    ///     handle: The body's handle.
    ///     kind: 0 static, 1 kinematic, 2 dynamic.
    ///     fixed_rotation: Never let it turn.
    ///     gravity_scale: Multiplier on world gravity.
    ///     linear_damping: How fast it stops moving by itself.
    ///     angular_damping: How fast it stops turning by itself.
    ///     continuous: Never let it pass through a moving body within a step.
    ///         Static ones are always swept for.
    #[allow(clippy::too_many_arguments)]
    fn configure_body(
        &mut self,
        handle: u64,
        kind: u8,
        fixed_rotation: bool,
        gravity_scale: f64,
        linear_damping: f64,
        angular_damping: f64,
        continuous: bool,
    ) -> PyResult<()> {
        let kind = match kind {
            0 => RigidBodyType::Fixed,
            1 => RigidBodyType::KinematicVelocityBased,
            2 => RigidBodyType::Dynamic,
            other => return Err(PyValueError::new_err(format!("no body kind {other}"))),
        };
        finite("gravity_scale", &[gravity_scale])?;
        not_negative("linear_damping", linear_damping)?;
        not_negative("angular_damping", angular_damping)?;
        let body = self.body_mut(handle)?;
        body.set_body_type(kind, true);
        body.lock_rotations(fixed_rotation, true);
        body.set_gravity_scale(gravity_scale, true);
        body.set_linear_damping(linear_damping);
        body.set_angular_damping(angular_damping);
        body.enable_ccd(continuous);
        self.stale = true;
        Ok(())
    }

    /// Take a body out of the simulation and every query, or put it back.
    fn set_body_enabled(&mut self, handle: u64, enabled: bool) -> PyResult<()> {
        self.body_mut(handle)?.set_enabled(enabled);
        self.stale = true;
        Ok(())
    }

    /// A body's spin, in radians per second.
    fn angular_velocity(&self, handle: u64) -> PyResult<f64> {
        Ok(self.body(handle)?.angvel())
    }

    /// Set a body's spin, in radians per second, waking it.
    fn set_angular_velocity(&mut self, handle: u64, value: f64) -> PyResult<()> {
        finite("an angular velocity", &[value])?;
        self.body_mut(handle)?.set_angvel(value, true);
        Ok(())
    }

    /// Dynamic bodies that are not where this last reported them.
    ///
    /// Returns:
    ///     `(owner, x, y, angle_radians)` per body, in a fixed order.
    fn take_moved(&mut self) -> Vec<(u64, f64, f64, f64)> {
        let mut moved = Vec::new();
        for (handle, body) in self.world.bodies.iter() {
            if !body.is_dynamic() || !body.is_enabled() {
                continue;
            }
            let position = body.translation();
            let now = (position.x, position.y, body.rotation().angle());
            if self.reported.insert(handle, now) != Some(now) {
                moved.push((owner_of(body.user_data), now.0, now.1, now.2));
            }
        }
        moved
    }

    /// Attach a collider.
    ///
    /// Args:
    ///     body: The body's handle.
    ///     kind: "circle" (`a` is the radius), "box" or "capsule" (`a`, `b`
    ///         are width and height), "polygon" or "segment" (`points`).
    ///     a: First dimension.
    ///     b: Second dimension.
    ///     offset_x: Offset from the body's origin.
    ///     offset_y: Likewise.
    ///     friction: Multiplied with the other shape's.
    ///     restitution: Multiplied with the other shape's.
    ///     density: Mass per square pixel.
    ///     category: What this shape is.
    ///     mask: What it collides with.
    ///     group: Shapes in the same non-zero group never collide.
    ///     sensor: Detect overlaps without blocking.
    ///     one_way: The world-space normal of the solid face of a one-way
    ///         surface, or None for a shape solid from every side.
    ///     points: A polygon's outline, or a segment's points in order. A
    ///         concave outline is split into convex pieces.
    ///
    /// Returns:
    ///     The collider's handle.
    #[pyo3(signature = (body, kind, a, b, offset_x, offset_y, friction, restitution, density, category, mask, group, sensor, one_way, points = Vec::new()))]
    #[allow(clippy::too_many_arguments)]
    fn add_collider(
        &mut self,
        body: u64,
        kind: &str,
        a: f64,
        b: f64,
        offset_x: f64,
        offset_y: f64,
        friction: f64,
        restitution: f64,
        density: f64,
        category: u32,
        mask: u32,
        group: u32,
        sensor: bool,
        one_way: Option<(f64, f64)>,
        points: Vec<(f64, f64)>,
    ) -> PyResult<u64> {
        let owner = owner_of(self.body(body)?.user_data);
        finite("an offset", &[offset_x, offset_y])?;
        not_negative("friction", friction)?;
        not_negative("restitution", restitution)?;
        not_negative("density", density)?;
        for &(x, y) in &points {
            finite("a point", &[x, y])?;
        }
        if let Some((x, y)) = one_way {
            finite("a one-way normal", &[x, y])?;
        }
        match kind {
            "circle" => positive("a radius", a)?,
            "box" | "capsule" => {
                positive("a width", a)?;
                positive("a height", b)?;
            }
            _ => {}
        }
        let builder = match kind {
            "circle" => ColliderBuilder::ball(a),
            "box" => ColliderBuilder::cuboid(a / 2.0, b / 2.0),
            "capsule" => ColliderBuilder::new(SharedShape::new(capsule(a, b))),
            "polygon" => ColliderBuilder::new(polygon(&points)?),
            "segment" => {
                if points.len() < 2 {
                    return Err(PyValueError::new_err("a segment needs at least two points"));
                }
                let line = points.iter().map(|&(x, y)| Vector::new(x, y)).collect();
                ColliderBuilder::polyline(line, None)
            }
            other => return Err(PyValueError::new_err(format!("no collider kind {other:?}"))),
        };
        let mut builder = builder
            .translation(Vector::new(offset_x, offset_y))
            .friction(friction)
            .friction_combine_rule(CoefficientCombineRule::Multiply)
            .restitution(restitution)
            .restitution_combine_rule(CoefficientCombineRule::Multiply)
            .density(density)
            .collision_groups(InteractionGroups::new(
                Group::from_bits_truncate(category),
                Group::from_bits_truncate(mask),
                InteractionTestMode::And,
            ))
            .sensor(sensor)
            .user_data(u128::from(owner) | (u128::from(group) << 64));
        // On every collider, not only grouped ones: a pair the collision
        // system declines can be any pair.
        let mut hooks = ActiveHooks::FILTER_CONTACT_PAIRS | ActiveHooks::FILTER_INTERSECTION_PAIR;
        if one_way.is_some() {
            hooks |= ActiveHooks::MODIFY_SOLVER_CONTACTS;
        }
        builder = builder.active_hooks(hooks);
        if sensor {
            // A body moved by code still walks into a volume that stays put.
            // Rapier leaves those pairs out unless a collider asks.
            builder = builder.active_collision_types(
                ActiveCollisionTypes::default()
                    | ActiveCollisionTypes::KINEMATIC_FIXED
                    | ActiveCollisionTypes::KINEMATIC_KINEMATIC,
            );
        }
        let parent = Self::body_handle(body);
        let collider = self.world.insert_collider(builder, Some(parent));
        if let Some((x, y)) = one_way {
            self.one_way.insert(collider, Vector::new(x, y));
        }
        if density > 0.0 && self.pending_mass.remove(&parent).is_some() {
            // As Chipmunk: a shape with density replaces the body's own mass.
            if let Some(rigid) = self.world.bodies.get_mut(parent) {
                rigid.set_additional_mass(0.0, true);
            }
        }
        self.stale = true;
        let (id, generation) = collider.into_raw_parts();
        Ok(pack(id, generation))
    }

    /// `(x, y, angle_radians, velocity_x, velocity_y)` of a body.
    fn state(&self, handle: u64) -> PyResult<(f64, f64, f64, f64, f64)> {
        let body = self.body(handle)?;
        let position = body.translation();
        let velocity = body.linvel();
        Ok((position.x, position.y, body.rotation().angle(), velocity.x, velocity.y))
    }

    /// Move a body, waking it.
    fn set_position(&mut self, handle: u64, x: f64, y: f64) -> PyResult<()> {
        finite("a position", &[x, y])?;
        self.body_mut(handle)?.set_translation(Vector::new(x, y), true);
        self.stale = true;
        Ok(())
    }

    /// Turn a body to an angle in radians, waking it.
    fn set_rotation(&mut self, handle: u64, angle: f64) -> PyResult<()> {
        finite("a rotation", &[angle])?;
        self.body_mut(handle)?.set_rotation(Rotation::new(angle), true);
        self.stale = true;
        Ok(())
    }

    /// Set a body's linear velocity, waking it.
    fn set_velocity(&mut self, handle: u64, x: f64, y: f64) -> PyResult<()> {
        finite("a velocity", &[x, y])?;
        self.body_mut(handle)?.set_linvel(Vector::new(x, y), true);
        Ok(())
    }

    /// Apply a force at a point in the body's own frame, for all of the next `step`.
    fn apply_force(&mut self, handle: u64, fx: f64, fy: f64, px: f64, py: f64) -> PyResult<()> {
        finite("a force and its point", &[fx, fy, px, py])?;
        let body = self.body_mut(handle)?;
        let point = body.position().transform_point(Vector::new(px, py));
        body.add_force_at_point(Vector::new(fx, fy), point, true);
        let key = Self::body_handle(handle);
        if !self.forced.contains(&key) {
            self.forced.push(key);
        }
        Ok(())
    }

    /// Apply an impulse at a point in the body's own frame.
    fn apply_impulse(&mut self, handle: u64, ix: f64, iy: f64, px: f64, py: f64) -> PyResult<()> {
        finite("an impulse and its point", &[ix, iy, px, py])?;
        let body = self.body_mut(handle)?;
        let point = body.position().transform_point(Vector::new(px, py));
        body.apply_impulse_at_point(Vector::new(ix, iy), point, true);
        Ok(())
    }

    /// Advance by `dt` seconds, in `substeps` equal solver steps.
    fn step(&mut self, dt: f64) -> PyResult<()> {
        finite("a step", &[dt])?;
        if dt <= 0.0 {
            return Ok(());
        }
        let solver_step = dt / self.substeps as f64;
        self.world.integration_parameters.dt = solver_step;
        let mut met: HashMap<Pair, Touch> = HashMap::new();
        let mut now = HashMap::new();
        for _ in 0..self.substeps {
            self.turn_gears(solver_step);
            let filter = Filter { suppressed: &self.suppressed, one_way: &self.one_way };
            self.world.step_with_events(&filter, &());
            if self.reporting {
                now = self.touching_now();
                for (key, touch) in &now {
                    met.entry(*key).and_modify(|sum| sum.add(touch)).or_insert(*touch);
                }
            }
        }
        if self.reporting {
            self.record_events(met, now);
        }
        for handle in self.forced.drain(..) {
            if let Some(body) = self.world.bodies.get_mut(handle) {
                body.reset_forces(false);
                body.reset_torques(false);
            }
        }
        self.stale = false;
        Ok(())
    }

    /// The nearest solid hit along a segment.
    ///
    /// Returns:
    ///     `(x, y, normal_x, normal_y, owner)`, or None.
    #[pyo3(signature = (start_x, start_y, end_x, end_y, mask = FULL_MASK, ignore = None))]
    #[allow(clippy::too_many_arguments)]
    fn raycast(
        &mut self,
        start_x: f64,
        start_y: f64,
        end_x: f64,
        end_y: f64,
        mask: u32,
        ignore: Option<u64>,
    ) -> Option<(f64, f64, f64, f64, u64)> {
        self.fresh();
        let origin = Vector::new(start_x, start_y);
        let direction = Vector::new(end_x - start_x, end_y - start_y);
        if direction.length_squared() == 0.0 {
            return None;
        }
        let solid = |_: ColliderHandle, collider: &Collider| self.owner(collider, ignore).is_some();
        let filter = Self::filter(anyone(mask)).predicate(&solid);
        let (collider, hit) =
            self.world.cast_ray_and_get_normal(&Ray::new(origin, direction), 1.0, true, filter)?;
        let point = origin + direction * hit.time_of_impact;
        Some((point.x, point.y, hit.normal.x, hit.normal.y, self.owner_of_collider(collider)?))
    }

    /// Every solid hit along a segment, nearest first, one per shape.
    #[pyo3(signature = (start_x, start_y, end_x, end_y, mask = FULL_MASK, ignore = None))]
    #[allow(clippy::too_many_arguments)]
    fn raycast_all(
        &mut self,
        start_x: f64,
        start_y: f64,
        end_x: f64,
        end_y: f64,
        mask: u32,
        ignore: Option<u64>,
    ) -> Vec<(f64, f64, f64, f64, u64)> {
        self.fresh();
        let origin = Vector::new(start_x, start_y);
        let direction = Vector::new(end_x - start_x, end_y - start_y);
        if direction.length_squared() == 0.0 {
            return Vec::new();
        }
        let ray = Ray::new(origin, direction);
        let mut hits: Vec<(f64, f64, f64, f64, f64, u64)> = self
            .world
            .intersect_ray(ray, 1.0, true, Self::filter(anyone(mask)))
            .filter_map(|(_, collider, hit)| {
                let owner = self.owner(collider, ignore)?;
                let point = origin + direction * hit.time_of_impact;
                Some((hit.time_of_impact, point.x, point.y, hit.normal.x, hit.normal.y, owner))
            })
            .collect();
        hits.sort_by(|a, b| a.0.total_cmp(&b.0));
        hits.into_iter()
            .map(|(_, x, y, nx, ny, owner)| (x, y, nx, ny, owner))
            .collect()
    }

    /// Owners of solid shapes overlapping an axis-aligned box.
    ///
    /// Args:
    ///     x: The box's centre.
    ///     y: Likewise.
    ///     half_width: Half its width.
    ///     half_height: Half its height.
    ///     mask: What it finds.
    ///     ignore: An owner to leave out.
    ///     layer: The `(category, mask, group)` it is on, which each shape
    ///         must collide with. In place of `mask`.
    ///     moving: The step that brought it here, which a one-way shape
    ///         stops only into its solid face.
    #[pyo3(signature = (x, y, half_width, half_height, mask = FULL_MASK, ignore = None, layer = None, moving = None))]
    #[allow(clippy::too_many_arguments)]
    fn overlap_box(
        &mut self,
        x: f64,
        y: f64,
        half_width: f64,
        half_height: f64,
        mask: u32,
        ignore: Option<u64>,
        layer: Option<Layer>,
        moving: Option<(f64, f64)>,
    ) -> Vec<u64> {
        self.fresh();
        let shape = Cuboid::new(Vector::new(half_width, half_height));
        let step = moving.map(|(x, y)| Vector::new(x, y));
        let layer = layer.unwrap_or(anyone(mask));
        Self::distinct(self.blockers(&shape, Vector::new(x, y), step, layer, ignore))
    }

    /// Owners of sensors overlapping an axis-aligned box that belongs to
    /// `category`: the sensor must detect it, and it the sensor.
    fn sensors_in_box(
        &mut self,
        x: f64,
        y: f64,
        half_width: f64,
        half_height: f64,
        category: u32,
        mask: u32,
    ) -> Vec<u64> {
        self.fresh();
        let shape = Cuboid::new(Vector::new(half_width, half_height));
        let filter = QueryFilter::default().exclude_solids().groups(InteractionGroups::new(
            Group::from_bits_truncate(category),
            Group::from_bits_truncate(mask),
            InteractionTestMode::And,
        ));
        let found: Vec<u64> = self
            .world
            .intersect_shape(Pose::from_translation(Vector::new(x, y)), &shape, filter)
            .filter_map(|(_, collider)| self.owner(collider, None))
            .collect();
        Self::distinct(found.into_iter())
    }

    /// Owners of solid shapes overlapping a circle.
    #[pyo3(signature = (x, y, radius, mask = FULL_MASK, ignore = None))]
    fn overlap_circle(&mut self, x: f64, y: f64, radius: f64, mask: u32, ignore: Option<u64>) -> Vec<u64> {
        let shape = Ball::new(radius);
        self.overlapping(&shape, Pose::from_translation(Vector::new(x, y)), mask, ignore)
    }

    /// Owners of solid shapes containing a point, deepest first.
    #[pyo3(signature = (x, y, mask = FULL_MASK, ignore = None))]
    fn point_query(&mut self, x: f64, y: f64, mask: u32, ignore: Option<u64>) -> Vec<u64> {
        self.fresh();
        let point = Vector::new(x, y);
        let mut found: Vec<(f64, u64)> = self
            .world
            .intersect_point(point, Self::filter(anyone(mask)))
            .filter_map(|(_, collider)| {
                let owner = self.owner(collider, ignore)?;
                // How far inside: the distance to the boundary, deepest first.
                let depth = collider
                    .shape()
                    .project_point(collider.position(), point, false)
                    .point
                    .distance(point);
                Some((depth, owner))
            })
            .collect();
        found.sort_by(|a, b| b.0.total_cmp(&a.0));
        Self::distinct(found.into_iter().map(|(_, owner)| owner))
    }

    /// Owners of solid shapes whose bounding box overlaps a rectangle.
    #[pyo3(signature = (left, top, right, bottom, mask = FULL_MASK, ignore = None))]
    #[allow(clippy::too_many_arguments)]
    fn region_query(
        &mut self,
        left: f64,
        top: f64,
        right: f64,
        bottom: f64,
        mask: u32,
        ignore: Option<u64>,
    ) -> Vec<u64> {
        self.fresh();
        let bounds = Aabb::new(Vector::new(left, top), Vector::new(right, bottom));
        let found: Vec<u64> = self
            .world
            .intersect_aabb_conservative(bounds, Self::filter(anyone(mask)))
            .filter(|(_, collider)| collider.compute_aabb().intersects(&bounds))
            .filter_map(|(_, collider)| self.owner(collider, ignore))
            .collect();
        Self::distinct(found.into_iter())
    }

    /// Join two bodies, as `IPhysicsEngine.create_joint` describes.
    ///
    /// Args:
    ///     kind: 0 pin (a rod at the anchors' current distance), 1 distance
    ///         (a stiff spring at `min` when `min == max`, else limits),
    ///         2 spring (rest length `min`), 3 slider (along `axis`, from
    ///         `min` to `max`, not turning), 4 gear (the second turns
    ///         `ratio` times as far as the first), 5 motor (the second
    ///         spins at `motor_speed` relative to the first).
    ///     body_a: First body.
    ///     body_b: Second body.
    ///     anchor_ax: Anchor on the first body, in its own frame.
    ///     anchor_ay: Likewise.
    ///     anchor_bx: Anchor on the second body, in its own frame.
    ///     anchor_by: Likewise.
    ///     min: Minimum distance, or a spring's rest length.
    ///     max: Maximum distance.
    ///     stiffness: A spring's stiffness.
    ///     damping: A spring's damping.
    ///     max_force: A motor's force limit; 0 is unlimited.
    ///     collide: Whether the two bodies still collide with each other.
    ///     axis: A slider's direction, in the first body's frame.
    ///     ratio: A gear's ratio; negative turns them opposite ways.
    ///     motor_speed: A motor's speed, in radians per second.
    ///
    /// Returns:
    ///     The joint's handle.
    #[pyo3(signature = (kind, body_a, body_b, anchor_ax, anchor_ay, anchor_bx, anchor_by, min, max, stiffness, damping, max_force, collide, axis = (1.0, 0.0), ratio = 1.0, motor_speed = 0.0))]
    #[allow(clippy::too_many_arguments)]
    fn create_joint(
        &mut self,
        kind: u8,
        body_a: u64,
        body_b: u64,
        anchor_ax: f64,
        anchor_ay: f64,
        anchor_bx: f64,
        anchor_by: f64,
        min: f64,
        max: f64,
        stiffness: f64,
        damping: f64,
        max_force: f64,
        collide: bool,
        axis: (f64, f64),
        ratio: f64,
        motor_speed: f64,
    ) -> PyResult<u64> {
        finite("an anchor", &[anchor_ax, anchor_ay, anchor_bx, anchor_by])?;
        finite("a joint's settings", &[min, max, ratio, motor_speed, axis.0, axis.1])?;
        not_negative("stiffness", stiffness)?;
        not_negative("damping", damping)?;
        not_negative("max_force", max_force)?;
        let along = Vector::new(axis.0, axis.1);
        if kind == 3 && along.length_squared() == 0.0 {
            return Err(PyValueError::new_err("a slider's axis needs a direction"));
        }
        let first = Self::body_handle(body_a);
        let second = Self::body_handle(body_b);
        let anchor_a = Vector::new(anchor_ax, anchor_ay);
        let anchor_b = Vector::new(anchor_bx, anchor_by);
        let (pose_a, pose_b) = (*self.body(body_a)?.position(), *self.body(body_b)?.position());
        let world_a = pose_a.transform_point(anchor_a);
        let world_b = pose_b.transform_point(anchor_b);
        let angles = (pose_a.rotation.angle(), pose_b.rotation.angle());
        let builder = GenericJointBuilder::new(JointAxesMask::empty())
            .local_anchor1(anchor_a)
            .local_anchor2(anchor_b)
            .contacts_enabled(collide);
        let distance = |builder: GenericJointBuilder, low: f64, high: f64| {
            builder
                .coupled_axes(JointAxesMask::LIN_AXES)
                .limits(JointAxis::LinX, [low, high])
        };
        let spring = |builder: GenericJointBuilder, rest: f64, stiffness: f64, damping: f64| {
            builder
                .coupled_axes(JointAxesMask::LIN_AXES)
                .motor_position(JointAxis::LinX, rest, stiffness, damping)
                .motor_model(JointAxis::LinX, MotorModel::ForceBased)
        };
        let joint = match kind {
            0 => {
                let length = world_a.distance(world_b);
                distance(builder, length, length)
            }
            1 if min == max => spring(builder, min, 10_000.0, 100.0),
            1 => distance(builder, min, max),
            2 => spring(builder, min, stiffness, damping),
            3 => {
                // The same direction in both frames as they now are, so the
                // bodies keep the angle they have to each other.
                let along = along.normalize();
                let across_frames = Rotation::new(angles.0 - angles.1);
                builder
                    .locked_axes(JointAxesMask::LOCKED_PRISMATIC_AXES)
                    .local_axis1(along)
                    .local_axis2(across_frames * along)
                    .limits(JointAxis::LinX, [min, max])
            }
            // Free on every axis: `turn_gears` does the work.
            4 => builder,
            5 => {
                let motor = builder.motor_velocity(JointAxis::AngX, motor_speed, 1.0e6);
                if max_force > 0.0 {
                    motor.motor_max_force(JointAxis::AngX, max_force)
                } else {
                    motor
                }
            }
            other => return Err(PyValueError::new_err(format!("no joint kind {other}"))),
        };
        let handle = self.world.insert_impulse_joint(first, second, joint.build());
        if kind == 4 {
            self.gears.push(Gear { joint: handle, first, second, ratio, angles, ahead: 0.0 });
        }
        self.stale = true;
        let (id, generation) = handle.into_raw_parts();
        Ok(pack(id, generation))
    }

    /// Remove a joint. A no-op for an unknown handle.
    fn remove_joint(&mut self, handle: u64) {
        let (id, generation) = unpack(handle);
        self.world
            .remove_impulse_joint(ImpulseJointHandle::from_raw_parts(id, generation));
    }

    /// Start or stop recording collision events. Off, nothing is recorded
    /// and pairs already touching are forgotten.
    fn set_reporting(&mut self, reporting: bool) {
        self.reporting = reporting;
        if !reporting {
            self.suppressed.clear();
            self.touching.clear();
            self.events.clear();
        }
    }

    /// Take the collision events recorded since the last call.
    ///
    /// Returns:
    ///     `(kind, collider_a, collider_b, owner_a, owner_b, x, y, normal_x,
    ///     normal_y, impulse, sensor_owner)` per event, kind 0 begin,
    ///     1 persist, 2 end, in the order they happened.
    fn take_events(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.events)
    }

    /// Stop resolving a pair physically while it overlaps; it is still
    /// reported, as Chipmunk reports a pair whose `process_collision` is off.
    fn suppress(&mut self, collider_a: u64, collider_b: u64) {
        let (a_id, a_gen) = unpack(collider_a);
        let (b_id, b_gen) = unpack(collider_b);
        self.suppressed.insert(pair(
            ColliderHandle::from_raw_parts(a_id, a_gen),
            ColliderHandle::from_raw_parts(b_id, b_gen),
        ));
    }

    /// The whole of `CharacterMover.move`, every probe answered as
    /// `overlap_box` answers it.
    ///
    /// `half_x` and `half_y` are the probe's, already shrunk by the
    /// mover's skin. Returns `(x, y, remainder_x, remainder_y, blocker_x,
    /// blocker_y)`, blockers as owner slots, or None for a move too far or
    /// not finite, which the caller's own loop should see.
    #[pyo3(signature = (x, y, half_x, half_y, delta_x, delta_y, remainder_x, remainder_y, ignore = None, layer = None))]
    #[allow(clippy::too_many_arguments)]
    fn sweep(
        &mut self,
        x: f64,
        y: f64,
        half_x: f64,
        half_y: f64,
        delta_x: f64,
        delta_y: f64,
        remainder_x: f64,
        remainder_y: f64,
        ignore: Option<u64>,
        layer: Option<Layer>,
    ) -> Option<Swept> {
        let layer = layer.unwrap_or(anyone(FULL_MASK));
        self.sweep_box(x, y, half_x, half_y, delta_x, delta_y, remainder_x, remainder_y, layer, ignore)
    }

    /// `TopDownSystem`'s movement step for many bodies at once.
    ///
    /// Each row is `(centre_x, centre_y, offset_x, offset_y, half_x,
    /// half_y, velocity_x, velocity_y, remainder_x, remainder_y, owner,
    /// layer)`.
    /// The arithmetic is `step_body`'s, in its order: the probe is the half
    /// extent less `skin` but never under 0.01, the move is `velocity *
    /// delta_time`, and the position returned is the swept centre less the
    /// offset. Nothing here moves a body, so the rows are independent.
    ///
    /// Returns, per row, `(x, y, remainder_x, remainder_y)`, or None for a
    /// body the caller must step itself.
    fn step_bodies(&mut self, rows: Vec<StepRow>, delta_time: f64, skin: f64) -> Vec<Option<(f64, f64, f64, f64)>> {
        rows.into_iter()
            .map(|(x, y, offset_x, offset_y, half_x, half_y, velocity_x, velocity_y, rem_x, rem_y, owner, layer)| {
                // Python's `max(h - SKIN, 0.01)`, which differs from
                // `f64::max` on NaN.
                let probe_x = half_x - skin;
                let probe_x = if 0.01 > probe_x { 0.01 } else { probe_x };
                let probe_y = half_y - skin;
                let probe_y = if 0.01 > probe_y { 0.01 } else { probe_y };
                self.sweep_box(
                    x,
                    y,
                    probe_x,
                    probe_y,
                    velocity_x * delta_time,
                    velocity_y * delta_time,
                    rem_x,
                    rem_y,
                    layer,
                    owner,
                )
                .map(|(new_x, new_y, new_rem_x, new_rem_y, _, _)| {
                    (new_x - offset_x, new_y - offset_y, new_rem_x, new_rem_y)
                })
            })
            .collect()
    }

    /// How many joints the world holds. For tests.
    fn joint_count(&self) -> usize {
        self.world.impulse_joints.len()
    }

    /// How many bodies the world holds. For tests.
    fn __len__(&self) -> usize {
        self.world.bodies.len()
    }
}
