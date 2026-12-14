// Test only: cross-module browser scenarios for the dashboard (Task 15F-K).
//
// Each scenario loads the real dashboard (index.html and js/app.js) in an
// iframe. fetch_stub.js routes the dashboard's fetch calls to Backend
// below, which forwards each one, unchanged, to a real backend on a
// temporary database (through the harness server's /__api/ path) and
// records it. Backend can also: be "down" (no answer: a network error),
// hold answers back and release them later (slow network, late answers
// after a cancellation), answer with a real 503 body recorded with the
// database missing, change a query before forwarding it (to get the
// backend's real 404 or 422), or edit a copy of a real answer (malformed
// data). Every answer not taken unchanged from the backend is reported in
// madeUp. Results are posted to the pytest server at /__results.
"use strict";

const APP_URL = "/dashboard/frontend/__harness_index.html";
const API_ORIGIN = "http://127.0.0.1:8000";
const API_PREFIX = "/__api";
const STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
const UNREACHABLE = "could not be reached";
const DEVICES_PATH = "/api/v1/devices";

let FX = null;
const madeUp = new Set();
const harness = window.__harness = { backend: null, errors: [] };
harness.fetch = (win, url, init) => harness.backend.fetch(win, url, init);
harness.pageError = message => harness.errors.push(message);

const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

// Waits until check() is true; fails the scenario after ms.
async function until(check, label, ms = 8000) {
    const end = Date.now() + ms;
    for (;;) {
        let value = false;
        try {
            value = check();
        } catch (error) {
            value = false;
        }
        if (value) return value;
        if (Date.now() > end) throw new Error(`timed out waiting for: ${label}`);
        await wait(20);
    }
}

// ---------- Modules ----------

const VIEW_NAMES = ["overview", "energy", "occupancy", "appliances", "alerts"];
const TITLES = { overview: "Overview", energy: "Energy Analytics", occupancy: "Occupancy", appliances: "Appliances", alerts: "Anomaly Alerts" };

const MODULES = {
    energy: {
        view: "analyticsView", status: "analyticsStatus", message: "analyticsFreshness", refresh: "analyticsRefresh",
        toolbar: "analyticsToolbar", outdated: "analyticsOutdated",
        loaded: "energyAnalytics.loadedDeviceId",
        busy: "Boolean(energyAnalytics.request || energyAnalytics.savingsRequest)",
        paths: ["/api/v1/energy/summary", "/api/v1/energy/history", "/api/v1/energy/recommendations", "/api/v1/energy/savings-simulation"]
    },
    occupancy: {
        view: "occupancyView", status: "occupancyStatus", message: "occupancyFreshness", refresh: "occupancyRefresh",
        toolbar: "occupancyToolbar", outdated: "occupancyOutdated",
        loaded: "occupancyModule.loadedDeviceId",
        busy: "Boolean(occupancyModule.request)",
        paths: ["/api/v1/history/occupancy", "/api/v1/history/environment"]
    },
    appliances: {
        view: "appliancesView", status: "appliancesStatus", message: "appliancesFreshness", refresh: "appliancesRefresh",
        toolbar: "appliancesToolbar", outdated: "appliancesOutdated",
        loaded: "applianceModule.loadedDeviceId",
        busy: "Boolean(applianceModule.request)",
        paths: ["/api/v1/history/appliances", "/api/v1/energy/summary"]
    },
    alerts: {
        view: "alertsView", status: "alertsStatus", message: "alertsFreshness", refresh: "alertsRefresh",
        toolbar: "alertsToolbar", outdated: "alertsOutdated",
        loaded: "(alertsModule.list && alertsModule.summary && alertsModule.summary.deviceId === alertsModule.list.deviceId ? alertsModule.list.deviceId : null)",
        busy: "Boolean(alertsModule.request || alertsModule.pageRequest)",
        paths: ["/api/v1/alerts"]
    }
};
const MODULE_NAMES = Object.keys(MODULES);
const VIEW_IDS = { overview: "overviewView", ...Object.fromEntries(MODULE_NAMES.map(name => [name, MODULES[name].view])) };

// What one complete load of a module requests (after the device list).
const LOAD_COUNTS = {
    energy: { "/api/v1/energy/summary": 1, "/api/v1/energy/history": 1, "/api/v1/energy/recommendations": 1, "/api/v1/energy/savings-simulation": 1 },
    occupancy: { "/api/v1/history/occupancy": 1, "/api/v1/history/environment": 1 },
    appliances: { "/api/v1/history/appliances": 2, "/api/v1/energy/summary": 1 },
    alerts: { "/api/v1/alerts": 4 }  // the list and three counts
};

// ---------- The backend ----------

class Backend {
    constructor() {
        this.calls = [];
        this.down = false;
        this.rules = [];         // [{ match(call), answer(call) }]: the first match answers
        this.holding = false;    // hold matching answers until release()
        this.holdFilter = () => true;
        this.held = [];
        this.ignoreAbort = false; // deliver even after an abort (a late answer)
    }

    when(match, answer) {
        this.rules.push({ match, answer });
        return this;
    }

    clearRules() {
        this.rules = [];
    }

    async real(call, query = call.query) {
        const response = await window.fetch(`${API_PREFIX}${call.path}${query ? `?${query}` : ""}`,
            { method: call.method, cache: "no-store" });
        return { status: response.status, raw: await response.text() };
    }

    async answer(call) {
        if (this.down) {
            madeUp.add("network");
            return { network: true };
        }
        for (const rule of this.rules) {
            if (!rule.match(call)) continue;
            const spec = rule.answer(call);
            if (!spec) continue;
            if (spec.network) madeUp.add("network");
            if (spec.recorded) {
                madeUp.add("recorded-503");
                const answer = FX.errors503[call.path];
                return { status: answer.status, raw: JSON.stringify(answer.body) };
            }
            if (spec.params) {
                madeUp.add("changed-query");
                const params = new URLSearchParams(call.query);
                Object.entries(spec.params).forEach(([key, value]) => params.set(key, value));
                return this.real(call, params.toString());
            }
            if (spec.edit) {
                madeUp.add("edited-real");
                const real = await this.real(call);
                if (spec.raw !== undefined) return { status: real.status, raw: spec.raw };
                const body = JSON.parse(real.raw);
                spec.edit(body, call);
                return { status: real.status, raw: JSON.stringify(body) };
            }
            return spec;
        }
        return this.real(call);
    }

