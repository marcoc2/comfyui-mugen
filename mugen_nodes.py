import os
import numpy as np
import torch
from PIL import Image

# Import utility functions from local module
from .mugen_utils import load_sff_database, parse_air_file, get_animation_frames_pil

class LoadMugenCharacter:
    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "sff_path": ("STRING", {"default": ""}),
                "air_path": ("STRING", {"default": ""}),
            }
        }
    
    RETURN_TYPES = ("MUGEN_CHARACTER", "STRING")
    RETURN_NAMES = ("character", "action_list")
    FUNCTION = "load_character"
    CATEGORY = "Mugen"
    
    def load_character(self, sff_path, air_path):
        # Resolve user home directories or relative paths if any
        sff_path = os.path.abspath(os.path.expanduser(sff_path))
        air_path = os.path.abspath(os.path.expanduser(air_path))
        
        if not os.path.exists(sff_path):
            raise FileNotFoundError(f"SFF file not found: {sff_path}")
        if not os.path.exists(air_path):
            raise FileNotFoundError(f"AIR file not found: {air_path}")
            
        # Load sprites and animations
        sprites_db, shared_palette = load_sff_database(sff_path)
        actions = parse_air_file(air_path)
        
        char_obj = {
            "sprites_db": sprites_db,
            "shared_palette": shared_palette,
            "actions": actions,
            "sff_path": sff_path,
            "air_path": air_path
        }
        
        # Generate summary of available actions
        lines = []
        lines.append(f"MUGEN Character Loaded Successfully!")
        lines.append(f"SFF: {os.path.basename(sff_path)}")
        lines.append(f"AIR: {os.path.basename(air_path)}")
        lines.append(f"Total Unique Sprites: {len(sprites_db)}")
        lines.append(f"Total Actions (Animations): {len(actions)}")
        lines.append("\nAvailable Action IDs & Frame Counts:")
        for action_id, frames in sorted(actions.items()):
            name_str = f" ({frames.name})" if getattr(frames, 'name', '') else ""
            lines.append(f"  - Action {action_id}{name_str}: {len(frames)} frames")
            
        action_list_str = "\n".join(lines)
        
        return (char_obj, action_list_str)

class GetMugenAnimation:
    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "character": ("MUGEN_CHARACTER",),
                "select_mode": (["by_id", "by_index"], {"default": "by_id"}),
                "action_id": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1}),
                "action_index": ("INT", {"default": 0, "min": 0, "max": 9999, "step": 1}),
                "padding": ("INT", {"default": 10, "min": 0, "max": 100, "step": 1}),
                "square_canvas": ("BOOLEAN", {"default": False}),
            }
        }
        
    RETURN_TYPES = ("IMAGE", "MASK", "STRING")
    RETURN_NAMES = ("IMAGE", "MASK", "action_info")
    FUNCTION = "get_animation"
    CATEGORY = "Mugen"
    
    def get_animation(self, character, select_mode, action_id, action_index, padding, square_canvas):
        sprites_db = character["sprites_db"]
        shared_palette = character["shared_palette"]
        actions = character["actions"]
        
        sorted_action_ids = sorted(list(actions.keys()))
        
        # Resolve action ID
        resolved_action_id = action_id
        if select_mode == "by_index":
            if sorted_action_ids:
                clamped_idx = max(0, min(action_index, len(sorted_action_ids) - 1))
                resolved_action_id = sorted_action_ids[clamped_idx]
            else:
                resolved_action_id = -1
                
        # Handle invalid action ID gracefully
        if resolved_action_id not in actions or resolved_action_id == -1:
            err_w = 512
            err_h = 512 if square_canvas else 256
            msg = f"Action ID {resolved_action_id} not found in AIR file" if resolved_action_id != -1 else "No actions found in AIR file"
            details = [
                f"Available Action IDs: {', '.join(map(str, sorted_action_ids[:15]))}" + ("..." if len(sorted_action_ids) > 15 else ""),
                "Check LoadMugenCharacter node output for the full list.",
                "Please enter a valid Action ID in GetMugenAnimation node."
            ]
            print(f"[Mugen] Error: {msg}")
            from .mugen_utils import create_error_image
            err_frame = create_error_image(msg, details, width=err_w, height=err_h)
            pil_frames = [err_frame]
            action_info_str = f"Error: Action ID {resolved_action_id} not found."
        else:
            # Get aligned PIL frames (RGBA)
            pil_frames = get_animation_frames_pil(
                sprites_db, shared_palette, actions, resolved_action_id,
                padding=padding, square_canvas=square_canvas
            )
            
            # Get action name/details
            frames_list = actions[resolved_action_id]
            action_name = getattr(frames_list, 'name', '')
            action_info_str = f"Selected Action ID: {resolved_action_id}\n"
            if action_name:
                action_info_str += f"Name: {action_name}\n"
            action_info_str += f"Frame Count: {len(frames_list)}\n"
            if select_mode == "by_index" and sorted_action_ids:
                action_info_str += f"Index: {clamped_idx} of {len(sorted_action_ids) - 1}"
        
        image_tensors = []
        mask_tensors = []
        
        for frame in pil_frames:
            # 1. Convert PIL RGBA to RGB numpy and normalize
            rgb_frame = frame.convert("RGB")
            rgb_arr = np.array(rgb_frame).astype(np.float32) / 255.0
            rgb_tensor = torch.from_numpy(rgb_arr) # shape: [H, W, 3]
            image_tensors.append(rgb_tensor)
            
            # 2. Extract Alpha channel for the mask
            alpha_channel = frame.getchannel("A")
            alpha_arr = np.array(alpha_channel).astype(np.float32) / 255.0
            mask_tensor = torch.from_numpy(alpha_arr) # shape: [H, W]
            mask_tensors.append(mask_tensor)
            
        # Stack lists of tensors into batched PyTorch tensors
        # Output shapes: IMAGE is [B, H, W, 3], MASK is [B, H, W]
        batch_images = torch.stack(image_tensors, dim=0)
        batch_masks = torch.stack(mask_tensors, dim=0)
        
        return (batch_images, batch_masks, action_info_str)

