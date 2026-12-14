// Test only: browser scenarios for the Anomaly Alerts view (Task 15F-J).
//
// Each scenario loads the real dashboard (index.html and js/app.js) in an
// iframe. fetch_stub.js routes the dashboard's fetch calls to FakeBackend
// below, which answers with real backend responses (made by
// tests/test_alerts_frontend.py with TestClient) and records every call.
// Malformed variants are edited copies of real responses. Results are
// posted to the pytest server at /__results.
"use strict";

const APP_URL = "/dashboard/frontend/__harness_index.html";
const API_ORIGIN = "http://127.0.0.1:8000";
const STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
const ALERTS_PATH = "/api/v1/alerts";
const ACK_PATH = /^\/api\/v1\/alerts\/([^/]+)\/acknowledge$/;
const DASH = "—";
const CAVEAT = "This only means that no stored event matches the query; it does not show that the appliances are working correctly.";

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

// A real alert page: device, "appliance|status|limit|offset" (status: all, true, false).
const page = (device, key) => clone(FX.alerts[device].pages[key].body);
const items = (device, key = "all|all|50|0") => page(device, key).items;
const fmt = (value, digits) => Number(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
const when = stamp => new Date(Date.parse(stamp)).toLocaleString("en-GB", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit"
});

// ---------- Fake backend ----------

class FakeBackend {
    constructor() {
        this.calls = [];
        this.routes = new Map();
        this.ackRoutes = new Map();
        this.ackCount = new Map();
        this.held = [];
        this.holding = false;     // hold matching responses until release()
        this.holdFilter = () => true;
        this.ignoreAbort = false; // answer even after an abort (a late response)
        this.route("/health", ok({ status: "healthy" }));
        this.route("/api/v1/devices", () => ok(FX.devices.body));
        this.route(ALERTS_PATH, call => this.alertPage(call));
    }

    alertPage(call) {
        const device = FX.alerts[call.params.device_id];
        if (!device) return FX.errors.alerts_404;
        const key = [call.params.appliance_name || "all", call.params.acknowledged || "all",
            call.params.limit, call.params.offset].join("|");
        const fixture = device.pages[key];
        if (!fixture) return { status: 599, body: { detail: `no fixture for ${key}` } };
        if (call.params.end_time !== undefined && call.params.end_time !== fixture.body.filters.end_time) {
            return { status: 598, body: { detail: `unexpected end_time ${call.params.end_time}` } };
        }
        return fixture;
    }

    route(path, responder) {
        this.routes.set(path, responder);
        return this;
    }

    // Replaces the alert answer for matching calls only.
    routeAlerts(match, responder) {
        const previous = this.routes.get(ALERTS_PATH);
        return this.route(ALERTS_PATH, call => (match(call)
            ? (typeof responder === "function" ? responder(call) : responder)
            : previous(call)));
    }

    // The acknowledgement answer for one event; default: the real first
    // answer, then the real repeated one.
    routeAck(eventId, responder) {
        this.ackRoutes.set(String(eventId), responder);
        return this;
    }

    ackAnswer(eventId) {
        const responder = this.ackRoutes.get(eventId);
        if (responder) return typeof responder === "function" ? responder() : responder;
        const count = this.ackCount.get(eventId) || 0;
        this.ackCount.set(eventId, count + 1);
        return FX.acks[count === 0 ? eventId : `${eventId}-again`] || FX.errors.ack_404;
    }