    fetch(win, url, init) {
        const parsed = new URL(url);
        const call = {
            origin: parsed.origin,
            path: parsed.pathname,
            query: parsed.search.replace(/^\?/, ""),
            params: Object.fromEntries(parsed.searchParams),
            method: String(init.method || "GET").toUpperCase(),
            view: String(win.location.hash || "").replace(/^#/, "") || "overview",
            selected: (() => { try { return win.eval("energyAnalytics.selectedDeviceId"); } catch (e) { return null; } })(),
            aborted: false,
            answered: false
        };
        this.calls.push(call);
        return new Promise((resolve, reject) => {
            const deliver = spec => {
                if ((call.aborted && !this.ignoreAbort) || call.answered) return;
                call.answered = true;
                if (spec.network) {
                    reject(new win.TypeError("Failed to fetch"));
                    return;
                }
                resolve({
                    ok: spec.status >= 200 && spec.status < 300,
                    status: spec.status,
                    text: async () => spec.raw,
                    json: async () => JSON.parse(spec.raw)
                });
            };
            if (init.signal) {
                const onAbort = () => {
                    if (call.answered) return;
                    call.aborted = true;
                    if (!this.ignoreAbort) reject(new win.DOMException("The operation was aborted.", "AbortError"));
                };
                if (init.signal.aborted) onAbort();
                else init.signal.addEventListener("abort", onAbort);
            }
            call.hold = this.holding && call.path.startsWith("/api/") && this.holdFilter(call);
            this.answer(call).then(spec => {
                if (call.hold) {
                    call.queued = true;
                    this.held.push({ call, deliver: () => deliver(spec) });
                } else {
                    deliver(spec);
                }
            }, error => reject(error));
        });
    }

    // Answers of held calls arrive in the order given (default: as sent).
    async release(filter = () => true, newestFirst = false) {
        await until(() => this.calls.filter(c => c.hold && filter(c)).every(c => c.queued), "held answers ready");
        let releasing = this.held.filter(item => filter(item.call));
        this.held = this.held.filter(item => !filter(item.call));
        if (newestFirst) releasing = releasing.reverse();
        for (const item of releasing) {
            item.deliver();
            await wait(10);
        }
        await wait(50);
    }

    apiCalls(filter = () => true) {
        return this.calls.filter(call => call.path.startsWith("/api/") && filter(call));
    }
}

// ---------- Dashboard page ----------

let frame = null;

async function openApp(hash = "", options = {}) {
    closeApp();
    localStorage.clear();
    if (options.saved !== undefined) localStorage.setItem(STORAGE_KEY, options.saved);
    frame = document.createElement("iframe");
    frame.style.width = `${options.width || 1440}px`;
    const loaded = new Promise(resolve => frame.addEventListener("load", resolve, { once: true }));
    frame.src = APP_URL + hash;
    document.getElementById("frames").appendChild(frame);
    await loaded;
    await wait(30);
    return frame.contentWindow;
}

function closeApp() {
    if (frame) frame.remove();
    frame = null;
}

const js = (win, expression) => win.eval(expression);
const byId = (win, id) => win.document.getElementById(id);
const text = element => (element ? element.textContent.replace(/\s+/g, " ").trim() : null);
const stateOf = (win, name) => byId(win, MODULES[name].status).dataset.state;
const messageOf = (win, name) => text(byId(win, MODULES[name].message));
const loadedOf = (win, name) => js(win, MODULES[name].loaded);
const busy = (win, name) => js(win, MODULES[name].busy);
const chip = win => ({ state: byId(win, "apiStatus").dataset.state, text: text(byId(win, "apiStatus")) });
const shown = (win, id) => { const element = byId(win, id); return Boolean(element) && !element.hidden && element.checkVisibility(); };

async function settled(win, name, label = name) {
    await until(() => !busy(win, name) && stateOf(win, name) !== "loading", `${label} settled`);
    await wait(30);
}

async function go(win, view) {
    if (String(win.location.hash).replace(/^#/, "") !== view) {
        win.location.hash = view;
        await until(() => !byId(win, VIEW_IDS[view]).hidden, `${view} shown`);
    }
    await wait(20);
}

async function visit(win, name) {
    await go(win, name);
    await settled(win, name);
}

async function chooseDevice(win, deviceId) {
    const select = byId(win, "analyticsDevice");
    select.value = deviceId;
    select.dispatchEvent(new win.Event("change", { bubbles: true }));
    await wait(20);
}

async function refresh(win, name) {
    byId(win, MODULES[name].refresh).click();
    await wait(20);
    await settled(win, name, `${name} after Refresh`);
}

// The view's text without the shared Device field (whose options name every device).
function viewText(win, view) {
    const copy = byId(win, VIEW_IDS[view]).cloneNode(true);
    copy.querySelectorAll("select").forEach(select => select.remove());
    return copy.textContent.replace(/\s+/g, " ");
}

function otherDevicesIn(win, view, deviceId) {
    const content = viewText(win, view);
    return FX.devices.filter(id => id !== deviceId && new RegExp(`\\b${id}\\b`).test(content));
}

const isDataPath = (name, call) => MODULES[name].paths.includes(call.path);
const isModuleCall = name => call => call.view === name && isDataPath(name, call);

function countByPath(calls) {
    const counts = {};
    calls.forEach(call => { counts[call.path] = (counts[call.path] || 0) + 1; });
    return counts;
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

// A module shows the device's own data, fully loaded and current.
// mentioned: devices the view may name (a removed device's note).
function expectLoaded(t, win, name, deviceId, label, mentioned = []) {
    t.eq(loadedOf(win, name), deviceId, `${label}: ${name} loaded`);
    t.ok(!["error", "loading", "idle"].includes(stateOf(win, name)), `${label}: ${name} state ${stateOf(win, name)} (${messageOf(win, name)})`);
    t.eq(otherDevicesIn(win, name, deviceId).filter(id => !mentioned.includes(id)), [], `${label}: ${name} shows no other device`);
    t.ok(!shown(win, MODULES[name].outdated), `${label}: ${name} not marked out of date`);
}

const SCENARIOS = {};

// ---------- Navigation and module lifecycle ----------

SCENARIOS.nav_active_state_and_title_for_every_module = async t => {
    const win = await openApp("", { saved: "int-room" });
    const doc = win.document;
    for (const view of [...VIEW_NAMES, "overview", "alerts", "energy"]) {
        doc.querySelector(`.nav-item[data-view="${view}"]`).click();
        await until(() => !byId(win, VIEW_IDS[view]).hidden, `${view} shown`);
        const active = [...doc.querySelectorAll(".nav-item.is-active")].map(item => item.dataset.view);
        t.eq(active, [view], `${view}: one active link`);
        t.eq([...doc.querySelectorAll('.nav-item[aria-current="page"]')].map(item => item.dataset.view), [view], `${view}: aria-current`);
        t.eq(text(byId(win, "pageTitle")), TITLES[view], `${view}: page title`);
        t.eq(VIEW_NAMES.filter(name => !byId(win, VIEW_IDS[name]).hidden), [view], `${view}: only this view shown`);
        if (view !== "overview") {
            t.eq(doc.querySelector('label[for="analyticsDevice"]').parentElement.id, MODULES[view].toolbar, `${view}: Device field in this view`);
            await settled(win, view);
        }
    }
    t.eq(doc.querySelectorAll("#analyticsDevice").length, 1, "one Device field");
    // Browser history moves between modules too.
    win.history.back();
    await until(() => !byId(win, VIEW_IDS.alerts).hidden, "back to alerts");
    t.eq([...doc.querySelectorAll(".nav-item.is-active")].map(item => item.dataset.view), ["alerts"], "back: alerts active");
    t.eq(text(byId(win, "pageTitle")), "Anomaly Alerts", "back: title");
    win.location.hash = "#no-such-view";
    await until(() => !byId(win, "overviewView").hidden, "unknown hash shows the overview");
    t.eq([...doc.querySelectorAll(".nav-item.is-active")].map(item => item.dataset.view), ["overview"], "unknown hash: overview active");
};

SCENARIOS.nav_requests_only_for_the_shown_module = async t => {
    const backend = harness.backend;
    const win = await openApp("", { saved: "int-room" });
    await wait(400);
    t.eq(backend.apiCalls().length, 0, "the overview loads no module data");
    t.eq(backend.calls.filter(call => call.path === "/health").length, 1, "one health check");
    for (const name of MODULE_NAMES) {
        const before = backend.calls.length;
        await visit(win, name);
        const calls = backend.calls.slice(before);
        const foreign = calls.filter(call => call.path !== DEVICES_PATH && !isDataPath(name, call));
        t.eq(foreign.map(call => call.path), [], `${name}: only its own endpoints`);
        t.ok(calls.every(call => call.view === name), `${name}: requests only while shown`);
        t.eq(countByPath(calls.filter(call => call.path !== DEVICES_PATH)), LOAD_COUNTS[name], `${name}: one complete load`);
        expectLoaded(t, win, name, "int-room", name);
    }
    t.eq(backend.calls.filter(call => call.path === DEVICES_PATH).length, 1, "the device list is read once for all modules");
    await go(win, "overview");
    const count = backend.calls.length;
    await wait(1500);
    t.eq(backend.calls.length, count, "no polling on the overview");
};

SCENARIOS.nav_return_loads_nothing_again = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-room" });
    for (const name of MODULE_NAMES) await visit(win, name);
    const count = backend.calls.length;
    for (let round = 0; round < 2; round += 1) {
        for (const view of VIEW_NAMES) {
            await go(win, view);
            await wait(60);
        }
    }
    t.eq(backend.calls.slice(count).map(call => call.path), [], "returning to loaded modules requests nothing");
    for (const name of MODULE_NAMES) {
        await go(win, name);
        expectLoaded(t, win, name, "int-room", `back on ${name}`);
    }
};

SCENARIOS.nav_no_duplicate_listeners_after_many_visits = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-room" });
    for (let round = 0; round < 3; round += 1) {
        for (const view of VIEW_NAMES) await go(win, view);
    }
    for (const name of MODULE_NAMES) {
        await visit(win, name);
        const before = backend.calls.length;
        await refresh(win, name);
        const calls = backend.calls.slice(before);
        t.eq(calls.filter(call => call.path === DEVICES_PATH).length, 1, `${name}: one device list per Refresh`);
        t.eq(countByPath(calls.filter(call => call.path !== DEVICES_PATH)), LOAD_COUNTS[name], `${name}: one load per Refresh`);
    }
    // One device change: one load in the shown module only.
    await go(win, "occupancy");
    const before = backend.calls.length;
    await chooseDevice(win, "int-quiet");
    await settled(win, "occupancy");
    const calls = backend.calls.slice(before);
    t.eq(countByPath(calls), LOAD_COUNTS.occupancy, "one device change: one occupancy load, nothing else");
};

SCENARIOS.nav_leaving_during_load_ignores_late_answers = async t => {
    for (const name of MODULE_NAMES) {
        harness.backend = new Backend();
        const backend = harness.backend;
        const win = await openApp("", { saved: "int-room" });
        // The device list first (in another module), so the late answers
        // below are this module's own.
        await visit(win, name === "occupancy" ? "alerts" : "occupancy");
        backend.holding = true;
        backend.ignoreAbort = true;
        await go(win, name);
        await until(() => backend.apiCalls(call => call.view === name).length > 0, `${name} requested`);
        await go(win, "overview");
        const pending = backend.apiCalls(call => call.view === name);
        t.ok(pending.every(call => call.aborted || call.answered), `${name}: requests cancelled on leaving`);
        t.eq(stateOf(win, name), "idle", `${name}: status idle`);
        t.has(messageOf(win, name), "Loading stopped when you left this view", `${name}: says so`);
        await backend.release();
        await wait(150);
        t.eq(loadedOf(win, name), null, `${name}: late answers not used`);
        t.eq(stateOf(win, name), "idle", `${name}: still idle after late answers`);
        backend.holding = false;
        backend.ignoreAbort = false;
        await visit(win, name);
        expectLoaded(t, win, name, "int-room", `${name} on return`);
    }
};

// ---------- Shared device selection ----------

SCENARIOS.device_change_from_every_module = async t => {
    const win = await openApp("#energy", { saved: "int-room" });
    const order = { energy: "int-quiet", occupancy: "int-calm", appliances: "int-room", alerts: "int-quiet" };
    for (const name of MODULE_NAMES) {
        await visit(win, name);
        const target = order[name];
        await chooseDevice(win, target);
        await settled(win, name);
        t.eq(byId(win, "analyticsDevice").value, target, `from ${name}: field`);
        t.eq(localStorage.getItem(STORAGE_KEY), target, `from ${name}: saved`);
        expectLoaded(t, win, name, target, `from ${name}`);
        MODULE_NAMES.filter(other => other !== name).forEach(other => {
            t.ok([null, target].includes(loadedOf(win, other)), `from ${name}: ${other} holds no other device (${loadedOf(win, other)})`);
        });
        for (const other of MODULE_NAMES.filter(item => item !== name)) {
            await visit(win, other);
            t.eq(byId(win, "analyticsDevice").value, target, `from ${name}: ${other} field`);
            expectLoaded(t, win, other, target, `from ${name}, then ${other}`);
        }
    }
};

SCENARIOS.device_rapid_switching_in_every_module = async t => {
    const sequence = ["int-quiet", "int-calm", "int-new", "int-room", "int-quiet", "int-calm"];
    for (const name of MODULE_NAMES) {
        harness.backend = new Backend();
        const backend = harness.backend;
        const win = await openApp(`#${name}`, { saved: "int-room" });
        await settled(win, name);
        backend.holding = true;
        backend.ignoreAbort = true;
        for (const deviceId of sequence) await chooseDevice(win, deviceId);
        // Every held answer arrives, newest first: the older ones arrive
        // late. Requests made after that (the alert counts) are not held.
        backend.holding = false;
        await backend.release(() => true, true);
        await settled(win, name);
        await wait(100);
        const target = sequence[sequence.length - 1];
        t.eq(byId(win, "analyticsDevice").value, target, `${name}: field`);
        expectLoaded(t, win, name, target, `${name} after rapid switching`);
        t.ok(backend.apiCalls(call => call.params.device_id && call.params.device_id !== target && isDataPath(name, call))
            .every(call => call.aborted || call.answered), `${name}: older requests cancelled`);
        // Other modules load the final device when shown.
        for (const other of MODULE_NAMES.filter(item => item !== name)) {
            await visit(win, other);
            expectLoaded(t, win, other, target, `${name} switching, then ${other}`);
        }
    }
};

SCENARIOS.device_old_answer_cannot_overwrite_new_device = async t => {
    for (const name of MODULE_NAMES) {
        harness.backend = new Backend();
        const backend = harness.backend;
        const win = await openApp(`#${name}`, { saved: "int-calm" });
        await settled(win, name);
        backend.holding = true;
        backend.ignoreAbort = true;
        backend.holdFilter = call => call.params.device_id === "int-room";
        await chooseDevice(win, "int-room");
        await until(() => backend.held.length > 0, `${name}: int-room held`);
        await chooseDevice(win, "int-quiet");
        await settled(win, name);
        const before = viewText(win, name);
        await backend.release();
        await wait(150);
        expectLoaded(t, win, name, "int-quiet", `${name}: after int-room's late answers`);
        t.eq(viewText(win, name).replace(/\d{1,2}:\d{2}:\d{2}/g, "T"), before.replace(/\d{1,2}:\d{2}:\d{2}/g, "T"),
            `${name}: the late answers changed nothing on screen`);
    }
};

// A Refresh that finds the selected device gone moves every module to the
// new device, including one whose last load had failed (Task 15F-K fix).
SCENARIOS.device_removed_while_another_module_failed = async t => {
    const backend = harness.backend;
    const win = await openApp("#occupancy", { saved: "int-room" });
    await settled(win, "occupancy");
    // The occupancy, appliance and alert loads fail for int-room.
    backend.when(call => ["occupancy", "appliances", "alerts"].includes(call.view) && call.path !== DEVICES_PATH,
        () => ({ recorded: true }));
    for (const name of ["occupancy", "appliances", "alerts"]) {
        await visit(win, name);
        if (name === "occupancy") await refresh(win, name);
        t.ok(["error", "stale"].includes(stateOf(win, name)), `${name}: failed for int-room`);
        t.has(messageOf(win, name), "HTTP 503", `${name}: says why`);
    }
    backend.clearRules();
    // Energy's Refresh finds that int-room is no longer registered.
    const removeRoom = body => {
        body.items = body.items.filter(item => item.device_id !== "int-room");
        body.pagination.returned = body.items.length;
        body.pagination.total = body.items.length;
    };
    backend.when(call => call.path === DEVICES_PATH, () => ({ edit: removeRoom }));
    await visit(win, "energy");
    await refresh(win, "energy");
    const next = FX.devices.filter(id => id !== "int-room")[0];
    t.eq(byId(win, "analyticsDevice").value, next, "the first remaining device is selected");
    t.has(messageOf(win, "energy"), "Device int-room is no longer registered.", "energy says why");
    expectLoaded(t, win, "energy", next, "energy", ["int-room"]);
    for (const name of ["occupancy", "appliances", "alerts"]) {
        await go(win, name);
        await until(() => loadedOf(win, name) === next, `${name} loads ${next} on return`, 6000)
            .catch(error => t.ok(false, `${name}: ${error.message} (state ${stateOf(win, name)}: ${messageOf(win, name)})`));
        await settled(win, name);
        expectLoaded(t, win, name, next, `${name} after the device was removed`);
        t.not(messageOf(win, name), "int-room", `${name}: no message about the removed device`);
    }
    // The other way round: Energy failed, Occupancy's Refresh finds the device gone.
    harness.backend = new Backend();
    const second = harness.backend;
    second.when(call => call.view === "energy" && call.path !== DEVICES_PATH, () => ({ recorded: true }));
    const again = await openApp("#energy", { saved: "int-calm" });
    await settled(again, "energy");
    t.eq(stateOf(again, "energy"), "error", `energy failed for int-calm (${messageOf(again, "energy")})`);
    second.clearRules();
    second.when(call => call.path === DEVICES_PATH, () => ({
        edit: body => {
            body.items = body.items.filter(item => item.device_id !== "int-calm");
            body.pagination.returned = body.items.length;
            body.pagination.total = body.items.length;
        }
    }));
    await visit(again, "occupancy");
    await refresh(again, "occupancy");
    const moved = FX.devices.filter(id => id !== "int-calm")[0];
    expectLoaded(t, again, "occupancy", moved, "occupancy after int-calm was removed", ["int-calm"]);
    await go(again, "energy");
    await until(() => loadedOf(again, "energy") === moved, `energy loads ${moved} on return`, 6000)
        .catch(error => t.ok(false, `energy: ${error.message} (state ${stateOf(again, "energy")}: ${messageOf(again, "energy")})`));
    await settled(again, "energy");
    expectLoaded(t, again, "energy", moved, "energy after int-calm was removed");
};

SCENARIOS.device_switch_while_alert_ack_pending = async t => {
    const backend = harness.backend;
    const win = await openApp("#alerts", { saved: "int-room" });
    await settled(win, "alerts");
    const button = win.document.querySelector("#alertsList .al-ack");
    t.ok(Boolean(button), "an unacknowledged int-room alert is listed");
    if (!button) return;
    const eventId = Number(button.dataset.eventId);
    backend.holding = true;
    backend.holdFilter = call => call.method === "POST";
    button.click();
    await until(() => backend.held.length === 1, "acknowledgement sent");
    await chooseDevice(win, "int-quiet");
    await settled(win, "alerts");
    expectLoaded(t, win, "alerts", "int-quiet", "alerts switched while acknowledging");
    await visit(win, "energy");
    await backend.release();
    backend.holding = false;
    await until(() => [...win.document.querySelectorAll(".toast")].some(toast => text(toast).includes(`Alert #${eventId} (int-room) acknowledged`)),
        "the result is reported");
    expectLoaded(t, win, "energy", "int-quiet", "energy unaffected by the acknowledgement");
    await visit(win, "alerts");
    expectLoaded(t, win, "alerts", "int-quiet", "alerts still show int-quiet");
    t.eq(win.document.querySelector(`.al-item[data-event-id="${eventId}"]`), null, "int-room's alert is not shown for int-quiet");
    await chooseDevice(win, "int-room");
    await settled(win, "alerts");
    const row = win.document.querySelector(`.al-item[data-event-id="${eventId}"]`);
    t.eq(row && row.dataset.acknowledged, "true", "stored as acknowledged in the backend");
    t.eq(row && text(row.querySelector(".al-status")), "Acknowledged", "shown as acknowledged");
    t.eq(row && row.querySelector(".al-ack"), null, "no action left");
};

// ---------- API and asynchronous behaviour ----------

SCENARIOS.api_backend_down_then_recovery_every_module = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-room" });
    for (const name of MODULE_NAMES) await visit(win, name);
    t.eq(chip(win).text, "API online", "online at first");
    backend.down = true;
    for (const name of MODULE_NAMES) {
        await go(win, name);
        await refresh(win, name);
        t.eq(stateOf(win, name), "stale", `${name}: earlier values kept`);
        t.has(messageOf(win, name), UNREACHABLE, `${name}: says the backend could not be reached`);
        t.ok(shown(win, MODULES[name].outdated), `${name}: page marked out of date`);
        t.eq(loadedOf(win, name), "int-room", `${name}: still int-room's values`);
        // The header agrees with the module (Task 15F-K fix).
        t.eq(chip(win), { state: "offline", text: "API offline" }, `${name}: header says offline`);
    }
    backend.down = false;
    for (const name of MODULE_NAMES) {
        await go(win, name);
        await refresh(win, name);
        t.not(messageOf(win, name), UNREACHABLE, `${name}: recovered`);
        t.ok(!["error", "loading"].includes(stateOf(win, name)), `${name}: state ${stateOf(win, name)}`);
        t.ok(!shown(win, MODULES[name].outdated), `${name}: no out-of-date mark`);
        t.eq(chip(win), { state: "online", text: "API online" }, `${name}: header says online again`);
        expectLoaded(t, win, name, "int-room", `${name} recovered`);
    }
};

