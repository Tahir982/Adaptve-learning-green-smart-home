// Test only: browser scenarios for the Occupancy view (Task 15F-H).
//
// Each scenario loads the real dashboard (index.html and js/app.js) in an
// iframe. fetch_stub.js routes the dashboard's fetch calls to FakeBackend
// below, which answers with real backend responses (made by
// tests/test_occupancy_frontend.py with TestClient) and records every
// call. Malformed variants are edited copies of real responses. Results
// are posted to the pytest server at /__results.
"use strict";

const APP_URL = "/dashboard/frontend/__harness_index.html";
const API_ORIGIN = "http://127.0.0.1:8000";
const STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
const OCC_PATH = "/api/v1/history/occupancy";
const ENV_PATH = "/api/v1/history/environment";
const ENERGY_PATHS = ["/api/v1/energy/summary", "/api/v1/energy/history",
    "/api/v1/energy/recommendations", "/api/v1/energy/savings-simulation"];
const DASH = "—";
const KPI_IDS = ["occKpiStatus", "occKpiProbability", "occKpiRecorded", "occKpiSource"];
const ENV_IDS = { temperature: "envTemperature", humidity: "envHumidity", light: "envLight", co2: "envCo2" };

let FX = null;
const harness = window.__harness = { backend: null, errors: [] };
harness.fetch = (win, url, init) => harness.backend.fetch(win, url, init);
harness.pageError = message => harness.errors.push(message);

const clone = value => JSON.parse(JSON.stringify(value));
const ok = body => ({ status: 200, body });
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

async function settle(rounds = 20) {
    for (let i = 0; i < rounds; i += 1) await wait(0);
}

const occBody = device => clone(FX.history[device].occupancy.body);
const envBody = device => clone(FX.history[device].environment.body);

// ---------- Fake backend ----------

class FakeBackend {
    constructor() {
        this.calls = [];
        this.routes = new Map();
        this.held = [];
        this.holding = false;     // hold /api/v1 responses until release()
        this.ignoreAbort = false; // answer even after an abort (a late response)
        this.route("/health", ok({ status: "healthy" }));
        this.route("/api/v1/devices", () => ok(FX.devices.body));
        this.route(OCC_PATH, call => {
            const device = FX.history[call.params.device_id];
            return device ? ok(device.occupancy.body) : FX.errors.occupancy_404;
        });
        this.route(ENV_PATH, call => {
            const device = FX.history[call.params.device_id];
            return device ? ok(device.environment.body) : FX.errors.environment_404;
        });
        for (const path of ENERGY_PATHS) {
            const name = path.split("/").pop();
            this.route(path, call => {
                const device = FX.energy[call.params.device_id];
                return device ? ok(device[name].body) : { status: 404, body: { detail: "Device not found." } };
            });
        }
    }

    route(path, responder) {
        this.routes.set(path, responder);
        return this;
    }

    fetch(win, url, init) {
        const parsed = new URL(url);
        const call = {
            origin: parsed.origin,
            path: parsed.pathname,
            params: Object.fromEntries(parsed.searchParams),
            paramNames: [...parsed.searchParams.keys()],
            method: String(init.method || "GET").toUpperCase(),
            signalled: Boolean(init.signal),
            aborted: false,
            answered: false
        };
        this.calls.push(call);
        return new Promise((resolve, reject) => {
            const abortError = () => new win.DOMException("The operation was aborted.", "AbortError");
            const deliver = spec => {
                if ((call.aborted && !this.ignoreAbort) || call.answered) return;
                call.answered = true;
                if (spec.network) {
                    reject(new win.TypeError("Failed to fetch"));
                    return;
                }
                const text = spec.raw !== undefined ? spec.raw : JSON.stringify(spec.body);
                resolve({
                    ok: spec.status >= 200 && spec.status < 300,
                    status: spec.status,
                    text: async () => text,
                    json: async () => JSON.parse(text)
                });
            };
            if (init.signal) {
                const onAbort = () => {
                    if (call.answered) return;
                    call.aborted = true;
                    if (!this.ignoreAbort) reject(abortError());
                };
                if (init.signal.aborted) onAbort();
                else init.signal.addEventListener("abort", onAbort);
                if (call.aborted && !this.ignoreAbort) return;
            }
            const responder = this.routes.get(call.path);
            const spec = (typeof responder === "function" ? responder(call) : responder)
                || { status: 404, body: { detail: "Not Found" } };
            if (this.holding && call.path.startsWith("/api/v1/")) {
                this.held.push({ call, deliver: () => deliver(spec) });
            } else {
                deliver(spec);
            }
        });
    }

    async release(filter = () => true) {
        const releasing = this.held.filter(item => filter(item.call));
        this.held = this.held.filter(item => !filter(item.call));
        releasing.forEach(item => item.deliver());
        await settle();
    }

    apiCalls() {
        return this.calls.filter(call => call.path.startsWith("/api/v1/"));
    }

    occCalls(deviceId) {
        return this.calls.filter(call => (call.path === OCC_PATH || call.path === ENV_PATH)
            && (deviceId === undefined || call.params.device_id === deviceId));
    }
}

// ---------- Dashboard page ----------

let frame = null;

async function openApp(hash = "", options = {}) {
    closeApp();
    localStorage.clear();
    if (options.saved !== undefined) localStorage.setItem(STORAGE_KEY, options.saved);
    frame = document.createElement("iframe");
    if (options.width) frame.style.width = `${options.width}px`;
    const loaded = new Promise(resolve => frame.addEventListener("load", resolve, { once: true }));
    frame.src = APP_URL + hash;
    document.getElementById("frames").appendChild(frame);
    await loaded;
    await settle();
    return frame.contentWindow;
}

function closeApp() {
    if (frame) frame.remove();
    frame = null;
}

// Opens the Occupancy view with a device already chosen (saved).
async function openDevice(deviceId, options = {}) {
    return openApp("#occupancy", { saved: deviceId, ...options });
}

async function navigate(win, hash) {
    win.location.hash = hash;
    await settle();
}

// The dashboard has one Device field (#analyticsDevice), shared by the
// Energy Analytics and Occupancy views.
async function chooseDevice(win, deviceId, selectId = "analyticsDevice") {
    const select = win.document.getElementById(selectId);
    select.value = deviceId;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    await settle();
}

async function clickRefresh(win) {
    win.document.getElementById("occupancyRefresh").click();
    await settle();
}

function text(element) {
    return element ? element.textContent.replace(/\s+/g, " ").trim() : null;
}