    fetch(win, url, init) {
        const parsed = new URL(url);
        const call = {
            origin: parsed.origin,
            path: parsed.pathname,
            params: Object.fromEntries(parsed.searchParams),
            paramNames: [...parsed.searchParams.keys()],
            method: String(init.method || "GET").toUpperCase(),
            hasBody: init.body !== undefined,
            hasHeaders: init.headers !== undefined,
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
            const ack = call.path.match(ACK_PATH);
            let spec;
            if (ack && call.method === "POST") {
                spec = this.ackAnswer(decodeURIComponent(ack[1]));
            } else {
                const responder = this.routes.get(call.path);
                spec = (typeof responder === "function" ? responder(call) : responder)
                    || { status: 503, body: { detail: "Database unavailable." } };
            }
            if (this.holding && call.path.startsWith("/api/v1/") && this.holdFilter(call)) {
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

    alertCalls(deviceId) {
        return this.calls.filter(call => call.path === ALERTS_PATH
            && (deviceId === undefined || call.params.device_id === deviceId));
    }

    listCalls(deviceId) {
        return this.alertCalls(deviceId).filter(call => call.params.limit === "50");
    }

    countCalls(deviceId) {
        return this.alertCalls(deviceId).filter(call => call.params.limit === "1");
    }

    ackCalls() {
        return this.calls.filter(call => ACK_PATH.test(call.path));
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

async function openDevice(deviceId, options = {}) {
    return openApp("#alerts", { saved: deviceId, ...options });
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

async function chooseFilter(win, name, value) {
    const input = win.document.querySelector(`#alertsFilters input[name="${name}"][value="${value}"]`);
    input.click();
    await settle();
}

const chooseAppliance = (win, value) => chooseFilter(win, "alertsAppliance", value);
const chooseStatus = (win, value) => chooseFilter(win, "alertsStatusFilter", value);

async function clickRefresh(win) {
    win.document.getElementById("alertsRefresh").click();
    await settle();
}

async function clickMore(win) {
    win.document.getElementById("alertsMore").click();
    await settle();
}

function ackButton(win, eventId) {
    return win.document.querySelector(`.al-item[data-event-id="${eventId}"] .al-ack`);
}

async function clickAck(win, eventId) {
    const button = ackButton(win, eventId);
    if (button) button.click();
    await settle();
}

function text(element) {
    return element ? element.textContent.replace(/\s+/g, " ").trim() : null;
}

function row(element) {
    const facts = {};
    const notes = {};
    element.querySelectorAll(".al-fact").forEach(fact => {
        const name = text(fact.querySelector("dt"));
        const dd = fact.querySelector("dd");
        const note = dd.querySelector(".al-fact-note");
        facts[name] = dd.childNodes[0].textContent.trim();
        notes[name] = note ? text(note) : null;
    });
    const button = element.querySelector(".al-ack");
    const severity = element.querySelector(".al-severity");
    return {
        id: Number(element.dataset.eventId),
        appliance: element.dataset.appliance,
        title: text(element.querySelector("h4")),
        time: text(element.querySelector(".al-row-time")),
        datetime: element.querySelector("time").getAttribute("datetime"),
        severity: severity.textContent,
        severityKind: severity.dataset.severity,
        status: text(element.querySelector(".al-status")),
        facts,
        notes,
        ackNote: text(element.querySelector(".al-ack-note")),
        ackState: element.querySelector(".al-ack-note").dataset.state,
        button: button ? { disabled: button.disabled, label: text(button.querySelector(".btn-label")) } : null,
        buttons: element.querySelectorAll("button").length
    };
}

function ui(win) {
    const doc = win.document;
    const byId = id => doc.getElementById(id);
    const shown = id => (byId(id).hidden ? null : text(byId(id)));
    const select = byId("analyticsDevice");
    return {
        view: byId("alertsView").hidden ? "other" : "alerts",
        state: byId("alertsStatus").dataset.state,
        message: text(byId("alertsFreshness")),
        source: text(byId("alertsSource")),
        lastUpdate: shown("alertsLastUpdate"),
        selected: select.value,
        deviceFieldIn: select.closest("[data-view]").dataset.view,
        refreshDisabled: byId("alertsRefresh").disabled,
        outdated: shown("alertsOutdated"),
        listOutdated: shown("alertsListOutdated"),
        summaryState: byId("alertsSummary").dataset.state,
        summary: ["All", "Open", "Fan", "Led"].map(key => text(byId(`alertsCount${key}Value`))),
        summaryMeta: ["All", "Open", "Fan", "Led"].map(key => text(byId(`alertsCount${key}Meta`))),
        summaryNote: shown("alertsSummaryNote"),
        applied: text(byId("alertsApplied")),
        listState: byId("alertsListCard").dataset.state,
        rows: [...doc.querySelectorAll("#alertsList .al-item")].map(row),
        empty: byId("alertsEmpty").hidden ? null : { title: text(byId("alertsEmptyTitle")), text: text(byId("alertsEmptyText")) },
        // Judged by what is drawn, not only by the hidden attribute.
        count: byId("alertsListFoot").checkVisibility() ? text(byId("alertsCount")) : null,
        more: byId("alertsMore").checkVisibility()
            ? { disabled: byId("alertsMore").disabled, label: text(byId("alertsMore").querySelector(".btn-label")) } : null,
        moreError: shown("alertsMoreError"),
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

// A row shows exactly the stored alert.
function expectRow(t, shown, item, label) {
    t.eq(shown.id, item.event_id, `${label}: event`);
    t.eq(shown.appliance, item.appliance_name, `${label}: appliance`);
    t.eq(shown.title, `${item.appliance_name} anomaly event`, `${label}: title`);
    t.eq(shown.time, `Detected ${when(item.detected_at)}`, `${label}: detection time`);
    t.eq(shown.datetime, item.detected_at, `${label}: machine-readable time`);
    t.eq(shown.severity, item.severity, `${label}: stored severity`);
    t.eq(shown.facts["Recorded power"], `${fmt(item.power_w, 1)} W`, `${label}: power`);
    t.eq(shown.facts["State at detection"], item.state, `${label}: state`);
    t.eq(shown.facts["Anomaly score"], fmt(item.anomaly_score, 4), `${label}: score`);
    t.eq(shown.facts["Stored threshold"], fmt(item.threshold, 4), `${label}: threshold`);
    t.eq(shown.facts["Source"], { simulated: "Simulated", esp32: "ESP32", dataset: "Dataset" }[item.source], `${label}: source`);
    t.eq(shown.facts["Event and reading"],
        `Event #${item.event_id} · Reading #${item.reading_id} · ${item.sequence === null ? "sequence not recorded" : `sequence ${item.sequence}`}`,
        `${label}: event and reading`);
    t.eq(shown.status, item.acknowledged ? "Acknowledged" : "Unacknowledged", `${label}: status`);
    if (item.acknowledged) {
        t.eq(shown.button, null, `${label}: no action on an acknowledged alert`);
        t.has(shown.ackNote, `Acknowledged ${when(item.acknowledged_at)}.`, `${label}: stored acknowledgement time`);
    } else {
        t.eq(shown.button && shown.button.label, "Acknowledge", `${label}: Acknowledge action`);
        t.eq(shown.button && shown.button.disabled, false, `${label}: action enabled`);
    }
}

function expectRows(t, shown, expected, label) {
    t.eq(shown.map(r => r.id), expected.map(item => item.event_id), `${label}: rows, newest first`);
    expected.forEach((item, i) => {
        if (shown[i]) expectRow(t, shown[i], item, `${label} row ${i}`);
    });
}

const ERROR_TEXT = {
    403: "Access denied (HTTP 403): the alert endpoints answer only on the computer running the backend.",
    404: id => `Device ${id} was not found (HTTP 404). Use Refresh to reload the device list.`,
    422: "The backend rejected the request as invalid (HTTP 422).",
    503: "The database is unavailable (HTTP 503). Try again later with Refresh.",
    malformed: "The backend returned a response in an unexpected format, so it was not used."
};

const SCENARIOS = {};

// ---------- Navigation ----------

SCENARIOS.al_navigation_link_enabled = async t => {
    const win = await openApp();
    const doc = win.document;
    const link = doc.querySelector('.nav-item[data-view="alerts"]');
    t.ok(link && link.tagName === "A" && link.getAttribute("href") === "#alerts", "Anomaly Alerts is a link");
    t.ok(link && !link.classList.contains("is-unavailable") && !link.hasAttribute("aria-disabled"), "enabled");
    t.ok(link && !link.querySelector(".nav-badge"), "no In development badge");
    t.eq(doc.querySelectorAll(".nav-item.is-unavailable").length, 0, "no module left unavailable");
    link.click();
    await settle();
    t.eq(ui(win).view, "alerts", "the link shows the view");
    t.eq(doc.getElementById("pageTitle").textContent, "Anomaly Alerts", "page title");
    t.ok(doc.title.startsWith("Anomaly Alerts · "), "document title");
    t.ok(link.classList.contains("is-active") && link.getAttribute("aria-current") === "page", "active");
};

SCENARIOS.al_other_views_send_no_alert_requests = async t => {
    const win = await openApp("", { saved: "al-mixed" });
    for (const hash of ["#overview", "#energy", "#occupancy", "#appliances", "#overview"]) {
        await navigate(win, hash);
        await settle();
    }
    t.eq(harness.backend.alertCalls().length, 0, "no alert request outside the view");
    t.eq(harness.backend.ackCalls().length, 0, "no acknowledgement");
    await navigate(win, "#alerts");
    await settle();
    t.eq(harness.backend.listCalls("al-mixed").length, 1, "requested when the view is shown");
};

// ---------- Alert list ----------

SCENARIOS.list_fan_alert = async t => {
    const u = ui(await openDevice("al-fan"));
    expectRows(t, u.rows, items("al-fan"), "al-fan");
    t.ok(u.rows.every(r => r.appliance === "Fan"), "Fan alerts only");
    t.eq(u.state, "ready", "status ready");
    t.has(u.message, "2 stored alerts match for al-fan (all appliances, all statuses); 2 loaded, 2 of them unacknowledged.", "status");
};

SCENARIOS.list_led_alert = async t => {
    const u = ui(await openDevice("al-led"));
    expectRows(t, u.rows, items("al-led"), "al-led");
    t.eq([u.rows[0].facts["State at detection"], u.rows[0].facts["Recorded power"]], ["OFF", "6.8 W"],
        "an OFF reading with power is shown as stored");
};

SCENARIOS.list_multiple_alerts = async t => {
    const u = ui(await openDevice("al-mixed"));
    expectRows(t, u.rows, items("al-mixed"), "al-mixed");
    t.eq(u.rows.map(r => r.appliance), items("al-mixed").map(item => item.appliance_name), "both appliances, backend order");
    t.eq(u.count, `Showing all 6 stored alerts that match, newest first, up to ${when(FX.alerts["al-mixed"].end_time)}.`, "count");
    t.eq(u.more, null, "no more pages");
};

SCENARIOS.list_mixed_severities = async t => {
    const u = ui(await openDevice("al-mixed"));
    t.eq(u.rows.map(r => r.severity), items("al-mixed").map(item => item.severity), "severity text as stored");
    t.eq([...new Set(u.rows.map(r => r.severityKind))].sort(), ["critical", "error", "info", "warning"], "styled by stored value");
    harness.backend = new FakeBackend();
    const body = page("al-fan", "all|all|50|0");
    body.items[0].severity = "notice";
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const edited = ui(await openDevice("al-fan"));
    t.eq([edited.rows[0].severity, edited.rows[0].severityKind], ["notice", "other"], "an unknown severity is shown as stored, unstyled");
};

SCENARIOS.list_acknowledged_and_unacknowledged = async t => {
    const u = ui(await openDevice("al-mixed"));
    const expected = items("al-mixed");
    t.eq(u.rows.map(r => r.status), expected.map(item => (item.acknowledged ? "Acknowledged" : "Unacknowledged")), "statuses");
    t.eq(u.rows.map(r => Boolean(r.button)), expected.map(item => !item.acknowledged), "action only on unacknowledged alerts");
    t.eq(u.rows.filter(r => !r.button).map(r => r.ackState), ["acknowledged", "acknowledged", "acknowledged"], "acknowledged notes");
    t.not(u.count, "All listed alerts are acknowledged.", "mixed list not called all acknowledged");
    // Every returned alert acknowledged.
    harness.backend = new FakeBackend();
    const body = page("al-fan", "all|all|50|0");
    body.items.forEach(item => Object.assign(item, { acknowledged: true, status: "acknowledged", acknowledged_at: item.detected_at }));
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const all = ui(await openDevice("al-fan"));
    t.has(all.count, "All listed alerts are acknowledged.", "all acknowledged");
    t.eq(all.rows.filter(r => r.button).length, 0, "no action left");
};

SCENARIOS.list_empty_device = async t => {
    for (const device of ["al-none", "al-empty"]) {
        harness.backend = new FakeBackend();
        const u = ui(await openDevice(device));
        t.eq(u.rows.length, 0, `${device}: no rows`);
        t.eq(u.empty, { title: "No anomaly alerts were recorded for this device and filter.", text: CAVEAT }, `${device}: empty state`);
        t.eq([u.state, u.message], ["empty", `No anomaly alerts are stored for ${device}.`], `${device}: status`);
        t.eq(u.summary, ["0", "0", "0", "0"], `${device}: stored counts are zero`);
        t.eq(u.source, "Source: no alerts", `${device}: no source invented`);
        t.eq([u.count, u.more], [null, null], `${device}: no count line or paging`);
    }
};

SCENARIOS.list_no_matching_filter = async t => {
    const win = await openDevice("al-fan");
    await chooseAppliance(win, "LED");
    const u = ui(win);
    t.eq(u.rows.length, 0, "no LED alerts for al-fan");
    t.eq(u.empty, { title: "No anomaly alerts were recorded for this device and filter.",
        text: `${CAVEAT} 2 alerts are stored for this device in total.` }, "empty for this filter only");
    t.has(u.message, "No anomaly alerts were recorded for al-fan with this filter (LED only, all statuses).", "status");
    t.eq(u.summary, ["2", "2", "2", "0"], "device counts kept");
};

SCENARIOS.list_missing_optional_values = async t => {
    const body = page("al-fan", "all|all|50|0");
    const first = body.items[0];
    Object.assign(first, { sequence: null, reading_id: null, anomaly_score: null, source: null, state: null, severity: null });
    delete first.power_w;
    delete first.threshold;
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const u = ui(await openDevice("al-fan"));
    const r = u.rows[0];
    t.eq(u.rows.length, 2, "the alert is still listed");
    t.eq(r.facts["Recorded power"], "Not recorded", "missing power is not 0 W");
    t.eq(r.facts["State at detection"], "Not recorded", "missing state is not OFF");
    t.eq([r.facts["Anomaly score"], r.facts["Stored threshold"]], [DASH, DASH], "missing score and threshold");
    t.eq(r.notes["Stored threshold"], null, "no comparison without values");
    t.eq(r.facts["Source"], "Not recorded", "missing source");
    t.eq(r.severity, "Severity not recorded", "missing severity");
    t.eq(r.facts["Event and reading"], `Event #${first.event_id} · Reading not recorded · sequence not recorded`, "missing reading details");
    t.eq(r.button && r.button.label, "Acknowledge", "still acknowledgeable");
    // A real stored alert without a sequence number.
    harness.backend = new FakeBackend();
    const mixed = ui(await openDevice("al-mixed"));
    const noSequence = items("al-mixed").find(item => item.sequence === null);
    t.has(mixed.rows.find(x => x.id === noSequence.event_id).facts["Event and reading"], "sequence not recorded", "real missing sequence");
};

SCENARIOS.list_malformed_responses = async t => {
    const cases = {
        "another device": body => { body.filters.device_id = "al-led"; },
        "another appliance filter": body => { body.filters.appliance_name = "Fan"; },
        "another status filter": body => { body.filters.acknowledged = false; },
        "count mismatch": body => { body.pagination.returned += 1; },
        "items not a list": body => { body.items = {}; },
        "has_more contradicts the counts": body => { body.pagination.has_more = true; },
        "another page": body => { body.pagination.offset = 50; },
        "success false": body => { body.success = false; }
    };
    for (const [name, edit] of Object.entries(cases)) {
        harness.backend = new FakeBackend();
        const body = page("al-mixed", "all|all|50|0");
        edit(body);
        harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
        const u = ui(await openDevice("al-mixed"));
        t.eq(u.rows.length, 0, `${name}: not used`);
        t.eq(u.empty, { title: "Alerts not available", text: ERROR_TEXT.malformed }, `${name}: explained`);
        t.eq(u.state, "error", `${name}: status error`);
        t.not(u.message, "No anomaly alerts", `${name}: not described as empty`);
    }
    harness.backend = new FakeBackend();
    harness.backend.routeAlerts(call => call.params.limit === "50", { status: 200, raw: "not json" });
    t.eq(ui(await openDevice("al-mixed")).empty.title, "Alerts not available", "not JSON");
    // A Fan-filtered answer containing an LED alert contradicts the query.
    harness.backend = new FakeBackend();
    const fanOnly = page("al-mixed", "Fan|all|50|0");
    fanOnly.items[0].appliance_name = "LED";
    harness.backend.routeAlerts(call => call.params.appliance_name === "Fan" && call.params.limit === "50", ok(fanOnly));
    const win = await openDevice("al-mixed");
    await chooseAppliance(win, "Fan");
    t.eq(ui(win).empty && ui(win).empty.title, "Alerts not available", "filter contradicted");
    // One unreadable alert is left out and counted.
    harness.backend = new FakeBackend();
    const body = page("al-mixed", "all|all|50|0");
    body.items[1].event_id = "x";
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const u = ui(await openDevice("al-mixed"));
    t.eq(u.rows.length, 5, "the unreadable alert is not shown");
    t.has(u.count, "1 returned alert was incomplete and is not shown.", "and counted");
    // An acknowledged alert without its acknowledgement time is unreadable.
    harness.backend = new FakeBackend();
    const noTime = page("al-mixed", "all|all|50|0");
    noTime.items.find(item => item.acknowledged).acknowledged_at = null;
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(noTime));
    t.eq(ui(await openDevice("al-mixed")).rows.length, 5, "acknowledged without a time is not shown");
};

SCENARIOS.list_source_display = async t => {
    const u = ui(await openDevice("al-mixed"));
    t.eq(u.source, "Source: mixed sources", "chip: mixed");
    const expected = items("al-mixed");
    u.rows.forEach((r, i) => {
        const esp32 = expected[i].source === "esp32";
        t.eq(r.facts["Source"], esp32 ? "ESP32" : "Simulated", `row ${i} source`);
        t.has(r.notes["Source"], esp32 ? "Labelled ESP32 by the backend" : "not a hardware measurement", `row ${i} source note`);
    });
    harness.backend = new FakeBackend();
    t.eq(ui(await openDevice("al-fan")).source, "Source: simulated", "chip: simulated");
    harness.backend = new FakeBackend();
    const body = page("al-fan", "all|all|50|0");
    body.items.forEach(item => { item.source = "dataset"; });
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const replay = ui(await openDevice("al-fan"));
    t.eq([replay.source, replay.rows[0].facts["Source"]], ["Source: dataset", "Dataset"], "dataset source");
};

SCENARIOS.list_score_and_threshold = async t => {
    const u = ui(await openDevice("al-mixed"));
    u.rows.forEach((r, i) => {
        t.eq(r.notes["Anomaly score"], "model score, not a probability", `row ${i}: not a probability`);
        t.eq(r.notes["Stored threshold"], "At or above the stored threshold.", `row ${i}: comparison of stored values`);
        t.ok(!/%/.test(r.facts["Anomaly score"] + r.facts["Stored threshold"]), `row ${i}: no percentage`);
    });
    harness.backend = new FakeBackend();
    const body = page("al-fan", "all|all|50|0");
    Object.assign(body.items[0], { anomaly_score: -0.0123, threshold: -0.05 });
    Object.assign(body.items[1], { anomaly_score: 0.1, threshold: 0.12345 });
    harness.backend.routeAlerts(call => call.params.limit === "50", ok(body));
    const edited = ui(await openDevice("al-fan"));
    t.eq([edited.rows[0].facts["Anomaly score"], edited.rows[0].facts["Stored threshold"]], ["-0.0123", "-0.0500"], "negative values as returned");
    t.eq(edited.rows[1].notes["Stored threshold"], "Below the stored threshold as returned.", "a contradiction is shown, not hidden");
};

SCENARIOS.list_counts_labelled = async t => {
    const win = await openDevice("al-many");
    const u = ui(win);
    const end = FX.alerts["al-many"].end_time;
    t.eq(u.rows.length, 50, "first page only");
    t.eq(u.count, `Showing 50 of 120 stored alerts that match, newest first, up to ${when(end)}. Older ones are not loaded yet.`, "page vs stored total");
    t.eq(u.summary, ["120", "80", "60", "60"], "stored counts from the backend totals");
    t.eq(u.summaryMeta, [`Stored up to ${when(end)}, Fan and LED, any status.`, "40 acknowledged.",
        "Stored Fan alerts, any status.", "Stored LED alerts, any status."], "counts labelled as stored");
    const open = items("al-many").filter(item => !item.acknowledged).length;
    t.has(u.message, `120 stored alerts match for al-many (all appliances, all statuses); 50 loaded, ${open} of them unacknowledged.`, "status");
    const counts = harness.backend.countCalls("al-many");
    t.eq(counts.map(call => `${call.params.appliance_name || "all"}|${call.params.acknowledged || "all"}`).sort(),
        ["Fan|all", "all|all", "all|false"], "three count requests");
    t.ok(counts.every(call => call.params.end_time === end && call.params.offset === "0"), "counts up to the list's end time");
};

// ---------- Filters ----------

SCENARIOS.filter_appliances = async t => {
    const win = await openDevice("al-mixed");
    const counts = harness.backend.countCalls().length;
    for (const appliance of ["Fan", "LED", "all"]) {
        await chooseAppliance(win, appliance);
        const u = ui(win);
        const call = harness.backend.listCalls().at(-1);
        const params = { device_id: "al-mixed", ...(appliance === "all" ? {} : { appliance_name: appliance }), limit: "50", offset: "0" };
        t.eq(call.params, params, `${appliance}: backend filter`);
        expectRows(t, u.rows, items("al-mixed", `${appliance}|all|50|0`), appliance);
        t.eq(u.applied.split(". Times")[0], `Showing: ${{ all: "all appliances", Fan: "Fan only", LED: "LED only" }[appliance]}, all statuses for al-mixed`, `${appliance}: applied filters shown`);
    }
    t.eq(harness.backend.countCalls().length, counts, "the counts are not requested again for a filter");
    t.has(ui(win).applied, "Times in your browser's time zone", "time zone named");
};

SCENARIOS.filter_statuses = async t => {
    const win = await openDevice("al-mixed");
    for (const [value, param] of [["unacknowledged", "false"], ["acknowledged", "true"], ["all", null]]) {
        await chooseStatus(win, value);
        const call = harness.backend.listCalls().at(-1);
        t.eq(call.params.acknowledged, param === null ? undefined : param, `${value}: backend filter`);
        expectRows(t, ui(win).rows, items("al-mixed", `all|${param || "all"}|50|0`), value);
    }
    await chooseAppliance(win, "Fan");
    await chooseStatus(win, "unacknowledged");
    const call = harness.backend.listCalls().at(-1);
    t.eq([call.params.appliance_name, call.params.acknowledged], ["Fan", "false"], "both filters together");
    expectRows(t, ui(win).rows, items("al-mixed", "Fan|false|50|0"), "Fan unacknowledged");
    t.has(ui(win).applied, "Showing: Fan only, unacknowledged only for al-mixed.", "applied filters");
};

SCENARIOS.filter_device_specific = async t => {
    const win = await openDevice("al-fan");
    await chooseStatus(win, "unacknowledged");
    await chooseDevice(win, "al-led");
    const u = ui(win);
    const call = harness.backend.listCalls().at(-1);
    t.eq(call.params, { device_id: "al-led", acknowledged: "false", limit: "50", offset: "0" }, "the filter is kept for the new device");
    expectRows(t, u.rows, items("al-led", "all|false|50|0"), "al-led");
    t.ok(harness.backend.alertCalls().every(c => c.params.device_id === "al-fan" || c.params.device_id === "al-led"), "only the selected devices");
    t.ok(harness.backend.alertCalls().every(c => c.paramNames.includes("device_id")), "every query names the device");
};

SCENARIOS.filter_change_while_pending = async t => {
    const win = await openDevice("al-mixed");
    harness.backend.holding = true;
    await chooseAppliance(win, "Fan");
    const mid = ui(win);
    t.eq(mid.rows.length, 0, "the old filter's rows hidden at once");
    t.eq(mid.listState, "loading", "loading");
    t.eq(mid.empty && mid.empty.title, "Loading...", "says so");
    await chooseAppliance(win, "LED");
    const fanCalls = harness.backend.listCalls().filter(call => call.params.appliance_name === "Fan");
    t.ok(fanCalls.length === 1 && fanCalls[0].aborted, "the Fan request was cancelled");
    await harness.backend.release();
    expectRows(t, ui(win).rows, items("al-mixed", "LED|all|50|0"), "LED");
};

SCENARIOS.filter_late_response_ignored = async t => {
    const win = await openDevice("al-mixed");
    harness.backend.holding = true;
    harness.backend.ignoreAbort = true;
    await chooseAppliance(win, "Fan");
    await chooseAppliance(win, "LED");
    await harness.backend.release(call => call.params.appliance_name === "LED");
    await harness.backend.release(call => call.params.appliance_name === "Fan");
    const u = ui(win);
    expectRows(t, u.rows, items("al-mixed", "LED|all|50|0"), "LED kept");
    t.eq(appState(win, "alertsModule.list.key"), "LED|all", "the late Fan answer was ignored");
};

// ---------- Acknowledgement ----------

SCENARIOS.ack_success = async t => {
    const win = await openDevice("al-ack");
    const [first, second, third] = items("al-ack");
    const answer = FX.acks[String(first.event_id)].body;
    harness.backend.holding = true;
    await clickAck(win, first.event_id);
    const pending = ui(win).rows[0];
    t.eq(pending.button, { disabled: true, label: "Acknowledging..." }, "disabled while pending");
    t.eq([pending.ackState, pending.ackNote], ["pending", "Acknowledging... waiting for the backend."], "pending feedback");
    t.eq(pending.status, "Unacknowledged", "not changed before the backend confirms");
    await harness.backend.release();
    const u = ui(win);
    const done = u.rows[0];
    t.eq(done.status, "Acknowledged", "confirmed");
    t.eq(done.ackNote, `Acknowledged ${when(answer.alert.acknowledged_at)}.`, "the backend's stored time");
    t.eq(done.buttons, 0, "no action left");
    expectRow(t, done, answer.alert, "the returned alert");
    expectRow(t, u.rows[1], second, "other row unchanged");
    expectRow(t, u.rows[2], third, "third row unchanged");
    const call = harness.backend.ackCalls()[0];
    t.eq([call.method, call.path, call.paramNames, call.hasBody, call.hasHeaders, call.origin],
        ["POST", `/api/v1/alerts/${first.event_id}/acknowledge`, [], false, false, API_ORIGIN], "the request");
    t.eq(harness.backend.ackCalls().length, 1, "one request");
    t.ok(u.toasts.includes(`Alert #${first.event_id} (al-ack) acknowledged at ${when(answer.alert.acknowledged_at)}.`), "notification");
    t.eq(u.summaryNote, "1 alert was acknowledged here since these counts were loaded; use Refresh to update them.", "counts marked");
    t.eq(u.summary, ["3", "3", "2", "1"], "the counts themselves are not invented");
};

SCENARIOS.ack_already_acknowledged = async t => {
    const win = await openDevice("al-ack");
    const first = items("al-ack")[0];
    const again = FX.acks[`${first.event_id}-again`].body;
    harness.backend.routeAck(first.event_id, ok(again));
    await clickAck(win, first.event_id);
    const r = ui(win).rows[0];
    t.eq(r.status, "Acknowledged", "shown as acknowledged");
    t.eq(r.ackNote, `Acknowledged ${when(again.alert.acknowledged_at)}. It had already been acknowledged before this request; nothing was changed.`,
        "the original time, no second acknowledgement");
    t.ok(ui(win).toasts.some(toast => toast.includes("had already been acknowledged")), "notification says so");
};

async function expectAckFailure(t, spec, message, label) {
    harness.backend = new FakeBackend();
    const win = await openDevice("al-ack");
    const first = items("al-ack")[0];
    harness.backend.routeAck(first.event_id, spec);
    await clickAck(win, first.event_id);
    const r = ui(win).rows[0];
    t.eq(r.status, "Unacknowledged", `${label}: still unacknowledged`);
    t.eq([r.ackState, r.ackNote], ["failed", `Not acknowledged: ${message}`], `${label}: reason`);
    t.eq(r.button, { disabled: false, label: "Acknowledge" }, `${label}: can be tried again`);
    t.eq(appState(win, `alertsModule.list.records.find(r => r.id === ${first.event_id}).acknowledged`), false, `${label}: state unchanged`);
    return win;
}

SCENARIOS.ack_not_found = async t => {
    const first = items("al-ack")[0];
    await expectAckFailure(t, FX.errors.ack_404, `Alert #${first.event_id} was not found (HTTP 404). Use Refresh to reload the list.`, "404");
};

SCENARIOS.ack_validation_failure = async t => {
    await expectAckFailure(t, FX.errors.ack_422, "The backend rejected the request as invalid (HTTP 422); nothing was acknowledged.", "422");
};

SCENARIOS.ack_backend_unavailable = async t => {
    await expectAckFailure(t, FX.errors.ack_503, "The database is unavailable (HTTP 503); the alert was not acknowledged. Try again later.", "503");
    await expectAckFailure(t, { network: true }, "The backend at http://127.0.0.1:8000 could not be reached, so the acknowledgement was not confirmed. "
        + "The alert is still shown as unacknowledged; use Refresh to check its stored status.", "network");
    await expectAckFailure(t, { status: 500, body: { detail: "Alert acknowledgement failed." } },
        "The backend could not acknowledge the alert (HTTP 500).", "500");
};

SCENARIOS.ack_forbidden = async t => {
    await expectAckFailure(t, FX.errors.ack_403_origin,
        "Refused (HTTP 403): alerts can be acknowledged only from this computer's dashboard address.", "foreign origin");
    await expectAckFailure(t, FX.errors.ack_403_remote,
        "Access denied (HTTP 403): alerts can be acknowledged only on the computer running the backend.", "not loopback");
};

SCENARIOS.ack_malformed_reply = async t => {
    const [first, second] = items("al-ack");
    const message = "The backend's reply was in an unexpected format, so the acknowledgement was not confirmed. Use Refresh to check the alert's stored status.";
    const other = clone(FX.acks[String(second.event_id)].body);
    await expectAckFailure(t, ok(other), message, "another alert");
    const notAcked = clone(FX.acks[String(first.event_id)].body);
    Object.assign(notAcked.alert, { acknowledged: false, status: "unacknowledged", acknowledged_at: null });
    await expectAckFailure(t, ok(notAcked), message, "not acknowledged in the reply");
    const noFlag = clone(FX.acks[String(first.event_id)].body);
    delete noFlag.already_acknowledged;
    await expectAckFailure(t, ok(noFlag), message, "no already_acknowledged");
    await expectAckFailure(t, { status: 200, raw: "<html>" }, message, "not JSON");
};

SCENARIOS.ack_double_click = async t => {
    const win = await openDevice("al-ack");
    const first = items("al-ack")[0];
    harness.backend.holding = true;
    const button = ackButton(win, first.event_id);
    button.click();
    button.click();
    await settle();
    ackButton(win, first.event_id).click();
    appState(win, `acknowledgeAlert(${first.event_id})`);
    await settle();
    t.eq(harness.backend.ackCalls().length, 1, "one request per alert at a time");
    await harness.backend.release();
    t.eq(harness.backend.ackCalls().length, 1, "still one");
    t.eq(ui(win).rows[0].status, "Acknowledged", "acknowledged once");
};

SCENARIOS.ack_failure_keeps_other_rows = async t => {
    const win = await openDevice("al-ack");
    const [first, second, third] = items("al-ack");
    harness.backend.routeAck(first.event_id, FX.errors.ack_503);
    harness.backend.holding = true;
    await clickAck(win, first.event_id);
    await clickAck(win, second.event_id);
    t.eq(harness.backend.ackCalls().length, 2, "two alerts at once");
    await harness.backend.release(call => call.path.includes(`/${second.event_id}/`));
    await harness.backend.release();
    const u = ui(win);
    t.eq([u.rows[0].status, u.rows[0].ackState], ["Unacknowledged", "failed"], "the failed one");
    t.eq(u.rows[1].status, "Acknowledged", "the successful one");
    expectRow(t, u.rows[2], third, "the untouched one");
    t.eq(u.rows[2].ackNote, "Not yet acknowledged.", "untouched note");
};

SCENARIOS.ack_under_unacknowledged_filter = async t => {
    const win = await openDevice("al-ack");
    await chooseStatus(win, "unacknowledged");
    const first = items("al-ack", "all|false|50|0")[0];
    await clickAck(win, first.event_id);
    const r = ui(win).rows[0];
    t.eq(r.status, "Acknowledged", "acknowledged");
    t.has(r.ackNote, "It no longer matches the Unacknowledged filter and stays listed until you refresh.", "explained");
    t.eq(ui(win).rows.length, 3, "nothing removed");
    t.eq(appState(win, "alertsModule.list.leftFilter"), 1, "the next page will start one place earlier");
};

SCENARIOS.ack_no_unacknowledge_action = async t => {
    const win = await openDevice("al-mixed");
    const open = items("al-mixed").find(item => !item.acknowledged);
    await clickAck(win, open.event_id);
    const doc = win.document;
    const labels = [...doc.querySelectorAll("#alertsView button")].filter(button => button.checkVisibility())
        .map(button => text(button));
    t.ok(labels.every(label => /^(Refresh|Acknowledge|Load \d+ more)$/.test(label)), `only supported actions (${labels})`);
    t.eq(ui(win).rows.filter(r => r.status === "Acknowledged").every(r => r.buttons === 0), true, "no action on acknowledged alerts");
    t.ok(!/unacknowledge\b|undo|dismiss|delete alert/i.test(labels.join(" ")), "no unacknowledge, dismiss or delete");
};

// ---------- Pagination ----------

SCENARIOS.page_first_and_next = async t => {
    const win = await openDevice("al-many");
    const end = FX.alerts["al-many"].end_time;
    t.eq(ui(win).more, { disabled: false, label: "Load 50 more" }, "more available");
    await clickMore(win);
    let call = harness.backend.listCalls().at(-1);
    t.eq(call.params, { device_id: "al-many", end_time: end, limit: "50", offset: "50" }, "second page: same snapshot, next offset");
    t.eq(ui(win).more, { disabled: false, label: "Load 20 more" }, "20 left");
    await clickMore(win);
    call = harness.backend.listCalls().at(-1);
    t.eq(call.params.offset, "100", "third page");
    const u = ui(win);
    const expected = [...items("al-many", "all|all|50|0"), ...items("al-many", "all|all|50|50"), ...items("al-many", "all|all|50|100")];
    t.eq(u.rows.map(r => r.id), expected.map(item => item.event_id), "all 120, newest first, no duplicates");
    t.eq(u.more, null, "no more");
    t.eq(u.count, `Showing all 120 stored alerts that match, newest first, up to ${when(end)}.`, "complete only now");
    t.eq(harness.backend.countCalls().length, 3, "counts not reloaded by paging");
};

SCENARIOS.page_empty_next = async t => {
    const first = page("al-fan", "all|all|50|0");
    Object.assign(first.pagination, { total: 3, has_more: true });
    const empty = page("al-fan", "all|all|50|0");
    empty.items = [];
    Object.assign(empty.pagination, { offset: 2, returned: 0, total: 2, has_more: false });
    harness.backend.routeAlerts(call => call.params.limit === "50", call => ok(call.params.offset === "0" ? first : empty));
    const win = await openDevice("al-fan");
    t.eq(ui(win).more && ui(win).more.label, "Load 1 more", "the backend said one more");
    await clickMore(win);
    const u = ui(win);
    t.eq(harness.backend.listCalls().at(-1).params.offset, "2", "next offset");
    t.eq([u.rows.length, u.more, u.moreError], [2, null, null], "nothing added, paging ends");
    t.has(u.count, "Showing all 2 stored alerts that match", "count from the latest answer");
};

SCENARIOS.page_reset_on_filter_change = async t => {
    const win = await openDevice("al-many");
    await clickMore(win);
    t.eq(ui(win).rows.length, 100, "two pages");
    await chooseAppliance(win, "Fan");
    const call = harness.backend.listCalls().at(-1);
    t.eq([call.params.appliance_name, call.params.offset, call.params.end_time], ["Fan", "0", undefined], "first page of the new filter");
    const u = ui(win);
    expectRows(t, u.rows, items("al-many", "Fan|all|50|0"), "Fan");
    t.eq(u.more && u.more.label, "Load 10 more", "Fan has 60");
};

SCENARIOS.page_reset_on_device_change = async t => {
    const win = await openDevice("al-many");
    await clickMore(win);
    await chooseDevice(win, "al-mixed");
    t.eq(harness.backend.listCalls().at(-1).params, { device_id: "al-mixed", limit: "50", offset: "0" }, "first page of the new device");
    t.eq(ui(win).rows.length, 6, "al-mixed");
    await chooseDevice(win, "al-many");
    t.eq(harness.backend.listCalls().at(-1).params.offset, "0", "and back from the start");
    t.eq(ui(win).rows.length, 50, "one page again");
};

SCENARIOS.page_duplicate_ids = async t => {
    const second = page("al-many", "all|all|50|50");
    second.items[0] = items("al-many", "all|all|50|0")[49];
    harness.backend.routeAlerts(call => call.params.offset === "50", ok(second));
    const win = await openDevice("al-many");
    await clickMore(win);
    const u = ui(win);
    t.eq(u.rows.length, 99, "the repeated alert listed once");
    t.eq(new Set(u.rows.map(r => r.id)).size, 99, "no duplicate rows");
    t.has(u.count, "1 alert was returned again on a later page and listed once.", "reported");
};

SCENARIOS.page_old_response_ignored = async t => {
    const win = await openDevice("al-many");
    harness.backend.holding = true;
    harness.backend.ignoreAbort = true;
    await clickMore(win);
    t.eq(ui(win).more, { disabled: true, label: "Loading..." }, "page loading");
    await chooseAppliance(win, "LED");
    await harness.backend.release(call => call.params.appliance_name === "LED");
    await harness.backend.release();
    const u = ui(win);
    expectRows(t, u.rows, items("al-many", "LED|all|50|0"), "LED only");
    t.eq(u.rows.length, 50, "the old filter's page was not added");
};

SCENARIOS.page_failure_keeps_rows = async t => {
    harness.backend.routeAlerts(call => call.params.offset === "50", FX.errors.alerts_503);
    const win = await openDevice("al-many");
    await clickMore(win);
    const u = ui(win);
    t.eq(u.rows.length, 50, "loaded rows kept");
    t.eq(u.moreError, `Could not load more alerts: ${ERROR_TEXT[503]}`, "explained");
    t.eq(u.more, { disabled: false, label: "Load 50 more" }, "can be tried again");
    t.has(u.count, "Older ones are not loaded yet.", "not called complete");
};

SCENARIOS.page_after_ack_under_filter = async t => {
    const win = await openDevice("al-many");
    await chooseStatus(win, "unacknowledged");
    const firstPage = items("al-many", "all|false|50|0");
    const after = FX.alerts["al-many"].after_ack.body;
    harness.backend.routeAlerts(call => call.params.acknowledged === "false" && call.params.offset === "49", ok(after));
    await clickAck(win, firstPage[0].event_id);
    t.eq(ui(win).rows[0].status, "Acknowledged", "acknowledged under the filter");
    await clickMore(win);
    t.eq(harness.backend.listCalls().at(-1).params.offset, "49", "one place earlier");
    const u = ui(win);
    t.eq(u.rows.map(r => r.id), [...firstPage, ...after.items].map(item => item.event_id), "no alert skipped or repeated");
    t.not(u.count, "returned again", "no repeat");
};

// ---------- State ----------

SCENARIOS.state_shared_device_selection = async t => {
    const win = await openDevice("al-mixed");
    const doc = win.document;
    t.eq(doc.querySelectorAll("#analyticsDevice").length, 1, "one Device field");
    t.eq(doc.querySelectorAll("#alertsView select").length, 1, "the shared field only");
    t.eq(ui(win).deviceFieldIn, "alerts", "shown in the alerts toolbar");
    await chooseDevice(win, "al-fan");
    t.eq([localStorage.getItem(STORAGE_KEY), Object.keys(localStorage).length], ["al-fan", 1], "only the device ID saved");
    expectRows(t, ui(win).rows, items("al-fan"), "al-fan");
    await navigate(win, "#appliances");
    t.eq([ui(win).deviceFieldIn, doc.getElementById("analyticsDevice").value], ["appliances", "al-fan"], "Appliances uses the same device");
    const calls = harness.backend.alertCalls().length;
    await navigate(win, "#alerts");
    t.eq(harness.backend.alertCalls().length, calls, "nothing reloaded on return");
    await navigate(win, "#energy");
    await chooseDevice(win, "al-led");
    t.eq(appState(win, "alertsModule.list"), null, "al-fan's alerts discarded at once");
    await navigate(win, "#alerts");
    await settle();
    expectRows(t, ui(win).rows, items("al-led"), "al-led loaded on return");
    t.eq(harness.backend.calls.filter(call => call.path === "/api/v1/devices").length, 1, "device list read once");
};

SCENARIOS.state_device_change_while_loading = async t => {
    const win = await openDevice("al-mixed");
    harness.backend.holding = true;
    await chooseDevice(win, "al-many");
    const mid = ui(win);
    t.eq([mid.rows.length, mid.summary], [0, [DASH, DASH, DASH, DASH]], "al-mixed's alerts and counts hidden at once");
    t.eq(mid.empty && mid.empty.title, "Loading...", "loading");
    await chooseDevice(win, "al-fan");
    t.ok(harness.backend.alertCalls("al-many").every(call => call.aborted), "al-many's request cancelled");
    harness.backend.holding = false;
    await harness.backend.release();
    const u = ui(win);
    expectRows(t, u.rows, items("al-fan"), "al-fan");
    t.eq(u.summary, ["2", "2", "2", "0"], "al-fan's counts");
};

SCENARIOS.state_device_change_while_ack_pending = async t => {
    const win = await openDevice("al-ack");
    const first = items("al-ack")[0];
    harness.backend.holding = true;
    harness.backend.holdFilter = call => ACK_PATH.test(call.path);
    await clickAck(win, first.event_id);
    await chooseDevice(win, "al-fan");
    t.eq(harness.backend.ackCalls()[0].aborted, false, "the acknowledgement is not cancelled");
    expectRows(t, ui(win).rows, items("al-fan"), "al-fan shown");
    await harness.backend.release();
    const u = ui(win);
    expectRows(t, u.rows, items("al-fan"), "al-fan unchanged by al-ack's answer");
    t.ok(u.toasts.some(toast => toast.startsWith(`Alert #${first.event_id} (al-ack) acknowledged at`)), "the result is reported");
    // A failure after the switch is reported too.
    harness.backend = new FakeBackend();
    const again = await openDevice("al-ack");
    harness.backend.routeAck(first.event_id, FX.errors.ack_503);
    harness.backend.holding = true;
    harness.backend.holdFilter = call => ACK_PATH.test(call.path);
    await clickAck(again, first.event_id);
    await chooseDevice(again, "al-led");
    await harness.backend.release();
    t.ok(ui(again).toasts.some(toast => toast.startsWith(`Alert #${first.event_id} (al-ack) was not acknowledged: The database is unavailable`)), "failure reported");
    expectRows(t, ui(again).rows, items("al-led"), "al-led unchanged");
};

SCENARIOS.state_leaving_view_cancels = async t => {
    const win = await openDevice("al-mixed");
    harness.backend.holding = true;
    await clickRefresh(win);
    await harness.backend.release(call => call.path === "/api/v1/devices");
    const pending = harness.backend.alertCalls().filter(call => !call.answered);
    t.eq(pending.length, 1, "list request pending");
    await navigate(win, "#overview");
    t.ok(pending.every(call => call.aborted), "cancelled when leaving");
    t.eq(appState(win, "alertsModule.request"), null, "no load in progress");
    t.eq(ui(win).state, "idle", "status says so");
    harness.backend.holding = false;
    harness.backend.held = [];
    const calls = harness.backend.alertCalls().length;
    await navigate(win, "#alerts");
    await settle();
    t.eq(harness.backend.alertCalls().length, calls, "the earlier rows are still current: nothing reloaded");
    t.eq(ui(win).rows.length, 6, "rows shown");
    // A pending acknowledgement continues while the view is hidden.
    const open = items("al-mixed").find(item => !item.acknowledged);
    harness.backend.holding = true;
    await clickAck(win, open.event_id);
    await navigate(win, "#overview");
    t.eq(harness.backend.ackCalls()[0].aborted, false, "acknowledgement not cancelled");
    await harness.backend.release();
    await navigate(win, "#alerts");
    t.eq(ui(win).rows.find(r => r.id === open.event_id).status, "Acknowledged", "its result is shown on return");
};

SCENARIOS.state_manual_refresh = async t => {
    const win = await openDevice("al-mixed");
    await chooseAppliance(win, "Fan");
    const before = harness.backend.calls.length;
    await clickRefresh(win);
    const calls = harness.backend.calls.slice(before);
    t.eq(calls[0].path, "/api/v1/devices", "device list first");
    t.eq(calls.filter(call => call.path === ALERTS_PATH && call.params.limit === "50").map(call => call.params.appliance_name), ["Fan"], "the current filter is kept");
    t.eq(calls.filter(call => call.path === ALERTS_PATH && call.params.limit === "1").length, 3, "counts refreshed");
    const u = ui(win);
    t.ok(u.toasts.includes("Alerts refreshed for al-mixed."), "notification");
    t.has(u.lastUpdate, "Last successful update:", "last update shown");
    expectRows(t, u.rows, items("al-mixed", "Fan|all|50|0"), "Fan rows");
};

SCENARIOS.state_failed_refresh_keeps_rows = async t => {
    const win = await openDevice("al-mixed");
    const before = ui(win);
    for (const path of ["/api/v1/devices", ALERTS_PATH]) harness.backend.route(path, { network: true });
    await clickRefresh(win);
    const u = ui(win);
    t.eq(u.state, "stale", "earlier values kept");
    t.has(u.message, "could not be reached", "says why");
    t.has(u.message, "Values marked out of date are from an earlier update.", "points at the marks");
    t.eq(u.rows.map(r => r.id), before.rows.map(r => r.id), "rows kept");
    t.eq(u.summary, before.summary, "counts kept");
    t.has(u.listOutdated, "Out of date: this list was received at", "list marked");
    t.has(u.summaryNote, "Out of date: these counts were received at", "counts marked");
    t.eq(u.outdated, "Out of date: the alert list and the counts could not be refreshed; the values shown are from an earlier update.", "page marked");
    t.ok(u.toasts.some(toast => toast.startsWith("Refresh failed:")), "notification");
    t.ok(u.rows.some(r => r.button && !r.button.disabled), "acknowledging still possible");
    harness.backend = new FakeBackend();
    await clickRefresh(win);
    const recovered = ui(win);
    t.eq([recovered.state, recovered.outdated, recovered.listOutdated, recovered.summaryNote], ["ready", null, null, null], "recovered");
};

SCENARIOS.state_api_errors = async t => {
    const cases = {
        403: [FX.errors.alerts_403, ERROR_TEXT[403]],
        404: [FX.errors.alerts_404, ERROR_TEXT[404]("al-fan")],
        422: [FX.errors.alerts_422, ERROR_TEXT[422]],
        503: [FX.errors.alerts_503, ERROR_TEXT[503]],
        network: [{ network: true }, "The backend at http://127.0.0.1:8000 could not be reached. Check that it is running, then use Refresh."],
        500: [{ status: 500, body: { detail: "Alert query failed." } }, "Unexpected response from the backend (HTTP 500)."]
    };
    for (const [name, [spec, message]] of Object.entries(cases)) {
        harness.backend = new FakeBackend();
        harness.backend.route(ALERTS_PATH, spec);
        const u = ui(await openDevice("al-fan"));
        t.eq([u.state, u.message], ["error", message], `${name}: status`);
        t.eq(u.empty, { title: "Alerts not available", text: message }, `${name}: list says why`);
        t.eq(u.summary, [DASH, DASH, DASH, DASH], `${name}: no counts invented`);
        t.eq(u.summaryNote, `Counts not available: ${message}`, `${name}: counts say why`);
        t.eq(u.source, "Source: not loaded", `${name}: no source`);
        t.eq(u.listState, "error", `${name}: list error`);
    }
    harness.backend = new FakeBackend();
    harness.backend.route("/api/v1/devices", { status: 500, body: { detail: "Internal server error." } });
    const failed = ui(await openDevice("al-fan"));
    t.eq([failed.state, failed.message], ["error", "Unexpected response from the backend (HTTP 500)."], "device list failure");
    t.eq(failed.refreshDisabled, false, "Refresh available");
    // Only the counts failing: the list is still shown.
    harness.backend = new FakeBackend();
    harness.backend.routeAlerts(call => call.params.limit === "1", FX.errors.alerts_503);
    const counts = ui(await openDevice("al-fan"));
    expectRows(t, counts.rows, items("al-fan"), "list kept");
    t.eq(counts.message, "Could not load the counts (database unavailable, HTTP 503). Use Refresh to try again.", "names the failed part");
};

SCENARIOS.state_no_polling = async t => {
    const win = await openDevice("al-mixed");
    const count = harness.backend.calls.length;
    await wait(2500);
    t.eq(harness.backend.calls.length, count, "no request while idle");
    t.eq(ui(win).state, "ready", "still ready");
};

// ---------- Wording and layout ----------

const FORBIDDEN_CLAIMS = /\b(safe|healthy|all clear|no faults?|fault-free|real[- ]time|live alerts?|(appliance|fan|led|sensor|ESP32|device)s? (is |are )?connected|validated in a real home)\b/i;

SCENARIOS.ui_no_safety_or_hardware_claims = async t => {
    const cases = [["al-none", null], ["al-mixed", null], ["al-fan", "LED"], ["al-ack", null]];
    for (const [device, filter] of cases) {
        harness.backend = new FakeBackend();
        const win = await openDevice(device);
        if (filter) await chooseAppliance(win, filter);
        if (device === "al-ack") await clickAck(win, items("al-ack")[0].event_id);
        const view = text(win.document.getElementById("alertsView"));
        const match = view.match(FORBIDDEN_CLAIMS);
        t.ok(!match, `${device}: no safety or hardware claim (${match && match[0]})`);
        t.has(view, "not a live view of the appliances", `${device}: not live`);
        t.has(view, "not validated against real appliances", `${device}: not validated`);
        t.has(view, "it does not repair, switch or delete anything", `${device}: acknowledgement explained`);
        t.has(view, "does not show that the appliances are working correctly", `${device}: empty is not safe`);
    }
};

function layoutProblems(win) {
    const doc = win.document;
    const view = doc.getElementById("alertsView");
    const problems = [];
    if (doc.documentElement.scrollWidth > doc.documentElement.clientWidth) problems.push("page scrolls sideways");
    const box = view.getBoundingClientRect();
    view.querySelectorAll("*").forEach(element => {
        const rect = element.getBoundingClientRect();
        if (rect.width > 1 && element.checkVisibility() && (rect.right > box.right + 0.5 || rect.left < box.left - 0.5)) {
            problems.push(`outside the view: ${element.id || element.className}`);
        }
    });
    const rects = [];
    const walker = doc.createTreeWalker(view, win.NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent.trim() || !node.parentElement.checkVisibility()) continue;
        const range = doc.createRange();
        range.selectNodeContents(node);
        [...range.getClientRects()].filter(r => r.width > 1).forEach(r => rects.push({ r, text: node.textContent.trim().slice(0, 30) }));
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
        for (const device of ["al-mixed", "al-none", "al-many"]) {
            harness.backend = new FakeBackend();
            const win = await openDevice(device, { width });
            if (device === "al-mixed") {
                harness.backend.routeAck(items("al-mixed").find(item => !item.acknowledged).event_id, FX.errors.ack_404);
                await clickAck(win, items("al-mixed").find(item => !item.acknowledged).event_id);
            }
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
