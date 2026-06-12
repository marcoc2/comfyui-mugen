import { app } from "../../scripts/app.js";

function getWidget(node, name) {
    return node.widgets?.find((w) => w.name === name);
}

// --- squarified treemap (Bruls et al.) ---
function worstRatio(row, side, sum) {
    const thick = sum / side;
    let worst = 0;
    for (const v of row) {
        const len = v / thick;
        worst = Math.max(worst, Math.max(len / thick, thick / len));
    }
    return worst;
}
function squarify(values, x, y, w, h) {
    const out = [];
    const vals = values.slice();
    let i = 0;
    while (i < vals.length && w > 0.5 && h > 0.5) {
        const vertical = w < h;
        const side = vertical ? w : h;
        let row = [];
        let rowSum = 0;
        let best = Infinity;
        let j = i;
        while (j < vals.length) {
            const cand = rowSum + vals[j];
            const ratio = worstRatio([...row, vals[j]], side, cand);
            if (row.length > 0 && ratio > best) break;
            row.push(vals[j]);
            rowSum = cand;
            best = ratio;
            j++;
        }
        const thick = rowSum / side;
        let off = 0;
        for (const v of row) {
            const len = v / thick;
            if (vertical) out.push([x + off, y, len, thick]), (off += len);
            else out.push([x, y + off, thick, len]), (off += len);
        }
        if (vertical) (y += thick), (h -= thick);
        else (x += thick), (w -= thick);
        i = j;
    }
    return out;
}

function colorFor(s) {
    if (s.rife) return s.done ? "#2196f3" : "#27314d"; // RIFE in-between
    return s.done ? "#4caf50" : "#3a3a3a";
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

        const W = (canvas.width = canvas.clientWidth || 360);
        const H = (canvas.height = canvas.clientHeight || 220);
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, W, H);

        // sort by area desc for a nicer squarified layout
        const sprites = j.sprites.slice().sort((a, b) => b.area - a.area);
        const total = sprites.reduce((s, x) => s + x.area, 0) || 1;
        const scale = (W * H) / total;
        const vals = sprites.map((s) => s.area * scale);
        const rects = squarify(vals, 0, 0, W, H);
        for (let k = 0; k < rects.length; k++) {
            const [x, y, w, h] = rects[k];
            ctx.fillStyle = colorFor(sprites[k]);
            ctx.fillRect(x, y, Math.max(0, w - 0.5), Math.max(0, h - 0.5));
        }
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
            canvas.style.height = "220px";
            canvas.style.background = "#222";
            canvas.style.border = "1px solid #444";
            wrap.appendChild(header);
            wrap.appendChild(canvas);
            node.addDOMWidget("mugen_treemap", "treemap", wrap, {});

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
