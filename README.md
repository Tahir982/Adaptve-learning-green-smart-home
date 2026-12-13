# An Adaptive Learning Green Smart Home

A university Final Year Project (FYP) prototype. Three machine-learning
models are served by a FastAPI backend and shown on an HTML/CSS/JavaScript
dashboard:

| Model | Purpose | Data it was trained on |
|---|---|---|
| Random Forest classifier | Room occupancy (Occupied / Not occupied) | UCI Occupancy Detection dataset (an office room, February 2015) |
| HistGradientBoosting regressor | Energy use 10 minutes ahead | UCI Appliances Energy Prediction dataset (whole-house use, 2016) |
| Isolation Forest, one per appliance (Fan, LED) | Appliance anomaly detection | **Synthetic** data from the project's own generator script |

## Current status: read this first

**Implemented:**

- Three trained models, loaded once when the backend starts.
- A FastAPI backend with prediction endpoints for all three models, including:
  - input validation that rejects NaN, infinity, impossible and inconsistent values;
  - an anomaly history that invalid readings can't change.
- A dashboard that calls all three endpoints with **fixed demonstration
  inputs** taken from the datasets, or chosen for the anomaly demo.
- An anomaly demo endpoint that scores readings without touching the live
  anomaly history.
- A SQLite database foundation: schema for devices, readings, predictions,
  anomaly events, energy and system events, created at startup (see
  [Database](#database)).
- An authenticated telemetry endpoint, `POST /api/v1/telemetry` (see
  [Telemetry](#telemetry-post-apiv1telemetry)). It accepts one reading
  (environment, Fan and LED) from a device that has a key, runs the
  occupancy and anomaly models, and stores the reading and the results in
  the database. No ESP32 sends to it yet.
- A software telemetry simulator (`simulator/`, see
  [Software telemetry simulator](#software-telemetry-simulator)) that sends
  **synthetic** readings from six fixed scenarios to the telemetry endpoint
  with its own key. It is a development substitute for the ESP32, not
  hardware.
- Read-only history endpoints (`GET /api/v1/devices` and
  `GET /api/v1/history/...`, see [History API](#history-api)) that return
  stored readings, occupancy results, appliance readings and anomaly
  events. **Temporarily available only from this computer** (loopback).
- Alert management (`GET /api/v1/alerts` and
  `POST /api/v1/alerts/{event_id}/acknowledge`, see [Alerts](#alerts)):
  list stored anomaly alerts and mark them as reviewed. The status is
  stored in SQLite and survives restarts. This computer only.
- Appliance energy monitoring (`GET /api/v1/energy/summary` and
  `GET /api/v1/energy/history`, see [Appliance energy](#appliance-energy)):
  Fan and LED energy (Wh, kWh) calculated from the time between stored
  power readings, with coverage, per period and in 15-minute, hourly or
  daily buckets. Read-only, this computer only. Today's readings are
  simulated, so the figures are simulated energy.
- Dashboard navigation between two views, **Overview** (the default) and
  **Energy Analytics** (see [Dashboard views](#dashboard-views)). Energy
  Analytics lists the registered devices and shows the selected device's
  Fan and LED energy for the last 24 hours (figures, a Fan/LED comparison
  and an hourly chart), the backend's switch-off recommendations
  (suggestions only) and a simulated savings scenario (hypothetical, not
  measured).
- 1893 automated tests (pytest).

**Not implemented:**

- **Hardware integration.** There is no ESP32 firmware, wiring, sensor code
  or relay control. `hardware/esp32/` and `hardware/circuit_simulation/` are
  empty.
- **Live sensor data.** No physical sensor is connected and no real
  appliance has been measured. The dashboard demonstrations use fixed
  inputs; the simulator sends synthetic readings.
- **Dashboard history, alerts and energy.** The dashboard doesn't use the
  sensor history or alert endpoints. Energy Analytics shows the energy
  figures, the Fan/LED comparison, the hourly energy chart, the
  switch-off recommendations and the simulated savings. There is no remote
  (network) access to these endpoints.
- **Energy optimisation.** There are only rule-based switch-off
  recommendations (see [Switch-off recommendations](#switch-off-recommendations)),
  no learned optimisation and no measured savings. With the current
  occupancy model they will rarely appear. Savings are only simulated
  (see [Simulated savings](#simulated-savings-hypothetical)).
- **Adaptive or online learning.** The models are trained offline once and
  never update while the system runs.
- **Appliance control.** The system predicts and detects; it doesn't switch
  anything on or off.
- **Charts.** The energy chart is a placeholder. Three of the five sidebar
  menu items (Occupancy, Appliances, Anomaly Alerts) show "under
  development".

## Important limitations

- **Energy forecasting uses whole-house historical data.**
  - The model predicts the whole-house UCI `Appliances` energy (Wh per
    10 minutes; training data range 10 to 1,080 Wh).
  - It hasn't learned Fan/LED-scale consumption: any history from 0 to
    17 Wh gives the same forecast, 36.32 Wh.
  - On the held-out test period its MAE is 25.67 Wh, against 26.75 Wh for a
    "next value = current value" baseline (about 4% better).
- **Anomaly training data is synthetic.**
  - It was generated by `01_generate_development_data.py`, and the
    "independent" evaluation set comes from the same generator with a
    different random seed.
  - A simple threshold rule detects these simulated anomalies perfectly,
    while the Isolation Forest reaches F1 of about 0.52 to 0.63, with 12 to 21
    false alarms per appliance per day.
  - Performance on real appliances is not verified.
- **Occupancy results come from an office dataset.**
  - The deployed decision threshold is 0.60. At that threshold, F1 is 0.893
    on `datatest2.txt` and 0.905 on `datatest.txt`.
  - The "Light" feature dominates the model: a rule of "Light > 300 lux"
    scores higher on both test files.
  - Performance in a real home is not verified.
- **Clients must calculate inputs themselves** (prediction endpoints).
  - Occupancy: the client sends the humidity ratio, which the backend only
    checks for consistency. (The telemetry endpoint calculates it itself.)
  - Energy: the client sends all 11 lag, rolling and time features.
- **Anomaly history is in memory, per process.** It is lost on restart.
  The prediction endpoint `/api/anomaly/predict` uses one shared history
  for all callers, and its reset endpoint has no authentication. Telemetry
  keeps a separate history for each device.
- **Single-machine use only.** The backend accepts browser requests only
  from `http://127.0.0.1:5500` (see Dashboard below).
- **Internet for cosmetics.** The dashboard loads Bootstrap CSS and the Inter
  font from the internet; without a connection only the styling is affected.

## Folder structure

```
Adaptive_Learning_Green_Smart_Home/
├── ai_models/
│   ├── occupancy_prediction/
│   │   ├── data/      UCI occupancy files (datatraining, datatest, datatest2) and result CSVs
│   │   ├── models/    occupancy_random_forest.pkl   <- used by the backend
│   │   ├── plots/     exploratory plots
│   │   └── src/       numbered development scripts 01-13
│   ├── energy_demand_estimation/
│   │   ├── data/      energydata_complete.csv, prepared splits and result CSVs
│   │   ├── models/    energy_forecasting_model.pkl  <- used by the backend
│   │   ├── plots/
│   │   └── src/       numbered development scripts 01-12
│   └── appliance_anomaly_detection/
│       ├── data/      synthetic data, feature files and result CSVs
│       ├── models/    fan_/led_state_aware_isolation_forest.pkl and
│       │              state_aware_thresholds.csv     <- used by the backend
│       │              (fan_/led_isolation_forest.pkl and anomaly_thresholds.csv
│       │               are from an earlier experiment and are not used)
│       └── src/       numbered development scripts 01-19
├── backend/
│   ├── main.py        FastAPI app: request models, endpoints, CORS, error handling
│   ├── config.py      runtime settings from SMART_HOME_* environment variables
│   ├── logging_config.py  console and rotating file logging
│   ├── database.py    SQLite connections (read-write and read-only), transactions and schema
│   ├── api/telemetry_schemas.py   telemetry request and response models
│   ├── api/history_schemas.py     history query rules and response models
│   ├── api/alert_schemas.py       alert query rules and response models
│   ├── api/energy_schemas.py      energy query rules and response models
│   ├── api/recommendation_schemas.py  recommendation query and response models
│   ├── api/savings_schemas.py  savings simulation query and response models
│   ├── simulate_savings.py  command line for the savings simulation
│   └── services/      occupancy_service.py, energy_service.py, anomaly_service.py,
│                      telemetry_service.py (authentication, AI and storage),
│                      history_service.py (read-only history queries),
│                      alert_service.py (alert list and acknowledgement),
│                      energy_calculation.py (timestamp-based Fan/LED energy),
│                      energy_monitoring_service.py (energy summary and history),
│                      recommendation_rules.py (switch-off rules and parameters),
│                      recommendation_service.py (reads evidence for the rules),
│                      savings_simulation.py (hypothetical savings, in memory),
│                      savings_service.py (reads data for the simulation)
├── dashboard/frontend/
│   ├── index.html     dashboard page
│   ├── css/style.css
│   ├── js/app.js      calls the backend; switches between views
│   └── connection_test.html   simple /health check page
├── simulator/         software telemetry simulator (synthetic readings; not hardware)
│   ├── config.py      settings from SMART_HOME_* environment variables
│   ├── scenarios.py   scenarios A-F (fixed values, optional seeded noise)
│   ├── device.py      payloads and sequence numbers
│   ├── client.py      HTTP client (httpx) with safe retries
│   ├── main.py        command line: python -m simulator.main
│   └── verify.py      read-only database check: python -m simulator.verify
├── tests/             pytest suite (1893 tests; tests/frontend/ holds the browser test page)
├── logs/              backend.log, created at runtime (not in Git)
├── data/              smart_home.db, created at runtime (not in Git)
├── hardware/          esp32/ and circuit_simulation/ (empty: planned work)
├── dataset/, documentation/   (empty)
├── pytest.ini
└── requirements.txt
```

`ai_models/appliance_anomaly_detection/data/REFIT_anomalies.csv` is not used
by any current script.

## Software architecture

```
Browser (dashboard/frontend, served at http://127.0.0.1:5500)
   |  fetch() JSON requests
   v
FastAPI backend (backend/main.py, http://127.0.0.1:8000)
   |  Pydantic request validation (HTTP 422 on bad single values)
   v
Services (backend/services/*.py)
   |  cross-field validation (HTTP 400), feature ordering
   v
Trained model files (ai_models/*/models/*.pkl), loaded once at startup

SQLite database (backend/database.py, data/smart_home.db)
   created/upgraded at startup; written by POST /api/v1/telemetry
   (readings and results) and by POST /api/v1/alerts/{event_id}/acknowledge
   (acknowledgement columns only); read (read-only connection) by
   GET /api/v1/devices, /api/v1/history/*, /api/v1/alerts and
   /api/v1/energy/* (energy calculated by services/energy_calculation.py)

Software simulator (simulator/) or ESP32 (future)
   --X-Device-Key-->  POST /api/v1/telemetry
   -> occupancy model + anomaly models (existing services) -> SQLite
```

## Setup (Windows, PowerShell)

All commands are run from the project root folder.

### 1. Python environment

Use Python 3.13. The project was developed and tested with 3.13.17.

```powershell
py -3.13 -m venv venv
```

If `venv` already exists, skip this step.

### 2. Install dependencies

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

`requirements.txt` pins the exact versions used in development. Keep
`scikit-learn==1.9.1`: the saved `.pkl` models were created with it, and
another version may fail to load them or give different predictions.

## Running the system

### 1. Start the backend

Either of these two commands starts the backend at `http://127.0.0.1:8000`:

```powershell
.\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

```powershell
.\venv\Scripts\python.exe -m backend.main
```

- The first command takes the host and port from `--host` and `--port`.
  The second takes them from `SMART_HOME_HOST` and `SMART_HOME_PORT` (see
  [Configuration](#configuration)).
- Wait for the log line `Backend started: ...`. The model-loading lines
  before it name each model file that was loaded.
- Check it at <http://127.0.0.1:8000/health>.
- Interactive API documentation is at <http://127.0.0.1:8000/docs>.

### 2. Start the dashboard (VS Code Live Server)

1. Install the **Live Server** extension (Ritwick Dey) in VS Code.
2. Open the project folder in VS Code.
3. Right-click `dashboard/frontend/index.html` and choose **Open with Live
   Server**.

The supported dashboard address is:

```
http://127.0.0.1:5500/dashboard/frontend/index.html
```

**The address must start with exactly `http://127.0.0.1:5500`.** The
backend only accepts browser requests from that origin (the default of
`SMART_HOME_CORS_ORIGINS`, see [Configuration](#configuration)). With the
default settings, these will **not** work:

- `http://localhost:5500/...`
- opening `index.html` directly as a file;
- a different port, which Live Server picks automatically if 5500 is busy;
- another device on the network.

Alternative without VS Code, which serves the same origin:

```powershell
.\venv\Scripts\python.exe -m http.server 5500 --bind 127.0.0.1 --directory dashboard\frontend
```

Then open `http://127.0.0.1:5500/index.html`.

On the dashboard, the **Test Occupancy Prediction**, **Test Energy Forecast**
and **Run Anomaly Demo** buttons send fixed demonstration inputs to the
backend.

### Dashboard views

The sidebar switches between two views of the same page. The address
(hash) selects the view, so a view can be bookmarked or opened directly,
and the browser's back and forward buttons switch views:

| View | Address | Contents |
| --- | --- | --- |
| Overview (default) | `index.html` or `index.html#overview` | the three model demonstrations, unchanged |
| Energy Analytics | `index.html#energy` | device selection, energy figures, the Fan/LED comparison and the hourly chart |

Any other hash shows the Overview. On a narrow screen, choosing a view
closes the navigation drawer. Occupancy, Appliances and Anomaly Alerts are
still marked "In development" and only show a notice.

The Energy Analytics view has a device selector, a period (the last 24
hours only), a Refresh button, a status line, four figures (current power,
energy over the last 24 hours, data coverage, data source), a Fan and LED
comparison, an hourly energy chart, switch-off recommendations and
simulated potential savings.

Every part of the view works with the backend; nothing in it switches an
appliance.

- **Devices.** The first time the view is opened, the dashboard requests
  `GET /api/v1/devices` and lists the devices it returns (sorted by ID). If
  there are none, it says so. Being listed only means the device is in the
  database, not that it is connected.
- **Selected device.** The dashboard picks the device chosen last time if
  it is still in the list, otherwise the first one. Only a device you
  choose yourself is remembered, and only its ID is stored (browser
  `localStorage`, key `greenSmartHome.energyAnalytics.deviceId`). No
  response is stored.
- **Energy data.** For the selected device it requests, at the same time,
  `GET /api/v1/energy/summary`, `GET /api/v1/energy/history` (`bucket=1h`)
  and `GET /api/v1/energy/recommendations`, each for the default last 24
  hours, and `GET /api/v1/energy/savings-simulation` for the chosen
  simulation length (`duration_minutes`, 60 by default). A week is not
  offered: it can exceed the backend's 100,000-reading limit. Each response is checked against the backend's response format
  and kept in memory only; one in an unexpected format is not used.
- **Status line.** It shows the source (for example "simulated"), whether
  readings are recent, how old the newest stored reading is, and "Last
  successful update", the time the page received the data. It shows
  distinct messages for: backend not reachable, access denied (403), device
  not found (404), invalid request or too many readings (422), database
  unavailable (503), other HTTP errors, unexpected responses, no devices,
  and a device without readings. If a refresh fails, the earlier result is
  kept and marked as out of date.
- **When requests are sent.** Only while Energy Analytics is shown: when
  it is first opened, when the device changes and when Refresh is pressed
  (Refresh reloads the device list and the data). Nothing is requested on
  the Overview, and nothing polls. Returning to the view doesn't reload,
  unless leaving it interrupted a load. After an error, only Refresh tries
  again.
- **Overlapping requests.** Leaving the view cancels its requests. A new
  device choice cancels the previous one's requests, and an answer that
  arrives late for an earlier choice is ignored. Refresh is disabled while
  a load is running. Choosing another simulation length requests only the
  simulation again; a newer choice cancels a pending one.

**Figures and comparison.** They come only from
`GET /api/v1/energy/summary`, with the backend's own values; nothing is
estimated. The period is the backend's default, a rolling 24 hours ending
when the request is answered, not a calendar day.

- **Current power** is Fan + LED `current_power_w`, shown only when both
  are available. The backend gives an appliance's current power only if
  its latest reading is at most 60 s old; otherwise the total shows a dash
  and the appliance that is available is named with its value.
- **Energy, last 24 hours** is `combined.energy_wh` (or `energy_kwh` from
  1,000 Wh). It covers measured time only: the backend holds each reading
  for at most 60 s and does not fill gaps. If one appliance has no
  measured time, the total is marked as covering the other one only.
- **Data coverage** is `combined.lowest_coverage_percent`, the lower of the
  Fan's and LED's share of the period covered by readings, with the
  longest unmeasured time. A value below 100 % is never rounded up to 100.
- **Data source** is the summary's `source_label`. Simulated readings are
  labelled "Simulated readings, not hardware measurements"; ESP32 readings
  are described as reported by a device, never as connected.
- **Fan and LED comparison.** For each appliance: energy (both in the same
  unit), a bar on a shared scale (the larger energy is the full bar),
  current power, coverage, average power while measured, source, latest
  reading and the number of readings. An appliance without measured time
  shows "Not measured" and a hatched bar, never 0 Wh; a measured 0 Wh shows
  0 and an empty bar. A positive value too small to show is shown as
  "< 0.1", not 0.
- **No data, errors.** Without readings, the figures show a dash with the
  reason. A summary in an unexpected format is not shown. If a refresh
  fails, the earlier figures stay, dimmed, under an "Out of date" note with
  the time they were received. While another device loads, its figures are
  not shown.

**Hourly energy chart.** It comes only from
`GET /api/v1/energy/history?device_id=...&bucket=1h` (the default last 24
hours), with the backend's own values.

- **Bars.** One stacked bar per hour: Fan below, LED above, on one energy
  scale for every hour (Wh, or kWh once an hour reaches 1,000 Wh). A
  positive value too small to see is drawn at least 2 pixels high.
- **Measured zero and missing data.** An hour where an appliance was
  measured but used no energy shows a dark line on the axis. An hour
  without readings is hatched and called "Not measured": the backend
  reports 0 Wh for it, but that is no measurement, not zero use. If only
  one appliance was measured, only it is drawn, and the hour's total says
  so. Nothing is interpolated.
- **Coverage.** Under the bars, a row per appliance shows each hour as fully
  measured, partly measured or not measured.
- **Time.** The backend groups readings into UTC hours. The first and last
  hours are cut to the 24-hour period and drawn narrower, in proportion.
  Labels use the browser's time zone, as elsewhere on the dashboard; the
  caption names the zone and its UTC offset, and the details give each
  hour in local time and in UTC. A label at local midnight shows the date.
- **Details.** Hovering over an hour, or moving between hours with the
  arrow keys (Home and End for the first and last), shows its Fan, LED and
  total energy, coverage and source. The chart has an SVG title and
  description, and each hour a text label.
- **Source.** The caption names the source of the readings; simulated
  telemetry is labelled as not hardware measurements.
- **Errors.** A history response that is incomplete or inconsistent (a
  missing or misaligned hour, a value out of range, a total that is not
  Fan + LED) is not drawn; the chart says why, and the figures above are
  unaffected. If a refresh fails, the earlier chart stays, dimmed, under an
  "Out of date" note with the time it was received. A newly selected
  device never shows the previous device's chart.

**Switch-off recommendations.** They come only from
`GET /api/v1/energy/recommendations`; the rules are the backend's (see
[Switch-off recommendations](#switch-off-recommendations)) and are never
evaluated in the browser. They are suggestions for a person: no appliance
is switched.

- **Telemetry.** A line at the top gives the response's
  `telemetry_status` (recent, out of date, no readings, inconsistent, too
  many readings), when the rules were evaluated, and the age and predicted
  occupancy of the newest reading.
- **Fan and LED.** Each appliance is shown once. A recommendation shows the
  rule (`R1_FAN_UNOCCUPIED` or `R2_LED_UNOCCUPIED`), the current power, how
  long the room has been predicted unoccupied, the lowest unoccupied
  probability with the rule's required value, the evidence coverage, the
  number of supporting readings, the estimated potential saving rate
  (Wh per hour, an estimate from the current power), the backend's
  explanation and its limitations. An appliance without a recommendation
  shows every reason the backend gives (message and code) and its evidence,
  or says that no evidence was evaluated (for example with stale
  telemetry). Missing values are never shown as zero.
- **Errors.** A response in an unexpected format (for example an appliance
  missing or listed twice, or a recommendation on stale telemetry) is not
  shown; the panel says why, and the other sections are unaffected. If a
  refresh fails, the earlier recommendations stay, dimmed, under an "Out of
  date" note.

**Simulated savings.** They come only from
`GET /api/v1/energy/savings-simulation` (see
[Simulated savings](#simulated-savings-hypothetical)). The dashboard sends
only the device and the length, chosen from 15 minutes to 24 hours (60
minutes, the API's default, at first). The backend decides whether a
simulation is possible; recommendations, power values, states and the
calculation never come from the browser. The length is not stored.

- **Result.** The response's `status`, then, when an appliance is switched
  off in the scenario, the potential saving in Wh and kWh, the baseline
  (left ON), the scenario's energy, the percentage reduction and the
  length; per appliance, the assumed power and the same values, or why it
  was not switched off (already OFF, no valid recommendation with the
  reasons, or no current reading).
- **No saving to show.** Without a valid recommendation the backend keeps
  every appliance ON (`baseline_only_no_valid_recommendation`) and its total
  saving is 0 Wh: the panel says so and shows the baseline, not a saving.
  When nothing can be simulated (`not_simulated`) the response has no start
  or end time; the panel says that no scenario was run and gives the
  reasons.
- **Labels.** `savings_type: simulated_potential`, `automatic_control:
  false` and `stored: false` are shown with every result, with their
  meaning, and the response's assumptions are listed under the result. The
  simulation evaluates the recommendations again, so it can differ from
  the recommendations panel if new readings arrived in between; the panel
  gives that time.
- **Errors.** As for the recommendations; a stored power the simulation
  refuses (over 5,000 W) is shown with the backend's own message (HTTP
  422). A result is shown only for the selected device and length: while
  another length loads, or after it fails, the earlier result is not shown
  under the new length.

The status line at the top of the page ("API online") is still the
existing health check, run once when the page loads.

The view states that no appliance is switched automatically and that the
Overview's Energy Forecasting card (a model trained on the UCI whole-house
dataset) is separate from Fan and LED monitoring.

Views are switched by `js/app.js` alone (no framework and no new
dependency). `tests/test_dashboard_navigation.py` checks the markup and
code statically, including that the Overview markup and demonstration
functions are unchanged.

`tests/test_energy_analytics_frontend.py` runs the real dashboard in a
headless Chrome or Edge (from `tests/frontend/`). Only `fetch` is
replaced; it answers with real backend responses produced by TestClient
from a temporary database. It covers device loading, saved selections,
every error case above, Refresh, cancellation and late answers, the
recommendations and the simulation (including malformed responses and the
simulation length), and checks that the Overview demonstrations send the
same requests as before. These
tests are skipped if neither browser is installed; set
`SMART_HOME_TEST_BROWSER` to a browser executable to choose one. The layout
at 1440, 768 and 375 pixels wide is checked by these tests (no sideways
scrolling, no overlapping text) and was checked by hand in a browser.

## Configuration

The backend needs no configuration: every setting has a development
default (`backend/config.py`). To change a setting, set an environment
variable before starting the backend. No `.env` file is read. The only
secrets are the two telemetry keys; they have no default (see
[Telemetry](#telemetry-post-apiv1telemetry)).

| Variable | Default | Allowed values |
|---|---|---|
| `SMART_HOME_APP_NAME` | `Adaptive Learning Green Smart Home API` | Any text (title in `/docs`) |
| `SMART_HOME_ENV` | `development` | `development` or `production` (currently only recorded in the log) |
| `SMART_HOME_HOST` | `127.0.0.1` | Used only by `python -m backend.main` |
| `SMART_HOME_PORT` | `8000` | 1 to 65535. Used only by `python -m backend.main` |
| `SMART_HOME_CORS_ORIGINS` | `http://127.0.0.1:5500` | Comma-separated origins such as `http://127.0.0.1:5500`. No `*`, paths or user names |
| `SMART_HOME_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `SMART_HOME_LOG_DIR` | `logs` | A folder; relative paths are inside the project folder. Created if missing |
| `SMART_HOME_LOG_FILE` | `backend.log` | A file name only, without a folder |
| `SMART_HOME_LOG_TO_FILE` | `true` | `true`/`false`, `1`/`0`, `yes`/`no`, `on`/`off` |
| `SMART_HOME_DB_PATH` | `data/smart_home.db` | A database file path, relative to the project folder or absolute. Not a folder, `:memory:` or a `file:` URI |
| `SMART_HOME_DEVICE_API_KEY` | none | Secret key for ESP32 devices: 16 to 256 printable ASCII characters, no spaces |
| `SMART_HOME_SIMULATOR_API_KEY` | none | Secret key for the software simulator; same rules, and must differ from the device key |

An invalid value stops the backend at startup with a `ConfigError` that
names the variable. An empty value uses the default.

PowerShell examples. A variable set this way applies to the current
PowerShell window only:

```powershell
$env:SMART_HOME_LOG_LEVEL = "DEBUG"
```

```powershell
$env:SMART_HOME_PORT = "8001"; .\venv\Scripts\python.exe -m backend.main
```

```powershell
$env:SMART_HOME_CORS_ORIGINS = "http://127.0.0.1:5500,http://localhost:5500"
```

To go back to the default for a setting:

```powershell
Remove-Item Env:SMART_HOME_LOG_LEVEL
```

If you change the port, the dashboard's `API_BASE_URL` in
`dashboard/frontend/js/app.js` still points to port 8000.

## Logging

- The backend logs to the console and to `logs/backend.log` (by default).
  Each line has a timestamp, level, logger name and message, for example:
  `2026-12-12 12:23:13 | INFO     | backend.main | Backend started: ...`
- The log file rotates at 5 MB. The 3 most recent old files are kept as
  `backend.log.1` to `backend.log.3`; older ones are deleted.
- `logs/` and all log files are excluded from Git by `.gitignore`.
- To turn off the log file and log to the console only:

  ```powershell
  $env:SMART_HOME_LOG_TO_FILE = "false"
  ```

- What is logged: settings at startup, each model file loaded, startup and
  shutdown, rejected requests (400, 401, 403, 409, 422, 503), unexpected
  errors with their full traceback, and one line per stored telemetry
  submission (device, sequence, source, occupancy status, number of
  anomalies; no sensor values). Device keys are never logged.
- Rejected requests are logged with the endpoint, the kind of error and the
  field names only. The submitted values are not logged; the client still
  receives the full validation message.
- The automated tests turn off the log file (`tests/conftest.py`), so a
  test run does not write to `logs/`.
- Limitations: the log file is meant for one backend process (do not run
  several Uvicorn workers with it). Uvicorn's own request lines
  (`"POST /api/... HTTP/1.1" 200`) are printed to the console only, not to
  the log file, and include query strings such as `?appliance=Fan`.

## Database

**Status:** `POST /api/v1/telemetry` writes readings and results. The
only other write is [alert acknowledgement](#alerts), which sets two
columns (`acknowledged`, `acknowledged_at`) of one anomaly event. The
[history endpoints](#history-api), the alert list and the
[energy endpoints](#appliance-energy) only read, through a read-only
connection. Dashboard history is not implemented. The
prediction endpoints work exactly as before and do not read or write the
database.

### Architecture

- SQLite through Python's built-in `sqlite3` module (no extra packages),
  in `backend/database.py`.
- One file, by default `data/smart_home.db` in the project folder
  (setting `SMART_HOME_DB_PATH`). The folder and file are created when the
  backend **starts**, never when a module is imported. The file is
  excluded from Git.
- **Initialization:** at startup the backend creates the tables if they
  are missing and records the schema version in `schema_version`. Starting
  again changes nothing. If initialization fails (for example the file is
  not a database, or was created by a newer version of the backend), the
  error is logged as CRITICAL and the backend does not start.
- **Connections:** every unit of work opens its own connection and closes
  it afterwards; no connection is shared between requests or threads, and
  none stays open after shutdown. Each connection enforces foreign keys,
  waits up to 5 seconds for a locked database, and returns rows that can be
  read by column name.
- **Transactions:** `database.transaction(conn)` runs a block as one
  transaction: everything is committed together, or, if any statement
  fails, everything is rolled back.
- **WAL mode:** readers and the writer do not block each other. While the
  backend runs you will also see `smart_home.db-wal` and
  `smart_home.db-shm`; they are part of the database. WAL needs a local
  disk (not a network folder) and is intended for this single backend
  process.
- All values are passed as SQL parameters, never pasted into SQL text.

### Tables

All tables are SQLite `STRICT` tables (wrong data types are rejected).
Timestamps are UTC text in the form `2026-12-12T10:15:00.000Z`; other
formats and impossible dates are rejected.

| Table | Purpose | Main rules |
|---|---|---|
| `devices` | Registered ESP32 devices and the simulator | Unique `device_id`; type `esp32` or `simulator`; status `unknown` (default), `online`, `offline` |
| `sensor_readings` | Temperature, humidity, light, CO2 from a device | Source `esp32`, `simulated` or `dataset`; `(device_id, sequence)` unique; sequence ≥ 0; no infinite values; humidity 0–100; light and CO2 ≥ 0 |
| `occupancy_predictions` | Occupancy model result for a sensor reading | Probability and threshold 0–1; status must match (`Occupied` when probability ≥ threshold) |
| `appliance_readings` | Fan and LED state and power | Appliance `Fan` or `LED`; state 0 or 1; power ≥ 0 and finite. Zero power is **not** treated as OFF |
| `anomaly_events` | Detected anomalies | Linked to the one appliance reading that triggered it; score ≥ threshold; `acknowledged` 0/1, with `acknowledged_at` set only when acknowledged |
| `energy_readings` | Measured energy per time interval | Energy ≥ 0; end after start; one row per device, appliance (or whole device, when `appliance_name` is empty) and interval start; `is_partial` marks intervals with missing samples (missing samples are never counted as zero) |
| `energy_forecasts` | Energy model results | Energy ≥ 0; horizon > 0. The current model is whole-house (UCI data), so these are whole-house forecasts, not Fan/LED forecasts |
| `system_events` | System events (device online/offline, rejected data, ...) | Severity `info`, `warning`, `error` or `critical` |
| `schema_version` | Applied schema versions | Used to avoid re-creating tables and for future upgrades |

**Deletion policy:** every foreign key uses `ON DELETE RESTRICT`. A device,
reading or appliance reading that other records refer to cannot be deleted
or renamed, so history is never removed by accident.

### Inspecting the database

Open it read-only, so nothing can be changed by mistake (run from the
project folder after the backend has been started once):

```powershell
.\venv\Scripts\python.exe -c "import sqlite3; c = sqlite3.connect('file:data/smart_home.db?mode=ro', uri=True); print([r[0] for r in c.execute('SELECT name FROM sqlite_schema ORDER BY name')]); print(c.execute('SELECT * FROM schema_version').fetchall())"
```

A graphical tool such as DB Browser for SQLite also works; open the file
in read-only mode while the backend is running.

### Resetting the development database

This permanently deletes everything stored in it. Stop the backend first,
then:

```powershell
Remove-Item data\smart_home.db, data\smart_home.db-wal, data\smart_home.db-shm -ErrorAction SilentlyContinue
```

The next start creates a new, empty database. The automated tests never use
this file: they use temporary databases that are deleted afterwards.

### Current limitations

- Only telemetry writes data, apart from alert acknowledgement (two
  columns of `anomaly_events`). Nothing is ever deleted.
  `energy_readings`, `energy_forecasts` and `system_events` stay empty.
- SQLite stores the number NaN as "missing" (NULL). Required columns
  reject it, but in optional sensor columns the application must reject
  NaN before saving (the existing validators already do).
- Designed for one backend process on one machine. Several processes or
  a network drive are not supported.
- Schema upgrades are applied by version number at startup. There is no
  automatic downgrade; a database from a newer version is refused.

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | API name and version |
| GET | `/health` | Model loading status, anomaly appliances, energy horizon |
| POST | `/api/occupancy/predict` | Occupancy prediction. Body: `temperature`, `humidity`, `light`, `co2`, `humidity_ratio` |
| POST | `/api/energy/predict` | Energy forecast for the next 10 minutes. Body: `energy_current`, `energy_lag_1`, `energy_lag_2`, `energy_lag_3`, `energy_lag_6`, `energy_rolling_mean_3`, `energy_rolling_mean_6`, `time_sin`, `time_cos`, `next_day_of_week`, `next_is_weekend` |
| POST | `/api/anomaly/predict` | Live anomaly check. Body: `appliance` (`"Fan"` or `"LED"`), `power_w`, `state` (0/1). Updates the live per-appliance history |
| POST | `/api/anomaly/demo/predict` | Same scoring with an empty history. Never reads or changes the live history. Used by the dashboard |
| POST | `/api/anomaly/reset?appliance=Fan` | Clears live history for one appliance, or all if `appliance` is omitted. Does not clear telemetry device histories |
| POST | `/api/v1/telemetry` | Authenticated device telemetry; see [Telemetry](#telemetry-post-apiv1telemetry). Its responses differ from the endpoints above |
| GET | `/api/v1/devices` | Registered devices; see [History API](#history-api). **This computer only** |
| GET | `/api/v1/history/environment` | Stored temperature, humidity, light and CO2. **This computer only** |
| GET | `/api/v1/history/occupancy` | Stored occupancy results. **This computer only** |
| GET | `/api/v1/history/appliances` | Stored Fan and LED state and power. **This computer only** |
| GET | `/api/v1/history/anomalies` | Stored anomaly events. **This computer only** |
| GET | `/api/v1/alerts` | Stored anomaly alerts with their acknowledgement status; see [Alerts](#alerts). **This computer only** |
| POST | `/api/v1/alerts/{event_id}/acknowledge` | Marks one alert as reviewed. **This computer only** |
| GET | `/api/v1/energy/summary` | Fan, LED and combined energy for a period, with coverage and current power; see [Appliance energy](#appliance-energy). **This computer only** |
| GET | `/api/v1/energy/history` | Fan and LED energy in 15-minute, hourly or daily buckets. **This computer only** |
| GET | `/api/v1/energy/recommendations` | Rule-based suggestions to switch the Fan or LED off; see [Switch-off recommendations](#switch-off-recommendations). Never switches anything. **This computer only** |
| GET | `/api/v1/energy/savings-simulation` | Hypothetical savings if the current recommendations were followed; see [Simulated savings](#simulated-savings-hypothetical). Nothing is switched or stored. **This computer only** |

Status codes:

- **200:** success. The response is `{"success": true, "prediction": {...}}`.
- **422:** an invalid single field (missing, not a number, NaN or infinity,
  out of range).
- **400:** valid fields that are inconsistent with each other, or rejected by
  the service.
- **500:** an unexpected server error. The prediction endpoints return a
  fixed JSON message such as `{"detail": "Occupancy prediction failed."}`;
  any other unexpected error returns the plain text `Internal Server Error`.
  Details are written to the server log only.

Example (the dashboard's occupancy demo input):

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/occupancy/predict -ContentType 'application/json' -Body '{"temperature":21.76,"humidity":31.1333333333333,"light":437.333333333333,"co2":1029.66666666667,"humidity_ratio":0.00502101089021385}'
```

## Telemetry: `POST /api/v1/telemetry`

### Three different things

| | What it is | Status |
|---|---|---|
| Dataset demonstrations | The dashboard sends fixed inputs from the datasets to the prediction endpoints. Nothing is stored | Working |
| Authenticated telemetry | A client with a key sends one reading to `/api/v1/telemetry`; it is scored and stored | Working; used by the software simulator and the automated tests |
| Software simulator | `simulator/` sends **synthetic** readings with the simulator key; stored with source `simulated` | Working (see [Software telemetry simulator](#software-telemetry-simulator)) |
| ESP32 hardware integration | Firmware that reads real sensors and sends telemetry | **Not started**: no hardware, firmware, sensors or real appliance measurements |

### Authentication setup

Each request needs the header `X-Device-Key`. The backend accepts two
keys, set as environment variables before it starts. **The key that
matches decides the source of the reading; the client cannot choose it.**

| Key | Source stored | Device type on registration |
|---|---|---|
| `SMART_HOME_DEVICE_API_KEY` | `esp32` | `esp32` |
| `SMART_HOME_SIMULATOR_API_KEY` | `simulated` | `simulator` |

- If neither key is set, the endpoint refuses every request with HTTP 503
  (it fails closed; authentication is never switched off).
- Keys are compared in constant time and are never logged, returned or
  shown in the settings' `repr()`.
- The source `dataset` cannot be submitted through this endpoint.
- One shared key per kind of client (suitable for this single-device
  prototype); there are no per-device keys or user accounts.

Create a random key and start the backend (PowerShell, current window
only). Keep the key out of Git and out of screenshots:

```powershell
$env:SMART_HOME_DEVICE_API_KEY = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
```

```powershell
$env:SMART_HOME_SIMULATOR_API_KEY = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
```

```powershell
.\venv\Scripts\python.exe -m backend.main
```

### Request

```json
{
  "device_id": "esp32-room-01",
  "sequence": 42,
  "timestamp": "2026-12-12T10:15:00+05:00",
  "environment": {"temperature": 21.76, "humidity": 31.13, "light": 437.3, "co2": 1029.7},
  "appliances": {
    "Fan": {"state": 1, "power_w": 85.0},
    "LED": {"state": 1, "power_w": 15.0}
  }
}
```

| Field | Rules |
|---|---|
| `device_id` | 1 to 64 characters: letters, digits, `-`, `_`, `.`; starts with a letter or digit |
| `sequence` | Integer ≥ 0. Must be **greater** than the device's last accepted sequence (see [Sequence numbers](#sequence-numbers)) |
| `timestamp` | Optional. ISO-8601 text **with a time zone** (`Z` or `+05:00`); stored in UTC. Not before 2020 and not more than 5 minutes in the future |
| `environment` | All four required: temperature −40 to 80 °C, humidity 0 to 100 %, light 0 to 65,535 lux, CO2 0 to 10,000 ppm (the occupancy service's ranges) |
| `appliances` | Both `Fan` and `LED` required. `state` 0 or 1; `power_w` 0 to 250 W (Fan) or 0 to 100 W (LED) (the anomaly service's limits) |

Numbers must be JSON numbers (not text, `true`/`false`, NaN or infinity).
Any other field, including `source`, `device_type` and `humidity_ratio`,
is rejected.

Example request (the dashboard's demo readings; set
`$env:SMART_HOME_DEVICE_API_KEY` first, as above):

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/telemetry -Headers @{ 'X-Device-Key' = $env:SMART_HOME_DEVICE_API_KEY } -ContentType 'application/json' -Body '{"device_id":"esp32-room-01","sequence":1,"timestamp":"2026-12-12T10:15:00+05:00","environment":{"temperature":21.76,"humidity":31.1333333333333,"light":437.333333333333,"co2":1029.66666666667},"appliances":{"Fan":{"state":1,"power_w":85.0},"LED":{"state":1,"power_w":15.0}}}'
```

### Response (HTTP 200)

```json
{
  "success": true,
  "device_id": "esp32-room-01",
  "sequence": 1,
  "source": "esp32",
  "received_at": "2026-12-12T07:53:17.697Z",
  "device_timestamp": "2026-12-12T05:15:00.000Z",
  "occupancy": {"status": "Occupied", "occupancy_probability": 0.9833333333333333,
                "threshold": 0.6, "confidence_percentage": 98.33,
                "humidity_ratio": 0.005019769407221714,
                "model_name": "occupancy_random_forest.pkl"},
  "appliances": {
    "Fan": {"appliance": "Fan", "state": 1, "power_w": 85.0,
            "anomaly_score": 0.19430900059564493, "threshold": 0.14393453458655026,
            "status": "Anomaly", "is_anomaly": true, "anomaly_event_id": 1},
    "LED": {"appliance": "LED", "state": 1, "power_w": 15.0,
            "anomaly_score": 0.13115959374338348, "threshold": 0.14318602448690732,
            "status": "Normal", "is_anomaly": false, "anomaly_event_id": null}
  },
  "records_persisted": {"devices_registered": 1, "sensor_readings": 1,
                        "occupancy_predictions": 1, "appliance_readings": 2,
                        "anomaly_events": 1, "total": 6}
}
```

| Status | Meaning |
|---|---|
| 200 | Processed and stored |
| 401 | Missing or wrong `X-Device-Key` (checked before the body) |
| 403 | The `device_id` is already registered with the other device type (an ESP32 ID used with the simulator key, or the reverse) |
| 409 | The sequence is not greater than the device's last accepted sequence: equal (`already been processed`) or lower (`must be greater than the last accepted sequence`) |
| 422 | Invalid body: missing field, wrong type, out of range, NaN or infinity, unknown field, invalid timestamp |
| 503 | No telemetry key is configured on the server |
| 500 | Unexpected error: `{"detail": "Telemetry processing failed."}`; nothing is stored |

### Processing flow

1. **Authentication:** `X-Device-Key` decides the source (`esp32` or
   `simulated`).
2. **Validation** of the whole body (HTTP 422 before anything else runs).
3. **Checks** (read-only): the device isn't registered with the other
   type, and the sequence is greater than the device's last accepted
   sequence. Otherwise the request gets 409 here, **before any model
   runs**.
4. **AI modules** (the existing services, unchanged):
   - Occupancy: the server calculates `HumidityRatio` from temperature and
     humidity, with the same Buck formula the occupancy service uses for
     its consistency check, at standard pressure (101,325 Pa). A client
     value is never accepted. The Random Forest runs with the same feature
     order and threshold 0.60. Against the UCI training file, the
     calculated ratio is within 0.03 % of the dataset value.
   - Anomaly: Fan and LED are scored by the existing Isolation Forest
     models and thresholds, using **this device's own history** (see
     below). The demo method is not used.
   - Energy: the energy model is **not** used. It forecasts whole-house UCI
     energy and says nothing about Fan or LED energy.
5. **Storage, in one transaction:** register the device or update its
   `last_seen_at`, then store the sensor reading, the occupancy prediction,
   the Fan and LED readings, and one `anomaly_events` row for each
   appliance with status Anomaly. Normal readings create no event.
6. **Only after the transaction succeeds** is the device's anomaly history
   updated.

If anything fails, the whole submission is rolled back: no device,
reading, prediction or event is kept, `last_seen_at` is unchanged, and the
anomaly history is unchanged. The same sequence can then be sent again.

### Device registration

- An unknown `device_id` sent with a valid key is registered automatically,
  with the type that belongs to the key (`esp32` or `simulator`) and a name
  such as `ESP32 device esp32-room-01`.
- A known device is never registered twice. Its name, type and creation
  time are kept; only `last_seen_at` is updated, after each successful
  submission. A duplicate or failed submission does not update it.
- `status` stays `unknown`: there is no online/offline detection yet.

### Sequence numbers

**Policy:** for each device, a submission is accepted only if its
`sequence` is **strictly greater** than the highest sequence already
stored for that device.

| Example | Result |
|---|---|
| 10, then 11 | Both accepted |
| 11, then 12 | Both accepted |
| 10, then 15 | Both accepted (gaps are allowed, for example after lost messages) |
| 11, then 10 | 10 rejected: 409, `must be greater than the last accepted sequence` |
| 11, then 11 | Second rejected: 409, `already been processed` |
| 10, 15, then 12 | 12 rejected: a skipped number cannot be filled in later |

- **Only stored telemetry counts.** The last accepted sequence is read from
  the database. A submission that fails (HTTP 500) stores nothing, so it
  doesn't move the counter, and the same sequence can be sent again.
- **A rejected submission changes nothing:** it runs no model, stores no
  record, doesn't update `last_seen_at` and doesn't change the anomaly
  history.
- **Each device has its own counter.** The same number from different
  devices is fine.
- **Concurrency:** submissions from one device are processed one at a
  time, and the check is repeated inside the database write transaction,
  so simultaneous requests can't get around it. When several arrive
  together, whichever is processed first wins; a lower one that was
  waiting is then rejected.
- The database's unique `(device_id, sequence)` index still rejects any
  duplicate as a last line of defence.
- **Late messages are lost.** A message that arrives after a newer one
  (for example a retry delayed by the network) is rejected, not stored.
  This keeps each device's anomaly history in the order the device sent
  its readings.

**ESP32 firmware requirement:** the firmware must keep its sequence
counter across reboots and power loss (for example in ESP32 non-volatile
storage, NVS), and increase it for every new reading. A device that
restarts its counter at 0 is rejected with 409 for every reading until it
passes its old highest number. A retry of a reading that failed must reuse
its sequence number; a retry of a reading that got 200 is not needed. To
start again from 0, the device needs a new `device_id`.

### Anomaly history per device

- Each device has its own Fan and LED history (last power, last state and
  the last 5 ON readings), so devices never affect each other.
- It is separate from the shared history used by `/api/anomaly/predict`;
  neither changes the other. `/api/anomaly/reset` does not clear it, and
  the demo endpoint never touches it.
- It is held in memory: after a backend restart, each device's next
  reading is scored as its first.

### Current limitations

- No ESP32 firmware exists; the endpoint is used only by the software
  simulator, the automated tests and manual requests.
- Use HTTPS (or a trusted local network) when a real device sends the key:
  the backend itself serves plain HTTP.
- One key per kind of client, no key rotation, no per-device keys and no
  rate limiting.
- Every detected anomaly is stored with severity `warning`; there is no
  severity model.
- The device's own timestamp is stored as sent (converted to UTC); the
  backend cannot verify that the device clock is right.
- History is not read back after a restart (see above).

## Software telemetry simulator

**What it is:** a Python program that behaves like a single-room device
and sends readings to `POST /api/v1/telemetry`, for development and
evaluation while the ESP32 hardware is not available.

**What it is not:**

- Its readings are **synthetic**: chosen values, not measurements. No ESP32
  firmware is implemented, no physical sensor is connected and no real
  appliance is measured.
- Anomaly results come from the existing models, which were trained on
  **synthetic** appliance data. Detection of real faults is not verified.
- Every console line says `[SIMULATED]`, and the backend stores the
  readings with source `simulated` (decided by the simulator key, not by
  the simulator).

### Architecture

```
simulator/scenarios.py  fixed scenario steps (optional seeded noise)
        |
simulator/device.py     payload with device_id, sequence, UTC timestamp
        |
simulator/client.py     POST /api/v1/telemetry, X-Device-Key, retries
        |
backend (unchanged)     validation, models, transaction -> SQLite
        |
simulator/verify.py     read-only check of what was stored
```

- The simulator never imports the backend and never writes to the
  database: everything goes through the authenticated API. It opens the
  database only **read-only**, to find the last stored sequence number
  and for `simulator.verify`.
- HTTP client: `httpx`, already a project dependency (no new package).
- The request body has only the API's fields. It never sends `source`,
  `device_type` or `humidity_ratio`.

### Scenarios

Room values are the medians of the UCI occupancy training data (occupied
21.8 °C, 26.4 %, 454 lux, 944 ppm; unoccupied 20.2 °C, 26.2 %, 0 lux,
446 ppm). The room has no daylight, so light follows the LED (455 lux ON,
0 lux OFF). Appliance values are those of the synthetic generator the
anomaly models were trained on
(`appliance_anomaly_detection/src/01_generate_development_data.py`): Fan
45 W normal, 100 W "high", 0 W "shutdown"; LED 12 W normal, 35 W "high".
An appliance that is OFF reports 0 W.

"Measured result" is what the current models returned for the fixed
values on a **new** device. The simulator always prints the API's actual
answer, which can differ (for example after other readings from the same
device).

| | Scenario | Purpose and values | Measured result |
|---|---|---|---|
| A | `occupied` (6 steps) | Normal occupied room: 21.8–21.9 °C, 27 %, 455 lux, 950–980 ppm; Fan ON ~45 W, LED ON ~12 W | Occupied (0.857–0.967); Fan and LED Normal |
| B | `unoccupied` (6) | Empty room: 20.2 °C, 26 %, 0 lux, 446 ppm; Fan and LED OFF, 0 W | Unoccupied (0.000); Normal on a device that was already OFF. **After ON readings** (e.g. after A) the OFF readings are flagged as Anomaly: a known false alarm |
| C | `fan-high` (7) | Fan ON 45 W, then **100 and 101 W** (steps 4–5), then 45 W; LED normal | Fan Anomaly at steps 4–5, and at step 6 (first normal reading after the fault); LED Normal |
| D | `led-high` (7) | LED ON 12 W, then **35 and 35.5 W** (steps 4–5), then 12 W; Fan normal | LED Anomaly at steps 4–6; Fan Normal |
| E | `shutdown` (7) | Fan commanded ON but **0 W** at steps 4–5; LED normal | Fan Anomaly at steps 4–6; LED Normal |
| F | `transition` (10) | LED off, fan off, room empties (temperature ≤ 0.2 °C, humidity ≤ 0.2 %, CO2 ≤ 100 ppm change per step), then both back on | Occupied while lit, Unoccupied while dark. Every normal OFF reading after ON is flagged (LED steps 3–6, Fan steps 4–7): **false alarms**; switching back ON is Normal |

`python -m simulator.main --list` prints each scenario's purpose, values,
expected behaviour and limitations.

**What the scenarios show about the models:** the injected faults (C, D,
E) are detected, but so is ordinary switching OFF (B after ON, F), and the
first normal reading after a fault. This matches the false-alarm rate
reported under [Important limitations](#important-limitations) and is a
property of the current models, which this project has not changed.

### Set-up and launch (PowerShell)

The backend and the simulator need the **same** simulator key. Both read
`SMART_HOME_SIMULATOR_API_KEY`. Generate one (in each PowerShell window,
or copy the value from the first window to the second):

```powershell
$env:SMART_HOME_SIMULATOR_API_KEY = [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
```

Window 1, the backend (from the project folder):

```powershell
.\venv\Scripts\python.exe -m backend.main
```

Window 2, the simulator, with the same key set:

```powershell
.\venv\Scripts\python.exe -m simulator.main --scenario A
```

Other modes:

```powershell
.\venv\Scripts\python.exe -m simulator.main --scenario C --once
```

```powershell
.\venv\Scripts\python.exe -m simulator.main --scenario all
```

```powershell
.\venv\Scripts\python.exe -m simulator.main --scenario F --continuous --interval 5
```

| Option | Meaning |
|---|---|
| `--scenario X` | `A`–`F`, a name (`occupied`, `unoccupied`, `fan-high`, `led-high`, `shutdown`, `transition`) or `all`. Default `A` |
| `--once` | Single reading: the scenario's first step |
| `--count N` | N readings per scenario (the steps repeat) |
| `--continuous` | Repeat until **Ctrl+C**, which stops cleanly and prints a summary |
| `--interval S` | Seconds between readings |
| `--device-id ID` | Device to simulate |
| `--vary` / `--seed N` | Add small noise from a seeded generator (same seed, same readings) |
| `--start-sequence N` | First sequence number (see below) |
| `--list` | Describe the scenarios (needs no key) |

Settings (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `SMART_HOME_SIMULATOR_API_KEY` | none (required) | Simulator key; must equal the backend's |
| `SMART_HOME_SIMULATOR_DEVICE_ID` | `sim-room-01` | Device ID (same rules as the API) |
| `SMART_HOME_API_URL` | `http://127.0.0.1:8000` | Backend address |
| `SMART_HOME_SIMULATOR_INTERVAL` | `2` | Seconds between readings (0 to 3600) |
| `SMART_HOME_SIMULATOR_SEED` | `42` | Seed for `--vary` |
| `SMART_HOME_DB_PATH` | `data/smart_home.db` | The backend's database, read only to find the last sequence |

Exit codes: 0 every reading stored; 1 stopped on a rejected or unconfirmed
reading; 2 configuration error; 130 stopped with Ctrl+C.

### Authentication

- The simulator sends the key in `X-Device-Key` and never prints it (the
  banner shows `key: set (hidden)`).
- The backend decides the source from the key: the simulator key gives
  source `simulated` and device type `simulator`. A device ID already
  registered as an ESP32 is refused (HTTP 403).
- A wrong key gives HTTP 401: the simulator stops at once and does not
  retry.

### Sequence numbers, retries and errors

- **Start:** the simulator opens the database **read-only** and continues
  at the device's highest stored sequence + 1. If the database file does
  not exist yet, or the device has no readings, it starts at 0.
  `--start-sequence N` overrides this; the server still checks it.
- The counter moves on **only** when the API confirms the reading was
  stored. A rejected or unconfirmed reading does not use up a number.
- **Retries** (at most 3 attempts, 1 second apart) happen only after a
  timeout (connect 3 s, response 10 s), a connection error or HTTP 500,
  and always resend **exactly the same payload**: same sequence, same
  timestamp, same readings.
- A duplicate answer (409 "already been processed") **after** a timeout or
  500 means an earlier attempt was stored and only its answer was lost: the
  reading is counted as stored (without predictions) and is not resent.
- A 409 on the first attempt (duplicate or lower sequence), 401, 403, 422
  or 503 stops the run. The simulator never searches for another sequence
  number that the server would accept.
- If a run stops without confirmation, the next run reads the last stored
  sequence from the database and continues from there.
- The simulator must run on the same computer as the backend to read the
  database; otherwise use `--start-sequence`.

### Example console output

From a real run of scenario C against the backend (abridged: steps 1–2 and
6–7 removed):

```
SOFTWARE SIMULATOR - synthetic readings, not hardware data. No ESP32 or physical sensor is involved.
Device sim-room-01 | API http://127.0.0.1:8000 | key: set (hidden) | interval 0 s | fixed values
Start sequence: no stored readings for this device: starting at 0

[SIMULATED] sim-room-01  seq 2  scenario C: Fan abnormal power  (step 3/7)
  Submitted : T 21.80 degC | RH 27.00 % | Light 455.0 lux | CO2 950.0 ppm | Fan ON  45.40 W | LED ON  11.90 W
  HTTP 200  : ACCEPTED, stored (4 records: 1 sensor reading, 1 occupancy prediction, 2 appliance readings, 0 anomaly event(s)); source=simulated
  Predicted : Occupancy Occupied (probability 0.857, threshold 0.60) | Fan Normal (score -0.140 < threshold 0.144) | LED Normal (score -0.147 < threshold 0.143)

[SIMULATED] sim-room-01  seq 3  scenario C: Fan abnormal power  (step 4/7)
  Scenario  : Fan fault injected: about 100 W while ON
  Submitted : T 21.80 degC | RH 27.00 % | Light 455.0 lux | CO2 950.0 ppm | Fan ON  100.00 W | LED ON  12.20 W
  HTTP 200  : ACCEPTED, stored (5 records: 1 sensor reading, 1 occupancy prediction, 2 appliance readings, 1 anomaly event(s)); source=simulated
  Predicted : Occupancy Occupied (probability 0.857, threshold 0.60) | Fan ANOMALY (score +0.176 >= threshold 0.144, event #1) | LED Normal (score -0.146 < threshold 0.143)
...
------------------------------------------------------------------------
Submitted 7 | stored 7 (+0 confirmed only by duplicate) | rejected 0 | not confirmed 0
Model results for stored readings: occupancy Occupied 7; 3 anomaly event(s) stored
Next sequence for sim-room-01: 7
All readings were synthetic (software simulator).
```

`Submitted` is what was sent; `HTTP 200 : ACCEPTED` means the API stored
it; `Predicted` is the models' answer from the API response. A rejected
reading shows `HTTP 4xx : REJECTED` and "Not stored".

### Checking the database (read-only)

```powershell
.\venv\Scripts\python.exe -m simulator.verify --last 10
```

It prints the device record, the number of stored records per table,
the sources and the last readings with their occupancy result and
anomaly events, without changing the database. The same checks as SQL
(for DB Browser for SQLite in read-only mode):

```sql
SELECT * FROM devices WHERE device_id = 'sim-room-01';

SELECT source, COUNT(*), MAX(sequence) FROM sensor_readings
WHERE device_id = 'sim-room-01' GROUP BY source;

SELECT r.sequence, r.temperature, r.humidity, r.light, r.co2,
       p.predicted_status, p.occupancy_probability
FROM sensor_readings r
JOIN occupancy_predictions p ON p.sensor_reading_id = r.id
WHERE r.device_id = 'sim-room-01' ORDER BY r.sequence DESC LIMIT 10;

SELECT r.sequence, a.appliance_name, a.state, a.power_w,
       e.anomaly_score, e.threshold
FROM anomaly_events e
JOIN appliance_readings a ON a.id = e.appliance_reading_id
JOIN sensor_readings r ON r.id = a.sensor_reading_id
WHERE r.device_id = 'sim-room-01' ORDER BY r.sequence;
```

### Limitations

- Synthetic readings only. No ESP32 firmware, physical sensors or real
  appliance measurements exist.
- One room, one device per run, Fan and LED only; no daylight model.
- The scenario values are fixed (with optional small noise); they don't
  model real physics or real appliance behaviour.
- The anomaly models flag normal switching OFF and the first reading after
  a fault (see Scenarios). The simulator reports this; it does not hide
  it.
- Anomaly history is per device and in memory in the backend: results
  depend on the device's earlier readings and reset when the backend
  restarts.
- Reading the last sequence needs access to the backend's database file.
- The dashboard does not show stored data yet; the
  [History API](#history-api) returns it.

## History API

Read-only endpoints that return what telemetry has stored, for the
dashboard and for checking results. They never write to the database and
never change the anomaly histories.

| Path | Returns (one item per) |
|---|---|
| `GET /api/v1/devices` | registered device |
| `GET /api/v1/history/environment` | sensor reading: temperature, humidity, light, CO2 |
| `GET /api/v1/history/occupancy` | sensor reading: stored occupancy result |
| `GET /api/v1/history/appliances` | appliance reading (Fan and LED: two per sensor reading) |
| `GET /api/v1/history/anomalies` | stored anomaly event |

**What the data is:** today every stored reading comes from the software
simulator (`"source": "simulated"`): **synthetic values, not hardware
measurements**. An ESP32 would be stored as `"source": "esp32"`. Anomaly
events come from models trained on synthetic data and include **known
false alarms**: normal switching OFF after ON, and the first normal reading
after a fault (see [Scenarios](#scenarios)). They are model output, not
confirmed faults.

**No energy history:** the energy tables are empty and there is no energy
history endpoint. (The energy model forecasts whole-house UCI energy, not
Fan/LED energy.)

### Access: this computer only (temporary)

The five history endpoints answer **only clients on the same computer**:
`127.0.0.1` or `::1`. Any other address, for example a phone or laptop on
the home network, receives HTTP 403
`{"detail": "History endpoints are available only from this computer (127.0.0.1 or ::1)."}`
and no data. This check runs before the query parameters are checked.

- The address checked is the network connection's own address, as reported
  by the server. Query parameters and headers such as `X-Forwarded-For`
  are not used, so a remote client cannot claim to be local.
- Uvicorn itself (not this backend) replaces the client address with the
  `X-Forwarded-For` value when the connection comes from 127.0.0.1. This
  can only turn a local request into a refused one; a remote client cannot
  use it. Do not put a reverse proxy on the same computer in front of the
  backend: its requests would all appear local.
- The history endpoints have **no other authentication**. Occupancy
  history shows when someone is at home, so it is personal information.
  Remote access to history needs proper authentication, which is a
  separate, future task.
- All other endpoints are unchanged: telemetry still accepts any address
  with a valid key, and the prediction endpoints are open as before.

### Query parameters

| Parameter | Endpoints | Default | Rules |
|---|---|---|---|
| `device_id` | the four history endpoints (**required**) | none | Same rule as telemetry: letters, digits, `-`, `_`, `.`; starts with a letter or digit; up to 64 characters |
| `start_time` | history | no lower limit | Server receive time, **inclusive** (`>=`) |
| `end_time` | history | the time of the request | **Exclusive** (`<`). The applied value is returned in `filters.end_time` |
| `limit` | all five | 100 | 1 to 1000 |
| `offset` | all five | 0 | 0 to 1,000,000 |
| `appliance_name` | appliances, anomalies | both | `Fan` or `LED` (exact case) |

- **Timestamps:** `YYYY-MM-DDTHH:MM:SS`, optionally with 1 to 3 decimals,
  then `Z` or an offset such as `+05:00`, for example
  `2026-12-12T10:00:00Z` or `2026-12-12T15:00:00.250+05:00`. A time zone
  is required. Times are converted to UTC and must lie between
  2020-01-01T00:00:00Z and 2100-01-01T00:00:00Z. `start_time` must be
  earlier than `end_time` (also than the default end, the current time).
  In a URL a `+` must be written `%2B` (a plain `+` means a space).
- Not accepted (HTTP 422, never corrected silently): a time without a time
  zone, a date only, a Unix number, more than 3 decimals, impossible dates;
  a limit or offset outside the range or not written with digits only
  (`1.0`, `+5`, `" 5"`); unknown parameters (for example `appliance=Fan`);
  a parameter given twice.
- Filtering uses the **server receive time** (`received_at`), never the
  device's own clock (`device_timestamp`, which may be missing).

### Responses

History endpoints:

```json
{
  "success": true,
  "device_id": "sim-room-01",
  "filters": {"start_time": null, "end_time": "2026-12-12T10:20:00.000Z"},
  "pagination": {"limit": 2, "offset": 0, "returned": 2, "total": 43, "has_more": true},
  "items": [
    {"reading_id": 43, "sequence": 42, "received_at": "2026-12-12T10:15:02.418Z",
     "device_timestamp": "2026-12-12T10:15:02.400Z", "source": "simulated",
     "temperature": 21.8, "humidity": 27.0, "light": 455.0, "co2": 950.0}
  ]
}
```

The appliances and anomalies endpoints also return
`filters.appliance_name` (`"Fan"`, `"LED"` or `null`). Items:

| Endpoint | Item fields |
|---|---|
| environment | `reading_id`, `sequence`, `received_at`, `device_timestamp`, `source`, `temperature`, `humidity`, `light`, `co2` |
| occupancy | `reading_id`, `sequence`, `received_at`, `source`, `status` (`Occupied`/`Unoccupied`), `probability`, `threshold` |
| appliances | `appliance_reading_id`, `reading_id`, `sequence`, `received_at`, `source`, `appliance_name`, `state` (`ON`/`OFF`), `power_w` |
| anomalies | `event_id`, `appliance_reading_id`, `reading_id`, `sequence`, `received_at`, `source`, `appliance_name`, `state`, `power_w`, `anomaly_score`, `threshold`, `severity` |

`GET /api/v1/devices` returns `success`, `pagination` and `items` with
`device_id`, `device_type` (`esp32` or `simulator`), `name`, `created_at`,
`last_seen_at`.

- Times are UTC text such as `2026-12-12T10:15:02.418Z`.
- The appliances endpoint has **no anomaly field**: only anomalies are
  stored, so a reading without an event means "no anomaly event stored",
  not "checked and confirmed normal". Combine it with the anomalies
  endpoint (same `appliance_reading_id`).
- Every anomaly is stored with `severity` `"warning"`: there is no
  severity model.
- Not returned: device keys (not stored at all), model file names, the
  stored event description, the device `status` column (never updated).

**Order:** newest first, and always the same for the same data. Readings:
`received_at`, then `reading_id`, both descending. Appliances and
anomalies: `received_at` and `reading_id` descending, then
`appliance_name` (`Fan` before `LED`). Devices: `device_id` ascending.

**Pagination:** `total` is the number of matching items, counted in the
same database snapshot as the page. `has_more` is true when
`offset + returned < total`. To read several pages without new readings
shifting them, send the first response's `filters.end_time` as `end_time`
with every following page.

**Status codes:** 200 (also for no results: `"items": []`), 403 (not this
computer), 404 `{"detail": "Device not found."}` (a valid but unregistered
device ID), 422 (invalid parameters; same format as the other endpoints),
503 `{"detail": "Database unavailable."}` (database file missing,
not initialized, or locked), 500 `{"detail": "History query failed."}`.

### Examples (PowerShell, on the computer running the backend)

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/devices
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/history/environment?device_id=sim-room-01&limit=10"
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/history/appliances?device_id=sim-room-01&appliance_name=Fan&start_time=2026-12-12T10:00:00Z&end_time=2026-12-12T11:00:00Z"
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/history/anomalies?device_id=sim-room-01&start_time=2026-12-12T15:00:00%2B05:00"
```

### How it reads the database

- Each request opens its own **read-only** connection
  (`connect_readonly()` in `backend/database.py`): SQLite URI `mode=ro`,
  plus `PRAGMA query_only = ON`. Any write through it fails. A missing
  database file is never created; the request returns 503.
- The count and the page are read in one read transaction. With WAL, a
  read neither waits for nor blocks telemetry writes.
- The SQL is fixed text with parameters; values are never put into the SQL.
  Every query filters on the device, so one device's data cannot appear
  in another device's results. The existing index
  `(device_id, received_at)` gives both the filter and the order; no index
  or schema change was needed.

### Limitations

- This computer only, and no history authentication (see above).
- Offset pagination: with a fixed `end_time` pages are stable for one
  device. If the server clock moves backwards, the order by time can step
  back.
- Synthetic data and anomaly false alarms, as described above.
- No energy history, and the dashboard does not show history yet.
  Acknowledgement status is reported by [Alerts](#alerts), not by
  `/api/v1/history/anomalies` (its response is unchanged).

## Alerts

An **alert** is a stored anomaly event: a Fan or LED reading that the
anomaly model flagged when telemetry arrived. Alerts can be listed and
**acknowledged**.

**Acknowledging an alert only records that a person has reviewed it.** It
does not mean the appliance was checked or repaired, and it does not say
whether the alert was a real fault or a false alarm. It changes nothing
else: the reading, the score, the threshold, the severity and the
detection time stay exactly as stored, and the anomaly models are not
affected.

Reminder: today's alerts come from **synthetic** simulator data and
models trained on synthetic data, and include **known false alarms**
(normal switching OFF after ON, the first normal reading after a fault;
see [Scenarios](#scenarios)).

### `GET /api/v1/alerts`

Newest first. All parameters are optional:

| Parameter | Default | Rules |
|---|---|---|
| `device_id` | all devices | Telemetry device ID rule. A valid but unregistered ID returns 404 |
| `appliance_name` | both | `Fan` or `LED` |
| `acknowledged` | both | exactly `true` or `false` |
| `start_time` | no lower limit | Detection time, **inclusive**; same timestamp rules as the [History API](#query-parameters) |
| `end_time` | time of the request (returned in `filters`) | **Exclusive** |
| `limit` | 100 | 1 to 1000 |
| `offset` | 0 | 0 to 1,000,000 |

Unknown or repeated parameters and anything else invalid return HTTP 422
(nothing is corrected silently).

```json
{
  "success": true,
  "filters": {"device_id": "sim-room-01", "appliance_name": null, "acknowledged": false,
              "start_time": null, "end_time": "2026-12-12T13:49:32.236Z"},
  "pagination": {"limit": 100, "offset": 0, "returned": 1, "total": 1, "has_more": false},
  "items": [
    {"event_id": 3, "device_id": "sim-room-01", "appliance_name": "Fan",
     "detected_at": "2026-12-12T13:49:32.128Z", "reading_id": 6, "sequence": 5,
     "source": "simulated", "state": "ON", "power_w": 45.0,
     "anomaly_score": 0.2212, "threshold": 0.1439, "severity": "warning",
     "status": "unacknowledged", "acknowledged": false, "acknowledged_at": null}
  ]
}
```

- `event_id` is the alert ID; it is the same value as `event_id` in
  `GET /api/v1/history/anomalies`.
- `detected_at` is the server receive time of the reading that raised the
  alert (UTC).
- `status` is `"unacknowledged"` or `"acknowledged"`; `acknowledged` is the
  same as true/false, and `acknowledged_at` is the time of acknowledgement
  (UTC) or `null`.
- `severity` is always `"warning"`: there is no severity model.
- Order: `detected_at`, then `event_id`, both descending. `total` and the
  page come from one database snapshot. To read further pages without new
  alerts shifting them, send the first response's `filters.end_time` as
  `end_time`.

### `POST /api/v1/alerts/{event_id}/acknowledge`

No request body and no query parameters. `event_id` must be a positive
whole number (digits only).

```json
{
  "success": true,
  "already_acknowledged": false,
  "alert": {"event_id": 2, "device_id": "sim-room-01", "appliance_name": "Fan",
            "detected_at": "2026-12-12T13:49:32.055Z", "reading_id": 5, "sequence": 4,
            "source": "simulated", "state": "ON", "power_w": 101.0,
            "anomaly_score": 0.1957, "threshold": 0.1439, "severity": "warning",
            "status": "acknowledged", "acknowledged": true,
            "acknowledged_at": "2026-12-12T13:49:32.219Z"}
}
```

- Changes **one** alert: sets `acknowledged` to 1 and `acknowledged_at` to
  the current UTC time, in one transaction. Other alerts, also of the same
  device or appliance, are not touched. If anything fails, nothing is
  changed (rollback).
- **Repeating it is safe:** an alert that is already acknowledged is
  returned with `"already_acknowledged": true` and its **original**
  `acknowledged_at`; nothing is written. Simultaneous requests for the
  same alert are serialized: exactly one of them records the time.
- There is no "un-acknowledge" and nothing is ever deleted.
- Status codes: 200 (acknowledged now, or already), 403 (not this
  computer, or a request from another web site), 404
  `{"detail": "Alert not found."}`, 422 (invalid `event_id` or any query
  parameter), 503 `{"detail": "Database unavailable."}` (missing,
  not initialized, or locked for more than 5 seconds), 500
  `{"detail": "Alert acknowledgement failed."}`.

**Persistence:** the status is stored only in SQLite
(`anomaly_events.acknowledged` and `acknowledged_at`, which the database
schema already had, with a check that keeps them consistent). There is no
copy in memory, so it survives a backend restart. No schema change or
migration was needed.

### Security

- **This computer only**, like the history endpoints: clients other than
  `127.0.0.1` / `::1` get HTTP 403
  `{"detail": "Alert endpoints are available only from this computer (127.0.0.1 or ::1)."}`.
  The address is the connection's own; `X-Forwarded-For`, `X-Real-IP`,
  `Forwarded`, `Host` and `Origin` cannot unlock access.
- **Other web sites cannot acknowledge alerts.** A web page from any site,
  open in a browser on this computer, could otherwise send the POST to
  127.0.0.1. Browsers add an `Origin` header to such requests; if it is
  present and is not one of the dashboard origins in
  `SMART_HOME_CORS_ORIGINS`, the request is refused (HTTP 403,
  `"Alerts can only be acknowledged from this computer's dashboard."`)
  before anything changes. The header is only ever used to refuse:
  programs without it (PowerShell, curl) still need to be on this
  computer.
- **No other authentication.** Any program running on this computer can
  list and acknowledge alerts.
- **Do not put a reverse proxy on this computer in front of the backend.**
  Its requests come from 127.0.0.1, so it would expose these endpoints,
  including the acknowledgement, to remote clients.

### Examples (PowerShell, on the computer running the backend)

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/alerts?acknowledged=false"
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/alerts?device_id=sim-room-01&appliance_name=Fan&limit=10"
```

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/alerts/2/acknowledge
```

### Limitations

- This computer only, no user accounts: the database does not record
  **who** acknowledged an alert, only when.
- Acknowledgement cannot be undone through the API, and alerts are never
  deleted or grouped (each anomalous reading is its own alert).
- `/api/v1/history/anomalies` does not show the acknowledgement status
  (its response format is unchanged); use `/api/v1/alerts`.
- The alert list uses the detection-time index; a count over many
  thousands of alerts takes a few milliseconds (6,000 alerts: about 6 ms).
- The dashboard does not show alerts yet.

## Appliance energy

Two read-only endpoints report how much energy the Fan and the LED used,
calculated from the power readings stored by telemetry.

- **These endpoints do not use the energy forecasting model.** That model
  (`POST /api/energy/predict`) forecasts the UCI dataset's whole-house
  consumption and says nothing about this home's Fan or LED.
- **Today's readings come from the simulator, so the figures are
  simulated energy, not real hardware measurements.** Every figure
  reports its data source (`simulated` or `esp32`); see below.

### How energy is calculated

The calculation is in `backend/services/energy_calculation.py`; the
endpoints only read the readings and call it.

- Each reading's power is **held until the next reading** of the same
  appliance: energy (Wh) = power (W) × seconds held / 3600; kWh = Wh / 1000.
  Time comes only from the stored receive times (`received_at`), never
  from the number of readings or the simulator's interval setting.
- A reading is held for at most **60 seconds** (`max_gap_seconds`, a
  provisional value). If the next reading comes later, only 60 s count and
  the rest of the gap is **unmeasured**: no energy is invented for it.
- **The last reading gets no energy**: nothing says how long it lasted.
- A reading up to 60 s before `start_time` still counts for the part of
  its hold inside the period. A reading at or after `end_time` is not part
  of the period; it only shows that the reading before it was followed by
  another.
- The stored readings have no device-restart information, so all readings
  of a device are treated as one continuous run.

**Coverage:** `measured_seconds` is the time covered by held readings,
`unmeasured_seconds` the rest of the period, and `coverage_percent` =
measured ÷ period × 100. Low coverage means the energy figure is
incomplete (missing readings), not that the appliance was off.
`average_power_w` is the energy divided by the measured time only (`null`
when nothing was measured).

**Current power is not energy.** `current_power_w` is the power of the
latest reading before `end_time`, if that reading is at most 60 s old;
otherwise it is `null`, because an older reading says nothing about the
present. `latest_reading` always shows that reading, with its age. The
energy figures cover the whole period.

**Data sources:** `energy_wh_by_source` splits energy by the source of
the held reading. `sources` lists the sources in the period and
`source_label` is `"simulated"`, `"esp32"`, `"mixed"`, or `null` when
there are no readings. Simulated energy must not be presented as measured
hardware energy.

### Parameters

| Parameter | Summary | History | Rules |
|---|---|---|---|
| `device_id` | required | required | Telemetry device ID rule; an unknown device returns 404 |
| `start_time` | optional | optional | **Inclusive**; ISO 8601 with a time zone, as in the [History API](#query-parameters). Default: 24 hours before `end_time` |
| `end_time` | optional | optional | **Exclusive**. Default: the time of the request |
| `bucket` | – | required | `15m`, `1h` or `1d` |
| `appliance_name` | – | optional | `Fan` or `LED`; both plus their total when omitted |
| `limit` | – | 100 | 1 to 1000 buckets |
| `offset` | – | 0 | 0 to 1,000,000 |

- The period must be at most **31 days**, and `start_time` must be before
  `end_time`.
- At most **100,000 stored readings** can be processed in one request
  (about 2.3 days at the simulator's 2-second interval). A longer period
  returns HTTP 422 (`too_many_readings`); request a shorter one. Measured
  on this computer: one day at 2-second readings takes about 1.7 s.
- Unknown or repeated parameters and anything else invalid return HTTP
  422; nothing is corrected silently.

### `GET /api/v1/energy/summary`

```json
{
  "success": true,
  "device_id": "sim-room-01",
  "period": {"start_time": "2026-12-12T18:00:00.000Z", "end_time": "2026-12-12T18:03:00.000Z",
             "start_time_defaulted": false, "end_time_defaulted": false, "seconds": 180.0},
  "max_gap_seconds": 60.0,
  "sources": ["simulated"],
  "source_label": "simulated",
  "appliances": {
    "Fan": {"energy_wh": 1.5, "energy_kwh": 0.0015, "average_power_w": 36.0,
            "measured_seconds": 150.0, "unmeasured_seconds": 30.0, "coverage_percent": 83.33,
            "energy_wh_by_source": {"simulated": 1.5},
            "readings_in_period": 3, "capped_gaps": 1, "duplicate_readings": 0,
            "missing_sequence_numbers": 0, "sources": ["simulated"], "source_label": "simulated",
            "current_power_w": 0.0,
            "latest_reading": {"received_at": "2026-12-12T18:02:30.000Z", "state": "OFF",
                               "power_w": 0.0, "source": "simulated", "age_seconds": 30.0}},
    "LED": {"energy_wh": 0.3, "energy_kwh": 0.0003, "...": "same fields"}
  },
  "combined": {"energy_wh": 1.8, "energy_kwh": 0.0018,
               "energy_wh_by_source": {"simulated": 1.8}, "lowest_coverage_percent": 83.33}
}
```

- `combined` is the sum of the separately calculated Fan and LED figures;
  its coverage is the **lower** of the two, not an average.
- `capped_gaps` and `missing_sequence_numbers` count gaps between the
  readings used, including the one just before `start_time` and the one at
  or after `end_time`. `duplicate_readings` is normally 0 (the database
  does not store a sequence number twice).
- A period without readings returns 0 Wh, 0 % coverage,
  `average_power_w: null`, `current_power_w: null` and `source_label: null`.

### `GET /api/v1/energy/history`

```json
{
  "success": true,
  "device_id": "sim-room-01",
  "period": {"start_time": "2026-12-12T18:58:00.000Z", "end_time": "2026-12-12T19:02:00.000Z",
             "start_time_defaulted": false, "end_time_defaulted": false, "seconds": 240.0},
  "max_gap_seconds": 60.0,
  "timezone": "Asia/Karachi",
  "filters": {"bucket": "1d", "appliance_name": null},
  "pagination": {"limit": 100, "offset": 0, "returned": 2, "total": 2, "has_more": false},
  "items": [
    {"bucket_start": "2026-12-12T19:00:00.000Z", "bucket_end": "2026-12-13T19:00:00.000Z",
     "local_date": "2026-12-13",
     "period_start": "2026-12-12T19:00:00.000Z", "period_end": "2026-12-12T19:02:00.000Z",
     "is_partial": true,
     "appliances": {"Fan": {"energy_wh": 1.5, "energy_kwh": 0.0015, "average_power_w": 45.0,
                            "measured_seconds": 120.0, "unmeasured_seconds": 0.0,
                            "coverage_percent": 100.0, "energy_wh_by_source": {"simulated": 1.5}},
                    "LED": {"...": "same fields"}},
     "combined": {"energy_wh": 1.5, "energy_kwh": 0.0015,
                  "energy_wh_by_source": {"simulated": 1.5}, "lowest_coverage_percent": 100.0}},
    {"bucket_start": "2026-12-11T19:00:00.000Z", "...": "the older day"}
  ]
}
```

**Buckets and time zones:**

- `15m` and `1h` buckets are aligned to **UTC** (for example 18:00, 18:15,
  ... UTC); `local_date` is `null`.
- `1d` buckets are **Asia/Karachi calendar days**: each runs from local
  midnight to local midnight, which is 19:00 UTC to 19:00 UTC today.
  `bucket_start`/`bucket_end` give the UTC limits and `local_date` the
  local date. Day lengths come from the time-zone database (Pakistan has
  no daylight saving time today; days of 23 and 25 hours in 2008 and 2009
  are handled).
- Held power that crosses a bucket boundary is **split in proportion to
  time** between the buckets; nothing is given to the bucket of the first
  reading only. The buckets add up to the summary of the same period.

**Partial buckets:** only buckets that overlap the period are returned.
The first and last bucket are usually cut to the period:
`bucket_start`/`bucket_end` are the full bucket, `period_start`/
`period_end` the part inside the period, and `is_partial` is `true`. All
figures of a cut bucket (energy, measured and unmeasured seconds,
coverage) refer to `period_start`–`period_end` only.

**Order and pages:** newest bucket first. `total` is the number of
buckets in the period; only the requested page is calculated. A bucket
without readings is still listed, with 0 Wh and 0 % coverage, so missing
data is visible. A page past the last bucket is empty (`items: []`). With
`appliance_name`, only that appliance is returned and `combined` is
`null`.

### Security

- Like the history and alert endpoints, these answer **only this
  computer** (`127.0.0.1` / `::1`); other clients get HTTP 403
  `{"detail": "Energy endpoints are available only from this computer (127.0.0.1 or ::1)."}`
  before any parameter is checked. The address is the connection's own;
  `X-Forwarded-For` and similar headers are ignored. A reverse proxy on
  this computer must not be put in front of the backend.
- Read-only: the endpoints never write to the database.
- Status codes: 200, 403, 404 `{"detail": "Device not found."}`, 422, 503
  `{"detail": "Database unavailable."}`, 500
  `{"detail": "Stored readings are inconsistent; energy cannot be calculated."}`
  (stored readings whose sequence numbers go down as time goes up, which
  telemetry does not store unless the server clock moved backwards) or
  `{"detail": "Energy query failed."}`.

### Examples (PowerShell, on the computer running the backend)

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/energy/summary?device_id=sim-room-01"
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/energy/history?device_id=sim-room-01&bucket=1h&appliance_name=Fan"
```

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/energy/history?device_id=sim-room-01&bucket=1d&start_time=2026-12-01T00:00:00%2B05:00&end_time=2026-12-08T00:00:00%2B05:00"
```

### Limitations

- All current data is simulated: no figure is a real hardware
  measurement, and no ESP32 sends data yet.
- The 60 s maximum gap is provisional and must be reviewed once the ESP32
  reporting interval is known.
- Device restarts cannot be detected (no restart information is stored);
  the time between readings is limited only by the 60 s rule.
- Energy is calculated on every request: long periods of frequent
  readings are slow and are limited to 100,000 readings. Stored daily
  totals would need a write path and are not implemented.
- The dashboard does not show these endpoints.

## Switch-off recommendations

`GET /api/v1/energy/recommendations?device_id=sim-living-room-01`

Suggests switching the Fan or LED **off** when the stored readings show
that the room has been unoccupied for the last 10 minutes. These are
**fixed rules, not a learned or optimal policy**. The system **does not
switch** anything: the response always has `"automatic_control": false`,
and only a person can act on it. Like the other energy endpoints it is
available only from this computer, reads the database through a read-only
connection, needs `device_id` (unknown device: 404) and rejects unknown or
repeated query parameters (422).

The rules (in `backend/services/recommendation_rules.py`):

| Rule | Recommends | When |
|---|---|---|
| `R1_FAN_UNOCCUPIED` | Fan off | Fan ON and drawing power; every prediction covering the last 10 minutes is Unoccupied with P(unoccupied) ≥ 0.80 |
| `R2_LED_UNOCCUPIED` | LED off | The same, with P(unoccupied) ≥ 0.95, and the LED ON in every reading of the 10 minutes |

Both rules also need all of these, and are evaluated separately (both can
be recommended, or one, or none):

- The latest telemetry, appliance reading and occupancy prediction are at
  most 30 s old when the request is evaluated. Older data suppresses
  everything (`telemetry_status: "stale"`).
- **10 minutes of evidence, at least 80 % covered.** Each prediction
  counts from its reading until the next reading, for at most 60 s (the
  energy gap limit). So one prediction can never cover 10 minutes, a
  longer gap is not bridged, and many nearly identical readings close
  together count no more than one. Time after a missing sequence number,
  and readings without exactly one prediction, are **unmeasured** — never
  assumed to be empty.
- No disagreement: one Occupied or weak prediction in the window
  suppresses the rule. The confidence reported is the **lowest**
  P(unoccupied) in the window, not an average.
- No Fan or LED switching in the window (nothing here switches them, so
  a change means someone operated them).
- **The room is lit (light ≥ 400 lux) in every reading.** The occupancy
  model was trained on an office where 99 % of occupied readings had at
  least 392.5 lux, and it predicts "Unoccupied" for almost any dark room:
  an occupied room at 0 lux and 950 ppm CO2 scores P(occupied) 0.02. Dark
  readings are therefore not evidence (`dark_room_occupancy_unreliable`).

**The LED's own light.** The light sensor also sees the LED, and light is
the model's strongest input. The LED rule needs the LED on throughout the
window (so all evidence was taken under the same light), the stricter
0.95 threshold, and the lit-room rule. The LED's light pushes the model
towards "Occupied", which is the safe direction for a switch-off
suggestion. This **reduces the risk but does not solve it**: no sensor
independent of the LED (such as a PIR motion sensor) confirms that the
room is empty, and every LED recommendation says so in `limitations`.

**Expect few recommendations.** With the LED on at about 455 lux, the
current model gives P(occupied) above 0.28 even for an empty room, so in
the simulator scenarios both rules are usually suppressed with
`confidence_below_threshold` or `dark_room_occupancy_unreliable`. False
negatives are intended: an unsafe suggestion is worse than none.

**Parameters.** All thresholds are in `RecommendationPolicy` in
`recommendation_rules.py` and are returned in every response under
`policy`. They are **provisional engineering choices**, not validated
optimum values; change them only with a documented reason.

| Parameter | Value |
|---|---|
| Minimum unoccupied duration | 600 s |
| Minimum coverage | 80 % |
| Maximum age: telemetry / appliance reading / prediction | 30 s each |
| Fan minimum P(unoccupied) | 0.80 |
| LED minimum P(unoccupied) | 0.95 |
| Minimum light for vacancy evidence | 400 lux |
| Maximum time one reading covers | 60 s |

**Savings are potential, not measured.** `potential_saving_wh_per_hour`
is the appliance's current power: the energy (Wh) that would be saved for
each hour it stays off, if the reading is right. It is labelled
`"saving_type": "estimated_potential"`. Nothing is measured after a
recommendation, and no recommendation is followed automatically.

**Source labels.** Each recommendation and suppression shows the sources
of its readings (`simulated`, `esp32`, or `mixed`). All current data is
simulated.

Example (shortened) when the Fan qualifies but the LED does not:

```json
{
  "success": true,
  "device_id": "sim-living-room-01",
  "evaluated_at": "2026-12-12T15:00:05.000Z",
  "automatic_control": false,
  "telemetry_status": "fresh",
  "recommendations": [{
    "appliance_name": "Fan",
    "recommendation": "switch_off",
    "rule_id": "R1_FAN_UNOCCUPIED",
    "current_state": "ON",
    "current_power_w": 45.0,
    "current_occupancy_status": "Unoccupied",
    "unoccupied_duration_seconds": 600.0,
    "supporting_readings": 20,
    "occupancy_coverage_percent": 100.0,
    "lowest_unoccupied_probability": 0.9,
    "required_unoccupied_probability": 0.8,
    "potential_saving_wh_per_hour": 45.0,
    "saving_type": "estimated_potential",
    "source_label": "simulated",
    "latest_supporting_reading_at": "2026-12-12T15:00:00.000Z"
  }],
  "suppressed": [{
    "appliance_name": "LED",
    "rule_id": "R2_LED_UNOCCUPIED",
    "reasons": [{"code": "confidence_below_threshold",
                 "message": "At least one prediction in the last 10 minutes is not confident enough that the room is empty."}]
  }]
}
```

### Limitations

- There is no PIR or other independent occupancy sensor: occupancy is a
  model prediction from temperature, humidity, light and CO2, and the
  model cannot tell an empty dark room from an occupied one.
- The LED self-influence is reduced, not solved (see above).
- The thresholds are provisional and have not been validated with real
  occupants or hardware.
- The dashboard shows the recommendations as suggestions only; it has no
  control that switches an appliance.

## Simulated savings (hypothetical)

```powershell
.\venv\Scripts\python.exe -m backend.simulate_savings --device-id sim-living-room-01
.\venv\Scripts\python.exe -m backend.simulate_savings --device-id sim-living-room-01 --duration 120 --appliance Fan
```

Shows how much energy **could** be saved if a current switch-off
recommendation were followed. It is a calculation on stated
assumptions: the savings are **potential, not measured**, and
**No appliance is switched**. The command reads the current
[switch-off recommendations](#switch-off-recommendations) and the latest
Fan/LED readings through read-only connections, calculates in memory
and prints JSON. Results are **not stored**: they never enter the
database or energy history, and no telemetry is sent. Options:
`--duration` whole minutes, 1 to 1440 (default 60); `--appliance Fan`,
`LED` or `both` (default). Exit code 0 printed, 2 invalid input,
unknown device or database unavailable.

The same simulation is available as a read-only API endpoint:

`GET /api/v1/energy/savings-simulation?device_id=sim-room-01&duration_minutes=60`

- `device_id` is required (unknown device: 404); `duration_minutes` is
  optional, a whole number of minutes from 1 to 1440 written with the
  digits 0-9 only (default 60). Anything else is rejected (422), as are
  repeated parameters.
- The client cannot send a recommendation, a power value or an appliance
  state: the server evaluates the current switch-off recommendations
  and reads the latest readings itself, at the time of the request.
- Like the other energy endpoints it is available only from this
  computer (the connection's own address; forwarded headers are not
  trusted), reads the database through a read-only connection, and
  returns 503 when the database is unavailable and a generic 500 on an
  unexpected error. If a stored value is outside the simulation's limits
  (for example more than 5000 W), it returns 422
  `simulation_not_possible`.
- The response is the command line's JSON plus `"success": true`. It
  always contains `"automatic_control": false`, `"stored": false` and
  `"savings_type": "simulated_potential"`; when no appliance could be
  simulated (`status` `not_simulated`) `start` and `end` are null.

The command line and the endpoint share one implementation,
`backend/services/savings_service.py`, which gets recommendations from
`recommendation_service.py` and runs `simulate()` from
`backend/services/savings_simulation.py`.

**Scenarios**, for each appliance and the chosen duration:

- **Baseline:** the appliance stays ON at its current power for the
  whole duration.
- **Optimised:** the appliance is switched OFF at the start, **only if
  a valid switch-off recommendation exists for it**. Without one, the
  appliance stays ON in both scenarios (status
  `baseline_only_no_valid_recommendation`, with the recommendation's
  suppression reasons); no optimised scenario is made up. An appliance
  that is already OFF is not simulated (`not_applicable_appliance_off`).
  If its latest reading is too old, the appliance is listed under
  `not_simulated` (its power is unknown).

potential savings = baseline energy − optimised energy; percentage
reduction = savings ÷ baseline × 100. In the combined Fan + LED result,
an appliance without a recommendation stays ON in the optimised total.

**Assumptions:** constant power during the baseline (the latest
reading); 0 W after the hypothetical switch-off (no standby power);
no before/after measurements exist. A recommendation given to the
simulation is checked against the switch-off rules (appliance, rule,
power, confidence, coverage) and rejected if it does not match.

**Calculation:** the [appliance energy](#appliance-energy) engine
(`energy_calculation.py`) is the only energy calculation. Each scenario
is two in-memory readings, at the start and at the end, with the
maximum gap set to the duration, so the engine holds the power over
exactly the simulated period. The engine's one-day gap limit is why the
duration is at most 1440 minutes. The result is labelled
`"source_label": "simulated"` and `"savings_type": "simulated_potential"`
with `"automatic_control": false` and `"stored": false`; the source of
the recommendation's readings is in `recommendation_source_label`.

Example (shortened): the Fan has a recommendation, the LED does not
(its confidence was below 0.95), 60 minutes:

```json
{
  "status": "simulated",
  "savings_type": "simulated_potential",
  "automatic_control": false,
  "stored": false,
  "duration_minutes": 60,
  "appliances": [
    {"appliance_name": "Fan", "status": "simulated",
     "rule_id": "R1_FAN_UNOCCUPIED", "assumed_power_w": 45.0,
     "baseline": {"energy_wh": 45.0, "energy_kwh": 0.045},
     "optimized": {"energy_wh": 0.0, "energy_kwh": 0.0},
     "potential_savings": {"energy_wh": 45.0, "energy_kwh": 0.045},
     "percentage_reduction": 100.0},
    {"appliance_name": "LED",
     "status": "baseline_only_no_valid_recommendation",
     "assumed_power_w": 12.0,
     "baseline": {"energy_wh": 12.0, "energy_kwh": 0.012},
     "optimized": null, "potential_savings": null,
     "unavailable_reason": ["confidence_below_threshold"]}
  ],
  "totals": {
    "baseline": {"energy_wh": 57.0, "energy_kwh": 0.057},
    "optimized": {"energy_wh": 12.0, "energy_kwh": 0.012},
    "potential_savings": {"energy_wh": 45.0, "energy_kwh": 0.045},
    "percentage_reduction": 78.94736842105263,
    "appliances_switched_off_hypothetically": ["Fan"]
  }
}
```

**Potential versus measured savings.** Measured savings would need
readings of the same room before and after an appliance was really
switched off, under comparable conditions. None exist: no appliance is
ever switched by this system and there is no ESP32 hardware yet.

### Limitations

- All current data is simulated; there is no hardware and no real
  appliance measurement.
- With the current occupancy model, switch-off recommendations are rare
  (see above), so the simulation usually reports baseline only.
- Real appliances do not draw perfectly constant power, may have
  standby consumption, and would be switched on again when people
  return; none of this is modelled.
- The results have not been validated against real use.

## Automated tests

```powershell
.\venv\Scripts\python.exe -m pytest
```

The suite currently passes: 1893 tests in about 6 minutes. The tests load
the real model files and use FastAPI's TestClient, so you don't need to start
the backend first.

## Model development scripts

The scripts in `ai_models/*/src/` are numbered in the order they were run.
Run them from the project root. For example, this one only loads the saved
model and prints a prediction:

```powershell
.\venv\Scripts\python.exe ai_models\occupancy_prediction\src\13_predict_occupancy.py
```

**Caution:** 29 of the 44 scripts write files into `data/` or `models/`.
These include every training, data-preparation, generator and evaluation
script, and they overwrite the model files the backend uses and the result
CSVs. Don't run them unless you intend to regenerate those files. Retraining
can change predictions and make some tests fail.

## Data sources

- **Occupancy:** UCI Machine Learning Repository, *Occupancy Detection*
  (Candanedo & Feldheim, 2016).
- **Energy:** UCI Machine Learning Repository, *Appliances Energy Prediction*
  (Candanedo, Feldheim & Deramaix, 2017).
- **Appliance anomaly:** generated by
  `ai_models/appliance_anomaly_detection/src/01_generate_development_data.py`
  and `17_generate_independent_data.py` (synthetic).
