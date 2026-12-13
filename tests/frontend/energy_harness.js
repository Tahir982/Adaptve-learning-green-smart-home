// Test only: browser scenarios for the Energy Analytics view (Tasks 15F-D to 15F-G).
//
// Each scenario loads the real dashboard (index.html and js/app.js) in an
// iframe. fetch_stub.js routes the dashboard's fetch calls to FakeBackend
// below, which answers with real backend responses (made by the pytest
// module with TestClient) and records every call. Results are posted to
// the pytest server at /__results.
"use strict";

const APP_URL = "/dashboard/frontend/__harness_index.html";
const API_ORIGIN = "http://127.0.0.1:8000";
const STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
const ROOM_1 = "sim-room-01";      // fresh simulated readings
const ROOM_2 = "sim-room-02";      // readings 3 hours old; name contains HTML
const EMPTY = "sim-empty-01";      // registered, no readings
const SAVINGS_PATH = "/api/v1/energy/savings-simulation";
const ENERGY_PATHS = ["/api/v1/energy/summary", "/api/v1/energy/history", "/api/v1/energy/recommendations", SAVINGS_PATH];
const DASH = "\u2014";
const KPI_IDS = ["kpiCurrentPower", "kpiEnergy", "kpiCoverage", "kpiSource"];

let FX = null;
const harness = window.__harness = { backend: null, errors: [] };
harness.fetch = (win, url, init) => harness.backend.fetch(win, url, init);
harness.pageError = message => harness.errors.push(message);

const clone = value => JSON.parse(JSON.stringify(value));
const ok = body => ({ status: 200, body });
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

async function settle(rounds = 12) {
    for (let i = 0; i < rounds; i += 1) await wait(0);
}

// ---------- Fake backend ----------

