"""
Interactive, action-by-action MUGEN HD workflow nodes (separate from the spatial
backbone in mugen_hd_nodes.py; that file is unchanged).

Flow:
  [MugenActionBrowser]  navigate actions with an index; shows the original action
        animated INSIDE the node; emits that action's sprites for upscaling.
  ... your ESRGAN/SD workflow ...
  [MugenReviewCommit]   shows the processed action animated INSIDE the node; stages
        the result; only writes it into the work folder + rebuilds the upscaled SFF
        when you flip `commit` (commits the STAGED result, robust to non-determinism).
  [MugenProgress]       reports which actions are already committed.

Previews are produced by our own nodes (animated webp), no VideoHelperSuite needed.
"""

import os
import json
import uuid

import numpy as np
import torch
from PIL import Image

from .mugen_hd_nodes import (
    _PROJ, MUGEN_CHARS_ROOT, _scan_defs, _resolve_def, _output_root,
    _rgba_to_image_mask, _image_mask_to_rgba,
)
import mugen_core as mc
import rife_temporal as rt


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #
def _temp_dir():
    try:
        import folder_paths
        return folder_paths.get_temp_directory()
    except Exception:
        d = os.path.join(_PROJ, "temp")
        os.makedirs(d, exist_ok=True)
        return d


def _preview_webp(pil_frames, durations, maxside=480):
    """Save an animated webp to ComfyUI's temp dir; return a ui.images entry."""
    if not pil_frames:
        return None
    sub = "mugen_hd"
    d = os.path.join(_temp_dir(), sub)
    os.makedirs(d, exist_ok=True)
    fn = f"mugenprev_{uuid.uuid4().hex[:8]}.webp"
    w, h = pil_frames[0].size
    sc = min(1.0, maxside / max(w, h))
    frames = pil_frames
    if sc < 1.0:
        nw, nh = max(1, int(w * sc)), max(1, int(h * sc))
        frames = [f.resize((nw, nh), Image.NEAREST) for f in pil_frames]
    frames = [f.convert("RGBA") for f in frames]
    ms = [max(16, int(dd * 1000.0 / 60.0)) for dd in durations]
    frames[0].save(os.path.join(d, fn), save_all=True, append_images=frames[1:],
                   duration=ms, loop=0, format="WEBP", quality=80)
    return {"filename": fn, "subfolder": sub, "type": "temp"}


def _flip(img, flip):
    f = (flip or "").upper()
    if "H" in f and "V" in f:
        return img.transpose(Image.Transpose.ROTATE_180)
    if "H" in f:
        return img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if "V" in f:
        return img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    return img


def _render_action(bykey, frames, padding=8):
    """Render an action's frames on one aligned canvas from RGBA sprites.
    bykey: {(group,image): {'rgba': PIL, 'axisx': int, 'axisy': int}}.
    Returns (list[PIL RGBA], list[duration])."""
    boxes, valid = [], []
    for fr in frames:
        e = bykey.get((fr["group"], fr["image"])) if fr["group"] != -1 else None
        if e is not None:
            w, h = e["rgba"].size
            tl = rt._frame_topleft(w, h, e["axisx"], e["axisy"],
                                   fr["offset_x"], fr["offset_y"], fr["flip"])
            boxes.append((tl[0], tl[1], tl[0] + w, tl[1] + h))
        valid.append((fr, e))
    if not boxes:
        return [], []
    min_x = min(b[0] for b in boxes)
    min_y = min(b[1] for b in boxes)
    cw = (max(b[2] for b in boxes) - min_x) + 2 * padding
    ch = (max(b[3] for b in boxes) - min_y) + 2 * padding
    out, durs = [], []
    for fr, e in valid:
        cv = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        if e is not None:
            w, h = e["rgba"].size
            tl = rt._frame_topleft(w, h, e["axisx"], e["axisy"],
                                   fr["offset_x"], fr["offset_y"], fr["flip"])
            img = _flip(e["rgba"], fr["flip"])
            cv.paste(img, (tl[0] - min_x + padding, tl[1] - min_y + padding), img)
        out.append(cv)
        durs.append(max(1, fr["duration"]))
    return out, durs


def _action_bykey(work_dir, manifest, frames):
    """Load the RGBA sprites an action's frames reference, from the work folder."""
    by_rec = {(r["group"], r["image"]): r for r in manifest["sprites"] if r.get("png")}
    bykey = {}
    for fr in frames:
        if fr["group"] == -1:
            continue
        k = (fr["group"], fr["image"])
        if k in bykey or k not in by_rec:
            continue
        r = by_rec[k]
        bykey[k] = {"rgba": Image.open(os.path.join(work_dir, r["png"])).convert("RGBA"),
                    "axisx": r["axisx"], "axisy": r["axisy"], "rec": r}
    return bykey


def _ensure_work(def_path, work_dir):
    """Resolve sff/air, export the 1x work folder once. Returns (sff, air, work_dir, name, manifest)."""
    sff, air = _resolve_def(def_path)
    sff = os.path.abspath(sff)
    air = os.path.abspath(air) if air else None
    name = os.path.splitext(os.path.basename(def_path))[0]
    if not work_dir:
        work_dir = os.path.join(_output_root(), "mugen_hd_work", name)
    work_dir = os.path.abspath(os.path.expanduser(work_dir))
    if not os.path.exists(os.path.join(work_dir, "manifest.json")):
        mc.export_sprites(sff, air, work_dir, def_path=def_path)
    manifest = json.load(open(os.path.join(work_dir, "manifest.json"), encoding="utf-8"))
    return sff, air, work_dir, name, manifest