function ui(win) {
    const doc = win.document;
    const byId = id => doc.getElementById(id);
    const svg = byId("occupancyHistorySvg");
    const caption = byId("occupancyHistoryCaption");
    return {
        view: byId("occupancyView").hidden ? "other" : "occupancy",
        state: byId("occupancyStatus").dataset.state,
        message: text(byId("occupancyFreshness")),
        source: text(byId("occupancySource")),
        sourceClass: byId("occupancySource").className,
        lastUpdate: byId("occupancyLastUpdate").hidden ? null : text(byId("occupancyLastUpdate")),
        options: [...byId("analyticsDevice").options].map(option => option.value),
        selected: byId("analyticsDevice").value,
        selectDisabled: byId("analyticsDevice").disabled,
        deviceFieldIn: byId("analyticsDevice").closest("[data-view]").dataset.view,
        refreshDisabled: byId("occupancyRefresh").disabled,
        outdated: byId("occupancyOutdated").hidden ? null : text(byId("occupancyOutdated")),
        kpi: Object.fromEntries(KPI_IDS.map(id => {
            const unit = byId(`${id}Unit`);
            const badge = byId(`${id}Meta`).querySelector(".fresh-badge");
            return [id, {
                state: byId(id).dataset.state,
                status: byId(id).dataset.status || null,
                value: byId(`${id}Value`).textContent,
                unit: unit && !unit.hidden ? unit.textContent : "",
                meta: text(byId(`${id}Meta`)),
                badge: badge ? badge.textContent : null
            }];
        })),
        env: {
            state: byId("occupancyEnvironment").dataset.state,
            outdated: byId("occupancyEnvironmentOutdated").hidden ? null : text(byId("occupancyEnvironmentOutdated")),
            status: text(byId("occupancyEnvironmentStatus")),
            badge: (byId("occupancyEnvironmentStatus").querySelector(".fresh-badge") || {}).textContent || null,
            metrics: Object.fromEntries(Object.entries(ENV_IDS).map(([key, id]) => [key, {
                state: byId(id).dataset.state,
                value: byId(`${id}Value`).textContent,
                unit: text(byId(id).querySelector(".unit")),
                note: byId(`${id}Note`).textContent
            }]))
        },
        chart: {
            state: byId("occupancyHistory").dataset.state,
            outdated: byId("occupancyHistoryOutdated").hidden ? null : text(byId("occupancyHistoryOutdated")),
            empty: byId("occupancyHistoryEmpty").hidden ? null
                : { title: text(byId("occupancyHistoryEmptyTitle")), text: text(byId("occupancyHistoryEmptyText")) },
            svg: Boolean(svg),
            width: svg ? Number(svg.getAttribute("width")) : null,
            occupied: svg ? svg.querySelectorAll(".occ-band--occupied").length : 0,
            unoccupied: svg ? svg.querySelectorAll(".occ-band--unoccupied").length : 0,
            sources: svg ? [...new Set([...svg.querySelectorAll("[data-source]")].map(r => r.getAttribute("data-source")))].sort() : [],
            caption: caption.hidden ? null : [...caption.children].map(line => line.textContent),
            legend: !byId("occupancyHistoryLegend").hidden,
            // Every listed period: the newest ones, then those in "Show earlier".
            listed: doc.querySelectorAll("#occupancyPeriodList .period-item").length,
            more: byId("occupancyPeriodsMore").hidden ? null : text(byId("occupancyPeriodsMoreLabel")),
            periodCount: text(byId("occupancyPeriodsCount")),
            periods: [...doc.querySelectorAll("#occupancyPeriodList .period-item, #occupancyPeriodListMore .period-item")].map(item => ({
                kind: [...item.classList].find(c => c.startsWith("period-item--")).slice("period-item--".length),
                status: text(item.querySelector(".period-status")),
                time: text(item.querySelector(".period-time")),
                meta: text(item.querySelector(".period-meta"))
            }))
        },
        toasts: [...doc.querySelectorAll(".toast")].map(toast => text(toast))
    };
}

function appState(win, expression) {
    return win.eval(expression);
}

// ---------- Checks ----------

function makeChecker() {
    const t = { checks: 0, failures: [] };
    t.ok = (condition, label) => {
        t.checks += 1;
        if (!condition) t.failures.push(label);
    };
    t.eq = (actual, expected, label) => {
        t.checks += 1;
        const a = JSON.stringify(actual);
        const e = JSON.stringify(expected);
        if (a !== e) t.failures.push(`${label}: expected ${e}, got ${a}`);
    };
    t.has = (value, part, label) => {
        t.checks += 1;
        if (typeof value !== "string" || !value.includes(part)) {
            t.failures.push(`${label}: ${JSON.stringify(part)} not in ${JSON.stringify(value)}`);
        }
    };
    t.not = (value, part, label) => {
        t.checks += 1;
        if (typeof value === "string" && value.includes(part)) {
            t.failures.push(`${label}: ${JSON.stringify(part)} unexpectedly in ${JSON.stringify(value)}`);
        }
    };
    return t;
}

// One device's occupancy load: exactly these two GET requests.
function expectOccupancyCalls(t, calls, deviceId, label) {
    t.eq(calls.map(call => call.path).sort(), [ENV_PATH, OCC_PATH], `${label}: two requests`);
    const occ = calls.find(call => call.path === OCC_PATH);
    const env = calls.find(call => call.path === ENV_PATH);
    t.eq(occ && occ.params, { device_id: deviceId, limit: "1000" }, `${label}: occupancy parameters`);
    t.eq(env && env.params, { device_id: deviceId, limit: "1" }, `${label}: environment parameters`);
    t.ok(calls.every(call => call.method === "GET" && call.origin === API_ORIGIN && call.signalled),
        `${label}: GET to the backend, cancellable`);
}

function kpiValues(u) {
    return KPI_IDS.map(id => u.kpi[id].value);
}

const SCENARIOS = {};

// ---------- Navigation and the Overview ----------

SCENARIOS.occ_overview_sends_no_occupancy_requests = async t => {
    const win = await openApp("", { saved: "occ-on" });
    t.eq(ui(win).view, "other", "Overview shown by default");
    t.eq(harness.backend.apiCalls().length, 0, "no /api/v1 request on the Overview");
    await navigate(win, "#occupancy");
    await settle();
    t.eq(harness.backend.occCalls("occ-on").length, 2, "loaded when the view is shown");
    const before = harness.backend.calls.length;
    await navigate(win, "#overview");
    await wait(300);
    t.eq(harness.backend.calls.length, before, "nothing more on the way back to the Overview");
    t.ok(win.document.getElementById("occupancyView").hidden, "Occupancy view hidden");
};

SCENARIOS.occ_navigation_link_enabled = async t => {
    const win = await openApp("#occupancy", { saved: "occ-on" });
    const doc = win.document;
    const link = doc.querySelector('.nav-item[data-view="occupancy"]');
    t.ok(link && link.tagName === "A" && link.getAttribute("href") === "#occupancy", "a real link");
    t.ok(!link.classList.contains("is-unavailable") && !link.hasAttribute("aria-disabled"), "not marked unavailable");
    t.eq(link.querySelector(".nav-badge"), null, "no In development badge");
    t.ok(link.classList.contains("is-active") && link.getAttribute("aria-current") === "page", "active on #occupancy");
    t.eq(doc.getElementById("pageTitle").textContent, "Occupancy", "page title");
    t.ok(doc.title.startsWith("Occupancy · "), "document title");
    // Updated in Task 15F-I: Appliances is now enabled; Anomaly Alerts stays unavailable.
    // Updated in Task 15F-J: Anomaly Alerts is enabled too; none is left unavailable.
    t.eq([...doc.querySelectorAll(".nav-item.is-unavailable")].map(item => item.dataset.module),
        [], "no module left unavailable");
    await navigate(win, "#energy");
    t.ok(!link.classList.contains("is-active"), "inactive on another view");
};