class FakeBackend {
    constructor() {
        this.calls = [];
        this.routes = new Map();
        this.held = [];
        this.holding = false;     // hold /api/v1 responses until release()
        this.ignoreAbort = false; // behave like a browser without AbortController
        this.route("/health", ok({ status: "healthy" }));
        this.route("/api/v1/devices", () => ok(FX.devices.body));
        for (const path of ENERGY_PATHS) {
            const name = path.split("/").pop();
            this.route(path, call => {
                const id = call.params.device_id;
                const device = FX.energy[id] || FX.summary_devices[id];
                if (!device) return FX.errors["404"];
                // Other simulation lengths: real responses for a few devices.
                if (path === SAVINGS_PATH && call.params.duration_minutes !== "60") {
                    const other = (FX.savings_lengths[id] || {})[call.params.duration_minutes];
                    return other ? ok(other.body) : { status: 500, body: { detail: "No fixture for this length." } };
                }
                return ok(device[name].body);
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
            body: init.body === undefined ? null : JSON.parse(init.body),
            signalled: Boolean(init.signal),
            aborted: false,
            answered: false
        };
        this.calls.push(call);

        return new Promise((resolve, reject) => {
            const abortError = () => new win.DOMException("The operation was aborted.", "AbortError");
            const deliver = spec => {
                if (call.aborted || call.answered) return;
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
            if (init.signal && !this.ignoreAbort) {
                if (init.signal.aborted) {
                    call.aborted = true;
                    reject(abortError());
                    return;
                }
                init.signal.addEventListener("abort", () => {
                    if (call.answered) return;
                    call.aborted = true;
                    reject(abortError());
                });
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

    energyCalls(deviceId) {
        return this.calls.filter(call => ENERGY_PATHS.includes(call.path)
            && (deviceId === undefined || call.params.device_id === deviceId));
    }

    deviceCalls() {
        return this.calls.filter(call => call.path === "/api/v1/devices");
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

async function navigate(win, hash) {
    win.location.hash = hash;
    await settle();
}

async function chooseDevice(win, deviceId) {
    const select = win.document.getElementById("analyticsDevice");
    select.value = deviceId;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    await settle();
}

async function clickRefresh(win) {
    win.document.getElementById("analyticsRefresh").click();
    await settle();
}

function ui(win) {
    const doc = win.document;
    const select = doc.getElementById("analyticsDevice");
    const refresh = doc.getElementById("analyticsRefresh");
    const lastUpdate = doc.getElementById("analyticsLastUpdate");
    return {
        view: doc.getElementById("analyticsView").hidden ? "overview" : "energy",
        state: doc.getElementById("analyticsStatus").dataset.state,
        message: doc.getElementById("analyticsFreshness").textContent.trim(),
        source: doc.getElementById("analyticsSource").textContent.trim(),
        lastUpdate: lastUpdate.hidden ? null : lastUpdate.textContent.trim(),
        options: [...select.options].map(option => option.textContent),
        values: [...select.options].map(option => option.value),
        selected: select.value,
        selectDisabled: select.disabled,
        refreshDisabled: refresh.disabled,
        refreshBusy: refresh.getAttribute("aria-busy") === "true",
        period: [...doc.getElementById("analyticsPeriod").options].map(option => option.value),
        kpis: KPI_IDS.map(id => doc.getElementById(`${id}Value`).textContent),
        kpi: Object.fromEntries(KPI_IDS.map(id => {
            const unit = doc.getElementById(`${id}Unit`);
            return [id, {
                state: doc.getElementById(id).dataset.state,
                value: doc.getElementById(`${id}Value`).textContent,
                unit: unit && !unit.hidden ? unit.textContent : "",
                meta: doc.getElementById(`${id}Meta`).textContent
            }];
        })),
        comparison: Object.fromEntries([["Fan", "comparisonFan"], ["LED", "comparisonLed"]].map(([name, prefix]) => {
            const data = doc.getElementById(`${prefix}Data`);
            const bar = data.querySelector(".energy-bar");
            const fill = data.querySelector(".energy-bar-fill");
            const facts = {};
            data.querySelectorAll(".comparison-facts > div").forEach(row => {
                facts[row.querySelector("dt").textContent] = row.querySelector("dd").textContent;
            });
            return [name, {
                shown: !data.hidden,
                placeholder: !doc.getElementById(`${prefix}Body`).hidden,
                value: data.querySelector(".comparison-value") ? data.querySelector(".comparison-value").textContent : null,
                unit: data.querySelector(".comparison-energy .unit") ? data.querySelector(".comparison-energy .unit").textContent : null,
                bar: bar ? { unmeasured: bar.classList.contains("is-unmeasured"), width: fill ? fill.style.width : null } : null,
                facts
            }];
        })),
        outdated: doc.getElementById("analyticsOutdated").hidden ? null : doc.getElementById("analyticsOutdated").textContent,
        outdatedSections: ["analyticsKpis", "analyticsComparison"].map(id => doc.getElementById(id).dataset.outdated || null),
        toasts: [...doc.querySelectorAll(".toast")].map(toast => toast.textContent.trim())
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
    t.has = (text, part, label) => {
        t.checks += 1;
        if (typeof text !== "string" || !text.includes(part)) {
            t.failures.push(`${label}: ${JSON.stringify(part)} not in ${JSON.stringify(text)}`);
        }
    };
    return t;
}

function expectEnergyCalls(t, calls, deviceId, label) {
    t.eq(calls.map(call => call.path), ENERGY_PATHS, `${label}: energy endpoints`);
    t.eq(calls.map(call => call.params), [
        { device_id: deviceId },
        { device_id: deviceId, bucket: "1h" },
        { device_id: deviceId },
        { device_id: deviceId, duration_minutes: "60" }
    ], `${label}: query parameters (24-hour default period, 60-minute simulation)`);
    t.ok(calls.every(call => call.method === "GET" && call.body === null), `${label}: GET without a body`);
    t.ok(calls.every(call => call.origin === API_ORIGIN), `${label}: sent to ${API_ORIGIN}`);
    t.ok(calls.every(call => call.signalled), `${label}: cancellable (AbortSignal)`);
}

function expectPlaceholders(t, state, label) {
    t.eq(state.kpis, [DASH, DASH, DASH, DASH], `${label}: KPI values stay placeholders`);
}

const devicesWith = items => {
    const body = clone(FX.devices.body);
    body.items = items;
    body.pagination.returned = items.length;
    body.pagination.total = items.length;
    return body;
};

// ---------- Scenarios ----------

const SCENARIOS = {};

SCENARIOS.overview_default_sends_no_energy_requests = async t => {
    const win = await openApp("");
    await wait(100);
    t.eq(harness.backend.apiCalls().length, 0, "no /api/v1 request on the Overview");
    const state = ui(win);
    t.eq(state.view, "overview", "Overview shown");
    t.ok(state.refreshDisabled, "Refresh disabled before the view is opened");
    t.eq(harness.backend.calls.map(call => call.path), ["/health"], "only the existing health check");
};

SCENARIOS.overview_navigation_sends_no_energy_requests = async t => {
    const win = await openApp("#overview");
    await navigate(win, "#unknown");
    await navigate(win, "#overview");
    win.loadEnergyAnalytics(true, true); // even a direct call does nothing
    win.onEnergyRefresh();
    await settle();
    t.eq(harness.backend.apiCalls().length, 0, "no /api/v1 request while the Overview is active");
};

SCENARIOS.device_list_success = async t => {
    const win = await openApp("#energy");
    const devices = harness.backend.deviceCalls();
    t.eq(devices.length, 1, "one device request");
    t.eq(devices[0].params, { limit: "1000" }, "device query");
    t.eq(devices[0].method, "GET", "device request is GET");
    t.eq(devices[0].origin, API_ORIGIN, "device request origin");
    const state = ui(win);
    t.eq(state.values, [EMPTY, ROOM_1, ROOM_2], "options are the returned device IDs, in order");
    t.eq(state.options.slice(0, 2), ["Empty device (sim-empty-01)", "Simulated room (sim-room-01)"], "labels from returned names");
    t.eq(state.selected, EMPTY, "first device selected when nothing is saved");
    t.ok(!state.selectDisabled, "device selector enabled");
    t.ok(!state.refreshDisabled && !state.refreshBusy, "Refresh enabled after loading");
    expectEnergyCalls(t, harness.backend.energyCalls(), EMPTY, "first device");
    t.eq(localStorage.getItem(STORAGE_KEY), null, "an automatic choice is not saved");
    t.ok(!/connected|online|live/i.test(state.message), "no connected or live claim");
};

SCENARIOS.device_names_are_shown_as_text = async t => {
    const win = await openApp("#energy");
    const state = ui(win);
    t.eq(state.options[2], 'Room <b>two</b> <img src="x" onerror="window.__xss=1"> (sim-room-02)', "name shown literally");
    t.eq(win.document.querySelectorAll("#analyticsDevice img, #analyticsDevice b").length, 0, "no elements created from the name");
    await wait(50);
    t.eq(win.__xss, undefined, "no script from the name ran");
};

SCENARIOS.empty_device_list = async t => {
    harness.backend.route("/api/v1/devices", ok(devicesWith([])));
    const win = await openApp("#energy");
    const state = ui(win);
    t.eq(state.state, "empty", "empty state");
    t.has(state.message, "No devices are registered yet.", "empty message");
    t.eq(state.options, ["No devices registered"], "selector says no devices");
    t.eq(state.values, [""], "no invented device ID");
    t.ok(state.selectDisabled, "selector disabled");
    t.ok(!state.refreshDisabled, "Refresh available");
    t.eq(harness.backend.energyCalls().length, 0, "no energy request without a device");
    t.eq(state.source, "Source: not loaded", "source not claimed");
};

SCENARIOS.malformed_device_responses = async t => {
    const device = clone(FX.devices.body.items[1]);
    const variants = {
        "not JSON": { status: 200, raw: "<html>proxy page</html>" },
        "empty body": { status: 200, raw: "" },
        "JSON null": { status: 200, raw: "null" },
        "an array": ok([device]),
        "success false": ok({ ...devicesWith([device]), success: false }),
        "items missing": ok({ success: true, pagination: FX.devices.body.pagination }),
        "items not a list": ok({ ...devicesWith([]), items: { device } }),
        "pagination missing": ok({ success: true, items: [device] }),
        "device_id missing": ok(devicesWith([{ ...device, device_id: undefined }])),
        "device_id invalid": ok(devicesWith([{ ...device, device_id: "bad id!" }])),
        "device_id duplicated": ok(devicesWith([device, device])),
        "name not text": ok(devicesWith([{ ...device, name: 42 }])),
        "item null": ok(devicesWith([null]))
    };
    for (const [label, spec] of Object.entries(variants)) {
        harness.backend = new FakeBackend().route("/api/v1/devices", spec);
        const win = await openApp("#energy");
        const state = ui(win);
        t.eq(state.state, "error", `${label}: error state`);
        t.has(state.message, "unexpected format", `${label}: message`);
        t.eq(state.values, [""], `${label}: no device used`);
        t.ok(state.selectDisabled, `${label}: selector disabled`);
        t.ok(!state.refreshDisabled, `${label}: Refresh available`);
        t.eq(harness.backend.energyCalls().length, 0, `${label}: no energy request`);
    }
};

SCENARIOS.saved_device_valid = async t => {
    const win = await openApp("#energy", { saved: ROOM_2 });
    t.eq(ui(win).selected, ROOM_2, "saved device selected");
    expectEnergyCalls(t, harness.backend.energyCalls(), ROOM_2, "saved device");
    t.eq(localStorage.getItem(STORAGE_KEY), ROOM_2, "saved device kept");
};

SCENARIOS.saved_device_invalid = async t => {
    const win = await openApp("#energy", { saved: "removed-device" });
    const state = ui(win);
    t.eq(state.selected, EMPTY, "falls back to the first returned device");
    t.has(state.message, "Device removed-device is no longer registered.", "explains the change");
    t.eq(localStorage.getItem(STORAGE_KEY), null, "stale saved device forgotten");
    t.eq(harness.backend.calls.filter(call => call.params.device_id === "removed-device").length, 0,
        "removed device never requested");
    expectEnergyCalls(t, harness.backend.energyCalls(), EMPTY, "fallback device");
};

SCENARIOS.saved_device_id_rejected_before_use = async t => {
    const win = await openApp("#energy", { saved: "../bad id" });
    t.eq(ui(win).selected, EMPTY, "invalid saved value ignored");
    t.eq(localStorage.getItem(STORAGE_KEY), null, "invalid saved value removed");
    t.ok(harness.backend.calls.every(call => !JSON.stringify(call.params).includes("bad id")), "never sent");
};

SCENARIOS.storage_holds_only_the_device_id = async t => {
    const win = await openApp("#energy");
    await chooseDevice(win, ROOM_1);
    t.eq(localStorage.length, 1, "one storage entry");
    t.eq(localStorage.getItem(STORAGE_KEY), ROOM_1, "only the device ID is stored");
};

SCENARIOS.device_selection_change = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    t.eq(ui(win).state, "ready", "first device loaded");
    const before = harness.backend.calls.length;
    await chooseDevice(win, ROOM_2);
    const state = ui(win);
    t.eq(state.selected, ROOM_2, "selection updated");
    expectEnergyCalls(t, harness.backend.calls.slice(before), ROOM_2, "after the change");
    t.eq(harness.backend.deviceCalls().length, 1, "device list not reloaded");
    t.eq(localStorage.getItem(STORAGE_KEY), ROOM_2, "selection saved");
    t.has(state.message, ROOM_2, "status is for the new device");
    t.eq(appState(win, "energyAnalytics.loadedDeviceId"), ROOM_2, "data kept for the new device");
};

SCENARIOS.energy_requests_success = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    expectEnergyCalls(t, harness.backend.energyCalls(), ROOM_1, "selected device");
    t.ok(harness.backend.energyCalls().every(call => !call.paramNames.some(name =>
        ["start_time", "end_time", "limit", "offset"].includes(name))), "no period or paging override");
    const state = ui(win);
    t.eq(state.state, "ready", "ready state");
    t.has(state.message, "Energy data received for sim-room-01.", "status message");
    t.has(state.message, "Newest stored reading:", "newest reading from the response");
    t.ok(!state.message.includes("not displayed"), "no 'not displayed' note any more");
    t.eq(state.source, "Source: simulated", "source label from the summary");
    t.ok(/^Last successful update: \d\d:\d\d:\d\d \(time this page received the data\)$/.test(state.lastUpdate || ""),
        `last update labelled: ${state.lastUpdate}`);
    t.eq(state.kpi.kpiCurrentPower.value, "57.0", "figures filled from the summary");
    t.eq(state.period, ["24h"], "only the 24-hour period");
    const data = appState(win, "energyAnalytics.data");
    t.eq(Object.keys(data), ["summary", "history", "recommendations", "savings"], "all four responses kept in memory");
    t.eq(data.history.filters.bucket, "1h", "hourly history");
    t.eq(data.recommendations.automatic_control, false, "no automatic control");
};

SCENARIOS.device_without_readings = async t => {
    const win = await openApp("#energy", { saved: EMPTY });
    const state = ui(win);
    t.eq(state.state, "empty", "empty state");
    t.eq(state.message, "No Fan or LED readings are stored for sim-empty-01 in the last 24 hours.", "message");
    t.eq(state.source, "Source: no readings", "source");
    t.eq([state.kpi.kpiCurrentPower.value, state.kpi.kpiEnergy.value], [DASH, DASH], "no invented power or energy");
};

SCENARIOS.device_with_stale_telemetry = async t => {
    const win = await openApp("#energy", { saved: ROOM_2 });
    const state = ui(win);
    t.eq(state.state, "stale", "stale state");
    t.has(state.message, "No recent readings for sim-room-02.", "message");
    t.has(state.message, "(3 h old)", "age from the response");
    t.ok(state.lastUpdate !== null, "load time still shown");
};

async function failOne(t, path, spec, expected) {
    harness.backend = new FakeBackend().route(path, spec);
    const win = await openApp("#energy", { saved: ROOM_1 });
    const state = ui(win);
    t.eq(state.state, "error", "error state");
    t.eq(state.message, expected, "names the failed request");
    t.eq(state.lastUpdate, null, "no update time claimed");
    t.eq(state.source, "Source: not loaded", "no source claimed");
    t.ok(!state.refreshDisabled, "Refresh available");
    t.eq(appState(win, "energyAnalytics.data"), null, "no partial data kept");
    if (path === "/api/v1/energy/summary") {
        expectPlaceholders(t, state, "after a summary failure");
    } else {
        // Task 15F-E: the figures need only the summary.
        t.ok(state.kpis.every(value => value !== DASH), "figures from the valid summary still shown");
    }
}

SCENARIOS.summary_request_fails = t => failOne(t, "/api/v1/energy/summary",
    { status: 500, body: { detail: "Energy query failed." } },
    "Could not load energy summary (HTTP 500). Use Refresh to try again.");

SCENARIOS.history_request_fails = t => failOne(t, "/api/v1/energy/history",
    () => FX.errors["503"],
    "Could not load energy history (database unavailable, HTTP 503). Use Refresh to try again.");

SCENARIOS.recommendations_request_fails = t => failOne(t, "/api/v1/energy/recommendations",
    { network: true },
    "Could not load recommendations (backend not reachable). Use Refresh to try again.");

SCENARIOS.malformed_energy_response = async t => {
    const broken = clone(FX.energy[ROOM_1].summary.body);
    delete broken.appliances.LED;
    await failOne(t, "/api/v1/energy/summary", ok(broken),
        "Could not load energy summary (unexpected format). Use Refresh to try again.");
    await failOne(t, "/api/v1/energy/history", { status: 200, raw: "{not json" },
        "Could not load energy history (unexpected format). Use Refresh to try again.");
    const wrongBucket = clone(FX.energy[ROOM_1].history.body);
    wrongBucket.filters.bucket = "1d";
    await failOne(t, "/api/v1/energy/history", ok(wrongBucket),
        "Could not load energy history (unexpected format). Use Refresh to try again.");
    const control = clone(FX.energy[ROOM_1].recommendations.body);
    control.automatic_control = true;
    await failOne(t, "/api/v1/energy/recommendations", ok(control),
        "Could not load recommendations (unexpected format). Use Refresh to try again.");
};

SCENARIOS.response_for_another_device_rejected = t => failOne(t, "/api/v1/energy/summary",
    ok(FX.energy[ROOM_2].summary.body),
    "Could not load energy summary (unexpected format). Use Refresh to try again.");

async function failAll(t, spec, options = {}) {
    if (options.devices) harness.backend.route("/api/v1/devices", spec);
    for (const path of ENERGY_PATHS) harness.backend.route(path, spec);
    const win = await openApp("#energy", { saved: ROOM_1 });
    return ui(win);
}

SCENARIOS.http_403_access_denied = async t => {
    let state = await failAll(t, FX.errors["403"], { devices: true });
    t.eq(state.state, "error", "devices: error state");
    t.eq(state.message, "Access denied (HTTP 403): the energy endpoints answer only on the computer running the backend.", "devices: message");
    t.eq(harness.backend.energyCalls().length, 0, "devices: stops before energy requests");
    harness.backend = new FakeBackend();
    state = await failAll(t, FX.errors["403"]);
    t.eq(state.message, "Access denied (HTTP 403): the energy endpoints answer only on the computer running the backend.", "energy: message");
};

SCENARIOS.http_404_device_not_found = async t => {
    const state = await failAll(t, FX.errors["404"]);
    t.eq(state.state, "error", "error state");
    t.eq(state.message, "Device sim-room-01 was not found (HTTP 404). Use Refresh to reload the device list.", "message");
};

SCENARIOS.http_422_invalid_request = async t => {
    const state = await failAll(t, FX.errors["422"]);
    t.eq(state.message, "The backend rejected the request as invalid (HTTP 422).", "message");
};

SCENARIOS.http_422_too_many_readings = async t => {
    const state = await failAll(t, FX.errors["422_too_many"]);
    t.eq(state.state, "error", "error state");
    t.has(state.message, "The last 24 hours contain too many readings to process in one request (HTTP 422).", "message");
    t.has(state.message, "at most 5 can be processed in one request. Request a shorter period.", "backend explanation kept");
};

SCENARIOS.http_503_database_unavailable = async t => {
    const state = await failAll(t, FX.errors["503"], { devices: true });
    t.eq(state.message, "The database is unavailable (HTTP 503). Try again later with Refresh.", "message");
    t.ok(!/offline/i.test(state.message), "not called offline");
};

SCENARIOS.unexpected_http_status = async t => {
    const state = await failAll(t, { status: 502, raw: "Bad gateway" }, { devices: true });
    t.eq(state.message, "Unexpected response from the backend (HTTP 502).", "message");
};

SCENARIOS.backend_unreachable = async t => {
    const state = await failAll(t, { network: true }, { devices: true });
    t.eq(state.state, "error", "error state");
    t.eq(state.message, "The backend at http://127.0.0.1:8000 could not be reached. Check that it is running, then use Refresh.", "message");
};

SCENARIOS.devices_request_fails = async t => {
    const state = await failAll(t, FX.errors["503"], { devices: true });
    t.eq(state.values, [""], "no device listed");
    t.eq(state.options, ["No device loaded"], "selector placeholder kept");
    t.ok(state.selectDisabled, "selector disabled");
    t.eq(harness.backend.energyCalls().length, 0, "no energy request");
    t.eq(localStorage.getItem(STORAGE_KEY), ROOM_1, "saved choice kept for later");
};

SCENARIOS.manual_refresh = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    const before = harness.backend.calls.length;
    harness.backend.holding = true;
    win.document.getElementById("analyticsRefresh").click();
    await settle();
    let state = ui(win);
    t.ok(state.refreshDisabled && state.refreshBusy, "Refresh busy while loading");
    t.eq(state.state, "loading", "loading state");
    t.has(state.message, "Loading registered devices", "loading message");
    await harness.backend.release();
    state = ui(win);
    t.has(state.message, "Loading energy data for sim-room-01", "loads the device's data next");
    await harness.backend.release();
    const calls = harness.backend.calls.slice(before);
    t.eq(calls.map(call => call.path), ["/api/v1/devices", ...ENERGY_PATHS], "devices, then energy");
    expectEnergyCalls(t, calls.slice(1), ROOM_1, "refresh");
    state = ui(win);
    t.eq(state.state, "ready", "ready again");
    t.ok(!state.refreshBusy && !state.refreshDisabled, "Refresh available again");
    t.ok(state.toasts.includes("Energy data refreshed for sim-room-01."), `success notification: ${state.toasts}`);
};

SCENARIOS.refresh_failure_keeps_last_update_as_stale = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    const firstUpdate = ui(win).lastUpdate;
    harness.backend.route("/api/v1/energy/summary", () => FX.errors["503"]);
    await clickRefresh(win);
    const state = ui(win);
    t.eq(state.state, "stale", "stale state");
    t.has(state.message, "The status shown is from the last successful update.", "explains stale status");
    t.eq(state.lastUpdate, firstUpdate, "earlier update time kept, not renewed");
    t.eq(state.source, "Source: simulated", "earlier source kept");
    t.ok(state.toasts.some(text => text.startsWith("Refresh failed:")), "error notification");
};

SCENARIOS.no_refetch_when_returning_to_view = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    const count = harness.backend.calls.length;
    await navigate(win, "#overview");
    await navigate(win, "#energy");
    await navigate(win, "#overview");
    await navigate(win, "#energy");
    t.eq(harness.backend.calls.length, count, "no new request");
    t.eq(ui(win).state, "ready", "still ready");
};

SCENARIOS.no_automatic_polling = async t => {
    const win = await openApp("#energy", { saved: ROOM_1 });
    const count = harness.backend.calls.length;
    await wait(2500);
    t.eq(harness.backend.calls.length, count, "no request without a user action");
    await navigate(win, "#overview");
    await wait(500);
    t.eq(harness.backend.calls.length, count, "none on the Overview either");
};

SCENARIOS.duplicate_refresh_prevented = async t => {
    harness.backend.holding = true;
    const win = await openApp("#energy", { saved: ROOM_1 });
    t.eq(harness.backend.deviceCalls().length, 1, "one device request in flight");
    for (let i = 0; i < 3; i += 1) {
        win.document.getElementById("analyticsRefresh").click();
        win.onEnergyRefresh();
        win.dispatchEvent(new win.HashChangeEvent("hashchange"));
    }
    await settle();
    t.eq(harness.backend.deviceCalls().length, 1, "repeated Refresh and view events add nothing");
    await harness.backend.release();
    win.onEnergyRefresh();
    win.dispatchEvent(new win.HashChangeEvent("hashchange"));
    await settle();
    t.eq(harness.backend.energyCalls().length, ENERGY_PATHS.length, "one set of energy requests");
    await harness.backend.release();
    t.eq(harness.backend.apiCalls().length, ENERGY_PATHS.length + 1, "device list and one set of energy requests");
    t.eq(ui(win).state, "ready", "completed");
};

async function staleAfterChange(t, ignoreAbort) {
    harness.backend.holding = true;
    harness.backend.ignoreAbort = ignoreAbort;
    const win = await openApp("#energy", { saved: ROOM_1 });
    await harness.backend.release(); // device list
    const first = harness.backend.energyCalls(ROOM_1);
    t.eq(first.length, ENERGY_PATHS.length, "first device requests pending");
    await chooseDevice(win, ROOM_2);
    if (!ignoreAbort) t.ok(first.every(call => call.aborted), "earlier requests aborted");
    await harness.backend.release(call => call.params.device_id === ROOM_2);
    await harness.backend.release(call => call.params.device_id === ROOM_1); // late answers
    const state = ui(win);
    t.eq(state.selected, ROOM_2, "latest selection kept");
    t.has(state.message, "No recent readings for sim-room-02.", "status from the latest selection");
    t.eq(appState(win, "energyAnalytics.loadedDeviceId"), ROOM_2, "late answers ignored");
    t.eq(appState(win, "energyAnalytics.data.summary.device_id"), ROOM_2, "data from the latest selection");
}

SCENARIOS.stale_response_ignored_after_device_change = async t => {
    await staleAfterChange(t, false);
    harness.backend = new FakeBackend();
    await staleAfterChange(t, true); // even if aborting had no effect
};

SCENARIOS.navigation_away_aborts_pending_requests = async t => {
    harness.backend.holding = true;
    const win = await openApp("#energy", { saved: ROOM_1 });
    await harness.backend.release();
    const pending = harness.backend.energyCalls();
    await navigate(win, "#overview");
    t.ok(pending.length === ENERGY_PATHS.length && pending.every(call => call.aborted), "pending requests aborted");
    let state = ui(win);
    t.eq(state.state, "idle", "no loading state left behind");
    t.has(state.message, "Loading stopped when you left this view.", "explains the stop");
    t.ok(!state.refreshBusy, "Refresh not left busy");
    await harness.backend.release();
    t.eq(ui(win).state, "idle", "late answers change nothing");
    await navigate(win, "#energy");
    const resumed = harness.backend.energyCalls().slice(ENERGY_PATHS.length);
    expectEnergyCalls(t, resumed, ROOM_1, "resumed on return");
    t.eq(harness.backend.deviceCalls().length, 1, "device list not requested again");
    await harness.backend.release();
    state = ui(win);
    t.eq(state.state, "ready", "completed after returning");
};

SCENARIOS.navigation_during_device_discovery = async t => {
    harness.backend.holding = true;
    const win = await openApp("#energy", { saved: ROOM_1 });
    const first = harness.backend.deviceCalls()[0];
    await navigate(win, "#overview");
    t.ok(first.aborted, "device request aborted");
    await navigate(win, "#energy");
    t.eq(harness.backend.deviceCalls().length, 2, "device list requested again (it never loaded)");
    await harness.backend.release();
    await harness.backend.release();
    t.eq(ui(win).state, "ready", "completed");
    t.eq(harness.backend.energyCalls().length, ENERGY_PATHS.length, "one set of energy requests");
};

SCENARIOS.failed_load_waits_for_manual_refresh = async t => {
    harness.backend.route("/api/v1/devices", { network: true });
    const win = await openApp("#energy", { saved: ROOM_1 });
    t.eq(ui(win).state, "error", "failed");
    await navigate(win, "#overview");
    await navigate(win, "#energy");
    t.eq(harness.backend.deviceCalls().length, 1, "no automatic retry");
    harness.backend.route("/api/v1/devices", () => ok(FX.devices.body));
    await clickRefresh(win);
    t.eq(harness.backend.deviceCalls().length, 2, "Refresh retries");
    t.eq(ui(win).state, "ready", "recovered");
};

SCENARIOS.overview_demo_requests_unchanged = async t => {
    // Real responses for the anomaly demo; the other two demos get 404
    // and show their usual error, as without a backend.
    harness.backend.route("/api/anomaly/demo/predict", call => ok(FX.anomaly_demo[call.body.appliance]));
    const win = await openApp("");
    win.document.getElementById("runAllButton").click();
    const posts = () => harness.backend.calls.filter(call => call.method === "POST");
    for (let waited = 0; posts().length < 4 && waited < 5000; waited += 50) await wait(50);
    await waitForButton(win, "runAllButton");
    t.ok(true, "demonstrations finished");
    return checkDemoPosts(t, win, posts());
};

async function waitForButton(win, id) {
    const button = win.document.getElementById(id);
    for (let waited = 0; button.disabled && waited < 5000; waited += 50) await wait(50);
}

function checkDemoPosts(t, win, posts) {
    t.eq(posts.map(call => call.path), [
        "/api/occupancy/predict",
        "/api/energy/predict",
        "/api/anomaly/demo/predict",
        "/api/anomaly/demo/predict"
    ], "the same three demonstrations");
    t.eq(posts[0].body, appState(win, "OCCUPANCY_DEMO_INPUT"), "occupancy input unchanged");
    t.eq(posts[1].body, appState(win, "ENERGY_DEMO_INPUT"), "energy input unchanged");
    t.eq(posts.slice(2).map(call => call.body), [
        { appliance: "Fan", power_w: 85, state: 1 },
        { appliance: "LED", power_w: 15, state: 1 }
    ], "anomaly demo readings unchanged");
    t.eq(harness.backend.apiCalls().length, 0, "no /api/v1 request");
    const doc = win.document;
    t.eq(doc.getElementById("applianceCard").dataset.state, "success", "anomaly card shows the real result");
    t.eq(doc.getElementById("occupancyCard").dataset.state, "error", "failed demo shows its usual error");
}

// ---------- Task 15F-E: figures and Fan/LED comparison ----------

const summaryOf = id => (FX.energy[id] || FX.summary_devices[id]).summary.body;
const wh1 = value => value.toFixed(1);
const kwh3 = value => value.toFixed(3);
const pct1 = value => value.toFixed(1);

async function openDevice(id, options = {}) {
    harness.backend.route("/api/v1/devices", () => ok(FX.devices_all.body));
    return openApp("#energy", { saved: id, ...options });
}

function barWidth(part, largest) {
    const share = largest > 0 ? part / largest : 0;
    return `${share > 0 ? Math.max(share * 100, 1) : 0}%`;
}

SCENARIOS.kpis_from_real_summary = async t => {
    const win = await openDevice(ROOM_1);
    const summary = summaryOf(ROOM_1);
    const { kpi } = ui(win);
    t.eq(kpi.kpiCurrentPower.state, "ready", "current power available");
    t.eq([kpi.kpiCurrentPower.value, kpi.kpiCurrentPower.unit], ["57.0", "W"], "Fan 45 W + LED 12 W");
    t.has(kpi.kpiCurrentPower.meta, "Fan 45.0 W + LED 12.0 W, readings at most 60 s old.", "power breakdown");
    t.eq([kpi.kpiEnergy.value, kpi.kpiEnergy.unit], [wh1(summary.combined.energy_wh), "Wh"], "combined energy from the API");
    t.has(kpi.kpiEnergy.meta, "Fan + LED, rolling 24 hours to ", "labelled as a rolling 24-hour period");
    t.ok(!/today/i.test(JSON.stringify(kpi)), "never called today");
    t.eq(kpi.kpiCoverage.value, pct1(summary.combined.lowest_coverage_percent), "lowest coverage from the API");
    t.eq(kpi.kpiSource.value, "Simulated", "source");
    t.eq(kpi.kpiSource.meta, "Simulated readings, not hardware measurements.", "simulated data identified");
};

SCENARIOS.fan_and_led_energy_values = async t => {
    const win = await openDevice(ROOM_1);
    const { Fan, LED } = summaryOf(ROOM_1).appliances;
    const { comparison } = ui(win);
    t.ok(comparison.Fan.shown && comparison.LED.shown, "comparison shown");
    t.ok(!comparison.Fan.placeholder && !comparison.LED.placeholder, "placeholders hidden");
    t.eq([comparison.Fan.value, comparison.Fan.unit], [wh1(Fan.energy_wh), "Wh"], "Fan energy");
    t.eq([comparison.LED.value, comparison.LED.unit], [wh1(LED.energy_wh), "Wh"], "LED energy");
    const largest = Math.max(Fan.energy_wh, LED.energy_wh);
    const close = (actual, expected, label) => t.ok(
        Math.abs(parseFloat(actual) - parseFloat(expected)) < 0.01, `${label}: ${actual} vs ${expected}`);
    close(comparison.Fan.bar.width, barWidth(Fan.energy_wh, largest), "Fan bar on the shared scale");
    close(comparison.LED.bar.width, barWidth(LED.energy_wh, largest), "LED bar on the shared scale");
    t.ok(parseFloat(comparison.LED.bar.width) < parseFloat(comparison.Fan.bar.width), "LED bar shorter than Fan");
    t.eq(comparison.Fan.facts["Current power"], "45.0 W", "Fan current power");
    t.eq(comparison.LED.facts["Current power"], "12.0 W", "LED current power");
    t.eq(comparison.Fan.facts.Coverage, `${pct1(Fan.coverage_percent)} %`, "Fan coverage");
    t.eq(comparison.Fan.facts["Average while measured"], `${Fan.average_power_w.toFixed(1)} W`, "Fan average power");
    t.eq(comparison.LED.facts.Source, "Simulated", "LED source");
    t.eq(comparison.Fan.facts["Readings in period"], String(Fan.readings_in_period), "reading count");
    t.has(comparison.Fan.facts["Latest reading"], "ON, 45.0 W, ", "latest reading");
};

SCENARIOS.combined_energy_in_kwh = async t => {
    const win = await openDevice("sim-full-day");
    const summary = summaryOf("sim-full-day");
    const { kpi, comparison } = ui(win);
    t.eq([kpi.kpiEnergy.value, kpi.kpiEnergy.unit], [kwh3(summary.combined.energy_kwh), "kWh"], "combined energy_kwh");
    t.eq([comparison.Fan.value, comparison.Fan.unit], [kwh3(summary.appliances.Fan.energy_kwh), "kWh"], "Fan in the same unit");
    t.eq([comparison.LED.value, comparison.LED.unit], [kwh3(summary.appliances.LED.energy_kwh), "kWh"], "LED in the same unit");
    t.eq(kpi.kpiEnergy.state, "ready", "both appliances measured");
    const lowest = summary.combined.lowest_coverage_percent;
    t.ok(lowest < 100 && lowest > 99.95, `coverage just below 100 (${lowest})`);
    t.eq(kpi.kpiCoverage.value, "> 99.9", "not rounded up to 100");
    t.eq(kpi.kpiCoverage.state, "partial", "still partial");
};

SCENARIOS.current_power_requires_both_appliances = async t => {
    const win = await openDevice("sim-led-stale");
    const { kpi, comparison } = ui(win);
    t.eq(kpi.kpiCurrentPower.value, DASH, "no total from one appliance");
    t.eq(kpi.kpiCurrentPower.state, "unavailable", "marked unavailable");
    t.eq(kpi.kpiCurrentPower.meta, "Total not available. Fan 45.0 W; LED: no reading in the last 60 s.", "Fan value kept");
    t.eq(comparison.Fan.facts["Current power"], "45.0 W", "Fan current power kept");
    t.eq(comparison.LED.facts["Current power"], "No reading in the last 60 s", "LED shown as unavailable");
};

SCENARIOS.null_current_power = async t => {
    const win = await openDevice(ROOM_2);
    const { kpi, comparison } = ui(win);
    t.eq(kpi.kpiCurrentPower.value, DASH, "no current power");
    t.eq(kpi.kpiCurrentPower.meta,
        "Total not available. Fan: no reading in the last 60 s; LED: no reading in the last 60 s.", "explained");
    t.ok(!JSON.stringify(comparison).includes("0.0 W"), "null never shown as 0 W");
    t.eq(kpi.kpiEnergy.value, wh1(summaryOf(ROOM_2).combined.energy_wh), "energy still shown");
};

SCENARIOS.stale_readings = async t => {
    const win = await openDevice(ROOM_2);
    const state = ui(win);
    t.eq(state.state, "stale", "status marks stale telemetry");
    t.has(state.comparison.Fan.facts["Latest reading"], "3 h old", "latest reading age from the API");
    t.eq(state.outdated, null, "values are current, only the telemetry is old");
};

SCENARIOS.zero_energy = async t => {
    const win = await openDevice("sim-led-off");
    const { Fan, LED } = summaryOf("sim-led-off").appliances;
    const { kpi, comparison } = ui(win);
    t.eq([comparison.LED.value, comparison.LED.unit], ["0.0", "Wh"], "a measured zero is shown as zero");
    t.eq(comparison.LED.bar, { unmeasured: false, width: "0%" }, "empty bar, not 'not measured'");
    t.eq(comparison.Fan.bar.width, "100%", "Fan is the full bar");
    t.eq(comparison.LED.facts["Current power"], "0.0 W", "LED off: 0 W from the API");
    t.has(comparison.LED.facts["Latest reading"], "OFF, 0.0 W", "latest reading OFF");
    t.eq(kpi.kpiCurrentPower.value, "45.0", "total with a 0 W LED");
    t.eq(kpi.kpiEnergy.value, wh1(Fan.energy_wh + LED.energy_wh), "total equals Fan");
};

SCENARIOS.missing_appliance_data = async t => {
    const win = await openDevice("sim-fan-only");
    const { kpi, comparison } = ui(win);
    t.eq(comparison.LED.value, "Not measured", "LED not shown as 0");
    t.eq(comparison.LED.unit, null, "no unit for a missing value");
    t.eq(comparison.LED.bar, { unmeasured: true, width: null }, "hatched bar, no fill");
    t.eq(comparison.LED.facts["Latest reading"], "None stored", "no latest reading");
    t.eq(comparison.LED.facts["Average while measured"], "n/a", "no average");
    t.eq(kpi.kpiEnergy.state, "partial", "total marked partial");
    t.has(kpi.kpiEnergy.meta, "Fan only; LED not measured", "total explains what it covers");
    t.eq(kpi.kpiCoverage.value, "0.0", "lowest coverage is the LED's real 0 %");
    t.eq(kpi.kpiCurrentPower.value, DASH, "no total current power");
};

SCENARIOS.source_labels = async t => {
    let win = await openDevice("sim-esp32-01");
    let state = ui(win);
    t.eq(state.kpi.kpiSource.value, "ESP32", "ESP32 source");
    t.eq(state.kpi.kpiSource.meta, "Readings reported by an ESP32 device.", "no connection claim");
    t.eq(state.source, "Source: ESP32", "status chip");
    t.ok(!/connected|live|online/i.test(JSON.stringify(state.kpi) + JSON.stringify(state.comparison) + state.message),
        "never says connected or live");
    harness.backend = new FakeBackend();
    win = await openDevice("sim-mixed-01");
    state = ui(win);
    t.eq(state.kpi.kpiSource.value, "Mixed", "mixed source");
    t.eq(state.kpi.kpiSource.meta, "Readings from more than one source: esp32, simulated.", "sources listed");
    t.eq(state.comparison.Fan.facts.Source, "Mixed", "appliance source label");
};

SCENARIOS.partial_coverage = async t => {
    const win = await openDevice(ROOM_1);
    const summary = summaryOf(ROOM_1);
    const { kpi } = ui(win);
    t.eq(kpi.kpiCoverage.state, "partial", "below 100 %");
    const unmeasured = Math.max(summary.appliances.Fan.unmeasured_seconds, summary.appliances.LED.unmeasured_seconds);
    t.ok(unmeasured > 23 * 3600, "most of the day unmeasured");
    t.has(kpi.kpiCoverage.meta, "Unmeasured: up to 23 h", "unmeasured time shown");
    t.has(kpi.kpiEnergy.meta, "Measured time only.", "energy says it covers measured time only");
};

SCENARIOS.malformed_summary = async t => {
    const variants = {
        "coverage above 100": body => { body.appliances.Fan.coverage_percent = 150; },
        "negative energy": body => { body.appliances.LED.energy_wh = -1; },
        "measured time missing": body => { delete body.appliances.Fan.measured_seconds; },
        "current power as text": body => { body.appliances.Fan.current_power_w = "45"; },
        "unknown source": body => { body.appliances.Fan.sources = ["solar"]; }
    };
    for (const [label, change] of Object.entries(variants)) {
        const body = clone(summaryOf(ROOM_1));
        change(body);
        harness.backend = new FakeBackend().route("/api/v1/energy/summary", ok(body));
        const win = await openApp("#energy", { saved: ROOM_1 });
        const state = ui(win);
        t.has(state.message, "energy summary (unexpected format)", `${label}: rejected`);
        t.eq(state.kpis, [DASH, DASH, DASH, DASH], `${label}: no figures`);
        t.ok(!state.comparison.Fan.shown && state.comparison.Fan.placeholder, `${label}: comparison placeholder`);
    }
};

SCENARIOS.failed_refresh_keeps_figures_marked_outdated = async t => {
    const win = await openDevice(ROOM_1);
    const before = ui(win);
    harness.backend.route("/api/v1/energy/summary", () => FX.errors["503"]);
    await clickRefresh(win);
    const after = ui(win);
    t.eq(after.kpis, before.kpis, "earlier figures kept, not replaced");
    t.eq(after.comparison.Fan.value, before.comparison.Fan.value, "earlier comparison kept");
    t.has(after.outdated || "", "Out of date: the figures below were received at", "marked out of date");
    t.eq(after.outdatedSections, ["true", "true"], "figures dimmed");
    t.eq(after.state, "stale", "status stale");
    harness.backend.route("/api/v1/energy/summary", call => ok(FX.energy[call.params.device_id].summary.body));
    await clickRefresh(win);
    const recovered = ui(win);
    t.eq(recovered.outdated, null, "out-of-date note removed after a successful refresh");
    t.eq(recovered.outdatedSections, [null, null], "no longer dimmed");
};

SCENARIOS.summary_shown_when_another_request_fails = async t => {
    harness.backend.route("/api/v1/energy/history", () => FX.errors["503"]);
    const win = await openDevice(ROOM_1);
    const state = ui(win);
    t.eq(state.state, "error", "failure reported");
    t.has(state.message, "energy history (database unavailable, HTTP 503)", "names the failed request");
    t.eq(state.kpi.kpiCurrentPower.value, "57.0", "figures from the summary still shown");
    t.eq(state.outdated, null, "figures are current");
};

SCENARIOS.device_change_while_pending = async t => {
    harness.backend.holding = true;
    const win = await openDevice(ROOM_1);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    await chooseDevice(win, "sim-full-day");
    let state = ui(win);
    t.eq(state.kpis, [DASH, DASH, DASH, DASH], "no values while the new device loads");
    t.eq(state.kpi.kpiEnergy.meta, "Loading...", "loading shown");
    t.ok(!state.comparison.Fan.shown, "no comparison while loading");
    await harness.backend.release(call => call.params.device_id === "sim-full-day");
    await harness.backend.release(); // late answers for the first device
    state = ui(win);
    t.eq(state.kpi.kpiEnergy.unit, "kWh", "figures from the latest selection");
    t.eq(state.kpi.kpiEnergy.value, kwh3(summaryOf("sim-full-day").combined.energy_kwh), "late answers ignored");
    harness.backend.holding = false;
    await chooseDevice(win, ROOM_1);
    state = ui(win);
    t.eq(state.kpi.kpiCurrentPower.value, "57.0", "switching back loads that device's figures");
};

SCENARIOS.no_fabricated_zero_values = async t => {
    const win = await openDevice(EMPTY);
    const { kpi, comparison } = ui(win);
    t.eq([kpi.kpiCurrentPower.value, kpi.kpiEnergy.value], [DASH, DASH], "no power or energy invented");
    t.eq(kpi.kpiEnergy.meta.startsWith("No Fan or LED reading in the rolling 24 hours"), true, "explained");
    t.eq([comparison.Fan.value, comparison.LED.value], ["Not measured", "Not measured"], "not shown as 0 Wh");
    t.eq(kpi.kpiSource.value, "No readings", "no source claimed");
    t.ok(!JSON.stringify(comparison).includes("0.0 Wh") && !JSON.stringify(comparison).includes("0.0 W\""),
        "no zero energy or power");
};

SCENARIOS.tiny_values_not_rounded_to_zero = async t => {
    const win = await openDevice("sim-tiny-01");
    const { kpi, comparison } = ui(win);
    t.eq(kpi.kpiEnergy.value, "< 0.1", "tiny total not shown as 0.0");
    t.eq(kpi.kpiCoverage.value, "< 0.1", "tiny coverage not shown as 0.0");
    t.eq([comparison.Fan.value, comparison.LED.value], ["< 0.1", "< 0.1"], "tiny appliance energy");
    t.eq(comparison.Fan.bar.width, "100%", "equal tiny values share the full bar");
};

SCENARIOS.no_horizontal_overflow = async t => {
    for (const width of [1440, 768, 375]) {
        harness.backend = new FakeBackend();
        const win = await openDevice("sim-led-stale", { width });
        const doc = win.document;
        t.eq(win.innerWidth, width, `${width}px: viewport width`);
        t.ok(doc.documentElement.scrollWidth <= doc.documentElement.clientWidth, `${width}px: page does not scroll sideways`);
        const parts = doc.querySelectorAll(".kpi, .comparison, .comparison-facts dd, .analytics-status, .analytics-toolbar, .energy-bar");
        t.ok(parts.length > 10, `${width}px: parts found`);
        parts.forEach(part => {
            const box = part.getBoundingClientRect();
            t.ok(box.right <= doc.documentElement.clientWidth + 0.5 && part.scrollWidth <= part.clientWidth + 1,
                `${width}px: ${part.className || part.tagName} fits (${Math.round(box.right)})`);
        });
    }
};

// ---------- Task 15F-F: hourly energy chart ----------

const FULL_DAY = "sim-full-day";
const HISTORY_PATH = "/api/v1/energy/history";
const historyOf = id => clone((FX.energy[id] || FX.summary_devices[id]).history.body);
const pctText = value => (value < 100 && value > 99.95 ? "> 99.9 %" : `${value.toFixed(1)} %`);
const UNREADABLE = "The backend returned a response in an unexpected format, so it was not used.";

function trend(win) {
    const doc = win.document;
    const section = doc.getElementById("analyticsTrend");
    const svg = doc.getElementById("analyticsTrendSvg");
    const note = doc.getElementById("analyticsTrendOutdated");
    const caption = doc.getElementById("analyticsTrendCaption");
    const detail = doc.getElementById("analyticsTrendDetail");
    const heightOf = (group, selector) => {
        const rect = group.querySelector(selector);
        return rect ? Number(rect.getAttribute("height")) : null;
    };
    const facts = {};
    detail.querySelectorAll(".trend-detail-facts > div").forEach(row => {
        facts[row.querySelector("dt").textContent] = row.querySelector("dd").textContent;
    });
    return {
        state: section.dataset.state,
        outdated: note.hidden ? null : note.textContent,
        dimmed: section.dataset.outdated || null,
        emptyShown: !doc.getElementById("analyticsTrendEmpty").hidden,
        visible: Object.fromEntries(["analyticsTrendEmpty", "analyticsTrendLegend", "analyticsTrendCaption", "analyticsTrendDetail"]
            .map(id => [id, win.getComputedStyle(doc.getElementById(id)).display !== "none"])),
        emptyTitle: doc.getElementById("analyticsTrendEmptyTitle").textContent,
        emptyText: doc.getElementById("analyticsTrendEmptyText").textContent,
        svg: Boolean(svg),
        legend: !doc.getElementById("analyticsTrendLegend").hidden,
        unit: svg ? svg.querySelector(".trend-axis-unit").textContent : null,
        times: svg ? [...svg.querySelectorAll(".trend-time")].map(text => text.textContent) : [],
        buckets: svg ? [...svg.querySelectorAll(".trend-bucket")].map(group => ({
            label: group.getAttribute("aria-label"),
            role: group.getAttribute("role"),
            state: group.dataset.state,
            tabindex: group.getAttribute("tabindex"),
            active: group.classList.contains("is-active"),
            fan: heightOf(group, ".trend-bar--fan"),
            led: heightOf(group, ".trend-bar--led"),
            zero: Boolean(group.querySelector(".trend-zero")),
            none: Boolean(group.querySelector(".trend-none")),
            width: Number(group.querySelector(".trend-hit").getAttribute("width")),
            cells: Object.fromEntries([...group.querySelectorAll(".trend-cell")].map(cell =>
                [cell.dataset.appliance, cell.getAttribute("class").replace("trend-cell trend-cell--", "")]))
        })) : [],
        caption: caption.hidden ? null : [...caption.children].map(line => line.textContent),
        detail: detail.hidden ? null : {
            time: detail.querySelector(".trend-detail-time").textContent,
            note: detail.querySelector(".trend-detail-note") ? detail.querySelector(".trend-detail-note").textContent : null,
            facts
        }
    };
}

// Oldest first, as drawn.
const drawnItems = body => body.items.slice().reverse();

function expectChartError(t, chart, text, label) {
    t.eq(chart.state, "error", `${label}: chart error state`);
    t.eq(chart.visible, { analyticsTrendEmpty: true, analyticsTrendLegend: false, analyticsTrendCaption: false, analyticsTrendDetail: false },
        `${label}: only the message is visible`);
    t.eq(chart.svg, false, `${label}: nothing drawn`);
    t.eq(chart.emptyTitle, "Hourly energy not available", `${label}: title`);
    t.has(chart.emptyText, text, `${label}: reason`);
    t.eq(chart.detail, null, `${label}: no details`);
}

async function keyOnChart(win, key) {
    const svg = win.document.getElementById("analyticsTrendSvg");
    svg.dispatchEvent(new win.KeyboardEvent("keydown", { key, bubbles: true }));
    await settle();
}

SCENARIOS.history_valid_hourly_chart = async t => {
    const win = await openDevice(FULL_DAY);
    const body = historyOf(FULL_DAY);
    const chart = trend(win);
    t.eq(chart.state, "ready", "chart drawn");
    t.ok(!chart.emptyShown && chart.legend, "placeholder hidden, legend shown");
    t.eq(chart.visible, { analyticsTrendEmpty: false, analyticsTrendLegend: true, analyticsTrendCaption: true, analyticsTrendDetail: true },
        "as rendered: chart, legend, caption and details visible");
    t.eq(chart.buckets.length, body.items.length, "one bar per hourly bucket");
    t.eq(chart.unit, "Wh", "energy axis in Wh");
    const call = harness.backend.calls.find(c => c.path === HISTORY_PATH);
    t.eq(call.params, { device_id: FULL_DAY, bucket: "1h" }, "selected device, hourly buckets, default 24 hours");
    t.eq(harness.backend.calls.filter(c => c.path === HISTORY_PATH).length, 1, "one history request");
    // Default details: the newest hour.
    const newest = body.items[0];
    t.eq(chart.buckets[chart.buckets.length - 1].active, true, "newest hour selected");
    t.eq(chart.detail.facts.Fan, `${newest.appliances.Fan.energy_wh.toFixed(1)} Wh, ${pctText(newest.appliances.Fan.coverage_percent)} measured`, "newest Fan");
    t.eq(chart.detail.facts.Total, `${newest.combined.energy_wh.toFixed(1)} Wh`, "newest total from combined");
};

SCENARIOS.history_fan_led_and_combined_values = async t => {
    const win = await openDevice(FULL_DAY);
    const items = drawnItems(historyOf(FULL_DAY));
    await keyOnChart(win, "Home");
    await keyOnChart(win, "ArrowRight");
    await keyOnChart(win, "ArrowRight");
    const chart = trend(win);
    const item = items[2];
    t.eq(chart.buckets[2].active, true, "third hour selected by keyboard");
    t.eq(chart.detail.facts.Fan, `${item.appliances.Fan.energy_wh.toFixed(1)} Wh, ${pctText(item.appliances.Fan.coverage_percent)} measured`, "Fan energy");
    t.eq(chart.detail.facts.Fan, "45.0 Wh, 100.0 % measured", "45 W held for a whole hour");
    t.eq(chart.detail.facts.LED, "12.0 Wh, 100.0 % measured", "LED energy");
    t.eq(chart.detail.facts.Total, `${item.combined.energy_wh.toFixed(1)} Wh`, "combined from the backend");
    t.eq(chart.detail.facts.Total, "57.0 Wh", "Fan + LED");
    t.eq(chart.detail.facts.Source, "Simulated", "source of the hour");
    const bar = chart.buckets[2];
    t.ok(Math.abs(bar.fan / bar.led - 45 / 12) < 0.05, `Fan and LED on one scale (${bar.fan} / ${bar.led})`);
    const heights = chart.buckets.slice(1, -1).map(b => b.fan);
    t.ok(heights.every(h => Math.abs(h - heights[0]) < 0.01), "equal hours have equal bars");
    t.has(bar.label, "Fan 45.0 Wh, 100.0 % measured, LED 12.0 Wh, 100.0 % measured, total 57.0 Wh", "bar has a text label");
};

SCENARIOS.history_stacked_total_on_scale = async t => {
    // The scale covers Fan + LED together, not the larger of the two.
    const body = historyOf(FULL_DAY);
    const item = body.items[3];
    ["Fan", "LED"].forEach(name => {
        item.appliances[name].energy_wh = 50;
        item.appliances[name].energy_kwh = 0.05;
    });
    item.combined.energy_wh = 100;
    item.combined.energy_kwh = 0.1;
    harness.backend = new FakeBackend().route(HISTORY_PATH, ok(body));
    const win = await openDevice(FULL_DAY);
    const chart = trend(win);
    const big = chart.buckets[chart.buckets.length - 4];
    const normal = chart.buckets[2];
    t.ok(Math.abs(big.fan - big.led) < 0.01, "equal Fan and LED, equal segments");
    t.ok(Math.abs((big.fan + big.led) / (normal.fan + normal.led) - 100 / 57) < 0.02,
        `stack heights proportional to Fan + LED (${big.fan + big.led} vs ${normal.fan + normal.led})`);
};

SCENARIOS.history_units_and_large_values = async t => {
    const body = historyOf(FULL_DAY);
    const item = body.items[3];
    item.appliances.Fan.energy_wh = 1500;
    item.appliances.Fan.energy_kwh = 1.5;
    item.combined.energy_wh = 1500 + item.appliances.LED.energy_wh;
    item.combined.energy_kwh = item.combined.energy_wh / 1000;
    harness.backend = new FakeBackend().route(HISTORY_PATH, ok(body));
    const win = await openDevice(FULL_DAY);
    let chart = trend(win);
    t.eq(chart.unit, "kWh", "kWh when an hour reaches 1,000 Wh");
    await keyOnChart(win, "End");
    for (let i = 0; i < 3; i += 1) await keyOnChart(win, "ArrowLeft");
    chart = trend(win);
    t.eq(chart.detail.facts.Fan, "1.500 kWh, 100.0 % measured", "same unit in the details");
    t.eq(chart.detail.facts.LED, "0.012 kWh, 100.0 % measured", "LED in kWh too");
    const others = chart.buckets.filter((b, i) => i !== chart.buckets.length - 4 && b.fan !== null);
    t.ok(others.every(b => b.fan < chart.buckets[chart.buckets.length - 4].fan / 20), "one scale for every hour");
};

SCENARIOS.history_all_zero_measured = async t => {
    const win = await openDevice("sim-all-off");
    const chart = trend(win);
    const items = drawnItems(historyOf("sim-all-off"));
    t.eq(chart.state, "ready", "measured zero is drawn, not 'no data'");
    items.forEach((item, i) => {
        const measured = item.appliances.Fan.measured_seconds > 0;
        t.eq(chart.buckets[i].zero, measured, `hour ${i}: zero marker only when measured`);
        t.eq(chart.buckets[i].none, !measured, `hour ${i}: hatched only when not measured`);
        t.eq([chart.buckets[i].fan, chart.buckets[i].led], [null, null], `hour ${i}: no energy bars`);
    });
    t.eq(chart.detail.facts.Fan.startsWith("0.0 Wh, "), true, "newest Fan: a measured zero");
    t.eq(chart.detail.facts.Total, "0.0 Wh", "total zero");
    t.ok(!/NaN|Infinity/.test(JSON.stringify(chart)), "no NaN on an all-zero scale");
};

SCENARIOS.history_small_values_visible = async t => {
    let win = await openDevice("sim-tiny-01");
    let chart = trend(win);
    const tiny = chart.buckets.filter(b => b.fan !== null);
    t.ok(tiny.length > 0 && tiny.every(b => b.fan >= 2), "tiny real values still drawn");
    t.eq(chart.detail.facts.Total, "< 0.1 Wh", "not rounded to zero");
    harness.backend = new FakeBackend();
    const body = historyOf(FULL_DAY);
    const item = body.items[4];
    item.appliances.Fan.energy_wh = 0.0004;
    item.appliances.Fan.energy_kwh = 0.0000004;
    item.combined.energy_wh = 0.0004 + item.appliances.LED.energy_wh;
    item.combined.energy_kwh = item.combined.energy_wh / 1000;
    harness.backend.route(HISTORY_PATH, ok(body));
    win = await openDevice(FULL_DAY);
    chart = trend(win);
    const bar = chart.buckets[chart.buckets.length - 5];
    t.eq(bar.fan, 2, "a tiny value among large ones keeps a visible bar");
    t.ok(bar.led > 2, "LED of that hour unchanged");
};

SCENARIOS.history_missing_appliance = async t => {
    const win = await openDevice("sim-fan-only");
    const chart = trend(win);
    t.ok(chart.buckets.every(b => b.led === null && b.cells.LED === "none"), "LED never drawn, every LED cell 'not measured'");
    t.eq(chart.detail.facts.LED, "Not measured", "LED not shown as 0");
    t.has(chart.detail.facts.Total, "(Fan only; LED not measured)", "total says what it covers");
    t.has(chart.buckets[chart.buckets.length - 1].label, "LED Not measured", "bar label");
};

SCENARIOS.history_zero_measured_seconds = async t => {
    const win = await openDevice("sim-gaps-01");
    const chart = trend(win);
    const items = drawnItems(historyOf("sim-gaps-01"));
    const gaps = items.map((item, i) => [item, i]).filter(([item]) => item.appliances.Fan.measured_seconds === 0);
    t.ok(gaps.length > 5, "hours without readings in the real response");
    gaps.forEach(([item, i]) => {
        t.eq(item.combined.energy_wh, 0, "backend reports 0 Wh for an hour without readings");
        t.eq(chart.buckets[i].none, true, `hour ${i}: shown as not measured`);
        t.eq(chart.buckets[i].zero, false, `hour ${i}: no zero marker`);
        t.eq(chart.buckets[i].state, "none", `hour ${i}: state`);
        t.has(chart.buckets[i].label, "not measured", `hour ${i}: label`);
    });
    const index = gaps[gaps.length - 1][1];
    await keyOnChart(win, "Home");
    for (let i = 0; i < index; i += 1) await keyOnChart(win, "ArrowRight");
    const detail = trend(win).detail;
    t.eq([detail.facts.Fan, detail.facts.Total, detail.facts.Source], ["Not measured", "Not measured", "No readings"], "details: not measured");
};

SCENARIOS.history_gap_hours_exact = async t => {
    // sim-gaps-01 is a fixed UTC day: hour 2 fully measured, hours 5, 9,
    // 13 and 17 measured from :10 to :40, every other hour without readings.
    const win = await openDevice("sim-gaps-01");
    const chart = trend(win);
    t.eq(chart.buckets.length, 24, "24 whole hours");
    chart.buckets.forEach((bucket, hour) => {
        const expected = hour === 2 ? "full" : ([5, 9, 13, 17].includes(hour) ? "partial" : "none");
        t.eq(bucket.cells.Fan, expected, `hour ${hour}: Fan ${expected}`);
        t.eq(bucket.cells.LED, "none", `hour ${hour}: LED not measured`);
        t.eq(bucket.none, expected === "none", `hour ${hour}: hatched only without readings`);
        t.eq(bucket.fan !== null, expected !== "none", `hour ${hour}: bar only when measured`);
    });
    t.ok(Math.abs(chart.buckets[2].fan / chart.buckets[5].fan - 2) < 0.01, "45 Wh bar twice the 22.5 Wh bar");
    await keyOnChart(win, "Home");
    await keyOnChart(win, "ArrowRight");
    await keyOnChart(win, "ArrowRight");
    t.eq(trend(win).detail.facts.Fan, "45.0 Wh, 100.0 % measured", "fully measured hour");
    for (let i = 0; i < 3; i += 1) await keyOnChart(win, "ArrowRight");
    t.eq(trend(win).detail.facts.Fan, "22.5 Wh, 50.0 % measured", "half-measured hour");
    await keyOnChart(win, "ArrowRight");
    t.eq(trend(win).detail.facts.Fan, "Not measured", "hour without readings");
    t.eq(trend(win).detail.facts.Total, "Not measured", "no total for it");
};

SCENARIOS.history_partial_coverage = async t => {
    const win = await openDevice("sim-gaps-01");
    const chart = trend(win);
    const items = drawnItems(historyOf("sim-gaps-01"));
    const partial = items.map((item, i) => [item, i]).filter(([item]) =>
        item.appliances.Fan.measured_seconds > 0 && item.appliances.Fan.unmeasured_seconds >= 0.5);
    t.ok(partial.length > 0, "partly measured hours in the real response");
    partial.forEach(([item, i]) => {
        t.eq(chart.buckets[i].cells.Fan, "partial", `hour ${i}: Fan cell partly measured`);
        t.ok(chart.buckets[i].fan > 0, `hour ${i}: measured energy still drawn`);
    });
    const [item, index] = partial[partial.length - 1];
    await keyOnChart(win, "Home");
    for (let i = 0; i < index; i += 1) await keyOnChart(win, "ArrowRight");
    t.eq(trend(win).detail.facts.Fan,
        `${item.appliances.Fan.energy_wh.toFixed(1)} Wh, ${pctText(item.appliances.Fan.coverage_percent)} measured`,
        "coverage in the details");
};

SCENARIOS.history_partial_first_and_last_buckets = async t => {
    const win = await openDevice(FULL_DAY);
    const body = historyOf(FULL_DAY);
    const items = drawnItems(body);
    const chart = trend(win);
    const full = chart.buckets[1].width;
    [0, items.length - 1].forEach(i => {
        const item = items[i];
        const share = (Date.parse(item.period_end) - Date.parse(item.period_start)) / 3600000;
        t.eq(item.is_partial, true, `bucket ${i} partial in the response`);
        t.ok(Math.abs(chart.buckets[i].width - full * share) < 0.5, `bucket ${i}: width matches its share of the hour (${share.toFixed(2)})`);
        t.has(chart.buckets[i].label, "part of the hour only", `bucket ${i}: label`);
    });
    const detail = chart.detail;
    t.has(detail.note, "Part of the hour only: ", "newest hour marked partial");
    t.has(detail.note, " is inside the 24-hour period.", "explains why");
    t.ok(/^\d{1,2} [A-Z][a-z]{2}, \d{2}:\d{2}–\d{2}:\d{2} \(\d{2}:\d{2}–\d{2}:\d{2} UTC\)$/.test(detail.time), `hour shown in local time and UTC (${detail.time})`);
};

SCENARIOS.history_time_labels_and_timezone = async t => {
    const win = await openDevice(FULL_DAY);
    const chart = trend(win);
    t.ok(chart.times.length >= 4, "time labels drawn");
    t.ok(chart.times.every(text => /^(\d{2}:\d{2}|\d{1,2} [A-Z][a-z]{2})( UTC[+-]\d{2}:\d{2})?$/.test(text)), `label format (${chart.times.join(", ")})`);
    t.eq(new Set(chart.times).size, chart.times.length, "no repeated label");
    t.has(chart.caption[0], "Times in your browser's time zone, ", "time zone named");
    t.ok(/\(UTC[+-]\d{2}:\d{2}/.test(chart.caption[0]), "UTC offset given");
    t.has(chart.caption[0], "The backend groups readings into UTC hours", "UTC buckets explained");
    t.ok(!/today/i.test(JSON.stringify(chart)), "never called today");
    t.eq(win.document.getElementById("analyticsTrendTitle").textContent, "Hourly energy, last 24 hours", "title");
};

SCENARIOS.history_source_labels = async t => {
    let win = await openDevice(FULL_DAY);
    t.eq(trend(win).caption[1], "Simulated telemetry: these bars are not hardware measurements.", "simulated identified");
    harness.backend = new FakeBackend();
    win = await openDevice("sim-esp32-01");
    const caption = trend(win).caption;
    t.eq(caption[1], "From readings reported by an ESP32 device.", "ESP32 never called connected");
    t.ok(!/connected|live|saving/i.test(caption.join(" ")), "no connection or savings claim");
    harness.backend = new FakeBackend();
    win = await openDevice("sim-mixed-01");
    t.eq(trend(win).caption[1], "Readings from more than one source: esp32, simulated.", "mixed sources listed");
    t.ok(win.document.getElementById("analyticsUciNote") !== null, "UCI forecast note kept separate");
};

SCENARIOS.history_empty_states = async t => {
    let win = await openDevice(EMPTY);
    let chart = trend(win);
    t.eq(chart.state, "empty", "no readings at all");
    t.eq(chart.emptyTitle, "No Fan or LED readings in the last 24 hours", "explained");
    t.has(chart.emptyText, "not the same as zero use", "no reading is not zero");
    t.eq(chart.svg, false, "no bars");
    t.eq(chart.visible, { analyticsTrendEmpty: true, analyticsTrendLegend: false, analyticsTrendCaption: false, analyticsTrendDetail: false },
        "as rendered: only the message");
    harness.backend = new FakeBackend();
    const body = historyOf(ROOM_1);
    body.items = [];
    body.pagination.returned = 0;
    body.pagination.total = 0;
    harness.backend.route(HISTORY_PATH, ok(body));
    win = await openDevice(ROOM_1);
    chart = trend(win);
    t.eq([chart.state, chart.emptyTitle], ["empty", "No hourly data"], "empty history");
    t.eq(ui(win).kpi.kpiCurrentPower.value, "57.0", "summary unaffected");
};

SCENARIOS.history_stale_telemetry = async t => {
    const win = await openDevice(ROOM_2);
    const chart = trend(win);
    const items = drawnItems(historyOf(ROOM_2));
    t.eq(ui(win).state, "stale", "status: stale telemetry");
    t.eq(chart.state, "ready", "older readings still drawn");
    t.eq(chart.buckets.slice(-2).map(b => b.none), [true, true], "recent hours not measured");
    t.ok(chart.buckets.some(b => b.fan > 0), "older hours measured");
    t.eq(chart.detail.facts.Fan, "Not measured", "newest hour: not measured");
    t.eq(items[items.length - 1].appliances.Fan.measured_seconds, 0, "matches the response");
};

SCENARIOS.history_coverage_rounding_from_backend = async t => {
    // The live backend returned coverage_percent 100.00000000000001 for a
    // fully measured cut hour (floating-point division); it must be accepted.
    const body = historyOf(FULL_DAY);
    const oldest = body.items[body.items.length - 1];
    oldest.appliances.Fan.coverage_percent = 100.00000000000001;
    oldest.appliances.LED.coverage_percent = 100.00000000000001;
    oldest.combined.lowest_coverage_percent = 100.00000000000001;
    const summary = clone(summaryOf(FULL_DAY));
    summary.appliances.Fan.coverage_percent = 100.00000000000001;
    harness.backend = new FakeBackend()
        .route(HISTORY_PATH, ok(body))
        .route("/api/v1/energy/summary", ok(summary));
    const win = await openDevice(FULL_DAY);
    t.eq(trend(win).state, "ready", "history accepted");
    t.ok(ui(win).kpis.every(value => value !== DASH), "summary accepted");
    await keyOnChart(win, "Home");
    t.has(trend(win).detail.facts.Fan, "100.0 % measured", "shown as 100.0 %");
};

SCENARIOS.history_invalid_timestamps = async t => {
    const variants = {
        "hours not UTC-aligned": body => {
            // Every hour one minute late, otherwise consistent.
            const shift = text => new Date(Date.parse(text) + 60000).toISOString();
            const last = body.items.length - 1;
            body.items.forEach((item, i) => {
                item.bucket_start = shift(item.bucket_start);
                item.bucket_end = shift(item.bucket_end);
                if (i !== 0) item.period_end = shift(item.period_end);
                if (i !== last) item.period_start = shift(item.period_start);
            });
            // The cut first and last hours change length by 60 s: keep
            // their measured time consistent, so only the alignment is wrong.
            ["Fan", "LED"].forEach(name => {
                body.items[0].appliances[name].measured_seconds -= 60;
                body.items[last].appliances[name].unmeasured_seconds += 60;
            });
        },
        "offset instead of Z": body => {
            body.items[3].bucket_end = body.items[3].bucket_end.replace("Z", "+00:00");
        },
        "missing hour": body => {
            body.items.splice(5, 1);
            body.pagination.returned -= 1;
            body.pagination.total -= 1;
        },
        "wrong order": body => {
            [body.items[4], body.items[5]] = [body.items[5], body.items[4]];
        },
        "partial flag wrong": body => { body.items[0].is_partial = false; },
        "not a date": body => { body.items[2].period_start = "yesterday"; },
        "local timezone": body => { body.timezone = "Asia/Karachi"; }
    };
    for (const [label, change] of Object.entries(variants)) {
        const body = historyOf(FULL_DAY);
        change(body);
        harness.backend = new FakeBackend().route(HISTORY_PATH, ok(body));
        const win = await openDevice(FULL_DAY);
        expectChartError(t, trend(win), UNREADABLE, label);
        t.eq(ui(win).kpi.kpiEnergy.unit, "kWh", `${label}: summary still shown`);
    }
};

SCENARIOS.history_malformed_energy_values = async t => {
    const variants = {
        "negative energy": body => { body.items[2].appliances.Fan.energy_wh = -1; },
        "energy as text": body => { body.items[2].appliances.LED.energy_wh = "12"; },
        "coverage above 100": body => { body.items[2].appliances.Fan.coverage_percent = 120; },
        "coverage 150": body => { body.items[2].appliances.Fan.coverage_percent = 150; },
        "coverage past the rounding allowance": body => { body.items[2].appliances.Fan.coverage_percent = 100.000001; },
        "combined coverage 150": body => { body.items[2].combined.lowest_coverage_percent = 150; },
        "measured time does not add up": body => { body.items[2].appliances.Fan.unmeasured_seconds += 100; },
        "combined is not Fan + LED": body => { body.items[2].combined.energy_wh += 5; },
        "unknown source": body => { body.items[2].appliances.Fan.energy_wh_by_source = { solar: 45 }; },
        "more pages": body => { body.pagination.has_more = true; }
    };
    for (const [label, change] of Object.entries(variants)) {
        const body = historyOf(FULL_DAY);
        change(body);
        harness.backend = new FakeBackend().route(HISTORY_PATH, ok(body));
        const win = await openDevice(FULL_DAY);
        expectChartError(t, trend(win), UNREADABLE, label);
    }
};

SCENARIOS.history_missing_fields = async t => {
    const variants = {
        "no timezone": body => { delete body.timezone; },
        "no pagination": body => { delete body.pagination; },
        "no LED": body => { delete body.items[1].appliances.LED; },
        "no combined": body => { delete body.items[1].combined; },
        "no partial flag": body => { delete body.items[1].is_partial; },
        "no measured time": body => { delete body.items[1].appliances.Fan.measured_seconds; },
        "no items": body => { delete body.items; }
    };
    for (const [label, change] of Object.entries(variants)) {
        const body = historyOf(FULL_DAY);
        change(body);
        harness.backend = new FakeBackend().route(HISTORY_PATH, ok(body));
        const win = await openDevice(FULL_DAY);
        expectChartError(t, trend(win), UNREADABLE, label);
    }
};

SCENARIOS.history_refresh_updates_chart = async t => {
    const win = await openDevice(FULL_DAY);
    const before = trend(win);
    const body = historyOf(FULL_DAY);
    const newest = body.items[0];
    newest.appliances.Fan.energy_wh += 10;
    newest.appliances.Fan.energy_kwh = newest.appliances.Fan.energy_wh / 1000;
    newest.combined.energy_wh += 10;
    newest.combined.energy_kwh = newest.combined.energy_wh / 1000;
    harness.backend.route(HISTORY_PATH, ok(body));
    await clickRefresh(win);
    const after = trend(win);
    t.eq(harness.backend.calls.filter(c => c.path === HISTORY_PATH).length, 2, "Refresh requests the history again");
    t.eq(after.detail.facts.Total, `${newest.combined.energy_wh.toFixed(1)} Wh`, "chart shows the new response");
    t.ok(after.detail.facts.Total !== before.detail.facts.Total, "value changed");
    t.eq(after.outdated, null, "not out of date");
};

SCENARIOS.history_device_change = async t => {
    const win = await openDevice(FULL_DAY);
    await chooseDevice(win, "sim-fan-only");
    const calls = harness.backend.calls.filter(c => c.path === HISTORY_PATH);
    t.eq(calls.map(c => c.params.device_id), [FULL_DAY, "sim-fan-only"], "history for each selected device");
    t.eq(calls[1].params.bucket, "1h", "hourly");
    const chart = trend(win);
    t.eq(chart.buckets.length, historyOf("sim-fan-only").items.length, "new device's buckets");
    t.eq(chart.detail.facts.LED, "Not measured", "new device's data");
};

SCENARIOS.history_not_requested_on_overview = async t => {
    const win = await openApp("#overview", { saved: ROOM_1 });
    await wait(300);
    t.eq(harness.backend.calls.filter(c => c.path === HISTORY_PATH).length, 0, "no history request on the Overview");
    await navigate(win, "#energy");
    await navigate(win, "#overview");
    await wait(300);
    t.eq(harness.backend.calls.filter(c => c.path === HISTORY_PATH).length, 1, "one request for one visit");
};

SCENARIOS.history_no_polling = async t => {
    const win = await openDevice(FULL_DAY);
    const count = harness.backend.calls.length;
    await wait(1500);
    t.eq(harness.backend.calls.length, count, "no request without a user action");
    win.dispatchEvent(new win.Event("resize"));
    await settle();
    t.eq(harness.backend.calls.length, count, "resizing only redraws");
    t.eq(trend(win).state, "ready", "chart redrawn after resize");
};

SCENARIOS.history_duplicate_requests_prevented = async t => {
    harness.backend.holding = true;
    const win = await openDevice(FULL_DAY);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    await clickRefresh(win);
    await clickRefresh(win);
    await chooseDevice(win, FULL_DAY);
    t.eq(harness.backend.calls.filter(c => c.path === HISTORY_PATH).length, 1, "one history request while loading");
    harness.backend.holding = false;
    await harness.backend.release();
    t.eq(trend(win).state, "ready", "chart drawn once answered");
};

SCENARIOS.history_late_response_ignored = async t => {
    harness.backend.holding = true;
    harness.backend.ignoreAbort = true; // late answers do arrive
    const win = await openDevice(FULL_DAY);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    await chooseDevice(win, "sim-fan-only");
    await harness.backend.release(call => call.params.device_id === "sim-fan-only");
    await harness.backend.release(); // the first device's answers, late
    const chart = trend(win);
    t.eq(chart.detail.facts.LED, "Not measured", "chart of the device now selected");
    t.eq(appState(win, "energyAnalytics.history.deviceId"), "sim-fan-only", "late history ignored");
};

SCENARIOS.history_navigation_while_pending = async t => {
    harness.backend.holding = true;
    const win = await openDevice(FULL_DAY);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    await navigate(win, "#overview");
    const call = harness.backend.calls.find(c => c.path === HISTORY_PATH);
    t.eq(call.aborted, true, "pending history request cancelled");
    t.eq(trend(win).svg, false, "nothing drawn");
    await harness.backend.release();
    harness.backend.holding = false;
    await navigate(win, "#energy");
    await harness.backend.release();
    const chart = trend(win);
    t.eq(chart.state, "ready", "loaded on return");
    t.ok(chart.buckets.length > 0 && chart.buckets[0].width > 0, "drawn at the visible size");
};

SCENARIOS.history_http_errors = async t => {
    const cases = {
        403: [() => FX.errors["403"], "Access denied (HTTP 403)"],
        404: [() => FX.errors["404"], "was not found (HTTP 404)"],
        422: [() => FX.errors["422"], "invalid (HTTP 422)"],
        "422 too many": [() => FX.errors["422_too_many"], "too many readings to process in one request (HTTP 422)"],
        503: [() => FX.errors["503"], "The database is unavailable (HTTP 503)"],
        network: [{ network: true }, "could not be reached"]
    };
    for (const [label, [spec, text]] of Object.entries(cases)) {
        harness.backend = new FakeBackend().route(HISTORY_PATH, spec);
        const win = await openDevice(FULL_DAY);
        expectChartError(t, trend(win), text, `history ${label}`);
        t.eq(ui(win).kpi.kpiEnergy.unit, "kWh", `history ${label}: summary still shown`);
        t.has(ui(win).message, "energy history", `history ${label}: status names the history`);
    }
};

SCENARIOS.history_failed_refresh_keeps_chart = async t => {
    const win = await openDevice(FULL_DAY);
    const before = trend(win);
    harness.backend.route(HISTORY_PATH, () => FX.errors["503"]);
    await clickRefresh(win);
    const after = trend(win);
    t.eq(after.buckets, before.buckets, "previous chart kept, not emptied");
    t.eq(after.state, "ready", "still drawn");
    t.has(after.outdated || "", "Out of date: this chart was received at ", "marked out of date");
    t.eq(after.dimmed, "true", "dimmed");
    t.eq(after.caption[2], before.caption[2], "last successful update time kept");
    t.eq(ui(win).kpi.kpiEnergy.unit, "kWh", "summary refreshed and shown");
    harness.backend.route(HISTORY_PATH, call => ok(historyOf(call.params.device_id)));
    await clickRefresh(win);
    t.eq([trend(win).outdated, trend(win).dimmed], [null, null], "cleared by a successful refresh");
};

SCENARIOS.history_new_device_never_shows_old_chart = async t => {
    const win = await openDevice(FULL_DAY);
    t.eq(trend(win).state, "ready", "first device drawn");
    harness.backend.holding = true;
    // Held answers keep the response chosen when the request was made.
    harness.backend.route(HISTORY_PATH, () => FX.errors["503"]);
    await chooseDevice(win, "sim-fan-only");
    let chart = trend(win);
    t.eq(chart.svg, false, "old chart removed at once");
    t.eq([chart.state, chart.emptyTitle], ["loading", "Loading hourly energy..."], "loading shown");
    t.eq(chart.detail, null, "no old details");
    await harness.backend.release();
    chart = trend(win);
    expectChartError(t, chart, "HTTP 503", "new device failed");
    t.eq(chart.outdated, null, "the old device's chart is not offered as out of date");
};

SCENARIOS.history_shown_when_summary_fails = async t => {
    harness.backend.route("/api/v1/energy/summary", () => FX.errors["503"]);
    const win = await openDevice(FULL_DAY);
    t.eq(ui(win).kpis, [DASH, DASH, DASH, DASH], "no summary figures");
    const chart = trend(win);
    t.eq(chart.state, "ready", "history still drawn from its own response");
    t.eq(chart.detail.facts.Total, `${historyOf(FULL_DAY).items[0].combined.energy_wh.toFixed(1)} Wh`, "real values only");
};

SCENARIOS.history_accessibility = async t => {
    const win = await openDevice(FULL_DAY);
    const doc = win.document;
    const svg = doc.getElementById("analyticsTrendSvg");
    const title = doc.getElementById(svg.getAttribute("aria-labelledby"));
    const desc = doc.getElementById(svg.getAttribute("aria-describedby"));
    t.eq(title && title.tagName.toLowerCase(), "title", "SVG title");
    t.has(title.textContent, "Hourly Fan and LED energy, rolling 24 hours to ", "title text");
    t.eq(desc && desc.tagName.toLowerCase(), "desc", "SVG description");
    t.has(desc.textContent, "Use the arrow keys to move between hours.", "keyboard hint");
    const chart = trend(win);
    t.ok(chart.buckets.every(b => b.role === "img" && b.label.length > 10), "every hour has a text label");
    t.eq(chart.buckets.filter(b => b.tabindex === "0").length, 1, "one tab stop for the chart");
    const groups = svg.querySelectorAll(".trend-bucket");
    groups[groups.length - 1].focus();
    await keyOnChart(win, "ArrowLeft");
    t.eq(doc.activeElement, groups[groups.length - 2], "arrow key moves focus");
    t.eq(trend(win).buckets[groups.length - 2].tabindex, "0", "tab stop follows");
    t.eq(trend(win).detail.time.length > 0, true, "details follow focus");
    await keyOnChart(win, "Home");
    t.eq(doc.activeElement, groups[0], "Home: first hour");
    groups[3].dispatchEvent(new win.MouseEvent("mouseenter"));
    await settle();
    t.eq(trend(win).buckets[3].active, true, "hover shows an hour's details");
    t.eq(doc.getElementById("analyticsTrendDetail").getAttribute("aria-live"), "polite", "details announced");
};

SCENARIOS.history_responsive_no_overflow = async t => {
    for (const width of [1440, 768, 375]) {
        harness.backend = new FakeBackend();
        const win = await openDevice("sim-gaps-01", { width });
        const doc = win.document;
        t.eq(win.innerWidth, width, `${width}px: viewport`);
        t.ok(doc.documentElement.scrollWidth <= doc.documentElement.clientWidth, `${width}px: no sideways scroll`);
        const canvas = doc.getElementById("analyticsTrendChart").getBoundingClientRect();
        const svg = doc.getElementById("analyticsTrendSvg").getBoundingClientRect();
        t.ok(svg.right <= canvas.right + 0.5 && svg.width > 100, `${width}px: chart fits its card (${Math.round(svg.width)})`);
        ["analyticsTrend", "analyticsTrendLegend", "analyticsTrendCaption", "analyticsTrendDetail"].forEach(id => {
            const box = doc.getElementById(id).getBoundingClientRect();
            t.ok(box.right <= doc.documentElement.clientWidth + 0.5, `${width}px: ${id} fits`);
        });
        const labels = [...doc.querySelectorAll("#analyticsTrendSvg .trend-time")]
            .map(text => text.getBBox()).sort((a, b) => a.x - b.x);
        t.ok(labels.length >= 2, `${width}px: time labels`);
        labels.slice(1).forEach((box, i) => {
            t.ok(labels[i].x + labels[i].width + 4 <= box.x, `${width}px: labels ${i} and ${i + 1} do not overlap`);
        });
        t.ok(labels.every(box => box.x >= 0 && box.x + box.width <= svg.width + 0.5), `${width}px: labels inside the chart`);
        // No two pieces of text in the chart overlap (axis unit, ticks,
        // coverage row names, time labels).
        const texts = [...doc.querySelectorAll("#analyticsTrendSvg text")].map(text => ({ text: text.textContent, box: text.getBBox() }));
        texts.forEach((a, i) => texts.slice(i + 1).forEach(b => {
            const apart = a.box.x + a.box.width <= b.box.x || b.box.x + b.box.width <= a.box.x
                || a.box.y + a.box.height <= b.box.y || b.box.y + b.box.height <= a.box.y;
            t.ok(apart, `${width}px: "${a.text}" and "${b.text}" do not overlap`);
        }));
    }
};

// ---------- Task 15F-G: recommendations and simulated savings ----------

const RECS_PATH = "/api/v1/energy/recommendations";
const deviceFx = id => FX.energy[id] || FX.summary_devices[id];
const recsOf = id => deviceFx(id).recommendations.body;
const savingsOf = id => deviceFx(id)["savings-simulation"].body;
const FAN_REC = "sim-led-off";       // Fan ON, LED OFF: Fan recommended
const LED_REC = "sim-led-rec";       // Fan OFF, LED ON: LED recommended
const UNSURE = "sim-unsure-01";      // both ON, several reasons suppress both
// Word boundaries: "not measured" followed by the code "savings_type: ..."
// is not a claim.
const FORBIDDEN_CLAIMS = /\b(actual savings?|measured savings?|real (energy )?(savings?|reduction)|achieved|automatically (switched|turned) off|has been switched off)\b/i;
const LENGTHS = [["15", "15 minutes"], ["30", "30 minutes"], ["60", "1 hour (default)"], ["120", "2 hours"],
    ["240", "4 hours"], ["480", "8 hours"], ["720", "12 hours"], ["1440", "24 hours"]];

function defaultSavings(call) {
    const id = call.params.device_id;
    if (call.params.duration_minutes === "60") return ok(savingsOf(id));
    return ok(FX.savings_lengths[id][call.params.duration_minutes].body);
}

function panelItems(root, selector) {
    return [...root.querySelectorAll(selector)].map(item => {
        const facts = {};
        item.querySelectorAll("dl > div").forEach(row => {
            facts[row.querySelector("dt").textContent] = row.querySelector("dd").textContent;
        });
        const rule = item.querySelector(".panel-rule");
        return {
            name: item.querySelector(".panel-item-name").textContent,
            heading: item.querySelector(".panel-item-name").tagName,
            kind: [...item.classList].map(name => name.split("--")[1]).find(Boolean),
            badge: item.querySelector(".panel-badge").textContent,
            rule: rule ? rule.textContent : null,
            facts,
            labels: [...item.querySelectorAll(".panel-label")].map(label => label.textContent),
            reasons: [...item.querySelectorAll(".panel-reasons > li")].map(li => li.textContent),
            codes: [...item.querySelectorAll(".panel-reasons code")].map(code => code.textContent),
            limits: [...item.querySelectorAll(".panel-limits > li")].map(li => li.textContent),
            text: item.textContent
        };
    });
}

function panels(win) {
    const doc = win.document;
    const snap = (sectionId, listId, outdatedId, itemSelector) => {
        const section = doc.getElementById(sectionId);
        const list = doc.getElementById(listId);
        const outdated = doc.getElementById(outdatedId);
        const status = list.querySelector(".panel-status");
        const empty = list.querySelector(".empty-state");
        return {
            state: section.dataset.state,
            busy: section.getAttribute("aria-busy") === "true",
            outdated: section.dataset.outdated === "true",
            outdatedText: outdated.hidden ? null : outdated.textContent,
            status: status ? status.dataset.status : null,
            statusTitle: status ? status.querySelector(".panel-status-title").textContent : null,
            statusText: status ? status.querySelector(".panel-status-text").textContent : null,
            emptyTitle: empty ? empty.querySelector(".empty-title").textContent : null,
            emptyText: empty ? empty.querySelector(".empty-text").textContent : null,
            items: panelItems(list, itemSelector),
            resultText: list.textContent.replace(/\s+/g, " ").trim(),
            text: section.textContent.replace(/\s+/g, " ").trim()
        };
    };
    const select = doc.getElementById("analyticsSavingsDuration");
    const result = doc.getElementById("analyticsSavingsResult");
    const totals = result.querySelector(".sim-totals");
    let totalFacts = null;
    if (totals) {
        totalFacts = {};
        totals.querySelectorAll("dl > div").forEach(row => {
            totalFacts[row.querySelector("dt").textContent] = row.querySelector("dd").textContent;
        });
    }
    return {
        rec: snap("analyticsRecommendations", "analyticsRecommendationList", "analyticsRecommendationsOutdated", ".advice-item"),
        sav: {
            ...snap("analyticsSavings", "analyticsSavingsResult", "analyticsSavingsOutdated", ".sim-item"),
            duration: select.value,
            durationDisabled: select.disabled,
            options: [...select.options].map(option => [option.value, option.textContent]),
            saving: totals ? totals.querySelector(".sim-saving-value").textContent : null,
            totals: totalFacts,
            totalsNote: totals && totals.querySelector(".panel-note") ? totals.querySelector(".panel-note").textContent : null,
            flags: [...result.querySelectorAll(".sim-flags dd")].map(dd => dd.textContent),
            meta: [...result.querySelectorAll(":scope > .panel-note")].map(note => note.textContent).join(" "),
            assumptions: [...result.querySelectorAll(".sim-assumptions li")].map(li => li.textContent),
            summary: result.querySelector(".sim-assumptions summary")
                ? result.querySelector(".sim-assumptions summary").textContent : null
        }
    };
}

async function chooseLength(win, value) {
    const select = win.document.getElementById("analyticsSavingsDuration");
    select.value = value;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    await settle();
}

function savingsCalls() {
    return harness.backend.calls.filter(call => call.path === SAVINGS_PATH);
}

function expectNoClaims(t, p, label) {
    const claim = `${p.rec.text} ${p.sav.text}`.match(FORBIDDEN_CLAIMS);
    t.eq(claim && claim[0], null, `${label}: no claim of real, measured or automatic savings`);
    t.ok(!/NaN|undefined|\[object/.test(`${p.rec.text} ${p.sav.text}`), `${label}: no broken values`);
}

function reasonTexts(reasons) {
    return reasons.map(reason => `${reason.message} ${reason.code}`);
}

// ----- Recommendations -----

SCENARIOS.advice_fan_recommendation = async t => {
    const win = await openDevice(FAN_REC);
    const p = panels(win);
    const body = recsOf(FAN_REC);
    const rec = body.recommendations[0];
    t.eq(p.rec.state, "ready", "ready");
    t.eq([p.rec.status, p.rec.statusTitle], ["fresh", "Telemetry is recent"], "telemetry status");
    t.has(p.rec.statusText, "Newest reading less than a minute old, predicted Unoccupied (P(occupied) 0.02).",
        "newest reading from the response");
    t.eq(p.rec.items.map(item => [item.name, item.kind, item.badge, item.rule]), [
        ["Fan", "suggested", "Switch-off suggested", "R1_FAN_UNOCCUPIED"],
        ["LED", "suppressed", "No recommendation", "R2_LED_UNOCCUPIED"]
    ], "Fan suggested, LED not");
    const [fan, led] = p.rec.items;
    t.eq(fan.facts, {
        "Current power": "45.0 W",
        "Unoccupied for": "10 min of the last 10 min",
        "Occupancy confidence": "0.98 lowest (needs 0.80)",
        "Evidence coverage": "100.0 %",
        "Supporting readings": String(rec.supporting_readings),
        "Estimated potential saving": "45.0 Wh per hour"
    }, "Fan figures from the response");
    t.has(fan.text, rec.reason, "the backend's own explanation");
    t.eq(fan.limits, rec.limitations, "the backend's limitations");
    t.has(fan.text, "an estimate from the current power, not a measurement", "estimate labelled");
    t.has(fan.text, "Switching off is left to a person.", "suggestion only");
    t.eq(led.labels, ["Reason"], "one reason");
    t.eq(led.reasons, reasonTexts(body.suppressed[0].reasons), "LED reason from the response");
    t.eq(led.codes, ["appliance_off"], "LED reason code");
    t.eq(Object.keys(led.facts), ["Predictions cover", "Occupancy confidence", "Evidence coverage", "Supporting readings"],
        "LED evidence shown");
    t.has(p.rec.text, "No appliance is switched automatically.", "panel note kept");
    expectNoClaims(t, p, "Fan");

    // Evidence time to the second, never rounded down to whole minutes.
    harness.backend = new FakeBackend();
    const partial = clone(body);
    partial.recommendations[0].unoccupied_duration_seconds = 596.4;
    partial.recommendations[0].occupancy_coverage_percent = 99.4;
    harness.backend.route(RECS_PATH, ok(partial));
    const again = panels(await openDevice(FAN_REC)).rec.items[0];
    t.eq([again.facts["Unoccupied for"], again.facts["Evidence coverage"]], ["9 min 56 s of the last 10 min", "99.4 %"],
        "596.4 s shown as 9 min 56 s");
};

SCENARIOS.advice_led_recommendation = async t => {
    const win = await openDevice(LED_REC);
    const p = panels(win);
    const rec = recsOf(LED_REC).recommendations[0];
    t.eq(p.rec.items.map(item => [item.name, item.kind, item.rule]), [
        ["Fan", "suppressed", "R1_FAN_UNOCCUPIED"],
        ["LED", "suggested", "R2_LED_UNOCCUPIED"]
    ], "LED suggested, Fan not");
    const led = p.rec.items[1];
    t.eq(led.facts["Current power"], "12.0 W", "LED power");
    t.eq(led.facts["Occupancy confidence"], "0.98 lowest (needs 0.95)", "the stricter LED threshold, from the response");
    t.eq(led.facts["Estimated potential saving"], "12.0 Wh per hour", "LED saving rate");
    t.eq(led.limits, rec.limitations, "both limitations");
    t.ok(led.limits.some(text => text.includes("LED itself")), "the LED's own light is named as a limitation");
    t.eq(p.rec.items[0].codes, ["appliance_off"], "Fan already OFF");
    expectNoClaims(t, p, "LED");
};

SCENARIOS.advice_both_appliances_recommended = async t => {
    const win = await openDevice(ROOM_1);
    const p = panels(win);
    t.eq(p.rec.items.map(item => [item.name, item.badge]), [
        ["Fan", "Switch-off suggested"], ["LED", "Switch-off suggested"]
    ], "both suggested");
    t.eq(p.rec.items.map(item => item.facts["Current power"]), ["45.0 W", "12.0 W"], "each appliance's power");
    t.eq(p.rec.items.map(item => item.heading), ["H4", "H4"], "appliance headings");
};

SCENARIOS.advice_no_recommendation_multiple_reasons = async t => {
    const win = await openDevice(UNSURE);
    const p = panels(win);
    const body = recsOf(UNSURE);
    t.eq(p.rec.status, "fresh", "recent telemetry, yet nothing recommended");
    t.eq(p.rec.items.map(item => [item.name, item.kind]), [["Fan", "suppressed"], ["LED", "suppressed"]], "both suppressed");
    p.rec.items.forEach((item, index) => {
        const reasons = body.suppressed[index].reasons;
        t.ok(reasons.length >= 3, `${item.name}: several reasons in the response`);
        t.eq(item.labels, [`Reasons (${reasons.length})`], `${item.name}: count shown`);
        t.eq(item.reasons, reasonTexts(reasons), `${item.name}: every reason, message and code`);
        t.eq(item.facts["Predictions cover"], "5 min of the last 10 min", `${item.name}: evidence duration`);
        t.eq(item.facts["Evidence coverage"], "50.0 %", `${item.name}: coverage`);
    });
    t.eq(p.rec.items.map(item => item.facts["Occupancy confidence"]),
        ["0.65 lowest (needs 0.80)", "0.65 lowest (needs 0.95)"], "confidence and each rule's threshold");
    t.ok(!p.rec.text.includes("Switch-off suggested"), "no suggestion");
    expectNoClaims(t, p, "suppressed");
};

SCENARIOS.advice_stale_and_missing_telemetry = async t => {
    let win = await openDevice(ROOM_2);
    let p = panels(win);
    t.eq([p.rec.status, p.rec.statusTitle], ["stale", "Telemetry is out of date"], "stale telemetry");
    t.has(p.rec.statusText, "too old to act on", "explained");
    t.has(p.rec.statusText, "Newest reading 3 h old", "age from the response");
    p.rec.items.forEach(item => {
        t.eq(item.codes, ["telemetry_stale"], `${item.name}: stale reason`);
        t.has(item.text, "No occupancy evidence was evaluated.", `${item.name}: no evidence invented`);
        t.eq(item.facts, {}, `${item.name}: no figures`);
    });
    harness.backend = new FakeBackend();
    win = await openDevice(EMPTY);
    p = panels(win);
    t.eq([p.rec.status, p.rec.statusTitle], ["no_readings", "No telemetry"], "no readings");
    t.ok(!p.rec.statusText.includes("Newest reading"), "no newest reading claimed");
    t.eq(p.rec.items.map(item => item.codes), [["no_readings"], ["no_readings"]], "no-readings reason");
    expectNoClaims(t, p, "no telemetry");
};

async function badRecommendations(t, deviceId, mutate, label) {
    harness.backend = new FakeBackend();
    const body = clone(recsOf(deviceId));
    mutate(body);
    harness.backend.route(RECS_PATH, ok(body));
    const win = await openDevice(deviceId);
    const p = panels(win);
    t.eq(p.rec.state, "error", `${label}: error state`);
    t.eq(p.rec.emptyTitle, "Recommendations could not be loaded", `${label}: title`);
    t.eq(p.rec.emptyText, "The backend returned a response in an unexpected format, so it was not used.", `${label}: reason`);
    t.eq(p.rec.items.length + (p.rec.status ? 1 : 0), 0, `${label}: nothing shown from the response`);
    t.eq(ui(win).message, "Could not load recommendations (unexpected format). Use Refresh to try again.", `${label}: status line`);
    t.eq(p.sav.state, "ready", `${label}: the simulation is still shown`);
}

SCENARIOS.advice_malformed_responses = async t => {
    const variants = [
        [ROOM_1, body => { body.automatic_control = true; }, "automatic control"],
        [ROOM_1, body => { body.recommendations[0].rule_id = "R2_LED_UNOCCUPIED"; }, "rule of the other appliance"],
        [ROOM_1, body => { body.recommendations = body.recommendations.slice(1); }, "Fan missing"],
        [ROOM_1, body => {
            body.suppressed = [{ appliance_name: "Fan", rule_id: "R1_FAN_UNOCCUPIED", reasons: [{ code: "x", message: "y" }], evidence: null }];
        }, "Fan both recommended and suppressed"],
        [ROOM_1, body => { body.telemetry_status = "stale"; }, "recommendation on stale telemetry"],
        [ROOM_1, body => { body.telemetry_status = "unknown"; }, "unknown telemetry status"],
        [ROOM_1, body => { body.latest_reading = null; }, "no latest reading on fresh telemetry"],
        [ROOM_1, body => { body.recommendations[0].lowest_unoccupied_probability = 1.5; }, "probability above 1"],
        [ROOM_1, body => { body.recommendations[0].occupancy_coverage_percent = 150; }, "coverage 150"],
        [ROOM_1, body => { body.recommendations[0].current_power_w = null; }, "power null"],
        [ROOM_1, body => { body.recommendations[0].saving_type = "measured"; }, "saving type"],
        [ROOM_1, body => { delete body.recommendations[0].limitations; }, "limitations missing"],
        [ROOM_1, body => { body.device_id = ROOM_2; }, "another device"],
        [ROOM_1, body => { delete body.recommendations; }, "recommendations missing"],
        [FAN_REC, body => { body.suppressed[0].reasons = []; }, "suppressed without a reason"],
        [FAN_REC, body => { delete body.suppressed[0].reasons[0].message; }, "reason without a message"],
        [FAN_REC, body => { body.suppressed[0].evidence = { window_seconds: "600" }; }, "malformed evidence"]
    ];
    for (const [deviceId, mutate, label] of variants) await badRecommendations(t, deviceId, mutate, label);
};

const API_ERRORS = () => [
    [FX.errors["403"], "Access denied (HTTP 403): the energy endpoints answer only on the computer running the backend."],
    [FX.errors["404"], "Device sim-room-01 was not found (HTTP 404). Use Refresh to reload the device list."],
    [FX.errors["422"], "The backend rejected the request as invalid (HTTP 422)."],
    [FX.errors["503"], "The database is unavailable (HTTP 503). Try again later with Refresh."],
    [{ network: true }, "The backend at http://127.0.0.1:8000 could not be reached. Check that it is running, then use Refresh."],
    [{ status: 500, body: { detail: "Recommendation query failed." } }, "Unexpected response from the backend (HTTP 500)."]
];

SCENARIOS.advice_api_errors = async t => {
    for (const [spec, message] of API_ERRORS()) {
        harness.backend = new FakeBackend().route(RECS_PATH, spec);
        const win = await openDevice(ROOM_1);
        const p = panels(win);
        const label = message.slice(0, 40);
        t.eq([p.rec.state, p.rec.emptyTitle, p.rec.emptyText], ["error", "Recommendations could not be loaded", message],
            `${label}: panel says why`);
        t.eq(p.rec.items.length, 0, `${label}: nothing recommended`);
        t.eq(p.sav.state, "ready", `${label}: simulation still shown`);
        t.ok(ui(win).kpis.every(value => value !== DASH), `${label}: figures still shown`);
        t.eq(trend(win).state, "ready", `${label}: chart still shown`);
    }
};

SCENARIOS.advice_device_change_while_pending = async t => {
    harness.backend.holding = true;
    let win = await openDevice(ROOM_1);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    const first = harness.backend.energyCalls(ROOM_1);
    await chooseDevice(win, ROOM_2);
    let p = panels(win);
    t.ok(first.length === ENERGY_PATHS.length && first.every(call => call.aborted), "the first device's requests aborted");
    t.eq([p.rec.state, p.sav.state], ["loading", "loading"], "loading for the new device");
    t.ok(p.rec.busy && p.sav.busy, "panels marked busy");
    await harness.backend.release(call => call.params.device_id === ROOM_2);
    await harness.backend.release(); // late answers for sim-room-01
    p = panels(win);
    t.eq([p.rec.status, p.sav.status], ["stale", "not_simulated"], "results of the selected device");
    t.ok(!p.rec.text.includes("Switch-off suggested"), "nothing recommended from sim-room-01");
    t.eq(appState(win, "energyAnalytics.recommendations.deviceId"), ROOM_2, "kept for the selected device");

    // A loaded device, then another: never the previous device's panels.
    harness.backend = new FakeBackend();
    win = await openDevice(ROOM_1);
    t.eq(panels(win).rec.items[0].badge, "Switch-off suggested", "first device loaded");
    harness.backend.holding = true;
    await chooseDevice(win, ROOM_2);
    p = panels(win);
    t.eq([p.rec.state, p.rec.items.length, p.sav.state, p.sav.items.length], ["loading", 0, "loading", 0],
        "previous device's results removed at once");
    await harness.backend.release();
    t.eq(panels(win).rec.status, "stale", "new device shown");
};

SCENARIOS.advice_failed_refresh_keeps_previous = async t => {
    const win = await openDevice(ROOM_1);
    const before = panels(win);
    harness.backend.route(RECS_PATH, () => FX.errors["503"]);
    await clickRefresh(win);
    let p = panels(win);
    t.eq(p.rec.state, "ready", "recommendations kept");
    t.ok(p.rec.outdated, "marked out of date");
    t.has(p.rec.outdatedText, "Out of date: these recommendations were received at", "note");
    t.has(p.rec.outdatedText, "They may no longer apply.", "warns before acting");
    t.eq(p.rec.items.map(item => item.text), before.rec.items.map(item => item.text), "the same recommendations");
    t.ok(!p.sav.outdated, "the simulation was refreshed");
    t.eq(ui(win).state, "stale", "status line names the failure");
    t.has(ui(win).message, "recommendations (database unavailable, HTTP 503)", "failed request named");
    harness.backend.route(RECS_PATH, () => ok(recsOf(ROOM_1)));
    await clickRefresh(win);
    p = panels(win);
    t.eq([p.rec.outdated, p.rec.outdatedText], [false, null], "a successful refresh clears the note");
};

// ----- Simulated savings -----

SCENARIOS.savings_fan_simulation = async t => {
    const win = await openDevice(FAN_REC);
    const p = panels(win);
    const body = savingsOf(FAN_REC);
    t.eq(p.sav.state, "ready", "ready");
    t.eq(p.sav.status, "simulated", "status from the response");
    t.eq(p.sav.statusTitle, "Simulated potential saving simulated", "status title and code");
    t.eq(p.sav.statusText, "Hypothetical scenario: Fan switched off at the start of 1 h. Nothing was switched and nothing was measured.",
        "what was simulated");
    t.eq(p.sav.saving, "45.0 Wh (0.045 kWh)", "potential saving in Wh and kWh");
    t.eq(p.sav.totals, {
        "Baseline, left ON": "45.0 Wh (0.045 kWh)",
        "Scenario with switch-off": "0.0 Wh (0.000 kWh)",
        "Reduction": "100.0 %",
        "Length": "1 h"
    }, "totals");
    t.eq(p.sav.items.map(item => [item.name, item.kind, item.badge, item.rule]), [
        ["Fan", "simulated", "Switched off in the scenario", "R1_FAN_UNOCCUPIED"],
        ["LED", "off", "Already OFF", null]
    ], "appliances");
    t.eq(p.sav.items[0].facts, {
        "Assumed power": "45.0 W",
        "Baseline, left ON": "45.0 Wh (0.045 kWh)",
        "Scenario with switch-off": "0.0 Wh (0.000 kWh)",
        "Potential saving": "45.0 Wh (0.045 kWh)",
        "Reduction": "100.0 %"
    }, "Fan figures");
    t.eq(p.sav.items[1].codes, body.appliances[1].unavailable_reason, "LED: the response's reason codes");
    t.eq(p.sav.items[1].reasons, ["The appliance is already OFF. appliance_off"], "with the backend's message");
    t.eq(p.sav.flags, [
        "Simulated potential, not measured savings_type: simulated_potential",
        "None: no appliance is switched automatic_control: false",
        "No: not saved or added to energy history stored: false"
    ], "savings_type, automatic_control and stored shown and explained");
    t.eq(p.sav.assumptions, body.assumptions, "the response's assumptions");
    t.eq(p.sav.summary, `Simulation assumptions (${body.assumptions.length})`, "assumptions labelled");
    t.has(p.sav.meta, "(1 h), from the newest reading that supports the recommendation.", "scenario period");
    t.has(p.sav.meta, "evaluated the recommendations again at", "separate evaluation time explained");
    expectNoClaims(t, p, "Fan simulation");
};

SCENARIOS.savings_led_simulation = async t => {
    const win = await openDevice(LED_REC);
    const p = panels(win).sav;
    t.eq(p.statusText, "Hypothetical scenario: LED switched off at the start of 1 h. Nothing was switched and nothing was measured.", "LED switched off");
    t.eq(p.saving, "12.0 Wh (0.012 kWh)", "LED saving");
    t.eq(p.items.map(item => [item.name, item.kind, item.rule]), [["Fan", "off", null], ["LED", "simulated", "R2_LED_UNOCCUPIED"]], "appliances");
    t.eq(p.items[1].facts["Assumed power"], "12.0 W", "LED power");
};

SCENARIOS.savings_combined_fan_and_led = async t => {
    const win = await openDevice(ROOM_1);
    const p = panels(win).sav;
    t.eq(p.statusText, "Hypothetical scenario: Fan and LED switched off at the start of 1 h. Nothing was switched and nothing was measured.", "both");
    t.eq(p.saving, "57.0 Wh (0.057 kWh)", "combined saving");
    t.eq(p.totals["Baseline, left ON"], "57.0 Wh (0.057 kWh)", "combined baseline");
    t.eq(p.items.map(item => item.facts["Potential saving"]), ["45.0 Wh (0.045 kWh)", "12.0 Wh (0.012 kWh)"], "each appliance");
    t.eq(p.totalsNote, null, "no appliance left ON");
};

SCENARIOS.savings_no_valid_recommendation = async t => {
    const win = await openDevice(UNSURE);
    const p = panels(win);
    const body = savingsOf(UNSURE);
    const messages = new Map(recsOf(UNSURE).suppressed.flatMap(item => item.reasons).map(r => [r.code, r.message]));
    t.eq(body.totals.potential_savings.energy_wh, 0, "fixture: the API's total saving is 0 Wh");
    t.eq(p.sav.status, "baseline_only_no_valid_recommendation", "the API's status");
    t.eq(p.sav.statusTitle, "No switch-off simulated baseline_only_no_valid_recommendation", "title and code");
    t.eq(p.sav.statusText, "No appliance has a valid switch-off recommendation, so the scenario leaves every appliance ON. There is no potential saving to show.", "explained");
    t.eq([p.sav.saving, p.sav.totals], [null, null], "no saving figure and no totals");
    t.ok(!/Potential saving|Reduction|Scenario with switch-off/.test(p.sav.resultText), "no zero saving shown as a result");
    t.eq(p.sav.items.map(item => [item.name, item.kind, item.badge]), [
        ["Fan", "kept", "Left ON: no valid recommendation"], ["LED", "kept", "Left ON: no valid recommendation"]
    ], "both left ON");
    t.eq(p.sav.items[0].facts, { "Assumed power": "45.0 W", "Baseline, left ON": "45.0 Wh (0.045 kWh)" }, "Fan baseline only");
    p.sav.items.forEach((item, index) => {
        const codes = body.appliances[index].unavailable_reason;
        t.eq(item.codes, codes, `${item.name}: the response's reasons`);
        t.eq(item.reasons, codes.map(code => `${messages.get(code)} ${code}`), `${item.name}: with the backend's messages`);
        t.eq(item.labels, ["Why there is no valid recommendation"], `${item.name}: labelled`);
    });
    t.has(p.sav.meta, "Scenario length: 1 h.", "length only (no switch-off time)");
    expectNoClaims(t, p, "baseline only");
};

SCENARIOS.savings_not_simulated_null_times = async t => {
    for (const [deviceId, code] of [[ROOM_2, "telemetry_stale"], [EMPTY, "no_readings"]]) {
        harness.backend = new FakeBackend();
        const win = await openDevice(deviceId);
        const p = panels(win);
        const body = savingsOf(deviceId);
        t.eq([body.start, body.end, body.totals], [null, null, null], `${deviceId}: fixture has null times`);
        t.eq(p.sav.state, "ready", `${deviceId}: shown, not an error`);
        t.eq(p.sav.statusTitle, "Not simulated not_simulated", `${deviceId}: status`);
        t.eq(p.sav.statusText, "No appliance could be simulated, so there is no scenario and no saving to show. The reasons are below.", `${deviceId}: explained`);
        t.eq(p.sav.items.map(item => [item.name, item.kind, item.badge]), [
            ["Fan", "none", "Not simulated"], ["LED", "none", "Not simulated"]
        ], `${deviceId}: both not simulated`);
        p.sav.items.forEach((item, index) => {
            t.has(item.text, body.not_simulated[index].reason, `${deviceId} ${item.name}: backend reason`);
            t.eq(item.codes, [code], `${deviceId} ${item.name}: recommendation reason`);
        });
        t.has(p.sav.meta, "No scenario was run, so it has no start or end time.", `${deviceId}: null times explained`);
        t.ok(!/Wh|kWh|%/.test(p.sav.resultText), `${deviceId}: no energy or percentage shown`);
        t.eq(p.sav.flags.length, 3, `${deviceId}: labels still shown`);
    }
};

async function badSavings(t, deviceId, mutate, label) {
    harness.backend = new FakeBackend();
    const body = clone(savingsOf(deviceId));
    mutate(body);
    harness.backend.route(SAVINGS_PATH, ok(body));
    const win = await openDevice(deviceId);
    const p = panels(win);
    t.eq([p.sav.state, p.sav.emptyTitle], ["error", "The simulation could not be loaded"], `${label}: error state`);
    t.eq(p.sav.emptyText, "The backend returned a response in an unexpected format, so it was not used.", `${label}: reason`);
    t.eq(p.sav.items.length + (p.sav.saving ? 1 : 0), 0, `${label}: nothing shown from the response`);
    t.eq(ui(win).message, "Could not load savings simulation (unexpected format). Use Refresh to try again.", `${label}: status line`);
    t.eq(p.rec.state, "ready", `${label}: recommendations still shown`);
}

SCENARIOS.savings_malformed_responses = async t => {
    const variants = [
        [ROOM_1, body => { body.savings_type = "measured"; }, "savings type"],
        [ROOM_1, body => { body.automatic_control = true; }, "automatic control"],
        [ROOM_1, body => { body.stored = true; }, "stored"],
        [ROOM_1, body => { delete body.stored; }, "stored missing"],
        [ROOM_1, body => { body.duration_minutes = 30; }, "another length"],
        [ROOM_1, body => { body.appliances[0].duration_minutes = 30; }, "appliance length"],
        [ROOM_1, body => { body.start = null; body.end = null; }, "null times on a simulated result"],
        [ROOM_1, body => { body.totals = null; }, "totals missing"],
        [ROOM_1, body => { body.totals.appliances_switched_off_hypothetically = ["Fan"]; }, "switched list disagrees"],
        [ROOM_1, body => { body.totals.percentage_reduction = 150; }, "reduction 150 %"],
        [ROOM_1, body => { body.totals.potential_savings.energy_wh = -1; }, "negative saving"],
        [ROOM_1, body => { body.status = "not_simulated"; }, "status disagrees with appliances"],
        [ROOM_1, body => { body.appliances[0].potential_savings = null; }, "simulated without a saving"],
        [ROOM_1, body => { body.appliances[0].rule_id = "R2_LED_UNOCCUPIED"; }, "rule of the other appliance"],
        [ROOM_1, body => { body.appliances = body.appliances.slice(0, 1); }, "LED missing"],
        [ROOM_1, body => { body.device_id = ROOM_2; }, "another device"],
        [ROOM_1, body => { body.assumptions = []; }, "no assumptions"],
        [ROOM_2, body => { body.start = "2026-12-13T10:00:00Z"; }, "start time without a simulation"],
        [ROOM_2, body => { delete body.end; }, "end missing (incomplete)"],
        [ROOM_2, body => { body.totals = clone(savingsOf(ROOM_1).totals); }, "totals without a simulation"],
        [ROOM_2, body => { body.status = "simulated"; }, "simulated with nothing simulated"],
        [UNSURE, body => { body.appliances[0].optimized = { energy_wh: 0, energy_kwh: 0 }; }, "baseline-only with a scenario"],
        [UNSURE, body => { body.appliances[0].unavailable_reason = null; }, "baseline-only without a reason"]
    ];
    for (const [deviceId, mutate, label] of variants) await badSavings(t, deviceId, mutate, label);
};

SCENARIOS.savings_api_errors = async t => {
    const real422 = FX.errors["422_simulation"];
    const errors = [...API_ERRORS(), [real422, `${real422.body.detail[0].msg} (HTTP 422)`]];
    for (const [spec, message] of errors) {
        harness.backend = new FakeBackend().route(SAVINGS_PATH, spec);
        const win = await openDevice(ROOM_1);
        const p = panels(win);
        const label = message.slice(0, 40);
        t.eq([p.sav.state, p.sav.emptyTitle, p.sav.emptyText], ["error", "The simulation could not be loaded", message],
            `${label}: panel says why`);
        t.eq(p.sav.saving, null, `${label}: no saving shown`);
        t.eq(p.rec.state, "ready", `${label}: recommendations still shown`);
    }
    t.has(real422.body.detail[0].msg, "cannot be simulated", "real simulation_not_possible message");
    harness.backend = new FakeBackend().route(SAVINGS_PATH, real422);
    const win = await openDevice(ROOM_1);
    t.eq(ui(win).message, "Could not load savings simulation (simulation not possible, HTTP 422). Use Refresh to try again.",
        "status line names it");
};

SCENARIOS.savings_duration_control = async t => {
    harness.backend.holding = true;
    const win = await openDevice(ROOM_1);
    let p = panels(win).sav;
    t.eq(p.duration, "60", "the API default is selected");
    t.eq(p.options, LENGTHS, "offered lengths");
    t.ok(p.durationDisabled, "disabled while loading");
    await harness.backend.release();
    await harness.backend.release();
    harness.backend.holding = false;
    p = panels(win).sav;
    t.ok(!p.durationDisabled, "enabled once loaded");
    t.eq(p.saving, "57.0 Wh (0.057 kWh)", "60-minute result");

    const before = harness.backend.calls.length;
    await chooseLength(win, "1440");
    const calls = harness.backend.calls.slice(before);
    t.eq(calls.map(call => [call.path, call.params]), [[SAVINGS_PATH, { device_id: ROOM_1, duration_minutes: "1440" }]],
        "only the simulation is requested again");
    t.ok(calls.every(call => call.method === "GET" && call.body === null && call.paramNames.length === 2),
        "a GET with the device and the length only");
    p = panels(win).sav;
    t.eq([p.state, p.saving, p.totals.Length], ["ready", "1,368.0 Wh (1.368 kWh)", "24 h"], "24-hour result");

    // While a simulation is pending: loading, never the other length's result.
    harness.backend.holding = true;
    await chooseLength(win, "15");
    p = panels(win).sav;
    t.eq([p.state, p.busy, p.saving], ["loading", true, null], "loading, the 24-hour result removed");
    t.has(p.emptyText, "simulating 15 min", "names the new length");
    t.ok(!ui(win).refreshBusy, "the rest of the page is not reloading");
    // A second change replaces the pending request.
    await chooseLength(win, "60");
    const pending = savingsCalls().slice(-2);
    t.ok(pending[0].aborted && !pending[1].aborted, "the earlier simulation is cancelled");
    await harness.backend.release();
    harness.backend.holding = false;
    p = panels(win).sav;
    t.eq([p.duration, p.saving, p.totals.Length], ["60", "57.0 Wh (0.057 kWh)", "1 h"], "latest choice shown");
    t.eq(harness.backend.energyCalls().filter(call => call.path !== SAVINGS_PATH).length, 3,
        "summary, history and recommendations requested once");
    t.eq(localStorage.length, 1, "the length is not stored");
};

SCENARIOS.savings_invalid_duration_never_sent = async t => {
    harness.backend.holding = true;
    const win = await openDevice(ROOM_1);
    // While the full load runs, a change is refused.
    await chooseLength(win, "15");
    t.eq(panels(win).sav.duration, "60", "no change during a full load");
    await harness.backend.release();
    await harness.backend.release();
    harness.backend.holding = false;
    t.eq(savingsCalls().map(call => call.params.duration_minutes), ["60"], "only the default length requested");

    const select = win.document.getElementById("analyticsSavingsDuration");
    const before = harness.backend.calls.length;
    for (const bad of ["0", "-15", "45", "1441", "2000", "abc", "15.5", "", "1e3"]) {
        const option = win.document.createElement("option");
        option.value = bad;
        option.textContent = bad;
        select.appendChild(option);
        await chooseLength(win, bad);
        t.eq(select.value, "60", `${JSON.stringify(bad)}: back to the current length`);
        option.remove();
    }
    t.eq(harness.backend.calls.length, before, "no request with an invalid length");
    t.eq(appState(win, "energyAnalytics.savingsMinutes"), 60, "length unchanged");
    t.eq(panels(win).sav.saving, "57.0 Wh (0.057 kWh)", "result kept");
};

SCENARIOS.savings_device_change_while_pending = async t => {
    for (const ignoreAbort of [false, true]) {
        harness.backend = new FakeBackend();
        const win = await openDevice(ROOM_1);
        harness.backend.holding = true;
        harness.backend.ignoreAbort = ignoreAbort;
        await chooseLength(win, "15");
        const pending = savingsCalls().pop();
        await chooseDevice(win, ROOM_2);
        if (!ignoreAbort) t.ok(pending.aborted, "simulation for the previous device aborted");
        let p = panels(win);
        t.eq([p.sav.state, p.sav.items.length], ["loading", 0], `${ignoreAbort}: nothing from the previous device`);
        const room2 = harness.backend.energyCalls(ROOM_2).find(call => call.path === SAVINGS_PATH);
        t.eq(room2.params, { device_id: ROOM_2, duration_minutes: "15" }, `${ignoreAbort}: the new device at the chosen length`);
        await harness.backend.release(call => call.params.device_id === ROOM_2);
        await harness.backend.release(); // the late answer for sim-room-01
        p = panels(win);
        t.eq([p.sav.status, p.sav.duration], ["not_simulated", "15"], `${ignoreAbort}: the selected device's result`);
        t.eq(appState(win, "energyAnalytics.savings.deviceId"), ROOM_2, `${ignoreAbort}: late answer ignored`);
        t.ok(!p.sav.resultText.includes("Wh"), `${ignoreAbort}: no energy from sim-room-01`);
    }
};

SCENARIOS.savings_failed_refresh_and_failed_length = async t => {
    const win = await openDevice(ROOM_1);
    const before = panels(win).sav;
    harness.backend.route(SAVINGS_PATH, () => FX.errors["503"]);
    await clickRefresh(win);
    let p = panels(win);
    t.eq([p.sav.state, p.sav.outdated], ["ready", true], "simulation kept, marked out of date");
    t.has(p.sav.outdatedText, "Out of date: this simulation was received at", "note");
    t.eq(p.sav.resultText, before.resultText, "the same result");
    t.ok(!p.rec.outdated, "recommendations refreshed");
    t.has(ui(win).message, "savings simulation (database unavailable, HTTP 503)", "status line names it");

    // A new length that fails: an error for that length, never the
    // 60-minute result under a 15-minute label.
    await chooseLength(win, "15");
    p = panels(win).sav;
    t.eq([p.state, p.duration, p.saving], ["error", "15", null], "error for the new length");
    t.eq(p.emptyText, "The database is unavailable (HTTP 503). Try again later with Refresh.", "reason");
    t.eq(p.outdatedText, null, "no out-of-date note for another length");

    harness.backend.route(SAVINGS_PATH, defaultSavings);
    await chooseLength(win, "60");
    p = panels(win).sav;
    t.eq([p.state, p.outdated, p.saving], ["ready", false, "57.0 Wh (0.057 kWh)"], "recovered");
};

SCENARIOS.savings_leaving_view_stops_simulation = async t => {
    const win = await openDevice(ROOM_1);
    harness.backend.holding = true;
    await chooseLength(win, "15");
    const pending = savingsCalls().pop();
    await navigate(win, "#overview");
    t.ok(pending.aborted, "simulation aborted when leaving");
    t.eq(ui(win).state, "ready", "status line unchanged");
    await harness.backend.release();
    const count = harness.backend.calls.length;
    await navigate(win, "#energy");
    const again = harness.backend.calls.slice(count);
    t.eq(again.map(call => [call.path, call.params.duration_minutes]), [[SAVINGS_PATH, "15"]], "only the simulation runs again");
    await harness.backend.release();
    const p = panels(win).sav;
    t.eq([p.state, p.totals.Length], ["ready", "15 min"], "15-minute result");
    await navigate(win, "#overview");
    await navigate(win, "#energy");
    t.eq(harness.backend.calls.length, count + 1, "nothing more once loaded");
};

// ----- Both panels -----

SCENARIOS.panels_one_request_set_per_refresh = async t => {
    let win = await openApp("");
    let p = panels(win);
    t.eq(harness.backend.apiCalls().length, 0, "nothing requested on the Overview");
    t.eq([p.rec.emptyTitle, p.sav.emptyTitle], ["No recommendations loaded", "No simulation loaded"], "placeholders");
    t.eq([p.rec.state, p.sav.state], ["idle", "idle"], "idle");

    harness.backend = new FakeBackend();
    win = await openDevice(ROOM_1);
    t.eq(harness.backend.calls.filter(call => call.path === RECS_PATH).length, 1, "one recommendations request");
    t.eq(savingsCalls().length, 1, "one simulation request");
    const before = harness.backend.calls.length;
    await clickRefresh(win);
    const calls = harness.backend.calls.slice(before);
    t.eq(calls.map(call => call.path), ["/api/v1/devices", ...ENERGY_PATHS], "Refresh: one request per endpoint");
    await wait(1500);
    t.eq(harness.backend.calls.length, before + calls.length, "no polling");
    t.eq(localStorage.length, 1, "only the device ID is stored");
};

SCENARIOS.panels_wording_and_accessibility = async t => {
    for (const deviceId of [ROOM_1, FAN_REC, LED_REC, UNSURE, ROOM_2, EMPTY]) {
        harness.backend = new FakeBackend();
        const win = await openDevice(deviceId);
        const p = panels(win);
        const doc = win.document;
        expectNoClaims(t, p, deviceId);
        t.has(p.rec.text, "Recommendation only", `${deviceId}: recommendation chip`);
        t.has(p.sav.text, "Simulated · not measured", `${deviceId}: simulated chip`);
        t.has(p.sav.text, "not a measurement", `${deviceId}: savings note`);
        const view = doc.getElementById("analyticsView").textContent.replace(/\s+/g, " ");
        t.eq((view.match(/No appliance is switched automatically\./g) || []).length, 2,
            `${deviceId}: both notes say nothing is switched automatically`);
        t.ok([...p.rec.items, ...p.sav.items].every(item => item.heading === "H4"), `${deviceId}: appliance headings`);
        t.eq(doc.querySelector('label[for="analyticsSavingsDuration"] .field-label').textContent, "Simulation length",
            `${deviceId}: labelled control`);
        t.ok(!p.rec.busy && !p.sav.busy, `${deviceId}: not busy once loaded`);
        t.eq(doc.querySelectorAll("#analyticsRecommendations button, #analyticsSavings button").length, 0,
            `${deviceId}: no control that switches anything`);
    }
};

function textRects(root) {
    const rects = [];
    const walker = root.ownerDocument.createTreeWalker(root, 4 /* text */);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent.trim()) continue;
        const range = root.ownerDocument.createRange();
        range.selectNodeContents(node);
        [...range.getClientRects()].forEach(rect => {
            if (rect.width > 0 && rect.height > 0) rects.push({ text: node.textContent.trim().slice(0, 30), rect });
        });
    }
    return rects;
}

SCENARIOS.panels_responsive_no_overflow = async t => {
    for (const width of [1440, 768, 375]) {
        for (const deviceId of [ROOM_1, FAN_REC, UNSURE, ROOM_2]) {
            harness.backend = new FakeBackend();
            const win = await openDevice(deviceId, { width });
            const doc = win.document;
            const label = `${width}px ${deviceId}`;
            for (const details of doc.querySelectorAll(".sim-assumptions")) details.open = true;
            t.eq(win.innerWidth, width, `${label}: viewport`);
            t.ok(doc.documentElement.scrollWidth <= doc.documentElement.clientWidth, `${label}: no sideways scroll`);
            for (const id of ["analyticsRecommendations", "analyticsSavings"]) {
                const section = doc.getElementById(id);
                const box = section.getBoundingClientRect();
                const outside = [...section.querySelectorAll("*")].filter(element => {
                    const rect = element.getBoundingClientRect();
                    return rect.width > 0 && (rect.right > box.right + 0.5 || rect.left < box.left - 0.5);
                });
                t.eq(outside.map(element => element.className || element.tagName), [], `${label}: ${id} contents fit`);
                const rects = textRects(section);
                let overlaps = 0;
                rects.forEach((a, i) => rects.slice(i + 1).forEach(b => {
                    const x = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
                    const y = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
                    if (x > 1 && y > 1) {
                        overlaps += 1;
                        if (overlaps <= 3) t.ok(false, `${label}: "${a.text}" overlaps "${b.text}"`);
                    }
                }));
                t.eq(overlaps, 0, `${label}: ${id} text does not overlap`);
            }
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