SCENARIOS.api_page_opened_with_backend_down = async t => {
    const backend = harness.backend;
    backend.down = true;
    const win = await openApp("#appliances", { saved: "int-room" });
    await settled(win, "appliances");
    await until(() => chip(win).state === "offline", "header offline");
    for (const name of MODULE_NAMES) {
        await visit(win, name);
        t.eq(stateOf(win, name), "error", `${name}: error`);
        t.has(messageOf(win, name), UNREACHABLE, `${name}: says why`);
        t.eq(loadedOf(win, name), null, `${name}: no values`);
        t.has(messageOf(win, name), "use Refresh", `${name}: says how to retry`);
    }
    t.eq(byId(win, "analyticsDevice").disabled, true, "no device to choose without a device list");
    backend.down = false;
    for (const name of ["appliances", "alerts", "energy", "occupancy"]) {
        await go(win, name);
        await refresh(win, name);
        expectLoaded(t, win, name, "int-room", `${name} after the backend started`);
        t.eq(chip(win), { state: "online", text: "API online" }, `${name}: header says online (Task 15F-K fix)`);
    }
    t.eq(byId(win, "analyticsDevice").disabled, false, "device field enabled");
};

const FAILURES = {
    404: { spec: () => ({ params: { device_id: "int-missing" } }), says: "HTTP 404" },
    422: { spec: () => ({ params: { device_id: "" } }), says: "HTTP 422" },
    503: { spec: () => ({ recorded: true }), says: "HTTP 503" }
};

