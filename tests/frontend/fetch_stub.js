// Test only. Loaded before js/app.js in the copy of the dashboard that
// tests/test_energy_analytics_frontend.py serves to a headless browser.
// It replaces window.fetch with the harness's recorded fake backend and
// reports script errors. The real dashboard never loads this file.
(function () {
    "use strict";
    const harness = window.parent !== window ? window.parent.__harness : null;
    if (!harness) return;

    window.fetch = function (input, init) {
        return harness.fetch(window, String(input), init || {});
    };
    window.addEventListener("error", event => {
        harness.pageError(`error: ${event.message}`);
    });
    window.addEventListener("unhandledrejection", event => {
        const reason = event.reason;
        harness.pageError(`unhandled rejection: ${reason && reason.stack ? reason.stack : reason}`);
    });
})();
