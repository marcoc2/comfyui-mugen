from .mugen_hd_nodes import LoadMugenCharacterHD, SaveMugenCharacterHD, ListMugenActions
from .mugen_interactive_nodes import (
    MugenActionBrowser, MugenCommitAction, MugenBuildCharSFF, MugenProgress,
)
from .mugen_stage_nodes import MugenStageExport, MugenStageBuild

NODE_CLASS_MAPPINGS = {
    "LoadMugenCharacterHD": LoadMugenCharacterHD,
    "SaveMugenCharacterHD": SaveMugenCharacterHD,
    "ListMugenActions": ListMugenActions,
    "MugenActionBrowser": MugenActionBrowser,
    "MugenCommitAction": MugenCommitAction,
    "MugenBuildCharSFF": MugenBuildCharSFF,
    "MugenProgress": MugenProgress,
    "MugenStageExport": MugenStageExport,
    "MugenStageBuild": MugenStageBuild,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "LoadMugenCharacterHD": "Load MUGEN Character HD",
    "SaveMugenCharacterHD": "Save MUGEN Character HD",
    "ListMugenActions": "List MUGEN Actions",
    "MugenActionBrowser": "MUGEN Action Browser",
    "MugenCommitAction": "MUGEN Commit Action (fast)",
    "MugenBuildCharSFF": "MUGEN Build Char SFF",
    "MugenProgress": "MUGEN Progress (treemap)",
    "MugenStageExport": "MUGEN Stage Export",
    "MugenStageBuild": "MUGEN Stage Build (HD)",
}

# Keep Gemini's original (retired) nodes available only if they still import.
try:
    from .mugen_nodes import LoadMugenCharacter, GetMugenAnimation, SaveMugenAnimation
    NODE_CLASS_MAPPINGS.update({
        "LoadMugenCharacter": LoadMugenCharacter,
        "GetMugenAnimation": GetMugenAnimation,
        "SaveMugenAnimation": SaveMugenAnimation,
    })
    NODE_DISPLAY_NAME_MAPPINGS.update({
        "LoadMugenCharacter": "Load MUGEN Character (old)",
        "GetMugenAnimation": "Get MUGEN Animation (old)",
        "SaveMugenAnimation": "Save MUGEN Animation (old)",
    })
except Exception as e:
    print(f"[MugenHD] old mugen_nodes not loaded (ok): {e}")

# Frontend JS (live action-preview widget for MugenActionBrowser).
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
