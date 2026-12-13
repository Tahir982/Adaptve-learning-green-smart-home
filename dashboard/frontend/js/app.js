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

// Views selected by the URL hash: #overview (default) and #energy.
// Navigation only shows and hides views; it sends no request.
const VIEWS = {
    overview: { title: "Overview", viewId: "overviewView" },
    energy: { title: "Energy Analytics", viewId: "analyticsView" }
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
        throw new EnergyRequestError("network");
    }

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

function updateEnergyControls() {
    const request = energyAnalytics.request;
    const discovering = Boolean(request) && request.kind === "devices";
    setButtonBusy(document.getElementById("analyticsRefresh"), Boolean(request), "Loading...");
    document.getElementById("analyticsDevice").disabled =
        discovering || !energyAnalytics.devices || energyAnalytics.devices.length === 0;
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

    if (selected !== current) clearLoadedEnergy();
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
    energyAnalytics.selectedDeviceId = deviceId;
    clearLoadedEnergy();
    renderLastEnergyUpdate();
    saveEnergyDevice(deviceId);
    renderEnergyData();
    loadEnergyAnalytics(false);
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


// 11. INITIALIZE APPLICATION

document.addEventListener("DOMContentLoaded", function () {

    updateCurrentDate();
    initializeNavigation();
    initializeEnergyAnalytics();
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
