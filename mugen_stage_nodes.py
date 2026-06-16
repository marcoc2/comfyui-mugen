"""
MUGEN HD — stage support (whole-stage-at-once).

A stage is just a .def (text) + .sff (sprites). Unlike a character there is no
CNS, no separate AIR, no Clsn boxes and no palette/.act juggling — the animations
live inline in the .def as [Begin Action N] blocks (same grp,idx, ox,oy, dur shape
as AIR), and backgrounds reference single sprites via `spriteno = grp, idx`.

So we reuse the tested core directly:
  - mc.export_sprites(sff, None, work_dir, def_path=...)   -> all sprites + manifest
  - mc.import_sprites_v2(work_dir, "", sff_out, None, None) -> pack SFF v2 (no AIR)
  - mc.scale_air_line(line, scale)                          -> scale [Begin Action] offsets

The only stage-specific piece is the coordinate rewrite: to render an HD stage in
Ikemen we upscale the sprites xN, set `localcoord = base*N` (base = 320,240 when the
stage has none) and multiply every *pixel-position* field xN, while leaving unitless
ratios (delta, xscale/yscale, top/botscale, shadow yscale) untouched.

Flow:  [Stage Export] -> (your ESRGAN upscale) -> [Stage Build (HD)]
"""

import os
import json

from PIL import Image

from .mugen_hd_nodes import (
    mc, _scan_defs, _rgba_to_image_mask, _image_mask_to_rgba, _output_root,
)

# Stage .def parsing + HD coordinate rewrite live in the shared core (mugen_core),
# so the standalone CLI (make_hd.py) and these nodes use the exact same logic.
_stage_sff = mc.stage_sff_path
rewrite_stage_def = mc.rewrite_stage_def

# Root scanned for stage .def files (override via MUGEN_STAGES_ROOT).
STAGES_ROOT = os.environ.get(
    "MUGEN_STAGES_ROOT", r"C:\Dev\mugen-tools-master\stages")


# --------------------------------------------------------------------------- #
# Node: Stage Export — dump every sprite, emit the whole batch for upscaling
# --------------------------------------------------------------------------- #
class MugenStageExport:
    @classmethod
    def INPUT_TYPES(cls):
        choices = sorted(_scan_defs(STAGES_ROOT).keys()) or [
            f"<no .def under {STAGES_ROOT}>"]
        return {
            "required": {"stage": (choices,)},
            "optional": {
                "work_dir": ("STRING", {"default": "", "tooltip": "blank = output/mugen_hd_stage_work/<stage>"}),
                "def_path_override": ("STRING", {"default": ""}),
            },
        }

    RETURN_TYPES = ("MUGEN_STAGE", "IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("stage", "images", "masks", "info")
    OUTPUT_IS_LIST = (False, True, True, False)
    FUNCTION = "export"
    CATEGORY = "Mugen HD"

    def export(self, stage, work_dir="", def_path_override=""):
        def_path = def_path_override.strip() or _scan_defs(STAGES_ROOT).get(stage)
        if not def_path or not os.path.exists(def_path):
            raise ValueError(f"Could not resolve a stage .def for {stage!r}")
        sff, spr = _stage_sff(def_path)
        name = os.path.splitext(os.path.basename(def_path))[0]
        if not work_dir:
            work_dir = os.path.join(_output_root(), "mugen_hd_stage_work", name)
        work_dir = os.path.abspath(os.path.expanduser(work_dir))
        if not os.path.exists(os.path.join(work_dir, "manifest.json")):
            mc.export_sprites(sff, None, work_dir, def_path=def_path)
        manifest = json.load(open(os.path.join(work_dir, "manifest.json"), encoding="utf-8"))

        imgs, masks, selected = [], [], []
        for rec in manifest["sprites"]:
            if not rec.get("png"):
                continue
            with Image.open(os.path.join(work_dir, rec["png"])) as im:
                rgb, mask = _rgba_to_image_mask(im)
            imgs.append(rgb)
            masks.append(mask)
            selected.append(rec)

        st = {"name": name, "work_dir": work_dir, "sff_path": sff,
              "def_path": def_path, "spr": spr, "selected": selected}
        info = f"Stage {name}: {len(selected)} sprites exported (whole-stage batch)"
        print("[MugenHD] " + info)
        return (st, imgs, masks, info)


# --------------------------------------------------------------------------- #
# Node: Stage Build (HD) — write upscaled sprites, pack SFF v2, rewrite .def
# --------------------------------------------------------------------------- #
class MugenStageBuild:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "stage": ("MUGEN_STAGE",),
                "images": ("IMAGE",),
                "masks": ("MASK",),
                "target_scale": ("INT", {"default": 4, "min": 1, "max": 8}),
            },
            "optional": {
                "out_dir": ("STRING", {"default": "", "tooltip": "blank = output/mugen_hd_stage/<stage>"}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("status",)
    INPUT_IS_LIST = True
    OUTPUT_NODE = True
    FUNCTION = "build"
    CATEGORY = "Mugen HD"

    def build(self, stage, images, masks, target_scale, out_dir=None):
        st = stage[0]
        scale = target_scale[0]
        selected = st["selected"]
        work_dir = st["work_dir"]
        name = st["name"]
        if len(images) != len(selected):
            return (f"Error: {len(images)} images for {len(selected)} sprites (mismatch)",)

        # Write the upscaled sprites back into the work folder (the build source).
        for rec, rgb, mask in zip(selected, images, masks):
            _image_mask_to_rgba(rgb, mask).save(os.path.join(work_dir, rec["png"]))

        out = (out_dir[0].strip() if out_dir and out_dir[0] else "") or \
            os.path.join(_output_root(), "mugen_hd_stage", name)
        out = os.path.abspath(out)
        os.makedirs(out, exist_ok=True)

        # HD sff keeps the original spr's path convention, just <stem>_HD.sff
        d, b = os.path.split(st["spr"])
        stem, ext = os.path.splitext(b)
        new_spr = ((d.replace("\\", "/") + "/") if d else "") + stem + "_HD" + ext
        sff_out = os.path.join(out, stem + "_HD" + ext)
        mc.import_sprites_v2(work_dir, "", sff_out, None, None, scale=scale)

        def_out = os.path.join(out, name + "_HD.def")
        rewrite_stage_def(st["def_path"], def_out, scale, new_spr)

        status = (f"Built HD stage ({scale}x): {def_out}  +  {sff_out}  "
                  f"(localcoord & pixel coords x{scale}). "
                  f"Install: copy both into your Ikemen 'stages/' folder "
                  f"(the .def's spr points at '{new_spr}').")
        print("[MugenHD] " + status)
        return (status,)
