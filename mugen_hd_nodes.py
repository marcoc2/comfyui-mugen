"""
ComfyUI nodes for sprite-centric MUGEN HD conversion, built on the tested
`mugen_core` pipeline (not the old mugen_utils path).

Stage 1 — spatial round-trip backbone:
  [LoadMugenCharacterHD]  -> MUGEN_CHARACTER + IMAGE(list) + MASK(list)
        ... your ComfyUI workflow upscales each sprite ...
  [SaveMugenCharacterHD]  -> writes processed sprites into a work folder and
                             rebuilds the SFF v2 (per-sprite scale, accumulating)

Accumulation: the work folder is the state. Load exports every sprite at 1x once;
each Save overwrites the processed ones at Nx and rebuilds the whole SFF, so the
output reflects cumulative progress (processed = Nx, untouched = 1x).
"""

import os
import sys
import json

import numpy as np
import torch
from PIL import Image

# Import the tested core pipeline from the project root (dev layout: this file
# lives in <proj>/comfyui_mugen/). TODO(backlog): bundle for distribution.
_PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_PROJ, r"C:\Dev\mugen-tools-master"):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import mugen_core as mc  # noqa: E402


def _rgba_to_image_mask(img):
    """PIL RGBA -> (IMAGE tensor [1,H,W,3], MASK tensor [1,H,W]) in 0..1."""
    a = np.asarray(img.convert("RGBA")).astype(np.float32) / 255.0
    rgb = torch.from_numpy(a[:, :, :3])[None, ...]
    mask = torch.from_numpy(a[:, :, 3])[None, ...]
    return rgb, mask


