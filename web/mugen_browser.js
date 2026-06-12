import { app } from "../../scripts/app.js";

function getWidget(node, name) {
    return node.widgets?.find((w) => w.name === name);
}

async function fetchPreview(node, imgEl, infoEl) {
    const character = getWidget(node, "character")?.value ?? "";
    const idxW = getWidget(node, "action_index");
    const idx = idxW?.value ?? 0;
    const work_dir = getWidget(node, "work_dir")?.value ?? "";
    const def_override = getWidget(node, "def_path_override")?.value ?? "";
    infoEl.textContent = "loading…";
    try {
        const params = new URLSearchParams({
            character, action_index: idx, work_dir, def_override,
        });
        const resp = await fetch(`/mugen_hd/action_preview?${params}`);
        const j = await resp.json();
        if (j.error) {
            infoEl.textContent = "error: " + j.error;
            return;
        }
        if (idxW) idxW.value = j.index; // echo the clamped index back
        imgEl.src = j.url + "&_=" + Date.now(); // cache-bust
        infoEl.textContent =
            `#${j.action_id}${j.name ? " " + j.name : ""}  ` +
            `[${j.index + 1}/${j.n_actions}]  ${j.n_frames}f` +
            (j.rife_done ? "  ✓RIFE" : "");
        node.setDirtyCanvas?.(true, true);
    } catch (e) {
        infoEl.textContent = "error: " + e;
    }
}

app.registerExtension({
    name: "mugen.hd.actionbrowser",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "MugenActionBrowser") return;

        const onCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const ret = onCreated?.apply(this, arguments);
            const node = this;

            const wrap = document.createElement("div");
            wrap.style.display = "flex";
            wrap.style.flexDirection = "column";
            wrap.style.alignItems = "center";
            wrap.style.gap = "2px";

            const img = document.createElement("img");
            img.style.maxWidth = "100%";
            img.style.minHeight = "40px";
            img.style.background = "#1e1e1e";
            img.style.imageRendering = "pixelated";

            const info = document.createElement("div");
            info.style.fontSize = "11px";
            info.style.opacity = "0.8";
            info.style.textAlign = "center";
            info.textContent = "(use ◄ ► or ↻ to preview)";

            wrap.appendChild(img);
            wrap.appendChild(info);
            node.addDOMWidget("mugen_preview", "preview", wrap, {});

            const refresh = () => fetchPreview(node, img, info);
            const step = (delta) => {
                const w = getWidget(node, "action_index");
                if (w) w.value = Math.max(0, (Number(w.value) || 0) + delta);
                refresh();
            };
            node.addWidget("button", "◄ prev", null, () => step(-1));
            node.addWidget("button", "next ►", null, () => step(1));

            // Auto-load the preview when the character or the index changes,
            // so navigating (or just picking a char) updates it with no extra click.
            for (const name of ["character", "action_index", "smooth_rife"]) {
                const w = getWidget(node, name);
                if (!w) continue;
                const prev = w.callback;
                w.callback = function () {
                    const r = prev?.apply(this, arguments);
                    refresh();
                    return r;
                };
            }
            // VHS-like: load the first action shortly after the node appears.
            setTimeout(() => {
                const c = getWidget(node, "character")?.value;
                if (c && !String(c).startsWith("<no ")) refresh();
            }, 200);

            return ret;
        };
    },
});