class SaveMugenAnimation:
    @classmethod
    def INPUT_TYPES(s):
        return {
            "required": {
                "character": ("MUGEN_CHARACTER",),
                "action_id": ("INT", {"default": 0, "min": 0, "max": 99999, "step": 1}),
                "processed_images": ("IMAGE",),
                "processed_masks": ("MASK",),
                "padding": ("INT", {"default": 10, "min": 0, "max": 100, "step": 1}),
                "square_canvas": ("BOOLEAN", {"default": False}),
                "sff_output_path": ("STRING", {"default": ""}),
                "air_output_path": ("STRING", {"default": ""}),
                "default_scale": ("INT", {"default": 4, "min": 1, "max": 8, "step": 1}),
            }
        }
        
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("status",)
    FUNCTION = "save_animation"
    OUTPUT_NODE = True
    CATEGORY = "Mugen"
    
    def save_animation(self, character, action_id, processed_images, processed_masks, padding, square_canvas, sff_output_path, air_output_path, default_scale):
        from .mugen_utils import save_mugen_animation_pil, save_mugen_character, ActionList
        
        # Resolve paths
        sff_out = os.path.abspath(os.path.expanduser(sff_output_path))
        air_out = os.path.abspath(os.path.expanduser(air_output_path))
        
        os.makedirs(os.path.dirname(sff_out), exist_ok=True)
        os.makedirs(os.path.dirname(air_out), exist_ok=True)
        
        # Retrieve input AIR path from character metadata
        air_in = character.get("air_path")
        if not air_in or not os.path.exists(air_in):
            return (f"Error: Original AIR path not found. Please reload character.",)
            
        sprites_db = character["sprites_db"]
        shared_palette = character["shared_palette"]
        actions = character["actions"]
        
        # Safe Cloning to prevent mutating the original character object across multiple runs
        cloned_sprites_db = {}
        for key, entry in sprites_db.items():
            cloned_entry = entry.copy()
            if entry.get('raw_image') is not None:
                cloned_entry['raw_image'] = entry['raw_image'].copy()
            cloned_sprites_db[key] = cloned_entry
            
        cloned_actions = {}
        for act_id, frame_list in actions.items():
            new_list = ActionList(name=getattr(frame_list, 'name', ''))
            for frame in frame_list:
                new_list.append(frame.copy())
            cloned_actions[act_id] = new_list
            
        # Convert torch batch tensors to PIL canvas frames
        pil_canvas_frames = []
        M = processed_images.shape[0]
        
        for i in range(M):
            img_tensor = processed_images[i]
            mask_tensor = processed_masks[i]
            
            img_arr = (img_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
            mask_arr = (mask_tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
            
            rgb_pil = Image.fromarray(img_arr, mode="RGB")
            mask_pil = Image.fromarray(mask_arr, mode="L")
            
            rgba_pil = Image.merge("RGBA", (
                rgb_pil.getchannel('R'),
                rgb_pil.getchannel('G'),
                rgb_pil.getchannel('B'),
                mask_pil
            ))
            pil_canvas_frames.append(rgba_pil)
            
        # Pack frames back into cloned database
        try:
            save_mugen_animation_pil(
                cloned_sprites_db, shared_palette, cloned_actions, action_id,
                pil_canvas_frames, padding=padding, square_canvas=square_canvas
            )
        except Exception as e:
            return (f"Error packing animation: {str(e)}",)
            
        # Save character database
        upscaled_actions = {action_id: default_scale}
        try:
            save_mugen_character(
                cloned_sprites_db, shared_palette, cloned_actions,
                sff_out, air_in, air_out,
                upscaled_actions, default_scale=default_scale
            )
        except Exception as e:
            return (f"Error saving files: {str(e)}",)
            
        return (f"Successfully saved upscaled animation {action_id} to SFF: {sff_out} and AIR: {air_out}",)