// ---------- Latest recorded prediction ----------

SCENARIOS.occ_latest_occupied = async t => {
    const win = await openDevice("occ-on");
    const u = ui(win);
    t.eq(u.state, "ready", "status ready");
    t.has(u.message, "Occupancy data received for occ-on. Latest prediction:", "status message");
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "latest status");
    t.eq(u.kpi.occKpiStatus.status, "occupied", "occupied style");
    t.eq(u.kpi.occKpiStatus.badge, "Recent", "recent badge");
    t.ok(/^Recent Recorded \d+ s before the request\.$/.test(u.kpi.occKpiStatus.meta), `status meta: ${u.kpi.occKpiStatus.meta}`);
    t.eq([u.kpi.occKpiProbability.value, u.kpi.occKpiProbability.unit], ["91.0", "%"], "probability as a percentage");
    t.eq(u.kpi.occKpiProbability.meta, "Occupied at or above 60.0 % (this record's threshold).", "threshold from the record");
    const latest = occBody("occ-on").items[0];
    const clock = new Date(latest.received_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    t.eq(u.kpi.occKpiRecorded.value, clock, "recorded time (local, to the second)");
    t.eq(u.kpi.occKpiRecorded.state, "ready", "recent time not flagged");
    t.ok(u.lastUpdate && u.lastUpdate.startsWith("Last successful update:"), "last update shown");
};

SCENARIOS.occ_latest_unoccupied = async t => {
    const win = await openDevice("occ-off");
    const u = ui(win);
    t.eq(u.kpi.occKpiStatus.value, "Unoccupied", "latest status");
    t.eq(u.kpi.occKpiStatus.status, "unoccupied", "unoccupied style");
    t.eq(u.kpi.occKpiProbability.value, "7.0", "P(occupied) 0.07");
    t.eq(u.state, "ready", "status ready");
};

SCENARIOS.occ_probability_formatting = async t => {
    const cases = [
        [0.91, "Occupied", "91.0"], [0.6, "Occupied", "60.0"], [1, "Occupied", "100.0"],
        [0, "Unoccupied", "0.0"], [0.9996, "Occupied", "> 99.9"], [0.0004, "Unoccupied", "< 0.1"],
        [0.5999, "Unoccupied", "60.0"]
    ];
    for (const [probability, status, shown] of cases) {
        harness.backend = new FakeBackend();
        const body = occBody("occ-on");
        Object.assign(body.items[0], { probability, status });
        harness.backend.route(OCC_PATH, () => ok(body));
        const u = ui(await openDevice("occ-on"));
        t.eq([u.kpi.occKpiProbability.value, u.kpi.occKpiProbability.unit, u.kpi.occKpiStatus.value],
            [shown, "%", status], `P ${probability}`);
    }
};

SCENARIOS.occ_missing_probability = async t => {
    for (const variant of ["null", "absent"]) {
        harness.backend = new FakeBackend();
        const body = occBody("occ-on");
        if (variant === "null") body.items[0].probability = null;
        else delete body.items[0].probability;
        harness.backend.route(OCC_PATH, () => ok(body));
        const win = await openDevice("occ-on");
        const u = ui(win);
        t.eq([u.kpi.occKpiProbability.value, u.kpi.occKpiProbability.unit, u.kpi.occKpiProbability.state],
            [DASH, "", "unavailable"], `${variant}: no value, never 0 %`);
        t.eq(u.kpi.occKpiProbability.meta, "Not recorded with this prediction.", `${variant}: explained`);
        t.eq(u.kpi.occKpiStatus.value, "Occupied", `${variant}: the recorded status is still shown`);
        const latest = appState(win, "occupancyModule.history.view.latest");
        t.eq(latest.probability, null, `${variant}: kept as missing`);
        t.eq(ui(win).chart.state, "ready", `${variant}: chart still drawn`);
    }
};

SCENARIOS.occ_missing_history = async t => {
    const win = await openDevice("occ-empty");
    const u = ui(win);
    t.eq([u.state, u.message], ["empty", "No predictions or sensor readings are stored for occ-empty."], "status");
    t.eq(u.source, "Source: no readings", "source chip");
    t.eq(kpiValues(u), [DASH, DASH, DASH, DASH], "no fabricated values");
    t.eq(u.kpi.occKpiStatus.meta, "No predictions are stored for this device.", "explained");
    t.eq(u.kpi.occKpiProbability.unit, "", "no unit without a value");
    t.eq(u.chart.empty, { title: "No predictions stored", text: "No occupancy predictions are stored for occ-empty." }, "chart");
    t.eq(u.chart.svg, false, "nothing drawn");
    const text = win.document.getElementById("occupancyView").textContent;
    t.not(text, "0.0", "no zero values");
};

SCENARIOS.occ_stale_latest = async t => {
    const win = await openDevice("occ-stale");
    const u = ui(win);
    t.eq(u.state, "stale", "status stale");
    t.has(u.message, "No recent readings for occ-stale. Latest prediction:", "status names the age");
    t.has(u.message, "It is not the room's current state.", "not current occupancy");
    t.eq(u.kpi.occKpiStatus.badge, "Stale", "stale badge");
    t.ok(/^Stale Recorded 3 h before the request: not the room's current state\.$/.test(u.kpi.occKpiStatus.meta),
        `meta: ${u.kpi.occKpiStatus.meta}`);
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "the recorded status, labelled as old");
    t.eq(u.kpi.occKpiRecorded.state, "partial", "old time flagged");
    t.eq(u.kpi.occKpiRecorded.badge, "Stale", "recorded-at badge");
};

SCENARIOS.occ_source_labels = async t => {
    const cases = [
        ["occ-on", "Source: simulated", "chip chip--demo", "Simulated", "Software simulator: not a hardware measurement."],
        ["occ-nulls", "Source: dataset", "chip chip--demo", "Dataset", "Replayed from a dataset, not a live measurement."],
        ["occ-mixed", "Source: ESP32", "chip chip--accent", "ESP32", "Labelled ESP32 by the backend (sent with the device key)."]
    ];
    for (const [device, chip, chipClass, name, note] of cases) {
        harness.backend = new FakeBackend();
        const u = ui(await openDevice(device));
        t.eq([u.source, u.sourceClass], [chip, chipClass], `${device}: chip`);
        t.eq([u.kpi.occKpiSource.value, u.kpi.occKpiSource.meta], [name, note], `${device}: source figure`);
    }
};

SCENARIOS.occ_malformed_responses = async t => {
    const variants = {
        "success false": body => { body.success = false; },
        "another device": body => { body.device_id = "occ-off"; },
        "items not a list": body => { body.items = {}; },
        "count mismatch": body => { body.pagination.returned += 1; },
        "bad end_time": body => { body.filters.end_time = "13/12/2026"; },
        "no pagination": body => { delete body.pagination; },
        "not JSON": null
    };
    for (const [name, edit] of Object.entries(variants)) {
        harness.backend = new FakeBackend();
        const body = occBody("occ-on");
        if (edit) edit(body);
        harness.backend.route(OCC_PATH, () => (edit ? ok(body) : { status: 200, raw: "<html>proxy</html>" }));
        const u = ui(await openDevice("occ-on"));
        t.eq(u.state, "error", `${name}: status error`);
        t.eq(u.message, "Could not load occupancy history (unexpected format). Use Refresh to try again.", `${name}: message`);
        t.eq(kpiValues(u), [DASH, DASH, DASH, DASH], `${name}: nothing from the rejected response`);
        t.eq(u.chart.state, "error", `${name}: chart error`);
        t.has(u.chart.empty && u.chart.empty.text, "unexpected format", `${name}: chart says why`);
        t.eq(u.env.state, "ready", `${name}: the environment reading is still shown`);
    }
};

