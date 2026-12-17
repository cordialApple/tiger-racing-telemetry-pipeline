import json
import math

import numpy as np
import pytest

import config
from analysis.evidence import (
    LOGGER_TURN_DEG,
    REST_INLINE_G,
    REST_LATERAL_G,
    build_evidence,
    car_axes,
    low_oil_seconds,
    partial_correlation,
    sign_flip_p,
)
from profiling.recordings import Recording, load_recordings


def recording(**columns):
    return Recording("1", "ice-2023", 20, {k.replace("_", " "): tuple(v) for k, v in columns.items()})


def test_turned_logger_is_corrected_to_car_axes():
    turn = math.radians(LOGGER_TURN_DEG)
    braking = recording(
        InlineAcc=[REST_INLINE_G + math.cos(turn)], LateralAcc=[REST_LATERAL_G + math.sin(turn)]
    )
    forward, sideways = car_axes(braking)
    assert forward[0] == pytest.approx(-1)
    assert sideways[0] == pytest.approx(0, abs=1e-9)


def test_low_oil_seconds_never_mix_sessions():
    def session(name, rpm, oil):
        first_second = {"ECU RPM": rpm, "Oil Pressure": oil, "Rear Brake": 10.0}
        healthy = {"ECU RPM": 9000.0, "Oil Pressure": 3.0, "Rear Brake": 1.0}
        healthy |= {"InlineAcc": 0.1, "LateralAcc": 0.5, "ECU ThrottlePos": 50.0}
        columns = {k: (first_second.get(k, healthy[k]),) * 20 + (healthy[k],) * 20 for k in healthy}
        return Recording(name, "ice-2023", 20, columns)

    fast = [session(name, 9000.0, 1.0) for name in "1234"]
    result = low_oil_seconds([*fast, session("5", 2000.0, 0.5)])
    assert result["seconds"] == 4
    assert result["lowest_bar"] == 1.0


def test_sign_flip_p_floor_is_set_by_the_number_of_units():
    assert sign_flip_p([1.0] * 4) == 0.125
    assert sign_flip_p([1.0] * 8) == pytest.approx(0.0078125)


def test_partial_correlation_removes_the_control():
    control = np.arange(20.0)
    noise = np.random.default_rng(0).normal(size=(2, 20))
    assert abs(partial_correlation(control + noise[0], control + noise[1], control)) < 0.5


@pytest.fixture(scope="module")
def evidence():
    return build_evidence(*(load_recordings(config.RAW_DIR / drop) for drop in ("2023", "2026")))


def test_committed_evidence_is_current(evidence):
    committed = json.loads((config.REPORTS_DIR / "evidence.json").read_text(encoding="utf-8"))

    def close(new, old):
        if isinstance(new, dict):
            return new.keys() == old.keys() and all(close(new[key], old[key]) for key in new)
        if isinstance(new, list):
            return len(new) == len(old) and all(map(close, new, old))
        return new == old or new == pytest.approx(old, abs=2e-3)

    assert close(evidence, committed), "run `python main.py evidence`"


def test_low_oil_seconds_differ_in_braking_and_not_in_cornering(evidence):
    low_oil = evidence["low_oil"]
    assert low_oil["rear_brake_bar"]["ci_low"] > 0
    assert low_oil["braking_g"]["ci_low"] > 0
    assert low_oil["cornering_g"]["ci_low"] < 0 < low_oil["cornering_g"]["ci_high"]


def test_oil_pressure_falls_with_each_brake_level(evidence):
    levels = list(evidence["oil_by_brake_level"].values())
    assert levels == sorted(levels, reverse=True)


def test_start_temperature_does_not_predict_the_rise(evidence):
    assert abs(evidence["heat_soak"]["start_vs_rise_partial_r"]) < 0.05
    assert evidence["heat_soak"]["p_value"] > 0.2


@pytest.mark.parametrize(
    ("section", "keys", "template"),
    [
        ("low_oil", ("seconds", "high_rpm_seconds"), "{:.0f} of {:.0f} seconds"),
        ("oil_by_brake_level", ("under 2", "over 15"), "from {:.1f} bar off the brakes to {:.1f} bar"),
        ("low_oil", ("exposure_s",), "{:.0f} s of real exposure"),
        ("battery_power", ("peak_battery_kw",), "{:.0f} kW"),
        ("battery_power", ("held_1s_kw",), "{:.0f} kW over one second"),
        ("hottest_coolant", ("peak_c",), "{:.1f} °C"),
        ("overcurrent_trips", ("trips",), "tripped {:.0f} times"),
        ("pump_off", ("zero_flow_share",), "{:.0%} of the time the motor turned"),
    ],
)
def test_report_quotes_the_computed_numbers(evidence, section, keys, template):
    text = " ".join((config.REPORTS_DIR / "README.md").read_text(encoding="utf-8").split())
    assert template.format(*(evidence[section][key] for key in keys)) in text
