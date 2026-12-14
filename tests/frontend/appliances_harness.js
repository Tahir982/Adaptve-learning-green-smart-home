// Test only: browser scenarios for the Appliances view (Task 15F-I).
//
// Each scenario loads the real dashboard (index.html and js/app.js) in an
// iframe. fetch_stub.js routes the dashboard's fetch calls to FakeBackend
// below, which answers with real backend responses (made by
// tests/test_appliances_frontend.py with TestClient) and records every
// call. Malformed variants are edited copies of real responses. Results
// are posted to the pytest server at /__results.
"use strict";

const APP_URL = "/dashboard/frontend/__harness_index.html";
const API_ORIGIN = "http://127.0.0.1:8000";
const STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
const AP_PATH = "/api/v1/history/appliances";
const SUMMARY_PATH = "/api/v1/energy/summary";
const OCC_PATH = "/api/v1/history/occupancy";
const ENV_PATH = "/api/v1/history/environment";
const ENERGY_PATHS = ["/api/v1/energy/history", "/api/v1/energy/recommendations",
    "/api/v1/energy/savings-simulation"];
const DASH = "—";
const KEYS = { Fan: "Fan", LED: "Led" };
const PAD = { left: 54, right: 12 }; // the chart's plot area (app.js drawApplianceChart)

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

