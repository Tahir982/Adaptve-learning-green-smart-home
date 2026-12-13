// Test only: browser scenarios for the Energy Analytics view (Task 15F-D).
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
const ENERGY_PATHS = ["/api/v1/energy/summary", "/api/v1/energy/history", "/api/v1/energy/recommendations"];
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
                return device ? ok(device[name].body) : FX.errors["404"];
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
        { device_id: deviceId }
    ], `${label}: query parameters (24-hour default period)`);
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
    t.eq(Object.keys(data), ["summary", "history", "recommendations"], "all three responses kept in memory");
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
    t.eq(harness.backend.energyCalls().length, 3, "one set of energy requests");
    await harness.backend.release();
    t.eq(harness.backend.apiCalls().length, 4, "four requests in total");
    t.eq(ui(win).state, "ready", "completed");
};

async function staleAfterChange(t, ignoreAbort) {
    harness.backend.holding = true;
    harness.backend.ignoreAbort = ignoreAbort;
    const win = await openApp("#energy", { saved: ROOM_1 });
    await harness.backend.release(); // device list
    const first = harness.backend.energyCalls(ROOM_1);
    t.eq(first.length, 3, "first device requests pending");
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
    t.ok(pending.length === 3 && pending.every(call => call.aborted), "pending requests aborted");
    let state = ui(win);
    t.eq(state.state, "idle", "no loading state left behind");
    t.has(state.message, "Loading stopped when you left this view.", "explains the stop");
    t.ok(!state.refreshBusy, "Refresh not left busy");
    await harness.backend.release();
    t.eq(ui(win).state, "idle", "late answers change nothing");
    await navigate(win, "#energy");
    const resumed = harness.backend.energyCalls().slice(3);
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
    t.eq(harness.backend.energyCalls().length, 3, "one set of energy requests");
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