SCENARIOS.api_error_statuses_every_module = async t => {
    for (const [status, failure] of Object.entries(FAILURES)) {
        for (const name of MODULE_NAMES) {
            harness.backend = new Backend();
            const backend = harness.backend;
            backend.when(call => isDataPath(name, call), failure.spec);
            const win = await openApp(`#${name}`, { saved: "int-room" });
            await settled(win, name);
            t.eq(stateOf(win, name), "error", `${status} ${name}: error`);
            t.has(messageOf(win, name), failure.says, `${status} ${name}: names the status`);
            t.eq(loadedOf(win, name), null, `${status} ${name}: nothing presented as loaded`);
            t.ok(!/\d/.test(MODULE_KPIS[name].map(id => text(byId(win, id))).join("")), `${status} ${name}: no figures shown (${MODULE_KPIS[name].map(id => text(byId(win, id)))})`);
            // The next module is not affected.
            backend.clearRules();
            const next = MODULE_NAMES[(MODULE_NAMES.indexOf(name) + 1) % MODULE_NAMES.length];
            await visit(win, next);
            expectLoaded(t, win, next, "int-room", `${status} in ${name}, then ${next}`);
        }
    }
};

const MODULE_KPIS = {
    energy: ["kpiCurrentPowerValue", "kpiEnergyValue"],
    occupancy: ["occKpiProbabilityValue", "envTemperatureValue", "envCo2Value"],
    appliances: ["apFanPower", "apLedPower"],
    alerts: ["alertsCountAllValue", "alertsCountOpenValue"]
};