// ---------- Environmental conditions ----------

SCENARIOS.env_complete_reading = async t => {
    const u = ui(await openDevice("occ-on"));
    t.eq(u.env.state, "ready", "ready");
    t.eq(Object.values(u.env.metrics).map(m => m.value), ["21.8", "31.1", "437.3", "1,029.7"], "values");
    t.eq(Object.values(u.env.metrics).map(m => m.note), ["Air temperature", "Relative humidity", "Illuminance", "Carbon dioxide"], "labels");
    t.eq(u.env.badge, "Recent", "recent");
    t.has(u.env.status, "before the request.", "age");
    t.has(u.env.status, "Source: Simulated. Software simulator: not a hardware measurement.", "source");
    const reading = envBody("occ-on").items[0];
    const clock = new Date(reading.device_timestamp).toLocaleString("en-GB", {
        day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    t.has(u.env.status, `Device clock: ${clock}.`, "device clock from the reading");
    t.not(u.env.status, "different times", "same reading as the latest prediction");
};

SCENARIOS.env_missing_fields = async t => {
    const body = envBody("occ-on");
    delete body.items[0].co2;
    delete body.items[0].device_timestamp;
    harness.backend.route(ENV_PATH, () => ok(body));
    const u = ui(await openDevice("occ-on"));
    t.eq([u.env.metrics.co2.value, u.env.metrics.co2.state, u.env.metrics.co2.note],
        [DASH, "missing", "Not included in the response"], "absent field: no value");
    t.eq(u.env.metrics.temperature.value, "21.8", "other values kept");
    t.has(u.env.status, "Device clock: not reported.", "absent device time");
};

SCENARIOS.env_null_values = async t => {
    const u = ui(await openDevice("occ-nulls"));
    t.eq(u.env.state, "ready", "reading shown");
    for (const key of ["temperature", "light"]) {
        t.eq([u.env.metrics[key].value, u.env.metrics[key].state, u.env.metrics[key].note],
            [DASH, "missing", "Not recorded in this reading"], `${key}: null stays missing, never 0`);
    }
    t.eq([u.env.metrics.humidity.value, u.env.metrics.co2.value], ["44.5", "612.0"], "recorded values");
    t.has(u.env.status, "Source: Dataset.", "dataset source");
};

SCENARIOS.env_units_and_formatting = async t => {
    const units = ui(await openDevice("occ-on")).env.metrics;
    t.eq(Object.values(units).map(m => m.unit), ["°C", "%", "lux", "ppm"], "units");
    harness.backend = new FakeBackend();
    const body = envBody("occ-on");
    Object.assign(body.items[0], { temperature: -5.24, humidity: 100, light: 0, co2: 10000 });
    harness.backend.route(ENV_PATH, () => ok(body));
    const u = ui(await openDevice("occ-on"));
    t.eq(Object.values(u.env.metrics).map(m => m.value), ["-5.2", "100.0", "0.0", "10,000.0"],
        "one decimal, thousands separator; a recorded 0 lux is a value");
    t.eq(u.env.metrics.light.state, "ready", "0 lux is recorded, not missing");
};

SCENARIOS.env_missing_history = async t => {
    const u = ui(await openDevice("occ-empty"));
    t.eq(u.env.state, "empty", "empty");
    t.eq(Object.values(u.env.metrics).map(m => [m.value, m.note]),
        Array(4).fill([DASH, "No reading stored"]), "no values");
    t.eq(u.env.status, "No sensor readings are stored for occ-empty.", "explained");
};

SCENARIOS.env_stale_and_different_times = async t => {
    const stale = ui(await openDevice("occ-stale"));
    t.eq(stale.env.badge, "Stale", "old reading flagged");
    t.has(stale.env.status, "3 h before the request.", "its age");

    harness.backend = new FakeBackend();
    const body = envBody("occ-on");
    const earlier = new Date(Date.parse(body.items[0].received_at) - 10 * 60 * 1000).toISOString();
    body.items[0].received_at = earlier;
    harness.backend.route(ENV_PATH, () => ok(body));
    const u = ui(await openDevice("occ-on"));
    t.eq(u.env.badge, "Stale", "10 minutes old: stale");
    t.has(u.env.status, "have different times", "different time from the latest prediction");
    t.eq(u.kpi.occKpiStatus.badge, "Recent", "the prediction keeps its own time");
};

SCENARIOS.env_invalid_values_rejected = async t => {
    const variants = {
        "humidity over 100": item => { item.humidity = 120; },
        "temperature as text": item => { item.temperature = "21.8"; },
        "negative CO2": item => { item.co2 = -1; },
        "no time": item => { delete item.received_at; },
        "unknown source": item => { item.source = "phone"; }
    };
    for (const [name, edit] of Object.entries(variants)) {
        harness.backend = new FakeBackend();
        const body = envBody("occ-on");
        edit(body.items[0]);
        harness.backend.route(ENV_PATH, () => ok(body));
        const u = ui(await openDevice("occ-on"));
        t.eq(u.env.state, "error", `${name}: rejected`);
        t.eq(Object.values(u.env.metrics).map(m => m.value), [DASH, DASH, DASH, DASH], `${name}: nothing shown`);
        t.has(u.env.status, "unexpected format", `${name}: explained`);
        t.eq(u.kpi.occKpiStatus.value, "Occupied", `${name}: the prediction is still shown`);
    }
};

// ---------- History chart ----------

SCENARIOS.hist_multiple_records = async t => {
    const win = await openDevice("occ-on");
    const u = ui(win);
    const count = occBody("occ-on").items.length;
    t.eq(u.chart.state, "ready", "drawn");
    t.ok(u.chart.svg && u.chart.legend, "chart and legend");
    t.eq(u.chart.occupied, count, "one band per record");
    t.eq(u.chart.unoccupied, 0, "no unoccupied band");
    t.has(u.chart.caption[1], `${count} predictions from`, "count in the caption");
    t.eq(u.chart.periods.map(p => [p.kind, p.meta]), [["occupied", `1 h · ${count} records · Simulated`]], "one period");
    t.has(u.chart.caption[2], "Simulated telemetry: these are not hardware measurements.", "source line");
    t.has(u.chart.caption[3], "decision threshold stored with the records, 60.0 %", "threshold line");
    t.ok(win.document.querySelector("#occupancyHistorySvg .occ-threshold"), "threshold drawn");
};

SCENARIOS.hist_mixed_states = async t => {
    const win = await openDevice("occ-mixed");
    const u = ui(win);
    t.ok(u.chart.occupied > 0 && u.chart.unoccupied > 0, "both states drawn");
    const kinds = new Set(u.chart.periods.map(p => p.kind));
    t.ok(kinds.has("occupied") && kinds.has("unoccupied") && kinds.has("none"), `period kinds: ${[...kinds]}`);
    t.eq(u.chart.sources, ["esp32", "simulated"], "each band keeps its source");
    const counts = occBody("occ-mixed").items.reduce((acc, item) => {
        acc[item.source] = (acc[item.source] || 0) + 1;
        return acc;
    }, {});
    t.has(u.chart.caption.join(" "), `Records from more than one source: ESP32 (${counts.esp32}), Simulated (${counts.simulated}).`, "sources counted");
    t.ok(u.chart.periods.some(p => p.meta.endsWith("ESP32")) && u.chart.periods.some(p => p.meta.endsWith("Simulated")),
        "periods name their source");
    // The newest 8 are listed; every earlier period is in "Show earlier",
    // so nothing in the chart is left out of the list.
    t.eq(u.chart.listed, 8, "the newest 8 periods listed at once");
    const total = u.chart.periods.length;
    t.ok(total > 8, `more periods than listed at once (${total})`);
    t.eq(u.chart.more, `Show ${total - 8} earlier periods`, "the rest behind Show earlier");
    const gapCount = u.chart.periods.filter(p => p.kind === "none").length;
    t.eq(u.chart.periodCount, `${total} periods in the chart, newest first, ${gapCount} without a record`, "count stated");
    const segments = appState(win, "occupancyModule.history.segments").filter(s => s.to > s.from);
    const periods = appState(win, "occupancyPeriods(occupancyModule.history.segments, occupancyModule.history.start, occupancyModule.history.view.end)");
    t.eq(total, periods.length, "every period of the chart is listed");
    t.eq(periods.filter(p => p.kind !== "none").reduce((n, p) => n + p.records, 0), segments.length,
        "the listed periods hold every drawn record");
    // Statuses are exactly as recorded: each band matches its record.
    const bands = [...win.document.querySelectorAll("#occupancyHistorySvg .occ-band rect[data-source]")];
    t.eq(bands.length, segments.length, "one band per drawn record");
    t.ok(bands.every((rect, i) => rect.getAttribute("class") === `occ-band--${segments[i].record.status.toLowerCase()}`
        && rect.getAttribute("data-source") === segments[i].record.source), "each band keeps its record's status and source");
};

SCENARIOS.hist_probability_boundaries = async t => {
    const win = await openDevice("occ-mixed");
    const svg = win.document.getElementById("occupancyHistorySvg");
    const height = Number(svg.getAttribute("height"));
    const box = svg.querySelector(".occ-line").getBBox();
    const top = 14;
    const base = height - 58;
    t.ok(Math.abs(box.y - top) < 0.6, `P 1.0 at the top (${box.y})`);
    t.ok(Math.abs(box.y + box.height - base) < 0.6, `P 0.0 on the axis (${box.y + box.height} vs ${base})`);
    const threshold = svg.querySelector(".occ-threshold");
    const expected = base - 0.6 * (base - top);
    t.ok(Math.abs(Number(threshold.getAttribute("y1")) - expected) < 0.6, "threshold at 60 %");
    const records = appState(win, "occupancyModule.history.view.records");
    const boundary = records.find(record => record.probability === 0.6);
    t.eq(boundary && boundary.status, "Occupied", "P = threshold is Occupied, as recorded");
};

SCENARIOS.hist_sparse_records = async t => {
    const win = await openDevice("occ-sparse");
    const u = ui(win);
    t.eq(u.chart.state, "ready", "drawn");
    t.has(u.chart.caption[1], "5 predictions from", "all five records");
    const gaps = u.chart.periods.filter(p => p.kind === "none");
    t.ok(gaps.length >= 3 && gaps.some(p => / h/.test(p.meta)), `long gaps listed: ${JSON.stringify(gaps)}`);
    const segments = appState(win, "occupancyModule.history.segments");
    t.ok(segments.every(s => s.to - s.from <= 60000), "no record drawn for more than 60 s");
    t.eq(win.document.querySelectorAll("#occupancyHistorySvg .occ-point").length, 5, "each sparse record marked");
};

SCENARIOS.hist_gaps_never_unoccupied = async t => {
    const win = await openDevice("occ-mixed");
    const gaps = appState(win, "occupancyPeriods(occupancyModule.history.segments, occupancyModule.history.start, occupancyModule.history.view.end)")
        .filter(p => p.kind === "none" && p.to - p.from > 5 * 60000);
    t.eq(gaps.length, 1, "the 10-minute gap (less the 60 s hold) is one no-record period");
    const segments = appState(win, "occupancyModule.history.segments");
    const [gap] = gaps;
    t.ok(segments.every(s => s.to <= gap.from || s.from >= gap.to), "no band inside the gap");
    const u = ui(win);
    t.ok(u.chart.periods.some(p => p.kind === "none" && p.status === "No record" && /^9 min/.test(p.meta)), "listed as No record");
    t.ok(!u.chart.periods.some(p => p.kind === "unoccupied" && /^9 min/.test(p.meta)), "not listed as Unoccupied");
    // Drawn: no status band over the gap, only the hatched "no record" background.
    const svg = win.document.getElementById("occupancyHistorySvg");
    const width = Number(svg.getAttribute("width"));
    const start = appState(win, "occupancyModule.history.start");
    const end = appState(win, "occupancyModule.history.view.end");
    const px = ms => 46 + ((ms - start) / (end - start)) * (width - 46 - 12);
    const [gx0, gx1] = [px(gap.from) + 1, px(gap.to) - 1];
    const covering = [...svg.querySelectorAll(".occ-band rect[data-source]")].filter(rect => {
        const x0 = Number(rect.getAttribute("x"));
        return x0 < gx1 && x0 + Number(rect.getAttribute("width")) > gx0;
    });
    t.eq(covering.length, 0, "no occupied or unoccupied band drawn inside the gap");
    t.ok(svg.querySelector(".occ-band rect.occ-band--none"), "hatched no-record background drawn");
    const path = win.document.querySelector("#occupancyHistorySvg .occ-line").getAttribute("d");
    t.ok((path.match(/M/g) || []).length >= 2, "the probability line is broken at the gap");
};

SCENARIOS.hist_repeated_timestamps = async t => {
    const win = await openDevice("occ-dup-time");
    const u = ui(win);
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "the later reading at the same time is the latest");
    const segments = appState(win, "occupancyModule.history.segments");
    const zero = segments.filter(s => s.to === s.from);
    t.eq(zero.length, 1, "the earlier same-time reading has no width");
    t.eq(zero[0].record.status, "Unoccupied", "and is the earlier one");

    harness.backend = new FakeBackend();
    const body = occBody("occ-on");
    body.items.push(clone(body.items[3]));
    body.pagination.returned += 1;
    body.pagination.total += 1;
    harness.backend.route(OCC_PATH, () => ok(body));
    const again = ui(await openDevice("occ-on"));
    t.eq(again.chart.occupied, occBody("occ-on").items.length, "a repeated record is drawn once");
    t.ok(again.chart.caption.includes("1 repeated record was counted once."), "and reported");
};

SCENARIOS.hist_malformed_records = async t => {
    const body = occBody("occ-on");
    body.items[5].received_at = "yesterday";
    body.items[6].status = "Maybe";
    Object.assign(body.items[7], { status: "Occupied", probability: 0.2 });   // contradicts its threshold
    body.items[8].source = "phone";
    delete body.items[0].received_at;                                       // the newest record
    harness.backend.route(OCC_PATH, () => ok(body));
    const u = ui(await openDevice("occ-on"));
    t.eq(u.chart.state, "ready", "the readable records are drawn");
    t.ok(u.chart.caption.includes("5 records were incomplete and are not shown."), `caption: ${u.chart.caption}`);
    t.eq(u.chart.occupied, body.items.length - 5, "only readable records drawn");
    t.has(u.kpi.occKpiStatus.meta, "The newest stored record was incomplete; this is the newest complete one.", "latest explained");

    harness.backend = new FakeBackend();
    const broken = occBody("occ-on");
    broken.items.forEach(item => { item.status = "Maybe"; });
    harness.backend.route(OCC_PATH, () => ok(broken));
    const none = ui(await openDevice("occ-on"));
    t.eq(none.chart.empty, { title: "The stored records could not be read",
        text: "Every record in the response was incomplete, so nothing is drawn." }, "nothing readable");
    t.eq(kpiValues(none), [DASH, DASH, DASH, DASH], "no latest prediction");
    t.eq(none.kpi.occKpiStatus.meta, "The stored records could not be read.", "explained");
};

SCENARIOS.hist_newest_1000_only = async t => {
    const u = ui(await openDevice("occ-many"));
    t.has(u.chart.caption[1], "1000 predictions from", "the returned page");
    t.has(u.chart.caption[1], "The backend returned the newest 1,000 of 1,200 stored; older ones are not shown.", "truncation stated");
    t.eq(u.chart.occupied, 1000, "1,000 bands");
};

SCENARIOS.hist_nothing_in_last_24_hours = async t => {
    const u = ui(await openDevice("occ-old-only"));
    t.eq(u.chart.state, "empty", "empty chart");
    t.eq(u.chart.empty.title, "No predictions in the last 24 hours", "title");
    t.has(u.chart.empty.text, "30 h before the request", "names the latest record's age");
    t.eq([u.kpi.occKpiStatus.value, u.kpi.occKpiStatus.badge], ["Unoccupied", "Stale"], "latest still shown, as old");
    t.eq(u.state, "stale", "status stale");
};

SCENARIOS.hist_device_isolation = async t => {
    const win = await openDevice("occ-on");
    await chooseDevice(win, "occ-off");
    const u = ui(win);
    t.eq(u.selected, "occ-off", "selected");
    t.eq([u.chart.occupied, u.chart.unoccupied], [0, occBody("occ-off").items.length], "only occ-off's records");
    t.ok(u.chart.periods.every(p => p.kind !== "occupied"), "no occ-on period");
    t.eq(u.kpi.occKpiStatus.value, "Unoccupied", "occ-off's latest prediction");
    t.eq(appState(win, "occupancyModule.history.deviceId"), "occ-off", "stored for occ-off");
    expectOccupancyCalls(t, harness.backend.occCalls("occ-off"), "occ-off", "occ-off");
    t.ok(harness.backend.occCalls().every(call => ["occ-on", "occ-off"].includes(call.params.device_id)), "device in every request");
};

SCENARIOS.hist_accessibility = async t => {
    const win = await openDevice("occ-mixed");
    const doc = win.document;
    const svg = doc.getElementById("occupancyHistorySvg");
    t.eq(svg.getAttribute("role"), "img", "chart is an image");
    const title = doc.getElementById(svg.getAttribute("aria-labelledby"));
    const desc = doc.getElementById(svg.getAttribute("aria-describedby"));
    t.has(title && title.textContent, "Recorded occupancy predictions", "title");
    t.ok(desc && /\d+ recorded predictions: \d+ occupied and \d+ unoccupied\./.test(desc.textContent), `description: ${desc && desc.textContent}`);
    const list = doc.getElementById("occupancyPeriodList");
    t.eq(list.tagName, "OL", "periods as a list");
    t.eq(doc.getElementById(list.getAttribute("aria-labelledby")).textContent, "Recent periods", "list labelled");
    t.eq(doc.querySelectorAll("#occupancyHistoryLegend .legend-item").length, 5, "legend");
    t.eq(doc.querySelector("#occupancyStatus [role=status]") !== null, true, "status announced");
    t.eq(doc.querySelector('label[for="analyticsDevice"]') !== null, true, "device select labelled");
    t.eq(doc.querySelectorAll("#occupancyView select").length, 1, "one device select in the view");
    t.eq(doc.getElementById("occupancyKpis").getAttribute("aria-label"), "Latest recorded occupancy prediction", "figures labelled");
};

SCENARIOS.hist_resize_redraws_without_requests = async t => {
    const win = await openDevice("occ-on");
    const before = ui(win).chart.width;
    const calls = harness.backend.calls.length;
    frame.style.width = "700px";
    win.dispatchEvent(new win.Event("resize"));
    await settle();
    const after = ui(win).chart.width;
    t.ok(after < before, `redrawn narrower (${before} -> ${after})`);
    t.eq(harness.backend.calls.length, calls, "no request on resize");
    t.eq(ui(win).chart.state, "ready", "still ready");
};

// ---------- Requests and state ----------

SCENARIOS.req_exact_requests = async t => {
    const win = await openDevice("occ-on");
    const calls = harness.backend.apiCalls();
    t.eq(calls.map(call => call.path), ["/api/v1/devices", OCC_PATH, ENV_PATH], "device list, then the two history requests");
    t.eq(calls[0].params, { limit: "1000" }, "device list page");
    expectOccupancyCalls(t, calls.slice(1), "occ-on", "occ-on");
    t.ok(calls.every(call => !call.paramNames.some(name => /time|offset/.test(name))), "no time filters");
    t.eq(ui(win).state, "ready", "loaded");
};

SCENARIOS.req_device_change_while_pending = async t => {
    const win = await openDevice("occ-on");
    harness.backend.holding = true;
    await chooseDevice(win, "occ-off");
    t.eq(ui(win).kpi.occKpiStatus.state, "loading", "loading after the change");
    t.eq(kpiValues(ui(win)), [DASH, DASH, DASH, DASH], "occ-on's values hidden at once");
    t.eq(ui(win).chart.svg, false, "occ-on's chart removed at once");
    await chooseDevice(win, "occ-stale");
    const offCalls = harness.backend.occCalls("occ-off");
    t.ok(offCalls.length === 2 && offCalls.every(call => call.aborted), "occ-off requests cancelled");
    await harness.backend.release();
    const u = ui(win);
    t.eq(u.selected, "occ-stale", "selected");
    t.eq(appState(win, "occupancyModule.history.deviceId"), "occ-stale", "only occ-stale's data");
    t.eq(u.kpi.occKpiStatus.badge, "Stale", "occ-stale's latest");
};

SCENARIOS.req_late_old_device_response_ignored = async t => {
    const win = await openDevice("occ-on");
    harness.backend.holding = true;
    harness.backend.ignoreAbort = true;      // the old answers still arrive
    await chooseDevice(win, "occ-off");
    await chooseDevice(win, "occ-stale");
    await harness.backend.release(call => call.params.device_id === "occ-stale");
    await harness.backend.release(call => call.params.device_id === "occ-off");
    const u = ui(win);
    t.eq(appState(win, "occupancyModule.history.deviceId"), "occ-stale", "late occ-off answer ignored");
    t.eq(appState(win, "occupancyModule.environment.deviceId"), "occ-stale", "late environment answer ignored");
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "occ-stale's status, not occ-off's");
    t.eq(u.chart.unoccupied, 0, "no occ-off band");
};

