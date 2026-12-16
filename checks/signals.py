import math
from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean, median, pstdev, quantiles

from checks.base import Finding


@dataclass(frozen=True)
class ChassisChannels:
    long: str
    lat: str
    vert: str
    yaw: str
    brake: str
    throttle: str


CHASSIS = {
    "ice-2023": ChassisChannels(
        "InlineAcc", "LateralAcc", "VerticalAcc", "YawRate", "Rear Brake", "ECU ThrottlePos"
    ),
    "ev-2026": ChassisChannels(
        "ACC Long", "ACC Lat", "ACC Vert", "Yaw Rate", "Actual_Brake", "MC Throttle"
    ),
}


def chassis_recordings(recordings):
    for recording in recordings:
        chassis = CHASSIS.get(recording.platform)
        if chassis and {chassis.long, chassis.lat, chassis.vert, chassis.yaw} <= set(
            recording.columns
        ):
            yield recording, chassis


def complete_rows(recording, names):
    rows = zip(*(recording.columns[name] for name in names), strict=True)
    return [row for row in rows if None not in row]


class IdenticalChannels:
    id = "signals.identical_channels"
    severity = "warning"
    title = "Differently named channels that carry the same samples"
    min_distinct = 5

    def run(self, ctx):
        for drop, recordings in ctx.recordings.items():
            by_samples = defaultdict(list)
            for name in sorted(set().union(*(r.columns for r in recordings))):
                samples = tuple(r.columns.get(name) for r in recordings)
                distinct = {v for column in samples if column for v in column} - {None}
                if len(distinct) >= self.min_distinct:
                    by_samples[samples].append(name)
            for samples, names in by_samples.items():
                if len(names) > 1:
                    total = sum(len(column) for column in samples if column)
                    yield Finding(
                        self.id, self.severity, drop, names[0],
                        f"same value as {', '.join(names[1:])} in all {total:,} samples, "
                        "so one is a repeat or carries the wrong name",
                    )


class AxisMisaligned:
    id = "signals.axis_misaligned"
    severity = "warning"
    title = "Accelerometer axes that disagree with brake and throttle"
    max_tilt_deg = 10.0
    brake_on = 10.0
    brake_off = 2.0
    throttle_on = 50.0
    straight_yaw = 10.0
    min_samples = 20
    min_recordings = 3

    def run(self, ctx):
        for drop, recordings in ctx.recordings.items():
            equipped = list(chassis_recordings(recordings))
            if not equipped:
                continue
            subject = equipped[0][1].long
            found = [a for a in (self.alignment(*pair) for pair in equipped) if a is not None]
            if len(found) < self.min_recordings:
                yield Finding(
                    self.id, "info", drop, subject,
                    f"not checkable: {len(found)} of {len(equipped)} recordings have both "
                    f"braking and throttle, {self.min_recordings} needed",
                )
                continue
            tilt = median(t for t, _ in found)
            reversed_in = sum(is_reversed for _, is_reversed in found)
            problems = []
            if abs(tilt) > self.max_tilt_deg:
                problems.append(f"turned {tilt:.0f} degrees from the braking direction")
            if reversed_in * 2 > len(found):
                problems.append("reads positive under braking")
            if problems:
                yield Finding(
                    self.id, self.severity, drop, subject,
                    f"{' and '.join(problems)}, median of {len(found)} recordings",
                )

    def alignment(self, recording, chassis):
        names = (chassis.brake, chassis.throttle, chassis.yaw, chassis.long, chassis.lat)
        if not set(names) <= set(recording.columns):
            return None
        rows = complete_rows(recording, names)
        if len(rows) < 2 * self.min_samples:
            return None
        released = quantiles((row[0] for row in rows), n=10)[0]
        braking, driving = [], []
        for brake, throttle, yaw, long, lat in rows:
            if abs(yaw) >= self.straight_yaw:
                continue
            if brake - released > self.brake_on:
                braking.append((long, lat))
            elif brake - released < self.brake_off and throttle > self.throttle_on:
                driving.append((long, lat))
        if min(len(braking), len(driving)) < self.min_samples:
            return None
        long, lat = (
            fmean(slow) - fmean(fast)
            for slow, fast in zip(zip(*braking, strict=True), zip(*driving, strict=True),
                                  strict=True)
        )
        is_reversed = long > 0
        sign = 1 if is_reversed else -1
        return math.degrees(math.atan2(sign * lat, sign * long)), is_reversed


