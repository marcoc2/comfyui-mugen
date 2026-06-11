from .mugen_hd_nodes import LoadMugenCharacterHD, SaveMugenCharacterHD

NODE_CLASS_MAPPINGS = {
    "LoadMugenCharacterHD": LoadMugenCharacterHD,
    "SaveMugenCharacterHD": SaveMugenCharacterHD,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "LoadMugenCharacterHD": "Load MUGEN Character HD",
    "SaveMugenCharacterHD": "Save MUGEN Character HD",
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

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
