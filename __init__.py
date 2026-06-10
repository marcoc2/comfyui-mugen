from .mugen_nodes import LoadMugenCharacter, GetMugenAnimation, SaveMugenAnimation

NODE_CLASS_MAPPINGS = {
    "LoadMugenCharacter": LoadMugenCharacter,
    "GetMugenAnimation": GetMugenAnimation,
    "SaveMugenAnimation": SaveMugenAnimation,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "LoadMugenCharacter": "Load MUGEN Character (SFF/AIR)",
    "GetMugenAnimation": "Get MUGEN Animation Frames",
    "SaveMugenAnimation": "Save MUGEN Animation",
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS"]
