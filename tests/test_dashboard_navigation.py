"""Task 15F-C tests: dashboard view navigation and the Energy Analytics
view structure.

These are static checks of index.html, app.js and style.css (the project
has no JavaScript test runner). Runtime behaviour (clicks, back and
forward, the mobile drawer) was checked in a browser; see the README.

The Energy Analytics view is structure only: it must contain no energy
values, chart data, requests or automatic refresh until the API
integration task.
"""

import hashlib
import re
from html.parser import HTMLParser

import pytest

from backend.services.anomaly_service import BASE_DIR

FRONTEND = BASE_DIR / "dashboard" / "frontend"
INDEX_HTML = FRONTEND / "index.html"
APP_JS = FRONTEND / "js" / "app.js"
STYLE_CSS = FRONTEND / "css" / "style.css"

ANALYTICS_START = '<div class="view" id="analyticsView" data-view="energy" hidden>'
ANALYTICS_END = "<!-- ============ END ENERGY ANALYTICS VIEW ============ -->"
OVERVIEW_START = '<div class="view" id="overviewView" data-view="overview">'
OVERVIEW_END = "<!-- ============ END OVERVIEW VIEW ============ -->"

# SHA-256 of the Overview markup (from "<!-- Introduction -->" to the end of
# the scope card) as it was at commit f6cb85a, before the view wrapper.
OVERVIEW_MARKUP_SHA256 = (
    "55589ebf169ccd7908b0d4b64319cca0a9ebe15027d77ef046a37b080249845f"
)

# SHA-256 of each Overview demonstration function in app.js at commit
# f6cb85a. Navigation must not change any of them.
DEMO_FUNCTION_SHA256 = {
    "showNotification": "84c85f46378e20741979aa97c355b60443307b2e8c946b08bd4a496eed3d4459",
    "formatErrorDetail": "c3995e6daad540a43e3928d102929a9c06eb9ddf47db3788f197d71638d68c14",
    "postPrediction": "cc6ebd00844e5864b05c3743c73f2750e54deb3160e6a964dc4304613b1c8182",
    "setButtonBusy": "f699b9d5965b9589d73819119f07913885d2e7447118a432ef9b45695bb9cda2",
    "setCardState": "88fce73ef77bd42b64437f6d0d80f5e68dd6436f98af3db645399f2742d5d8ae",
    "showCardError": "c0fcaf872da70a1a761e55902c54c2a0c2ca1c1da555e6c79e731a57f7e34357",
    "hideCardError": "6b171f4a24b4df6196342b868537accd337cf743a01d484276fce39e5145bb72",
    "markUpdated": "c5c876a1c0bf87ced47af0e23245e205e5710305c95ce282218f7688ee19231b",
    "predictAppliance": "24218a92e6950b64e8e231a830f96647d7ae18b796c206028aac14372675b1f4",
    "scorePosition": "635fa7ee3218d227465e68fb2fa8807d2387c1c5c8212d466f343c7fb11c577f",
    "updateApplianceDisplay": "16251f5111edfe43eb3c4b9c782ce973070a7f04b8eeba315264b41bb5da86ee",
    "updateAnomalySummary": "0621df5feeb561f7835964995a2146857f08e5af6aef9dd63f5475be455a284d",
    "runAnomalyDemo": "dc84c2478e73bc045af5b0494d7cb912d7403868510745d7b11db5e0b161d5d4",
    "renderOccupancyInputs": "21816322f5d8eb8710934daafbdc4359cbcd4623b5969a1fcc96c7941ed48728",
    "updateOccupancyDisplay": "10be8391d06cd76a577a44680a39aeeff03f85a9b4c7d1ed1cadfb1443549664",
    "runOccupancyDemo": "5eae5d6fb7bdce6904caf3ea74d7659f37cc6aa5afd4764f9e7e8ebaf85b35e8",
    "describeForecastInterval": "49a9639678ab4df8f038b7600b7d48a317cc21af7d4452e15db68f64ede760ce",
    "niceStep": "d9a5aead15debb268b863432e4f71cb67e1dbf0d8ec3def3539e6bbf9612b08d",
    "svgElement": "1c5126364deaf7785c3470070b822966f61b1e1c0641e7926b1e771c34f2a9be",
    "renderEnergyChart": "6e211580c9f11346fefe039ac3468dc908dca47d77f7697ed3e28598e542de22",
    "updateEnergyDisplay": "7275b009d63e45b2c602585cb01ad5c44c1396f8e18b6fa0081a59ce65231dce",
    "runEnergyDemo": "cfdf6a02a314e3397d38bc0af122bf5e37b3c392872f0253740204130fe25729",
    "runAllDemos": "84723dcfc8ee85b76f58dbaa94e408e39e5cae5a1d226168782ad7f9e52017fc",
}

