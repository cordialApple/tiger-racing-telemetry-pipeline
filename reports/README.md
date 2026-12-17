# Telemetry Reports

Rendered pages from the Power BI report built over this repo's REST API
(`api/`), plus the season analyses. The report source is committed as a PBIP
project in [`powerbi/`](../powerbi/README.md); these PNGs are the shareable
output, since refreshing the real thing needs a live API.

Seven pages, four for the 2023 combustion car and three for the 2026 EV.

`python main.py evidence` recomputes the main effect sizes into
[evidence.json](evidence.json).

## 2023, UTA Autocross, Oct 7

All 18 sessions come from one afternoon, 2:05 to 3:41 PM by the logger clock. File
numbers are not in time order: S18 is the earliest.

### Season Overview

![Season Overview](season-overview.png)

18 sessions, 33.7 min of logged time, and a 14,706 max RPM. Eight sessions are 10 to
26 s starts and restarts, and only seven hold real runs. Channel health sits flat at
37 to 39%. Peak G is a one-second average on corrected axes; over a
quarter second the car reached 1.4 g braking, 0.9 g accelerating, and 1.7 g cornering.
The vertical axis reads about 3 g at rest, so the g scale itself is unconfirmed.

### Session Deep-Dive

![Session Deep-Dive](session-deep-dive.png)

Session and sensor slicers driving a 1 Hz trace with a min/max envelope, plus a
channel summary table. This is the page for asking "what did channel X do in
session Y", shown here with S7 coolant temperature.

### Engine Health

![Engine Health](engine-health.png)

The cards show peak coolant (110.7 °C), peak oil temperature (103.3 °C), lowest oil
pressure (0.32 bar), and average lambda under load (0.886). Oil pressure only counts
seconds with the engine running.

### Findings

![Findings](findings.png)

1. **Oil pressure drops under braking.** 129 of 304 seconds above 8,000 RPM dip below
   1.5 bar, 24 s of real exposure. Rear brake pressure peaks at **13.6 bar in those seconds
   against 4.1 bar in the rest** (difference 9.6, 95% CI 7.5 to 11.6, 7 of 7 sessions).
   The average low falls from 2.8 bar off the brakes to 1.2 bar at over 15 bar of rear brake.
   Cornering is level (1.01 vs 1.05 g, CI -0.15 to 0.06). *Action:* check oil level, the
   fore-aft baffle, and pickup position, inspect the bearings, and alarm on oil pressure
   together with RPM.
2. **Cooling on long runs is untested.** S18 peaked at 110.7 °C while parked between
   two runs, then fell to 92 °C. Of its 112 s above 100 °C, 97 were at parked RPM. The longest
   run is under 100 s, so this data cannot forecast an endurance event. *Action:* log one
   run of ten minutes or more, with fan state.
3. **Half the channels are flat, including the valuable half.** 50 of 82 channels
   (61%) read zero all day: wheel speeds, vehicle speed, wheel slip, gear, fuel
   trims, and knock. No GPS was logged at all. *Action:* fix the wiring and logger config before the next event.
4. **The logger is mounted about 37 degrees off axis.** It also reads positive under
   braking and about -0.17 g at rest, so raw channels mix braking with cornering. The
   dashboard corrects all three. *Action:* remount it, or zero and align it before each event.
5. **Full throttle is rare.** Throttle touches 90% in 2.7% of logged seconds in the seven
   run sessions, idling included, and never in S18. *Action:* check the throttle stop and sensor calibration. This data does
   not support a gearing or coaching change.