SCENARIOS.req_history_fails_environment_succeeds = async t => {
    harness.backend.route(OCC_PATH, FX.errors.occupancy_503);
    const u = ui(await openDevice("occ-on"));
    t.eq(u.state, "error", "status error");
    t.eq(u.message, "Could not load occupancy history (database unavailable, HTTP 503). Use Refresh to try again.", "names the failed part");
    t.eq(kpiValues(u), [DASH, DASH, DASH, DASH], "no prediction");
    t.eq(u.kpi.occKpiStatus.meta, "Not available: the occupancy history could not be loaded.", "explained");
    t.eq(u.chart.state, "error", "chart error");
    t.eq(u.env.state, "ready", "environment still shown");
    t.eq(u.env.metrics.temperature.value, "21.8", "with its values");
    t.eq(u.source, "Source: simulated", "source from the environment reading");
};

SCENARIOS.req_environment_fails_history_succeeds = async t => {
    harness.backend.route(ENV_PATH, FX.errors.environment_503);
    const u = ui(await openDevice("occ-on"));
    t.eq(u.message, "Could not load environment reading (database unavailable, HTTP 503). Use Refresh to try again.", "names the failed part");
    t.eq(u.env.state, "error", "environment error");
    t.eq(u.env.status, "The database is unavailable (HTTP 503). Try again later with Refresh.", "environment says why");
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "prediction still shown");
    t.eq(u.chart.state, "ready", "chart still drawn");
};

