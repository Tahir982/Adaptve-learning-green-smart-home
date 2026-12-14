// ==========================================
// ADAPTIVE LEARNING GREEN SMART HOME
// Frontend JavaScript
// ==========================================
//
// Every value shown in the model cards comes from a real response of the
// local FastAPI backend. The inputs sent are fixed demonstration inputs
// (dataset rows or chosen demo readings); nothing here is a live sensor
// reading, and no response is generated in the browser.

// API CONFIGURATION
const API_BASE_URL = "http://127.0.0.1:8000";

// Fixed demonstration inputs (unchanged from the original dashboard).
// Occupancy: UCI datatest2.txt, row 1.
const OCCUPANCY_DEMO_INPUT = {
    temperature: 21.76,
    humidity: 31.1333333333333,
    light: 437.333333333333,
    co2: 1029.66666666667,
    humidity_ratio: 0.00502101089021385
};

// Energy: UCI history_only_X_test.csv, row 1 (whole-house Wh per 10 min).
const ENERGY_DEMO_INPUT = {
    energy_current: 60.0,
    energy_lag_1: 60.0,
    energy_lag_2: 40.0,
    energy_lag_3: 60.0,
    energy_lag_6: 50.0,
    energy_rolling_mean_3: 53.333333333333336,
    energy_rolling_mean_6: 53.333333333333336,
    time_sin: 0.9537169507482268,
    time_cos: 0.3007057995042733,
    next_day_of_week: 5,
    next_is_weekend: 1
};

// Display range for the anomaly score bar (score = -decision_function).
// Only used to position the bar; it does not affect any result.
const SCORE_DISPLAY_RANGE = { min: -0.3, max: 0.3 };

const SVG_NS = "http://www.w3.org/2000/svg";
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

let lastEnergyForecast = null;


// 1. SMALL HELPERS

function iconNode(iconId) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(SVG_NS, "use");
    use.setAttribute("href", `#${iconId}`);
    svg.appendChild(use);
    return svg;
}

function formatClock(date) {
    return date.toLocaleTimeString("en-GB", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit"
    });
}

function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
}

function formatNumber(value, digits) {
    return Number(value).toLocaleString("en-US", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
    });
}


// 2. DATE AND API STATUS

function updateCurrentDate() {
    const dateElement = document.getElementById("currentDate");

    if (!dateElement) return;

    dateElement.textContent = new Date().toLocaleDateString("en-GB", {
        weekday: "short",
        day: "numeric",
        month: "short",
        year: "numeric"
    });
}

function setApiStatus(state) {
    const status = document.getElementById("apiStatus");
    if (!status) return;

    const labels = {
        checking: "Checking API",
        online: "API online",
        offline: "API offline"
    };

    status.dataset.state = state;
    status.querySelector(".api-text").textContent = labels[state];
    status.title = state === "offline"
        ? `The backend at ${API_BASE_URL} did not respond.`
        : `Backend: ${API_BASE_URL}`;
}

// The header status also follows every module request (Task 15F-K): no
// answer at all means offline, any HTTP answer means the backend is
// running. sentAt (performance.now() when the request was sent) stops an
// answer to an older request from overriding a newer one's result.
let apiStatusSentAt = -Infinity;

function noteApiReachable(sentAt, reachable) {
    if (sentAt < apiStatusSentAt) return;
    apiStatusSentAt = sentAt;
    setApiStatus(reachable ? "online" : "offline");
}

async function checkApiHealth() {
    setApiStatus("checking");

    try {
        const response = await fetch(`${API_BASE_URL}/health`);
        setApiStatus(response.ok ? "online" : "offline");
    } catch (error) {
        setApiStatus("offline");
    }
}


// 3. NAVIGATION

// Views selected by the URL hash: #overview (default), #energy,
// #occupancy (Task 15F-H), #appliances (Task 15F-I) and #alerts (Task 15F-J).
// Navigation only shows and hides views; it sends no request.
const VIEWS = {
    overview: { title: "Overview", viewId: "overviewView" },
    energy: { title: "Energy Analytics", viewId: "analyticsView" },
    occupancy: { title: "Occupancy", viewId: "occupancyView" },
    appliances: { title: "Appliances", viewId: "appliancesView" },
    alerts: { title: "Anomaly Alerts", viewId: "alertsView" }
};
const DEFAULT_VIEW = "overview";
const DOCUMENT_TITLE = document.title;

// Any hash other than a known view (including none) shows the Overview.
function viewFromHash(hash) {
    const name = String(hash || "").replace(/^#/, "");
    return Object.prototype.hasOwnProperty.call(VIEWS, name) ? name : DEFAULT_VIEW;
}

function showView(name, moveFocus) {
    Object.entries(VIEWS).forEach(([viewName, view]) => {
        const element = document.getElementById(view.viewId);
        if (element) element.hidden = viewName !== name;
    });

    document.querySelectorAll(".nav-item[data-view]").forEach(item => {
        const active = item.dataset.view === name;
        item.classList.toggle("is-active", active);
        if (active) {
            item.setAttribute("aria-current", "page");
        } else {
            item.removeAttribute("aria-current");
        }
    });

    document.getElementById("pageTitle").textContent = VIEWS[name].title;
    document.title = name === DEFAULT_VIEW
        ? DOCUMENT_TITLE
        : `${VIEWS[name].title} \u00b7 ${DOCUMENT_TITLE}`;

    if (moveFocus) {
        // After a navigation, start reading the new view from the top.
        window.scrollTo(0, 0);
        document.getElementById("main").focus({ preventScroll: true });
    }
}

function initializeNavigation() {
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebarBackdrop");
    const menuButton = document.getElementById("menuButton");
    const closeButton = document.getElementById("sidebarClose");

    function openSidebar() {
        sidebar.classList.add("is-open");
        backdrop.hidden = false;
        menuButton.setAttribute("aria-expanded", "true");
        closeButton.focus();
    }

    function closeSidebar(returnFocus) {
        if (!sidebar.classList.contains("is-open")) return;
        sidebar.classList.remove("is-open");
        backdrop.hidden = true;
        menuButton.setAttribute("aria-expanded", "false");
        if (returnFocus) menuButton.focus();
    }

    menuButton.addEventListener("click", openSidebar);
    closeButton.addEventListener("click", () => closeSidebar(true));
    backdrop.addEventListener("click", () => closeSidebar(true));

    document.addEventListener("keydown", event => {
        if (event.key === "Escape") closeSidebar(true);
    });

    // Modules without a page yet stay visibly unavailable.
    document.querySelectorAll(".nav-item.is-unavailable").forEach(item => {
        item.addEventListener("click", event => {
            event.preventDefault();
            showNotification(
                `${item.dataset.module} module is under development and not available in this prototype.`,
                "info"
            );
        });
    });

    // Selecting a view closes the mobile drawer; the hash change (also
    // from the browser's back and forward buttons) switches the view.
    document.querySelectorAll(".nav-item[data-view]").forEach(item => {
        item.addEventListener("click", () => {
            const drawerWasOpen = sidebar.classList.contains("is-open");
            closeSidebar(false);
            // The current view's link changes no hash: keep focus out of
            // the closed drawer.
            if (drawerWasOpen && item.dataset.view === viewFromHash(window.location.hash)) {
                document.getElementById("main").focus({ preventScroll: true });
            }
        });
    });

    window.addEventListener("hashchange", () => {
        showView(viewFromHash(window.location.hash), true);
    });
    showView(viewFromHash(window.location.hash), false);
}


// 4. NOTIFICATIONS

function showNotification(message, type = "info") {
    const region = document.getElementById("toastRegion");
    if (!region) return;

    const icons = { success: "i-check", error: "i-error", info: "i-info" };
    const toast = document.createElement("div");
    toast.className = `toast toast--${type}`;
    toast.setAttribute("role", type === "error" ? "alert" : "status");

    const text = document.createElement("span");
    text.textContent = message;
    toast.append(iconNode(icons[type] || icons.info), text);
    region.appendChild(toast);

    // Keep at most three notifications on screen.
    while (region.children.length > 3) {
        region.firstElementChild.remove();
    }

    const lifetime = type === "error" ? 6000 : 3500;
    setTimeout(() => {
        toast.classList.add("is-leaving");
        setTimeout(() => toast.remove(), 220);
    }, lifetime);
}


// 5. REQUEST AND CARD STATE HELPERS

function formatErrorDetail(detail) {
    if (!detail) return "";
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
        return detail
            .map(item => {
                const field = (item.loc || []).slice(1).join(".");
                return field ? `${field}: ${item.msg}` : item.msg;
            })
            .join("; ");
    }
    return "";
}