const apBody = (device, name) => clone(FX.history[device][name].body);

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
        this.route(AP_PATH, call => {
            const device = FX.history[call.params.device_id];
            return device ? ok(device[call.params.appliance_name].body) : FX.errors.appliances_404;
        });
        this.route(SUMMARY_PATH, call => {
            const device = FX.history[call.params.device_id];
            return device ? ok(device.summary.body) : FX.errors.summary_404;
        });
        for (const path of ENERGY_PATHS) {
            const name = path.split("/").pop();
            this.route(path, call => {
                const device = FX.energy[call.params.device_id];
                return device ? ok(device[name].body) : { status: 404, body: { detail: "Device not found." } };
            });
        }
        this.route(OCC_PATH, call => {
            const device = FX.occupancy[call.params.device_id];
            return device ? ok(device.occupancy.body) : { status: 404, body: { detail: "Device not found." } };
        });
        this.route(ENV_PATH, call => {
            const device = FX.occupancy[call.params.device_id];
            return device ? ok(device.environment.body) : { status: 404, body: { detail: "Device not found." } };
        });
    }

    route(path, responder) {
        this.routes.set(path, responder);
        return this;
    }

    // Replaces one appliance's history response.
    routeAppliance(name, responder) {
        const previous = this.routes.get(AP_PATH);
        return this.route(AP_PATH, call => (call.params.appliance_name === name
            ? (typeof responder === "function" ? responder(call) : responder)
            : previous(call)));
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

    apCalls(deviceId) {
        return this.calls.filter(call => (call.path === AP_PATH || call.path === SUMMARY_PATH)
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

// Opens the Appliances view with a device already chosen (saved).
async function openDevice(deviceId, options = {}) {
    return openApp("#appliances", { saved: deviceId, ...options });
}

async function navigate(win, hash) {
    win.location.hash = hash;
    await settle();
}

// The dashboard's one Device field, shared by every data view.
async function chooseDevice(win, deviceId) {
    const select = win.document.getElementById("analyticsDevice");
    select.value = deviceId;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    await settle();
}

async function clickRefresh(win) {
    win.document.getElementById("appliancesRefresh").click();
    await settle();
}

function text(element) {
    return element ? element.textContent.replace(/\s+/g, " ").trim() : null;
}

function card(win, name) {
    const doc = win.document;
    const key = KEYS[name];
    const byId = id => doc.getElementById(id);
    const pill = byId(`ap${key}State`);
    const age = byId(`ap${key}Age`);
    return {
        state: byId(`ap${key}Card`).dataset.state,
        outdated: byId(`ap${key}Card`).dataset.outdated === "true",
        pill: text(pill),
        pillState: pill.dataset.state,
        power: byId(`ap${key}Power`).textContent,
        note: text(byId(`ap${key}Note`)),
        time: text(byId(`ap${key}Time`)),
        age: text(age),
        badge: (age.querySelector(".fresh-badge") || {}).textContent || null,
        source: text(byId(`ap${key}Source`)),
        energy: text(byId(`ap${key}Energy`))
    };
}

function chart(win, name) {
    const doc = win.document;
    const key = KEYS[name];
    const svg = doc.getElementById(`ap${key}Svg`);
    const empty = doc.getElementById(`ap${key}Empty`);
    return {
        svg,
        drawn: Boolean(svg),
        width: svg ? Number(svg.getAttribute("width")) : null,
        on: svg ? svg.querySelectorAll(".ap-band--on").length : 0,
        off: svg ? svg.querySelectorAll(".ap-band--off").length : 0,
        unknown: svg ? svg.querySelectorAll(".ap-band--unknown").length : 0,
        sources: svg ? [...new Set([...svg.querySelectorAll("[data-source]")].map(r => r.getAttribute("data-source")))].sort() : [],
        path: svg && svg.querySelector(".ap-line") ? svg.querySelector(".ap-line").getAttribute("d") : null,
        points: svg ? svg.querySelectorAll(".ap-point").length : 0,
        summary: text(doc.getElementById(`ap${key}ChartSummary`)),
        empty: empty.hidden ? null
            : { title: text(doc.getElementById(`ap${key}EmptyTitle`)), text: text(doc.getElementById(`ap${key}EmptyText`)) }
    };
}

function ui(win) {
    const doc = win.document;
    const byId = id => doc.getElementById(id);
    const caption = byId("appliancesCaption");
    const select = byId("analyticsDevice");
    return {
        view: byId("appliancesView").hidden ? "other" : "appliances",
        state: byId("appliancesStatus").dataset.state,
        message: text(byId("appliancesFreshness")),
        source: text(byId("appliancesSource")),
        lastUpdate: byId("appliancesLastUpdate").hidden ? null : text(byId("appliancesLastUpdate")),
        selected: select.value,
        deviceFieldIn: select.closest("[data-view]").dataset.view,
        refreshDisabled: byId("appliancesRefresh").disabled,
        outdated: byId("appliancesOutdated").hidden ? null : text(byId("appliancesOutdated")),
        historyOutdated: byId("appliancesHistoryOutdated").hidden ? null : text(byId("appliancesHistoryOutdated")),
        historyState: byId("appliancesHistory").dataset.state,
        legend: !byId("appliancesLegend").hidden,
        caption: caption.hidden ? null : [...caption.children].map(line => line.textContent),
        Fan: card(win, "Fan"),
        LED: card(win, "LED"),
        toasts: [...doc.querySelectorAll(".toast")].map(toast => text(toast))
    };
}

function appState(win, expression) {
    return win.eval(expression);
}

// Distinct y values of the power path's horizontal runs.
function pathLevels(path) {
    const levels = new Set();
    (path || "").replace(/[MV]\s*(?:[\d.]+\s+)?([\d.]+)/g, (match, y) => {
        levels.add(Number(y));
        return match;
    });
    return [...levels];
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

// One device's appliance load: exactly these three GET requests.
function expectApplianceCalls(t, calls, deviceId, label) {
    t.eq(calls.map(call => `${call.path}:${call.params.appliance_name || ""}`).sort(),
        [`${SUMMARY_PATH}:`, `${AP_PATH}:Fan`, `${AP_PATH}:LED`], `${label}: three requests`);
    const fan = calls.find(call => call.params.appliance_name === "Fan");
    const led = calls.find(call => call.params.appliance_name === "LED");
    const summary = calls.find(call => call.path === SUMMARY_PATH);
    t.eq(fan && fan.params, { device_id: deviceId, appliance_name: "Fan", limit: "1000" }, `${label}: Fan parameters`);
    t.eq(led && led.params, { device_id: deviceId, appliance_name: "LED", limit: "1000" }, `${label}: LED parameters`);
    t.eq(summary && summary.params, { device_id: deviceId }, `${label}: summary parameters`);
    t.ok(calls.every(call => call.method === "GET" && call.origin === API_ORIGIN && call.signalled),
        `${label}: GET to the backend, cancellable`);
}

const fmt1 = value => value.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

const SCENARIOS = {};

// ---------- Navigation ----------

SCENARIOS.ap_navigation_link_enabled = async t => {
    const win = await openApp();
    const doc = win.document;
    const link = doc.querySelector('.nav-item[data-view="appliances"]');
    t.ok(link && link.tagName === "A" && link.getAttribute("href") === "#appliances", "Appliances is a link");
    t.ok(link && !link.classList.contains("is-unavailable") && !link.hasAttribute("aria-disabled"), "enabled");
    t.ok(link && !link.querySelector(".nav-badge"), "no In development badge");
    // Updated in Task 15F-J: Anomaly Alerts is now enabled too.
    const alerts = doc.querySelector('.nav-item[data-view="alerts"]');
    t.ok(alerts && alerts.tagName === "A" && !alerts.classList.contains("is-unavailable"),
        "Anomaly Alerts is a link");
    t.eq(doc.querySelectorAll(".nav-item.is-unavailable").length, 0, "no module left unavailable");
    link.click();
    await settle();
    t.eq(ui(win).view, "appliances", "the link shows the view");
    t.eq(doc.getElementById("pageTitle").textContent, "Appliances", "page title");
    t.eq(doc.activeElement && doc.activeElement.id, "main", "focus moved to the content");
};

SCENARIOS.ap_overview_sends_no_appliance_requests = async t => {
    const win = await openApp();
    t.eq(harness.backend.apCalls().length, 0, "nothing requested on the Overview");
    await navigate(win, "#appliances");
    t.eq(harness.backend.apCalls().length, 3, "requests only when the view is shown");
};

// ---------- Latest recorded readings ----------

SCENARIOS.ov_both_on = async t => {
    const u = ui(await openDevice("ap-on"));
    const fan = apBody("ap-on", "Fan").items[0];
    const led = apBody("ap-on", "LED").items[0];
    t.eq([u.Fan.pill, u.Fan.pillState, u.LED.pill, u.LED.pillState], ["ON", "on", "ON", "on"], "both ON");
    t.eq([u.Fan.power, u.LED.power], [fmt1(fan.power_w), fmt1(led.power_w)], "stored power");
    t.eq([u.Fan.state, u.LED.state], ["ready", "ready"], "cards ready");
    t.eq([u.Fan.badge, u.LED.badge], ["Recent", "Recent"], "recent");
    t.has(u.Fan.note, "Latest recorded reading", "latest, not live");
    t.has(u.Fan.time, new Date(fan.received_at).getFullYear().toString(), "time shown");
    t.has(u.Fan.source, "Simulated", "source");
    t.has(u.Fan.source, "not a hardware measurement", "source note");
    t.eq(u.state, "ready", "status ready");
    t.eq(u.source, "Source: simulated", "source chip");
};

SCENARIOS.ov_both_off_zero_power = async t => {
    const u = ui(await openDevice("ap-off"));
    t.eq([u.Fan.pill, u.LED.pill], ["OFF", "OFF"], "both OFF");
    t.eq([u.Fan.power, u.LED.power], ["0.0", "0.0"], "0 W shown as 0.0, not as missing");
    t.not(u.Fan.note, "not recorded", "nothing called missing");
};

SCENARIOS.ov_fan_on_led_off = async t => {
    const u = ui(await openDevice("ap-fan-on"));
    t.eq([u.Fan.pill, u.Fan.power, u.LED.pill, u.LED.power], ["ON", "45.2", "OFF", "0.0"], "Fan ON, LED OFF");
};

SCENARIOS.ov_fan_off_led_on = async t => {
    const u = ui(await openDevice("ap-led-on"));
    t.eq([u.Fan.pill, u.Fan.power, u.LED.pill, u.LED.power], ["OFF", "0.0", "ON", "12.1"], "Fan OFF, LED ON");
};

SCENARIOS.ov_off_with_power_and_on_with_zero = async t => {
    const u = ui(await openDevice("ap-off-power"));
    t.eq([u.Fan.pill, u.Fan.power], ["OFF", "3.2"], "OFF and 3.2 W both shown");
    t.has(u.Fan.note, "Recorded OFF with 3.2 W; both values are shown as stored.", "explained");
    t.eq([u.LED.pill, u.LED.power], ["ON", "0.0"], "ON and 0 W both shown");
    t.has(u.LED.note, "Recorded ON with 0 W; both values are shown as stored.", "explained");
    const page = text(frame.contentWindow.document.getElementById("appliancesView"));
    t.ok(!/anomaly (detected|found|score)|fault|faulty|abnormal|suspicious/i.test(page), "no anomaly classification invented");
};

SCENARIOS.ov_missing_power = async t => {
    const body = apBody("ap-on", "Fan");
    delete body.items[0].power_w;
    harness.backend.routeAppliance("Fan", ok(body));
    const u = ui(await openDevice("ap-on"));
    t.eq([u.Fan.pill, u.Fan.power], ["ON", DASH], "state kept, power missing (not 0 W)");
    t.has(u.Fan.note, "Power was not recorded in this reading.", "explained");
    t.eq(u.LED.power, fmt1(apBody("ap-on", "LED").items[0].power_w), "LED unaffected");
};

SCENARIOS.ov_missing_state = async t => {
    const body = apBody("ap-off", "LED");
    delete body.items[0].state;
    harness.backend.routeAppliance("LED", ok(body));
    const u = ui(await openDevice("ap-off"));
    t.eq([u.LED.pill, u.LED.pillState], ["State not recorded", "unknown"], "missing state is not OFF");
    t.eq(u.LED.power, "0.0", "power kept");
    t.has(u.LED.note, "The on/off state was not recorded in this reading.", "explained");
};

SCENARIOS.ov_null_values = async t => {
    const body = apBody("ap-on", "Fan");
    Object.assign(body.items[0], { state: null, power_w: null });
    harness.backend.routeAppliance("Fan", ok(body));
    const win = await openDevice("ap-on");
    const u = ui(win);
    t.eq([u.Fan.pill, u.Fan.power], ["State not recorded", DASH], "nulls stay missing");
    t.ok(u.Fan.note.includes("Power was not recorded") && u.Fan.note.includes("state was not recorded"), "both explained");
    t.eq(chart(win, "Fan").unknown, 1, "drawn as an unrecorded state, not OFF");
};

SCENARIOS.ov_stale_readings = async t => {
    const u = ui(await openDevice("ap-stale"));
    t.eq([u.Fan.state, u.Fan.badge, u.LED.badge], ["stale", "Stale", "Stale"], "stale badges");
    t.has(u.Fan.note, "3 h before the request: not necessarily the Fan's state now.", "not called current");
    t.eq(u.Fan.pill, "ON", "the recorded state is still shown");
    t.eq(u.state, "stale", "status stale");
    t.has(u.message, "These are not necessarily the appliances' states now.", "status explains");
};

SCENARIOS.ov_source_labels = async t => {
    const u = ui(await openDevice("ap-transitions"));
    t.has(u.Fan.source, "ESP32", "newest reading's source: ESP32");
    t.has(u.Fan.source, "Labelled ESP32 by the backend", "labelled, not claimed connected");
    t.eq(u.source, "Source: ESP32", "chip");
    const empty = ui(await openDevice("ap-empty"));
    t.eq(empty.source, "Source: no readings", "no readings");
    t.eq([empty.Fan.source, empty.LED.source], [DASH, DASH], "no source invented");
};

SCENARIOS.ov_energy_line = async t => {
    const u = ui(await openDevice("ap-on"));
    const summary = FX.history["ap-on"].summary.body.appliances;
    const wh = summary.Fan.energy_wh.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    t.has(u.Fan.energy, `${wh} Wh`, "Fan energy from the summary");
    t.has(u.Fan.energy, "% of the period measured", "coverage stated");
    t.has(u.Fan.energy, "from simulated readings", "simulated, not measured hardware energy");
    t.has(u.LED.energy, "Wh", "LED energy");
    const empty = ui(await openDevice("ap-empty"));
    t.eq([empty.Fan.energy, empty.LED.energy], ["No readings in the last 24 h", "No readings in the last 24 h"], "no energy invented");
    const old = ui(await openDevice("ap-old-only"));
    t.eq(old.Fan.energy, "No readings in the last 24 h", "old readings: none in the period");
};

SCENARIOS.ov_malformed_responses = async t => {
    const cases = {
        "another device": body => { body.device_id = "ap-off"; },
        "another appliance filter": body => { body.filters.appliance_name = "LED"; },
        "items not a list": body => { body.items = {}; },
        "count mismatch": body => { body.pagination.returned += 1; }
    };
    for (const [name, edit] of Object.entries(cases)) {
        harness.backend = new FakeBackend();
        const body = apBody("ap-on", "Fan");
        edit(body);
        harness.backend.routeAppliance("Fan", ok(body));
        const u = ui(await openDevice("ap-on"));
        t.eq(u.Fan.state, "error", `${name}: Fan not used`);
        t.has(u.Fan.note, "unexpected format", `${name}: explained`);
        t.eq(u.LED.state, "ready", `${name}: LED still shown`);
    }
    harness.backend = new FakeBackend();
    harness.backend.routeAppliance("Fan", { status: 200, raw: "not json" });
    t.eq(ui(await openDevice("ap-on")).Fan.state, "error", "not JSON");
    // A reading of the wrong appliance inside the Fan history is not used.
    harness.backend = new FakeBackend();
    const body = apBody("ap-on", "Fan");
    body.items[0].appliance_name = "LED";
    body.items[1].state = "STANDBY";
    body.items[2].power_w = -5;
    harness.backend.routeAppliance("Fan", ok(body));
    const win = await openDevice("ap-on");
    const u = ui(win);
    t.has(u.Fan.note, "The newest stored reading was incomplete; this is the newest complete one.", "newest unreadable");
    t.ok(u.caption.some(line => line.includes("3 readings were incomplete and are not shown.")), "counted");
    t.eq(chart(win, "Fan").on, body.items.length - 3, "only readable readings drawn");
};

// ---------- History charts ----------

SCENARIOS.hist_multiple_readings = async t => {
    const win = await openDevice("ap-on");
    const u = ui(win);
    const count = apBody("ap-on", "Fan").items.length;
    t.eq(u.historyState, "ready", "drawn");
    t.ok(u.legend, "legend");
    for (const name of ["Fan", "LED"]) {
        const c = chart(win, name);
        t.ok(c.drawn, `${name} chart`);
        t.eq([c.on, c.off], [count, 0], `${name}: one ON band per reading`);
        t.has(c.summary, `${count} readings · ${count} ON · 0 OFF`, `${name}: summary`);
    }
    t.ok(u.caption.some(line => line.startsWith(`Fan: ${count} readings from`)), "Fan caption");
    t.ok(u.caption.some(line => line.startsWith(`LED: ${count} readings from`)), "LED caption");
};

SCENARIOS.hist_transitions_and_changing_power = async t => {
    const win = await openDevice("ap-transitions");
    const stretches = appState(win, "applianceModule.drawn.stretches");
    for (const name of ["Fan", "LED"]) {
        const kinds = stretches[name].filter(s => s.kind !== "none").map(s => s.kind);
        const onToOff = kinds.some((kind, i) => kind === "ON" && kinds[i + 1] === "OFF");
        const offToOn = kinds.some((kind, i) => kind === "OFF" && kinds[i + 1] === "ON");
        t.ok(onToOff && offToOn, `${name}: ON to OFF and OFF to ON (${kinds.slice(0, 6)})`);
        const c = chart(win, name);
        t.ok(c.on > 0 && c.off > 0, `${name}: both states drawn`);
    }
    const levels = pathLevels(chart(win, "Fan").path);
    t.ok(levels.length >= 5, `Fan power changes drawn as levels (${levels.length})`);
};

SCENARIOS.hist_zero_power_differs_from_missing = async t => {
    const win = await openDevice("ap-off");
    const svg = chart(win, "Fan").svg;
    const height = Number(svg.getAttribute("height"));
    const base = height - 48;
    const levels = pathLevels(chart(win, "Fan").path);
    t.eq(levels.length, 1, "one level");
    t.ok(Math.abs(levels[0] - base) < 0.6, `0 W drawn on the axis (${levels[0]} vs ${base})`);
    t.eq(chart(win, "Fan").points, 0, "no dots above 60 readings");
    // Up to 60 readings each one is marked: a 0 W reading gets a dot on the
    // axis; a reading without power gets none, and the line breaks there.
    // ap-sparse Fan, oldest first: OFF 0 W, ON 45 W, OFF 0 W, ON 45 W, OFF 0 W.
    harness.backend = new FakeBackend();
    const body = apBody("ap-sparse", "Fan");
    delete body.items[2].power_w;          // the middle OFF 0 W reading
    harness.backend.routeAppliance("Fan", ok(body));
    const again = await openDevice("ap-sparse");
    const c = chart(again, "Fan");
    const sparseBase = Number(c.svg.getAttribute("height")) - 48;
    const dots = [...c.svg.querySelectorAll(".ap-point")].map(dot => Number(dot.getAttribute("cy")));
    t.eq(dots.length, 4, "no dot for the missing power");
    t.eq(dots.filter(cy => Math.abs(cy - sparseBase) < 0.6).length, 2, "two 0 W dots on the axis");
    t.eq([c.off, c.on], [3, 2], "the recorded states are all still drawn");
    t.eq(appState(again, "applianceModule.drawn.segments.Fan").filter(s => s.record.power === null).length, 1,
        "the missing value is kept as missing");
};

SCENARIOS.hist_gaps_never_off = async t => {
    const win = await openDevice("ap-transitions");
    const drawn = appState(win, "applianceModule.drawn");
    for (const name of ["Fan", "LED"]) {
        const gaps = drawn.stretches[name].filter(s => s.kind === "none" && s.to - s.from > 5 * 60000);
        t.eq(gaps.length, 1, `${name}: the 10-minute gap (less the 60 s hold) is one no-record stretch`);
        const [gap] = gaps;
        t.ok(drawn.segments[name].every(s => s.to <= gap.from || s.from >= gap.to), `${name}: no reading held into the gap`);
        const svg = chart(win, name).svg;
        const width = Number(svg.getAttribute("width"));
        const px = ms => PAD.left + ((ms - drawn.start) / (drawn.end - drawn.start)) * (width - PAD.left - PAD.right);
        const [gx0, gx1] = [px(gap.from) + 1, px(gap.to) - 1];
        const covering = [...svg.querySelectorAll(".ap-band rect[data-source]")].filter(rect => {
            const x0 = Number(rect.getAttribute("x"));
            return x0 < gx1 && x0 + Number(rect.getAttribute("width")) > gx0;
        });
        t.eq(covering.length, 0, `${name}: no ON or OFF band inside the gap`);
        t.ok(svg.querySelector(".ap-band--none"), `${name}: hatched no-record background`);
        t.ok((chart(win, name).path.match(/M/g) || []).length >= 2, `${name}: power line broken at the gap`);
    }
    t.ok(ui(win).caption[0].includes("never as OFF"), "caption says gaps are not OFF");
};

SCENARIOS.hist_duplicate_timestamps = async t => {
    const win = await openDevice("ap-dup-time");
    const u = ui(win);
    t.eq([u.Fan.pill, u.LED.pill], ["ON", "ON"], "the later reading at the same time is the latest");
    const segments = appState(win, "applianceModule.drawn.segments.Fan");
    const zero = segments.filter(s => s.to === s.from);
    t.eq(zero.length, 1, "the earlier same-time reading has no width");
    t.eq(zero[0].record.state, "OFF", "and is the earlier one");
    t.eq(segments.length, apBody("ap-dup-time", "Fan").items.length, "no reading lost");

    harness.backend = new FakeBackend();
    const body = apBody("ap-on", "LED");
    body.items.push(clone(body.items[3]));
    body.pagination.returned += 1;
    body.pagination.total += 1;
    harness.backend.routeAppliance("LED", ok(body));
    const again = await openDevice("ap-on");
    t.eq(chart(again, "LED").on, apBody("ap-on", "LED").items.length, "a repeated reading is drawn once");
    t.ok(ui(again).caption.some(line => line.includes("1 repeated reading was counted once.")), "and reported");
};

SCENARIOS.hist_sparse_readings = async t => {
    const win = await openDevice("ap-sparse");
    const segments = appState(win, "applianceModule.drawn.segments.Fan");
    t.eq(segments.length, 5, "all five readings");
    t.ok(segments.every(s => s.to - s.from <= 60000), "no reading drawn for more than 60 s");
    t.eq(chart(win, "Fan").points, 5, "each reading marked");
    const gaps = appState(win, "applianceModule.drawn.stretches.Fan").filter(s => s.kind === "none");
    t.ok(gaps.length >= 4, `long stretches without a record (${gaps.length})`);
    t.ok(ui(win).caption.some(line => line.startsWith("Fan: 5 readings from")), "caption counts");
};

SCENARIOS.hist_empty_histories = async t => {
    const win = await openDevice("ap-empty");
    const u = ui(win);
    for (const name of ["Fan", "LED"]) {
        t.eq(chart(win, name).empty, { title: `No ${name} readings stored`, text: `No ${name} readings are stored for ap-empty.` }, `${name} empty`);
        t.eq(u[name].power, DASH, `${name}: no power invented`);
        t.has(u[name].note, `No ${name} readings are stored for this device.`, `${name}: card says so`);
    }
    t.eq(u.historyState, "empty", "history empty");
    t.eq(u.legend, false, "no legend");
    t.eq(u.state, "empty", "status empty");
    const one = await openDevice("ap-fan-only");
    t.ok(chart(one, "Fan").drawn, "Fan drawn");
    t.eq(chart(one, "LED").empty && chart(one, "LED").empty.title, "No LED readings stored", "LED empty on its own");
    t.has(ui(one).message, "No LED readings are stored.", "status names the missing appliance");
};

SCENARIOS.hist_mixed_sources = async t => {
    const win = await openDevice("ap-transitions");
    t.eq(chart(win, "Fan").sources, ["esp32", "simulated"], "each band keeps its source");
    const counts = apBody("ap-transitions", "Fan").items.reduce((acc, item) => {
        acc[item.source] = (acc[item.source] || 0) + 1;
        return acc;
    }, {});
    t.ok(ui(win).caption.some(line => line.includes(`source: ESP32 (${counts.esp32}), Simulated (${counts.simulated})`)),
        "sources counted in the caption");
};

SCENARIOS.hist_newest_1000_only = async t => {
    const win = await openDevice("ap-many");
    const u = ui(win);
    for (const name of ["Fan", "LED"]) {
        t.ok(u.caption.some(line => line.startsWith(`${name}: 1,000 readings from`)
            && line.includes("The backend returned the newest 1,000 of 1,200 stored; older ones are not shown.")),
            `${name}: truncation stated`);
        t.eq(chart(win, name).on, 1000, `${name}: 1,000 bands`);
    }
    t.not(u.caption.join(" "), "complete", "not called complete");
};

SCENARIOS.hist_no_interpolation = async t => {
    const win = await openDevice("ap-transitions");
    for (const name of ["Fan", "LED"]) {
        const path = chart(win, name).path;
        t.ok(/^M[\d.\s]+(\s*[MHV][\d.\s]+)*$/.test(path), `${name}: only steps (M, H, V), no slopes or curves`);
        t.ok(!/[LCQSTA]/.test(path), `${name}: no interpolated segments`);
    }
};

SCENARIOS.hist_shared_time_axis = async t => {
    const win = await openDevice("ap-transitions");
    const drawn = appState(win, "applianceModule.drawn");
    t.ok(drawn.start < drawn.end, "one time range");
    const fan = chart(win, "Fan").svg;
    const led = chart(win, "LED").svg;
    const labels = svg => [...svg.querySelectorAll("text")].filter(node => /:\d\d$/.test(node.textContent))
        .map(node => `${node.textContent}@${node.getAttribute("x")}`);
    t.eq(labels(fan), labels(led), "the same time labels at the same places");
    t.has(ui(win).caption[0], "Times in your browser's time zone", "time zone named");
    t.ok(/UTC[+-]\d\d:\d\d/.test(ui(win).caption[0]), "with its UTC offset");
};

SCENARIOS.hist_nothing_in_last_24_hours = async t => {
    const win = await openDevice("ap-old-only");
    const u = ui(win);
    const c = chart(win, "Fan");
    t.eq(c.empty && c.empty.title, "No Fan readings in the last 24 hours", "empty chart");
    t.has(c.empty.text, "30 h before the request", "names the age");
    t.eq([u.Fan.pill, u.Fan.badge], ["OFF", "Stale"], "latest still shown, as old");
};

SCENARIOS.hist_accessibility = async t => {
    const win = await openDevice("ap-transitions");
    const doc = win.document;
    for (const name of ["Fan", "LED"]) {
        const svg = chart(win, name).svg;
        t.eq(svg.getAttribute("role"), "img", `${name}: image`);
        const title = doc.getElementById(svg.getAttribute("aria-labelledby"));
        const desc = doc.getElementById(svg.getAttribute("aria-describedby"));
        t.has(title && title.textContent, `${name}: recorded power and on/off state`, `${name}: title`);
        t.ok(desc && new RegExp(`^${name}: \\d+ recorded readings: \\d+ ON and \\d+ OFF; power from`).test(desc.textContent),
            `${name}: description (${desc && desc.textContent})`);
    }
    t.eq(doc.getElementById("appliancesCards").getAttribute("aria-label"), "Latest recorded Fan and LED readings", "cards labelled");
    t.has(doc.getElementById("apFanState").getAttribute("aria-label"), "Fan recorded", "state labelled");
    t.ok(doc.querySelector("#appliancesStatus [role=status]"), "status announced");
    t.ok(doc.querySelector('#appliancesToolbar label[for="analyticsDevice"]'), "device field labelled, in this toolbar");
};

SCENARIOS.hist_resize_redraws_without_requests = async t => {
    const win = await openDevice("ap-on");
    const before = chart(win, "Fan").width;
    const calls = harness.backend.calls.length;
    frame.style.width = "700px";
    win.dispatchEvent(new win.Event("resize"));
    await settle();
    const after = chart(win, "Fan").width;
    t.ok(after < before, `redrawn narrower (${before} -> ${after})`);
    t.eq(chart(win, "LED").width, after, "both charts the same width");
    t.eq(harness.backend.calls.length, calls, "no request on resize");
};

// ---------- Requests and state ----------

SCENARIOS.req_exact_requests = async t => {
    const win = await openDevice("ap-on");
    const calls = harness.backend.apiCalls();
    t.eq(calls[0].path, "/api/v1/devices", "device list first");
    t.eq(calls[0].params, { limit: "1000" }, "device list page");
    expectApplianceCalls(t, calls.slice(1), "ap-on", "ap-on");
    t.eq(calls.length, 4, "nothing else");
    t.ok(calls.every(call => !call.paramNames.some(name => /time|offset/.test(name))), "no time filters");
    t.eq(ui(win).state, "ready", "loaded");
};

SCENARIOS.req_shared_device_selection = async t => {
    const win = await openDevice("ap-on");
    const doc = win.document;
    t.eq(doc.querySelectorAll("select").length - doc.querySelectorAll("#overviewView select, #analyticsView select:not(#analyticsDevice)").length,
        1, "one Device field outside the Overview demos");
    t.eq(ui(win).deviceFieldIn, "appliances", "shown in the Appliances toolbar");
    await chooseDevice(win, "ap-off");
    t.eq(localStorage.getItem(STORAGE_KEY), "ap-off", "only the device ID is saved");
    t.eq(Object.keys(localStorage).length, 1, "no other storage key");
    t.eq(ui(win).Fan.pill, "OFF", "ap-off shown");
    await navigate(win, "#energy");
    await settle();
    t.eq([ui(win).deviceFieldIn, doc.getElementById("analyticsDevice").value], ["energy", "ap-off"], "Energy uses the same device");
    t.ok(harness.backend.calls.some(call => call.path === SUMMARY_PATH && call.params.device_id === "ap-off"
        && !call.paramNames.includes("start_time")), "energy loaded for ap-off");
    await chooseDevice(win, "ap-on");
    t.eq(appState(win, "applianceModule.history.Fan"), null, "ap-off appliance data discarded at once");
    await navigate(win, "#occupancy");
    await settle();
    t.eq([ui(win).deviceFieldIn, doc.getElementById("occupancyHistory").dataset.state], ["occupancy", "ready"], "Occupancy follows");
    t.eq(appState(win, "occupancyModule.history.deviceId"), "ap-on", "occupancy for ap-on");
    await navigate(win, "#appliances");
    await settle();
    const u = ui(win);
    t.eq([u.selected, u.deviceFieldIn, u.Fan.pill], ["ap-on", "appliances", "ON"], "back with ap-on");
    t.eq(harness.backend.calls.filter(call => call.path === "/api/v1/devices").length, 1, "device list read once");
};

SCENARIOS.req_device_change_while_pending = async t => {
    const win = await openDevice("ap-on");
    harness.backend.holding = true;
    await chooseDevice(win, "ap-off");
    const u = ui(win);
    t.eq([u.Fan.state, u.LED.state], ["loading", "loading"], "loading after the change");
    t.eq([u.Fan.power, u.LED.power, u.Fan.pill], [DASH, DASH, DASH], "ap-on's values hidden at once");
    t.eq([chart(win, "Fan").drawn, chart(win, "LED").drawn], [false, false], "ap-on's charts removed at once");
    await chooseDevice(win, "ap-stale");
    const offCalls = harness.backend.apCalls("ap-off");
    t.ok(offCalls.length === 3 && offCalls.every(call => call.aborted), "ap-off requests cancelled");
    await harness.backend.release();
    const after = ui(win);
    t.eq(after.selected, "ap-stale", "selected");
    t.eq(appState(win, "applianceModule.history.Fan.deviceId"), "ap-stale", "only ap-stale's data");
    t.eq(after.Fan.badge, "Stale", "ap-stale's latest");
};

SCENARIOS.req_late_old_device_response_ignored = async t => {
    const win = await openDevice("ap-on");
    harness.backend.holding = true;
    harness.backend.ignoreAbort = true;      // the old answers still arrive
    await chooseDevice(win, "ap-off");
    await chooseDevice(win, "ap-fan-on");
    await harness.backend.release(call => call.params.device_id === "ap-fan-on");
    await harness.backend.release(call => call.params.device_id === "ap-off");
    const u = ui(win);
    t.eq(appState(win, "applianceModule.history.Fan.deviceId"), "ap-fan-on", "late Fan answer ignored");
    t.eq(appState(win, "applianceModule.history.LED.deviceId"), "ap-fan-on", "late LED answer ignored");
    t.eq(appState(win, "applianceModule.energy.deviceId"), "ap-fan-on", "late summary ignored");
    t.eq([u.Fan.pill, u.Fan.power], ["ON", "45.2"], "ap-fan-on's Fan, not ap-off's");
};

SCENARIOS.req_leaving_view_cancels = async t => {
    const win = await openDevice("ap-on");
    harness.backend.holding = true;
    await clickRefresh(win);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    const pending = harness.backend.apCalls().filter(call => !call.answered);
    t.eq(pending.length, 3, "appliance requests pending");
    await navigate(win, "#overview");
    t.ok(pending.every(call => call.aborted), "cancelled when leaving");
    t.eq(appState(win, "applianceModule.request"), null, "no load in progress");
    harness.backend.holding = false;
    harness.backend.held = [];
    const count = harness.backend.calls.length;
    await navigate(win, "#appliances");
    await settle();
    t.eq(harness.backend.calls.length, count, "the earlier data is still current: nothing reloaded");
    t.eq(ui(win).Fan.pill, "ON", "data shown");

    // A first load stopped by leaving resumes on return.
    harness.backend = new FakeBackend();
    harness.backend.holding = true;
    await chooseDevice(win, "ap-off");
    await navigate(win, "#overview");
    t.ok(harness.backend.apCalls("ap-off").every(call => call.aborted), "ap-off load cancelled");
    harness.backend.holding = false;
    harness.backend.held = [];
    await navigate(win, "#appliances");
    await settle();
    t.eq(harness.backend.apCalls("ap-off").filter(call => call.answered).length, 3, "loaded on return");
    t.eq(ui(win).Fan.pill, "OFF", "ap-off shown");
};

SCENARIOS.req_one_appliance_fails = async t => {
    harness.backend.routeAppliance("Fan", FX.errors.appliances_503);
    const win = await openDevice("ap-on");
    const u = ui(win);
    t.eq(u.state, "error", "status error");
    t.eq(u.message, "Could not load Fan readings (database unavailable, HTTP 503). Use Refresh to try again.", "names the failed part");
    t.eq([u.Fan.state, u.Fan.power], ["error", DASH], "Fan not available");
    t.has(u.Fan.note, "The database is unavailable (HTTP 503).", "Fan says why");
    t.eq(chart(win, "Fan").empty && chart(win, "Fan").empty.title, "Fan history not available", "Fan chart says so");
    t.eq([u.LED.state, u.LED.pill], ["ready", "ON"], "LED still shown");
    t.ok(chart(win, "LED").drawn, "LED chart still drawn");
    t.has(u.Fan.energy, "Wh", "energy still shown");
};

SCENARIOS.req_energy_fails_alone = async t => {
    harness.backend.route(SUMMARY_PATH, FX.errors.summary_503);
    const u = ui(await openDevice("ap-on"));
    t.eq(u.message, "Could not load 24-hour energy (database unavailable, HTTP 503). Use Refresh to try again.", "names the failed part");
    t.eq([u.Fan.energy, u.LED.energy], ["Not available", "Not available"], "energy not available");
    t.eq([u.Fan.state, u.LED.state], ["ready", "ready"], "readings still shown");
};

SCENARIOS.req_failed_refresh_keeps_previous = async t => {
    const win = await openDevice("ap-on");
    const before = ui(win);
    for (const path of ["/api/v1/devices", AP_PATH, SUMMARY_PATH]) harness.backend.route(path, { network: true });
    await clickRefresh(win);
    const u = ui(win);
    t.eq(u.state, "stale", "status: earlier values kept");
    t.has(u.message, "could not be reached", "says why");
    t.has(u.message, "Values marked out of date are from an earlier update.", "points at the marks");
    t.eq([u.Fan.power, u.LED.power, u.Fan.pill], [before.Fan.power, before.LED.power, before.Fan.pill], "values kept");
    t.eq([u.Fan.outdated, u.LED.outdated], [true, true], "cards marked");
    t.has(u.Fan.note, "Out of date: received at", "card says so");
    t.has(u.outdated, "Out of date: Fan readings, LED readings, 24-hour energy could not be refreshed", "page marked");
    t.has(u.historyOutdated, "Out of date: the Fan and LED history could not be refreshed", "charts marked");
    t.ok(chart(win, "Fan").drawn && chart(win, "LED").drawn, "charts kept");
    t.has(u.Fan.energy, "(out of date)", "energy marked");
    t.ok(u.toasts.some(toast => toast.startsWith("Refresh failed:")), "notification");

    // Only the LED failing: the Fan is fresh, the LED marked.
    harness.backend = new FakeBackend();
    harness.backend.routeAppliance("LED", FX.errors.appliances_503);
    await clickRefresh(win);
    const partial = ui(win);
    t.eq([partial.Fan.outdated, partial.LED.outdated], [false, true], "only the LED marked");

    harness.backend = new FakeBackend();
    await clickRefresh(win);
    const recovered = ui(win);
    t.eq([recovered.state, recovered.outdated, recovered.historyOutdated, recovered.Fan.outdated, recovered.LED.outdated],
        ["ready", null, null, false, false], "recovered");
};

SCENARIOS.req_api_errors = async t => {
    const cases = {
        403: "Access denied (HTTP 403): the history endpoints answer only on the computer running the backend.",
        404: "Device ap-on was not found (HTTP 404). Use Refresh to reload the device list.",
        422: "The backend rejected the request as invalid (HTTP 422).",
        503: "The database is unavailable (HTTP 503). Try again later with Refresh."
    };
    for (const [status, message] of Object.entries(cases)) {
        harness.backend = new FakeBackend();
        harness.backend.route(AP_PATH, FX.errors[`appliances_${status}`]);
        harness.backend.route(SUMMARY_PATH, FX.errors[`summary_${status}`]);
        const win = await openDevice("ap-on");
        const u = ui(win);
        t.eq([u.state, u.message], ["error", message], `HTTP ${status}`);
        t.eq(chart(win, "Fan").empty && chart(win, "Fan").empty.text, message, `HTTP ${status}: chart`);
        t.eq(u.Fan.note, `Not available: ${message}`, `HTTP ${status}: card`);
        t.eq(u.source, "Source: not loaded", `HTTP ${status}: no source`);
        t.eq(u.historyState, "error", `HTTP ${status}: history error`);
    }
    harness.backend = new FakeBackend();
    harness.backend.route(AP_PATH, { network: true });
    harness.backend.route(SUMMARY_PATH, { network: true });
    t.has(ui(await openDevice("ap-on")).message, "could not be reached", "network");
    harness.backend = new FakeBackend();
    harness.backend.route("/api/v1/devices", { status: 500, body: { detail: "Internal server error." } });
    const failed = ui(await openDevice("ap-on"));
    t.eq([failed.state, failed.message], ["error", "Unexpected response from the backend (HTTP 500)."], "device list failure");
    t.eq(failed.refreshDisabled, false, "Refresh available");
};

SCENARIOS.req_no_polling = async t => {
    const win = await openDevice("ap-on");
    const count = harness.backend.calls.length;
    await wait(2500);
    t.eq(harness.backend.calls.length, count, "no request while idle");
    t.eq(ui(win).state, "ready", "still ready");
};

SCENARIOS.req_no_duplicate_requests = async t => {
    const win = await openDevice("ap-on");
    t.eq(harness.backend.apCalls().length, 3, "one load");
    await navigate(win, "#overview");
    await navigate(win, "#appliances");
    t.eq(harness.backend.apCalls().length, 3, "no reload when shown again");
    harness.backend.holding = true;
    win.document.getElementById("appliancesRefresh").click();
    win.document.getElementById("appliancesRefresh").click();
    await settle();
    t.eq(harness.backend.calls.filter(call => call.path === "/api/v1/devices").length, 2, "one refresh at a time");
    await harness.backend.release();
    await harness.backend.release();
    t.eq(harness.backend.apCalls().length, 6, "one more load");
    await chooseDevice(win, "ap-on");
    t.eq(harness.backend.apCalls().length, 6, "choosing the same device sends nothing");
};

// ---------- Wording and layout ----------

const FORBIDDEN_CLAIMS = /\b(real[- ]time|live (data|reading|readings|power|state|appliance)|currently (on|off|running)|(is|are) (on|off) now|(appliance|fan|led|sensor|ESP32|device)s? (is |are )?connected|measured savings?|adaptive learning|online learning|learns? from)\b/i;

SCENARIOS.ui_no_live_or_hardware_claims = async t => {
    for (const device of ["ap-on", "ap-transitions", "ap-stale", "ap-empty", "ap-off-power"]) {
        harness.backend = new FakeBackend();
        const win = await openDevice(device);
        const view = text(win.document.getElementById("appliancesView"));
        const match = view.match(FORBIDDEN_CLAIMS);
        t.ok(!match, `${device}: no live or hardware claim (${match && match[0]})`);
        t.has(view, "not a live view of the appliances", `${device}: says it is not live`);
        t.has(view, "A stored reading is not evidence that any physical appliance is present or reporting now.", `${device}: no hardware claim`);
        t.has(view, "No appliance is switched from this page.", `${device}: no control`);
    }
};

function layoutProblems(win) {
    const doc = win.document;
    const view = doc.getElementById("appliancesView");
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
        for (const device of ["ap-transitions", "ap-off-power", "ap-empty"]) {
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
