import math
import random
from dataclasses import replace

import pytest

import config
from checks.base import CheckContext
from checks.signals import (
    AxisMisaligned,
    BooleanNotBinary,
    IdenticalChannels,
    IsolatedSpike,
    LevelCode,
    RestOffset,
)
from parser.models import SensorSpec
from parser.specs import SpecLoader
from profiling.recordings import Recording, load_recordings

HZ = 20


def spec(name, low=None, high=None, data_type="float"):
    return SensorSpec(name, "", None, data_type, low, high)


def recording(columns, session_id="s1", platform="ice-2023"):
    return Recording(session_id, platform, HZ, {k: tuple(v) for k, v in columns.items()})


def run(check, recordings, specs=()):
    ctx = CheckContext(profiles={}, specs=list(specs), recordings={"drop": tuple(recordings)})
    return list(check.run(ctx))


def lap(tilt_deg=0.0, reverse=False, seed=0):
    noise = random.Random(seed)
    phases = [(0.0, 0.0, 0.0)] * 60 + [(0.5, 0.0, 90.0)] * 60 + [(-0.9, 25.0, 0.0)] * 60
    tilt, sign = math.radians(tilt_deg), -1 if reverse else 1
    forward = [sign * g + noise.gauss(0, 0.01) for g, _, _ in phases]
    return recording({
        "InlineAcc": [g * math.cos(tilt) for g in forward],
        "LateralAcc": [g * math.sin(tilt) for g in forward],
        "VerticalAcc": [1.0] * len(phases),
        "YawRate": [noise.gauss(0, 0.1) for _ in phases],
        "Rear Brake": [brake for _, brake, _ in phases],
        "ECU ThrottlePos": [throttle for _, _, throttle in phases],
    }, session_id=f"s{seed}")


def laps(**kwargs):
    return [lap(seed=seed, **kwargs) for seed in range(3)]


def parked(long=0.0, lat=0.0, vert=1.0):
    still = {"InlineAcc": long, "LateralAcc": lat, "VerticalAcc": vert, "YawRate": 0.0}
    return recording({name: [value] * 2 * HZ for name, value in still.items()})


def test_identical_channels_flagged_once_per_group():
    ramp = range(6)
    findings = run(IdenticalChannels(), [recording({"SOC": ramp, "Temp": ramp, "RPM": range(1, 7)})])
    assert [f.subject for f in findings] == ["SOC"]
    assert "Temp" in findings[0].detail


def test_identical_channels_ignores_two_state_channels():
    switch = [0, 1, 0, 1]
    assert run(IdenticalChannels(), [recording({"Enable": switch, "Ready": switch})]) == []


def test_identical_channels_needs_every_recording_to_match():
    same = recording({"A": range(6), "B": range(6)})
    differ = recording({"A": range(6), "B": [0, 1, 2, 3, 4, 9]}, session_id="s2")
    assert run(IdenticalChannels(), [same, differ]) == []


def test_aligned_axes_pass():
    assert run(AxisMisaligned(), laps()) == []


@pytest.mark.parametrize("tilt_deg", [-37, 15, 37])
def test_turned_logger_reports_its_angle(tilt_deg):
    detail = run(AxisMisaligned(), laps(tilt_deg=tilt_deg))[0].detail
    assert f"turned {tilt_deg} degrees" in detail
    assert "positive" not in detail


def test_reversed_axis_flagged_without_a_tilt():
    detail = run(AxisMisaligned(), laps(reverse=True))[0].detail
    assert "reads positive under braking" in detail
    assert "turned" not in detail


def test_axis_check_says_when_it_cannot_run():
    findings = run(AxisMisaligned(), laps()[:2])
    assert [f.severity for f in findings] == ["info"]
    assert "not checkable" in findings[0].detail


def test_axis_check_survives_a_car_with_no_pedal_channels():
    assert run(AxisMisaligned(), [parked()])[0].severity == "info"


def test_level_accelerometer_passes_at_rest():
    assert run(RestOffset(), [parked()]) == []


@pytest.mark.parametrize(
    ("reading", "subject"),
    [
        ({"long": -0.17}, "InlineAcc"),
        ({"lat": 0.18}, "LateralAcc"),
        ({"vert": -2.95}, "VerticalAcc"),
    ],
)
def test_rest_offset_names_the_axis(reading, subject):
    assert [f.subject for f in run(RestOffset(), [parked(**reading)])] == [subject]


def test_rest_offset_leaves_a_dead_sensor_to_the_constant_channel_check():
    assert run(RestOffset(), [parked(vert=0.0)]) == []


def test_rest_offset_ignores_a_car_that_never_stops():
    moving = parked(long=0.5)
    moving = replace(moving, columns=moving.columns | {"YawRate": (-20.0, 20.0) * HZ})
    assert run(RestOffset(), [moving]) == []


@pytest.mark.parametrize(
    ("column", "expected"),
    [([5, 5, 73, 6, 5], 1), ([50, 50, -10, 50], 1), ([5, 40, 73, 40, 5], 0), ([5, 5, 73, 73, 73], 0)],
)
def test_isolated_spike(column, expected):
    specs = [spec("Rear Brake", 0, 100)]
    assert len(run(IsolatedSpike(), [recording({"Rear Brake": column})], specs)) == expected


@pytest.mark.parametrize(
    ("column", "expected"),
    [([0, 16, 24, 32, 19], 1), ([31, 32, 33, 34], 0), ([0, 181, 190], 0), ([1.5, 8.0, 30.0], 0)],
)
def test_level_code(column, expected):
    specs = [spec("CAN1 ERRORS", 0, 255, "integer")]
    assert len(run(LevelCode(), [recording({"CAN1 ERRORS": column})], specs)) == expected


def test_boolean_not_binary_counts_the_odd_samples():
    specs = [spec("Cut", data_type="boolean")]
    assert "2 of 4" in run(BooleanNotBinary(), [recording({"Cut": [0, 0.4, 1, 2]})], specs)[0].detail
    assert run(BooleanNotBinary(), [recording({"Cut": [0, 1, 1]})], specs) == []


@pytest.fixture(scope="module")
def corpus():
    return CheckContext(
        profiles={}, specs=SpecLoader().load(),
        recordings={d: load_recordings(config.RAW_DIR / d) for d in ("2023", "2026")},
    )


def test_duplicate_files_load_once(corpus):
    assert {drop: len(found) for drop, found in corpus.recordings.items()} == {"2023": 18, "2026": 21}


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        (IdenticalChannels(), {("2023", "ECU IgnitionAng1 dup 1"), ("2026", "Pack_SOC")}),
        (AxisMisaligned(), {("2023", "InlineAcc")}),
        (RestOffset(), {("2023", "InlineAcc"), ("2023", "LateralAcc"), ("2023", "VerticalAcc")}),
        (IsolatedSpike(), {("2023", "ECU Lambda1"), ("2023", "Rear Brake"), ("2026", "Flowrate")}),
        (LevelCode(), {("2026", "CAN1 ERRORS")}),
        (BooleanNotBinary(), {("2023", "ECU DecelCutActi"), ("2023", "ECU EngLimitAct")}),
    ],
    ids=lambda value: getattr(value, "id", None),
)
def test_known_faults_in_the_committed_data(corpus, check, expected):
    flagged = {(f.scope, f.subject) for f in check.run(corpus) if "not checkable" not in f.detail}
    assert flagged == expected
