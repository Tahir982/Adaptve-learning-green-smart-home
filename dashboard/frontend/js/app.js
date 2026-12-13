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


// 10. INITIALIZE APPLICATION

document.addEventListener("DOMContentLoaded", function () {

    updateCurrentDate();
    initializeNavigation();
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
