(function () {
    "use strict";

    function initSidebarToggle() {
        var appShell = document.getElementById("appShell");
        var sidebarToggle = document.getElementById("sidebarToggle");
        if (!appShell || !sidebarToggle) {
            return;
        }

        var storageKey = "college_cms.sidebar_collapsed";
        try {
            if (window.innerWidth > 1024 && window.localStorage.getItem(storageKey) === "1") {
                appShell.classList.add("sidebar-collapsed");
            }
        } catch (_err) {
            // Ignore storage errors.
        }

        sidebarToggle.addEventListener("click", function () {
            appShell.classList.toggle("sidebar-collapsed");
            try {
                window.localStorage.setItem(
                    storageKey,
                    appShell.classList.contains("sidebar-collapsed") ? "1" : "0"
                );
            } catch (_err) {
                // Ignore storage errors.
            }
        });
    }

    function initFlashAutoHide() {
        var alerts = document.querySelectorAll("[data-flash-alert]");
        alerts.forEach(function (alertEl, index) {
            window.setTimeout(function () {
                alertEl.classList.add("is-hiding");
                window.setTimeout(function () {
                    if (alertEl.parentNode) {
                        alertEl.parentNode.removeChild(alertEl);
                    }
                }, 380);
            }, 4000 + index * 180);
        });
    }

    function initConfirmDialogs() {
        document.addEventListener("click", function (event) {
            var trigger = event.target.closest("[data-confirm]");
            if (!trigger) {
                return;
            }

            var message = trigger.getAttribute("data-confirm") || "Are you sure you want to continue?";
            if (!window.confirm(message)) {
                event.preventDefault();
                event.stopPropagation();
            }
        });
    }

    function initLoadingStates() {
        document.addEventListener("submit", function (event) {
            var submitter = event.submitter;
            if (submitter && submitter.classList.contains("btn")) {
                submitter.classList.add("is-loading");
                submitter.disabled = true;
                return;
            }

            var form = event.target;
            if (!(form instanceof HTMLFormElement)) {
                return;
            }
            var fallbackBtn = form.querySelector("button[type='submit'].btn");
            if (fallbackBtn) {
                fallbackBtn.classList.add("is-loading");
                fallbackBtn.disabled = true;
            }
        });
    }

    function initCharacterCounters() {
        var inputs = document.querySelectorAll("[data-char-input]");
        inputs.forEach(function (inputEl) {
            var targetId = inputEl.getAttribute("data-char-target");
            if (!targetId) {
                return;
            }
            var targetEl = document.getElementById(targetId);
            if (!targetEl) {
                return;
            }

            var maxLength = Number(inputEl.getAttribute("maxlength") || "0");
            var update = function () {
                var currentLength = inputEl.value.length;
                if (maxLength > 0) {
                    targetEl.textContent = currentLength + " / " + maxLength;
                } else {
                    targetEl.textContent = String(currentLength);
                }
            };

            inputEl.addEventListener("input", update);
            inputEl.addEventListener("change", update);
            update();
        });
    }

    function initNewComplaintHighlight() {
        var highlighted = document.querySelector("[data-newly-created='1']");
        if (!highlighted) {
            return;
        }

        window.requestAnimationFrame(function () {
            highlighted.classList.add("is-highlighted");
            window.setTimeout(function () {
                highlighted.classList.remove("is-highlighted");
            }, 2600);
        });
    }

    function initDashboardCounters() {
        var counters = document.querySelectorAll("[data-counter-target]");
        if (!counters.length) {
            return;
        }
        var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (reduceMotion) {
            return;
        }

        counters.forEach(function (counterEl) {
            var target = Number(counterEl.getAttribute("data-counter-target") || "0");
            if (!Number.isFinite(target) || target < 0 || target > 1000000) {
                return;
            }
            if (target === 0) {
                counterEl.textContent = "0";
                return;
            }

            var duration = 520;
            var startTime = performance.now();
            var step = function (now) {
                var progress = Math.min((now - startTime) / duration, 1);
                var nextValue = Math.floor(progress * target);
                counterEl.textContent = String(nextValue);
                if (progress < 1) {
                    window.requestAnimationFrame(step);
                } else {
                    counterEl.textContent = String(target);
                }
            };
            counterEl.textContent = "0";
            window.requestAnimationFrame(step);
        });
    }

    initSidebarToggle();
    initFlashAutoHide();
    initConfirmDialogs();
    initLoadingStates();
    initCharacterCounters();
    initNewComplaintHighlight();
    initDashboardCounters();
})();
