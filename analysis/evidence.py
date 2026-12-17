from itertools import pairwise, product
from math import cos, radians, sin

import numpy as np
from scipy.stats import t

# Rest reading and turn of the 2023 logger. Readings.tmdl uses the same three numbers.
REST_INLINE_G = -0.1695
REST_LATERAL_G = -0.1810
LOGGER_TURN_DEG = 37.25

HIGH_RPM = 8000
LOW_OIL_BAR = 1.5
BRAKE_LEVELS_BAR = {
    "under 2": (-np.inf, 2),
    "2 to 10": (2, 10),
    "10 to 15": (10, 15),
    "over 15": (15, np.inf),
}
PARKED_RPM = 4500
TURNING_RPM = 50
OVERCURRENT = 4
SAME_OUTING_S = 30
BATTERY_SENSORS = 60


def columns(recording, *names):
    return [np.array(recording.columns[name], dtype=float) for name in names]


def by_second(values, hz, reduce):
    edges = np.arange(0, len(values), hz)
    return reduce.reduceat(values, edges)


def mean_by_second(values, hz):
    totals = by_second(values, hz, np.add)
    return totals / by_second(np.ones(len(values)), hz, np.add)


def moving_mean(values, samples):
    return np.convolve(values, np.ones(samples) / samples, mode="valid")


def sign_flip_p(differences):
    differences = np.asarray(differences, dtype=float)
    signs = np.array(list(product([1, -1], repeat=len(differences))))
    return float(np.mean(np.abs(signs @ differences) >= abs(differences.sum()) - 1e-12))


def paired(treated, control):
    differences = np.asarray(treated, dtype=float) - np.asarray(control, dtype=float)
    error = differences.std(ddof=1) / np.sqrt(len(differences))
    half = float(t.ppf(0.975, len(differences) - 1)) * error
    return {
        "treated": float(np.mean(treated)),
        "control": float(np.mean(control)),
        "difference": float(differences.mean()),
        "ci_low": float(differences.mean() - half),
        "ci_high": float(differences.mean() + half),
        "p_value": sign_flip_p(differences),
        "units": len(differences),
    }


def low_oil_seconds(recordings):
    """Compare low-oil seconds with other high-rpm seconds of the same session."""
    rows, exposure_s, high_rpm_seconds = [], 0.0, 0
    for recording in recordings:
        hz = recording.sample_hz
        rpm, oil, brake, throttle = columns(
            recording, "ECU RPM", "Oil Pressure", "Rear Brake", "ECU ThrottlePos"
        )
        forward, sideways = car_axes(recording)
        high = mean_by_second(rpm, hz) >= HIGH_RPM
        oil_low = by_second(oil, hz, np.minimum)
        low = high & (oil_low < LOW_OIL_BAR)
        high_rpm_seconds += int(high.sum())
        if not low.any():
            continue
        exposure_s += float(((rpm >= HIGH_RPM) & (oil < LOW_OIL_BAR)).sum() / hz)
        other = high & ~low
        row = {
            "session": recording.session_id,
            "low_oil_seconds": int(low.sum()),
            "lowest_bar": float(oil_low[high].min()),
        }
        signals = {
            "rear_brake_bar": by_second(brake, hz, np.maximum),
            "braking_g": by_second(np.clip(-forward, 0, None), hz, np.maximum),
            "cornering_g": by_second(np.abs(sideways), hz, np.maximum),
            "throttle_pct": mean_by_second(throttle, hz),
        }
        for name, signal in signals.items():
            row[name] = [float(signal[group].mean()) for group in (low, other)]
        rows.append(row)
    rows.sort(key=lambda row: int(row["session"]))
    contrasts = ("rear_brake_bar", "braking_g", "cornering_g", "throttle_pct")
    return {
        "sessions": rows,
        "seconds": sum(row["low_oil_seconds"] for row in rows),
        "high_rpm_seconds": high_rpm_seconds,
        "exposure_s": exposure_s,
        "lowest_bar": min(row["lowest_bar"] for row in rows),
        **{name: paired(*zip(*(row[name] for row in rows), strict=True)) for name in contrasts},
    }


def oil_by_brake_level(recordings):
    """Mean per-second oil pressure low above 8000 rpm, by peak rear brake pressure."""
    levels = {name: [] for name in BRAKE_LEVELS_BAR}
    for recording in recordings:
        hz = recording.sample_hz
        rpm, oil, brake = columns(recording, "ECU RPM", "Oil Pressure", "Rear Brake")
        high = mean_by_second(rpm, hz) >= HIGH_RPM
        oil_low, pressed = by_second(oil, hz, np.minimum), by_second(brake, hz, np.maximum)
        for name, (low, top) in BRAKE_LEVELS_BAR.items():
            picked = high & (pressed >= low) & (pressed < top)
            if picked.any():
                levels[name].append(float(oil_low[picked].mean()))
    return {name: float(np.mean(values)) for name, values in levels.items()}