SCENARIOS.req_failed_refresh_keeps_previous = async t => {
    const win = await openDevice("occ-on");
    const before = ui(win);
    for (const path of ["/api/v1/devices", OCC_PATH, ENV_PATH]) harness.backend.route(path, { network: true });
    await clickRefresh(win);
    const u = ui(win);
    t.eq(u.state, "stale", "status: earlier values kept");
    t.has(u.message, "could not be reached", "says why");
    t.has(u.message, "Values marked out of date are from an earlier update.", "points at the marks");
    t.eq(kpiValues(u), kpiValues(before), "figures kept");
    t.has(u.outdated, "Out of date: this prediction was received at", "figures marked");
    t.has(u.env.outdated, "Out of date: this reading was received at", "environment marked");
    t.has(u.chart.outdated, "Out of date: this history was received at", "chart marked");
    t.eq([u.chart.state, u.env.metrics.co2.value], ["ready", "1,029.7"], "chart and values kept");
    t.ok(u.toasts.some(toast => toast.startsWith("Refresh failed:")), "notification");

    // Only the history failing: the environment is fresh, the rest marked.
    harness.backend = new FakeBackend();
    harness.backend.route(OCC_PATH, FX.errors.occupancy_503);
    await clickRefresh(win);
    const partial = ui(win);
    t.ok(partial.outdated && partial.chart.outdated, "prediction and chart marked");
    t.eq(partial.env.outdated, null, "fresh environment not marked");

    harness.backend = new FakeBackend();
    await clickRefresh(win);
    const recovered = ui(win);
    t.eq([recovered.state, recovered.outdated, recovered.env.outdated, recovered.chart.outdated],
        ["ready", null, null, null], "recovered");
};