// Sends a fixed demonstration input to the backend and returns the
// model's prediction object, or throws an Error with a readable message.
async function postPrediction(path, payload, label) {
    let response;

    try {
        response = await fetch(`${API_BASE_URL}${path}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
    } catch (networkError) {
        setApiStatus("offline");
        throw new Error(
            `Cannot reach the backend at ${API_BASE_URL}. ` +
            "Start it with the command in README.md, then try again."
        );
    }

    let data = null;
    try {
        data = await response.json();
    } catch (parseError) {
        data = null;
    }

    if (!response.ok) {
        const detail = formatErrorDetail(data && data.detail);
        throw new Error(
            `${label} failed (HTTP ${response.status})` +
            (detail ? `: ${detail}` : ".")
        );
    }

    if (!data || !data.success) {
        throw new Error(`${label} was unsuccessful.`);
    }

    setApiStatus("online");
    return data.prediction;
}

function setButtonBusy(button, busy, busyLabel) {
    const label = button.querySelector(".btn-label");

    if (busy) {
        button.disabled = true;
        button.classList.add("is-loading");
        button.setAttribute("aria-busy", "true");
        if (!button.querySelector(".spinner")) {
            const spinner = document.createElement("span");
            spinner.className = "spinner";
            spinner.setAttribute("aria-hidden", "true");
            button.insertBefore(spinner, label);
        }
        label.textContent = busyLabel;
    } else {
        button.disabled = false;
        button.classList.remove("is-loading");
        button.removeAttribute("aria-busy");
        const spinner = button.querySelector(".spinner");
        if (spinner) spinner.remove();
        label.textContent = button.dataset.label;
    }
}

function setCardState(cardId, state) {
    const card = document.getElementById(cardId);
    if (card) card.dataset.state = state;
}

function showCardError(errorId, message) {
    const box = document.getElementById(errorId);
    if (!box) return;
    const text = document.createElement("span");
    text.textContent = message;
    box.replaceChildren(iconNode("i-error"), text);
    box.hidden = false;
}

function hideCardError(errorId) {
    const box = document.getElementById(errorId);
    if (box) box.hidden = true;
}

function markUpdated(elementId, succeeded) {
    const element = document.getElementById(elementId);
    if (!element) return;
    const time = formatClock(new Date());
    element.replaceChildren(
        iconNode(succeeded ? "i-check" : "i-error"),
        document.createTextNode(succeeded ? `Updated ${time}` : `Failed at ${time}`)
    );
}


// 6. ANOMALY DETECTION API INTEGRATION

// Demonstration readings use the isolated demo endpoint, which scores
// each reading with its own empty history. The shared live anomaly
// history is never changed by the dashboard demo.
async function predictAppliance(appliance, power, state) {
    return postPrediction(
        `/api/anomaly/demo/predict`,
        {
            appliance: appliance,
            power_w: power,
            state: state
        },
        `${appliance} anomaly check`
    );
}

function scorePosition(score) {
    const { min, max } = SCORE_DISPLAY_RANGE;
    return clamp((score - min) / (max - min), 0, 1) * 100;
}

function updateApplianceDisplay(prediction) {
    const appliance = prediction.appliance.toLowerCase();

    const statusElement = document.getElementById(`${appliance}Status`);
    const powerElement = document.getElementById(`${appliance}Power`);
    const tile = document.getElementById(`${appliance}Tile`);

    if (!statusElement || !powerElement || !tile) {
        throw new Error(`Dashboard elements missing for ${appliance}.`);
    }

    const status = prediction.is_anomaly ? "anomaly" : "normal";
    statusElement.textContent = prediction.status;
    statusElement.dataset.status = status;
    tile.dataset.status = status;

    powerElement.textContent =
        `Demo reading: ${prediction.power_w} W \u00b7 commanded ` +
        (prediction.state === 1 ? "ON" : "OFF");

    document.getElementById(`${appliance}Score`).textContent =
        `${prediction.anomaly_score.toFixed(3)} \u00b7 threshold ${prediction.threshold.toFixed(3)}`;
    document.getElementById(`${appliance}ScoreFill`).style.width =
        `${scorePosition(prediction.anomaly_score)}%`;
    document.getElementById(`${appliance}ThresholdMark`).style.left =
        `${scorePosition(prediction.threshold)}%`;
}

function updateAnomalySummary(predictions) {
    const anomalyCount = predictions.filter(item => item.is_anomaly).length;

    document.getElementById("anomalyValue").textContent =
        `${anomalyCount} of ${predictions.length} demo readings flagged`;
}

async function runAnomalyDemo() {
    const button = document.getElementById("anomalyDemoButton");

    setButtonBusy(button, true, "Checking...");
    setCardState("applianceCard", "loading");
    hideCardError("anomalyError");

    try {
        const fanPrediction = await predictAppliance("Fan", 85.0, 1);
        const ledPrediction = await predictAppliance("LED", 15.0, 1);

        updateApplianceDisplay(fanPrediction);
        updateApplianceDisplay(ledPrediction);
        updateAnomalySummary([fanPrediction, ledPrediction]);

        setCardState("applianceCard", "success");
        markUpdated("anomalyUpdated", true);
        showNotification(
            `Anomaly demo: Fan ${fanPrediction.status}, LED ${ledPrediction.status}.`,
            "success"
        );

        console.log("Fan prediction:", fanPrediction);
        console.log("LED prediction:", ledPrediction);

    } catch (error) {
        console.error("Anomaly integration error:", error);
        setCardState("applianceCard", "error");
        markUpdated("anomalyUpdated", false);
        showCardError("anomalyError", error.message);
        showNotification("Anomaly demo failed. " + error.message, "error");

    } finally {
        setButtonBusy(button, false);
    }
}


// 7. OCCUPANCY PREDICTION API INTEGRATION

const OCCUPANCY_INPUT_LABELS = [
    ["temperature", "Temperature", "\u00b0C", 2],
    ["humidity", "Humidity", "%", 2],
    ["light", "Light", "lux", 1],
    ["co2", "CO\u2082", "ppm", 1],
    ["humidity_ratio", "Humidity ratio", "kg/kg", 5]
];

function renderOccupancyInputs() {
    const list = document.getElementById("occupancyInputs");
    if (!list) return;

    list.replaceChildren(...OCCUPANCY_INPUT_LABELS.map(([key, name, unit, digits]) => {
        const wrapper = document.createElement("div");
        const term = document.createElement("dt");
        const value = document.createElement("dd");
        const unitSpan = document.createElement("span");
        term.textContent = name;
        value.textContent = formatNumber(OCCUPANCY_DEMO_INPUT[key], digits);
        unitSpan.textContent = unit;
        value.appendChild(unitSpan);
        wrapper.append(term, value);
        return wrapper;
    }));
}

function updateOccupancyDisplay(prediction) {
    const card = document.getElementById("occupancyCard");
    const probability = prediction.occupancy_probability;
    const threshold = prediction.threshold;
    const occupied = prediction.status === "Occupied";
    const circumference = 2 * Math.PI * 50;

    card.dataset.hasResult = "true";
    card.dataset.result = occupied ? "occupied" : "unoccupied";

    const pill = document.getElementById("occupancyValue");
    pill.textContent = prediction.status;
    pill.dataset.status = occupied ? "occupied" : "unoccupied";

    document.getElementById("occupancyProbability").textContent =
        `${(probability * 100).toFixed(1)}%`;
    document.getElementById("occupancyGaugeFill").style.strokeDashoffset =
        `${circumference * (1 - clamp(probability, 0, 1))}`;
    document.getElementById("occupancyThresholdMark").setAttribute(
        "transform", `rotate(${threshold * 360} 60 60)`
    );

    document.getElementById("occupancyThreshold").textContent =
        `${(threshold * 100).toFixed(0)}%`;

    const margin = (probability - threshold) * 100;
    document.getElementById("occupancyMargin").textContent =
        `${margin >= 0 ? "+" : "\u2212"}${Math.abs(margin).toFixed(1)} points ` +
        (margin >= 0 ? "above" : "below");
}

async function runOccupancyDemo() {
    const button = document.getElementById("occupancyDemoButton");

    setButtonBusy(button, true, "Predicting...");
    setCardState("occupancyCard", "loading");
    hideCardError("occupancyError");

    try {
        const prediction = await postPrediction(
            "/api/occupancy/predict",
            OCCUPANCY_DEMO_INPUT,
            "Occupancy prediction"
        );

        updateOccupancyDisplay(prediction);

        setCardState("occupancyCard", "success");
        markUpdated("occupancyUpdated", true);
        showNotification(
            `Occupancy prediction: ${prediction.status} ` +
            `(${prediction.confidence_percentage}% occupied probability).`,
            "success"
        );

        console.log("Occupancy prediction:", prediction);

    } catch (error) {
        console.error("Occupancy integration error:", error);
        setCardState("occupancyCard", "error");
        markUpdated("occupancyUpdated", false);
        showCardError("occupancyError", error.message);
        showNotification("Occupancy prediction failed. " + error.message, "error");

    } finally {
        setButtonBusy(button, false);
    }
}


// 8. ENERGY FORECASTING API INTEGRATION

// Day and time of the forecast interval, decoded from the input's own
// cyclical time encoding (sin/cos of minutes since midnight).
function describeForecastInterval(input) {
    let angle = Math.atan2(input.time_sin, input.time_cos);
    if (angle < 0) angle += 2 * Math.PI;
    const minutes = Math.round((angle / (2 * Math.PI)) * 1440) % 1440;
    const hours = String(Math.floor(minutes / 60)).padStart(2, "0");
    const mins = String(minutes % 60).padStart(2, "0");
    return `${WEEKDAYS[input.next_day_of_week]} ${hours}:${mins}`;
}

function niceStep(maxValue) {
    const steps = [10, 20, 25, 50, 100, 200, 250, 500, 1000];
    return steps.find(step => maxValue / step <= 4) || 1000;
}

function svgElement(name, attributes, text) {
    const element = document.createElementNS(SVG_NS, name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, value));
    if (text !== undefined) element.textContent = text;
    return element;
}

// Plots the model's actual input history (dataset values) and, once the
// API has answered, the returned forecast. No other values are drawn.
function renderEnergyChart() {
    const container = document.getElementById("energyChart");
    if (!container) return;

    const width = container.clientWidth;
    const height = container.clientHeight;
    if (!width || !height) return;

    const input = ENERGY_DEMO_INPUT;
    const history = [
        { t: -60, v: input.energy_lag_6 },
        { t: -30, v: input.energy_lag_3 },
        { t: -20, v: input.energy_lag_2 },
        { t: -10, v: input.energy_lag_1 },
        { t: 0, v: input.energy_current }
    ];

    const values = history.map(point => point.v);
    if (lastEnergyForecast !== null) values.push(lastEnergyForecast);

    const step = niceStep(Math.max(...values) * 1.15);
    const yMax = Math.ceil((Math.max(...values) * 1.15) / step) * step;

    const pad = { left: 40, right: 58, top: 22, bottom: 26 };
    const innerWidth = width - pad.left - pad.right;
    const innerHeight = height - pad.top - pad.bottom;
    const x = t => pad.left + ((t + 60) / 70) * innerWidth;
    const y = v => pad.top + innerHeight - (v / yMax) * innerHeight;

    const svg = svgElement("svg", {
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": lastEnergyForecast === null
            ? "Model input history in watt-hours for the last 60 minutes."
            : `Model input history and a forecast of ${lastEnergyForecast.toFixed(2)} watt-hours for the next 10 minutes.`
    });

    // Horizontal grid and y labels
    for (let value = 0; value <= yMax; value += step) {
        svg.appendChild(svgElement("line", {
            class: "chart-grid", x1: pad.left, x2: width - pad.right, y1: y(value), y2: y(value)
        }));
        svg.appendChild(svgElement("text", {
            x: pad.left - 8, y: y(value) + 4, "text-anchor": "end"
        }, String(value)));
    }
    svg.appendChild(svgElement("text", { x: pad.left - 8, y: pad.top - 10, "text-anchor": "end" }, "Wh"));

    // X labels (every 10 minutes; every 20 on narrow screens)
    const every = width < 420 ? 20 : 10;
    for (let t = -60; t <= 10; t += 10) {
        if ((t + 60) % every !== 0 && t !== 10 && t !== 0) continue;
        const future = width < 420 ? `+${t}` : `+${t} min`;
        const label = t === 0 ? "0" : t > 0 ? future : `\u2212${Math.abs(t)}`;
        svg.appendChild(svgElement("text", {
            x: x(t), y: height - 6, "text-anchor": "middle"
        }, label));
    }

    // "Now" marker, labelled above the plot so it never collides with axis labels
    svg.appendChild(svgElement("line", {
        class: "chart-now", x1: x(0), x2: x(0), y1: pad.top - 4, y2: pad.top + innerHeight
    }));
    svg.appendChild(svgElement("text", {
        x: x(0), y: pad.top - 10, "text-anchor": "middle"
    }, "Now"));

    // Gap between -60 and -30 (lags 4 and 5 are not model inputs)
    svg.appendChild(svgElement("path", {
        class: "chart-gap",
        d: `M${x(-60)} ${y(history[0].v)} L${x(-30)} ${y(history[1].v)}`
    }));

    // Consecutive 10-minute inputs
    const linePath = history.slice(1)
        .map((point, index) => `${index === 0 ? "M" : "L"}${x(point.t)} ${y(point.v)}`)
        .join(" ");
    svg.appendChild(svgElement("path", { class: "chart-input", d: linePath }));

    if (lastEnergyForecast !== null) {
        svg.appendChild(svgElement("path", {
            class: "chart-forecast",
            d: `M${x(0)} ${y(input.energy_current)} L${x(10)} ${y(lastEnergyForecast)}`
        }));
    }

    history.forEach(point => {
        svg.appendChild(svgElement("circle", {
            class: "chart-point", cx: x(point.t), cy: y(point.v), r: 4
        }));
    });

    if (lastEnergyForecast !== null) {
        svg.appendChild(svgElement("circle", {
            class: "chart-point chart-point--forecast",
            cx: x(10), cy: y(lastEnergyForecast), r: 6
        }));
        svg.appendChild(svgElement("text", {
            class: "chart-label-forecast",
            x: x(10), y: y(lastEnergyForecast) - 12, "text-anchor": "middle"
        }, `${lastEnergyForecast.toFixed(1)} Wh`));
    } else {
        // Empty slot where the forecast will appear after the API answers
        svg.appendChild(svgElement("circle", {
            class: "chart-slot", cx: x(10), cy: y(input.energy_current), r: 6
        }));
    }

    container.replaceChildren(svg);
}

function updateEnergyDisplay(prediction) {
    lastEnergyForecast = prediction.predicted_energy;

    document.getElementById("energyValue").textContent =
        prediction.predicted_energy.toFixed(2);
    document.getElementById("energyHorizon").textContent =
        prediction.prediction_horizon_minutes;
    document.getElementById("energyTarget").textContent =
        describeForecastInterval(ENERGY_DEMO_INPUT);
    // validation_mae from the API is not displayed: it belongs to the model
    // before its final retraining, not to the deployed model.
    // Zero-width space lets the long class name wrap before "Regressor".
    document.getElementById("energyModel").textContent =
        String(prediction.model_name).replace(/(?=Regressor$)/, "\u200b");

    renderEnergyChart();
}

async function runEnergyDemo() {
    const button = document.getElementById("energyDemoButton");

    setButtonBusy(button, true, "Forecasting...");
    setCardState("energyCard", "loading");
    hideCardError("energyError");

    try {
        const prediction = await postPrediction(
            "/api/energy/predict",
            ENERGY_DEMO_INPUT,
            "Energy forecast"
        );

        updateEnergyDisplay(prediction);

        setCardState("energyCard", "success");
        markUpdated("energyUpdated", true);
        showNotification(
            `Energy forecast: ${prediction.predicted_energy.toFixed(2)} Wh for the next ` +
            `${prediction.prediction_horizon_minutes} minutes (whole-house dataset model).`,
            "success"
        );

        console.log("Energy forecast:", prediction);

    } catch (error) {
        console.error("Energy integration error:", error);
        setCardState("energyCard", "error");
        markUpdated("energyUpdated", false);
        showCardError("energyError", error.message);
        showNotification("Energy forecast failed. " + error.message, "error");

    } finally {
        setButtonBusy(button, false);
    }
}


// 9. RUN ALL DEMONSTRATIONS

async function runAllDemos() {
    const button = document.getElementById("runAllButton");

    setButtonBusy(button, true, "Running demonstrations...");
    try {
        await runOccupancyDemo();
        await runEnergyDemo();
        await runAnomalyDemo();
    } finally {
        setButtonBusy(button, false);
    }
}


// 10. ENERGY ANALYTICS: DEVICES AND READ-ONLY ENERGY DATA
//
// GET requests only, to the backend's read-only energy endpoints (they
// answer only on this computer). Requests start when the Energy Analytics
// view is shown, when the device changes and when Refresh is pressed;
// never on the Overview, and there is no polling. Every response is
// checked against the backend's response models and kept in memory only.
// The summary fills the figures and the Fan/LED comparison (Task 15F-E),
// the history the hourly chart (Task 15F-F), the recommendations and the
// savings simulation their two panels (Task 15F-G). The backend decides
// what is recommended and what can be simulated; nothing here switches an
// appliance.

const ENERGY_DEVICE_STORAGE_KEY = "greenSmartHome.energyAnalytics.deviceId";
// Same rule as the backend (backend/api/telemetry_schemas.py).
const DEVICE_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const DEVICE_LIST_LIMIT = 1000; // the backend's largest page size
// The energy endpoints default to the last 24 hours, the only period
// offered (a week can exceed the backend's 100,000-reading limit).
const ENERGY_HISTORY_BUCKET = "1h";
const ENERGY_SOURCE_LABELS = {
    esp32: "ESP32",
    simulated: "simulated",
    dataset: "dataset",
    mixed: "mixed sources"
};
const TELEMETRY_STATUSES = ["fresh", "stale", "no_readings", "inconsistent", "too_many_readings"];
const ENERGY_ENDPOINT_LABELS = {
    summary: "energy summary",
    history: "energy history",
    recommendations: "recommendations",
    savings: "savings simulation"
};
// Savings simulation length: the API takes whole minutes from 1 to 1440
// and defaults to 60. Only these lengths are offered.
const SAVINGS_DEFAULT_MINUTES = 60;
const SAVINGS_DURATIONS = [15, 30, 60, 120, 240, 480, 720, 1440];
const SAVINGS_STATUSES = ["simulated", "baseline_only_no_valid_recommendation",
    "not_applicable_appliance_off", "not_simulated"];
const RULE_IDS = { Fan: "R1_FAN_UNOCCUPIED", LED: "R2_LED_UNOCCUPIED" };

const energyAnalytics = {
    devices: null,         // validated list from the last successful discovery
    selectedDeviceId: null,
    loadedDeviceId: null,  // device whose energy data last loaded completely
    data: null,            // { summary, history, recommendations, savings }, in memory only
    lastSuccessAt: null,   // when this page received that data (browser clock)
    summary: null,         // { deviceId, body, receivedAt, outdated } shown in the figures
    history: null,         // { deviceId, body, receivedAt, outdated, activeIndex, unit } in the chart
    historyError: null,    // { deviceId, message } when the history could not be loaded
    recommendations: null, // { deviceId, body, receivedAt, outdated } in the recommendations panel
    recommendationsError: null, // { deviceId, message }
    savingsMinutes: SAVINGS_DEFAULT_MINUTES, // chosen simulation length (memory only)
    savings: null,         // { deviceId, minutes, body, receivedAt, outdated } in the savings panel
    savingsError: null,    // { deviceId, minutes, message }
    savingsRequest: null,  // a simulation-only request (new length), if any
    needsRefresh: false,   // the last load failed: wait for Refresh
    request: null          // the load in progress, if any
};

class EnergyRequestError extends Error {
    constructor(kind, status = null, detail = null) {
        super(kind);
        this.name = "EnergyRequestError";
        this.kind = kind;
        this.status = status;
        this.detail = detail;
    }
}

// ---------- Response checks (shapes from backend/api/*_schemas.py) ----------

function isPlainObject(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
}

function isOptional(value, check) {
    return value === null || check(value);
}

function isText(value) {
    return typeof value === "string";
}

function isCount(value) {
    return Number.isInteger(value) && value >= 0;
}

function isSourceLabel(value) {
    return value === null || Object.prototype.hasOwnProperty.call(ENERGY_SOURCE_LABELS, value);
}

function isEnergyPeriod(period) {
    return isPlainObject(period)
        && isText(period.start_time)
        && isText(period.end_time)
        && isFiniteNumber(period.seconds);
}

function isPagination(pagination) {
    return isPlainObject(pagination)
        && isCount(pagination.total)
        && isCount(pagination.returned)
        && typeof pagination.has_more === "boolean";
}

// GET /api/v1/devices -> { success, pagination, items: [DeviceItem] }
function validateDeviceList(body) {
    if (!isPlainObject(body) || body.success !== true || !Array.isArray(body.items)
        || !isPagination(body.pagination)) {
        return null;
    }
    const seen = new Set();
    const devices = [];
    for (const item of body.items) {
        if (!isPlainObject(item)
            || !isText(item.device_id) || !DEVICE_ID_PATTERN.test(item.device_id)
            || seen.has(item.device_id)
            || !isText(item.name) || !isText(item.device_type)
            || !isText(item.created_at) || !isOptional(item.last_seen_at, isText)) {
            return null;
        }
        seen.add(item.device_id);
        devices.push({
            device_id: item.device_id,
            name: item.name,
            device_type: item.device_type,
            last_seen_at: item.last_seen_at
        });
    }
    return { devices, hasMore: body.pagination.has_more };
}

function isNonNegative(value) {
    return isFiniteNumber(value) && value >= 0;
}

// The backend's division can give 100.00000000000001 for a fully
// measured period: allow floating-point excess, nothing more.
function isPercent(value) {
    return isFiniteNumber(value) && value >= 0 && value <= 100 + 1e-9;
}

function isSourceList(value) {
    return Array.isArray(value) && value.every(source => isText(source)
        && source !== "mixed" && Object.prototype.hasOwnProperty.call(ENERGY_SOURCE_LABELS, source));
}

function isEnergyBySource(value) {
    return isPlainObject(value) && Object.values(value).every(isNonNegative);
}

function isApplianceSummary(appliance) {
    return isPlainObject(appliance)
        && isCount(appliance.readings_in_period)
        && isNonNegative(appliance.energy_wh)
        && isNonNegative(appliance.energy_kwh)
        && isNonNegative(appliance.measured_seconds)
        && isNonNegative(appliance.unmeasured_seconds)
        && isOptional(appliance.average_power_w, isNonNegative)
        && isOptional(appliance.coverage_percent, isPercent)
        && isOptional(appliance.current_power_w, isNonNegative)
        && isEnergyBySource(appliance.energy_wh_by_source)
        && isSourceList(appliance.sources)
        && isSourceLabel(appliance.source_label)
        && isOptional(appliance.latest_reading, reading => isPlainObject(reading)
            && isText(reading.received_at)
            && isNonNegative(reading.power_w)
            && isNonNegative(reading.age_seconds)
            && (reading.state === "ON" || reading.state === "OFF"));
}

// GET /api/v1/energy/summary -> EnergySummaryResponse
function validateEnergySummary(body, deviceId) {
    return isPlainObject(body)
        && body.success === true
        && body.device_id === deviceId
        && isEnergyPeriod(body.period)
        && isSourceLabel(body.source_label)
        && isPlainObject(body.appliances)
        && isApplianceSummary(body.appliances.Fan)
        && isApplianceSummary(body.appliances.LED)
        && isPlainObject(body.combined)
        && isNonNegative(body.combined.energy_wh)
        && isNonNegative(body.combined.energy_kwh)
        && isOptional(body.combined.lowest_coverage_percent, isPercent);
}

// GET /api/v1/energy/history -> EnergyHistoryResponse
const UTC_STAMP = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/;
const HOUR_MS = 60 * 60 * 1000;

function parseUtcStamp(text) {
    return isText(text) && UTC_STAMP.test(text) ? Date.parse(text) : NaN;
}

function isKnownSource(source) {
    return source !== "mixed" && Object.prototype.hasOwnProperty.call(ENERGY_SOURCE_LABELS, source);
}

function isBucketEnergy(energy, seconds) {
    return isPlainObject(energy)
        && isNonNegative(energy.energy_wh)
        && isNonNegative(energy.energy_kwh)
        && isNonNegative(energy.measured_seconds)
        && isNonNegative(energy.unmeasured_seconds)
        && Math.abs(energy.measured_seconds + energy.unmeasured_seconds - seconds) < 0.01
        && isOptional(energy.average_power_w, isNonNegative)
        && isOptional(energy.coverage_percent, isPercent)
        && isEnergyBySource(energy.energy_wh_by_source)
        && Object.keys(energy.energy_wh_by_source).every(isKnownSource);
}

// One hour of the history; next: where the following (older) hour must end.
function isEnergyBucket(item, periodStart, periodEnd, next) {
    if (!isPlainObject(item)) return false;
    const start = parseUtcStamp(item.bucket_start);
    const end = parseUtcStamp(item.bucket_end);
    const low = parseUtcStamp(item.period_start);
    const high = parseUtcStamp(item.period_end);
    if ([start, end, low, high].some(Number.isNaN)) return false;
    const seconds = (high - low) / 1000;
    const combined = item.combined;
    return end - start === HOUR_MS
        && start % HOUR_MS === 0                       // aligned to UTC hours
        && high === next                               // contiguous, newest first
        && low === Math.max(start, periodStart)
        && high === Math.min(end, periodEnd)
        && low < high
        && item.is_partial === (low !== start || high !== end)
        && isPlainObject(item.appliances)
        && isBucketEnergy(item.appliances.Fan, seconds)
        && isBucketEnergy(item.appliances.LED, seconds)
        && isPlainObject(combined)
        && isNonNegative(combined.energy_wh)
        && isNonNegative(combined.energy_kwh)
        && isOptional(combined.lowest_coverage_percent, isPercent)
        && Math.abs(combined.energy_wh - item.appliances.Fan.energy_wh - item.appliances.LED.energy_wh)
            <= 1e-6 * Math.max(1, combined.energy_wh);
}

// GET /api/v1/energy/history -> EnergyHistoryResponse. Every hour of the
// period must be there, in order, with no gap.
function validateEnergyHistory(body, deviceId) {
    if (!(isPlainObject(body)
        && body.success === true
        && body.device_id === deviceId
        && isEnergyPeriod(body.period)
        && body.timezone === "UTC"
        && isPlainObject(body.filters)
        && body.filters.bucket === ENERGY_HISTORY_BUCKET
        && body.filters.appliance_name === null
        && isPagination(body.pagination)
        && Array.isArray(body.items))) {
        return false;
    }
    const page = body.pagination;
    if (page.offset !== 0 || page.has_more || page.returned !== body.items.length
        || page.total !== body.items.length) {
        return false;
    }
    const periodStart = parseUtcStamp(body.period.start_time);
    const periodEnd = parseUtcStamp(body.period.end_time);
    if (!(periodStart < periodEnd)) return false;
    if (body.items.length === 0) return true;
    let next = periodEnd;
    for (const item of body.items) {
        if (!isEnergyBucket(item, periodStart, periodEnd, next)) return false;
        next = Date.parse(item.period_start);
    }
    return next === periodStart;
}

// GET /api/v1/energy/recommendations -> RecommendationResponse
function isProbability(value) {
    return isFiniteNumber(value) && value >= 0 && value <= 1;
}

function isTimestamp(value) {
    return isText(value) && !Number.isNaN(Date.parse(value));
}

function isTextList(value) {
    return Array.isArray(value) && value.every(isText);
}

// The backend lists the Fan and the LED exactly once across these lists.
function coversBothAppliances(...lists) {
    const names = lists.flat().map(item => item.appliance_name).sort();
    return names.length === 2 && names[0] === "Fan" && names[1] === "LED";
}

function isRuleFor(item) {
    return isPlainObject(item)
        && Object.prototype.hasOwnProperty.call(RULE_IDS, item.appliance_name)
        && item.rule_id === RULE_IDS[item.appliance_name];
}

function isEvidence(evidence) {
    return isPlainObject(evidence)
        && isNonNegative(evidence.window_seconds)
        && isNonNegative(evidence.unoccupied_duration_seconds)
        && isCount(evidence.supporting_readings)
        && isPercent(evidence.occupancy_coverage_percent)
        && isOptional(evidence.lowest_unoccupied_probability, isProbability)
        && isProbability(evidence.required_unoccupied_probability)
        && isTimestamp(evidence.latest_supporting_reading_at)
        && isSourceList(evidence.sources)
        && isSourceLabel(evidence.source_label);
}

function isRecommendation(item) {
    return isRuleFor(item)
        && isEvidence(item)
        && item.recommendation === "switch_off"
        && item.current_state === "ON"
        && isNonNegative(item.current_power_w)
        && item.current_occupancy_status === "Unoccupied"
        && isProbability(item.current_unoccupied_probability)
        && isText(item.reason)
        && isNonNegative(item.potential_saving_wh_per_hour)
        && item.saving_type === "estimated_potential"
        && isTextList(item.limitations);
}

function isSuppression(item) {
    return isRuleFor(item)
        && Array.isArray(item.reasons) && item.reasons.length > 0
        && item.reasons.every(reason => isPlainObject(reason) && isText(reason.code) && isText(reason.message))
        && isOptional(item.evidence, isEvidence);
}

function isLatestReading(reading) {
    return isPlainObject(reading)
        && isTimestamp(reading.received_at)
        && isFiniteNumber(reading.age_seconds)
        && isOptional(reading.sequence, Number.isInteger)
        && isSourceList([reading.source])
        && [null, "Occupied", "Unoccupied"].includes(reading.occupancy_status)
        && isOptional(reading.occupied_probability, isProbability);
}

// backend/api/recommendation_schemas.py. Only the shape and consistency
// are checked; the rules themselves are never evaluated here.
function validateRecommendations(body, deviceId) {
    return isPlainObject(body)
        && body.success === true
        && body.device_id === deviceId
        && body.automatic_control === false
        && isTimestamp(body.evaluated_at)
        && TELEMETRY_STATUSES.includes(body.telemetry_status)
        && isOptional(body.latest_reading, isLatestReading)
        && (body.telemetry_status === "no_readings") === (body.latest_reading === null)
        && isSourceLabel(body.source_label)
        && Array.isArray(body.recommendations) && body.recommendations.every(isRecommendation)
        && Array.isArray(body.suppressed) && body.suppressed.every(isSuppression)
        && coversBothAppliances(body.recommendations, body.suppressed)
        // Only recent telemetry can support a recommendation.
        && (body.telemetry_status === "fresh" || body.recommendations.length === 0);
}

function isEnergyAmount(value) {
    return isPlainObject(value) && isNonNegative(value.energy_wh) && isNonNegative(value.energy_kwh);
}

function isUnavailableReason(value) {
    return isText(value) || (isTextList(value) && value.length > 0);
}

// Which values an appliance result has follows from its status
// (simulate_appliance in backend/services/savings_simulation.py).
function isSavingsAppliance(item, minutes) {
    if (!(isPlainObject(item)
        && Object.prototype.hasOwnProperty.call(RULE_IDS, item.appliance_name)
        && item.simulation_type === "hypothetical"
        && item.source_label === "simulated"
        && isSourceLabel(item.recommendation_source_label)
        && isNonNegative(item.assumed_power_w)
        && item.standby_power_w === 0
        && item.duration_minutes === minutes
        && item.duration_seconds === minutes * 60
        && isTimestamp(item.start) && isTimestamp(item.end)
        && isOptional(item.baseline, isEnergyAmount)
        && isOptional(item.optimized, isEnergyAmount)
        && isOptional(item.potential_savings, isEnergyAmount)
        && isOptional(item.percentage_reduction, isPercent))) {
        return false;
    }
    const nothingSimulated = item.optimized === null && item.potential_savings === null
        && item.percentage_reduction === null && item.rule_id === null
        && isUnavailableReason(item.unavailable_reason);
    switch (item.status) {
        case "simulated":
            return item.rule_id === RULE_IDS[item.appliance_name] && item.current_state === "ON"
                && item.baseline !== null && item.optimized !== null && item.potential_savings !== null
                && item.unavailable_reason === null;
        case "baseline_only_no_valid_recommendation":
            return nothingSimulated && item.current_state === "ON" && item.baseline !== null;
        case "not_applicable_appliance_off":
            return nothingSimulated && item.current_state === "OFF" && item.baseline === null;
        default:
            return false;
    }
}

function isNotSimulated(item) {
    return isPlainObject(item)
        && Object.prototype.hasOwnProperty.call(RULE_IDS, item.appliance_name)
        && isText(item.reason)
        && isTextList(item.recommendation_reasons);
}

function overallSavingsStatus(appliances) {
    const statuses = appliances.map(item => item.status);
    if (statuses.length === 0) return "not_simulated";
    return ["simulated", "baseline_only_no_valid_recommendation"].find(status => statuses.includes(status))
        || "not_applicable_appliance_off";
}

function isSavingsTotals(totals, appliances) {
    const switched = appliances.filter(item => item.status === "simulated").map(item => item.appliance_name);
    return isPlainObject(totals)
        && isEnergyAmount(totals.baseline)
        && isEnergyAmount(totals.optimized)
        && isEnergyAmount(totals.potential_savings)
        && isOptional(totals.percentage_reduction, isPercent)
        && isTextList(totals.appliances_switched_off_hypothetically)
        && totals.appliances_switched_off_hypothetically.join() === switched.join();
}

// backend/api/savings_schemas.py, for the requested device and length.
function validateSavingsSimulation(body, deviceId, minutes) {
    if (!(isPlainObject(body)
        && body.success === true
        && body.device_id === deviceId
        && isTimestamp(body.recommendations_evaluated_at)
        && body.simulation_type === "hypothetical"
        && body.source_label === "simulated"
        && body.savings_type === "simulated_potential"
        && body.automatic_control === false
        && body.stored === false
        && body.duration_minutes === minutes
        && isTextList(body.assumptions) && body.assumptions.length > 0
        && Array.isArray(body.appliances) && body.appliances.every(item => isSavingsAppliance(item, minutes))
        && Array.isArray(body.not_simulated) && body.not_simulated.every(isNotSimulated)
        && coversBothAppliances(body.appliances, body.not_simulated)
        && SAVINGS_STATUSES.includes(body.status)
        && body.status === overallSavingsStatus(body.appliances))) {
        return false;
    }
    // Nothing simulated: no scenario, so no start, end or totals. Null
    // times never stand for a completed simulation.
    if (body.appliances.length === 0) {
        return body.start === null && body.end === null && body.totals === null;
    }
    const withBaseline = body.appliances.some(item => item.baseline !== null);
    return isTimestamp(body.start) && isTimestamp(body.end)
        && (withBaseline ? isSavingsTotals(body.totals, body.appliances) : body.totals === null);
}

// ---------- Requests ----------

function isAbortError(error) {
    return Boolean(error) && error.name === "AbortError";
}

function energyErrorFromResponse(status, body) {
    const detail = isPlainObject(body) ? body.detail : null;
    if (status === 403) return new EnergyRequestError("access_denied", status);
    if (status === 404) return new EnergyRequestError("not_found", status);
    if (status === 422) {
        const items = Array.isArray(detail) ? detail : [];
        const tooMany = items.find(item => isPlainObject(item) && item.type === "too_many_readings");
        const notPossible = items.find(item => isPlainObject(item) && item.type === "simulation_not_possible");
        if (notPossible) {
            return new EnergyRequestError("simulation_not_possible", status,
                isText(notPossible.msg) ? notPossible.msg : null);
        }
        return tooMany
            ? new EnergyRequestError("too_many_readings", status, isText(tooMany.msg) ? tooMany.msg : null)
            : new EnergyRequestError("invalid_request", status);
    }
    if (status === 503) return new EnergyRequestError("unavailable", status);
    return new EnergyRequestError("http", status);
}

async function fetchEnergyApi(path, params, signal) {
    const query = new URLSearchParams(params).toString();
    const sentAt = performance.now();
    let response;
    let text;
    try {
        response = await fetch(`${API_BASE_URL}${path}?${query}`, {
            method: "GET",
            cache: "no-store",
            signal
        });
        text = await response.text();
    } catch (error) {
        if (isAbortError(error)) throw error;
        // No response: backend not running, or the browser blocked it.
        noteApiReachable(sentAt, false);
        throw new EnergyRequestError("network");
    }
    noteApiReachable(sentAt, true);

    let body;
    try {
        body = JSON.parse(text);
    } catch (error) {
        body = undefined;
    }
    if (!response.ok) throw energyErrorFromResponse(response.status, body);
    if (body === undefined) throw new EnergyRequestError("malformed", response.status);
    return body;
}

// Only the device and the length are sent: recommendations, power
// values, states and the calculation all come from the backend.
function savingsRequest(deviceId, minutes) {
    return ["/api/v1/energy/savings-simulation", { device_id: deviceId, duration_minutes: minutes },
        body => validateSavingsSimulation(body, deviceId, minutes)];
}

async function loadDeviceEnergy(deviceId, signal, savingsMinutes) {
    const requests = {
        summary: ["/api/v1/energy/summary", { device_id: deviceId }, validateEnergySummary],
        history: ["/api/v1/energy/history", { device_id: deviceId, bucket: ENERGY_HISTORY_BUCKET }, validateEnergyHistory],
        recommendations: ["/api/v1/energy/recommendations", { device_id: deviceId }, validateRecommendations],
        savings: savingsRequest(deviceId, savingsMinutes)
    };
    const names = Object.keys(requests);
    const settled = await Promise.allSettled(names.map(async name => {
        const [path, params, validate] = requests[name];
        const body = await fetchEnergyApi(path, params, signal);
        if (!validate(body, deviceId)) throw new EnergyRequestError("malformed");
        return body;
    }));

    const data = {};
    const failures = [];
    settled.forEach((result, index) => {
        if (result.status === "fulfilled") {
            data[names[index]] = result.value;
        } else if (isAbortError(result.reason)) {
            throw result.reason;
        } else {
            failures.push({ name: names[index], error: result.reason });
        }
    });
    return { data, failures };
}

// ---------- Saved device (only the device ID is stored) ----------

function readSavedEnergyDevice() {
    try {
        const saved = window.localStorage.getItem(ENERGY_DEVICE_STORAGE_KEY);
        if (saved === null) return null;
        if (DEVICE_ID_PATTERN.test(saved)) return saved;
        window.localStorage.removeItem(ENERGY_DEVICE_STORAGE_KEY);
    } catch (error) {
        // Storage unavailable (e.g. blocked): work without it.
    }
    return null;
}

function saveEnergyDevice(deviceId) {
    try {
        window.localStorage.setItem(ENERGY_DEVICE_STORAGE_KEY, deviceId);
    } catch (error) {
        // Storage unavailable: the choice lasts until the page reloads.
    }
}

function forgetSavedEnergyDevice() {
    try {
        window.localStorage.removeItem(ENERGY_DEVICE_STORAGE_KEY);
    } catch (error) {
        // Nothing stored.
    }
}

// ---------- Messages ----------

function describeEnergyError(error, deviceId) {
    switch (error && error.kind) {
        case "network":
            return `The backend at ${API_BASE_URL} could not be reached. Check that it is running, then use Refresh.`;
        case "access_denied":
            return "Access denied (HTTP 403): the energy endpoints answer only on the computer running the backend.";
        case "not_found":
            return `Device ${deviceId} was not found (HTTP 404). Use Refresh to reload the device list.`;
        case "too_many_readings":
            return "The last 24 hours contain too many readings to process in one request (HTTP 422)."
                + (error.detail ? ` ${error.detail}` : "");
        case "simulation_not_possible":
            return `${error.detail || "The stored readings cannot be simulated."} (HTTP 422)`;
        case "invalid_request":
            return "The backend rejected the request as invalid (HTTP 422).";
        case "unavailable":
            return "The database is unavailable (HTTP 503). Try again later with Refresh.";
        case "malformed":
            return "The backend returned a response in an unexpected format, so it was not used.";
        case "http":
            return `Unexpected response from the backend (HTTP ${error.status}).`;
        default:
            return "The request failed for an unknown reason.";
    }
}

function shortEnergyError(error) {
    switch (error && error.kind) {
        case "network": return "backend not reachable";
        case "access_denied": return "access denied, HTTP 403";
        case "not_found": return "device not found, HTTP 404";
        case "too_many_readings": return "too many readings, HTTP 422";
        case "simulation_not_possible": return "simulation not possible, HTTP 422";
        case "invalid_request": return "invalid request, HTTP 422";
        case "unavailable": return "database unavailable, HTTP 503";
        case "malformed": return "unexpected format";
        case "http": return `HTTP ${error.status}`;
        default: return "unknown error";
    }
}

function describeEnergyFailures(failures, deviceId) {
    const kinds = new Set(failures.map(failure => failure.error.kind));
    if (failures.length === Object.keys(ENERGY_ENDPOINT_LABELS).length && kinds.size === 1) {
        return describeEnergyError(failures[0].error, deviceId);
    }
    const parts = failures.map(failure =>
        `${ENERGY_ENDPOINT_LABELS[failure.name]} (${shortEnergyError(failure.error)})`);
    return `Could not load ${parts.join("; ")}. Use Refresh to try again.`;
}

function formatAge(seconds) {
    const minutes = Math.floor(seconds / 60);
    if (minutes < 1) return "less than a minute";
    if (minutes < 60) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    if (hours < 48) return `${hours} h`;
    return `${Math.floor(hours / 24)} days`;
}

function formatStoredTime(text) {
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) return null;
    return date.toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit"
    });
}

function describeLoadedEnergy(deviceId, data) {
    const { summary, recommendations } = data;
    const readings = summary.appliances.Fan.readings_in_period + summary.appliances.LED.readings_in_period;
    if (readings === 0) {
        return {
            state: "empty",
            message: `No Fan or LED readings are stored for ${deviceId} in the last 24 hours.`
        };
    }

    const latest = recommendations.latest_reading;
    const latestTime = latest ? formatStoredTime(latest.received_at) : null;
    const latestText = latest && latestTime
        ? ` Newest stored reading: ${latestTime} (${formatAge(latest.age_seconds)} old).`
        : "";
    if (recommendations.telemetry_status === "stale") {
        return {
            state: "stale",
            message: `No recent readings for ${deviceId}.${latestText}`
        };
    }
    return {
        state: "ready",
        message: `Energy data received for ${deviceId}.${latestText}`
    };
}

// ---------- Rendering (status and controls only) ----------

function setAnalyticsStatus(state, message) {
    document.getElementById("analyticsStatus").dataset.state = state;
    document.getElementById("analyticsFreshness").textContent = message;
}

function setAnalyticsSource(label) {
    const chip = document.getElementById("analyticsSource");
    if (label === undefined) {
        chip.className = "chip chip--muted";
        chip.textContent = "Source: not loaded";
        return;
    }
    if (label === null) {
        chip.className = "chip chip--muted";
        chip.textContent = "Source: no readings";
        return;
    }
    chip.className = label === "esp32" ? "chip chip--accent" : "chip chip--demo";
    chip.textContent = `Source: ${ENERGY_SOURCE_LABELS[label]}`;
}

function renderLastEnergyUpdate() {
    const element = document.getElementById("analyticsLastUpdate");
    const current = energyAnalytics.lastSuccessAt
        && energyAnalytics.loadedDeviceId === energyAnalytics.selectedDeviceId;
    element.hidden = !current;
    element.textContent = current
        ? `Last successful update: ${formatClock(energyAnalytics.lastSuccessAt)} (time this page received the data)`
        : "";
}

function deviceOptionLabel(device) {
    const name = device.name.trim();
    return name && name !== device.device_id ? `${name} (${device.device_id})` : device.device_id;
}

function renderDeviceOptions() {
    const select = document.getElementById("analyticsDevice");
    const devices = energyAnalytics.devices || [];
    const options = devices.map(device => {
        const option = document.createElement("option");
        option.value = device.device_id;
        option.textContent = deviceOptionLabel(device);
        option.selected = device.device_id === energyAnalytics.selectedDeviceId;
        return option;
    });
    if (options.length === 0) {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = energyAnalytics.devices ? "No devices registered" : "No device loaded";
        options.push(option);
    }
    select.replaceChildren(...options);
}

// ---------- The shared device selection (Task 15F-H) ----------
//
// The dashboard has one Device field (#analyticsDevice) and one selected
// device (energyAnalytics.selectedDeviceId, saved as in Task 15F-D). The
// Energy Analytics, Occupancy, Appliances (Task 15F-I) and Anomaly Alerts
// (Task 15F-J) views all use
// it: the field is moved into the toolbar of whichever of them is shown,
// so there is never a second selector to keep in step.
const DEVICE_FIELD_TOOLBARS = {
    energy: "analyticsToolbar", occupancy: "occupancyToolbar", appliances: "appliancesToolbar",
    alerts: "alertsToolbar"
};

function placeDeviceField(viewName) {
    const toolbar = document.getElementById(DEVICE_FIELD_TOOLBARS[viewName]);
    const field = document.querySelector('label[for="analyticsDevice"]');
    if (toolbar && field && field.parentElement !== toolbar) toolbar.prepend(field);
}

// Disabled while either view is reloading the device list, or when there
// is no device to choose. Only the shown view can have a request: each
// view cancels its own requests when it is left.
function updateDeviceSelect() {
    const discovering = [energyAnalytics.request, occupancyModule.request, applianceModule.request, alertsModule.request]
        .some(request => Boolean(request) && request.kind === "devices");
    document.getElementById("analyticsDevice").disabled =
        discovering || !energyAnalytics.devices || energyAnalytics.devices.length === 0;
}

// A new device discards every loaded result of the old one in every view,
// so none can show another device's data, and every failed load waiting
// for Refresh (that was the old device's); each view loads the new device
// when it is shown.
function discardDeviceResults() {
    clearLoadedEnergy();
    clearLoadedOccupancy();
    clearLoadedAppliances();
    clearLoadedAlerts();
    energyAnalytics.needsRefresh = false;
    occupancyModule.needsRefresh = false;
    applianceModule.needsRefresh = false;
}

function selectDevice(deviceId) {
    energyAnalytics.selectedDeviceId = deviceId;
    discardDeviceResults();
    saveEnergyDevice(deviceId);
}

function updateEnergyControls() {
    const request = energyAnalytics.request;
    setButtonBusy(document.getElementById("analyticsRefresh"), Boolean(request), "Loading...");
    updateDeviceSelect();
    // A full load already runs the simulation at the chosen length.
    document.getElementById("analyticsSavingsDuration").disabled =
        Boolean(request) || !energyAnalytics.selectedDeviceId;
}

// ---------- Figures and Fan/LED comparison (summary only) ----------
//
// Meanings (backend/services/energy_calculation.py and
// energy_monitoring_service.py):
// * energy_wh / energy_kwh: energy of the held readings in the period
//   (each reading's power held until the next, at most max_gap_seconds).
//   Time without a held reading is unmeasured, never filled in, so an
//   appliance with measured_seconds 0 has no measurement: its 0 Wh is
//   shown as "Not measured", never as zero use.
// * coverage_percent: measured time as a share of the period;
//   combined.lowest_coverage_percent: the lower of Fan and LED.
// * average_power_w: energy / measured time (null when nothing measured).
// * current_power_w: the latest reading's power if that reading is at most
//   max_gap_seconds (60 s) old when the request is answered, else null.
// * source_label: "esp32", "simulated", "dataset", "mixed" or null.

const ENERGY_APPLIANCES = ["Fan", "LED"];
const ENERGY_SOURCE_NAMES = {
    esp32: "ESP32",
    simulated: "Simulated",
    dataset: "Dataset",
    mixed: "Mixed"
};
const DAY_SECONDS = 24 * 60 * 60;
const KPI_PLACEHOLDERS = {};

function isMeasured(appliance) {
    return appliance.measured_seconds > 0;
}

// One unit for every energy value on the page, so Fan, LED and the total
// are compared at the same precision.
function energyUnit(summary) {
    return summary.combined.energy_wh >= 1000 ? "kWh" : "Wh";
}

function formatEnergy(item, unit) {
    const value = unit === "kWh" ? item.energy_kwh : item.energy_wh;
    const digits = unit === "kWh" ? 3 : 1;
    return formatSmall(value, digits);
}

// Never round a positive value down to a zero.
function formatSmall(value, digits) {
    const step = 10 ** -digits;
    if (value > 0 && value < step / 2) return `< ${formatNumber(step, digits)}`;
    return formatNumber(value, digits);
}

function formatPower(watts) {
    return `${formatNumber(watts, 1)} W`;
}

// Never round a part of the period up to all of it, or down to none.
function formatCoverage(value) {
    if (value < 100 && value > 99.95) return "> 99.9";
    return formatSmall(value, 1);
}

function formatPercent(value) {
    return `${formatCoverage(value)} %`;
}

function formatDuration(seconds) {
    const total = Math.round(seconds);
    if (total < 60) return `${total} s`;
    const minutes = Math.floor(total / 60);
    if (minutes < 60) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

function describeEnergyPeriod(period) {
    const end = formatStoredTime(period.end_time);
    const span = period.seconds === DAY_SECONDS ? "rolling 24 hours" : formatDuration(period.seconds);
    return end ? `${span} to ${end}` : span;
}

function describeSource(label) {
    if (label === null) return "No readings";
    return ENERGY_SOURCE_NAMES[label];
}

function sourceNote(summary) {
    switch (summary.source_label) {
        case "simulated":
            return "Simulated readings, not hardware measurements.";
        case "esp32":
            return "Readings reported by an ESP32 device.";
        case "dataset":
            return "Readings replayed from a dataset.";
        case "mixed":
            return `Readings from more than one source: ${summary.sources.join(", ")}.`;
        default:
            return "No readings in this period.";
    }
}

function setKpi(id, state, value, unit, meta) {
    document.getElementById(id).dataset.state = state;
    document.getElementById(`${id}Value`).textContent = value;
    const unitElement = document.getElementById(`${id}Unit`);
    if (unitElement) {
        unitElement.textContent = unit || "";
        unitElement.hidden = !unit;
    }
    document.getElementById(`${id}Meta`).textContent = meta;
}

function resetKpis(loading) {
    Object.entries(KPI_PLACEHOLDERS).forEach(([id, placeholder]) => {
        setKpi(id, loading ? "loading" : "empty", "—", placeholder.unit,
            loading ? "Loading..." : placeholder.meta);
    });
}

function renderCurrentPowerKpi(summary) {
    const fan = summary.appliances.Fan.current_power_w;
    const led = summary.appliances.LED.current_power_w;
    if (fan !== null && led !== null) {
        setKpi("kpiCurrentPower", "ready", formatNumber(fan + led, 1), "W",
            `Fan ${formatPower(fan)} + LED ${formatPower(led)}, readings at most 60 s old.`);
        return;
    }
    // Never a total from only one appliance.
    const parts = [["Fan", fan], ["LED", led]].map(([name, watts]) =>
        watts === null ? `${name}: no reading in the last 60 s` : `${name} ${formatPower(watts)}`);
    setKpi("kpiCurrentPower", "unavailable", "—", "W",
        `Total not available. ${parts.join("; ")}.`);
}

function renderEnergyKpi(summary, unit) {
    const measured = ENERGY_APPLIANCES.filter(name => isMeasured(summary.appliances[name]));
    const period = describeEnergyPeriod(summary.period);
    if (measured.length === 0) {
        setKpi("kpiEnergy", "unavailable", "—", unit, `No Fan or LED reading in the ${period}.`);
        return;
    }
    const scope = measured.length === 2
        ? "Fan + LED"
        : `${measured[0]} only; ${ENERGY_APPLIANCES.find(name => !measured.includes(name))} not measured`;
    setKpi("kpiEnergy", measured.length === 2 ? "ready" : "partial",
        formatEnergy(summary.combined, unit), unit, `${scope}, ${period}. Measured time only.`);
}

function renderCoverageKpi(summary) {
    const lowest = summary.combined.lowest_coverage_percent;
    if (lowest === null) {
        setKpi("kpiCoverage", "unavailable", "—", "%", "Coverage not available for this period.");
        return;
    }
    const fan = summary.appliances.Fan;
    const led = summary.appliances.LED;
    const each = [["Fan", fan], ["LED", led]].map(([name, item]) =>
        `${name} ${item.coverage_percent === null ? "n/a" : formatPercent(item.coverage_percent)}`);
    const unmeasured = Math.max(fan.unmeasured_seconds, led.unmeasured_seconds);
    setKpi("kpiCoverage", lowest >= 100 ? "ready" : "partial", formatCoverage(lowest), "%",
        `Lower of ${each.join(" and ")}. Unmeasured: up to ${formatDuration(unmeasured)}.`);
}

function renderSourceKpi(summary) {
    setKpi("kpiSource", summary.source_label === null ? "unavailable" : "ready",
        describeSource(summary.source_label), "", sourceNote(summary));
}

function comparisonFact(label, value) {
    const row = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value;
    row.append(term, detail);
    return row;
}

function describeLatestReading(reading) {
    if (!reading) return "None stored";
    return `${reading.state}, ${formatPower(reading.power_w)}, ${formatAge(reading.age_seconds)} old`;
}

function buildComparison(name, appliance, unit, largestWh) {
    const container = document.createElement("div");
    container.className = "comparison-body";
    const measured = isMeasured(appliance);

    const energy = document.createElement("p");
    energy.className = "comparison-energy";
    const value = document.createElement("strong");
    value.className = "comparison-value";
    value.textContent = measured ? formatEnergy(appliance, unit) : "Not measured";
    energy.appendChild(value);
    if (measured) {
        const unitText = document.createElement("span");
        unitText.className = "unit";
        unitText.textContent = unit;
        energy.appendChild(unitText);
    }

    const track = document.createElement("div");
    track.className = `energy-bar energy-bar--${name.toLowerCase()}`;
    track.setAttribute("role", "img");
    if (measured) {
        // Same scale for both appliances: the larger energy is the full bar.
        const share = largestWh > 0 ? appliance.energy_wh / largestWh : 0;
        const fill = document.createElement("span");
        fill.className = "energy-bar-fill";
        fill.style.width = `${share > 0 ? Math.max(share * 100, 1) : 0}%`;
        track.appendChild(fill);
        track.setAttribute("aria-label", `${name}: ${value.textContent} ${unit}`);
    } else {
        track.classList.add("is-unmeasured");
        track.setAttribute("aria-label", `${name}: not measured`);
    }

    const facts = document.createElement("dl");
    facts.className = "facts facts--row comparison-facts";
    facts.append(
        comparisonFact("Current power", appliance.current_power_w === null
            ? "No reading in the last 60 s" : formatPower(appliance.current_power_w)),
        comparisonFact("Coverage", appliance.coverage_percent === null
            ? "n/a" : formatPercent(appliance.coverage_percent)),
        comparisonFact("Average while measured", appliance.average_power_w === null
            ? "n/a" : formatPower(appliance.average_power_w)),
        comparisonFact("Source", describeSource(appliance.source_label)),
        comparisonFact("Latest reading", describeLatestReading(appliance.latest_reading)),
        comparisonFact("Readings in period", formatNumber(appliance.readings_in_period, 0))
    );

    container.append(energy, track, facts);
    return container;
}

function renderComparison(summary) {
    const unit = summary ? energyUnit(summary) : null;
    const largestWh = summary
        ? Math.max(...ENERGY_APPLIANCES
            .filter(name => isMeasured(summary.appliances[name]))
            .map(name => summary.appliances[name].energy_wh), 0)
        : 0;
    [["Fan", "comparisonFan"], ["LED", "comparisonLed"]].forEach(([name, prefix]) => {
        const placeholder = document.getElementById(`${prefix}Body`);
        const data = document.getElementById(`${prefix}Data`);
        if (!summary) {
            data.replaceChildren();
            data.hidden = true;
            placeholder.hidden = false;
            return;
        }
        data.replaceChildren(buildComparison(name, summary.appliances[name], unit, largestWh));
        data.hidden = false;
        placeholder.hidden = true;
    });
}

function renderEnergySummary() {
    const shown = energyAnalytics.summary;
    const current = shown && shown.deviceId === energyAnalytics.selectedDeviceId ? shown : null;
    const outdated = document.getElementById("analyticsOutdated");
    const sections = [document.getElementById("analyticsKpis"), document.getElementById("analyticsComparison")];

    if (!current) {
        const loading = Boolean(energyAnalytics.request) && energyAnalytics.request.kind === "energy";
        resetKpis(loading);
        renderComparison(null);
        outdated.hidden = true;
        sections.forEach(section => delete section.dataset.outdated);
        return;
    }

    const summary = current.body;
    const unit = energyUnit(summary);
    renderCurrentPowerKpi(summary);
    renderEnergyKpi(summary, unit);
    renderCoverageKpi(summary);
    renderSourceKpi(summary);
    renderComparison(summary);

    outdated.hidden = !current.outdated;
    outdated.textContent = current.outdated
        ? `Out of date: the figures below were received at ${formatClock(current.receivedAt)} and could not be refreshed.`
        : "";
    sections.forEach(section => {
        if (current.outdated) section.dataset.outdated = "true";
        else delete section.dataset.outdated;
    });
}

function rememberKpiPlaceholders() {
    ["kpiCurrentPower", "kpiEnergy", "kpiCoverage", "kpiSource"].forEach(id => {
        const unit = document.getElementById(`${id}Unit`);
        KPI_PLACEHOLDERS[id] = {
            unit: unit ? unit.textContent : "",
            meta: document.getElementById(`${id}Meta`).textContent
        };
    });
}

// ---------- Hourly energy chart (history) ----------
//
// GET /api/v1/energy/history?device_id=...&bucket=1h
// (energy_monitoring_service.energy_history):
// * items: every UTC hour (bucket_start to bucket_end) that overlaps the
//   period, newest first. period_start/period_end is the part of the hour
//   inside the period; is_partial says the two differ, which happens to
//   the first and last hour of a rolling period.
// * appliances.{Fan,LED}: the summary's energy fields for that part of the
//   hour. measured_seconds 0 means no reading was held in it: its 0 Wh is
//   "not measured", never zero use. energy_wh_by_source is keyed by the
//   source of the readings that were held.
// * combined: Fan + LED energy of the hour.
// * timezone: "UTC" for hourly buckets. Labels use the browser's time zone,
//   like every other time in the dashboard, and the caption names it.

const TREND_SVG_ID = "analyticsTrendSvg";
const TREND_PLACEHOLDER = {};

function trendCoverage(energy) {
    if (energy.measured_seconds <= 0) return "none";
    // Less than half a second unmeasured counts as fully measured.
    return energy.unmeasured_seconds < 0.5 ? "full" : "partial";
}

function trendBuckets(body) {
    return body.items.slice().reverse().map(item => ({
        item,
        start: Date.parse(item.bucket_start),
        end: Date.parse(item.bucket_end),
        low: Date.parse(item.period_start),
        high: Date.parse(item.period_end),
        Fan: item.appliances.Fan,
        LED: item.appliances.LED
    }));
}

function bucketMeasured(bucket) {
    return ENERGY_APPLIANCES.some(name => isMeasured(bucket[name]));
}

// One scale for every hour and both appliances. Positive values smaller
// than the step still get their own tick labels' precision.
function trendScale(maxWh) {
    const unit = maxWh >= 1000 ? "kWh" : "Wh";
    const max = unit === "kWh" ? maxWh / 1000 : maxWh;
    if (max <= 0) return { unit, top: 1, step: 0.5, digits: 1 };
    const power = 10 ** Math.floor(Math.log10(max / 4));
    const multiple = [1, 2, 2.5, 5, 10].find(m => max / (m * power) <= 4);
    const step = multiple * power;
    const top = Math.ceil(max / step - 1e-9) * step;
    let digits = 0;
    while (digits < 8 && Math.abs(Math.round(step * 10 ** digits) - step * 10 ** digits) > 1e-6) digits += 1;
    return { unit, top, step, digits };
}

function localTime(ms) {
    return new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

function localDay(ms) {
    return new Date(ms).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function utcTime(ms) {
    return new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });
}

function utcOffset(ms) {
    const minutes = -new Date(ms).getTimezoneOffset();
    const sign = minutes < 0 ? "-" : "+";
    const size = Math.abs(minutes);
    return `UTC${sign}${String(Math.floor(size / 60)).padStart(2, "0")}:${String(size % 60).padStart(2, "0")}`;
}

function describeTimeZone(startMs, endMs) {
    let zone = "";
    try {
        zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    } catch (error) {
        zone = "";
    }
    const first = utcOffset(startMs);
    const last = utcOffset(endMs);
    const offset = first === last ? first : `${first}, changing to ${last} during the period`;
    return zone ? `${zone} (${offset})` : offset;
}

function describeTrendSources(buckets) {
    const sources = new Set();
    buckets.forEach(bucket => ENERGY_APPLIANCES.forEach(name =>
        Object.keys(bucket[name].energy_wh_by_source).forEach(source => sources.add(source))));
    const list = [...sources].sort();
    if (list.length === 0) return "";
    if (list.length > 1) return `Readings from more than one source: ${list.join(", ")}.`;
    switch (list[0]) {
        case "simulated": return "Simulated telemetry: these bars are not hardware measurements.";
        case "esp32": return "From readings reported by an ESP32 device.";
        default: return "From readings replayed from a dataset.";
    }
}

function describeBucketTime(bucket) {
    const day = localDay(bucket.start);
    return `${day}, ${localTime(bucket.start)}–${localTime(bucket.end)}`
        + ` (${utcTime(bucket.start)}–${utcTime(bucket.end)} UTC)`;
}

function describeBucketEnergy(energy, unit) {
    if (!isMeasured(energy)) return "Not measured";
    const coverage = energy.coverage_percent === null ? "n/a" : formatPercent(energy.coverage_percent);
    return `${formatEnergy(energy, unit)} ${unit}, ${coverage} measured`;
}

function describeBucketTotal(bucket, unit) {
    const measured = ENERGY_APPLIANCES.filter(name => isMeasured(bucket[name]));
    if (measured.length === 0) return "Not measured";
    const total = `${formatEnergy(bucket.item.combined, unit)} ${unit}`;
    if (measured.length === 2) return total;
    const missing = ENERGY_APPLIANCES.find(name => !measured.includes(name));
    return `${total} (${measured[0]} only; ${missing} not measured)`;
}

function bucketAriaLabel(bucket, unit) {
    const parts = [`${localTime(bucket.start)} to ${localTime(bucket.end)}`];
    if (!bucketMeasured(bucket)) {
        parts.push("not measured");
    } else {
        parts.push(`Fan ${describeBucketEnergy(bucket.Fan, unit)}`,
            `LED ${describeBucketEnergy(bucket.LED, unit)}`,
            `total ${describeBucketTotal(bucket, unit)}`);
    }
    if (bucket.item.is_partial) parts.push("part of the hour only");
    return parts.join(", ");
}

function renderTrendDetail(bucket, unit) {
    const detail = document.getElementById("analyticsTrendDetail");
    const time = document.createElement("p");
    time.className = "trend-detail-time";
    time.textContent = describeBucketTime(bucket);
    const children = [time];

    if (bucket.item.is_partial) {
        const note = document.createElement("p");
        note.className = "trend-detail-note";
        note.textContent = `Part of the hour only: ${localTime(bucket.low)}–${localTime(bucket.high)}`
            + " is inside the 24-hour period.";
        children.push(note);
    }

    const sources = new Set();
    ENERGY_APPLIANCES.forEach(name => Object.keys(bucket[name].energy_wh_by_source).forEach(s => sources.add(s)));
    const facts = document.createElement("dl");
    facts.className = "facts facts--row trend-detail-facts";
    facts.append(
        comparisonFact("Fan", describeBucketEnergy(bucket.Fan, unit)),
        comparisonFact("LED", describeBucketEnergy(bucket.LED, unit)),
        comparisonFact("Total", describeBucketTotal(bucket, unit)),
        comparisonFact("Source", sources.size === 0
            ? "No readings"
            : [...sources].sort().map(source => ENERGY_SOURCE_NAMES[source]).join(", "))
    );
    children.push(facts);
    detail.replaceChildren(...children);
    detail.hidden = false;
}

function setTrendActive(index, focus) {
    const svg = document.getElementById(TREND_SVG_ID);
    const shown = energyAnalytics.history;
    if (!svg || !shown) return;
    const groups = svg.querySelectorAll(".trend-bucket");
    if (groups.length === 0) return;
    const active = clamp(index, 0, groups.length - 1);
    shown.activeIndex = active;
    groups.forEach((group, position) => {
        group.classList.toggle("is-active", position === active);
        group.setAttribute("tabindex", position === active ? "0" : "-1");
    });
    const buckets = trendBuckets(shown.body);
    renderTrendDetail(buckets[active], shown.unit);
    if (focus) groups[active].focus();
}

function onTrendKey(event) {
    const shown = energyAnalytics.history;
    if (!shown || typeof shown.activeIndex !== "number") return;
    const last = shown.body.items.length - 1;
    const moves = {
        ArrowLeft: shown.activeIndex - 1,
        ArrowRight: shown.activeIndex + 1,
        Home: 0,
        End: last
    };
    if (!(event.key in moves)) return;
    event.preventDefault();
    setTrendActive(moves[event.key], true);
}

// Labels every k hours so they never overlap; a label at local midnight
// shows the date instead.
function trendLabels(buckets, periodStart, hourWidth) {
    const every = [1, 2, 3, 4, 6, 12].find(k => hourWidth * k >= 46) || 24;
    const inside = buckets.filter(bucket => bucket.start >= periodStart);
    const local = inside.filter(bucket => {
        const date = new Date(bucket.start);
        return date.getMinutes() === 0 && date.getHours() % every === 0;
    });
    const chosen = local.length > 0 ? local : inside.filter(bucket => (bucket.start / HOUR_MS) % every === 0);
    const labels = chosen.map(bucket => {
        const date = new Date(bucket.start);
        const midnight = date.getHours() === 0 && date.getMinutes() === 0;
        return { at: bucket.start, text: midnight ? localDay(bucket.start) : localTime(bucket.start) };
    });
    // A clock change can repeat a local time: name the offset then.
    const texts = labels.map(label => label.text);
    if (new Set(texts).size !== texts.length) {
        labels.forEach(label => { label.text = `${label.text} ${utcOffset(label.at)}`; });
    }
    return labels;
}

function drawTrendChart(canvas, shown) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return false; // hidden view: drawn when shown

    const body = shown.body;
    const buckets = trendBuckets(body);
    const periodStart = Date.parse(body.period.start_time);
    const periodEnd = Date.parse(body.period.end_time);
    const maxWh = Math.max(0, ...buckets.map(bucket => ENERGY_APPLIANCES
        .filter(name => isMeasured(bucket[name]))
        .reduce((sum, name) => sum + bucket[name].energy_wh, 0)));
    const scale = trendScale(maxWh);
    shown.unit = scale.unit;
    const toUnit = wh => (scale.unit === "kWh" ? wh / 1000 : wh);

    const pad = { left: 48, right: 10, top: 26, bottom: 58 };
    const innerWidth = Math.max(width - pad.left - pad.right, 10);
    const innerHeight = Math.max(height - pad.top - pad.bottom, 10);
    const base = pad.top + innerHeight;
    const x = ms => pad.left + ((ms - periodStart) / (periodEnd - periodStart)) * innerWidth;
    const y = value => base - (value / scale.top) * innerHeight;
    const heightOf = wh => {
        if (wh <= 0) return 0;
        return Math.max((toUnit(wh) / scale.top) * innerHeight, 2); // tiny values stay visible
    };

    const titleText = `Hourly Fan and LED energy, rolling 24 hours to ${formatStoredTime(body.period.end_time)}`;
    const unmeasured = buckets.filter(bucket => !bucketMeasured(bucket)).length;
    const partly = buckets.filter(bucket => bucketMeasured(bucket)
        && ENERGY_APPLIANCES.some(name => trendCoverage(bucket[name]) !== "full")).length;
    const largest = buckets.reduce((best, bucket) =>
        (bucket.item.combined.energy_wh > best.item.combined.energy_wh ? bucket : best), buckets[0]);
    const descText = `${buckets.length} hourly bars, energy in ${scale.unit}, Fan stacked below LED. `
        + `${unmeasured} ${unmeasured === 1 ? "hour has" : "hours have"} no readings and `
        + `${partly} ${partly === 1 ? "is" : "are"} only partly measured. `
        + `Largest hour: ${localTime(largest.start)}, ${formatEnergy(largest.item.combined, scale.unit)} ${scale.unit}. `
        + "Use the arrow keys to move between hours.";

    const svg = svgElement("svg", {
        id: TREND_SVG_ID,
        width,
        height,
        viewBox: `0 0 ${width} ${height}`,
        role: "group",
        "aria-labelledby": "analyticsTrendSvgTitle",
        "aria-describedby": "analyticsTrendSvgDesc"
    });
    svg.append(
        svgElement("title", { id: "analyticsTrendSvgTitle" }, titleText),
        svgElement("desc", { id: "analyticsTrendSvgDesc" }, descText)
    );

    const defs = svgElement("defs", {});
    const pattern = svgElement("pattern", {
        id: "analyticsTrendHatch", width: 6, height: 6,
        patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)"
    });
    pattern.appendChild(svgElement("line", { class: "trend-hatch-line", x1: 0, y1: 0, x2: 0, y2: 6 }));
    defs.appendChild(pattern);
    svg.appendChild(defs);

    // Grid and energy axis
    for (let i = 0; i * scale.step <= scale.top + scale.step / 2; i += 1) {
        const tick = i * scale.step;
        const ty = y(tick);
        svg.appendChild(svgElement("line", { class: "chart-grid", x1: pad.left, x2: pad.left + innerWidth, y1: ty, y2: ty }));
        svg.appendChild(svgElement("text", { x: pad.left - 8, y: ty + 4, "text-anchor": "end" },
            formatNumber(tick, scale.digits)));
    }
    svg.appendChild(svgElement("text", { class: "trend-axis-unit", x: pad.left - 8, y: 10, "text-anchor": "end" }, scale.unit));

    // Coverage rows under the bars
    const rows = { Fan: base + 14, LED: base + 28 };
    Object.entries(rows).forEach(([name, rowY]) => {
        svg.appendChild(svgElement("text", { class: "trend-row-label", x: pad.left - 8, y: rowY + 6.5, "text-anchor": "end" }, name));
    });

    const bars = svgElement("g", { class: "trend-bars" });
    buckets.forEach((bucket, index) => {
        const x0 = x(bucket.low);
        const x1 = x(bucket.high);
        const gap = Math.min(1.5, (x1 - x0) * 0.15);
        const bx = x0 + gap;
        const bw = Math.max(x1 - x0 - 2 * gap, 1);
        const group = svgElement("g", {
            class: "trend-bucket",
            tabindex: "-1",
            role: "img",
            "aria-label": bucketAriaLabel(bucket, scale.unit),
            "data-index": index,
            "data-state": bucketMeasured(bucket) ? "measured" : "none"
        });
        group.appendChild(svgElement("rect", {
            class: "trend-hit", x: x0, y: pad.top, width: Math.max(x1 - x0, 1), height: innerHeight + 35
        }));

        if (!bucketMeasured(bucket)) {
            group.appendChild(svgElement("rect", { class: "trend-none", x: bx, y: pad.top, width: bw, height: innerHeight }));
        } else {
            let top = base;
            ENERGY_APPLIANCES.forEach(name => {
                const energy = bucket[name];
                if (!isMeasured(energy)) return;
                const segment = Math.min(heightOf(energy.energy_wh), top - pad.top);
                if (segment <= 0) return;
                top -= segment;
                group.appendChild(svgElement("rect", {
                    class: `trend-bar trend-bar--${name.toLowerCase()}`, x: bx, y: top, width: bw, height: segment
                }));
            });
            if (top === base) {
                // Measured, and no energy: a marker on the axis, not a gap.
                group.appendChild(svgElement("rect", { class: "trend-zero", x: bx, y: base - 1.5, width: bw, height: 1.5 }));
            }
        }

        ENERGY_APPLIANCES.forEach(name => {
            group.appendChild(svgElement("rect", {
                class: `trend-cell trend-cell--${trendCoverage(bucket[name])}`,
                "data-appliance": name, x: bx, y: rows[name], width: bw, height: 7, rx: 1
            }));
        });
        group.addEventListener("mouseenter", () => setTrendActive(index, false));
        group.addEventListener("focus", () => setTrendActive(index, false));
        bars.appendChild(group);
    });
    svg.appendChild(bars);
    svg.appendChild(svgElement("line", { class: "trend-axis", x1: pad.left, x2: pad.left + innerWidth, y1: base, y2: base }));

    // Time labels
    trendLabels(buckets, periodStart, innerWidth / 24).forEach(label => {
        const lx = x(label.at);
        const anchor = lx < pad.left + 18 ? "start" : (lx > pad.left + innerWidth - 18 ? "end" : "middle");
        svg.appendChild(svgElement("line", { class: "trend-tick", x1: lx, x2: lx, y1: base, y2: base + 4 }));
        svg.appendChild(svgElement("text", { class: "trend-time", x: lx, y: base + 52, "text-anchor": anchor }, label.text));
    });

    svg.addEventListener("keydown", onTrendKey);
    const old = document.getElementById(TREND_SVG_ID);
    if (old) old.remove();
    canvas.appendChild(svg);
    return true;
}

function setTrendEmpty(state, title, text) {
    const section = document.getElementById("analyticsTrend");
    section.dataset.state = state;
    const old = document.getElementById(TREND_SVG_ID);
    if (old) old.remove();
    document.getElementById("analyticsTrendEmpty").hidden = false;
    document.getElementById("analyticsTrendEmptyTitle").textContent = title;
    document.getElementById("analyticsTrendEmptyText").textContent = text;
    document.getElementById("analyticsTrendLegend").hidden = true;
    document.getElementById("analyticsTrendCaption").hidden = true;
    const detail = document.getElementById("analyticsTrendDetail");
    detail.replaceChildren();
    detail.hidden = true;
}

function renderEnergyHistory() {
    const selected = energyAnalytics.selectedDeviceId;
    const shown = energyAnalytics.history;
    const current = shown && shown.deviceId === selected ? shown : null;
    const failure = energyAnalytics.historyError;
    const section = document.getElementById("analyticsTrend");
    const outdated = document.getElementById("analyticsTrendOutdated");
    outdated.hidden = !(current && current.outdated);
    outdated.textContent = current && current.outdated
        ? `Out of date: this chart was received at ${formatClock(current.receivedAt)} and could not be refreshed.`
        : "";
    if (current && current.outdated) section.dataset.outdated = "true";
    else delete section.dataset.outdated;

    if (!current) {
        if (energyAnalytics.request && energyAnalytics.request.kind === "energy") {
            setTrendEmpty("loading", "Loading hourly energy...", `Requesting the last 24 hours for ${selected}.`);
        } else if (failure && failure.deviceId === selected) {
            setTrendEmpty("error", "Hourly energy not available", failure.message);
        } else {
            setTrendEmpty("idle", TREND_PLACEHOLDER.title, TREND_PLACEHOLDER.text);
        }
        return;
    }

    const buckets = trendBuckets(current.body);
    if (buckets.length === 0) {
        setTrendEmpty("empty", "No hourly data", "The backend returned no hourly buckets for this period.");
        return;
    }
    if (!buckets.some(bucketMeasured)) {
        setTrendEmpty("empty", "No Fan or LED readings in the last 24 hours",
            "Nothing is drawn: an hour without readings is not measured, which is not the same as zero use.");
        return;
    }

    const canvas = document.getElementById("analyticsTrendChart");
    document.getElementById("analyticsTrendEmpty").hidden = true;
    if (!drawTrendChart(canvas, current)) return;
    section.dataset.state = "ready";
    document.getElementById("analyticsTrendLegend").hidden = false;

    const caption = document.getElementById("analyticsTrendCaption");
    const lines = [
        `Times in your browser's time zone, ${describeTimeZone(buckets[0].low, buckets[buckets.length - 1].high)}. `
            + "The backend groups readings into UTC hours; the first and last hours are cut to the 24-hour period, "
            + "and time without readings is left unmeasured, not filled in.",
        describeTrendSources(buckets),
        `Chart received at ${formatClock(current.receivedAt)}.`
    ].filter(Boolean);
    caption.replaceChildren(...lines.map(text => {
        const line = document.createElement("span");
        line.textContent = text;
        return line;
    }));
    caption.hidden = false;

    const start = typeof current.activeIndex === "number" ? current.activeIndex : buckets.length - 1;
    setTrendActive(start, false);
}

function renderEnergyData() {
    renderEnergySummary();
    renderEnergyHistory();
    renderRecommendations();
    renderSavings();
}

function rememberTrendPlaceholder() {
    TREND_PLACEHOLDER.title = document.getElementById("analyticsTrendEmptyTitle").textContent;
    TREND_PLACEHOLDER.text = document.getElementById("analyticsTrendEmptyText").textContent;
}

// ---------- Recommendations and simulated savings ----------
//
// Both panels show the backend's answers as they are; nothing here decides
// whether something is recommended or can be simulated.
// * Recommendations (backend/services/recommendation_rules.py): the Fan and
//   the LED are each either recommended for switching off or suppressed,
//   with the backend's reasons and evidence. Suggestions only: nothing is
//   switched.
// * Savings simulation (backend/services/savings_simulation.py): a
//   hypothetical scenario of the chosen length, never a measurement. Its
//   savings_type, automatic_control and stored values are shown with it.
//   When nothing is switched off in the scenario, the panel says why and
//   shows no saving (never a 0 that could read as a result).

const PANEL_PLACEHOLDERS = {};
const TELEMETRY_TEXT = {
    fresh: ["Telemetry is recent", "The rules were evaluated on recent readings."],
    stale: ["Telemetry is out of date",
        "The newest reading is too old to act on, so nothing is recommended until new readings arrive."],
    no_readings: ["No telemetry", "No readings are stored for this device, so nothing can be recommended."],
    inconsistent: ["Telemetry cannot be trusted",
        "The stored readings are inconsistent (their order or times do not agree), so nothing is recommended."],
    too_many_readings: ["Too many readings",
        "The last few minutes contain too many readings to evaluate safely, so nothing is recommended."]
};
const SAVINGS_STATUS_TEXT = {
    simulated: "Simulated potential saving",
    baseline_only_no_valid_recommendation: "No switch-off simulated",
    not_applicable_appliance_off: "Nothing to switch off",
    not_simulated: "Not simulated"
};
const SAVINGS_BADGES = {
    simulated: ["simulated", "Switched off in the scenario"],
    baseline_only_no_valid_recommendation: ["kept", "Left ON: no valid recommendation"],
    not_applicable_appliance_off: ["off", "Already OFF"]
};

function makeElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
}