def _image_mask_to_rgba(rgb, mask):
    """IMAGE [1,H,W,3] + MASK [1,H,W] -> PIL RGBA, mask resized to the image."""
    r = (rgb[0].cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    h, w = r.shape[:2]
    m = mask
    if m.dim() == 3:
        m = m[0]
    ma = (m.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    if ma.shape != (h, w):
        ma = np.asarray(Image.fromarray(ma).resize((w, h), Image.Resampling.LANCZOS))
    return Image.fromarray(np.dstack([r, ma]), "RGBA")


# Root scanned for character .def files (overridable via env var). The Load node
# turns every .def found here into a dropdown entry, so you pick a character
# instead of typing paths. Change this (or set MUGEN_CHARS_ROOT) to point at your
# char library.
MUGEN_CHARS_ROOT = os.environ.get(
    "MUGEN_CHARS_ROOT", r"C:\Users\marco\Pictures\input\mugen_char")


def _scan_defs(root):
    """{display_name: full_def_path} for every .def under root."""
    found = {}
    if root and os.path.isdir(root):
        for dp, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith(".def"):
                    full = os.path.join(dp, f)
                    disp = os.path.relpath(full, root).replace("\\", "/")
                    found[disp] = full
    return found


def _resolve_def(def_path):
    """Read sprite= / anim= from a .def [Files] section -> (sff_path, air_path)."""
    import re
    ddir = os.path.dirname(def_path)
    sff = air = None
    for line in open(def_path, errors="ignore"):
        s = line.split(";", 1)[0].strip()
        m = re.match(r"(sprite|anim)\s*=\s*(.+?)\s*$", s, re.IGNORECASE)
        if m:
            k, v = m.group(1).lower(), m.group(2).strip()
            p = v if os.path.isabs(v) else os.path.join(ddir, v)
            if k == "sprite":
                sff = p
            else:
                air = p
    return sff, air


def _output_root():
    """ComfyUI's output directory (always writable), or a local fallback. Avoids
    writing into protected folders like Pictures (Windows Controlled Folder Access)."""
    try:
        import folder_paths
        return folder_paths.get_output_directory()
    except Exception:
        return os.path.join(_PROJ, "output")


def _action_summary(air_path):
    """Human-readable list of the AIR's actions: id, name (from the comment),
    frame count, and an approximate count of smooth-able transitions (so you know
    which actions are worth RIFE-interpolating, without memorising indices)."""
    import re
    hdr = re.compile(r"\[\s*Begin\s+Action\s+(\d+)\s*\]", re.IGNORECASE)
    fr = re.compile(r"^(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)")
    results, cur, last_comment = [], None, ""

    def flush():
        if not cur:
            return
        aid, name, frames = cur
        smooth = sum(1 for i in range(len(frames) - 1)
                     if frames[i][0] != -1 and frames[i + 1][0] != -1 and frames[i][1] >= 2)
        results.append((aid, name, len(frames), smooth))

    # MUGEN text files are typically Windows-1252 (Latin-1); decode accents cleanly.
    for raw in open(air_path, encoding="cp1252", errors="replace"):
        ci = raw.find(";")
        comment = raw[ci + 1:].strip() if ci != -1 else ""
        code = (raw[:ci] if ci != -1 else raw).strip()
        m = hdr.match(code)
        if m:
            flush()
            cur = [int(m.group(1)), comment or last_comment, []]
            last_comment = ""
            continue
        if not code:
            if comment and comment[:1] not in "-=":
                last_comment = comment
            continue
        if cur is not None:
            fm = fr.match(code)
            if fm:
                cur[2].append((int(fm.group(1)), int(fm.group(5))))
    flush()

    out = [f"{len(results)} actions  (id : name | frames | ~smooth-able pairs)"]
    for aid, name, n, smooth in sorted(results):
        out.append(f"  {aid}{(' : ' + name) if name else ''} | {n}f | ~{smooth}")
    return "\n".join(out)


class LoadMugenCharacterHD:
    @classmethod
    def INPUT_TYPES(cls):
        choices = sorted(_scan_defs(MUGEN_CHARS_ROOT).keys()) or [
            f"<no .def under {MUGEN_CHARS_ROOT}>"]
        return {
            "required": {
                "character": (choices, {"tooltip": f"pick a char (.def files under {MUGEN_CHARS_ROOT})"}),
                "groups": ("STRING", {"default": "", "tooltip": "comma-separated sprite groups to output this pass; empty = all"}),
            },
            "optional": {
                "interpolate_actions": ("STRING", {"default": "", "tooltip": "RIFE-interpolate these action IDs (comma-separated) before emitting. "
                                                   "Only these actions get in-between frames (kept small to not bloat the SFF). "
                                                   "Idempotent + accumulates across runs. Blank = no RIFE."}),
                "def_path_override": ("STRING", {"default": "", "tooltip": "full path to a .def outside the root (overrides the dropdown)"}),
                "work_dir": ("STRING", {"default": "", "tooltip": "accumulation folder; defaults to ComfyUI output/mugen_hd_work/<char>"}),
            },
        }

    RETURN_TYPES = ("MUGEN_CHARACTER", "IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("character", "images", "masks", "info")
    OUTPUT_IS_LIST = (False, True, True, False)
    FUNCTION = "load"
    CATEGORY = "Mugen HD"

    def load(self, character, groups, interpolate_actions="", def_path_override="", work_dir=""):
        def_path = def_path_override.strip() or _scan_defs(MUGEN_CHARS_ROOT).get(character)
        if not def_path or not os.path.exists(def_path):
            raise ValueError(f"Could not resolve a .def for {character!r}. "
                             f"Set MUGEN_CHARS_ROOT or use def_path_override.")
        sff_path, air_path = _resolve_def(def_path)
        if not sff_path or not os.path.exists(sff_path):
            raise ValueError(f"{def_path} has no resolvable sprite= (SFF). Got {sff_path!r}")
        sff_path = os.path.abspath(sff_path)
        air_path = os.path.abspath(air_path) if air_path else None
        name = os.path.splitext(os.path.basename(def_path))[0]
        if not work_dir:
            work_dir = os.path.join(_output_root(), "mugen_hd_work", name)
        work_dir = os.path.abspath(os.path.expanduser(work_dir))

        # Export every sprite at 1x once; the work folder is the accumulation state.
        if not os.path.exists(os.path.join(work_dir, "manifest.json")):
            mc.export_sprites(sff_path, air_path, work_dir,
                              def_path=def_path or None)

        # Optional temporal pass: RIFE-interpolate the chosen actions BEFORE emitting,
        # so the new in-between sprites flow through the spatial upscale too. Only the
        # listed actions get doubled; idempotent and accumulates across runs. The
        # character then uses the accumulated temporal AIR (work_dir/_current.air).
        if interpolate_actions.strip():
            import shutil
            import rife_temporal as rt
            ids = [int(x) for x in interpolate_actions.split(",") if x.strip()]
            cur = os.path.join(work_dir, "_current.air")
            if not os.path.exists(cur) and air_path:
                shutil.copy(air_path, cur)
            tmp = os.path.join(work_dir, "_current_new.air")
            rt.interpolate_actions(sff_path, cur, work_dir, tmp, ids)
            os.replace(tmp, cur)
            air_path = cur

        manifest = json.load(open(os.path.join(work_dir, "manifest.json"), encoding="utf-8"))

        grp_filter = None
        if groups.strip():
            grp_filter = {int(g) for g in groups.split(",") if g.strip()}

        selected, imgs, masks = [], [], []
        for rec in manifest["sprites"]:
            if not rec.get("png"):
                continue
            if grp_filter is not None and rec["group"] not in grp_filter:
                continue
            img = Image.open(os.path.join(work_dir, rec["png"])).convert("RGBA")
            rgb, mask = _rgba_to_image_mask(img)
            imgs.append(rgb)
            masks.append(mask)
            selected.append(rec)

        character = {
            "name": name,
            "work_dir": work_dir,
            "sff_path": sff_path,
            "air_path": air_path,
            "def_path": def_path or None,
            "selected": selected,
        }
        info = (f"Loaded {len(manifest['sprites'])} sprites total; "
                f"emitting {len(selected)} this pass"
                + (f" (groups {sorted(grp_filter)})" if grp_filter else " (all)"))
        print("[MugenHD] " + info)
        return (character, imgs, masks, info)


class SaveMugenCharacterHD:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "character": ("MUGEN_CHARACTER",),
                "images": ("IMAGE",),
                "masks": ("MASK",),
            },
            "optional": {
                "target_scale": ("INT", {"default": 0, "min": 0, "max": 8,
                                         "tooltip": "0 = auto-detect from the images. Set to your upscale factor (e.g. 4) "
                                                    "for partial/gradual passes so the AIR scales correctly even when only "
                                                    "some sprites are processed."}),
                "sff_out": ("STRING", {"default": "", "tooltip": "output .sff path; blank = ComfyUI output/mugen_hd/<char>.sff"}),
                "air_out": ("STRING", {"default": ""}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("status",)
    INPUT_IS_LIST = True
    OUTPUT_NODE = True
    FUNCTION = "save"
    CATEGORY = "Mugen HD"

    def save(self, character, images, masks, target_scale=None, sff_out=None, air_out=None):
        character = character[0]
        name = character.get("name", "char")
        ts = target_scale[0] if target_scale else 0
        scale = ts if ts and ts > 0 else None  # None -> auto-detect (median)
        sv = sff_out[0].strip() if (sff_out and sff_out[0]) else ""
        if not sv:
            sv = os.path.join(_output_root(), "mugen_hd", name + ".sff")
        sff_out = os.path.abspath(os.path.expanduser(sv))
        air_out = air_out[0] if (air_out and air_out[0]) else None
        work_dir = character["work_dir"]
        selected = character["selected"]

        if len(images) != len(selected):
            return (f"Error: got {len(images)} images for {len(selected)} sprites — "
                    f"mismatch (did the workflow change the list length?)",)

        # Write the processed sprites (Nx) over their 1x versions in the work folder.
        for rec, rgb, mask in zip(selected, images, masks):
            rgba = _image_mask_to_rgba(rgb, mask)
            rgba.save(os.path.join(work_dir, rec["png"]))

        # Rebuild the whole SFF from the work folder: processed sprites are now Nx,
        # untouched ones are still 1x -> import_sprites_v2's per-sprite scale keeps
        # each at its own factor. Group 9000 portraits stay 1x automatically.
        os.makedirs(os.path.dirname(sff_out) or ".", exist_ok=True)
        detected = mc.import_sprites_v2(
            work_dir, "", sff_out,
            character.get("air_path"), air_out, scale=scale)

        status = (f"Saved {len(selected)} processed sprites; rebuilt SFF (scale {detected}x) -> {sff_out}"
                  + (f"; AIR -> {air_out}" if air_out else ""))
        print("[MugenHD] " + status)
        return (status,)


class ListMugenActions:
    """Lightweight helper: lists a character's animations (id, name, frames,
    smooth-able pairs) so you can choose which to RIFE-interpolate without
    knowing action indices by heart. Wire the output to a text-preview node."""

    @classmethod
    def INPUT_TYPES(cls):
        choices = sorted(_scan_defs(MUGEN_CHARS_ROOT).keys()) or [
            f"<no .def under {MUGEN_CHARS_ROOT}>"]
        return {
            "required": {"character": (choices,)},
            "optional": {"def_path_override": ("STRING", {"default": ""})},
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("actions",)
    FUNCTION = "list_actions"
    CATEGORY = "Mugen HD"

    def list_actions(self, character, def_path_override=""):
        def_path = def_path_override.strip() or _scan_defs(MUGEN_CHARS_ROOT).get(character)
        if not def_path or not os.path.exists(def_path):
            return (f"Could not resolve .def for {character!r}",)
        _, air = _resolve_def(def_path)
        if not air or not os.path.exists(air):
            return (f"{def_path}: no resolvable anim= (AIR)",)
        summary = _action_summary(air)
        print("[MugenHD] actions:\n" + summary)
        return (summary,)