SCENARIOS.api_partial_failures_stay_in_their_module = async t => {
    const cases = {
        energy: { match: call => call.path === "/api/v1/energy/history", kept: ["kpiEnergyValue"], failed: "analyticsTrendEmptyTitle" },
        occupancy: { match: call => call.path === "/api/v1/history/environment", kept: ["occKpiProbabilityValue"], failed: "occupancyEnvironmentStatus" },
        appliances: { match: call => call.path === "/api/v1/history/appliances" && call.params.appliance_name === "LED", kept: ["apFanPower"], failed: "apLedEmptyTitle" },
        alerts: { match: call => call.path === "/api/v1/alerts" && call.params.limit === "1", kept: [], failed: "alertsSummaryNote" }
    };
    for (const [name, item] of Object.entries(cases)) {
        harness.backend = new Backend();
        const backend = harness.backend;
        backend.when(call => item.match(call), () => ({ recorded: true }));
        const win = await openApp(`#${name}`, { saved: "int-room" });
        await settled(win, name);
        item.kept.forEach(id => t.ok(/\d/.test(text(byId(win, id))), `${name}: ${id} still shown (${text(byId(win, id))})`));
        t.has(`${messageOf(win, name)} ${text(byId(win, item.failed))} ${viewText(win, name)}`, "503", `${name}: the failed part is named`);
        t.ok(stateOf(win, name) !== "ready" || name === "alerts", `${name}: not presented as complete (${stateOf(win, name)})`);
        if (name === "alerts") t.ok(win.document.querySelectorAll("#alertsList .al-item").length > 0, "alerts: list still shown");
        backend.clearRules();
        for (const other of MODULE_NAMES.filter(entry => entry !== name)) {
            await visit(win, other);
            expectLoaded(t, win, other, "int-room", `${name} partly failed, then ${other}`);
        }
    }
};