function factList(rows, className = "") {
    const list = makeElement("dl", `facts facts--row panel-facts ${className}`.trim());
    rows.forEach(([label, value]) => list.appendChild(comparisonFact(label, value)));
    return list;
}

function panelMessage(icon, title, text) {
    const box = makeElement("div", "empty-state");
    box.append(iconNode(icon), makeElement("p", "empty-title", title), makeElement("p", "empty-text", text));
    return box;
}

function formatProbability(value) {
    return formatNumber(value, 2);
}

function formatEnergyAmount(amount) {
    return `${formatSmall(amount.energy_wh, 1)} Wh (${formatSmall(amount.energy_kwh, 3)} kWh)`;
}

function describeMinutes(minutes) {
    return formatDuration(minutes * 60);
}

function describeDurationChoice(minutes) {
    const label = minutes < 60
        ? `${minutes} minutes`
        : `${minutes / 60} hour${minutes === 60 ? "" : "s"}`;
    return minutes === SAVINGS_DEFAULT_MINUTES ? `${label} (default)` : label;
}

function isSavingsDuration(value) {
    return Number.isInteger(value) && SAVINGS_DURATIONS.includes(value);
}

// Evidence time to the second: rounding 596 s down to "9 min" would
// understate it.
function formatEvidenceTime(seconds) {
    const total = Math.round(seconds);
    const minutes = Math.floor(total / 60);
    const rest = total % 60;
    if (minutes === 0) return `${rest} s`;
    return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}

function describeConfidence(evidence) {
    const required = formatProbability(evidence.required_unoccupied_probability);
    return evidence.lowest_unoccupied_probability === null
        ? `No prediction (needs ${required})`
        : `${formatProbability(evidence.lowest_unoccupied_probability)} lowest (needs ${required})`;
}

function panelItem(listClass, name, kind, badge, ruleId) {
    const item = makeElement("li", `${listClass}-item ${listClass}-item--${kind}`);
    const head = makeElement("div", "panel-item-head");
    head.append(makeElement("h4", "panel-item-name", name), makeElement("span", `panel-badge panel-badge--${kind}`, badge));
    if (ruleId) head.appendChild(makeElement("code", "panel-rule", ruleId));
    item.appendChild(head);
    return item;
}

// A list of reasons: the backend's message, then its code.
function reasonList(reasons) {
    const list = makeElement("ul", "panel-reasons");
    reasons.forEach(({ code, message }) => {
        const item = makeElement("li", null, message || "");
        if (message) item.append(" ");
        item.appendChild(makeElement("code", null, code));
        list.appendChild(item);
    });
    return list;
}

function buildTelemetryStatus(body) {
    const [title, text] = TELEMETRY_TEXT[body.telemetry_status];
    const box = makeElement("div", "panel-status");
    box.dataset.status = body.telemetry_status;
    const details = [`Evaluated at ${formatClock(new Date(body.evaluated_at))}.`];
    const latest = body.latest_reading;
    if (latest) {
        let reading = `Newest reading ${formatAge(latest.age_seconds)} old`;
        if (latest.occupancy_status) {
            reading += `, predicted ${latest.occupancy_status}`;
            if (latest.occupied_probability !== null) {
                reading += ` (P(occupied) ${formatProbability(latest.occupied_probability)})`;
            }
        }
        details.push(`${reading}.`);
    }
    box.append(makeElement("p", "panel-status-title", title),
        makeElement("p", "panel-status-text", `${text} ${details.join(" ")}`));
    return box;
}

