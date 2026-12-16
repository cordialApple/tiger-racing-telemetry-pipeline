# Power BI Telemetry Report

Power BI project (`.pbip`, PBIR format) over the telemetry served by this repo's
REST API, covering both cars. Open `tiger-telemetry.pbip` in Power BI Desktop.

Seven pages: four for the 2023 combustion car (Season Overview, Session
Deep-Dive, Engine Health, Findings) and three for the 2026 electric car (EV Drive
Day, EV Thermal, EV Findings).

The three 2023 summary pages carry a page filter on `Sessions[platform] = "ice-2023"`,
because measures such as `Sessions Count` count both cars. The 2026 pages need none:
channel names do not overlap between cars, so their measures are already car-scoped.

**The `.pbix` is a build output, not a source.** The `.pbip` plus the `.Report`
and `.SemanticModel` folders are the source of truth and the only part that
diffs. To produce a `.pbix`, open the `.pbip` in Power BI Desktop and use
File > Save As. `2023-Telemetry-Pipeline-V1.pbix` is an older binary kept for
reference.

Everything here is plain JSON/TMDL, so the report and semantic model diff like
code. The machine-local data cache (`.pbi/cache.abf`) is gitignored, so on first
open the visuals are empty until you refresh, and refresh needs the pipeline
running:

```
docker compose up -d        # TimescaleDB (volume keeps prior ingests)
python main.py all          # ingest data/raw, then serve the API on :8000
```

then **Refresh** in Power BI Desktop.

## Troubleshooting

**"Unable to connect to the remote server."** The API is not up. `docker compose
up -d` only starts TimescaleDB; nothing serves `:8000` until `python main.py
serve` (or `all`) runs. Check with `curl http://localhost:8000/sessions`.

**"Some of the tables have incomplete or no data."** Expected on first open. The
data cache (`.pbi/cache.abf`) is gitignored, so the model ships with metadata
only. It clears after one successful refresh.

**"Formula.Firewall: Query references other queries or steps..."** The fact
tables make several requests per query, so the source needs credentials and a
privacy level before it will refresh:

1. **File > Options and settings > Data source settings**, select
   `http://localhost:8000`, **Edit Permissions**, set Credentials to
   **Anonymous** and Privacy Level to **Public**.
2. If it still blocks, **File > Options and settings > Options > Current File >
   Privacy > Ignore the Privacy Levels**. Safe here, everything is localhost.

## Pages

| Page | What it shows |
|---|---|
| Season Overview | KPI cards (sessions, track time, max RPM, peak lateral G) and per-session bars for track time, channel health, RPM, and peak G |
| Session Deep-Dive | Session + sensor slicers driving a 1 Hz trace (avg with min/max envelope) and a channel summary table |
| Engine Health | Coolant/oil temps, oil pressure, lambda, and WOT cards; temps and oil pressure per session; RPM-vs-coolant scatter |
| Findings | The 2023 analysis distilled: rear brake pressure in low-oil vs other high-RPM seconds, coolant over session time, real-run WOT share, live-vs-flat channels, and a friction circle |
| EV Drive Day | KPI cards (sessions, logged time, max motor RPM, peak pack current, median flow) and per-session bars for logged time, channel health, motor RPM, and peak current |
| EV Thermal | Motor, controller, and pack temperature cards; drivetrain and radiator temps per session; motor RPM vs temperature; coolant flow per session |
| EV Findings | Dead channels, max flow, controller over-temperature seconds, regen seconds, and overcurrent trips; motor temp over run time; pack current vs controller temp; live-vs-flat channels |

The findings themselves, with effect sizes and limits, are in
[`reports/`](../reports/README.md).

## Model notes

- Star schema per the API contract: `Sessions` and `Sensors` dimensions →
  `Channels` (per-session sensor health) → `Readings` (1 Hz long-format fact)
  and `Stats` (full-rate per-session/sensor summary). Composite channel keys
  are `session_id|sensor_name`.
- `Channels`, `Readings`, and `Stats` each use **one M partition that fans out**
  over whatever `GET /sessions` returns, so a new season or session needs no
  model edit. This replaced the old one-static-partition-per-session layout,
  which was frozen at the 18 sessions of 2023.
- **That fan-out makes several requests per query, so the source must be
  configured before the first refresh** or Power Query's privacy firewall
  blocks it. See Troubleshooting.
- Measures live in display folders: Season, Health, Telemetry, Engine
  (incl. `Oil Dip Seconds (8k RPM)`, `Min Oil P at 8k (bar)`,
  `Coolant Temp (C)`), Driver (`WOT Time %`, `WOT Time % (Real Runs)`), and
  Dynamics (peak/signed G measures for the friction circle). The 2026 car adds
  EV Season, EV Drivetrain, EV Power, EV Thermal, EV Cooling, and EV Health.
  69 measures total, 36 of them EV.
- Channel-pinned measures (e.g. `Coolant Temp (C)`) filter
  `Sensors[sensor_name]` internally so visuals need no slicer or filter pane
  entry; cross-channel measures match on **both**
  `Readings[session_id]` and `Readings[t_seconds]`. `t_seconds` restarts in every
  session, so matching on it alone mixes sessions. `tests/test_powerbi_contract.py`
  fails on any measure that does.
- 2023 acceleration measures subtract the rest reading and undo a 37.25 degree logger
  turn. The constants match `analysis/evidence.py`.
- 37 measures, including the oil, g, throttle, and EV corrections, were run in Power BI
  Desktop and compared with a separate pandas calculation, per session and in total, with
  no differences.