def car_axes(recording):
    inline, lateral = columns(recording, "InlineAcc", "LateralAcc")
    inline, lateral = inline - REST_INLINE_G, lateral - REST_LATERAL_G
    turn = radians(LOGGER_TURN_DEG)
    forward = -(cos(turn) * inline + sin(turn) * lateral)
    return forward, sin(turn) * inline - cos(turn) * lateral


def peak_grip(recordings):
    """Peaks held for a quarter second, on axes corrected for rest reading and logger turn."""
    peaks = []
    for recording in recordings:
        window = recording.sample_hz // 4
        forward, sideways = (moving_mean(axis, window) for axis in car_axes(recording))
        peaks.append((-forward.min(), forward.max(), np.abs(sideways).max()))
    braking, accelerating, cornering = np.max(peaks, axis=0)
    return {
        "braking_g": float(braking),
        "accelerating_g": float(accelerating),
        "cornering_g": float(cornering),
    }


def hottest_coolant(recordings):
    recording = max(recordings, key=lambda r: max(r.columns["ECU CoolantTemp"]))
    hz = recording.sample_hz
    coolant, rpm = columns(recording, "ECU CoolantTemp", "ECU RPM")
    hot = by_second(coolant, hz, np.maximum) >= 100
    return {
        "session": recording.session_id,
        "peak_c": float(coolant.max()),
        "peak_at_s": float(coolant.argmax() / hz),
        "rpm_at_peak": float(rpm[coolant.argmax()]),
        "end_c": float(coolant[-hz:].mean()),
        "seconds_above_100": int(hot.sum()),
        "parked_seconds_above_100": int((hot & (mean_by_second(rpm, hz) < PARKED_RPM)).sum()),
    }


def outings(recordings):
    """Files logged seconds apart are one drive, so they count as one unit."""
    ordered = sorted(recordings, key=lambda recording: recording.started_at)
    groups, end = [], None
    for recording in ordered:
        start = recording.started_at.timestamp()
        if end is None or start - end > SAME_OUTING_S:
            groups.append([])
        groups[-1].append(recording)
        end = start + len(recording.columns["Motor RPM"]) / recording.sample_hz
    return groups


def battery_power(recordings):
    names = ("Motor RPM", "MC Volts", "Pack_Current", "DC Current")
    stacked = [np.vstack(columns(recording, *names)) for recording in recordings]
    rpm, volts, pack, inverter = np.hstack(stacked)
    turning = rpm > TURNING_RPM
    bands = (10, 20, 40, 60, 80, 100, 120, 165)
    ratios = []
    for group in outings(recordings):
        _, _, pack_a, inverter_a = np.hstack([np.vstack(columns(r, *names)) for r in group])
        row = []
        for low, high in pairwise(bands):
            inside = (pack_a >= low) & (pack_a < high)
            enough = inside.sum() >= 10
            row.append(inverter_a[inside].mean() / pack_a[inside].mean() if enough else np.nan)
        ratios.append(row)
    ratios = np.array(ratios)
    measured = np.isfinite(ratios[:, 1]) & np.isfinite(ratios[:, -2:]).any(axis=1)
    heavy = np.nanmean(ratios[measured][:, -2:], axis=1)
    return {
        "peak_battery_kw": float((volts * pack).max() / 1000),
        "peak_inverter_kw": float((volts * inverter).max() / 1000),
        "peak_battery_a": float(pack.max()),
        "peak_inverter_a": float(inverter.max()),
        "held_1s_kw": float(max(moving_mean(v * p, 10).max() for _, v, p, _ in stacked) / 1000),
        "mean_turning_kw": float((volts * pack)[turning].mean() / 1000),
        "energy_wh": float((volts * np.clip(pack, 0, None)).sum() / 36000),
        "returned_wh": float((volts * np.clip(-pack, 0, None)).sum() / 36000),
        "ratio_heavy_vs_medium": paired(heavy, ratios[measured][:, 1]),
    }