function buildRecommendationItem(item) {
    const entry = panelItem("advice", item.appliance_name, "suggested", "Switch-off suggested", item.rule_id);
    entry.append(
        makeElement("p", "panel-text", item.reason),
        factList([
            ["Current power", formatPower(item.current_power_w)],
            ["Unoccupied for", `${formatEvidenceTime(item.unoccupied_duration_seconds)} of the last ${formatEvidenceTime(item.window_seconds)}`],
            ["Occupancy confidence", describeConfidence(item)],
            ["Evidence coverage", formatPercent(item.occupancy_coverage_percent)],
            ["Supporting readings", formatNumber(item.supporting_readings, 0)],
            ["Estimated potential saving", `${formatSmall(item.potential_saving_wh_per_hour, 1)} Wh per hour`]
        ]),
        makeElement("p", "panel-note",
            "The saving rate is an estimate from the current power, not a measurement. Switching off is left to a person.")
    );
    if (item.limitations.length > 0) {
        const limits = makeElement("ul", "panel-limits");
        item.limitations.forEach(text => limits.appendChild(makeElement("li", null, text)));
        entry.append(makeElement("p", "panel-label", "Limitations"), limits);
    }
    return entry;
}

function buildSuppressionItem(item) {
    const entry = panelItem("advice", item.appliance_name, "suppressed", "No recommendation", item.rule_id);
    const count = item.reasons.length;
    entry.append(makeElement("p", "panel-label", count === 1 ? "Reason" : `Reasons (${count})`),
        reasonList(item.reasons));
    const evidence = item.evidence;
    if (evidence) {
        entry.appendChild(factList([
            ["Predictions cover", `${formatEvidenceTime(evidence.unoccupied_duration_seconds)} of the last ${formatEvidenceTime(evidence.window_seconds)}`],
            ["Occupancy confidence", describeConfidence(evidence)],
            ["Evidence coverage", formatPercent(evidence.occupancy_coverage_percent)],
            ["Supporting readings", formatNumber(evidence.supporting_readings, 0)]
        ]));
    } else {
        entry.appendChild(makeElement("p", "panel-note", "No occupancy evidence was evaluated."));
    }
    return entry;
}

function buildRecommendations(body) {
    const list = makeElement("ul", "advice-list");
    ENERGY_APPLIANCES.forEach(name => {
        const recommended = body.recommendations.find(item => item.appliance_name === name);
        list.appendChild(recommended
            ? buildRecommendationItem(recommended)
            : buildSuppressionItem(body.suppressed.find(item => item.appliance_name === name)));
    });
    return [buildTelemetryStatus(body), list];
}

// Messages for suppression codes, from the recommendations shown above
// (the same backend texts); a code without one is shown on its own.
function reasonsForCodes(codes) {
    const shown = energyAnalytics.recommendations;
    const messages = new Map();
    if (shown && shown.deviceId === energyAnalytics.selectedDeviceId) {
        shown.body.suppressed.forEach(item => item.reasons.forEach(reason => messages.set(reason.code, reason.message)));
    }
    return codes.map(code => ({ code, message: messages.get(code) || null }));
}

function buildUnavailable(reason) {
    if (isText(reason)) return [makeElement("p", "panel-text", reason)];
    return [makeElement("p", "panel-label", "Why there is no valid recommendation"), reasonList(reasonsForCodes(reason))];
}

function buildSavingsStatus(body) {
    const box = makeElement("div", "panel-status");
    box.dataset.status = body.status;
    let text;
    switch (body.status) {
        case "simulated":
            text = `Hypothetical scenario: ${body.totals.appliances_switched_off_hypothetically.join(" and ")} switched off at the start of ${describeMinutes(body.duration_minutes)}. Nothing was switched and nothing was measured.`;
            break;
        case "baseline_only_no_valid_recommendation":
            text = "No appliance has a valid switch-off recommendation, so the scenario leaves every appliance ON. There is no potential saving to show.";
            break;
        case "not_applicable_appliance_off":
            text = "The appliances are already OFF, so there is nothing to switch off and no saving to show.";
            break;
        default:
            text = "No appliance could be simulated, so there is no scenario and no saving to show. The reasons are below.";
    }
    const title = makeElement("p", "panel-status-title", SAVINGS_STATUS_TEXT[body.status]);
    title.append(" ", makeElement("code", "panel-rule", body.status));
    box.append(title, makeElement("p", "panel-status-text", text));
    return box;
}

function buildSavingsTotals(body) {
    const totals = body.totals;
    const box = makeElement("div", "sim-totals");
    const saving = makeElement("p", "sim-saving");
    saving.append(makeElement("span", "sim-saving-label", "Potential saving (simulated)"),
        makeElement("strong", "sim-saving-value", formatEnergyAmount(totals.potential_savings)));
    box.append(saving, factList([
        ["Baseline, left ON", formatEnergyAmount(totals.baseline)],
        ["Scenario with switch-off", formatEnergyAmount(totals.optimized)],
        ["Reduction", totals.percentage_reduction === null ? "n/a (no baseline energy)" : formatPercent(totals.percentage_reduction)],
        ["Length", describeMinutes(body.duration_minutes)]
    ]));
    const kept = body.appliances.filter(item => item.status === "baseline_only_no_valid_recommendation")
        .map(item => item.appliance_name);
    if (kept.length > 0) {
        box.appendChild(makeElement("p", "panel-note",
            `The totals include the ${kept.join(" and ")}, left ON in both scenarios (no valid recommendation).`));
    }
    return box;
}

function buildSavingsAppliance(item) {
    const [kind, badge] = SAVINGS_BADGES[item.status];
    const entry = panelItem("sim", item.appliance_name, kind, badge, item.rule_id);
    if (item.status === "simulated") {
        entry.appendChild(factList([
            ["Assumed power", formatPower(item.assumed_power_w)],
            ["Baseline, left ON", formatEnergyAmount(item.baseline)],
            ["Scenario with switch-off", formatEnergyAmount(item.optimized)],
            ["Potential saving", formatEnergyAmount(item.potential_savings)],
            ["Reduction", item.percentage_reduction === null ? "n/a" : formatPercent(item.percentage_reduction)]
        ]));
        return entry;
    }
    if (item.status === "baseline_only_no_valid_recommendation") {
        entry.appendChild(factList([
            ["Assumed power", formatPower(item.assumed_power_w)],
            ["Baseline, left ON", formatEnergyAmount(item.baseline)]
        ]));
    }
    entry.append(...buildUnavailable(item.unavailable_reason));
    return entry;
}

function buildNotSimulated(item) {
    const entry = panelItem("sim", item.appliance_name, "none", "Not simulated", null);
    entry.appendChild(makeElement("p", "panel-text", item.reason));
    if (item.recommendation_reasons.length > 0) {
        entry.append(makeElement("p", "panel-label", "Recommendation reasons"),
            reasonList(reasonsForCodes(item.recommendation_reasons)));
    }
    return entry;
}

// The response's own labels, shown as they are and in words.
function buildSavingsFlags(body) {
    const list = makeElement("dl", "sim-flags");
    [
        ["Savings type", "Simulated potential, not measured", `savings_type: ${body.savings_type}`],
        ["Automatic control", "None: no appliance is switched", `automatic_control: ${body.automatic_control}`],
        ["Stored", "No: not saved or added to energy history", `stored: ${body.stored}`]
    ].forEach(([label, words, raw]) => {
        const row = makeElement("div");
        const value = makeElement("dd", null, words);
        value.append(" ", makeElement("code", null, raw));
        row.append(makeElement("dt", null, label), value);
        list.appendChild(row);
    });
    return list;
}

function buildSavingsMeta(body) {
    const parts = [];
    if (body.status === "simulated") {
        parts.push(`Scenario: ${formatStoredTime(body.start)} to ${formatStoredTime(body.end)} (${describeMinutes(body.duration_minutes)}), from the newest reading that supports the recommendation.`);
    } else if (body.start === null) {
        parts.push("No scenario was run, so it has no start or end time.");
    } else {
        parts.push(`Scenario length: ${describeMinutes(body.duration_minutes)}.`);
    }
    parts.push(`The simulation evaluated the recommendations again at ${formatClock(new Date(body.recommendations_evaluated_at))}, so it can differ from the panel beside it if new readings arrived in between.`);
    return makeElement("p", "panel-note", parts.join(" "));
}

function buildAssumptions(body) {
    const details = makeElement("details", "sim-assumptions");
    const list = makeElement("ul", "panel-limits");
    body.assumptions.forEach(text => list.appendChild(makeElement("li", null, text)));
    details.append(makeElement("summary", null, `Simulation assumptions (${body.assumptions.length})`), list);
    return details;
}

function buildSavings(body) {
    const parts = [buildSavingsStatus(body)];
    if (body.status === "simulated") parts.push(buildSavingsTotals(body));
    const list = makeElement("ul", "sim-list");
    ENERGY_APPLIANCES.forEach(name => {
        const item = body.appliances.find(entry => entry.appliance_name === name);
        list.appendChild(item
            ? buildSavingsAppliance(item)
            : buildNotSimulated(body.not_simulated.find(entry => entry.appliance_name === name)));
    });
    parts.push(list, buildSavingsFlags(body), buildSavingsMeta(body), buildAssumptions(body));
    return parts;
}

function showPanel(ids, state, content, outdatedText) {
    const [sectionId, listId, outdatedId] = ids;
    const section = document.getElementById(sectionId);
    const outdated = document.getElementById(outdatedId);
    section.dataset.state = state;
    if (state === "loading") section.setAttribute("aria-busy", "true");
    else section.removeAttribute("aria-busy");
    document.getElementById(listId).replaceChildren(...(content || PANEL_PLACEHOLDERS[listId]));
    outdated.hidden = !outdatedText;
    outdated.textContent = outdatedText || "";
    if (outdatedText) section.dataset.outdated = "true";
    else delete section.dataset.outdated;
}

function renderRecommendations() {
    const ids = ["analyticsRecommendations", "analyticsRecommendationList", "analyticsRecommendationsOutdated"];
    const selected = energyAnalytics.selectedDeviceId;
    const shown = energyAnalytics.recommendations;
    const error = energyAnalytics.recommendationsError;
    if (shown && shown.deviceId === selected) {
        showPanel(ids, "ready", buildRecommendations(shown.body), shown.outdated
            ? `Out of date: these recommendations were received at ${formatClock(shown.receivedAt)} and could not be refreshed. They may no longer apply.`
            : null);
    } else if (energyAnalytics.request) {
        showPanel(ids, "loading", [panelMessage("i-person", "Loading recommendations...",
            "The backend is evaluating its switch-off rules for the selected device.")]);
    } else if (error && error.deviceId === selected) {
        showPanel(ids, "error", [panelMessage("i-error", "Recommendations could not be loaded", error.message)]);
    } else {
        showPanel(ids, "idle", null);
    }
}

// Only a result for the selected device and the chosen length is shown.
function renderSavings() {
    const ids = ["analyticsSavings", "analyticsSavingsResult", "analyticsSavingsOutdated"];
    const selected = energyAnalytics.selectedDeviceId;
    const minutes = energyAnalytics.savingsMinutes;
    const select = document.getElementById("analyticsSavingsDuration");
    if (select.value !== String(minutes)) select.value = String(minutes);
    const shown = energyAnalytics.savings;
    const error = energyAnalytics.savingsError;
    if (shown && shown.deviceId === selected && shown.minutes === minutes) {
        showPanel(ids, "ready", buildSavings(shown.body), shown.outdated
            ? `Out of date: this simulation was received at ${formatClock(shown.receivedAt)} and could not be refreshed.`
            : null);
    } else if (energyAnalytics.request || energyAnalytics.savingsRequest) {
        showPanel(ids, "loading", [panelMessage("i-leaf", "Running the simulation...",
            `The backend is simulating ${describeMinutes(minutes)} for the selected device.`)]);
    } else if (error && error.deviceId === selected && error.minutes === minutes) {
        showPanel(ids, "error", [panelMessage("i-error", "The simulation could not be loaded", error.message)]);
    } else {
        showPanel(ids, "idle", null);
    }
}

function rememberPanelPlaceholders() {
    ["analyticsRecommendationList", "analyticsSavingsResult"].forEach(id => {
        PANEL_PLACEHOLDERS[id] = [...document.getElementById(id).childNodes];
    });
}

function renderDurationOptions() {
    const select = document.getElementById("analyticsSavingsDuration");
    select.replaceChildren(...SAVINGS_DURATIONS.map(minutes => {
        const option = document.createElement("option");
        option.value = String(minutes);
        option.textContent = describeDurationChoice(minutes);
        return option;
    }));
    select.value = String(energyAnalytics.savingsMinutes);
}

// ---------- Loading ----------

function energyViewActive() {
    const view = document.getElementById("analyticsView");
    return Boolean(view) && !view.hidden;
}

function cancelSavingsRequest() {
    const request = energyAnalytics.savingsRequest;
    if (!request) return;
    energyAnalytics.savingsRequest = null;
    if (request.controller) request.controller.abort();
}

function cancelEnergyRequest() {
    cancelSavingsRequest();
    const request = energyAnalytics.request;
    if (!request) return;
    energyAnalytics.request = null;
    if (request.controller) request.controller.abort();
}

function clearLoadedEnergy() {
    energyAnalytics.loadedDeviceId = null;
    energyAnalytics.data = null;
    energyAnalytics.lastSuccessAt = null;
    energyAnalytics.summary = null;
    energyAnalytics.history = null;
    energyAnalytics.historyError = null;
    energyAnalytics.recommendations = null;
    energyAnalytics.recommendationsError = null;
    energyAnalytics.savings = null;
    energyAnalytics.savingsError = null;
}

// Use the fresh list: keep the current device, else the saved one, else
// the first. Returns a note when a remembered device has disappeared.
function applyDeviceList(list) {
    const ids = list.devices.map(device => device.device_id);
    const current = energyAnalytics.selectedDeviceId;
    const saved = readSavedEnergyDevice();
    const notes = [];
    let selected;

    if (current && ids.includes(current)) {
        selected = current;
    } else if (saved && ids.includes(saved)) {
        selected = saved;
    } else {
        const missing = current || saved;
        if (saved) forgetSavedEnergyDevice();
        if (missing) notes.push(`Device ${missing} is no longer registered.`);
        selected = ids.length > 0 ? ids[0] : null;
    }
    if (list.hasMore) notes.push(`Showing the first ${DEVICE_LIST_LIMIT} devices.`);

    // A different device (the selected one is no longer registered): as for
    // a choice in the Device field (Task 15F-K: a view whose load had failed
    // for the old device no longer waits for Refresh).
    if (selected !== current) discardDeviceResults();
    energyAnalytics.devices = list.devices;
    energyAnalytics.selectedDeviceId = selected;
    renderDeviceOptions();
    return notes.join(" ");
}

// errors: { history, recommendations, savings }, each the request's error
// or null.
function showEnergyFailure(message, request, errors) {
    const sameDevice = energyAnalytics.lastSuccessAt
        && energyAnalytics.loadedDeviceId === energyAnalytics.selectedDeviceId;
    energyAnalytics.needsRefresh = true;
    if (sameDevice) {
        setAnalyticsStatus("stale", `${message} The status shown is from the last successful update.`);
    } else {
        setAnalyticsStatus("error", message);
        setAnalyticsSource(undefined);
    }
    if (request.manual) showNotification(`Refresh failed: ${message}`, "error");
    // Figures from an earlier load stay visible, marked as out of date.
    const summary = energyAnalytics.summary;
    if (summary && !request.summaryReceived && summary.deviceId === energyAnalytics.selectedDeviceId) {
        summary.outdated = true;
    }
    // The same for the chart and the two panels; without an earlier
    // result, each says why.
    const selected = energyAnalytics.selectedDeviceId;
    if (!request.historyReceived) {
        const history = energyAnalytics.history;
        if (history && history.deviceId === selected) {
            history.outdated = true;
        } else if (errors.history && selected) {
            energyAnalytics.historyError = {
                deviceId: selected,
                message: `${describeEnergyError(errors.history, selected)}`
            };
        }
    }
    if (!request.recommendationsReceived) {
        const shown = energyAnalytics.recommendations;
        if (shown && shown.deviceId === selected) {
            shown.outdated = true;
        } else if (errors.recommendations && selected) {
            energyAnalytics.recommendationsError = {
                deviceId: selected,
                message: describeEnergyError(errors.recommendations, selected)
            };
        }
    }
    if (!request.savingsReceived) {
        const shown = energyAnalytics.savings;
        if (shown && shown.deviceId === selected && shown.minutes === request.savingsMinutes) {
            shown.outdated = true;
        } else if (errors.savings && selected) {
            energyAnalytics.savingsError = {
                deviceId: selected,
                minutes: request.savingsMinutes,
                message: describeEnergyError(errors.savings, selected)
            };
        }
    }
}