SCENARIOS.api_malformed_answers_every_module = async t => {
    const edits = {
        energy: { match: call => call.path === "/api/v1/energy/summary", edit: body => { body.device_id = "int-quiet"; } },
        occupancy: { match: call => call.path === "/api/v1/history/occupancy", edit: body => { body.items = "nothing"; } },
        appliances: { match: call => call.path === "/api/v1/history/appliances" && call.params.appliance_name === "Fan",
            edit: body => { body.filters.appliance_name = "LED"; } },
        alerts: { match: call => call.path === "/api/v1/alerts" && call.params.limit === "50", edit: body => { body.filters.device_id = "int-quiet"; } }
    };
    for (const [name, item] of Object.entries(edits)) {
        for (const raw of [undefined, "<html>not json</html>"]) {
            harness.backend = new Backend();
            const backend = harness.backend;
            backend.when(item.match, () => ({ edit: item.edit, raw }));
            const win = await openApp(`#${name}`, { saved: "int-room" });
            await settled(win, name);
            const label = `${name} ${raw ? "not JSON" : "edited"}`;
            t.ok(["error", "stale"].includes(stateOf(win, name)) || name === "alerts", `${label}: not ready (${stateOf(win, name)})`);
            t.has(`${messageOf(win, name)} ${viewText(win, name)}`, "unexpected format", `${label}: explained`);
            t.not(viewText(win, name), "int-quiet", `${label}: another device's data not shown`);
            t.eq(loadedOf(win, name), null, `${label}: not presented as loaded`);
            backend.clearRules();
            const next = MODULE_NAMES[(MODULE_NAMES.indexOf(name) + 1) % MODULE_NAMES.length];
            await visit(win, next);
            expectLoaded(t, win, next, "int-room", `${label}, then ${next}`);
        }
    }
};

SCENARIOS.api_rapid_refresh_every_module = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-room" });
    for (const name of MODULE_NAMES) {
        await visit(win, name);
        const before = backend.calls.length;
        backend.holding = true;
        for (let i = 0; i < 6; i += 1) {
            byId(win, MODULES[name].refresh).click();
            await wait(5);
        }
        await until(() => backend.held.length > 0, `${name}: refresh sent`);
        t.eq(backend.calls.slice(before).filter(call => call.path === DEVICES_PATH).length, 1, `${name}: one refresh at a time`);
        t.eq(byId(win, MODULES[name].refresh).disabled, true, `${name}: Refresh disabled while loading`);
        backend.holding = false;
        await backend.release();
        await settled(win, name);
        t.eq(countByPath(backend.calls.slice(before).filter(call => call.path !== DEVICES_PATH)), LOAD_COUNTS[name], `${name}: one load`);
        expectLoaded(t, win, name, "int-room", `${name} after rapid Refresh`);
        t.eq(byId(win, MODULES[name].refresh).disabled, false, `${name}: Refresh enabled again`);
    }
};

// ---------- Data consistency ----------

SCENARIOS.data_same_device_in_every_request = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-room" });
    for (const deviceId of ["int-room", "int-quiet", "int-new"]) {
        if (byId(win, "analyticsDevice").value !== deviceId) await chooseDevice(win, deviceId);
        for (const name of MODULE_NAMES) await visit(win, name);
    }
    const dataCalls = backend.apiCalls(call => call.path !== DEVICES_PATH);
    t.ok(dataCalls.length > 20, "data requests made");
    t.eq(dataCalls.filter(call => call.params.device_id !== call.selected).map(call => `${call.path} ${call.params.device_id} (selected ${call.selected})`), [],
        "every request names the device selected when it was sent");
    t.ok(dataCalls.every(call => call.origin === API_ORIGIN), "every request goes to the configured backend");
};

SCENARIOS.data_energy_summary_and_history_agree = async t => {
    const win = await openApp("#energy", { saved: "int-room" });
    for (const deviceId of ["int-room", "int-quiet", "int-calm"]) {
        if (byId(win, "analyticsDevice").value !== deviceId) await chooseDevice(win, deviceId);
        await settled(win, "energy");
        const summary = js(win, "energyAnalytics.summary");
        const history = js(win, "energyAnalytics.history");
        t.eq([summary.deviceId, history.deviceId, summary.body.device_id, history.body.device_id], [deviceId, deviceId, deviceId, deviceId], `${deviceId}: same device`);
        t.eq(summary.body.period.seconds, history.body.period.seconds, `${deviceId}: same period length`);
        const gap = Math.abs(Date.parse(summary.body.period.end_time) - Date.parse(history.body.period.end_time));
        t.ok(gap < 5000, `${deviceId}: periods end within 5 s (${gap} ms)`);
        ["Fan", "LED"].forEach(appliance => {
            const total = summary.body.appliances[appliance].energy_wh;
            const summed = history.body.items.reduce((sum, bucket) => sum + bucket.appliances[appliance].energy_wh, 0);
            t.ok(Math.abs(total - summed) < 1e-6, `${deviceId} ${appliance}: hourly history adds up to the summary (${summed} vs ${total})`);
        });
        // The Appliances view shows the same device's summary.
        await visit(win, "appliances");
        const appliancesEnergy = js(win, "applianceModule.energy");
        t.eq(appliancesEnergy.deviceId, deviceId, `${deviceId}: appliances energy for the same device`);
        ["Fan", "LED"].forEach(appliance => {
            t.ok(Math.abs(appliancesEnergy.body.appliances[appliance].energy_wh - summary.body.appliances[appliance].energy_wh) < 1e-6,
                `${deviceId} ${appliance}: same energy in Energy and Appliances`);
        });
        await go(win, "energy");
    }
};