SCENARIOS.req_leaving_view_cancels = async t => {
    const win = await openDevice("occ-on");
    harness.backend.holding = true;
    await clickRefresh(win);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    const pending = harness.backend.occCalls().filter(call => !call.answered);
    t.eq(pending.length, 2, "history requests pending");
    await navigate(win, "#overview");
    t.ok(pending.every(call => call.aborted), "cancelled when leaving");
    t.eq(appState(win, "occupancyModule.request"), null, "no load in progress");
    harness.backend.holding = false;
    harness.backend.held = [];
    const count = harness.backend.calls.length;
    await navigate(win, "#occupancy");
    await settle();
    t.eq(harness.backend.calls.length, count, "the earlier data is still current: nothing reloaded");
    t.eq(ui(win).kpi.occKpiStatus.value, "Occupied", "data shown");

    // A first load stopped by leaving resumes on return.
    harness.backend = new FakeBackend();
    harness.backend.holding = true;
    await chooseDevice(win, "occ-off");
    await navigate(win, "#energy");
    t.ok(harness.backend.occCalls("occ-off").every(call => call.aborted), "occ-off load cancelled");
    harness.backend.holding = false;
    harness.backend.held = [];
    await navigate(win, "#occupancy");
    await settle();
    t.eq(harness.backend.occCalls("occ-off").filter(call => call.answered).length, 2, "loaded on return");
    t.eq(ui(win).kpi.occKpiStatus.value, "Unoccupied", "occ-off shown");
};

SCENARIOS.req_no_polling = async t => {
    const win = await openDevice("occ-on");
    const count = harness.backend.calls.length;
    await wait(2500);
    t.eq(harness.backend.calls.length, count, "no request while idle");
    t.eq(ui(win).state, "ready", "still ready");
};

SCENARIOS.req_no_duplicate_requests = async t => {
    const win = await openDevice("occ-on");
    t.eq(harness.backend.occCalls().length, 2, "one load");
    await navigate(win, "#overview");
    await navigate(win, "#occupancy");
    t.eq(harness.backend.occCalls().length, 2, "no reload when shown again");
    harness.backend.holding = true;
    win.document.getElementById("occupancyRefresh").click();
    win.document.getElementById("occupancyRefresh").click();
    await settle();
    t.eq(harness.backend.calls.filter(call => call.path === "/api/v1/devices").length, 2, "one refresh at a time");
    await harness.backend.release();
    await harness.backend.release();
    t.eq(harness.backend.occCalls().length, 4, "one more load");
    await chooseDevice(win, "occ-on");
    t.eq(harness.backend.occCalls().length, 4, "choosing the same device sends nothing");
};