// discover: reload the device list first (first visit and Refresh).
async function loadEnergyAnalytics(discover, manual = false) {
    if (!energyViewActive()) return;
    cancelEnergyRequest();

    const request = {
        kind: discover ? "devices" : "energy",
        manual,
        savingsMinutes: energyAnalytics.savingsMinutes,
        controller: typeof AbortController === "function" ? new AbortController() : null
    };
    const signal = request.controller ? request.controller.signal : undefined;
    energyAnalytics.request = request;
    energyAnalytics.needsRefresh = false;
    updateEnergyControls();

    let note = "";
    try {
        if (discover) {
            setAnalyticsStatus("loading", "Loading registered devices...");
            const body = await fetchEnergyApi("/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal);
            if (energyAnalytics.request !== request) return;
            const list = validateDeviceList(body);
            if (!list) throw new EnergyRequestError("malformed");
            note = applyDeviceList(list);
            if (!energyAnalytics.selectedDeviceId) {
                setAnalyticsStatus("empty",
                    "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
                setAnalyticsSource(undefined);
                return;
            }
            request.kind = "energy";
            updateEnergyControls();
        }

        const deviceId = energyAnalytics.selectedDeviceId;
        setAnalyticsStatus("loading", `Loading energy data for ${deviceId}...`);
        renderEnergyData();
        const { data, failures } = await loadDeviceEnergy(deviceId, signal, request.savingsMinutes);
        if (energyAnalytics.request !== request) return;

        // The figures need only the summary: show it even if another
        // request failed (the status line names the failure).
        if (data.summary) {
            energyAnalytics.summary = { deviceId, body: data.summary, receivedAt: new Date(), outdated: false };
            request.summaryReceived = true;
        }
        // The chart needs only the history, in the same way.
        if (data.history) {
            energyAnalytics.history = { deviceId, body: data.history, receivedAt: new Date(), outdated: false };
            energyAnalytics.historyError = null;
            request.historyReceived = true;
        }
        // The two panels too.
        if (data.recommendations) {
            energyAnalytics.recommendations = { deviceId, body: data.recommendations, receivedAt: new Date(), outdated: false };
            energyAnalytics.recommendationsError = null;
            request.recommendationsReceived = true;
        }
        if (data.savings) {
            energyAnalytics.savings = {
                deviceId, minutes: request.savingsMinutes, body: data.savings, receivedAt: new Date(), outdated: false
            };
            energyAnalytics.savingsError = null;
            request.savingsReceived = true;
        }
        if (failures.length > 0) {
            const errorOf = name => {
                const failure = failures.find(item => item.name === name);
                return failure ? failure.error : null;
            };
            showEnergyFailure(`${note ? `${note} ` : ""}${describeEnergyFailures(failures, deviceId)}`, request, {
                history: errorOf("history"),
                recommendations: errorOf("recommendations"),
                savings: errorOf("savings")
            });
            return;
        }
        energyAnalytics.loadedDeviceId = deviceId;
        energyAnalytics.data = data;
        energyAnalytics.lastSuccessAt = new Date();
        const loaded = describeLoadedEnergy(deviceId, data);
        setAnalyticsStatus(loaded.state, `${note ? `${note} ` : ""}${loaded.message}`);
        setAnalyticsSource(data.summary.source_label);
        if (manual) showNotification(`Energy data refreshed for ${deviceId}.`, "success");
    } catch (error) {
        if (energyAnalytics.request !== request || isAbortError(error)) return;
        showEnergyFailure(describeEnergyError(error, energyAnalytics.selectedDeviceId), request,
            { history: error, recommendations: error, savings: error });
    } finally {
        if (energyAnalytics.request === request) {
            energyAnalytics.request = null;
            updateEnergyControls();
            renderLastEnergyUpdate();
            renderEnergyData();
        }
    }
}

// A new simulation length: only the simulation is requested again.
async function loadSavingsSimulation() {
    const deviceId = energyAnalytics.selectedDeviceId;
    const minutes = energyAnalytics.savingsMinutes;
    if (!energyViewActive() || !deviceId || energyAnalytics.request) return;
    cancelSavingsRequest();
    const request = {
        controller: typeof AbortController === "function" ? new AbortController() : null
    };
    energyAnalytics.savingsRequest = request;
    renderSavings();
    try {
        const [path, params, validate] = savingsRequest(deviceId, minutes);
        const body = await fetchEnergyApi(path, params, request.controller ? request.controller.signal : undefined);
        if (energyAnalytics.savingsRequest !== request) return;
        if (!validate(body)) throw new EnergyRequestError("malformed");
        energyAnalytics.savings = { deviceId, minutes, body, receivedAt: new Date(), outdated: false };
        energyAnalytics.savingsError = null;
    } catch (error) {
        if (energyAnalytics.savingsRequest !== request || isAbortError(error)) return;
        energyAnalytics.savingsError = { deviceId, minutes, message: describeEnergyError(error, deviceId) };
    } finally {
        if (energyAnalytics.savingsRequest === request) {
            energyAnalytics.savingsRequest = null;
            renderSavings();
        }
    }
}

function savingsMissing() {
    const deviceId = energyAnalytics.selectedDeviceId;
    const minutes = energyAnalytics.savingsMinutes;
    const shown = energyAnalytics.savings;
    const error = energyAnalytics.savingsError;
    return Boolean(deviceId)
        && !(shown && shown.deviceId === deviceId && shown.minutes === minutes)
        && !(error && error.deviceId === deviceId && error.minutes === minutes);
}

function onSavingsDurationChange(event) {
    const minutes = Number(event.target.value);
    // Only the offered lengths, and not while a full load is running.
    if (!isSavingsDuration(minutes) || energyAnalytics.request) {
        event.target.value = String(energyAnalytics.savingsMinutes);
        return;
    }
    if (minutes === energyAnalytics.savingsMinutes) return;
    energyAnalytics.savingsMinutes = minutes;
    if (energyAnalytics.selectedDeviceId) loadSavingsSimulation();
    else renderSavings();
}

// Runs after every view change (the navigation listener runs first).
function onEnergyViewChange() {
    if (!energyViewActive()) {
        if (energyAnalytics.savingsRequest) {
            // A simulation-only request stops too; it runs again on return.
            cancelSavingsRequest();
            renderSavings();
        }
        if (energyAnalytics.request) {
            // Leaving the view stops its requests; they resume on return.
            cancelEnergyRequest();
            updateEnergyControls();
            setAnalyticsStatus("idle", "Loading stopped when you left this view. It continues when you return.");
            renderEnergyData();
        }
        return;
    }
    placeDeviceField("energy");
    // A chart received while the view was hidden is drawn now that it has a size.
    renderEnergyHistory();
    if (energyAnalytics.request || energyAnalytics.needsRefresh) return;
    if (!energyAnalytics.devices) {
        loadEnergyAnalytics(true);
    } else if (energyAnalytics.selectedDeviceId
        && energyAnalytics.loadedDeviceId !== energyAnalytics.selectedDeviceId) {
        loadEnergyAnalytics(false);
    } else if (energyAnalytics.loadedDeviceId === energyAnalytics.selectedDeviceId && savingsMissing()) {
        loadSavingsSimulation();
    }
}

function onEnergyDeviceChange(event) {
    const deviceId = event.target.value;
    const known = (energyAnalytics.devices || []).some(device => device.device_id === deviceId);
    if (!known || deviceId === energyAnalytics.selectedDeviceId) return;
    selectDevice(deviceId);
    renderLastEnergyUpdate();
    renderEnergyData();
    loadEnergyAnalytics(false);
    onOccupancyDeviceSelected();
    onAppliancesDeviceSelected();
    onAlertsDeviceSelected();
}

function onEnergyRefresh() {
    if (energyAnalytics.request) return; // one load at a time
    loadEnergyAnalytics(true, true);
}

function initializeEnergyAnalytics() {
    rememberKpiPlaceholders();
    rememberTrendPlaceholder();
    rememberPanelPlaceholders();
    renderDurationOptions();
    window.addEventListener("resize", () => {
        if (energyViewActive()) renderEnergyHistory();
    });
    document.getElementById("analyticsDevice").addEventListener("change", onEnergyDeviceChange);
    document.getElementById("analyticsRefresh").addEventListener("click", onEnergyRefresh);
    document.getElementById("analyticsSavingsDuration").addEventListener("change", onSavingsDurationChange);
    window.addEventListener("hashchange", onEnergyViewChange);
    onEnergyViewChange();
}


// 11. OCCUPANCY: STORED PREDICTIONS AND SENSOR READINGS
//
// Task 15F-H. GET requests only, to the backend's read-only history
// endpoints (they answer only on this computer), for the device selected in
// either view: the device list and the selection are shared with Energy
// Analytics. Requests start when the Occupancy view is shown, when the
// device changes and when Refresh is pressed; there is no polling. Every
// response is checked against backend/api/history_schemas.py and kept in
// memory only.
//
// Everything shown is a stored result. The latest prediction is the newest
// stored record, not the room's state now; its age is measured against the
// backend's own end_time (the time it answered), not the browser's clock.
// Nothing here runs the model or applies a threshold: status, probability
// and threshold come from each record as the backend stored them.

// The backend's largest page: the newest 1,000 predictions, newest first.
const OCCUPANCY_HISTORY_LIMIT = 1000;
// The newest sensor reading only.
const ENVIRONMENT_LIMIT = 1;
// The chart covers at most the last 24 hours of those records, and at
// least 10 minutes, so that a few records do not fill its width.
const OCCUPANCY_WINDOW_MS = 24 * HOUR_MS;
const OCCUPANCY_MIN_SPAN_MS = 10 * 60 * 1000;
// A record counts as recent when it is at most 60 s older than the
// backend's answer: the backend's maximum gap between readings
// (energy_calculation.DEFAULT_MAX_GAP_SECONDS), the age the Energy
// Analytics figures accept. The chart draws a record until the next one
// for at most the same 60 s; a longer gap is shown as "no record", never
// as unoccupied, and nothing is interpolated.
const OCCUPANCY_RECENT_SECONDS = 60;
const OCCUPANCY_HOLD_MS = OCCUPANCY_RECENT_SECONDS * 1000;
const OCCUPANCY_STATUSES = ["Occupied", "Unoccupied"];
// Periods listed at once; earlier ones are in a "Show earlier" disclosure.
const OCCUPANCY_PERIODS_SHOWN = 8;
const OCCUPANCY_SVG_ID = "occupancyHistorySvg";
const OCCUPANCY_SOURCES = {
    simulated: { name: "Simulated", note: "Software simulator: not a hardware measurement." },
    esp32: { name: "ESP32", note: "Labelled ESP32 by the backend (sent with the device key)." },
    dataset: { name: "Dataset", note: "Replayed from a dataset, not a live measurement." }
};
// Limits from the database schema (backend/database.py); a value outside
// them is not a stored reading.
const ENVIRONMENT_FIELDS = [
    { key: "temperature", id: "envTemperature", low: -273.15, high: Infinity, note: "Air temperature" },
    { key: "humidity", id: "envHumidity", low: 0, high: 100, note: "Relative humidity" },
    { key: "light", id: "envLight", low: 0, high: Infinity, note: "Illuminance" },
    { key: "co2", id: "envCo2", low: 0, high: Infinity, note: "Carbon dioxide" }
];
const OCCUPANCY_KPI_IDS = ["occKpiStatus", "occKpiProbability", "occKpiRecorded", "occKpiSource"];
const OCCUPANCY_PLACEHOLDERS = {};
const DASH_TEXT = "\u2014";

const occupancyModule = {
    loadedDeviceId: null,   // device whose occupancy data last loaded completely
    lastSuccessAt: null,    // when this page received that data (browser clock)
    history: null,          // { deviceId, body, view, receivedAt, outdated }
    historyError: null,     // { deviceId, message }
    environment: null,      // { deviceId, body, reading, receivedAt, outdated }
    environmentError: null, // { deviceId, message }
    needsRefresh: false,    // the last load failed: wait for Refresh
    request: null           // the load in progress, if any
};

// ---------- Response checks ----------

function isHistoryEnvelope(body, deviceId) {
    return isPlainObject(body) && body.success === true && body.device_id === deviceId
        && isPlainObject(body.filters)
        && isOptional(body.filters.start_time, isText)
        && isText(body.filters.end_time) && UTC_STAMP.test(body.filters.end_time)
        && isPagination(body.pagination) && Array.isArray(body.items)
        && body.pagination.returned === body.items.length
        && body.pagination.total >= body.items.length;
}

function isStoredTime(value) {
    return isText(value) && UTC_STAMP.test(value) && !Number.isNaN(Date.parse(value));
}

function validateOccupancyHistory(body, deviceId) {
    return isHistoryEnvelope(body, deviceId) && body.items.length <= OCCUPANCY_HISTORY_LIMIT;
}

function validateEnvironmentHistory(body, deviceId) {
    return isHistoryEnvelope(body, deviceId) && body.items.length <= ENVIRONMENT_LIMIT
        && body.items.every(item => readEnvironmentReading(item) !== null);
}

// One stored prediction, or null when it cannot be placed in time or read.
// A missing probability or threshold stays missing (null), never 0. A
// status that contradicts its own probability and threshold breaks the
// database's rule (occupied exactly when probability >= threshold), so
// such a record is not shown.
function readOccupancyRecord(item) {
    if (!isPlainObject(item) || !isCount(item.reading_id) || !isStoredTime(item.received_at)
        || !OCCUPANCY_STATUSES.includes(item.status) || !isKnownSource(item.source)) {
        return null;
    }
    const probability = item.probability === undefined ? null : item.probability;
    const threshold = item.threshold === undefined ? null : item.threshold;
    if (!isOptional(probability, isProbability) || !isOptional(threshold, isProbability)) return null;
    if (probability !== null && threshold !== null
        && (probability >= threshold) !== (item.status === "Occupied")) {
        return null;
    }
    return {
        id: item.reading_id,
        time: Date.parse(item.received_at),
        status: item.status,
        probability,
        threshold,
        source: item.source
    };
}

// The newest stored sensor reading, or null when it is not a valid one.
// A missing or null value stays missing, never 0.
function readEnvironmentReading(item) {
    if (!isPlainObject(item) || !isCount(item.reading_id) || !isStoredTime(item.received_at)
        || !isKnownSource(item.source)
        || !(item.device_timestamp === undefined || isOptional(item.device_timestamp, isTimestamp))) {
        return null;
    }
    const values = {};
    for (const field of ENVIRONMENT_FIELDS) {
        const value = item[field.key];
        if (value === undefined || value === null) {
            values[field.key] = value === undefined ? "absent" : null;
        } else if (isFiniteNumber(value) && value >= field.low && value <= field.high) {
            values[field.key] = value;
        } else {
            return null;
        }
    }
    return {
        id: item.reading_id,
        time: Date.parse(item.received_at),
        source: item.source,
        deviceTime: isText(item.device_timestamp) ? Date.parse(item.device_timestamp) : null,
        values
    };
}

// Everything the overview and the chart need from one history response.
function buildOccupancyView(body) {
    const end = Date.parse(body.filters.end_time);
    const seen = new Set();
    const records = [];
    let unreadable = 0;
    let repeated = 0;
    body.items.forEach(item => {
        const record = readOccupancyRecord(item);
        if (!record) {
            unreadable += 1;
        } else if (seen.has(record.id)) {
            repeated += 1;       // the same reading twice: kept once
        } else {
            seen.add(record.id);
            records.push(record);
        }
    });
    // Oldest first. Equal times keep the backend's order (reading id), so
    // the newest record is the one the backend lists first.
    records.sort((a, b) => a.time - b.time || a.id - b.id);
    const inWindow = records.filter(record => record.time >= end - OCCUPANCY_WINDOW_MS && record.time <= end);
    return {
        end,
        records,
        inWindow,
        latest: records.length > 0 ? records[records.length - 1] : null,
        newestUnreadable: body.items.length > 0 && readOccupancyRecord(body.items[0]) === null,
        unreadable,
        repeated,
        returned: body.pagination.returned,
        total: body.pagination.total,
        hasMore: body.pagination.has_more
    };
}

// ---------- Requests ----------

function occupancyViewActive() {
    const view = document.getElementById("occupancyView");
    return Boolean(view) && !view.hidden;
}

// Only the device and a page size are sent; no time filter, so the
// backend answers up to the time of the request.
async function loadDeviceOccupancy(deviceId, signal) {
    const requests = {
        history: ["/api/v1/history/occupancy", { device_id: deviceId, limit: OCCUPANCY_HISTORY_LIMIT }, validateOccupancyHistory],
        environment: ["/api/v1/history/environment", { device_id: deviceId, limit: ENVIRONMENT_LIMIT }, validateEnvironmentHistory]
    };
    const names = Object.keys(requests);
    const settled = await Promise.allSettled(names.map(async name => {
        const [path, params, validate] = requests[name];
        const body = await fetchEnergyApi(path, params, signal);
        if (!validate(body, deviceId)) throw new EnergyRequestError("malformed");
        return body;
    }));
    const data = {};
    const failures = [];
    settled.forEach((result, index) => {
        if (result.status === "fulfilled") {
            data[names[index]] = result.value;
        } else if (isAbortError(result.reason)) {
            throw result.reason;
        } else {
            failures.push({ name: names[index], error: result.reason });
        }
    });
    return { data, failures };
}

function describeOccupancyError(error, deviceId) {
    if (error && error.kind === "access_denied") {
        return "Access denied (HTTP 403): the history endpoints answer only on the computer running the backend.";
    }
    return describeEnergyError(error, deviceId);
}

function describeOccupancyFailures(failures, deviceId) {
    const labels = { history: "occupancy history", environment: "environment reading" };
    const kinds = new Set(failures.map(failure => failure.error.kind));
    if (failures.length === Object.keys(labels).length && kinds.size === 1) {
        return describeOccupancyError(failures[0].error, deviceId);
    }
    const parts = failures.map(failure => `${labels[failure.name]} (${shortEnergyError(failure.error)})`);
    return `Could not load ${parts.join("; ")}. Use Refresh to try again.`;
}

// ---------- Formatting ----------

function formatRecordTime(ms) {
    return new Date(ms).toLocaleString("en-GB", {
        day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit"
    });
}

function formatRecordDate(ms) {
    return new Date(ms).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

function formatRecordClock(ms) {
    return new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function formatRecordAge(seconds) {
    const whole = Math.max(0, Math.round(seconds));
    return whole < 60 ? `${whole} s` : formatAge(whole);
}

function recordAgeSeconds(time, end) {
    return Math.max(0, (end - time) / 1000);
}

function isRecent(time, end) {
    return recordAgeSeconds(time, end) <= OCCUPANCY_RECENT_SECONDS;
}

function formatOccupancyProbability(probability) {
    return formatCoverage(probability * 100);
}

function describePeriodLength(ms) {
    const seconds = Math.round(ms / 1000);
    return seconds < 3600 ? formatEvidenceTime(seconds) : formatDuration(seconds);
}

function freshnessBadge(recent) {
    return makeElement("span", `fresh-badge fresh-badge--${recent ? "recent" : "stale"}`, recent ? "Recent" : "Stale");
}

// ---------- Status, controls and the latest prediction ----------

function setOccupancyStatus(state, message) {
    document.getElementById("occupancyStatus").dataset.state = state;
    document.getElementById("occupancyFreshness").textContent = message;
}

function setOccupancySource(source) {
    const chip = document.getElementById("occupancySource");
    if (source === undefined || source === null) {
        chip.className = "chip chip--muted";
        chip.textContent = source === null ? "Source: no readings" : "Source: not loaded";
        return;
    }
    chip.className = source === "esp32" ? "chip chip--accent" : "chip chip--demo";
    chip.textContent = `Source: ${ENERGY_SOURCE_LABELS[source]}`;
}

function renderLastOccupancyUpdate() {
    const element = document.getElementById("occupancyLastUpdate");
    const current = occupancyModule.lastSuccessAt
        && occupancyModule.loadedDeviceId === energyAnalytics.selectedDeviceId;
    element.hidden = !current;
    element.textContent = current
        ? `Last successful update: ${formatClock(occupancyModule.lastSuccessAt)} (time this page received the data)`
        : "";
}

function updateOccupancyControls() {
    setButtonBusy(document.getElementById("occupancyRefresh"), Boolean(occupancyModule.request), "Loading...");
    updateDeviceSelect();
}

function currentOccupancy() {
    const shown = occupancyModule.history;
    return shown && shown.deviceId === energyAnalytics.selectedDeviceId ? shown : null;
}

function currentEnvironment() {
    const shown = occupancyModule.environment;
    return shown && shown.deviceId === energyAnalytics.selectedDeviceId ? shown : null;
}

function setOccupancyKpi(id, state, value, unit, meta, badge) {
    setKpi(id, state, value, unit, meta);
    if (badge) document.getElementById(`${id}Meta`).prepend(badge, " ");
}

function setOccupancyKpisEmpty(state, meta) {
    OCCUPANCY_KPI_IDS.forEach(id => {
        setOccupancyKpi(id, state, DASH_TEXT, "", meta === undefined ? OCCUPANCY_PLACEHOLDERS[id] : meta);
        delete document.getElementById(id).dataset.status;
    });
}

function renderOccupancyKpis() {
    const selected = energyAnalytics.selectedDeviceId;
    const current = currentOccupancy();
    const grid = document.getElementById("occupancyKpis");
    const outdated = document.getElementById("occupancyOutdated");
    const isOutdated = Boolean(current && current.outdated);
    outdated.hidden = !isOutdated;
    outdated.textContent = isOutdated
        ? `Out of date: this prediction was received at ${formatClock(current.receivedAt)} and could not be refreshed.`
        : "";
    if (isOutdated) grid.dataset.outdated = "true";
    else delete grid.dataset.outdated;

    if (!current) {
        const failure = occupancyModule.historyError;
        if (occupancyModule.request && occupancyModule.request.kind === "occupancy") {
            setOccupancyKpisEmpty("loading", "Loading...");
        } else if (failure && failure.deviceId === selected) {
            setOccupancyKpisEmpty("unavailable", "Not available: the occupancy history could not be loaded.");
        } else {
            setOccupancyKpisEmpty("empty");
        }
        return;
    }

    const view = current.view;
    const latest = view.latest;
    if (!latest) {
        setOccupancyKpisEmpty("empty", view.total === 0
            ? "No predictions are stored for this device."
            : "The stored records could not be read.");
        return;
    }
    const recent = isRecent(latest.time, view.end);
    const age = formatRecordAge(recordAgeSeconds(latest.time, view.end));
    const status = document.getElementById("occKpiStatus");
    const unreadNote = view.newestUnreadable
        ? " The newest stored record was incomplete; this is the newest complete one."
        : "";
    setOccupancyKpi("occKpiStatus", "ready", latest.status, "", (recent
        ? `Recorded ${age} before the request.`
        : `Recorded ${age} before the request: not the room's current state.`) + unreadNote, freshnessBadge(recent));
    status.dataset.status = latest.status.toLowerCase();

    if (latest.probability === null) {
        setOccupancyKpi("occKpiProbability", "unavailable", DASH_TEXT, "",
            "Not recorded with this prediction.");
    } else {
        setOccupancyKpi("occKpiProbability", "ready", formatOccupancyProbability(latest.probability), "%",
            latest.threshold === null
                ? "Decision threshold not recorded with this prediction."
                : `Occupied at or above ${formatOccupancyProbability(latest.threshold)} % (this record's threshold).`);
    }
    setOccupancyKpi("occKpiRecorded", recent ? "ready" : "partial", formatRecordClock(latest.time), "",
        `${formatRecordDate(latest.time)}, ${age} before the request.`, freshnessBadge(recent));
    const source = OCCUPANCY_SOURCES[latest.source];
    setOccupancyKpi("occKpiSource", "ready", source.name, "", source.note);
}

// ---------- Environmental conditions ----------

function setEnvironmentMetrics(state, note) {
    ENVIRONMENT_FIELDS.forEach(field => {
        document.getElementById(field.id).dataset.state = state;
        document.getElementById(`${field.id}Value`).textContent = DASH_TEXT;
        document.getElementById(`${field.id}Note`).textContent = note;
    });
}

function renderEnvironment() {
    const selected = energyAnalytics.selectedDeviceId;
    const current = currentEnvironment();
    const section = document.getElementById("occupancyEnvironment");
    const statusLine = document.getElementById("occupancyEnvironmentStatus");
    const outdated = document.getElementById("occupancyEnvironmentOutdated");
    const isOutdated = Boolean(current && current.outdated);
    outdated.hidden = !isOutdated;
    outdated.textContent = isOutdated
        ? `Out of date: this reading was received at ${formatClock(current.receivedAt)} and could not be refreshed.`
        : "";
    if (isOutdated) section.dataset.outdated = "true";
    else delete section.dataset.outdated;
    section.removeAttribute("aria-busy");

    if (!current) {
        const failure = occupancyModule.environmentError;
        if (occupancyModule.request && occupancyModule.request.kind === "occupancy") {
            section.dataset.state = "loading";
            section.setAttribute("aria-busy", "true");
            setEnvironmentMetrics("loading", "Loading...");
            statusLine.textContent = `Loading the newest stored reading for ${selected}...`;
        } else if (failure && failure.deviceId === selected) {
            section.dataset.state = "error";
            setEnvironmentMetrics("empty", "Not available");
            statusLine.textContent = failure.message;
        } else {
            section.dataset.state = "idle";
            setEnvironmentMetrics("empty", "Not loaded");
            statusLine.textContent = OCCUPANCY_PLACEHOLDERS.environment;
        }
        return;
    }

    const reading = current.reading;
    if (!reading) {
        section.dataset.state = "empty";
        setEnvironmentMetrics("empty", "No reading stored");
        statusLine.textContent = `No sensor readings are stored for ${selected}.`;
        return;
    }
    section.dataset.state = "ready";
    ENVIRONMENT_FIELDS.forEach(field => {
        const value = reading.values[field.key];
        const metric = document.getElementById(field.id);
        const missing = value === null || value === "absent";
        metric.dataset.state = missing ? "missing" : "ready";
        document.getElementById(`${field.id}Value`).textContent = missing ? DASH_TEXT : formatNumber(value, 1);
        document.getElementById(`${field.id}Note`).textContent = missing
            ? (value === null ? "Not recorded in this reading" : "Not included in the response")
            : field.note;
    });

    const end = Date.parse(current.body.filters.end_time);
    const recent = isRecent(reading.time, end);
    const source = OCCUPANCY_SOURCES[reading.source];
    const parts = [
        `Recorded ${formatRecordTime(reading.time)}, ${formatRecordAge(recordAgeSeconds(reading.time, end))} before the request.`,
        `Source: ${source.name}. ${source.note}`,
        reading.deviceTime === null
            ? "Device clock: not reported."
            : `Device clock: ${formatRecordTime(reading.deviceTime)}.`
    ];
    const occupancy = currentOccupancy();
    const latest = occupancy && occupancy.view.latest;
    if (latest && latest.time !== reading.time) {
        parts.push(`This reading and the latest prediction (${formatRecordTime(latest.time)}) have different times.`);
    }
    statusLine.replaceChildren(freshnessBadge(recent), ` ${parts.join(" ")}`);
}

// ---------- History chart ----------
//
// Each record is drawn from its own time until the next record, for at
// most OCCUPANCY_HOLD_MS; time not covered by any record is "no record".
// Records at the same time: the later one (by reading id) holds, the
// earlier one has no width. Nothing is interpolated or averaged.

function occupancySegments(records, end) {
    return records.map((record, index) => {
        const next = records[index + 1];
        const limit = next ? next.time : end;
        return { record, from: record.time, to: Math.max(record.time, Math.min(limit, record.time + OCCUPANCY_HOLD_MS)) };
    });
}

// Periods of one status and one source without a gap, newest first,
// with the gaps between them.
function occupancyPeriods(segments, start, end) {
    const periods = [];
    let cursor = start;
    segments.forEach(segment => {
        if (segment.to <= segment.from) return;
        if (segment.from > cursor) periods.push({ kind: "none", from: cursor, to: segment.from });
        const last = periods[periods.length - 1];
        if (last && last.kind === segment.record.status && last.source === segment.record.source
            && last.to === segment.from) {
            last.to = segment.to;
            last.records += 1;
        } else {
            periods.push({ kind: segment.record.status, source: segment.record.source,
                from: segment.from, to: segment.to, records: 1 });
        }
        cursor = Math.max(cursor, segment.to);
    });
    if (end > cursor) periods.push({ kind: "none", from: cursor, to: end });
    return periods.reverse();
}

// Labels at whole local minutes or hours, far enough apart not to overlap.
function occupancyTimeLabels(start, end, width) {
    const minute = 60 * 1000;
    const steps = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720].map(m => m * minute);
    const step = steps.find(s => (width * s) / (end - start) >= 64) || 24 * HOUR_MS;
    const offset = -new Date(start).getTimezoneOffset() * minute;
    const labels = [];
    for (let at = Math.ceil((start + offset) / step) * step - offset; at <= end; at += step) {
        const date = new Date(at);
        const midnight = date.getHours() === 0 && date.getMinutes() === 0;
        labels.push({ at, text: midnight ? localDay(at) : localTime(at) });
    }
    return labels;
}

function drawOccupancyChart(canvas, shown) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return false; // hidden view: drawn when shown

    const view = shown.view;
    const records = view.inWindow;
    const end = view.end;
    const start = Math.min(Math.max(end - OCCUPANCY_WINDOW_MS, records[0].time), end - OCCUPANCY_MIN_SPAN_MS);
    const segments = occupancySegments(records, end);
    const latest = records[records.length - 1];

    const pad = { left: 46, right: 12, top: 14, bottom: 58 };
    const innerWidth = Math.max(width - pad.left - pad.right, 10);
    const innerHeight = Math.max(height - pad.top - pad.bottom, 10);
    const base = pad.top + innerHeight;
    const bandY = base + 10;
    const x = ms => pad.left + ((ms - start) / (end - start)) * innerWidth;
    const y = probability => base - probability * innerHeight;

    const occupied = records.filter(record => record.status === "Occupied").length;
    const gaps = occupancyPeriods(segments, start, end).filter(period => period.kind === "none").length;
    const titleText = `Recorded occupancy predictions, ${formatStoredTime(new Date(start).toISOString())} to ${formatStoredTime(new Date(end).toISOString())}`;
    const descText = `${records.length} recorded ${records.length === 1 ? "prediction" : "predictions"}: `
        + `${occupied} occupied and ${records.length - occupied} unoccupied. `
        + `${gaps} ${gaps === 1 ? "stretch has" : "stretches have"} no record. `
        + "The line is the occupied probability; the band below shows each recorded status. "
        + "The periods are also listed below the chart.";

    const svg = svgElement("svg", {
        id: OCCUPANCY_SVG_ID, width, height, viewBox: `0 0 ${width} ${height}`,
        role: "img", "aria-labelledby": "occupancySvgTitle", "aria-describedby": "occupancySvgDesc"
    });
    svg.append(
        svgElement("title", { id: "occupancySvgTitle" }, titleText),
        svgElement("desc", { id: "occupancySvgDesc" }, descText)
    );
    const defs = svgElement("defs", {});
    const pattern = svgElement("pattern", {
        id: "occupancyHatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)"
    });
    pattern.appendChild(svgElement("line", { class: "trend-hatch-line", x1: 0, y1: 0, x2: 0, y2: 6 }));
    defs.appendChild(pattern);
    svg.appendChild(defs);

    // Probability axis
    [0, 0.25, 0.5, 0.75, 1].forEach(tick => {
        svg.appendChild(svgElement("line", { class: "chart-grid", x1: pad.left, x2: pad.left + innerWidth, y1: y(tick), y2: y(tick) }));
        svg.appendChild(svgElement("text", { x: pad.left - 8, y: y(tick) + 4, "text-anchor": "end" }, `${tick * 100} %`));
    });

    // Decision threshold of the latest record (each record keeps its own).
    if (latest.threshold !== null) {
        const ty = y(latest.threshold);
        svg.appendChild(svgElement("line", { class: "occ-threshold", x1: pad.left, x2: pad.left + innerWidth, y1: ty, y2: ty }));
    }

    // Status band: one rectangle per record, hatched where there is none.
    svg.appendChild(svgElement("text", { class: "occ-row-label", x: pad.left - 8, y: bandY + 9, "text-anchor": "end" }, "State"));
    const band = svgElement("g", { class: "occ-band" });
    band.appendChild(svgElement("rect", { class: "occ-band--none", x: pad.left, y: bandY, width: innerWidth, height: 12, rx: 2 }));
    segments.forEach(segment => {
        if (segment.to <= segment.from) return;
        band.appendChild(svgElement("rect", {
            class: `occ-band--${segment.record.status.toLowerCase()}`,
            "data-source": segment.record.source,
            x: x(segment.from), y: bandY, width: Math.max(x(segment.to) - x(segment.from), 1), height: 12
        }));
    });
    svg.appendChild(band);

    // Probability: each record's value held until the next one (at most
    // OCCUPANCY_HOLD_MS); broken where there is no record or no value.
    let path = "";
    let pen = null;
    segments.forEach(segment => {
        const probability = segment.record.probability;
        if (probability === null) {
            pen = null;
            return;
        }
        const x0 = x(segment.from);
        const x1 = Math.max(x(segment.to), x0 + 1);
        const py = y(probability);
        path += pen !== null && pen === segment.from ? ` V${py.toFixed(1)}` : ` M${x0.toFixed(1)} ${py.toFixed(1)}`;
        path += ` H${x1.toFixed(1)}`;
        pen = segment.to;
    });
    if (path) svg.appendChild(svgElement("path", { class: "occ-line", d: path.trim() }));
    if (records.length <= 60) {
        records.filter(record => record.probability !== null).forEach(record => {
            svg.appendChild(svgElement("circle", { class: "occ-point", cx: x(record.time), cy: y(record.probability), r: 2.5 }));
        });
    }
    svg.appendChild(svgElement("line", { class: "occ-axis", x1: pad.left, x2: pad.left + innerWidth, y1: base, y2: base }));

    occupancyTimeLabels(start, end, innerWidth).forEach(label => {
        const lx = x(label.at);
        const anchor = lx < pad.left + 18 ? "start" : (lx > pad.left + innerWidth - 18 ? "end" : "middle");
        svg.appendChild(svgElement("line", { class: "occ-tick", x1: lx, x2: lx, y1: bandY + 12, y2: bandY + 16 }));
        svg.appendChild(svgElement("text", { x: lx, y: bandY + 30, "text-anchor": anchor }, label.text));
    });

    const old = document.getElementById(OCCUPANCY_SVG_ID);
    if (old) old.remove();
    canvas.appendChild(svg);
    shown.start = start;
    shown.segments = segments;
    return true;
}

function setOccupancyHistoryEmpty(state, title, text) {
    document.getElementById("occupancyHistory").dataset.state = state;
    const old = document.getElementById(OCCUPANCY_SVG_ID);
    if (old) old.remove();
    document.getElementById("occupancyHistoryEmpty").hidden = false;
    document.getElementById("occupancyHistoryEmptyTitle").textContent = title;
    document.getElementById("occupancyHistoryEmptyText").textContent = text;
    document.getElementById("occupancyHistoryLegend").hidden = true;
    document.getElementById("occupancyHistoryCaption").hidden = true;
    document.getElementById("occupancyPeriods").hidden = true;
    document.getElementById("occupancyPeriodList").replaceChildren();
    document.getElementById("occupancyPeriodListMore").replaceChildren();
    document.getElementById("occupancyPeriodsMore").hidden = true;
    document.getElementById("occupancyPeriodsCount").textContent = "";
}

// The dashed line is the latest record's own threshold (drawn only when
// that record has one).
function describeThresholdLine(records, thresholds) {
    const latest = records[records.length - 1].threshold;
    if (latest === null) return "The latest record has no stored decision threshold, so no threshold line is drawn.";
    const value = `${formatOccupancyProbability(latest)} %`;
    return thresholds.size > 1
        ? `The decision threshold differs between records; the dashed line shows the latest record's, ${value}.`
        : `Dashed line: the decision threshold stored with the records, ${value}.`;
}

function describeOccupancySources(records) {
    const counts = {};
    records.forEach(record => { counts[record.source] = (counts[record.source] || 0) + 1; });
    const names = Object.keys(counts).sort();
    if (names.length > 1) {
        return `Records from more than one source: ${names.map(name => `${OCCUPANCY_SOURCES[name].name} (${counts[name]})`).join(", ")}.`;
    }
    switch (names[0]) {
        case "simulated": return "Simulated telemetry: these are not hardware measurements.";
        case "esp32": return "Records labelled ESP32 by the backend.";
        default: return "Records replayed from a dataset.";
    }
}

function renderPeriods(periods) {
    const items = periods.map(period => {
        const kind = period.kind === "none" ? "none" : period.kind.toLowerCase();
        const item = makeElement("li", `period-item period-item--${kind}`);
        const meta = [describePeriodLength(period.to - period.from)];
        if (period.kind !== "none") {
            meta.push(`${period.records} ${period.records === 1 ? "record" : "records"}`, OCCUPANCY_SOURCES[period.source].name);
        }
        item.append(
            makeElement("span", "period-status", period.kind === "none" ? "No record" : period.kind),
            makeElement("span", "period-time", `${formatRecordClock(period.from)} – ${formatRecordClock(period.to)}`),
            makeElement("span", "period-meta", meta.join(" · "))
        );
        return item;
    });
    // The newest periods are listed; every earlier one is one click away,
    // so no period of the chart (a gap without records included) is left
    // out of the list.
    const earlier = items.slice(OCCUPANCY_PERIODS_SHOWN);
    document.getElementById("occupancyPeriodList").replaceChildren(...items.slice(0, OCCUPANCY_PERIODS_SHOWN));
    document.getElementById("occupancyPeriodListMore").replaceChildren(...earlier);
    document.getElementById("occupancyPeriodListMore").start = OCCUPANCY_PERIODS_SHOWN + 1;
    document.getElementById("occupancyPeriodsMore").hidden = earlier.length === 0;
    document.getElementById("occupancyPeriodsMoreLabel").textContent =
        `Show ${earlier.length} earlier ${earlier.length === 1 ? "period" : "periods"}`;
    const gaps = periods.filter(period => period.kind === "none").length;
    document.getElementById("occupancyPeriodsCount").textContent = periods.length === 0 ? ""
        : `${periods.length} ${periods.length === 1 ? "period" : "periods"} in the chart, newest first`
            + (gaps > 0 ? `, ${gaps} without a record` : "");
    document.getElementById("occupancyPeriods").hidden = items.length === 0;
}

function renderOccupancyHistory() {
    const selected = energyAnalytics.selectedDeviceId;
    const current = currentOccupancy();
    const section = document.getElementById("occupancyHistory");
    const outdated = document.getElementById("occupancyHistoryOutdated");
    const isOutdated = Boolean(current && current.outdated);
    outdated.hidden = !isOutdated;
    outdated.textContent = isOutdated
        ? `Out of date: this history was received at ${formatClock(current.receivedAt)} and could not be refreshed.`
        : "";
    if (isOutdated) section.dataset.outdated = "true";
    else delete section.dataset.outdated;

    if (!current) {
        const failure = occupancyModule.historyError;
        if (occupancyModule.request && occupancyModule.request.kind === "occupancy") {
            setOccupancyHistoryEmpty("loading", "Loading occupancy history...", `Requesting the newest stored predictions for ${selected}.`);
        } else if (failure && failure.deviceId === selected) {
            setOccupancyHistoryEmpty("error", "Occupancy history not available", failure.message);
        } else {
            setOccupancyHistoryEmpty("idle", OCCUPANCY_PLACEHOLDERS.historyTitle, OCCUPANCY_PLACEHOLDERS.historyText);
        }
        return;
    }

    const view = current.view;
    if (view.total === 0) {
        setOccupancyHistoryEmpty("empty", "No predictions stored", `No occupancy predictions are stored for ${selected}.`);
        return;
    }
    if (view.records.length === 0) {
        setOccupancyHistoryEmpty("empty", "The stored records could not be read",
            "Every record in the response was incomplete, so nothing is drawn.");
        return;
    }
    if (view.inWindow.length === 0) {
        setOccupancyHistoryEmpty("empty", "No predictions in the last 24 hours",
            `The latest stored prediction is from ${formatRecordTime(view.latest.time)} `
            + `(${formatRecordAge(recordAgeSeconds(view.latest.time, view.end))} before the request). `
            + "Nothing is drawn for time without records.");
        return;
    }

    const canvas = document.getElementById("occupancyHistoryChart");
    document.getElementById("occupancyHistoryEmpty").hidden = true;
    if (!drawOccupancyChart(canvas, current)) return;
    section.dataset.state = "ready";
    document.getElementById("occupancyHistoryLegend").hidden = false;
    renderPeriods(occupancyPeriods(current.segments, current.start, view.end));

    const records = view.inWindow;
    const thresholds = new Set(records.map(record => record.threshold).filter(value => value !== null));
    const older = view.records.length - records.length;
    const lines = [
        `Times in your browser's time zone, ${describeTimeZone(current.start, view.end)}. `
            + `Each prediction is drawn until the next one for at most ${OCCUPANCY_RECENT_SECONDS} s; `
            + "longer gaps are shown as no record, never as unoccupied.",
        `${records.length} ${records.length === 1 ? "prediction" : "predictions"} from `
            + `${formatRecordTime(records[0].time)} to ${formatRecordTime(records[records.length - 1].time)}.`
            + (view.hasMore ? ` The backend returned the newest ${formatNumber(view.returned, 0)} of ${formatNumber(view.total, 0)} stored; older ones are not shown.` : "")
            + (older > 0 ? ` ${older} returned ${older === 1 ? "record is" : "records are"} older than 24 hours and not drawn.` : ""),
        describeOccupancySources(records),
        describeThresholdLine(records, thresholds),
        view.unreadable > 0
            ? `${view.unreadable} ${view.unreadable === 1 ? "record was" : "records were"} incomplete and ${view.unreadable === 1 ? "is" : "are"} not shown.`
            : "",
        view.repeated > 0
            ? `${view.repeated} repeated ${view.repeated === 1 ? "record was" : "records were"} counted once.`
            : "",
        `History received at ${formatClock(current.receivedAt)}.`
    ].filter(Boolean);
    const caption = document.getElementById("occupancyHistoryCaption");
    caption.replaceChildren(...lines.map(text => makeElement("span", "", text)));
    caption.hidden = false;
}

function renderOccupancyData() {
    renderOccupancyKpis();
    renderEnvironment();
    renderOccupancyHistory();
}

// ---------- Loading ----------

function cancelOccupancyRequest() {
    const request = occupancyModule.request;
    if (!request) return;
    occupancyModule.request = null;
    if (request.controller) request.controller.abort();
}

function clearLoadedOccupancy() {
    occupancyModule.loadedDeviceId = null;
    occupancyModule.lastSuccessAt = null;
    occupancyModule.history = null;
    occupancyModule.historyError = null;
    occupancyModule.environment = null;
    occupancyModule.environmentError = null;
}

function describeLoadedOccupancy(deviceId) {
    const history = currentOccupancy();
    const environment = currentEnvironment();
    const latest = history && history.view.latest;
    const reading = environment && environment.reading;
    if (!latest && !reading) {
        return { state: "empty", message: `No predictions or sensor readings are stored for ${deviceId}.`, source: null };
    }
    if (!latest) {
        return {
            state: "empty",
            message: `No occupancy predictions are stored for ${deviceId}; only a sensor reading is shown.`,
            source: reading.source
        };
    }
    const age = formatRecordAge(recordAgeSeconds(latest.time, history.view.end));
    const when = `${formatRecordTime(latest.time)} (${age} before the request)`;
    if (!isRecent(latest.time, history.view.end)) {
        return {
            state: "stale",
            message: `No recent readings for ${deviceId}. Latest prediction: ${when}. It is not the room's current state.`,
            source: latest.source
        };
    }
    return { state: "ready", message: `Occupancy data received for ${deviceId}. Latest prediction: ${when}.`, source: latest.source };
}

function showOccupancyFailure(message, request, errors) {
    const selected = energyAnalytics.selectedDeviceId;
    occupancyModule.needsRefresh = true;
    // Results from an earlier load stay visible, marked as out of date;
    // without an earlier result, each part says why.
    let kept = false;
    [["history", "historyError"], ["environment", "environmentError"]].forEach(([name, errorName]) => {
        if (request.received[name]) return;
        const shown = occupancyModule[name];
        if (shown && shown.deviceId === selected) {
            shown.outdated = true;
            kept = true;
        } else if (errors[name] && selected) {
            occupancyModule[errorName] = { deviceId: selected, message: describeOccupancyError(errors[name], selected) };
        }
    });
    const anyShown = Boolean(currentOccupancy() || currentEnvironment());
    if (kept) {
        setOccupancyStatus("stale", `${message} Values marked out of date are from an earlier update.`);
    } else {
        setOccupancyStatus("error", message);
    }
    if (!anyShown) setOccupancySource(undefined);
    if (request.manual) showNotification(`Refresh failed: ${message}`, "error");
}

// discover: reload the device list first (first visit and Refresh).
async function loadOccupancy(discover, manual = false) {
    if (!occupancyViewActive()) return;
    cancelOccupancyRequest();

    const request = {
        kind: discover ? "devices" : "occupancy",
        manual,
        received: {},
        controller: typeof AbortController === "function" ? new AbortController() : null
    };
    const signal = request.controller ? request.controller.signal : undefined;
    occupancyModule.request = request;
    occupancyModule.needsRefresh = false;
    updateOccupancyControls();

    let note = "";
    try {
        if (discover) {
            setOccupancyStatus("loading", "Loading registered devices...");
            const body = await fetchEnergyApi("/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal);
            if (occupancyModule.request !== request) return;
            const list = validateDeviceList(body);
            if (!list) throw new EnergyRequestError("malformed");
            note = applyDeviceList(list);
            if (!energyAnalytics.selectedDeviceId) {
                setOccupancyStatus("empty",
                    "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
                setOccupancySource(undefined);
                return;
            }
            request.kind = "occupancy";
            updateOccupancyControls();
        }

        const deviceId = energyAnalytics.selectedDeviceId;
        setOccupancyStatus("loading", `Loading occupancy data for ${deviceId}...`);
        renderOccupancyData();
        const { data, failures } = await loadDeviceOccupancy(deviceId, signal);
        if (occupancyModule.request !== request) return;

        // Each part needs only its own response: one failing does not
        // remove the other.
        if (data.history) {
            occupancyModule.history = {
                deviceId, body: data.history, view: buildOccupancyView(data.history), receivedAt: new Date(), outdated: false
            };
            occupancyModule.historyError = null;
            request.received.history = true;
        }
        if (data.environment) {
            const item = data.environment.items[0];
            occupancyModule.environment = {
                deviceId, body: data.environment, reading: item ? readEnvironmentReading(item) : null,
                receivedAt: new Date(), outdated: false
            };
            occupancyModule.environmentError = null;
            request.received.environment = true;
        }
        if (failures.length > 0) {
            const errorOf = name => {
                const failure = failures.find(item => item.name === name);
                return failure ? failure.error : null;
            };
            if (data.history || data.environment) setOccupancySource(describeLoadedOccupancy(deviceId).source);
            showOccupancyFailure(`${note ? `${note} ` : ""}${describeOccupancyFailures(failures, deviceId)}`, request, {
                history: errorOf("history"),
                environment: errorOf("environment")
            });
            return;
        }
        occupancyModule.loadedDeviceId = deviceId;
        occupancyModule.lastSuccessAt = new Date();
        const loaded = describeLoadedOccupancy(deviceId);
        setOccupancyStatus(loaded.state, `${note ? `${note} ` : ""}${loaded.message}`);
        setOccupancySource(loaded.source);
        if (manual) showNotification(`Occupancy data refreshed for ${deviceId}.`, "success");
    } catch (error) {
        if (occupancyModule.request !== request || isAbortError(error)) return;
        showOccupancyFailure(describeOccupancyError(error, energyAnalytics.selectedDeviceId), request,
            { history: error, environment: error });
    } finally {
        if (occupancyModule.request === request) {
            occupancyModule.request = null;
            updateOccupancyControls();
            renderLastOccupancyUpdate();
            renderOccupancyData();
        }
    }
}

// Runs after every view change (the navigation listener runs first).
function onOccupancyViewChange() {
    if (!occupancyViewActive()) {
        if (occupancyModule.request) {
            // Leaving the view stops its requests; they resume on return.
            cancelOccupancyRequest();
            updateOccupancyControls();
            setOccupancyStatus("idle", "Loading stopped when you left this view. It continues when you return.");
            renderOccupancyData();
        }
        return;
    }
    placeDeviceField("occupancy");
    updateOccupancyControls();
    // A chart received while the view was hidden is drawn now that it has a size.
    renderOccupancyHistory();
    if (occupancyModule.request || occupancyModule.needsRefresh) return;
    if (!energyAnalytics.devices) {
        loadOccupancy(true);
    } else if (!energyAnalytics.selectedDeviceId) {
        setOccupancyStatus("empty",
            "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
    } else if (occupancyModule.loadedDeviceId !== energyAnalytics.selectedDeviceId) {
        loadOccupancy(false);
    }
}

// Called by the shared Device field's handler (onEnergyDeviceChange) after
// selectDevice() has discarded the old device's results: the old values go
// at once, and the new device loads now if this view is shown (otherwise
// when it is next shown).
function onOccupancyDeviceSelected() {
    renderLastOccupancyUpdate();
    setOccupancySource(undefined);
    if (!occupancyViewActive()) {
        setOccupancyStatus("idle", OCCUPANCY_PLACEHOLDERS.status);
    }
    renderOccupancyData();
    loadOccupancy(false);
}

function onOccupancyRefresh() {
    if (occupancyModule.request) return; // one load at a time
    loadOccupancy(true, true);
}

function rememberOccupancyPlaceholders() {
    OCCUPANCY_KPI_IDS.forEach(id => {
        OCCUPANCY_PLACEHOLDERS[id] = document.getElementById(`${id}Meta`).textContent;
    });
    OCCUPANCY_PLACEHOLDERS.status = document.getElementById("occupancyFreshness").textContent.replace(/\s+/g, " ").trim();
    OCCUPANCY_PLACEHOLDERS.environment = document.getElementById("occupancyEnvironmentStatus").textContent.trim();
    OCCUPANCY_PLACEHOLDERS.historyTitle = document.getElementById("occupancyHistoryEmptyTitle").textContent;
    OCCUPANCY_PLACEHOLDERS.historyText = document.getElementById("occupancyHistoryEmptyText").textContent;
}

function initializeOccupancy() {
    rememberOccupancyPlaceholders();
    window.addEventListener("resize", () => {
        if (occupancyViewActive()) renderOccupancyHistory();
    });
    document.getElementById("occupancyRefresh").addEventListener("click", onOccupancyRefresh);
    window.addEventListener("hashchange", onOccupancyViewChange);
    onOccupancyViewChange();
}


// 12. APPLIANCES: STORED FAN AND LED READINGS
//
// Task 15F-I. GET requests only, for the device selected in the shared
// Device field (section 10): the Fan and the LED readings from the
// read-only history endpoint, one request per appliance so that each loads
// (and fails) on its own, and the 24-hour energy summary for the small
// energy line on each card. Requests start when the Appliances view is
// shown, when the device changes and when Refresh is pressed; there is no
// polling. Every response is checked against the backend's schemas
// (backend/api/history_schemas.py, energy_schemas.py) and kept in memory
// only.
//
// Everything shown is a stored reading. The newest reading is the latest
// recorded observation, not the appliance's state now; its age is measured
// against the backend's own end_time. State and power are shown exactly as
// stored: an OFF reading with power above 0 W is shown as both, and a
// missing value is shown as missing, never as OFF or 0 W. Nothing here
// switches an appliance or classifies anomalies.

const APPLIANCE_NAMES = ["Fan", "LED"];
const APPLIANCE_KEYS = { Fan: "Fan", LED: "Led" }; // element id part: apFanCard, apLedCard
// The backend's largest page: the newest 1,000 readings of each appliance.
const APPLIANCE_HISTORY_LIMIT = 1000;
const APPLIANCE_STATES = ["ON", "OFF"];
// The same 60 s rule as section 11 (the backend's maximum gap,
// energy_calculation.DEFAULT_MAX_GAP_SECONDS): a reading is recent when at
// most 60 s older than the backend's answer, and is drawn until the next
// one for at most 60 s. Longer gaps are "no record", never OFF.
const APPLIANCE_RECENT_SECONDS = OCCUPANCY_RECENT_SECONDS;
const APPLIANCE_HOLD_MS = OCCUPANCY_HOLD_MS;
const APPLIANCE_WINDOW_MS = OCCUPANCY_WINDOW_MS;     // at most the last 24 hours
const APPLIANCE_MIN_SPAN_MS = OCCUPANCY_MIN_SPAN_MS; // at least 10 minutes wide
const APPLIANCE_POINTS_UP_TO = 60;                   // dots on each reading up to this many
const APPLIANCE_PART_LABELS = { Fan: "Fan readings", LED: "LED readings", energy: "24-hour energy" };

const applianceModule = {
    loadedDeviceId: null,  // device whose appliance data last loaded completely
    lastSuccessAt: null,   // when this page received that data (browser clock)
    history: { Fan: null, LED: null },      // { deviceId, body, view, receivedAt, outdated }
    historyError: { Fan: null, LED: null }, // { deviceId, message }
    energy: null,          // { deviceId, body, receivedAt, outdated }
    energyError: null,     // { deviceId, message }
    drawn: null,           // { start, end, segments: { Fan, LED } } of the charts on screen
    needsRefresh: false,   // the last load failed: wait for Refresh
    request: null          // the load in progress, if any
};

// ---------- Response checks ----------

function validateApplianceHistory(name) {
    return (body, deviceId) => isHistoryEnvelope(body, deviceId)
        && body.filters.appliance_name === name
        && body.items.length <= APPLIANCE_HISTORY_LIMIT;
}

// One stored reading, or null when it cannot be placed in time or read.
// A missing state or power stays missing (null): never OFF, never 0 W.
function readApplianceRecord(item, name) {
    if (!isPlainObject(item) || !isCount(item.appliance_reading_id) || !isCount(item.reading_id)
        || !isStoredTime(item.received_at) || !isKnownSource(item.source) || item.appliance_name !== name
        || !(item.sequence === undefined || isOptional(item.sequence, isCount))) {
        return null;
    }
    const state = item.state === undefined ? null : item.state;
    const power = item.power_w === undefined ? null : item.power_w;
    if (state !== null && !APPLIANCE_STATES.includes(state)) return null;
    if (power !== null && !(isFiniteNumber(power) && power >= 0)) return null;
    return {
        id: item.appliance_reading_id,
        readingId: item.reading_id,
        time: Date.parse(item.received_at),
        state,
        power,
        source: item.source
    };
}

function buildApplianceView(body, name) {
    const end = Date.parse(body.filters.end_time);
    const seen = new Set();
    const records = [];
    let unreadable = 0;
    let repeated = 0;
    body.items.forEach(item => {
        const record = readApplianceRecord(item, name);
        if (!record) {
            unreadable += 1;
        } else if (seen.has(record.id)) {
            repeated += 1;       // the same reading twice: kept once
        } else {
            seen.add(record.id);
            records.push(record);
        }
    });
    // Oldest first. Equal times keep the backend's order (reading id), so
    // the newest reading is the one the backend lists first.
    records.sort((a, b) => a.time - b.time || a.readingId - b.readingId);
    return {
        end,
        records,
        latest: records.length > 0 ? records[records.length - 1] : null,
        newestUnreadable: body.items.length > 0 && readApplianceRecord(body.items[0], name) === null,
        unreadable,
        repeated,
        returned: body.pagination.returned,
        total: body.pagination.total,
        hasMore: body.pagination.has_more
    };
}

// ---------- Requests ----------

function appliancesViewActive() {
    const view = document.getElementById("appliancesView");
    return Boolean(view) && !view.hidden;
}

// Only the device, the appliance and a page size are sent (no time filter:
// the backend answers up to the time of the request). The energy summary
// uses its own default period, the 24 hours before the request.
async function loadDeviceAppliances(deviceId, signal) {
    const requests = {
        Fan: ["/api/v1/history/appliances", { device_id: deviceId, appliance_name: "Fan", limit: APPLIANCE_HISTORY_LIMIT }, validateApplianceHistory("Fan")],
        LED: ["/api/v1/history/appliances", { device_id: deviceId, appliance_name: "LED", limit: APPLIANCE_HISTORY_LIMIT }, validateApplianceHistory("LED")],
        energy: ["/api/v1/energy/summary", { device_id: deviceId }, validateEnergySummary]
    };
    const names = Object.keys(requests);
    const settled = await Promise.allSettled(names.map(async name => {
        const [path, params, validate] = requests[name];
        const body = await fetchEnergyApi(path, params, signal);
        if (!validate(body, deviceId)) throw new EnergyRequestError("malformed");
        return body;
    }));
    const data = {};
    const failures = [];
    settled.forEach((result, index) => {
        if (result.status === "fulfilled") {
            data[names[index]] = result.value;
        } else if (isAbortError(result.reason)) {
            throw result.reason;
        } else {
            failures.push({ name: names[index], error: result.reason });
        }
    });
    return { data, failures };
}

function describeAppliancesFailures(failures, deviceId) {
    const kinds = new Set(failures.map(failure => failure.error.kind));
    if (failures.length === Object.keys(APPLIANCE_PART_LABELS).length && kinds.size === 1) {
        return describeOccupancyError(failures[0].error, deviceId);
    }
    const parts = failures.map(failure => `${APPLIANCE_PART_LABELS[failure.name]} (${shortEnergyError(failure.error)})`);
    return `Could not load ${parts.join("; ")}. Use Refresh to try again.`;
}

// ---------- Formatting ----------

// Never rounds a positive power down to 0 W.
function formatAppliancePower(watts) {
    return formatSmall(watts, 1);
}

function describeApplianceSource(source) {
    return OCCUPANCY_SOURCES[source];
}

// ---------- Status, controls and the appliance cards ----------

function setAppliancesStatus(state, message) {
    document.getElementById("appliancesStatus").dataset.state = state;
    document.getElementById("appliancesFreshness").textContent = message;
}

// sources: the latest readings' sources; undefined: nothing loaded.
function setAppliancesSource(sources) {
    const chip = document.getElementById("appliancesSource");
    if (sources === undefined) {
        chip.className = "chip chip--muted";
        chip.textContent = "Source: not loaded";
        return;
    }
    const distinct = [...new Set(sources)];
    if (distinct.length === 0) {
        chip.className = "chip chip--muted";
        chip.textContent = "Source: no readings";
        return;
    }
    const source = distinct.length === 1 ? distinct[0] : "mixed";
    chip.className = source === "esp32" ? "chip chip--accent" : "chip chip--demo";
    chip.textContent = `Source: ${ENERGY_SOURCE_LABELS[source]}`;
}

function renderLastAppliancesUpdate() {
    const element = document.getElementById("appliancesLastUpdate");
    const current = applianceModule.lastSuccessAt
        && applianceModule.loadedDeviceId === energyAnalytics.selectedDeviceId;
    element.hidden = !current;
    element.textContent = current
        ? `Last successful update: ${formatClock(applianceModule.lastSuccessAt)} (time this page received the data)`
        : "";
}

function updateAppliancesControls() {
    setButtonBusy(document.getElementById("appliancesRefresh"), Boolean(applianceModule.request), "Loading...");
    updateDeviceSelect();
}

function currentApplianceHistory(name) {
    const shown = applianceModule.history[name];
    return shown && shown.deviceId === energyAnalytics.selectedDeviceId ? shown : null;
}

function currentApplianceEnergy() {
    const shown = applianceModule.energy;
    return shown && shown.deviceId === energyAnalytics.selectedDeviceId ? shown : null;
}

function appliancesLoading() {
    return Boolean(applianceModule.request) && applianceModule.request.kind === "appliances";
}

function setApplianceFacts(key, facts) {
    ["Time", "Age", "Source"].forEach(part => {
        const value = facts[part.toLowerCase()];
        const element = document.getElementById(`ap${key}${part}`);
        if (value instanceof Node) element.replaceChildren(value);
        else if (Array.isArray(value)) element.replaceChildren(...value);
        else element.textContent = value;
    });
}

function setApplianceCardEmpty(name, state, note) {
    const key = APPLIANCE_KEYS[name];
    const card = document.getElementById(`ap${key}Card`);
    card.dataset.state = state;
    delete card.dataset.outdated;
    const pill = document.getElementById(`ap${key}State`);
    pill.dataset.state = "none";
    pill.textContent = DASH_TEXT;
    pill.removeAttribute("aria-label");
    document.getElementById(`ap${key}Power`).textContent = DASH_TEXT;
    document.getElementById(`ap${key}Note`).textContent = note;
    setApplianceFacts(key, { time: DASH_TEXT, age: DASH_TEXT, source: DASH_TEXT });
}

function renderApplianceCard(name) {
    const key = APPLIANCE_KEYS[name];
    const selected = energyAnalytics.selectedDeviceId;
    const current = currentApplianceHistory(name);
    renderApplianceEnergy(name);
    if (!current) {
        const failure = applianceModule.historyError[name];
        if (appliancesLoading()) {
            setApplianceCardEmpty(name, "loading", "Loading...");
        } else if (failure && failure.deviceId === selected) {
            setApplianceCardEmpty(name, "error", `Not available: ${failure.message}`);
        } else {
            setApplianceCardEmpty(name, "empty", APPLIANCE_PLACEHOLDERS.note);
        }
        return;
    }

    const view = current.view;
    const latest = view.latest;
    if (!latest) {
        setApplianceCardEmpty(name, "empty", view.total === 0
            ? `No ${name} readings are stored for this device.`
            : `The stored ${name} readings could not be read.`);
        return;
    }

    const card = document.getElementById(`ap${key}Card`);
    const recent = isRecent(latest.time, view.end);
    const age = formatRecordAge(recordAgeSeconds(latest.time, view.end));
    card.dataset.state = recent ? "ready" : "stale";
    if (current.outdated) card.dataset.outdated = "true";
    else delete card.dataset.outdated;

    const pill = document.getElementById(`ap${key}State`);
    pill.dataset.state = latest.state === null ? "unknown" : latest.state.toLowerCase();
    pill.textContent = latest.state === null ? "State not recorded" : latest.state;
    pill.setAttribute("aria-label", latest.state === null
        ? `${name} state not recorded`
        : `${name} recorded ${latest.state}`);
    document.getElementById(`ap${key}Power`).textContent =
        latest.power === null ? DASH_TEXT : formatAppliancePower(latest.power);

    const notes = [];
    if (current.outdated) {
        notes.push(`Out of date: received at ${formatClock(current.receivedAt)} and could not be refreshed.`);
    }
    notes.push(recent
        ? `Latest recorded reading, ${age} before the request.`
        : `Recorded ${age} before the request: not necessarily the ${name}'s state now.`);
    if (latest.power === null) notes.push("Power was not recorded in this reading.");
    if (latest.state === null) notes.push("The on/off state was not recorded in this reading.");
    if (latest.state === "OFF" && latest.power !== null && latest.power > 0) {
        notes.push(`Recorded OFF with ${formatAppliancePower(latest.power)} W; both values are shown as stored.`);
    }
    if (latest.state === "ON" && latest.power === 0) {
        notes.push("Recorded ON with 0 W; both values are shown as stored.");
    }
    if (view.newestUnreadable) notes.push("The newest stored reading was incomplete; this is the newest complete one.");
    document.getElementById(`ap${key}Note`).textContent = notes.join(" ");

    const source = describeApplianceSource(latest.source);
    setApplianceFacts(key, {
        time: formatRecordTime(latest.time),
        age: [freshnessBadge(recent), ` ${age} before the request`],
        source: [makeElement("span", "ap-source-name", source.name), makeElement("span", "ap-source-note", source.note)]
    });
}

// The card's "Energy, last 24 h" line: the backend's energy summary,
// calculated from the stored power readings (no forecast).
function renderApplianceEnergy(name) {
    const element = document.getElementById(`ap${APPLIANCE_KEYS[name]}Energy`);
    const current = currentApplianceEnergy();
    if (!current) {
        const failure = applianceModule.energyError;
        if (appliancesLoading()) element.textContent = "Loading...";
        else if (failure && failure.deviceId === energyAnalytics.selectedDeviceId) element.textContent = "Not available";
        else element.textContent = DASH_TEXT;
        return;
    }
    const appliance = current.body.appliances[name];
    if (appliance.readings_in_period === 0 || appliance.coverage_percent === null || appliance.measured_seconds === 0) {
        element.textContent = "No readings in the last 24 h";
        return;
    }
    const sources = Object.keys(appliance.energy_wh_by_source);
    const label = appliance.source_label === "mixed" || sources.length > 1
        ? "mixed sources"
        : ENERGY_SOURCE_LABELS[appliance.source_label || sources[0]] || "stored";
    const parts = [
        `${formatSmall(appliance.energy_wh, 1)} Wh`,
        `${formatCoverage(appliance.coverage_percent)} % of the period measured`,
        `from ${label} readings`
    ];
    element.textContent = parts.join(" · ") + (current.outdated ? " (out of date)" : "");
}

function renderAppliancesOutdated() {
    const outdated = [];
    APPLIANCE_NAMES.forEach(name => {
        const shown = currentApplianceHistory(name);
        if (shown && shown.outdated) outdated.push(`${name} readings`);
    });
    const energy = currentApplianceEnergy();
    if (energy && energy.outdated) outdated.push("24-hour energy");
    const element = document.getElementById("appliancesOutdated");
    element.hidden = outdated.length === 0;
    element.textContent = outdated.length === 0 ? ""
        : `Out of date: ${outdated.join(", ")} could not be refreshed; the values shown are from an earlier update.`;
}

// ---------- History charts ----------
//
// Both charts share one time axis. Each reading is drawn from its own time
// until the next reading, for at most APPLIANCE_HOLD_MS; time without a
// reading is "no record" (hatched). Readings at the same time: the later
// one (by reading id) holds, the earlier one has no width but keeps its
// dot. Nothing is interpolated, smoothed or averaged.

// Power axis top: a round number at or above the largest power shown.
function niceWatts(max) {
    if (!(max > 0)) return 1;
    const target = max * 1.1;
    const power = 10 ** Math.floor(Math.log10(target));
    const step = [1, 2, 2.5, 5, 10].find(m => m * power >= target);
    return step * power;
}

// Stretches of one state and source without a gap, and the gaps.
function applianceStretches(segments, start, end) {
    const stretches = [];
    let cursor = start;
    segments.forEach(segment => {
        if (segment.to <= segment.from) return;
        if (segment.from > cursor) stretches.push({ kind: "none", from: cursor, to: segment.from });
        const last = stretches[stretches.length - 1];
        const kind = segment.record.state === null ? "unknown" : segment.record.state;
        if (last && last.kind === kind && last.source === segment.record.source && last.to === segment.from) {
            last.to = segment.to;
        } else {
            stretches.push({ kind, source: segment.record.source, from: segment.from, to: segment.to });
        }
        cursor = Math.max(cursor, segment.to);
    });
    if (end > cursor) stretches.push({ kind: "none", from: cursor, to: end });
    return stretches;
}

function describeApplianceRecords(name, records, gaps) {
    const on = records.filter(record => record.state === "ON").length;
    const off = records.filter(record => record.state === "OFF").length;
    const unknown = records.length - on - off;
    const powers = records.map(record => record.power).filter(power => power !== null);
    const parts = [`${records.length} recorded ${records.length === 1 ? "reading" : "readings"}: ${on} ON and ${off} OFF`];
    if (unknown > 0) parts.push(`${unknown} without a recorded state`);
    if (powers.length > 0) {
        parts.push(`power from ${formatAppliancePower(Math.min(...powers))} to ${formatAppliancePower(Math.max(...powers))} W`);
    }
    if (powers.length < records.length) parts.push(`${records.length - powers.length} without a recorded power`);
    parts.push(`${gaps} ${gaps === 1 ? "stretch has" : "stretches have"} no record`);
    return `${name}: ${parts.join("; ")}.`;
}

function drawApplianceChart(name, records, start, end) {
    const key = APPLIANCE_KEYS[name];
    const canvas = document.getElementById(`ap${key}Chart`);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return null; // hidden view: drawn when shown

    const segments = occupancySegments(records, end);
    const stretches = applianceStretches(segments, start, end);
    const gaps = stretches.filter(stretch => stretch.kind === "none").length;
    const powers = records.map(record => record.power).filter(power => power !== null);
    const top = niceWatts(powers.length > 0 ? Math.max(...powers) : 0);

    const pad = { left: 54, right: 12, top: 12, bottom: 48 };
    const innerWidth = Math.max(width - pad.left - pad.right, 10);
    const innerHeight = Math.max(height - pad.top - pad.bottom, 10);
    const base = pad.top + innerHeight;
    const bandY = base + 8;
    const x = ms => pad.left + ((ms - start) / (end - start)) * innerWidth;
    const y = watts => base - (watts / top) * innerHeight;

    const svgId = `ap${key}Svg`;
    const svg = svgElement("svg", {
        id: svgId, class: `ap-svg ap-svg--${key.toLowerCase()}`, width, height, viewBox: `0 0 ${width} ${height}`,
        role: "img", "aria-labelledby": `${svgId}Title`, "aria-describedby": `${svgId}Desc`
    });
    svg.append(
        svgElement("title", { id: `${svgId}Title` },
            `${name}: recorded power and on/off state, ${formatStoredTime(new Date(start).toISOString())} to ${formatStoredTime(new Date(end).toISOString())}`),
        svgElement("desc", { id: `${svgId}Desc` }, `${describeApplianceRecords(name, records, gaps)} `
            + "The line is the recorded power; the band below shows each recorded state.")
    );
    const defs = svgElement("defs", {});
    const pattern = svgElement("pattern", {
        id: `ap${key}Hatch`, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)"
    });
    pattern.appendChild(svgElement("line", { class: "trend-hatch-line", x1: 0, y1: 0, x2: 0, y2: 6 }));
    defs.appendChild(pattern);
    svg.appendChild(defs);

    // Power axis
    [0, top / 2, top].forEach(tick => {
        svg.appendChild(svgElement("line", { class: "chart-grid", x1: pad.left, x2: pad.left + innerWidth, y1: y(tick), y2: y(tick) }));
        svg.appendChild(svgElement("text", { x: pad.left - 8, y: y(tick) + 4, "text-anchor": "end" }, `${formatNumber(tick, tick < 10 && tick % 1 ? 1 : 0)} W`));
    });
    svg.appendChild(svgElement("line", { class: "ap-axis", x1: pad.left, x2: pad.left + innerWidth, y1: base, y2: base }));

    // State band: hatched where there is no reading.
    svg.appendChild(svgElement("text", { class: "ap-row-label", x: pad.left - 8, y: bandY + 9, "text-anchor": "end" }, "State"));
    const band = svgElement("g", { class: "ap-band" });
    band.appendChild(svgElement("rect", { class: "ap-band--none", fill: `url(#ap${key}Hatch)`, x: pad.left, y: bandY, width: innerWidth, height: 12, rx: 2 }));
    segments.forEach(segment => {
        if (segment.to <= segment.from) return;
        const state = segment.record.state === null ? "unknown" : segment.record.state.toLowerCase();
        band.appendChild(svgElement("rect", {
            class: `ap-band--${state}`, "data-source": segment.record.source,
            x: x(segment.from), y: bandY, width: Math.max(x(segment.to) - x(segment.from), 1), height: 12
        }));
    });
    svg.appendChild(band);

    // Power: each reading's value held until the next (at most
    // APPLIANCE_HOLD_MS); broken where there is no reading or no value.
    // A 0 W reading is drawn on the axis; a missing one is not drawn.
    let path = "";
    let pen = null;
    segments.forEach(segment => {
        const power = segment.record.power;
        if (power === null) {
            pen = null;
            return;
        }
        const x0 = x(segment.from);
        const x1 = Math.max(x(segment.to), x0 + 1);
        const py = y(power);
        path += pen !== null && pen === segment.from ? ` V${py.toFixed(1)}` : ` M${x0.toFixed(1)} ${py.toFixed(1)}`;
        path += ` H${x1.toFixed(1)}`;
        pen = segment.to;
    });
    if (path) svg.appendChild(svgElement("path", { class: `ap-line ap-line--${key.toLowerCase()}`, d: path.trim() }));
    if (records.length <= APPLIANCE_POINTS_UP_TO) {
        records.filter(record => record.power !== null).forEach(record => {
            svg.appendChild(svgElement("circle", {
                class: `ap-point ap-point--${key.toLowerCase()}`, cx: x(record.time), cy: y(record.power), r: 2.5
            }));
        });
    }

    occupancyTimeLabels(start, end, innerWidth).forEach(label => {
        const lx = x(label.at);
        const anchor = lx < pad.left + 18 ? "start" : (lx > pad.left + innerWidth - 18 ? "end" : "middle");
        svg.appendChild(svgElement("line", { class: "ap-tick", x1: lx, x2: lx, y1: bandY + 12, y2: bandY + 16 }));
        svg.appendChild(svgElement("text", { x: lx, y: bandY + 30, "text-anchor": anchor }, label.text));
    });

    const old = document.getElementById(svgId);
    if (old) old.remove();
    document.getElementById(`ap${key}Empty`).hidden = true;
    canvas.appendChild(svg);

    const on = records.filter(record => record.state === "ON").length;
    const off = records.filter(record => record.state === "OFF").length;
    document.getElementById(`ap${key}ChartSummary`).textContent =
        `${records.length} ${records.length === 1 ? "reading" : "readings"} · ${on} ON · ${off} OFF`
        + (powers.length > 0 ? ` · ${formatAppliancePower(Math.min(...powers))}–${formatAppliancePower(Math.max(...powers))} W` : "");
    return { segments, stretches, top };
}

function setApplianceChartEmpty(name, title, text) {
    const key = APPLIANCE_KEYS[name];
    const old = document.getElementById(`ap${key}Svg`);
    if (old) old.remove();
    document.getElementById(`ap${key}Empty`).hidden = false;
    document.getElementById(`ap${key}EmptyTitle`).textContent = title;
    document.getElementById(`ap${key}EmptyText`).textContent = text;
    document.getElementById(`ap${key}ChartSummary`).textContent = "";
}

// Why a chart has nothing to draw, or null when it has readings to draw.
function applianceChartEmptyReason(name, shown, inWindow) {
    const selected = energyAnalytics.selectedDeviceId;
    if (!shown) {
        const failure = applianceModule.historyError[name];
        if (appliancesLoading()) return ["Loading...", `Requesting the newest stored ${name} readings for ${selected}.`];
        if (failure && failure.deviceId === selected) return [`${name} history not available`, failure.message];
        return [APPLIANCE_PLACEHOLDERS[`${name}Title`], APPLIANCE_PLACEHOLDERS[`${name}Text`]];
    }
    const view = shown.view;
    if (view.total === 0) return [`No ${name} readings stored`, `No ${name} readings are stored for ${selected}.`];
    if (view.records.length === 0) {
        return ["The stored readings could not be read", "Every reading in the response was incomplete, so nothing is drawn."];
    }
    if (inWindow.length === 0) {
        return [`No ${name} readings in the last 24 hours`,
            `The latest stored ${name} reading is from ${formatRecordTime(view.latest.time)} `
            + `(${formatRecordAge(recordAgeSeconds(view.latest.time, view.end))} before the request). `
            + "Nothing is drawn for time without readings."];
    }
    return null;
}

function describeApplianceHistory(name, shown, inWindow) {
    const view = shown.view;
    const older = view.records.length - inWindow.length;
    const counts = {};
    inWindow.forEach(record => { counts[record.source] = (counts[record.source] || 0) + 1; });
    const sources = Object.keys(counts).sort()
        .map(source => `${describeApplianceSource(source).name} (${formatNumber(counts[source], 0)})`).join(", ");
    const parts = [];
    if (inWindow.length > 0) {
        parts.push(`${name}: ${formatNumber(inWindow.length, 0)} ${inWindow.length === 1 ? "reading" : "readings"} from `
            + `${formatRecordTime(inWindow[0].time)} to ${formatRecordTime(inWindow[inWindow.length - 1].time)}; source: ${sources}.`);
    } else {
        parts.push(`${name}: no readings in the last 24 hours.`);
    }
    if (view.hasMore) {
        parts.push(`The backend returned the newest ${formatNumber(view.returned, 0)} of ${formatNumber(view.total, 0)} stored; older ones are not shown.`);
    }
    if (older > 0) parts.push(`${older} returned ${older === 1 ? "reading is" : "readings are"} older than 24 hours and not drawn.`);
    if (view.unreadable > 0) {
        parts.push(`${view.unreadable} ${view.unreadable === 1 ? "reading was" : "readings were"} incomplete and ${view.unreadable === 1 ? "is" : "are"} not shown.`);
    }
    if (view.repeated > 0) parts.push(`${view.repeated} repeated ${view.repeated === 1 ? "reading was" : "readings were"} counted once.`);
    return parts.join(" ");
}

function renderAppliancesHistory() {
    const section = document.getElementById("appliancesHistory");
    const outdatedElement = document.getElementById("appliancesHistoryOutdated");
    const shown = {};
    const inWindow = {};
    APPLIANCE_NAMES.forEach(name => {
        shown[name] = currentApplianceHistory(name);
        inWindow[name] = shown[name]
            ? shown[name].view.records.filter(record => record.time >= shown[name].view.end - APPLIANCE_WINDOW_MS
                && record.time <= shown[name].view.end)
            : [];
    });
    const outdated = APPLIANCE_NAMES.filter(name => shown[name] && shown[name].outdated);
    outdatedElement.hidden = outdated.length === 0;
    outdatedElement.textContent = outdated.length === 0 ? ""
        : `Out of date: the ${outdated.join(" and ")} history could not be refreshed; it was received at `
            + `${[...new Set(outdated.map(name => formatClock(shown[name].receivedAt)))].join(" and ")}.`;
    if (outdated.length > 0) section.dataset.outdated = "true";
    else delete section.dataset.outdated;

    // One time axis for both: up to 24 hours before the later answer.
    const loaded = APPLIANCE_NAMES.filter(name => shown[name]);
    const end = loaded.length > 0 ? Math.max(...loaded.map(name => shown[name].view.end)) : null;
    const times = APPLIANCE_NAMES.flatMap(name => inWindow[name].map(record => record.time));
    const start = end === null || times.length === 0 ? null
        : Math.min(Math.max(end - APPLIANCE_WINDOW_MS, Math.min(...times)), end - APPLIANCE_MIN_SPAN_MS);

    const drawn = { start, end, segments: {}, stretches: {} };
    let anyDrawn = false;
    let hidden = false;
    APPLIANCE_NAMES.forEach(name => {
        const reason = applianceChartEmptyReason(name, shown[name], inWindow[name]);
        if (reason) {
            setApplianceChartEmpty(name, ...reason);
            return;
        }
        const result = drawApplianceChart(name, inWindow[name], start, end);
        if (!result) {
            hidden = true;
            return;
        }
        drawn.segments[name] = result.segments;
        drawn.stretches[name] = result.stretches;
        anyDrawn = true;
    });
    if (hidden) return; // drawn when the view is shown
    applianceModule.drawn = anyDrawn ? drawn : null;

    const failed = APPLIANCE_NAMES.some(name => !shown[name] && applianceModule.historyError[name]
        && applianceModule.historyError[name].deviceId === energyAnalytics.selectedDeviceId);
    if (anyDrawn) section.dataset.state = "ready";
    else if (appliancesLoading()) section.dataset.state = "loading";
    else if (failed) section.dataset.state = "error";
    else section.dataset.state = loaded.length > 0 ? "empty" : "idle";
    document.getElementById("appliancesLegend").hidden = !anyDrawn;
    const caption = document.getElementById("appliancesCaption");
    if (loaded.length === 0) {
        caption.hidden = true;
        caption.replaceChildren();
        return;
    }
    const lines = [];
    if (anyDrawn) {
        lines.push(`Times in your browser's time zone, ${describeTimeZone(start, end)}. `
            + `Each reading is drawn until the next one for at most ${APPLIANCE_RECENT_SECONDS} s; longer gaps are `
            + "shown as no record, never as OFF. Nothing is interpolated or averaged; each chart has its own power scale.");
    }
    loaded.forEach(name => lines.push(describeApplianceHistory(name, shown[name], inWindow[name])));
    lines.push(`History received at ${loaded.map(name => `${formatClock(shown[name].receivedAt)} (${name})`).join(", ")}.`);
    caption.replaceChildren(...lines.map(text => makeElement("span", "", text)));
    caption.hidden = false;
}

function renderAppliancesData() {
    APPLIANCE_NAMES.forEach(renderApplianceCard);
    renderAppliancesOutdated();
    renderAppliancesHistory();
}

// ---------- Loading ----------

function cancelAppliancesRequest() {
    const request = applianceModule.request;
    if (!request) return;
    applianceModule.request = null;
    if (request.controller) request.controller.abort();
}

function clearLoadedAppliances() {
    applianceModule.loadedDeviceId = null;
    applianceModule.lastSuccessAt = null;
    applianceModule.history = { Fan: null, LED: null };
    applianceModule.historyError = { Fan: null, LED: null };
    applianceModule.energy = null;
    applianceModule.energyError = null;
    applianceModule.drawn = null;
}

function describeLoadedAppliances(deviceId) {
    const latest = APPLIANCE_NAMES
        .map(name => ({ name, shown: currentApplianceHistory(name) }))
        .filter(item => item.shown && item.shown.view.latest)
        .map(item => ({ name: item.name, record: item.shown.view.latest, end: item.shown.view.end }));
    // Without a readable reading, an appliance either has none stored or
    // has stored readings that could not be read (Task 15F-K: the second
    // is not described as the first).
    const missing = APPLIANCE_NAMES.filter(name => !latest.some(item => item.name === name));
    const unreadable = missing.filter(name => {
        const shown = currentApplianceHistory(name);
        return Boolean(shown) && shown.view.total > 0;
    });
    const absent = missing.filter(name => !unreadable.includes(name));
    const missingText = (absent.length > 0 ? ` No ${absent.join(" or ")} readings are stored.` : "")
        + (unreadable.length > 0 ? ` The stored ${unreadable.join(" and ")} readings could not be read.` : "");
    if (latest.length === 0) {
        if (unreadable.length === 0) {
            return { state: "empty", message: `No Fan or LED readings are stored for ${deviceId}.`, sources: [] };
        }
        return { state: "error", message: `No readable Fan or LED readings for ${deviceId}.${missingText}`, sources: [] };
    }
    const sources = latest.map(item => item.record.source);
    const stale = latest.filter(item => !isRecent(item.record.time, item.end));
    const describe = item => `${item.name} ${formatRecordTime(item.record.time)} (${formatRecordAge(recordAgeSeconds(item.record.time, item.end))} before the request)`;
    if (stale.length > 0) {
        return {
            state: "stale",
            message: `No recent readings for ${stale.map(item => item.name).join(" and ")} on ${deviceId}. `
                + `Latest: ${latest.map(describe).join("; ")}. These are not necessarily the appliances' states now.${missingText}`,
            sources
        };
    }
    return {
        state: "ready",
        message: `Appliance readings received for ${deviceId}. Latest: ${latest.map(describe).join("; ")}.${missingText}`,
        sources
    };
}

function showAppliancesFailure(message, request, errors) {
    const selected = energyAnalytics.selectedDeviceId;
    applianceModule.needsRefresh = true;
    // Results from an earlier load stay visible, marked as out of date;
    // without an earlier result, each part says why.
    let kept = false;
    APPLIANCE_NAMES.forEach(name => {
        if (request.received[name]) return;
        const shown = applianceModule.history[name];
        if (shown && shown.deviceId === selected) {
            shown.outdated = true;
            kept = true;
        } else if (errors[name] && selected) {
            applianceModule.historyError[name] = { deviceId: selected, message: describeOccupancyError(errors[name], selected) };
        }
    });
    if (!request.received.energy) {
        const shown = applianceModule.energy;
        if (shown && shown.deviceId === selected) {
            shown.outdated = true;
            kept = true;
        } else if (errors.energy && selected) {
            applianceModule.energyError = { deviceId: selected, message: describeEnergyError(errors.energy, selected) };
        }
    }
    if (kept) setAppliancesStatus("stale", `${message} Values marked out of date are from an earlier update.`);
    else setAppliancesStatus("error", message);
    const anyShown = APPLIANCE_NAMES.some(name => currentApplianceHistory(name));
    setAppliancesSource(anyShown ? describeLoadedAppliances(selected).sources : undefined);
    if (request.manual) showNotification(`Refresh failed: ${message}`, "error");
}

// discover: reload the device list first (first visit and Refresh).
async function loadAppliances(discover, manual = false) {
    if (!appliancesViewActive()) return;
    cancelAppliancesRequest();

    const request = {
        kind: discover ? "devices" : "appliances",
        manual,
        received: {},
        controller: typeof AbortController === "function" ? new AbortController() : null
    };
    const signal = request.controller ? request.controller.signal : undefined;
    applianceModule.request = request;
    applianceModule.needsRefresh = false;
    updateAppliancesControls();

    let note = "";
    try {
        if (discover) {
            setAppliancesStatus("loading", "Loading registered devices...");
            const body = await fetchEnergyApi("/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal);
            if (applianceModule.request !== request) return;
            const list = validateDeviceList(body);
            if (!list) throw new EnergyRequestError("malformed");
            note = applyDeviceList(list);
            if (!energyAnalytics.selectedDeviceId) {
                setAppliancesStatus("empty",
                    "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
                setAppliancesSource(undefined);
                return;
            }
            request.kind = "appliances";
            updateAppliancesControls();
        }

        const deviceId = energyAnalytics.selectedDeviceId;
        setAppliancesStatus("loading", `Loading Fan and LED readings for ${deviceId}...`);
        renderAppliancesData();
        const { data, failures } = await loadDeviceAppliances(deviceId, signal);
        if (applianceModule.request !== request) return;

        // Each part needs only its own response: one failing does not
        // remove another.
        const receivedAt = new Date();
        APPLIANCE_NAMES.forEach(name => {
            if (!data[name]) return;
            applianceModule.history[name] = {
                deviceId, body: data[name], view: buildApplianceView(data[name], name), receivedAt, outdated: false
            };
            applianceModule.historyError[name] = null;
            request.received[name] = true;
        });
        if (data.energy) {
            applianceModule.energy = { deviceId, body: data.energy, receivedAt, outdated: false };
            applianceModule.energyError = null;
            request.received.energy = true;
        }
        if (failures.length > 0) {
            const errorOf = name => {
                const failure = failures.find(item => item.name === name);
                return failure ? failure.error : null;
            };
            showAppliancesFailure(`${note ? `${note} ` : ""}${describeAppliancesFailures(failures, deviceId)}`, request, {
                Fan: errorOf("Fan"), LED: errorOf("LED"), energy: errorOf("energy")
            });
            return;
        }
        applianceModule.loadedDeviceId = deviceId;
        applianceModule.lastSuccessAt = new Date();
        const loaded = describeLoadedAppliances(deviceId);
        setAppliancesStatus(loaded.state, `${note ? `${note} ` : ""}${loaded.message}`);
        setAppliancesSource(loaded.sources);
        if (manual) showNotification(`Appliance readings refreshed for ${deviceId}.`, "success");
    } catch (error) {
        if (applianceModule.request !== request || isAbortError(error)) return;
        showAppliancesFailure(describeOccupancyError(error, energyAnalytics.selectedDeviceId), request,
            { Fan: error, LED: error, energy: error });
    } finally {
        if (applianceModule.request === request) {
            applianceModule.request = null;
            updateAppliancesControls();
            renderLastAppliancesUpdate();
            renderAppliancesData();
        }
    }
}

// Runs after every view change (the navigation listener runs first).
function onAppliancesViewChange() {
    if (!appliancesViewActive()) {
        if (applianceModule.request) {
            // Leaving the view stops its requests; they resume on return.
            cancelAppliancesRequest();
            updateAppliancesControls();
            setAppliancesStatus("idle", "Loading stopped when you left this view. It continues when you return.");
            renderAppliancesData();
        }
        return;
    }
    placeDeviceField("appliances");
    updateAppliancesControls();
    // Charts received while the view was hidden are drawn now that they have a size.
    renderAppliancesHistory();
    if (applianceModule.request || applianceModule.needsRefresh) return;
    if (!energyAnalytics.devices) {
        loadAppliances(true);
    } else if (!energyAnalytics.selectedDeviceId) {
        setAppliancesStatus("empty",
            "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
    } else if (applianceModule.loadedDeviceId !== energyAnalytics.selectedDeviceId) {
        loadAppliances(false);
    }
}

// Called by the shared Device field's handler (onEnergyDeviceChange) after
// selectDevice() has discarded the old device's results: the old values go
// at once, and the new device loads now if this view is shown (otherwise
// when it is next shown).
function onAppliancesDeviceSelected() {
    renderLastAppliancesUpdate();
    setAppliancesSource(undefined);
    if (!appliancesViewActive()) setAppliancesStatus("idle", APPLIANCE_PLACEHOLDERS.status);
    renderAppliancesData();
    loadAppliances(false);
}

function onAppliancesRefresh() {
    if (applianceModule.request) return; // one load at a time
    loadAppliances(true, true);
}

const APPLIANCE_PLACEHOLDERS = {};

function rememberAppliancePlaceholders() {
    APPLIANCE_PLACEHOLDERS.status = document.getElementById("appliancesFreshness").textContent.replace(/\s+/g, " ").trim();
    APPLIANCE_PLACEHOLDERS.note = document.getElementById("apFanNote").textContent;
    APPLIANCE_NAMES.forEach(name => {
        const key = APPLIANCE_KEYS[name];
        APPLIANCE_PLACEHOLDERS[`${name}Title`] = document.getElementById(`ap${key}EmptyTitle`).textContent;
        APPLIANCE_PLACEHOLDERS[`${name}Text`] = document.getElementById(`ap${key}EmptyText`).textContent;
    });
}

function initializeAppliances() {
    rememberAppliancePlaceholders();
    window.addEventListener("resize", () => {
        if (appliancesViewActive()) renderAppliancesHistory();
    });
    document.getElementById("appliancesRefresh").addEventListener("click", onAppliancesRefresh);
    window.addEventListener("hashchange", onAppliancesViewChange);
    onAppliancesViewChange();
}


// 13. ANOMALY ALERTS: STORED EVENTS AND ACKNOWLEDGEMENT
//
// Task 15F-J. Lists the selected device's stored anomaly events and lets a
// person acknowledge them, through the existing alert endpoints
// (backend/api/alert_schemas.py, backend/services/alert_service.py):
//
//   GET  /api/v1/alerts?device_id&[appliance_name]&[acknowledged]&[end_time]&limit&offset
//        -> { success, filters{device_id, appliance_name, acknowledged,
//             start_time, end_time}, pagination{limit, offset, returned,
//             total, has_more}, items[AlertItem] }, newest first
//   POST /api/v1/alerts/{event_id}/acknowledge   (no body, no query)
//        -> { success, already_acknowledged, alert: AlertItem }
//
// AlertItem: event_id, device_id, appliance_name (Fan|LED), detected_at,
// reading_id, sequence (or null), source, state (ON|OFF), power_w,
// anomaly_score, threshold, severity, status (unacknowledged|acknowledged),
// acknowledged, acknowledged_at (null until acknowledged).
//
// Every value shown comes from those responses: filtering and paging are
// done by the backend, severity is shown as stored (telemetry stores
// "warning"; the database allows info, warning, error, critical), and the
// score is the model's anomaly score (not a probability). Nothing here
// detects anomalies, and an empty list is never described as "safe".
//
// Requests: one load at a time (device list, then the filtered first page
// and the device's counts), one "Load more" page at a time, and one
// acknowledgement per alert at a time. A newer device, filter or refresh
// cancels the older load; a response that arrives anyway is ignored.
// Acknowledgements are never cancelled (the backend may already have
// stored them); their results are applied to the list only if it still
// shows that alert. Refresh is manual: nothing polls.

const ALERT_PAGE_SIZE = 50;
const ALERT_APPLIANCES = ["Fan", "LED"];
const ALERT_STATES = ["ON", "OFF"];
// backend/database.py SEVERITIES: the values the database accepts
const ALERT_SEVERITIES = ["info", "warning", "error", "critical"];
const ALERT_FILTER_LABELS = {
    appliance: { all: "all appliances", Fan: "Fan only", LED: "LED only" },
    status: { all: "all statuses", unacknowledged: "unacknowledged only", acknowledged: "acknowledged only" }
};
// backend/main.py CROSS_SITE_DETAIL (HTTP 403 for a foreign Origin)
const ALERT_CROSS_SITE_DETAIL = "Alerts can only be acknowledged from this computer's dashboard.";

const alertsModule = {
    filters: { appliance: "all", status: "all" },
    list: null,          // the loaded pages for one device and one filter
    listError: null,     // { deviceId, key, message }
    summary: null,       // the device's stored counts
    summaryError: null,  // { deviceId, message }
    loadedDeviceId: null,
    lastSuccessAt: null,
    request: null,       // { kind, manual, received, controller }
    pageRequest: null,   // { list, controller }
    pageError: null,     // { list, message }
    acks: new Map(),     // event id -> { deviceId } while its request is pending
    ackResults: new Map() // event id -> { deviceId, kind: "done"|"already"|"failed", message }
};

function alertsViewActive() {
    const view = document.getElementById("alertsView");
    return Boolean(view) && !view.hidden;
}

function alertFilterKey(filters) {
    return `${filters.appliance}|${filters.status}`;
}

function alertFilterValue(filters) {
    return {
        appliance_name: filters.appliance === "all" ? null : filters.appliance,
        acknowledged: filters.status === "all" ? null : filters.status === "acknowledged"
    };
}

// ---------- Response checks ----------

function isPositiveId(value) {
    return Number.isSafeInteger(value) && value > 0;
}

// One alert, or null when it cannot be shown as a stored event. The
// event, appliance, detection time and acknowledgement must be readable;
// any other missing value stays missing (null), never 0 or OFF.
function readAlert(item, deviceId) {
    if (!isPlainObject(item) || !isPositiveId(item.event_id) || item.device_id !== deviceId
        || !ALERT_APPLIANCES.includes(item.appliance_name) || !isStoredTime(item.detected_at)
        || typeof item.acknowledged !== "boolean"
        || item.status !== (item.acknowledged ? "acknowledged" : "unacknowledged")) {
        return null;
    }
    const acknowledgedAt = item.acknowledged_at === undefined ? null : item.acknowledged_at;
    if (item.acknowledged ? !isStoredTime(acknowledgedAt) : acknowledgedAt !== null) return null;

    const optional = (value, check) => (value === undefined || value === null ? null : (check(value) ? value : undefined));
    const values = {
        readingId: optional(item.reading_id, isPositiveId),
        sequence: optional(item.sequence, value => Number.isSafeInteger(value) && value >= 0),
        source: optional(item.source, value => isText(value) && value.length > 0),
        state: optional(item.state, value => ALERT_STATES.includes(value)),
        power: optional(item.power_w, value => isFiniteNumber(value) && value >= 0),
        score: optional(item.anomaly_score, isFiniteNumber),
        threshold: optional(item.threshold, isFiniteNumber),
        severity: optional(item.severity, value => isText(value) && value.trim().length > 0)
    };
    // A value of the wrong type is not a stored value.
    if (Object.values(values).some(value => value === undefined)) return null;
    return {
        id: item.event_id,
        deviceId,
        appliance: item.appliance_name,
        detectedAt: item.detected_at,
        time: Date.parse(item.detected_at),
        acknowledged: item.acknowledged,
        acknowledgedAt: item.acknowledged ? Date.parse(acknowledgedAt) : null,
        ...values
    };
}

// GET /api/v1/alerts: the envelope must answer exactly the query sent.
function readAlertPage(body, deviceId, filters, offset, limit, endTime) {
    if (!isPlainObject(body) || body.success !== true || !isPlainObject(body.filters)
        || !isPagination(body.pagination) || !Array.isArray(body.items)) {
        return null;
    }
    const expected = alertFilterValue(filters);
    const echo = body.filters;
    const page = body.pagination;
    if (echo.device_id !== deviceId || echo.appliance_name !== expected.appliance_name
        || echo.acknowledged !== expected.acknowledged || !isStoredTime(echo.end_time)
        || (endTime !== null && echo.end_time !== endTime)
        || page.limit !== limit || page.offset !== offset || page.returned !== body.items.length
        || body.items.length > limit || page.total < offset + page.returned
        || page.has_more !== (offset + page.returned < page.total)) {
        return null;
    }
    const records = [];
    let unreadable = 0;
    for (const item of body.items) {
        const record = readAlert(item, deviceId);
        if (record === null) {
            unreadable += 1;
            continue;
        }
        // A readable alert that contradicts the filter is not this answer.
        if ((expected.appliance_name !== null && record.appliance !== expected.appliance_name)
            || (expected.acknowledged !== null && record.acknowledged !== expected.acknowledged)) {
            return null;
        }
        records.push(record);
    }
    return {
        endTime: echo.end_time, records, unreadable,
        offset, returned: page.returned, total: page.total, hasMore: page.has_more
    };
}

function readAcknowledgement(body, eventId, deviceId) {
    if (!isPlainObject(body) || body.success !== true || typeof body.already_acknowledged !== "boolean") {
        return null;
    }
    const record = readAlert(body.alert, deviceId);
    if (!record || record.id !== eventId || !record.acknowledged) return null;
    return { record, already: body.already_acknowledged };
}

// ---------- Requests ----------

function alertQuery(deviceId, filters, offset, limit, endTime) {
    const value = alertFilterValue(filters);
    const params = { device_id: deviceId };
    if (value.appliance_name !== null) params.appliance_name = value.appliance_name;
    if (value.acknowledged !== null) params.acknowledged = String(value.acknowledged);
    if (endTime !== null) params.end_time = endTime;
    params.limit = limit;
    params.offset = offset;
    return params;
}

async function fetchAlertPage(deviceId, filters, offset, endTime, signal, limit = ALERT_PAGE_SIZE) {
    const body = await fetchEnergyApi("/api/v1/alerts", alertQuery(deviceId, filters, offset, limit, endTime), signal);
    const page = readAlertPage(body, deviceId, filters, offset, limit, endTime);
    if (!page) throw new EnergyRequestError("malformed");
    return page;
}

// The device's stored counts, all up to one end time (the first page's
// when it was received): every alert, unacknowledged ones and Fan ones.
// Acknowledged and LED counts are the differences, from the same snapshot.
async function fetchAlertSummary(deviceId, endTime, signal) {
    const count = (filters, upTo) => fetchAlertPage(deviceId, filters, 0, upTo, signal, 1);
    const all = await count({ appliance: "all", status: "all" }, endTime);
    // Without a list end time, the first count's own end time is used.
    const [open, fan] = await Promise.all([
        count({ appliance: "all", status: "unacknowledged" }, all.endTime),
        count({ appliance: "Fan", status: "all" }, all.endTime)
    ]);
    if (open.endTime !== all.endTime || fan.endTime !== all.endTime
        || open.total > all.total || fan.total > all.total) {
        throw new EnergyRequestError("malformed");
    }
    return { endTime: all.endTime, all: all.total, open: open.total, fan: fan.total };
}

// The acknowledgement is the dashboard's only write: a POST with no body,
// no query and no custom header. It is never aborted, because the backend
// may already have stored it.
async function postAlertAcknowledgement(eventId) {
    const sentAt = performance.now();
    let response;
    let text;
    try {
        response = await fetch(`${API_BASE_URL}/api/v1/alerts/${encodeURIComponent(eventId)}/acknowledge`, {
            method: "POST",
            cache: "no-store"
        });
        text = await response.text();
    } catch (error) {
        noteApiReachable(sentAt, false);
        throw new EnergyRequestError("network");
    }
    noteApiReachable(sentAt, true);
    let body;
    try {
        body = JSON.parse(text);
    } catch (error) {
        body = undefined;
    }
    if (!response.ok) {
        const error = energyErrorFromResponse(response.status, body);
        if (response.status === 403 && isPlainObject(body) && isText(body.detail)) error.detail = body.detail;
        throw error;
    }
    if (body === undefined) throw new EnergyRequestError("malformed", response.status);
    return body;
}

// ---------- Messages ----------

function describeAlertsError(error, deviceId) {
    if (error && error.kind === "access_denied") {
        return "Access denied (HTTP 403): the alert endpoints answer only on the computer running the backend.";
    }
    return describeEnergyError(error, deviceId);
}

function describeAcknowledgementError(error, eventId) {
    switch (error && error.kind) {
        case "network":
            return `The backend at ${API_BASE_URL} could not be reached, so the acknowledgement was not confirmed. `
                + "The alert is still shown as unacknowledged; use Refresh to check its stored status.";
        case "access_denied":
            return error.detail === ALERT_CROSS_SITE_DETAIL
                ? "Refused (HTTP 403): alerts can be acknowledged only from this computer's dashboard address."
                : "Access denied (HTTP 403): alerts can be acknowledged only on the computer running the backend.";
        case "not_found":
            return `Alert #${eventId} was not found (HTTP 404). Use Refresh to reload the list.`;
        case "invalid_request":
            return "The backend rejected the request as invalid (HTTP 422); nothing was acknowledged.";
        case "unavailable":
            return "The database is unavailable (HTTP 503); the alert was not acknowledged. Try again later.";
        case "malformed":
            return "The backend's reply was in an unexpected format, so the acknowledgement was not confirmed. "
                + "Use Refresh to check the alert's stored status.";
        case "http":
            return `The backend could not acknowledge the alert (HTTP ${error.status}).`;
        default:
            return "The acknowledgement failed for an unknown reason.";
    }
}

function describeAppliedFilters(filters) {
    return `${ALERT_FILTER_LABELS.appliance[filters.appliance]}, ${ALERT_FILTER_LABELS.status[filters.status]}`;
}

function describeAlertSource(source) {
    if (source === null) return { name: "Not recorded", note: "" };
    return OCCUPANCY_SOURCES[source] || { name: source, note: "Source label as stored by the backend." };
}

function formatAlertNumber(value) {
    return value === null ? DASH_TEXT : formatNumber(value, 4);
}

// ---------- State ----------

function currentAlertList() {
    const list = alertsModule.list;
    return list && list.deviceId === energyAnalytics.selectedDeviceId
        && list.key === alertFilterKey(alertsModule.filters) ? list : null;
}

function currentAlertListError() {
    const error = alertsModule.listError;
    return error && error.deviceId === energyAnalytics.selectedDeviceId
        && error.key === alertFilterKey(alertsModule.filters) ? error : null;
}

function currentAlertSummary() {
    const summary = alertsModule.summary;
    return summary && summary.deviceId === energyAnalytics.selectedDeviceId ? summary : null;
}

function currentAlertSummaryError() {
    const error = alertsModule.summaryError;
    return error && error.deviceId === energyAnalytics.selectedDeviceId ? error : null;
}

function alertsLoading() {
    return Boolean(alertsModule.request);
}

function newAlertList(deviceId, filters, page, receivedAt) {
    const list = {
        deviceId,
        filters: { ...filters },
        key: alertFilterKey(filters),
        endTime: page.endTime,
        records: [],
        ids: new Set(),
        total: page.total,
        hasMore: false,
        nextOffset: 0,
        leftFilter: 0,
        unreadable: 0,
        repeated: 0,
        receivedAt,
        outdated: false
    };
    addAlertPage(list, page);
    return list;
}

// Adds a page newest-first; an alert already listed is counted, not shown twice.
function addAlertPage(list, page) {
    page.records.forEach(record => {
        if (list.ids.has(record.id)) {
            list.repeated += 1;
            return;
        }
        list.ids.add(record.id);
        list.records.push(record);
    });
    list.unreadable += page.unreadable;
    list.total = page.total;
    // An empty page ends the list even if the counts disagree.
    list.hasMore = page.hasMore && page.returned > 0;
    list.nextOffset = page.offset + page.returned;
    list.leftFilter = 0;
}

function clearLoadedAlerts() {
    cancelAlertsPage();
    alertsModule.list = null;
    alertsModule.listError = null;
    alertsModule.summary = null;
    alertsModule.summaryError = null;
    alertsModule.pageError = null;
    alertsModule.loadedDeviceId = null;
    alertsModule.lastSuccessAt = null;
    alertsModule.ackResults.clear();
}

function cancelAlertsRequest() {
    const request = alertsModule.request;
    if (!request) return;
    alertsModule.request = null;
    if (request.controller) request.controller.abort();
}

function cancelAlertsPage() {
    const page = alertsModule.pageRequest;
    if (!page) return;
    alertsModule.pageRequest = null;
    if (page.controller) page.controller.abort();
}

// ---------- Rendering ----------

function setAlertsStatus(state, message) {
    document.getElementById("alertsStatus").dataset.state = state;
    document.getElementById("alertsFreshness").textContent = message;
}

function setAlertsSource(list) {
    const chip = document.getElementById("alertsSource");
    if (!list) {
        chip.className = "chip chip--muted";
        chip.textContent = "Source: not loaded";
        return;
    }
    const sources = [...new Set(list.records.map(record => record.source).filter(source => source !== null))];
    if (sources.length === 0) {
        chip.className = "chip chip--muted";
        chip.textContent = list.records.length === 0 ? "Source: no alerts" : "Source: not recorded";
        return;
    }
    const source = sources.length === 1 ? sources[0] : "mixed";
    chip.className = source === "esp32" ? "chip chip--accent" : "chip chip--demo";
    chip.textContent = `Source: ${ENERGY_SOURCE_LABELS[source] || source}`;
}

function renderLastAlertsUpdate() {
    const element = document.getElementById("alertsLastUpdate");
    const current = alertsModule.lastSuccessAt && alertsModule.loadedDeviceId === energyAnalytics.selectedDeviceId;
    element.hidden = !current;
    element.textContent = current
        ? `Last successful update: ${formatClock(alertsModule.lastSuccessAt)} (time this page received the data)`
        : "";
}

function updateAlertsControls() {
    setButtonBusy(document.getElementById("alertsRefresh"), alertsLoading(), "Loading...");
    const noDevice = !energyAnalytics.selectedDeviceId;
    document.querySelectorAll('#alertsFilters input[type="radio"]').forEach(input => {
        input.disabled = noDevice;
    });
    updateDeviceSelect();
}

function renderAppliedFilters() {
    const element = document.getElementById("alertsApplied");
    const deviceId = energyAnalytics.selectedDeviceId;
    const now = Date.now();
    element.textContent = `Showing: ${describeAppliedFilters(alertsModule.filters)}`
        + `${deviceId ? ` for ${deviceId}` : ""}. Times in your browser's time zone, ${describeTimeZone(now, now)}.`;
}

function renderAlertsSummary() {
    const section = document.getElementById("alertsSummary");
    const note = document.getElementById("alertsSummaryNote");
    const summary = currentAlertSummary();
    const error = currentAlertSummaryError();
    const set = (key, value, meta) => {
        document.getElementById(`alertsCount${key}Value`).textContent = value;
        document.getElementById(`alertsCount${key}Meta`).textContent = meta;
    };
    const notes = [];
    if (summary) {
        const upTo = formatRecordTime(Date.parse(summary.endTime));
        const acknowledged = summary.all - summary.open;
        set("All", formatNumber(summary.all, 0), `Stored up to ${upTo}, Fan and LED, any status.`);
        set("Open", formatNumber(summary.open, 0), `${formatNumber(acknowledged, 0)} acknowledged.`);
        set("Fan", formatNumber(summary.fan, 0), "Stored Fan alerts, any status.");
        set("Led", formatNumber(summary.all - summary.fan, 0), "Stored LED alerts, any status.");
        section.dataset.state = summary.outdated ? "outdated" : "ready";
        if (summary.outdated) notes.push(`Out of date: these counts were received at ${formatClock(summary.receivedAt)} and could not be refreshed.`);
        if (summary.acksSince > 0) {
            notes.push(`${summary.acksSince} ${summary.acksSince === 1 ? "alert was" : "alerts were"} acknowledged here since these counts were loaded; use Refresh to update them.`);
        }
    } else {
        const loading = alertsLoading() && Boolean(energyAnalytics.selectedDeviceId);
        const meta = loading ? "Loading..." : (error ? "Not available." : "");
        set("All", DASH_TEXT, meta || "All Fan and LED alerts stored for the device.");
        set("Open", DASH_TEXT, meta || "Stored alerts not yet reviewed.");
        set("Fan", DASH_TEXT, meta || "Stored for the Fan.");
        set("Led", DASH_TEXT, meta || "Stored for the LED.");
        section.dataset.state = loading ? "loading" : (error ? "error" : "empty");
        if (error && !loading) notes.push(`Counts not available: ${error.message}`);
    }
    note.hidden = notes.length === 0;
    note.textContent = notes.join(" ");
}

function alertFact(label, value, extra) {
    const wrapper = document.createElement("div");
    wrapper.className = "al-fact";
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value;
    if (extra) {
        const small = document.createElement("span");
        small.className = "al-fact-note";
        small.textContent = extra;
        detail.append(" ", small);
    }
    wrapper.append(term, detail);
    return wrapper;
}

function describeScore(record) {
    if (record.score === null || record.threshold === null) return "";
    return record.score >= record.threshold
        ? "At or above the stored threshold."
        : "Below the stored threshold as returned.";
}

function buildAlertRow(record, list) {
    const item = document.createElement("li");
    item.className = "al-item";
    item.dataset.eventId = String(record.id);
    item.dataset.appliance = record.appliance;
    item.dataset.acknowledged = String(record.acknowledged);

    const article = document.createElement("article");
    article.className = `al-row al-row--${record.appliance.toLowerCase()}`;
    article.setAttribute("aria-labelledby", `alertTitle${record.id}`);
    article.tabIndex = -1;

    const head = document.createElement("header");
    head.className = "al-row-head";
    const icon = document.createElement("span");
    icon.className = `al-row-icon al-row-icon--${record.appliance.toLowerCase()}`;
    icon.appendChild(iconNode(record.appliance === "Fan" ? "i-fan" : "i-bulb"));
    const heading = document.createElement("div");
    heading.className = "al-row-heading";
    const title = document.createElement("h4");
    title.id = `alertTitle${record.id}`;
    title.textContent = `${record.appliance} anomaly event`;
    const when = document.createElement("p");
    when.className = "al-row-time";
    const time = document.createElement("time");
    time.dateTime = record.detectedAt;
    time.textContent = `Detected ${formatRecordTime(record.time)}`;
    when.appendChild(time);
    heading.append(title, when);

    const badges = document.createElement("div");
    badges.className = "al-badges";
    const severity = document.createElement("span");
    severity.className = "al-severity";
    severity.dataset.severity = record.severity !== null && ALERT_SEVERITIES.includes(record.severity) ? record.severity : "other";
    severity.textContent = record.severity === null ? "Severity not recorded" : record.severity;
    severity.title = "Severity as stored by the backend";
    const status = document.createElement("span");
    status.className = "al-status";
    status.dataset.status = record.acknowledged ? "acknowledged" : "unacknowledged";
    status.textContent = record.acknowledged ? "Acknowledged" : "Unacknowledged";
    badges.append(severity, status);
    head.append(icon, heading, badges);

    const facts = document.createElement("dl");
    facts.className = "al-facts";
    const source = describeAlertSource(record.source);
    const readingParts = [];
    readingParts.push(record.readingId === null ? "Reading not recorded" : `Reading #${record.readingId}`);
    readingParts.push(record.sequence === null ? "sequence not recorded" : `sequence ${record.sequence}`);
    facts.append(
        alertFact("Recorded power", record.power === null ? "Not recorded" : `${formatNumber(record.power, 1)} W`),
        alertFact("State at detection", record.state === null ? "Not recorded" : record.state),
        alertFact("Anomaly score", formatAlertNumber(record.score), "model score, not a probability"),
        alertFact("Stored threshold", formatAlertNumber(record.threshold), describeScore(record)),
        alertFact("Source", source.name, source.note),
        alertFact("Event and reading", `Event #${record.id} · ${readingParts.join(" · ")}`)
    );

    const foot = document.createElement("footer");
    foot.className = "al-row-foot";
    const ackNote = document.createElement("p");
    ackNote.className = "al-ack-note";
    ackNote.id = `alertAck${record.id}`;
    const pending = alertsModule.acks.has(record.id);
    const result = alertsModule.ackResults.get(record.id);
    const resultHere = result && result.deviceId === list.deviceId ? result : null;
    if (record.acknowledged) {
        ackNote.dataset.state = "acknowledged";
        ackNote.textContent = `Acknowledged ${formatRecordTime(record.acknowledgedAt)}.`;
        if (resultHere && resultHere.kind === "already") {
            ackNote.textContent += " It had already been acknowledged before this request; nothing was changed.";
        }
        if (list.filters.status === "unacknowledged") {
            ackNote.textContent += " It no longer matches the Unacknowledged filter and stays listed until you refresh.";
        }
    } else if (pending) {
        ackNote.dataset.state = "pending";
        ackNote.textContent = "Acknowledging... waiting for the backend.";
    } else if (resultHere && resultHere.kind === "failed") {
        ackNote.dataset.state = "failed";
        ackNote.textContent = `Not acknowledged: ${resultHere.message}`;
    } else {
        ackNote.dataset.state = "open";
        ackNote.textContent = "Not yet acknowledged.";
    }
    ackNote.setAttribute("role", "status");
    foot.appendChild(ackNote);

    if (!record.acknowledged) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "btn btn--secondary al-ack";
        button.dataset.eventId = String(record.id);
        button.dataset.label = "Acknowledge";
        button.setAttribute("aria-describedby", `alertTitle${record.id} alertAck${record.id}`);
        const label = document.createElement("span");
        label.className = "btn-label";
        label.textContent = "Acknowledge";
        button.appendChild(label);
        foot.appendChild(button);
        if (pending) setButtonBusy(button, true, "Acknowledging...");
    }

    article.append(head, facts, foot);
    item.appendChild(article);
    return item;
}

function alertsEmptyReason(list, error) {
    const selected = energyAnalytics.selectedDeviceId;
    if (!selected) {
        return ["No device selected", "Alerts will appear when a device is selected."];
    }
    if (!list) {
        if (alertsLoading()) return ["Loading...", `Requesting stored alerts for ${selected} (${describeAppliedFilters(alertsModule.filters)}).`];
        if (error) return ["Alerts not available", error.message];
        return ["No alerts loaded yet", "Use Refresh to load the stored alerts."];
    }
    if (list.records.length > 0) return null;
    const caveat = "This only means that no stored event matches the query; it does not show that the appliances are working correctly.";
    if (list.unreadable > 0) {
        return ["The returned alerts could not be read", `${list.unreadable} returned ${list.unreadable === 1 ? "alert was" : "alerts were"} incomplete, so nothing is shown. Use Refresh to try again.`];
    }
    const summary = currentAlertSummary();
    const filtered = list.key !== alertFilterKey({ appliance: "all", status: "all" });
    const elsewhere = filtered && summary && summary.all > 0
        ? ` ${formatNumber(summary.all, 0)} ${summary.all === 1 ? "alert is" : "alerts are"} stored for this device in total.`
        : "";
    return ["No anomaly alerts were recorded for this device and filter.", `${caveat}${elsewhere}`];
}

function describeAlertListCount(list) {
    const shown = list.records.length;
    const upTo = formatRecordTime(Date.parse(list.endTime));
    const parts = [];
    if (list.hasMore) {
        parts.push(`Showing ${formatNumber(shown, 0)} of ${formatNumber(list.total, 0)} stored alerts that match, newest first, up to ${upTo}. Older ones are not loaded yet.`);
    } else {
        parts.push(`Showing all ${formatNumber(shown, 0)} stored ${shown === 1 ? "alert" : "alerts"} that match, newest first, up to ${upTo}.`);
    }
    if (list.unreadable > 0) parts.push(`${list.unreadable} returned ${list.unreadable === 1 ? "alert was" : "alerts were"} incomplete and ${list.unreadable === 1 ? "is" : "are"} not shown.`);
    if (list.repeated > 0) parts.push(`${list.repeated} ${list.repeated === 1 ? "alert was" : "alerts were"} returned again on a later page and listed once.`);
    const acknowledged = list.records.filter(record => record.acknowledged).length;
    if (shown > 0 && acknowledged === shown && list.filters.status !== "acknowledged") {
        parts.push("All listed alerts are acknowledged.");
    }
    return parts.join(" ");
}

function renderAlertsList() {
    const card = document.getElementById("alertsListCard");
    const listElement = document.getElementById("alertsList");
    const empty = document.getElementById("alertsEmpty");
    const foot = document.getElementById("alertsListFoot");
    const more = document.getElementById("alertsMore");
    const moreError = document.getElementById("alertsMoreError");
    const outdated = document.getElementById("alertsListOutdated");
    const list = currentAlertList();
    const error = currentAlertListError();

    // Keep the keyboard position across a redraw.
    const active = document.activeElement;
    const focusId = active && listElement.contains(active)
        ? Number(active.closest("[data-event-id]") && active.closest("[data-event-id]").dataset.eventId) : null;

    listElement.replaceChildren(...(list ? list.records.map(record => buildAlertRow(record, list)) : []));
    const reason = alertsEmptyReason(list, error);
    empty.hidden = reason === null;
    if (reason) {
        document.getElementById("alertsEmptyTitle").textContent = reason[0];
        document.getElementById("alertsEmptyText").textContent = reason[1];
    }
    card.dataset.state = list
        ? (list.records.length > 0 ? "ready" : "empty")
        : (alertsLoading() ? "loading" : (error ? "error" : "idle"));

    foot.hidden = !list || list.records.length === 0;
    document.getElementById("alertsCount").textContent = list ? describeAlertListCount(list) : "";
    more.hidden = !list || !list.hasMore;
    const paging = Boolean(alertsModule.pageRequest) && alertsModule.pageRequest.list === list;
    if (list && list.hasMore) {
        setButtonBusy(more, paging, "Loading...");
        if (!paging) {
            const remaining = Math.max(0, list.total - list.records.length);
            more.querySelector(".btn-label").textContent = `Load ${formatNumber(Math.min(ALERT_PAGE_SIZE, remaining), 0)} more`;
            more.disabled = alertsLoading();
        }
    }
    const pageError = alertsModule.pageError && alertsModule.pageError.list === list ? alertsModule.pageError : null;
    moreError.hidden = !pageError;
    moreError.textContent = pageError ? `Could not load more alerts: ${pageError.message}` : "";

    outdated.hidden = !(list && list.outdated);
    outdated.textContent = list && list.outdated
        ? `Out of date: this list was received at ${formatClock(list.receivedAt)} and could not be refreshed.`
        : "";

    if (focusId) {
        const row = listElement.querySelector(`[data-event-id="${focusId}"]`);
        const target = row && (row.querySelector(".al-ack:not([disabled])") || row.querySelector(".al-row"));
        if (target) target.focus();
    }
}

function renderAlertsOutdated() {
    const element = document.getElementById("alertsOutdated");
    const parts = [];
    const list = currentAlertList();
    const summary = currentAlertSummary();
    if (list && list.outdated) parts.push("the alert list");
    if (summary && summary.outdated) parts.push("the counts");
    element.hidden = parts.length === 0;
    element.textContent = parts.length === 0 ? ""
        : `Out of date: ${parts.join(" and ")} could not be refreshed; the values shown are from an earlier update.`;
}

function renderAlertsData() {
    renderAppliedFilters();
    renderAlertsSummary();
    renderAlertsList();
    renderAlertsOutdated();
    renderLastAlertsUpdate();
    updateAlertsControls();
}

// ---------- Loading ----------

function describeLoadedAlerts(deviceId, list) {
    if (list.records.length === 0) {
        return list.key === alertFilterKey({ appliance: "all", status: "all" })
            ? { state: "empty", message: `No anomaly alerts are stored for ${deviceId}.` }
            : { state: "empty", message: `No anomaly alerts were recorded for ${deviceId} with this filter (${describeAppliedFilters(list.filters)}).` };
    }
    const open = list.records.filter(record => !record.acknowledged).length;
    return {
        state: "ready",
        message: `${formatNumber(list.total, 0)} stored ${list.total === 1 ? "alert matches" : "alerts match"} for ${deviceId} `
            + `(${describeAppliedFilters(list.filters)}); ${formatNumber(list.records.length, 0)} loaded, `
            + `${formatNumber(open, 0)} of them unacknowledged.`
    };
}

function showAlertsFailure(message, request) {
    const selected = energyAnalytics.selectedDeviceId;
    let kept = false;
    const list = alertsModule.list;
    if (!request.received.list && list && list.deviceId === selected && list.key === request.key) {
        list.outdated = true;
        kept = true;
    }
    const summary = alertsModule.summary;
    if (request.summary && !request.received.summary && summary && summary.deviceId === selected) {
        summary.outdated = true;
        kept = true;
    }
    if (kept) setAlertsStatus("stale", `${message} Values marked out of date are from an earlier update.`);
    else setAlertsStatus("error", message);
    if (request.manual) showNotification(`Refresh failed: ${message}`, "error");
}

// discover: reload the device list first (first visit and Refresh).
// summary: also reload the device's counts (not needed for a filter change).
async function loadAlerts(discover, manual = false, summary = true) {
    if (!alertsViewActive()) return;
    cancelAlertsRequest();
    cancelAlertsPage();

    const request = {
        kind: discover ? "devices" : "alerts",
        manual,
        summary,
        key: alertFilterKey(alertsModule.filters),
        received: {},
        controller: typeof AbortController === "function" ? new AbortController() : null
    };
    const signal = request.controller ? request.controller.signal : undefined;
    alertsModule.request = request;
    alertsModule.pageError = null;
    updateAlertsControls();

    let note = "";
    try {
        if (discover) {
            setAlertsStatus("loading", "Loading registered devices...");
            const body = await fetchEnergyApi("/api/v1/devices", { limit: DEVICE_LIST_LIMIT }, signal);
            if (alertsModule.request !== request) return;
            const list = validateDeviceList(body);
            if (!list) throw new EnergyRequestError("malformed");
            note = applyDeviceList(list);
            if (!energyAnalytics.selectedDeviceId) {
                setAlertsStatus("empty",
                    "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
                setAlertsSource(null);
                return;
            }
            request.kind = "alerts";
            updateAlertsControls();
        }

        const deviceId = energyAnalytics.selectedDeviceId;
        const filters = { ...alertsModule.filters };
        request.key = alertFilterKey(filters);
        setAlertsStatus("loading", `Loading stored alerts for ${deviceId} (${describeAppliedFilters(filters)})...`);
        renderAlertsData();

        // The list first: its end time is the snapshot the counts use.
        let page = null;
        let listError = null;
        try {
            page = await fetchAlertPage(deviceId, filters, 0, null, signal);
        } catch (error) {
            if (isAbortError(error)) throw error;
            listError = error;
        }
        if (alertsModule.request !== request) return;
        const receivedAt = new Date();
        if (page) {
            alertsModule.list = newAlertList(deviceId, filters, page, receivedAt);
            alertsModule.listError = null;
            request.received.list = true;
        } else {
            alertsModule.listError = { deviceId, key: request.key, message: describeAlertsError(listError, deviceId) };
        }
        renderAlertsData();

        let summaryError = null;
        if (summary) {
            try {
                const counts = await fetchAlertSummary(deviceId, page ? page.endTime : null, signal);
                if (alertsModule.request !== request) return;
                alertsModule.summary = { deviceId, ...counts, receivedAt: new Date(), outdated: false, acksSince: 0 };
                alertsModule.summaryError = null;
                request.received.summary = true;
            } catch (error) {
                if (isAbortError(error)) throw error;
                if (alertsModule.request !== request) return;
                summaryError = error;
                alertsModule.summaryError = { deviceId, message: describeAlertsError(error, deviceId) };
            }
        }

        if (listError || summaryError) {
            const parts = [];
            if (listError) parts.push(`the alert list (${shortEnergyError(listError)})`);
            if (summaryError) parts.push(`the counts (${shortEnergyError(summaryError)})`);
            const same = listError && summaryError && listError.kind === summaryError.kind;
            const message = same || (listError && !summary)
                ? describeAlertsError(listError, deviceId)
                : `Could not load ${parts.join(" or ")}. Use Refresh to try again.`;
            showAlertsFailure(`${note ? `${note} ` : ""}${message}`, request);
            setAlertsSource(currentAlertList());
            return;
        }
        alertsModule.loadedDeviceId = deviceId;
        alertsModule.lastSuccessAt = new Date();
        const loaded = describeLoadedAlerts(deviceId, alertsModule.list);
        setAlertsStatus(loaded.state, `${note ? `${note} ` : ""}${loaded.message}`);
        setAlertsSource(alertsModule.list);
        if (manual) showNotification(`Alerts refreshed for ${deviceId}.`, "success");
    } catch (error) {
        if (alertsModule.request !== request || isAbortError(error)) return;
        // Only the device list can fail here.
        showAlertsFailure(describeAlertsError(error, energyAnalytics.selectedDeviceId), request);
        setAlertsSource(currentAlertList());
    } finally {
        if (alertsModule.request === request) {
            alertsModule.request = null;
            renderAlertsData();
        }
    }
}

async function loadMoreAlerts() {
    if (alertsModule.request || alertsModule.pageRequest) return; // one at a time
    const list = currentAlertList();
    if (!list || !list.hasMore) return;
    const page = { list, controller: typeof AbortController === "function" ? new AbortController() : null };
    alertsModule.pageRequest = page;
    alertsModule.pageError = null;
    renderAlertsList();
    // Alerts acknowledged here under the Unacknowledged filter have left the
    // filtered set, so the next page starts that many places earlier.
    const offset = Math.max(0, list.nextOffset - list.leftFilter);
    try {
        const result = await fetchAlertPage(list.deviceId, list.filters, offset, list.endTime,
            page.controller ? page.controller.signal : undefined);
        if (alertsModule.pageRequest !== page || currentAlertList() !== list) return;
        addAlertPage(list, result);
        setAlertsSource(list);
    } catch (error) {
        if (alertsModule.pageRequest !== page || isAbortError(error)) return;
        alertsModule.pageError = { list, message: describeAlertsError(error, list.deviceId) };
    } finally {
        if (alertsModule.pageRequest === page) {
            alertsModule.pageRequest = null;
            renderAlertsList();
        }
    }
}

// ---------- Acknowledgement ----------

async function acknowledgeAlert(eventId) {
    if (alertsModule.acks.has(eventId)) return; // already waiting for this alert
    const list = currentAlertList();
    const record = list && list.records.find(item => item.id === eventId);
    if (!record || record.acknowledged) return;
    const deviceId = list.deviceId;
    alertsModule.acks.set(eventId, { deviceId });
    alertsModule.ackResults.delete(eventId);
    renderAlertsList();

    let outcome;
    try {
        const body = await postAlertAcknowledgement(eventId);
        const result = readAcknowledgement(body, eventId, deviceId);
        if (!result) throw new EnergyRequestError("malformed");
        outcome = { ok: true, ...result };
    } catch (error) {
        outcome = { ok: false, message: describeAcknowledgementError(error, eventId) };
    }
    alertsModule.acks.delete(eventId);
    applyAcknowledgement(eventId, deviceId, outcome);
}

// Applies a confirmed result to every loaded copy of the alert (only the
// backend's returned alert is used); a failure changes no alert.
function applyAcknowledgement(eventId, deviceId, outcome) {
    const list = alertsModule.list;
    const index = list && list.deviceId === deviceId ? list.records.findIndex(item => item.id === eventId) : -1;
    const shown = index >= 0 && list === currentAlertList() && alertsViewActive();
    if (outcome.ok) {
        if (index >= 0) {
            const wasOpen = !list.records[index].acknowledged;
            list.records[index] = outcome.record;
            if (wasOpen && list.filters.status === "unacknowledged") list.leftFilter += 1;
        }
        const summary = alertsModule.summary;
        if (summary && summary.deviceId === deviceId) summary.acksSince += 1;
        alertsModule.ackResults.set(eventId, { deviceId, kind: outcome.already ? "already" : "done" });
        const when = formatRecordTime(outcome.record.acknowledgedAt);
        showNotification(outcome.already
            ? `Alert #${eventId} (${deviceId}) had already been acknowledged at ${when}; nothing was changed.`
            : `Alert #${eventId} (${deviceId}) acknowledged at ${when}.`, "success");
    } else {
        alertsModule.ackResults.set(eventId, { deviceId, kind: "failed", message: outcome.message });
        if (!shown) showNotification(`Alert #${eventId} (${deviceId}) was not acknowledged: ${outcome.message}`, "error");
    }
    renderAlertsData();
}

// ---------- Events ----------

function onAlertsListClick(event) {
    const button = event.target.closest(".al-ack");
    if (!button || button.disabled) return;
    acknowledgeAlert(Number(button.dataset.eventId));
}

function readAlertFilters() {
    const checked = name => {
        const input = document.querySelector(`#alertsFilters input[name="${name}"]:checked`);
        return input ? input.value : "all";
    };
    const appliance = checked("alertsAppliance");
    const status = checked("alertsStatusFilter");
    return {
        appliance: ["all", ...ALERT_APPLIANCES].includes(appliance) ? appliance : "all",
        status: ["all", "unacknowledged", "acknowledged"].includes(status) ? status : "all"
    };
}

// A new filter hides the old filter's rows at once and asks the backend
// for the first page of the new one; the counts stay (they do not depend
// on the filter).
function onAlertsFilterChange() {
    const filters = readAlertFilters();
    if (alertFilterKey(filters) === alertFilterKey(alertsModule.filters)) return;
    alertsModule.filters = filters;
    cancelAlertsPage();
    alertsModule.list = null;
    alertsModule.listError = null;
    alertsModule.pageError = null;
    if (!energyAnalytics.selectedDeviceId) {
        renderAlertsData();
        return;
    }
    const needSummary = !currentAlertSummary() || currentAlertSummary().outdated;
    renderAlertsData();
    loadAlerts(!energyAnalytics.devices, false, needSummary);
}

// Runs after every view change (the navigation listener runs first).
function onAlertsViewChange() {
    if (!alertsViewActive()) {
        if (alertsModule.request || alertsModule.pageRequest) {
            // Leaving the view stops its loads (never an acknowledgement);
            // a load that did not finish resumes on return.
            cancelAlertsRequest();
            cancelAlertsPage();
            updateAlertsControls();
            setAlertsStatus("idle", "Loading stopped when you left this view. It continues when you return.");
            renderAlertsData();
        }
        return;
    }
    placeDeviceField("alerts");
    renderAlertsData();
    if (alertsModule.request) return;
    if (!energyAnalytics.devices) {
        loadAlerts(true);
    } else if (!energyAnalytics.selectedDeviceId) {
        setAlertsStatus("empty",
            "No devices are registered yet. A device appears here after its first telemetry reading is stored.");
    } else {
        // A failed load is not retried by itself: Refresh does that.
        const needList = !currentAlertList() && !currentAlertListError();
        const needSummary = !currentAlertSummary() && !currentAlertSummaryError();
        if (needList || needSummary) loadAlerts(false, false, !currentAlertSummary());
    }
}

// Called by the shared Device field's handler after selectDevice() has
// discarded the old device's alerts: they go at once, and the new device
// loads now if this view is shown (otherwise when it is next shown).
function onAlertsDeviceSelected() {
    cancelAlertsPage();
    setAlertsSource(null);
    if (!alertsViewActive()) setAlertsStatus("idle", ALERT_PLACEHOLDERS.status);
    renderAlertsData();
    loadAlerts(false);
}

function onAlertsRefresh() {
    if (alertsModule.request) return; // one load at a time
    loadAlerts(true, true);
}

const ALERT_PLACEHOLDERS = {};

function initializeAlerts() {
    ALERT_PLACEHOLDERS.status = document.getElementById("alertsFreshness").textContent.replace(/\s+/g, " ").trim();
    document.getElementById("alertsRefresh").addEventListener("click", onAlertsRefresh);
    document.getElementById("alertsMore").addEventListener("click", loadMoreAlerts);
    document.getElementById("alertsList").addEventListener("click", onAlertsListClick);
    document.getElementById("alertsFilters").addEventListener("change", onAlertsFilterChange);
    window.addEventListener("hashchange", onAlertsViewChange);
    onAlertsViewChange();
}


// 14. INITIALIZE APPLICATION

document.addEventListener("DOMContentLoaded", function () {

    updateCurrentDate();
    initializeNavigation();
    initializeEnergyAnalytics();
    initializeOccupancy();
    initializeAppliances();
    initializeAlerts();
    renderOccupancyInputs();
    renderEnergyChart();

    document.getElementById("occupancyDemoButton").addEventListener("click", runOccupancyDemo);
    document.getElementById("energyDemoButton").addEventListener("click", runEnergyDemo);
    document.getElementById("anomalyDemoButton").addEventListener("click", runAnomalyDemo);
    document.getElementById("runAllButton").addEventListener("click", runAllDemos);

    if ("ResizeObserver" in window) {
        new ResizeObserver(() => renderEnergyChart())
            .observe(document.getElementById("energyChart"));
    } else {
        window.addEventListener("resize", renderEnergyChart);
    }

    checkApiHealth();

    console.log("Green Smart Home frontend initialized.");
});
