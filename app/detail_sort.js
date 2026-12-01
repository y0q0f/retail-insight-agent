(() => {
    // Streamlit renders column menus outside the dataframe in its shared portal.
    const portal = document.getElementById("portal");
    if (portal && !portal.dataset.retailDetailSort) {
        portal.dataset.retailDetailSort = "true";

        const labels = new Map([
            ["Sort ascending", "升序排序"],
            ["Sort descending", "降序排序"],
        ]);

        function simplifyMenus() {
            for (const menu of portal.querySelectorAll(
                '[data-testid="stDataFrameColumnMenu"] [role="menu"]:not([data-retail-sort])'
            )) {
                menu.dataset.retailSort = "true";
                menu.setAttribute("aria-label", "列排序");
                for (const entry of menu.children) {
                    const label = [...entry.childNodes].find(
                        node => node.nodeType === Node.TEXT_NODE && labels.has(node.textContent.trim())
                    );
                    if (entry.getAttribute("role") === "menuitem" && label) {
                        const text = labels.get(label.textContent.trim());
                        label.textContent = text;
                        entry.setAttribute("aria-label", text);
                    } else {
                        entry.style.display = "none";
                    }
                }
            }
        }

        new MutationObserver(simplifyMenus).observe(portal, {childList: true, subtree: true});
        simplifyMenus();
    }

    function activeFullscreenPlot() {
        return document.querySelector(
            '.st-key-chart_surface [data-testid="stFullScreenFrame"]:has([data-title="Close fullscreen"]) .js-plotly-plot'
        );
    }

    function expandPlotLabels(gd) {
        if (!gd || !window.Plotly || !gd.data?.length) return;
        const trace = gd.data[0];
        if (!trace || trace.type === "pie") return;
        if (!gd.__riCompactLayout) {
            gd.__riCompactLayout = {
                "margin.t": gd.layout?.margin?.t ?? 24,
                "margin.b": gd.layout?.margin?.b ?? 14,
                "margin.l": gd.layout?.margin?.l ?? 14,
                "margin.r": gd.layout?.margin?.r ?? 15,
                "xaxis.tickvals": gd.layout?.xaxis?.tickvals ?? null,
                "xaxis.ticktext": gd.layout?.xaxis?.ticktext ?? null,
                "xaxis.tickangle": gd.layout?.xaxis?.tickangle ?? 0,
                "yaxis.tickvals": gd.layout?.yaxis?.tickvals ?? null,
                "yaxis.ticktext": gd.layout?.yaxis?.ticktext ?? null,
            };
        }
        if (gd.dataset.riLabelsExpanded === "true") return;
        gd.dataset.riLabelsExpanded = "true";
        if (trace.orientation === "h") {
            const full = (trace.y || []).map((v) => String(v));
            const pretty = full.map((v) => v.replaceAll("_", " "));
            window.Plotly.relayout(gd, {
                "yaxis.tickvals": full,
                "yaxis.ticktext": pretty,
                "margin.l": 210,
                "margin.t": 64,
                "margin.r": 32,
                "margin.b": 40,
            });
        } else {
            const full = (trace.x || []).map((v) => String(v));
            const pretty = full.map((v) => v.replaceAll("_", " "));
            const angled = full.length > 7 || pretty.some((v) => v.length > 14);
            window.Plotly.relayout(gd, {
                "xaxis.tickvals": full,
                "xaxis.ticktext": pretty,
                "xaxis.tickangle": angled ? -28 : 0,
                "margin.b": angled ? 118 : 48,
                "margin.t": 64,
                "margin.l": 56,
                "margin.r": 32,
            });
        }
    }

    function restoreCompactPlotLabels() {
        for (const gd of document.querySelectorAll('.js-plotly-plot[data-ri-labels-expanded="true"]')) {
            delete gd.dataset.riLabelsExpanded;
            if (gd.__riCompactLayout && window.Plotly) {
                window.Plotly.relayout(gd, gd.__riCompactLayout);
            }
        }
    }

    function downloadFullscreenPlot() {
        const gd = activeFullscreenPlot();
        if (gd && window.Plotly?.downloadImage) {
            window.Plotly.downloadImage(gd, {
                format: "png",
                width: 1600,
                height: 900,
                filename: "retailinsight-chart",
            });
            return;
        }
        const dlBtn = document.querySelector(
            '[data-testid="stFullScreenFrame"] [data-title="Download plot as a png"]'
        );
        dlBtn?.click();
    }

    function exitFullscreen() {
        restoreCompactPlotLabels();
        const closeModebar = document.querySelector('[data-title="Close fullscreen"]');
        if (closeModebar) {
            closeModebar.click();
            return;
        }
        const exitToolbar = document.querySelector(
            '[data-testid="stFullScreenFrame"] button[aria-label*="Exit"], [data-testid="stFullScreenFrame"] button[title*="Exit"]'
        );
        if (exitToolbar) {
            exitToolbar.click();
            return;
        }
        document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
    }

    function syncFullscreenState() {
        const closeModebar = document.querySelector('[data-title="Close fullscreen"]');
        const exitToolbar = document.querySelector(
            '[data-testid="stFullScreenFrame"] button[aria-label*="Exit"]'
        );
        const isFs = Boolean(
            closeModebar || exitToolbar || document.body.style.overflow === "hidden"
        );
        let bar = document.getElementById("ri-fs-bar");
        if (isFs) {
            if (!bar) {
                bar = document.createElement("div");
                bar.id = "ri-fs-bar";

                const exitBtn = document.createElement("button");
                exitBtn.id = "ri-fs-exit-btn";
                exitBtn.type = "button";
                exitBtn.textContent = "✕ 退出全屏";
                exitBtn.title = "退出全屏 (Esc)";
                exitBtn.addEventListener("click", (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    exitFullscreen();
                    setTimeout(syncFullscreenState, 60);
                });
                bar.appendChild(exitBtn);
                document.body.appendChild(bar);
            }
            const gd = activeFullscreenPlot();
            if ((closeModebar || gd) && !document.getElementById("ri-fs-download-btn")) {
                const dlBtn = document.createElement("button");
                dlBtn.id = "ri-fs-download-btn";
                dlBtn.type = "button";
                dlBtn.textContent = "下载图片";
                dlBtn.title = "下载 PNG 图表";
                dlBtn.addEventListener("click", (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    downloadFullscreenPlot();
                });
                bar.prepend(dlBtn);
            }
            if (gd) {
                setTimeout(() => expandPlotLabels(activeFullscreenPlot()), 60);
            }
        } else {
            if (bar) bar.remove();
            restoreCompactPlotLabels();
        }
    }

    if (!document.documentElement.dataset.retailChartFullscreen) {
        document.documentElement.dataset.retailChartFullscreen = "true";
        document.addEventListener("click", (event) => {
            const button = event.target?.closest?.('.st-key-chart_controls button');
            if (!button || button.textContent.trim() !== "全屏") return;
            const surface = button.closest(".st-key-chart_surface");
            const modebarBtn = surface?.querySelector('[data-title="Fullscreen"]');
            if (modebarBtn) {
                event.preventDefault();
                event.stopPropagation();
                modebarBtn.click();
                setTimeout(syncFullscreenState, 70);
            }
        }, true);

        new MutationObserver(syncFullscreenState).observe(document.body, {
            attributes: true,
            attributeFilter: ["style"],
            childList: true,
            subtree: true,
        });
    }
    syncFullscreenState();
})();