SCENARIOS.data_fan_and_led_not_mixed = async t => {
    const win = await openApp("#appliances", { saved: "int-room" });
    await settled(win, "appliances");
    const fan = js(win, "applianceModule.history.Fan.body.items");
    const led = js(win, "applianceModule.history.LED.body.items");
    t.ok(fan.length > 0 && led.length > 0, "both appliances have readings");
    t.ok(fan.every(item => item.appliance_name === "Fan"), "Fan history holds Fan readings only");
    t.ok(led.every(item => item.appliance_name === "LED"), "LED history holds LED readings only");
    const newest = items => items.reduce((a, b) => (Date.parse(a.received_at) >= Date.parse(b.received_at) ? a : b));
    const power = (id, page = win) => Number(text(byId(page, id)).replace(/[^\d.-]/g, ""));
    t.ok(Math.abs(power("apFanPower") - newest(fan).power_w) < 0.051, `Fan card shows the Fan reading (${text(byId(win, "apFanPower"))} vs ${newest(fan).power_w})`);
    t.ok(Math.abs(power("apLedPower") - newest(led).power_w) < 0.051, `LED card shows the LED reading (${text(byId(win, "apLedPower"))} vs ${newest(led).power_w})`);
    // Alerts filtered to one appliance show that appliance only.
    await visit(win, "alerts");
    for (const appliance of ["Fan", "LED"]) {
        win.document.querySelector(`#alertsFilters input[name="alertsAppliance"][value="${appliance}"]`).click();
        await settled(win, "alerts");
        const rows = [...win.document.querySelectorAll("#alertsList .al-item")];
        t.ok(rows.every(row => row.dataset.appliance === appliance && text(row.querySelector("h4")).startsWith(appliance)), `alerts: ${appliance} only`);
    }
    // The energy comparison keeps the two apart too.
    await visit(win, "energy");
    const summary = js(win, "energyAnalytics.summary.body.appliances");
    t.ok(summary.Fan.energy_wh !== summary.LED.energy_wh, "Fan and LED energy are separate values");
    // Stored Fan readings that cannot be read (labelled LED) are neither
    // shown as LED readings nor described as "not stored" (Task 15F-K fix).
    harness.backend = new Backend();
    harness.backend.when(call => call.path === "/api/v1/history/appliances" && call.params.appliance_name === "Fan",
        () => ({ edit: body => { body.items.forEach(item => { item.appliance_name = "LED"; }); } }));
    const relabelled = await openApp("#appliances", { saved: "int-room" });
    await settled(relabelled, "appliances");
    t.not(messageOf(relabelled, "appliances"), "No Fan readings are stored", "stored but unreadable Fan readings are not called absent");
    t.has(messageOf(relabelled, "appliances"), "The stored Fan readings could not be read.", "status says they could not be read");
    t.has(text(byId(relabelled, "apFanNote")), "could not be read", "Fan card says the same");
    t.ok(Math.abs(power("apLedPower", relabelled) - newest(led).power_w) < 0.051, "LED card still shows the LED reading");
    t.eq(js(relabelled, "applianceModule.history.Fan.view.latest"), null, "no LED reading shown as Fan");
    harness.backend.clearRules();
    harness.backend.when(call => call.path === "/api/v1/history/appliances",
        () => ({ edit: body => { body.items.forEach(item => { item.appliance_name = "Other"; }); } }));
    const neither = await openApp("#appliances", { saved: "int-room" });
    await settled(neither, "appliances");
    t.eq(stateOf(neither, "appliances"), "error", "nothing readable: not an empty device");
    t.not(messageOf(neither, "appliances"), "are stored for", "not described as no readings stored");
    t.has(messageOf(neither, "appliances"), "The stored Fan and LED readings could not be read.", "says why");
};

SCENARIOS.data_missing_values_are_not_zero_or_unoccupied = async t => {
    const backend = harness.backend;
    const win = await openApp("#energy", { saved: "int-new" });
    await settled(win, "energy");
    t.eq([text(byId(win, "kpiCurrentPowerValue")), text(byId(win, "kpiEnergyValue"))], ["—", "—"], "energy: no readings is not 0");
    await visit(win, "occupancy");
    t.eq(text(byId(win, "occKpiStatusValue")), "—", "occupancy: no prediction is not Unoccupied");
    // "Unoccupied" appears only in the chart legend and the KPI's description.
    t.not(`${messageOf(win, "occupancy")} ${text(byId(win, "occKpiStatusValue"))} ${text(byId(win, "occupancyHistoryEmptyTitle"))}`,
        "Unoccupied", "occupancy: missing data never called unoccupied");
    t.eq([text(byId(win, "envTemperatureValue")), text(byId(win, "envCo2Value"))], ["—", "—"], "environment: no reading is not 0");
    await visit(win, "appliances");
    t.ok(!/(^|\s)0(\.0+)? W\b/.test(viewText(win, "appliances")), "appliances: no 0 W for missing readings");
    t.has(text(byId(win, "apFanEmptyTitle")), "No Fan readings stored", "appliances: says so");
    await visit(win, "alerts");
    t.eq(text(byId(win, "alertsEmptyTitle")), "No anomaly alerts were recorded for this device and filter.", "alerts: empty, not safe");
    // Null values inside real answers stay missing in every module.
    harness.backend = new Backend();
    const edited = harness.backend;
    edited.when(call => call.path === "/api/v1/energy/summary", () => ({
        edit: body => { body.appliances.Fan.current_power_w = null; body.appliances.LED.current_power_w = null; }
    }));
    edited.when(call => call.path === "/api/v1/history/appliances", () => ({
        edit: body => { body.items.forEach(item => { item.power_w = null; }); }
    }));
    const nulls = await openApp("#energy", { saved: "int-room" });
    await settled(nulls, "energy");
    t.eq(text(byId(nulls, "kpiCurrentPowerValue")), "—", "energy: null current power is not 0");
    await visit(nulls, "appliances");
    ["apFanPower", "apLedPower"].forEach(id => t.ok(!/^0(\.0+)?$/.test(text(byId(nulls, id))), `${id}: null power is not 0 (${text(byId(nulls, id))})`));
    void backend;
};

const CLAIMS = {
    hardware: /\b(sensors?|ESP32|devices?|appliances?|hardware) (is|are) (connected|online|live)\b|\bconnected to (the )?(real|physical)\b/i,
    live: /\b(real[- ]time|live (data|readings|alerts|monitoring))\b/i,
    safety: /\b(safe|healthy|all clear|fault-free)\b/i,
    probability: /anomaly (probability|likelihood)|probability of (an )?anomal/i,
    actualSavings: /\b(you (have )?saved|actual savings|measured savings|savings achieved)\b/i
};

SCENARIOS.data_wording_across_modules = async t => {
    const win = await openApp("#energy", { saved: "int-room" });
    for (const deviceId of ["int-room", "int-quiet", "int-new"]) {
        if (byId(win, "analyticsDevice").value !== deviceId) await chooseDevice(win, deviceId);
        for (const view of VIEW_NAMES) {
            if (view === "overview") await go(win, view);
            else await visit(win, view);
            const content = byId(win, VIEW_IDS[view]).innerText.replace(/\s+/g, " ");
            Object.entries(CLAIMS).forEach(([kind, pattern]) => {
                const found = content.match(pattern);
                // Only negated mentions are allowed ("not a live view",
                // the overview's "Not implemented" list).
                const negated = found && (/not (yet )?implemented/i.test(content.slice(Math.max(0, found.index - 160), found.index))
                    || /\b(not|no)( a| an)? ?$/i.test(content.slice(Math.max(0, found.index - 12), found.index)));
                t.ok(!found || negated, `${deviceId} ${view}: ${kind} claim "${found && content.slice(Math.max(0, found.index - 40), found.index + 40)}"`);
            });
        }
        await visit(win, "alerts");
        win.document.querySelectorAll("#alertsList .al-item").forEach(row => {
            const facts = row.innerText;
            t.has(facts, "model score, not a probability", `${deviceId}: score labelled`);
            t.ok(!/%/.test(text(row.querySelector(".al-facts"))), `${deviceId}: no percentages in alert facts`);
            const acknowledged = row.dataset.acknowledged === "true";
            t.eq(text(row.querySelector(".al-status")), acknowledged ? "Acknowledged" : "Unacknowledged", `${deviceId}: status badge`);
            t.eq(Boolean(row.querySelector(".al-ack")), !acknowledged, `${deviceId}: action only for unacknowledged`);
        });
        await visit(win, "energy");
        const savings = byId(win, "analyticsView").innerText;
        if (deviceId !== "int-new") t.ok(/simulat/i.test(savings), `${deviceId}: savings labelled as simulated`);
    }
    t.has(byId(win, "overviewView").innerText, "Not yet implemented", "overview lists what is not implemented");
};