# --------------------------------------------------------------------------- #
# Node: Action Browser
# --------------------------------------------------------------------------- #
class MugenActionBrowser:
    @classmethod
    def INPUT_TYPES(cls):
        choices = sorted(_scan_defs(MUGEN_CHARS_ROOT).keys()) or [
            f"<no .def under {MUGEN_CHARS_ROOT}>"]
        return {
            "required": {
                "character": (choices,),
                "action_index": ("INT", {"default": 0, "min": 0, "max": 100000, "step": 1,
                                         "tooltip": "navigate actions (sorted by id); the node previews this one"}),
            },
            "optional": {
                "smooth_rife": ("BOOLEAN", {"default": False, "tooltip": "RIFE-interpolate this action before emitting (only this one)"}),
                "def_path_override": ("STRING", {"default": ""}),
                "work_dir": ("STRING", {"default": ""}),
            },
        }

    RETURN_TYPES = ("MUGEN_CHARACTER", "IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("character", "images", "masks", "info")
    OUTPUT_IS_LIST = (False, True, True, False)
    OUTPUT_NODE = True
    FUNCTION = "browse"
    CATEGORY = "Mugen HD"

    def browse(self, character, action_index, smooth_rife=False, def_path_override="", work_dir=""):
        def_path = def_path_override.strip() or _scan_defs(MUGEN_CHARS_ROOT).get(character)
        if not def_path or not os.path.exists(def_path):
            raise ValueError(f"Could not resolve a .def for {character!r}")
        sff, air, work_dir, name, manifest = _ensure_work(def_path, work_dir)

        cur_air = os.path.join(work_dir, "_current.air")
        air_path = cur_air if os.path.exists(cur_air) else air
        actions = mc.parse_air(air_path)
        ids = sorted(actions.keys())
        if not ids:
            raise ValueError("No actions in AIR")
        idx = max(0, min(action_index, len(ids) - 1))
        action_id = ids[idx]

        # Optional temporal pass on just this action.
        if smooth_rife:
            import shutil
            if not os.path.exists(cur_air) and air:
                shutil.copy(air, cur_air)
            tmp = os.path.join(work_dir, "_current_new.air")
            rt.interpolate_actions(sff, cur_air if os.path.exists(cur_air) else air,
                                   work_dir, tmp, [action_id])
            os.replace(tmp, cur_air)
            manifest = json.load(open(os.path.join(work_dir, "manifest.json"), encoding="utf-8"))
            actions = mc.parse_air(cur_air)
            air_path = cur_air

        frames = actions[action_id]
        bykey = _action_bykey(work_dir, manifest, frames)

        # Preview (original action, animated, inside the node).
        pil, durs = _render_action(bykey, frames)
        preview = _preview_webp(pil, durs)

        # Emit this action's unique sprites (for upscaling).
        imgs, masks, selected = [], [], []
        for k, e in bykey.items():
            rgb, mask = _rgba_to_image_mask(e["rgba"])
            imgs.append(rgb)
            masks.append(mask)
            selected.append(e["rec"])

        ch = {
            "name": name, "work_dir": work_dir, "sff_path": sff,
            "air_path": air_path, "def_path": def_path,
            "action_id": action_id, "action_index": idx, "n_actions": len(ids),
            "frames": frames, "selected": selected,
        }
        nm = getattr(frames, "name", "")
        info = (f"Action {action_id}" + (f" ({nm})" if nm else "")
                + f"  [{idx + 1}/{len(ids)}]  {len(frames)} frames, "
                f"{len(selected)} sprites" + ("  +RIFE" if smooth_rife else ""))
        print("[MugenHD] " + info)

        ui = {"images": [preview], "animated": (True,)} if preview else {}
        return {"ui": ui, "result": (ch, imgs, masks, info)}


# --------------------------------------------------------------------------- #
# Backend route for the live JS preview widget (navigate without running the graph)
# --------------------------------------------------------------------------- #
def _render_action_preview(character, action_index, work_dir, def_override=""):
    """Render the original action at `action_index` to a webp; return metadata."""
    def_path = def_override.strip() or _scan_defs(MUGEN_CHARS_ROOT).get(character)
    if not def_path or not os.path.exists(def_path):
        raise ValueError(f"Could not resolve .def for {character!r}")
    sff, air, work_dir, name, manifest = _ensure_work(def_path, work_dir)
    cur_air = os.path.join(work_dir, "_current.air")
    air_path = cur_air if os.path.exists(cur_air) else air
    actions = mc.parse_air(air_path)
    ids = sorted(actions.keys())
    if not ids:
        raise ValueError("no actions")
    idx = max(0, min(int(action_index), len(ids) - 1))
    aid = ids[idx]
    done = set(manifest.get("interpolated_actions", []))
    frames = actions[aid]
    bykey = _action_bykey(work_dir, manifest, frames)
    pil, durs = _render_action(bykey, frames)
    ref = _preview_webp(pil, durs)
    nm = getattr(frames, "name", "")
    return {
        "url": (f"/view?filename={ref['filename']}&subfolder={ref['subfolder']}&type={ref['type']}"
                if ref else ""),
        "action_id": aid, "index": idx, "n_actions": len(ids),
        "n_frames": len(frames), "name": nm, "rife_done": aid in done,
    }


try:
    import asyncio
    from aiohttp import web
    from server import PromptServer

    @PromptServer.instance.routes.get("/mugen_hd/action_preview")
    async def _route_action_preview(request):
        q = request.query
        try:
            loop = asyncio.get_event_loop()
            data = await loop.run_in_executor(
                None, _render_action_preview,
                q.get("character", ""), q.get("action_index", "0"),
                q.get("work_dir", ""), q.get("def_override", ""))
            return web.json_response(data)
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    print("[MugenHD] live preview route registered: /mugen_hd/action_preview")
except Exception as _e:  # not running inside ComfyUI (e.g. standalone tests)
    pass