def pump_off(recordings):
    turning_s, off_s = {}, {}
    for recording in recordings:
        rpm, flow = columns(recording, "Motor RPM", "Flowrate")
        turning = rpm > TURNING_RPM
        turning_s[recording.session_id] = float(turning.sum() / recording.sample_hz)
        off_s[recording.session_id] = float((turning & (flow == 0)).sum() / recording.sample_hz)
    worst = sorted(off_s.values(), reverse=True)
    return {
        "turning_s": sum(turning_s.values()),
        "zero_flow_s": sum(off_s.values()),
        "zero_flow_share": sum(off_s.values()) / sum(turning_s.values()),
        "share_in_four_files": sum(worst[:4]) / sum(worst),
    }


def partial_correlation(x, y, control):
    design = np.column_stack([np.ones(len(control)), control])
    x, y = (v - design @ np.linalg.lstsq(design, v, rcond=None)[0] for v in (x, y))
    return float(x @ y / np.sqrt((x @ x) * (y @ y)))


def heat_soak(recordings, draws=4999, seed=2026):
    """Peak contains start, so the null keeps each rise with its duration and shuffles the pairs."""
    start, peak, duration = [], [], []
    for recording in recordings:
        rpm, motor = columns(recording, "Motor RPM", "Motor Temp")
        if (rpm > TURNING_RPM).sum() >= recording.sample_hz:
            start.append(motor[0])
            peak.append(motor.max())
            duration.append(len(motor) / recording.sample_hz)
    start, peak, duration = map(np.array, (start, peak, duration))
    rng = np.random.default_rng(seed)
    rise = peak - start
    orders = [rng.permutation(len(start)) for _ in range(draws)]
    null = np.array([
        partial_correlation(start, start + rise[order], duration[order]) for order in orders
    ])
    observed = partial_correlation(start, peak, duration)
    return {
        "files": len(start),
        "mean_rise_c": float(rise.mean()),
        "start_vs_peak_partial_r": observed,
        "start_vs_rise_partial_r": partial_correlation(start, rise, duration),
        "null_median": float(np.median(null)),
        "p_value": float((1 + np.sum(null >= observed)) / (1 + draws)),
    }


def cold_battery_sensor(recordings):
    """Therm1_Val steps through 60 sensors, one per row, so every 60 rows hold one full scan."""
    cold, others, counts, reported = [], [], [], []
    for recording in recordings:
        scan, cell_low = columns(recording, "Therm1_Val", "Cell Low")
        full = len(scan) // BATTERY_SENSORS * BATTERY_SENSORS
        scans, lows = (v[:full].reshape(-1, BATTERY_SENSORS) for v in (scan, cell_low))
        for rows, low in zip(scans, lows, strict=True):
            if rows.min() <= 0:
                continue
            is_cold = rows < np.median(rows) - 8
            counts.append(int(is_cold.sum()))
            if counts[-1] == 1:
                cold.append(float(rows[is_cold][0]))
                others.append(float(rows[~is_cold].mean()))
                reported.append(float(np.median(low)))
    return {
        "scans": len(counts),
        "scans_with_one_cold_sensor": counts.count(1),
        "gap_c": float(np.mean(others) - np.mean(cold)),
        "cold_range_c": [min(cold), max(cold)],
        "cell_low_matches": float(np.mean(np.abs(np.array(reported) - cold) <= 1)),
    }


def overcurrent_trips(recordings):
    lengths, fault_s = [], 0.0
    for group in outings(recordings):
        moments = []
        for recording in group:
            (fault,) = columns(recording, "Fault Code")
            begin = recording.started_at.timestamp()
            tripped = np.flatnonzero(fault == OVERCURRENT)
            moments += [begin + index / recording.sample_hz for index in tripped]
            fault_s += len(tripped) / recording.sample_hz
        if moments:
            splits = np.flatnonzero(np.diff(moments) > 3) + 1
            lengths += [part[-1] - part[0] + 0.1 for part in np.split(np.array(moments), splits)]
    return {"trips": len(lengths), "median_s": float(np.median(lengths)), "fault_s": fault_s}


def rounded(value):
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [rounded(item) for item in value]
    return round(value, 4) if isinstance(value, float) else value


def build_evidence(ice, ev):
    return rounded({
        "low_oil": low_oil_seconds(ice),
        "oil_by_brake_level": oil_by_brake_level(ice),
        "peak_grip": peak_grip(ice),
        "hottest_coolant": hottest_coolant(ice),
        "battery_power": battery_power(ev),
        "pump_off": pump_off(ev),
        "heat_soak": heat_soak(ev),
        "cold_battery_sensor": cold_battery_sensor(ev),
        "overcurrent_trips": overcurrent_trips(ev),
    })