// ---------- Layout ----------

function layoutProblems(win, view) {
    const doc = win.document;
    const element = byId(win, VIEW_IDS[view]);
    const problems = [];
    if (doc.documentElement.scrollWidth > doc.documentElement.clientWidth + 1) problems.push(`page scrolls sideways (${doc.documentElement.scrollWidth} > ${doc.documentElement.clientWidth})`);
    const box = element.getBoundingClientRect();
    element.querySelectorAll("*").forEach(node => {
        if (node.closest("svg") && node.tagName.toLowerCase() !== "svg") return;
        const rect = node.getBoundingClientRect();
        if (rect.width > 1 && node.checkVisibility() && (rect.right > box.right + 1 || rect.left < box.left - 1)) {
            problems.push(`outside the view: ${node.id || node.className.baseVal || node.className}`);
        }
    });
    // Text (outside charts) that overlaps other text.
    const rects = [];
    const walker = doc.createTreeWalker(element, win.NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const parent = node.parentElement;
        if (!node.textContent.trim() || !parent.checkVisibility() || parent.closest("svg") || parent.closest("option")) continue;
        const range = doc.createRange();
        range.selectNodeContents(node);
        [...range.getClientRects()].filter(r => r.width > 1 && r.height > 1).forEach(r => rects.push({ r, text: node.textContent.trim().slice(0, 30) }));
    }
    rects.forEach((a, i) => rects.slice(i + 1).forEach(b => {
        const x = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
        const y = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
        if (x > 1 && y > 2) problems.push(`overlap: "${a.text}" / "${b.text}"`);
    }));
    // Buttons and form fields can be reached.
    element.querySelectorAll("button, select, input").forEach(control => {
        if (!control.checkVisibility()) return;
        const rect = control.getBoundingClientRect();
        const target = control.type === "radio" ? control.closest("label") : control;
        const size = target.getBoundingClientRect();
        if (rect.right > doc.documentElement.clientWidth + 1) problems.push(`control off screen: ${control.id || control.name}`);
        if (size.height < 20 || size.width < 20) problems.push(`control too small: ${control.id || control.name} ${size.width}x${size.height}`);
    });
    return [...new Set(problems)];
}

SCENARIOS.ui_every_module_at_three_widths = async t => {
    for (const width of [1440, 768, 375]) {
        harness.backend = new Backend();
        const win = await openApp("#energy", { saved: "int-room", width });
        for (const view of VIEW_NAMES) {
            if (view === "overview") await go(win, view);
            else await visit(win, view);
            await wait(150);
            t.eq(layoutProblems(win, view).slice(0, 6), [], `${width} px ${view} with data`);
        }
        // Empty, error and out-of-date states.
        await chooseDevice(win, "int-new");
        for (const name of MODULE_NAMES) {
            await visit(win, name);
            t.eq(layoutProblems(win, name).slice(0, 6), [], `${width} px ${name} empty`);
        }
        await chooseDevice(win, "int-room");
        for (const name of MODULE_NAMES) await visit(win, name);
        harness.backend.down = true;
        for (const name of MODULE_NAMES) {
            await go(win, name);
            await refresh(win, name);
            t.ok(shown(win, MODULES[name].outdated) || stateOf(win, name) === "stale", `${width} px ${name}: out of date shown`);
            t.eq(layoutProblems(win, name).slice(0, 6), [], `${width} px ${name} out of date`);
        }
        harness.backend = new Backend();
        harness.backend.down = true;
        const failed = await openApp("#energy", { saved: "int-room", width });
        for (const name of MODULE_NAMES) {
            await visit(failed, name);
            t.eq(layoutProblems(failed, name).slice(0, 6), [], `${width} px ${name} error`);
        }
    }
};

SCENARIOS.ui_mobile_navigation_reaches_every_module = async t => {
    const win = await openApp("#overview", { saved: "int-room", width: 375 });
    const doc = win.document;
    const menu = byId(win, "menuButton");
    const sidebar = byId(win, "sidebar");
    t.ok(menu.checkVisibility(), "menu button shown at 375 px");
    for (const view of [...MODULE_NAMES, "overview"]) {
        menu.click();
        await wait(350);
        t.eq(menu.getAttribute("aria-expanded"), "true", `${view}: drawer open`);
        const link = doc.querySelector(`.nav-item[data-view="${view}"]`);
        const rect = link.getBoundingClientRect();
        t.ok(rect.left >= 0 && rect.right <= doc.documentElement.clientWidth && rect.height >= 32, `${view}: link reachable (${rect.left},${rect.right},${rect.height})`);
        link.click();
        await until(() => !byId(win, VIEW_IDS[view]).hidden, `${view} shown`);
        await wait(350);
        t.ok(!sidebar.classList.contains("is-open"), `${view}: drawer closed after choosing`);
        if (view !== "overview") {
            await settled(win, view);
            const field = byId(win, "analyticsDevice").getBoundingClientRect();
            t.ok(field.left >= 0 && field.right <= doc.documentElement.clientWidth, `${view}: Device field on screen`);
            expectLoaded(t, win, view, "int-room", `${view} at 375 px`);
        }
    }
    // Escape closes the drawer.
    menu.click();
    await wait(300);
    doc.dispatchEvent(new win.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await wait(300);
    t.ok(!sidebar.classList.contains("is-open"), "Escape closes the drawer");
};

// ---------- Runner ----------

async function run() {
    const log = document.getElementById("log");
    const results = [];
    try {
        FX = await (await fetch("/__fixtures.json")).json();
        for (const [name, scenario] of Object.entries(SCENARIOS)) {
            harness.backend = new Backend();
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
        body: JSON.stringify({ scenarios: results, pageErrors: harness.errors, madeUp: [...madeUp] })
    });
}

run();