SCENARIOS.req_api_errors = async t => {
    const cases = {
        403: "Access denied (HTTP 403): the history endpoints answer only on the computer running the backend.",
        404: "Device occ-on was not found (HTTP 404). Use Refresh to reload the device list.",
        422: "The backend rejected the request as invalid (HTTP 422).",
        503: "The database is unavailable (HTTP 503). Try again later with Refresh."
    };
    for (const [status, message] of Object.entries(cases)) {
        harness.backend = new FakeBackend();
        harness.backend.route(OCC_PATH, FX.errors[`occupancy_${status}`]);
        harness.backend.route(ENV_PATH, FX.errors[`environment_${status}`]);
        const u = ui(await openDevice("occ-on"));
        t.eq([u.state, u.message], ["error", message], `HTTP ${status}`);
        t.eq(u.chart.empty && u.chart.empty.text, message, `HTTP ${status}: chart`);
        t.eq(u.env.status, message, `HTTP ${status}: environment`);
        t.eq(u.source, "Source: not loaded", `HTTP ${status}: no source`);
    }
    harness.backend = new FakeBackend();
    harness.backend.route(OCC_PATH, { network: true });
    harness.backend.route(ENV_PATH, { network: true });
    t.has(ui(await openDevice("occ-on")).message, "could not be reached", "network");
    harness.backend = new FakeBackend();
    harness.backend.route(OCC_PATH, FX.errors.occupancy_503);
    harness.backend.route(ENV_PATH, FX.errors.environment_404);
    t.eq(ui(await openDevice("occ-on")).message,
        "Could not load occupancy history (database unavailable, HTTP 503); environment reading (device not found, HTTP 404). Use Refresh to try again.",
        "two different errors");
    harness.backend = new FakeBackend();
    harness.backend.route("/api/v1/devices", { status: 500, body: { detail: "Internal server error." } });
    const failed = ui(await openDevice("occ-on"));
    t.eq([failed.state, failed.message], ["error", "Unexpected response from the backend (HTTP 500)."], "device list failure");
    t.eq(failed.refreshDisabled, false, "Refresh available");
};

SCENARIOS.req_device_shared_with_energy = async t => {
    const win = await openDevice("occ-on");
    const doc = win.document;
    t.eq(doc.querySelectorAll("select#analyticsDevice").length, 1, "one Device field in the page");
    t.eq(doc.getElementById("occupancyDevice"), null, "no second device selector");
    t.eq(ui(win).deviceFieldIn, "occupancy", "the Device field is shown in the Occupancy toolbar");
    t.eq(doc.getElementById("analyticsDevice").closest(".analytics-toolbar").id, "occupancyToolbar", "inside its toolbar");
    await chooseDevice(win, "occ-off");
    t.eq(localStorage.getItem(STORAGE_KEY), "occ-off", "only the device ID is saved");
    await navigate(win, "#energy");
    await settle();
    t.eq(ui(win).deviceFieldIn, "energy", "the same field moves back to Energy Analytics");
    t.eq(doc.getElementById("analyticsDevice").closest(".analytics-toolbar").id, "analyticsToolbar", "inside the Energy toolbar");
    t.eq(doc.querySelectorAll("select#analyticsDevice").length, 1, "still one Device field");
    t.eq(win.document.getElementById("analyticsDevice").value, "occ-off", "Energy Analytics uses the same device");
    t.ok(harness.backend.calls.some(call => call.path === ENERGY_PATHS[0] && call.params.device_id === "occ-off"), "energy loaded for occ-off");
    t.eq(harness.backend.calls.filter(call => call.path === "/api/v1/devices").length, 1, "device list read once");
    await chooseDevice(win, "occ-on", "analyticsDevice");
    t.eq(appState(win, "occupancyModule.history"), null, "occ-off occupancy data discarded");
    const count = harness.backend.occCalls().length;
    await navigate(win, "#occupancy");
    await settle();
    const u = ui(win);
    t.eq(u.selected, "occ-on", "occupancy select follows");
    t.eq(harness.backend.occCalls("occ-on").length, 4, "occ-on reloaded on return");
    t.ok(harness.backend.occCalls().length === count + 2, "one load");
    t.eq(u.kpi.occKpiStatus.value, "Occupied", "occ-on shown");
};

// ---------- Wording and layout ----------

const FORBIDDEN_CLAIMS = /\b(real[- ]time|live (data|reading|readings|sensor|occupancy)|currently (occupied|unoccupied)|room is (occupied|unoccupied)|(sensor|ESP32|device) (is )?connected|measured savings?|adaptive learning|online learning|learns? from)\b/i;

SCENARIOS.ui_no_live_or_hardware_claims = async t => {
    for (const device of ["occ-on", "occ-mixed", "occ-stale", "occ-empty"]) {
        harness.backend = new FakeBackend();
        const win = await openDevice(device);
        const view = text(win.document.getElementById("occupancyView"));
        const match = view.match(FORBIDDEN_CLAIMS);
        t.ok(!match, `${device}: no live or hardware claim (${match && match[0]})`);
        t.has(view, "not a live", `${device}: says it is not live`);
        t.has(view, "it does not run the model or control anything, and the model is not retrained with new readings", `${device}: model note`);
        t.has(view, "It is not evidence that any physical sensor is present or reporting now.", `${device}: no hardware claim`);
    }
};

function layoutProblems(win) {
    const doc = win.document;
    const view = doc.getElementById("occupancyView");
    const problems = [];
    if (doc.documentElement.scrollWidth > doc.documentElement.clientWidth) problems.push("page scrolls sideways");
    const box = view.getBoundingClientRect();
    view.querySelectorAll("*").forEach(element => {
        const rect = element.getBoundingClientRect();
        if (rect.width > 0 && element.checkVisibility() && (rect.right > box.right + 0.5 || rect.left < box.left - 0.5)) {
            problems.push(`outside the view: ${element.id || element.className}`);
        }
    });
    const rects = [];
    const walker = doc.createTreeWalker(view, win.NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent.trim() || !node.parentElement.checkVisibility()) continue;
        const range = doc.createRange();
        range.selectNodeContents(node);
        [...range.getClientRects()].filter(r => r.width > 0).forEach(r => rects.push({ r, text: node.textContent.trim().slice(0, 30) }));
    }
    rects.forEach((a, i) => rects.slice(i + 1).forEach(b => {
        const x = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
        const y = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
        if (x > 1 && y > 1) problems.push(`overlap: "${a.text}" / "${b.text}"`);
    }));
    return problems;
}

SCENARIOS.ui_responsive_no_overflow = async t => {
    for (const width of [1440, 768, 375]) {
        for (const device of ["occ-mixed", "occ-nulls", "occ-empty"]) {
            harness.backend = new FakeBackend();
            const win = await openDevice(device, { width });
            await settle();
            const problems = layoutProblems(win);
            t.eq(problems.slice(0, 5), [], `${width} px, ${device}`);
        }
    }
};

// ---------- Runner ----------

async function run() {
    const log = document.getElementById("log");
    const results = [];
    try {
        FX = await (await fetch("/__fixtures.json")).json();
        for (const [name, scenario] of Object.entries(SCENARIOS)) {
            harness.backend = new FakeBackend();
            const t = makeChecker();
            try {
                await scenario(t);
            } catch (error) {
                t.failures.push(`threw: ${error && error.stack ? error.stack : error}`);
            }
            closeApp();
            localStorage.clear();
            results.push({ name, checks: t.checks, failures: t.failures });
            const item = document.createElement("li");
            item.textContent = `${name}: ${t.failures.length ? t.failures.join("; ") : `${t.checks} checks passed`}`;
            if (t.failures.length) item.className = "fail";
            log.appendChild(item);
        }
    } catch (error) {
        harness.errors.push(`harness: ${error && error.stack ? error.stack : error}`);
    }
    await fetch("/__results", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scenarios: results, pageErrors: harness.errors })
    });
}

run();