class RestOffset:
    id = "signals.rest_offset"
    severity = "warning"
    title = "Accelerometer that does not read zero sideways and 1 g in total at rest"
    window_s = 2
    still_g = 0.02
    still_yaw = 0.6
    max_offset_g = 0.05

    def run(self, ctx):
        for drop, recordings in ctx.recordings.items():
            at_rest, names = [], None
            for recording, chassis in chassis_recordings(recordings):
                names = (chassis.long, chassis.lat, chassis.vert)
                if not any(recording.columns[chassis.vert]):
                    continue
                reading = self.at_rest(recording, chassis)
                if reading:
                    at_rest.append(reading)
            if not at_rest:
                continue
            typical = [median(axis) for axis in zip(*at_rest, strict=True)]
            for name, offset in zip(names[:2], typical[:2], strict=True):
                if abs(offset) > self.max_offset_g:
                    yield Finding(
                        self.id, self.severity, drop, name,
                        f"reads {offset:+.2f} g at rest, median of {len(at_rest)} recordings",
                    )
            total = median(math.hypot(*reading) for reading in at_rest)
            if abs(total - 1) > self.max_offset_g:
                yield Finding(
                    self.id, self.severity, drop, names[2],
                    f"three axes total {total:.2f} g at rest, gravity alone is 1 g, "
                    f"median of {len(at_rest)} recordings",
                )

    def at_rest(self, recording, chassis):
        rows = complete_rows(recording, (chassis.long, chassis.lat, chassis.vert, chassis.yaw))
        size = self.window_s * recording.sample_hz
        still = []
        for start in range(0, len(rows) - size + 1, size):
            window = rows[start:start + size]
            long, lat, _vert, yaw = (pstdev(axis) for axis in zip(*window, strict=True))
            if max(long, lat) < self.still_g and yaw < self.still_yaw:
                still += window
        return tuple(median(axis) for axis in list(zip(*still, strict=True))[:3])


class IsolatedSpike:
    id = "signals.isolated_spike"
    severity = "warning"
    title = "Channel that jumps by half its range for a single sample"
    range_share = 0.5

    def run(self, ctx):
        jumps = {
            spec.name: self.range_share * (spec.max_range - spec.min_range)
            for spec in ctx.specs
            if spec.min_range is not None and spec.max_range is not None
        }
        for drop, recordings in ctx.recordings.items():
            spikes = defaultdict(list)
            for recording in recordings:
                for name in jumps.keys() & recording.columns.keys():
                    spikes[name] += [
                        (recording.session_id, value)
                        for value in self.spikes(recording.columns[name], jumps[name])
                    ]
            for name, found in sorted(spikes.items()):
                if not found:
                    continue
                sessions = len({session_id for session_id, _ in found})
                largest = max((value for _, value in found), key=abs)
                yield Finding(
                    self.id, self.severity, drop, name,
                    f"{len(found)} single-sample spikes in {sessions} recordings, "
                    f"largest {largest:g}",
                )

    @staticmethod
    def spikes(column, jump):
        values = [v for v in column if v is not None]
        for before, value, after in zip(values, values[1:], values[2:], strict=False):
            if min(value - before, value - after) > jump or max(
                value - before, value - after
            ) < -jump:
                yield value


class LevelCode:
    id = "signals.level_code"
    severity = "warning"
    title = "Channel with a measurement range that only takes a few scattered codes"
    max_levels = 8

    def run(self, ctx):
        ranged = {spec.name for spec in ctx.specs if spec.min_range is not None}
        for drop, recordings in ctx.recordings.items():
            levels = defaultdict(set)
            for recording in recordings:
                for name in ranged & recording.columns.keys():
                    levels[name].update(recording.columns[name])
            for name, seen in sorted(levels.items()):
                # zero is also what the logger writes before the first CAN frame
                codes = sorted(seen - {None, 0.0})
                if not 3 <= len(codes) <= self.max_levels or any(c != int(c) for c in codes):
                    continue
                if len(codes) * 2 < codes[-1] - codes[0] + 1:
                    yield Finding(
                        self.id, self.severity, drop, name,
                        f"only takes {', '.join(f'{c:g}' for c in codes)}, "
                        "so treat it as a code and do not average it",
                    )


class BooleanNotBinary:
    id = "signals.boolean_not_binary"
    severity = "info"
    title = "Channel documented as boolean that holds other values"

    def run(self, ctx):
        booleans = {spec.name for spec in ctx.specs if spec.data_type == "boolean"}
        for drop, recordings in ctx.recordings.items():
            seen = defaultdict(list)
            for recording in recordings:
                for name in booleans & recording.columns.keys():
                    seen[name] += [v for v in recording.columns[name] if v is not None]
            for name, values in sorted(seen.items()):
                other = [v for v in values if v not in (0.0, 1.0)]
                if other:
                    yield Finding(
                        self.id, self.severity, drop, name,
                        f"{len(other):,} of {len(values):,} samples are neither 0 nor 1, "
                        f"range {min(values):g} to {max(values):g}",
                    )


CHECKS = [
    IdenticalChannels(),
    AxisMisaligned(),
    RestOffset(),
    IsolatedSpike(),
    LevelCode(),
    BooleanNotBinary(),
]
