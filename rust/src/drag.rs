//! Motion that keeps a share of its speed, at whatever rate it is stepped.
//!
//! Both effect pools take that share for each sixtieth of a second. A step of
//! another length has to land where steps of a sixtieth would have, or an
//! effect flies further on a faster display.

/// Steps the share is given for, in a second.
const RATE: f64 = 60.0;

/// The share kept over a sixtieth of a second by what loses `lost` of its
/// speed over a second.
pub(crate) fn share_of_a_step(lost: f32) -> f32 {
    (1.0 - f64::from(lost)).powf(1.0 / RATE) as f32
}

/// What one step does to a velocity and a position. It stands for
/// `velocity = velocity * share + acceleration / 60` and then
/// `position += velocity / 60`, repeated for as long as the step lasts.
#[derive(Clone, Copy)]
pub(crate) struct Drag {
    share: f32,
    keep: f32,
    push: f32,
    drift: f32,
    fall: f32,
}

impl Drag {
    /// Work out a step of `seconds`, for something keeping `share` of its
    /// speed.
    pub(crate) fn over(share: f32, seconds: f32) -> Self {
        let (kept, steps) = (f64::from(share), f64::from(seconds) * RATE);
        let keep = kept.powf(steps);
        let lost = 1.0 - kept;
        // The two sums of the powers of the share up to `steps`, and at a
        // share of one, where that divides nothing by nothing, their limits.
        let (once, twice) = if lost.abs() < 1e-6 {
            (steps, steps * (steps + 1.0) / 2.0)
        } else {
            let once = (1.0 - keep) / lost;
            (once, (steps - kept * once) / lost)
        };
        Self {
            share,
            keep: keep as f32,
            push: (once / RATE) as f32,
            drift: (kept * once / RATE) as f32,
            fall: (twice / (RATE * RATE)) as f32,
        }
    }

    /// The step for another share, or this one if it is the same.
    #[inline]
    pub(crate) fn of(self, share: f32, seconds: f32) -> Self {
        if share == self.share { self } else { Self::over(share, seconds) }
    }

    /// Move one coordinate.
    #[inline]
    pub(crate) fn step(self, position: &mut f32, velocity: &mut f32, acceleration: f32) {
        *position += self.drift * *velocity + self.fall * acceleration;
        *velocity = self.keep * *velocity + self.push * acceleration;
    }
}

#[cfg(test)]
mod tests {
    use super::Drag;

    fn fly(share: f32, rate: u32) -> (f32, f32) {
        let (mut position, mut velocity) = (5.0, 160.0);
        let step = Drag::over(share, 1.0 / rate as f32);
        for _ in 0..rate {
            step.step(&mut position, &mut velocity, 220.0);
        }
        (position, velocity)
    }

    #[test]
    fn every_rate_lands_in_the_same_place() {
        for share in [0.0, 0.5, 0.92, 0.999_999_9, 1.0, 1.01] {
            let (mut position, mut velocity) = (5.0f32, 160.0f32);
            for _ in 0..60 {
                velocity = velocity * share + 220.0 / 60.0;
                position += velocity / 60.0;
            }
            for rate in [20, 30, 60, 144, 1000] {
                let (at, speed) = fly(share, rate);
                assert!((at - position).abs() < 0.02, "{share} at {rate}: {at}, not {position}");
                assert!((speed - velocity).abs() < 0.02, "{share} at {rate}: {speed}, not {velocity}");
            }
        }
    }
}
