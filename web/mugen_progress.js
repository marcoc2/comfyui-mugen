import { app } from "../../scripts/app.js";

function getWidget(node, name) {
    return node.widgets?.find((w) => w.name === name);
}

// Two states only: a sprite is "done" once *any* processing (upscale or RIFE)
// has been committed for it; otherwise it's pending. No special RIFE category.
function colorFor(s) {
    return s.done ? "#4caf50" : "#4a4a4a";
}

let _lastData = null; // cache so a resize can redraw without refetching

// Pick a column count so equal cells stay as square as possible for this canvas.
function gridCols(n, W, H) {
    const aspect = W / Math.max(1, H);
    let cols = Math.max(1, Math.round(Math.sqrt(n * aspect)));
    cols = Math.min(cols, n);
    // nudge so the last row isn't almost empty
    while (cols > 1 && Math.ceil(n / (cols - 1)) === Math.ceil(n / cols)) cols--;
    return cols;
}

function renderTreemap(canvas, sprites) {
    // Equal-size cells (one box per sprite), in device pixels so it stays crisp
    // on HiDPI. Far more legible than an area treemap when sprite sizes span 4..800k px.
    const dpr = window.devicePixelRatio || 1;
    const cssW = canvas.clientWidth || 480;
    const cssH = canvas.clientHeight || 420;
    const W = (canvas.width = Math.max(1, Math.round(cssW * dpr)));
    const H = (canvas.height = Math.max(1, Math.round(cssH * dpr)));
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, W, H);
    if (cssW < 2 || cssH < 2 || !sprites.length) return;

    // Grid-line backdrop shows through the `gap` seams between cells.
    const gap = Math.max(1, Math.floor(dpr));
    ctx.fillStyle = "#181818";
    ctx.fillRect(0, 0, W, H);

    const n = sprites.length;
    const cols = gridCols(n, W, H);
    const rows = Math.ceil(n / cols);
    for (let k = 0; k < n; k++) {
        const c = k % cols, r = (k / cols) | 0;
        // Snap each cell's edges to whole device pixels from the ideal grid lines,
        // so columns/rows stay aligned and seams are exactly `gap` px.
        const x0 = Math.round((c * W) / cols), x1 = Math.round(((c + 1) * W) / cols);
        const y0 = Math.round((r * H) / rows), y1 = Math.round(((r + 1) * H) / rows);
        ctx.fillStyle = colorFor(sprites[k]);
        ctx.fillRect(x0, y0, Math.max(1, x1 - x0 - gap), Math.max(1, y1 - y0 - gap));
    }
}

async function drawProgress(node, canvas, header) {
    const character = getWidget(node, "character")?.value ?? "";
    const work_dir = getWidget(node, "work_dir")?.value ?? "";
    const def_override = getWidget(node, "def_path_override")?.value ?? "";
    header.textContent = "loading…";
    try {
        const p = new URLSearchParams({ character, work_dir, def_override });
        const j = await (await fetch(`/mugen_hd/progress?${p}`)).json();
        if (j.error) { header.textContent = "error: " + j.error; return; }
        header.textContent =
            `${j.done}/${j.total} sprites done` +
            (j.interpolated_actions?.length ? `  •  RIFE: ${j.interpolated_actions.join(",")}` : "");

        // natural sprite order (group, then image) so regions light up in sequence
        _lastData = j.sprites.slice().sort((a, b) => (a.g - b.g) || (a.i - b.i));
        renderTreemap(canvas, _lastData);
        node.setDirtyCanvas?.(true, true);
    } catch (e) {
        header.textContent = "error: " + e;
    }
}

app.registerExtension({
    name: "mugen.hd.progress",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "MugenProgress") return;
        const onCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const ret = onCreated?.apply(this, arguments);
            const node = this;

            const wrap = document.createElement("div");
            wrap.style.display = "flex";
            wrap.style.flexDirection = "column";
            const header = document.createElement("div");
            header.style.fontSize = "11px";
            header.style.opacity = "0.85";
            header.textContent = "(refresh to see progress)";
            const canvas = document.createElement("canvas");
            canvas.style.width = "100%";
            canvas.style.height = "420px";
            canvas.style.display = "block";
            canvas.style.background = "#222";
            canvas.style.border = "1px solid #444";
            wrap.appendChild(header);
            wrap.appendChild(canvas);
            node.addDOMWidget("mugen_treemap", "treemap", wrap, {});

            // Redraw (from cache, no refetch) when the node/canvas is resized,
            // so the device-pixel backing store always matches the on-screen size.
            let raf = 0;
            const ro = new ResizeObserver(() => {
                if (raf) return;
                raf = requestAnimationFrame(() => {
                    raf = 0;
                    if (_lastData) renderTreemap(canvas, _lastData);
                });
            });
            ro.observe(canvas);

            const refresh = () => drawProgress(node, canvas, header);
            node.addWidget("button", "↻ refresh", null, refresh);
            for (const n of ["character", "work_dir"]) {
                const w = getWidget(node, n);
                if (!w) continue;
                const prev = w.callback;
                w.callback = function () { const r = prev?.apply(this, arguments); refresh(); return r; };
            }
            setTimeout(() => {
                const c = getWidget(node, "character")?.value;
                if (c && !String(c).startsWith("<no ")) refresh();
            }, 250);
            return ret;
        };
    },
});