ANALYTICS_IDS = [
    "analyticsTitle",
    "analyticsToolbar",
    "analyticsDevice",
    "analyticsPeriod",
    "analyticsRefresh",
    "analyticsStatus",
    "analyticsSource",
    "analyticsFreshness",
    "analyticsControlNote",
    "analyticsKpis",
    "kpiCurrentPower",
    "kpiEnergy",   # Task 15F-E: was kpiToday ("Today's energy")
    "kpiSource",   # Task 15F-E: was kpiPeriod ("Period energy")
    "kpiCoverage",
    "analyticsComparison",
    "comparisonFan",
    "comparisonLed",
    "analyticsTrend",
    "analyticsTrendChart",
    "analyticsRecommendations",
    "analyticsRecommendationList",
    "analyticsSavings",
    "analyticsSavingsResult",
    "analyticsUciNote",
]

# Task 15F-E: the period is a rolling 24 hours, not a calendar day.
KPI_LABELS = ["Current power", "Energy, last 24 hours", "Data coverage", "Data source"]


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------

def _read(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


class _Elements(HTMLParser):
    """Collects every start tag as (tag, attributes)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    handle_startendtag = handle_starttag

    def handle_data(self, data):
        self.text.append(data)


def _parse(markup):
    parser = _Elements()
    parser.feed(markup)
    return parser


def _by_id(parser, element_id):
    matches = [attrs for _, attrs in parser.elements if attrs.get("id") == element_id]
    assert len(matches) == 1, f"expected one #{element_id}, found {len(matches)}"
    return matches[0]


def _classes(attrs):
    return (attrs.get("class") or "").split()


def _function_body(source, name):
    match = re.search(r"(async\s+)?function\s+" + name + r"\s*\([^)]*\)\s*\{", source)
    assert match, f"{name} not found in app.js"
    depth, index = 1, match.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(source[index], 0)
        index += 1
    return source[match.start():index]


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture(scope="module")
def html():
    return _read(INDEX_HTML)


@pytest.fixture(scope="module")
def page(html):
    return _parse(html)


@pytest.fixture(scope="module")
def analytics_html(html):
    assert html.count(ANALYTICS_START) == 1
    start = html.index(ANALYTICS_START)
    return html[start:html.index(ANALYTICS_END, start)]


@pytest.fixture(scope="module")
def analytics(analytics_html):
    return _parse(analytics_html)


@pytest.fixture(scope="module")
def app_js():
    return _read(APP_JS)


@pytest.fixture(scope="module")
def navigation_js(app_js):
    start = app_js.index("// 3. NAVIGATION")
    return app_js[start:app_js.index("// 4. NOTIFICATIONS", start)]


# ---------------------------------------------------------------
# Views: Overview is the default
# ---------------------------------------------------------------

def test_overview_view_is_visible_by_default(page):
    overview = _by_id(page, "overviewView")
    assert overview.get("data-view") == "overview"
    assert "hidden" not in overview


def test_energy_view_is_hidden_until_selected(page):
    analytics = _by_id(page, "analyticsView")
    assert analytics.get("data-view") == "energy"
    assert "hidden" in analytics


def test_both_views_are_inside_main(html):
    main_start = html.index('<main class="content" id="main" tabindex="-1">')
    main_end = html.index("</main>", main_start)
    for marker in (OVERVIEW_START, ANALYTICS_START):
        assert main_start < html.index(marker) < main_end


def test_hidden_attribute_wins_over_view_display(page):
    # .view sets display:flex, which would otherwise override [hidden].
    css = _read(STYLE_CSS)
    assert re.search(r"\.view\[hidden\]\s*\{\s*display:\s*none;\s*\}", css)


def test_page_title_has_an_id_for_the_current_view(page):
    assert _by_id(page, "pageTitle")


def test_element_ids_are_unique(page):
    ids = [attrs["id"] for _, attrs in page.elements if "id" in attrs]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    assert duplicates == []


# ---------------------------------------------------------------
# Sidebar entries
# ---------------------------------------------------------------

def _nav_items(page):
    return [
        (tag, attrs) for tag, attrs in page.elements if "nav-item" in _classes(attrs)
    ]


def test_overview_link_is_active_by_default(page):
    links = [a for t, a in _nav_items(page) if a.get("data-view") == "overview"]
    assert len(links) == 1
    link = links[0]
    assert link["href"] == "#overview"
    assert "is-active" in _classes(link)
    assert link.get("aria-current") == "page"


def test_energy_analytics_is_an_enabled_link(page):
    items = [(t, a) for t, a in _nav_items(page) if a.get("data-view") == "energy"]
    assert len(items) == 1
    tag, link = items[0]
    assert tag == "a" and link["href"] == "#energy"
    assert "is-unavailable" not in _classes(link)
    assert "aria-disabled" not in link
    assert "is-active" not in _classes(link)
    assert "aria-current" not in link


def test_occupancy_is_an_enabled_link(page):
    # Task 15F-H: the Occupancy module is enabled.
    items = [(t, a) for t, a in _nav_items(page) if a.get("data-view") == "occupancy"]
    assert len(items) == 1
    tag, link = items[0]
    assert tag == "a" and link["href"] == "#occupancy"
    assert "is-unavailable" not in _classes(link)
    assert "aria-disabled" not in link
    assert "is-active" not in _classes(link)


def test_appliances_is_an_enabled_link(page):
    # Added in Task 15F-I.
    items = [(t, a) for t, a in _nav_items(page) if a.get("data-view") == "appliances"]
    assert len(items) == 1
    tag, link = items[0]
    assert tag == "a" and link["href"] == "#appliances"
    assert "is-unavailable" not in _classes(link)
    assert "aria-disabled" not in link
    assert "is-active" not in _classes(link)


def test_alerts_is_an_enabled_link(page):
    # Added in Task 15F-J.
    items = [(t, a) for t, a in _nav_items(page) if a.get("data-view") == "alerts"]
    assert len(items) == 1
    tag, link = items[0]
    assert tag == "a" and link["href"] == "#alerts"
    assert "is-unavailable" not in _classes(link)
    assert "aria-disabled" not in link
    assert "is-active" not in _classes(link)


def test_only_energy_analytics_and_occupancy_were_enabled(page):
    # Updated in Task 15F-H: Occupancy enabled; Appliances and Anomaly
    # Alerts stay unavailable.
    # Updated in Task 15F-I: Appliances enabled; only Anomaly Alerts stays
    # unavailable.
    # Updated in Task 15F-J: Anomaly Alerts enabled; no module is left
    # unavailable.
    views = sorted(a.get("data-view") for _, a in _nav_items(page) if a.get("data-view"))
    assert views == ["alerts", "appliances", "energy", "occupancy", "overview"]

    unavailable = [(t, a) for t, a in _nav_items(page) if "is-unavailable" in _classes(a)]
    assert sorted(a["data-module"] for _, a in unavailable) == []
    for tag, attrs in unavailable:
        assert tag == "button"
        assert attrs.get("aria-disabled") == "true"
        assert "href" not in attrs and "data-view" not in attrs


def test_energy_entry_has_no_in_development_badge(html):
    # Updated in Task 15F-H: the Occupancy entry lost its badge too.
    # Updated in Task 15F-I: and the Appliances entry; only Anomaly Alerts
    # keeps it.
    # Updated in Task 15F-J: and the Anomaly Alerts entry; no badge is left.
    for view in ("energy", "occupancy", "appliances", "alerts"):
        start = html.index(f'data-view="{view}"')
        entry = html[start:html.index("</a>", start)]
        assert "nav-badge" not in entry
    assert html.count('<span class="nav-badge">In development</span>') == 0


# ---------------------------------------------------------------
# Energy Analytics structure
# ---------------------------------------------------------------

@pytest.mark.parametrize("element_id", ANALYTICS_IDS)
def test_energy_view_contains_section(analytics, element_id):
    assert _by_id(analytics, element_id)


def test_energy_view_uses_semantic_sections(analytics):
    tags = [t for t, _ in analytics.elements]
    assert tags.count("section") >= 6
    assert tags.count("article") >= 6
    assert "h2" in tags and "figure" in tags


def test_kpi_placeholders_are_labelled(analytics_html):
    for label in KPI_LABELS:
        assert f'<span class="kpi-label">{label}</span>' in analytics_html


def test_controls_are_disabled_placeholders(analytics):
    for element_id in ("analyticsDevice", "analyticsPeriod", "analyticsRefresh"):
        assert "disabled" in _by_id(analytics, element_id)


def test_device_select_lists_no_devices(analytics_html):
    start = analytics_html.index('id="analyticsDevice"')
    select = analytics_html[start:analytics_html.index("</select>", start)]
    assert re.findall(r"<option[^>]*>([^<]*)</option>", select) == ["No device loaded"]
    assert 'value=""' in select


def test_placeholders_say_when_data_will_appear(analytics_html):
    text = re.sub(r"\s+", " ", analytics_html)
    assert text.count("when a device is selected and telemetry is available") >= 5
    assert "Telemetry status will appear when a device is selected." in text
    assert "Source: not loaded" in text


def test_no_automatic_control_is_stated(analytics_html):
    text = re.sub(r"\s+", " ", analytics_html)
    assert text.count("No appliance is switched automatically.") == 2


def test_savings_are_labelled_simulated(analytics_html):
    start = analytics_html.index('id="analyticsSavings"')
    savings = re.sub(r"\s+", " ", analytics_html[start:])
    assert "Simulated potential savings" in savings
    assert "Simulated &middot; not measured" in savings
    assert "not a measurement" in savings


def test_uci_forecast_is_described_as_separate(analytics_html):
    start = analytics_html.index('id="analyticsUciNote"')
    note = re.sub(r"\s+", " ", analytics_html[start:analytics_html.index("</p>", start)])
    assert "UCI Appliances Energy dataset" in note
    assert "whole house" in note
    assert "it does not forecast the Fan or LED" in note


# ---------------------------------------------------------------
# No fabricated energy data
# ---------------------------------------------------------------

def test_kpi_values_are_empty_placeholders(analytics_html):
    for value_id in ("kpiCurrentPowerValue", "kpiEnergyValue", "kpiCoverageValue", "kpiSourceValue"):
        match = re.search(rf'<span id="{value_id}">([^<]*)</span>', analytics_html)
        assert match, value_id
        assert match.group(1) == "&mdash;"


def test_kpi_cards_start_empty(analytics):
    for kpi_id in ("kpiCurrentPower", "kpiEnergy", "kpiCoverage", "kpiSource"):
        assert _by_id(analytics, kpi_id).get("data-state") == "empty"


def test_no_numeric_energy_values_in_view(analytics):
    text = " ".join(analytics.text)
    number_with_unit = re.compile(
        r"\d[\d.,]*\s*(?:kWh|Wh|W|%|PKR|Rs)(?![A-Za-z])", re.IGNORECASE
    )
    assert number_with_unit.findall(text) == []
    # The only figure in the view is the period. (Task 15F-D removed the
    # "Last 7 days" choice: a week can exceed the backend's reading limit.)
    # Task 15F-E adds "60 s", the backend's limit for current power.
    assert sorted(set(re.findall(r"\d+", text))) == ["24", "60"]


def test_trend_chart_has_no_drawn_data(analytics_html):
    start = analytics_html.index('id="analyticsTrendChart"')
    end = analytics_html.index("</figure>", start)
    chart = analytics_html[start:end]
    for drawn in ("<path", "<polyline", "<line", "<circle", "<rect", "<canvas"):
        assert drawn not in chart
    assert "No trend data yet" in chart


def test_view_contains_no_drawn_shapes_or_scripts(analytics_html):
    # Icons come from the existing sprite through <use>; nothing is drawn.
    for drawn in ("<path", "<polyline", "<circle", "<rect", "<canvas", "<script"):
        assert drawn not in analytics_html


# ---------------------------------------------------------------
# Navigation code
# ---------------------------------------------------------------

def test_views_are_declared(navigation_js):
    assert re.search(r'overview:\s*\{\s*title:\s*"Overview",\s*viewId:\s*"overviewView"\s*\}', navigation_js)
    assert re.search(r'energy:\s*\{\s*title:\s*"Energy Analytics",\s*viewId:\s*"analyticsView"\s*\}', navigation_js)
    assert 'const DEFAULT_VIEW = "overview";' in navigation_js


def test_unknown_or_empty_hash_falls_back_to_overview(app_js):
    body = _function_body(app_js, "viewFromHash")
    assert 'replace(/^#/, "")' in body
    assert "hasOwnProperty.call(VIEWS, name)" in body
    assert "? name : DEFAULT_VIEW" in body


def test_show_view_toggles_views_and_active_state(app_js):
    body = _function_body(app_js, "showView")
    assert "element.hidden = viewName !== name" in body
    assert 'classList.toggle("is-active", active)' in body
    assert 'setAttribute("aria-current", "page")' in body
    assert 'removeAttribute("aria-current")' in body
    assert 'getElementById("pageTitle").textContent = VIEWS[name].title' in body
    assert "document.title" in body
    assert 'getElementById("main").focus' in body


def test_hash_change_and_initial_load_select_the_view(app_js):
    body = _function_body(app_js, "initializeNavigation")
    compact = re.sub(r"\s+", "", body)
    # hashchange also fires for the browser's back and forward buttons.
    assert 'window.addEventListener("hashchange",()=>{showView(viewFromHash(window.location.hash),true);});' in compact
    # A direct load of index.html#energy shows Energy Analytics.
    assert "showView(viewFromHash(window.location.hash),false);" in compact
    assert "pushState" not in app_js and "replaceState" not in app_js


def test_selecting_a_view_closes_the_drawer(app_js):
    body = _function_body(app_js, "initializeNavigation")
    start = body.index('querySelectorAll(".nav-item[data-view]")')
    handler = body[start:body.index('window.addEventListener("hashchange"', start)]
    assert "closeSidebar(false)" in handler


def test_unfinished_modules_still_show_a_notice(app_js):
    body = _function_body(app_js, "initializeNavigation")
    assert 'querySelectorAll(".nav-item.is-unavailable")' in body
    assert "event.preventDefault()" in body
    assert "module is under development and not available in this prototype." in body


def test_navigation_sends_no_requests(navigation_js):
    for forbidden in ("fetch(", "XMLHttpRequest", "API_BASE_URL", "postPrediction",
                      "setInterval", "setTimeout", "EventSource", "WebSocket"):
        assert forbidden not in navigation_js


# ---------------------------------------------------------------
# No new requests anywhere in app.js
# ---------------------------------------------------------------

def _energy_section(app_js):
    # Updated in Task 15F-H: section 11 is now the Occupancy view.
    start = app_js.index("// 10. ENERGY ANALYTICS")
    return app_js[start:app_js.index("// 11. OCCUPANCY", start)]


def _occupancy_section(app_js):
    # Updated in Task 15F-I: section 12 is now the Appliances view.
    start = app_js.index("// 11. OCCUPANCY")
    return app_js[start:app_js.index("// 12. APPLIANCES", start)]


def _appliances_section(app_js):
    # Added in Task 15F-I.
    # Updated in Task 15F-J: section 13 is now the Anomaly Alerts view.
    start = app_js.index("// 12. APPLIANCES")
    return app_js[start:app_js.index("// 13. ANOMALY ALERTS", start)]


def _alerts_section(app_js):
    # Added in Task 15F-J.
    start = app_js.index("// 13. ANOMALY ALERTS")
    return app_js[start:app_js.index("// 14. INITIALIZE APPLICATION", start)]


def test_app_js_requests_are_unchanged(app_js):
    # Updated in Task 15F-D: one more fetch, the Energy Analytics GET
    # requests (fetchEnergyApi); the health check and the demo POST are
    # unchanged.
    # Updated in Task 15F-J: one more fetch, the alert acknowledgement POST,
    # and only in the Anomaly Alerts section; the demo POST is unchanged.
    assert app_js.count("fetch(") == 4
    assert "fetch(`${API_BASE_URL}/health`)" in app_js
    assert "fetch(`${API_BASE_URL}${path}`, {" in app_js
    assert "fetch(`${API_BASE_URL}${path}?${query}`, {" in _energy_section(app_js)
    alerts = _alerts_section(app_js)
    assert alerts.count("fetch(") == 1
    assert "fetch(`${API_BASE_URL}/api/v1/alerts/${encodeURIComponent(eventId)}/acknowledge`, {" in alerts
    assert app_js.count('method: "POST"') == 2
    assert alerts.count('method: "POST"') == 1
    assert app_js.replace(alerts, "").count('method: "POST"') == 1
    assert app_js.count('method: "GET"') == 1
    assert app_js.count("postPrediction(") == 4  # definition and three demos


def test_app_js_does_not_call_energy_apis(app_js):
    # Updated in Task 15F-D: energy API calls exist, but only in the
    # Energy Analytics section, and nothing streams or polls.
    # Updated in Task 15F-H: the Occupancy section also reads history APIs
    # (GET only, through fetchEnergyApi); the Device field, Refresh button
    # and saved device are still used only by the Energy Analytics section.
    # Updated in Task 15F-I: the Appliances section reads history and the
    # energy summary the same way, under the same restrictions.
    # Updated in Task 15F-J: the Anomaly Alerts section reads alerts the
    # same way, and is the only one that acknowledges them.
    energy = _energy_section(app_js)
    occupancy = _occupancy_section(app_js)
    appliances = _appliances_section(app_js)
    alerts = _alerts_section(app_js)
    outside = (app_js.replace(energy, "").replace(occupancy, "").replace(appliances, "")
               .replace(alerts, ""))
    assert "/api/v1/" not in outside
    for name in ("analyticsDevice", "analyticsRefresh", "localStorage"):
        assert name not in outside
        assert name not in occupancy
        assert name not in appliances
        assert name not in alerts
    for forbidden in ("XMLHttpRequest", "EventSource", "WebSocket", "setInterval",
                      "sendBeacon"):
        assert forbidden not in app_js
    assert "setTimeout" not in energy
    assert "setTimeout" not in occupancy
    assert "setTimeout" not in appliances
    assert "setTimeout" not in alerts


# ---------------------------------------------------------------
# Overview unchanged
# ---------------------------------------------------------------

def test_overview_markup_is_unchanged(html):
    start = html.index(OVERVIEW_START)
    start = html.index("<!-- Introduction -->", start)
    end = html.index(OVERVIEW_END, start)
    end = html.rindex("</div>", start, end)
    assert _sha256(html[start:end].rstrip()) == OVERVIEW_MARKUP_SHA256


@pytest.mark.parametrize("name", sorted(DEMO_FUNCTION_SHA256))
def test_overview_demo_function_is_unchanged(app_js, name):
    assert _sha256(_function_body(app_js, name)) == DEMO_FUNCTION_SHA256[name]


def test_overview_initialisation_is_kept(app_js):
    # 10 before Task 15F-D, 11 before Task 15F-H, 12 before Task 15F-I,
    # 13 before Task 15F-J
    start = app_js.index("// 14. INITIALIZE APPLICATION")
    init = app_js[start:]
    for call in ("updateCurrentDate();", "initializeNavigation();",
                 "initializeEnergyAnalytics();", "initializeOccupancy();",
                 "initializeAppliances();", "initializeAlerts();",
                 "renderOccupancyInputs();",
                 "renderEnergyChart();", "checkApiHealth();",
                 'getElementById("runAllButton").addEventListener("click", runAllDemos)'):
        assert call in init