**The braking effect holds at matched moments.** After brake onset, pressure falls 0.86 bar
more than at moments with the same RPM, cornering, and oil temperature (difference in
differences, 95% CI 0.53 to 1.19). Drivers lift within about 0.2 s of braking, so part of that
may be throttle. Full analysis: [lap-estimation](https://github.com/cordialApple/time-series-unsupervised-lap-estimation).

## 2026, drive day, Jul 18

21 unique sessions, four drivers, 19.9 min at 10 Hz. The car runs a **DTI HV-500
family inverter** and an **Orion BMS 2**. Files logged seconds apart are one outing, and
only four driving blocks sit more than three minutes apart. With four blocks a sign-flip
test cannot go below p = 0.125, so read the effect sizes.

### Channels that do not mean what they say

| Channel | What it really is |
|---|---|
| `Pack_SOC` | A pack temperature. Identical to `TSB HighTemp` in every sample |
| `Fault Code` | Zero 78% of the time. Most of the rest is code 2, the inverter reporting that high voltage is off. Only code 4 is a trip |
| `Cell Low` | One faulty-looking sensor. It reads about 19 °C below the other 59 in its bank, and `Cell Low` follows it |
| `DC Current` | Reads about a quarter below the battery sensor near peak load |
| `Pack_Open_Volta` | Reads 0.9 or 1.0 with the bus near 320 V, so it is not a voltage |
| `CAN1 ERRORS` | Only takes 16, 19, 24, and 32. A code of unknown meaning, not a count |

**21 of 60 channels are flat all day**, though four of those are alarms that should read
zero. The inertial block exists in one file and reads zero there too, so there are no
g traces. `Motor RPM` looks plausible as shaft speed, though
no second speed channel can confirm it.

### EV Drive Day

![EV Drive Day](ev-drive-day.png)

**Logged time is not driving time.** The motor turns for about 11.4 of 19.9 minutes, and
five sessions never move.

**Peak power was about 46 kW**, for one 0.1 s sample, or 42 kW over one second, against an
80 kW limit. That uses the battery sensor, which peaked at 161 A. The inverter's own channel
gives 38 kW. Neither is calibrated, so treat 38 to 46 kW as a rough range. Mean power
with the motor turning was 7.0 kW.

**Almost no energy came back.** 1.35 kWh went out and about 1 Wh returned, over 16 seconds
of current into the pack.

### EV Thermal

![EV Thermal](ev-thermal.png)

**Coolant probably stopped for part of the driving.** Flow reads zero for 14% of the time the motor turned,
all of it in four files. The sensor is uncalibrated and throws false pulses, so read it as
moving or not moving, and not as a rate to hold against a datasheet.

**Temperatures stayed moderate.** Motor peaked at 61.9 °C, controller 68.9 °C, pack 41 °C.
The car's own 60 °C flags came on in 33 seconds for the controller and 13 for the motor.
The motor and controller peaks both came in one file, which started hot and had no steady
coolant flow for the first 38 s.

**Hot starts give hot peaks.** A run adds only 2.6 °C on average, and start temperature does
not predict the rise (partial r = 0.00, 16 files).

### EV Findings

![EV Findings](ev-findings.png)

1. **Confirm coolant flow before each launch.** Two files launch with zero flow and two lose it
   mid-run. Find out why.
2. **Try a lower current ceiling.** Fault 4 tripped 11 times, counting flags under 3 s apart as
   one trip, and only in pulls that reached about 300 A on the AC channel. 11 of 30 such pulls
   tripped. A trip's flags span a median 0.9 s. Confirm first whether the
   inverter setting and the log use peak or RMS amps, since 300 A peak is about 212 A RMS.
3. **Find the cold battery sensor.** Check whether the BMS uses it for any limit.
4. **Validate the logger config before the event.** Dead channels and a missing inertial
   block cost this season data, as flat channels did in 2023.
5. **Reject flow pulses too short to be real.** 1.26% of samples exceed the 0 to 40 range,
   up to 4,132. Inverter noise fits and is not confirmed.

### What this dataset cannot tell you

The whole drive day is shorter than one endurance run, and the longest file is 229 s. It
cannot show whether the cooling holds up, in either direction. Single-file fits for a
thermal time constant return anything from seconds to hours. It also does not record which
event was being practised, because speed, position, and g were not logged.

Two changes fix that: run one deliberate endurance simulation, and log bus voltage and
current faster than 10 Hz so power peaks can be audited.

## Reproducing

The visuals are driven by measures in the model's `Season`, `Health`, `Telemetry`,
`Engine`, `Driver`, `Dynamics`, and six `EV *` folders. To rebuild from scratch: bring up the API
(`docker compose up -d` then `python main.py all`), point Power BI's Web/JSON connector at `http://localhost:8000`,
and model the star schema described in the root
[README](../README.md#api-power-bi-connection).
