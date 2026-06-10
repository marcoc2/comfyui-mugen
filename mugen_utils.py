import os
import struct
import io
import re
from PIL import Image, ImageDraw, ImageFont

class ActionList(list):
    def __init__(self, *args, name="", **kwargs):
        super().__init__(*args, **kwargs)
        self.name = name

def parse_air_file(air_path):
    """
    Parses a MUGEN AIR file and returns a dictionary of actions.
    Key: action_id (int)
    Value: list of frames, where each frame is a dict with group, image, offset_x, offset_y, duration, flip, blending.
    """
    actions = {}
    current_action = None
    action_header_re = re.compile(r'\[\s*Begin\s+Action\s+(\d+)\s*\]', re.IGNORECASE)
    
    last_comment = ""
    
    with open(air_path, 'r', errors='ignore') as f:
        for line in f:
            raw_line = line.strip()
            
            comment_idx = line.find(';')
            comment_text = ""
            if comment_idx != -1:
                comment_text = line[comment_idx+1:].strip()
                line = line[:comment_idx]
            line = line.strip()
            
            if not line:
                if comment_text and not comment_text.startswith('-') and not comment_text.startswith('='):
                    last_comment = comment_text
                continue
                
            header_match = action_header_re.match(line)
            if header_match:
                action_id = int(header_match.group(1))
                name = comment_text if comment_text else last_comment
                current_action = ActionList(name=name)
                actions[action_id] = current_action
                last_comment = "" # reset
                continue
                
            if current_action is not None:
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 5:
                    try:
                        group = int(parts[0])
                        image = int(parts[1])
                        offset_x = int(parts[2])
                        offset_y = int(parts[3])
                        duration = int(parts[4])
                        flip = parts[5] if len(parts) > 5 else ''
                        blending = parts[6] if len(parts) > 6 else ''
                        
                        current_action.append({
                            'group': group,
                            'image': image,
                            'offset_x': offset_x,
                            'offset_y': offset_y,
                            'duration': duration,
                            'flip': flip,
                            'blending': blending
                        })
                    except ValueError:
                        pass
    return actions

def load_sff_database(sff_path):
    """
    Reads a MUGEN SFF v1.01 file and returns a dictionary of sprites.
    Key: (group, image)
    Value: dict containing sprite header fields and the loaded PIL Image (Mode P/L).
    Also returns the shared palette (bytes of length 768).
    """
    sprites_db = {}
    sprites_list = []
    shared_palette = None
    
    with open(sff_path, 'rb') as f:
        header_data = f.read(512)
        if len(header_data) < 512:
            raise ValueError("File is too small to be a MUGEN SFF file")
            
        signature = header_data[0:12]
        if signature != b'ElecbyteSpr\x00':
            raise ValueError(f"Invalid MUGEN SFF signature: {signature}")
            
        verlo3, verlo2, verlo1, verhi = struct.unpack('<BBBB', header_data[12:16])
        if verhi != 1:
            # If SFF v2, raise error for MVP, or handle separately if needed.
            raise ValueError(f"SFF version with verhi={verhi} is not supported. MVP only supports SFF v1.x")
            
        group_total, image_total, next_subfile = struct.unpack('<III', header_data[16:28])
        
        offset = next_subfile
        count = 0
        
        # 1. Read all subfile headers
        while offset:
            f.seek(offset)
            sub_header = f.read(32)
            if len(sub_header) < 32:
                break
                
            next_sf, length, axisx, axisy, groupno, imageno, index, palette = struct.unpack(
                '<IIhhHHHB', sub_header[0:19]
            )
            
            sprite_entry = {
                'group': groupno,
                'image': imageno,
                'axisx': axisx,
                'axisy': axisy,
                'offset': offset + 32,
                'length': length,
                'index': index,
                'palette': palette,
                'raw_image': None
            }
            
            sprites_list.append(sprite_entry)
            sprites_db[(groupno, imageno)] = sprite_entry
            
            offset = next_sf
            count += 1
            
        # 2. Read raw image data for non-linked sprites
        for entry in sprites_list:
            if entry['length'] > 0:
                f.seek(entry['offset'])
                pcx_data = f.read(entry['length'])
                try:
                    img = Image.open(io.BytesIO(pcx_data))
                    if img.mode == 'L':
                        img = img.convert('P')
                    entry['raw_image'] = img
                    entry['pcx_data'] = pcx_data
                    
                    # Store the first valid palette we find as the shared palette
                    if shared_palette is None and img.palette:
                        shared_palette = img.getpalette()
                except Exception as e:
                    # Ignore corrupted sprites or dummy ones
                    pass
                    
        # 3. Resolve linked sprites
        for entry in sprites_list:
            if entry['length'] == 0:
                parent_idx = entry['index']
                if parent_idx < len(sprites_list):
                    entry['raw_image'] = sprites_list[parent_idx]['raw_image']
                    
    return sprites_db, shared_palette

def create_error_image(message, details=None, width=512, height=256):
    img = Image.new('RGBA', (width, height), (35, 25, 25, 255))
    draw = ImageDraw.Draw(img)
    
    try:
        font_title = ImageFont.truetype("arial.ttf", 18)
        font_body = ImageFont.truetype("arial.ttf", 14)
        font_detail = ImageFont.truetype("arial.ttf", 12)
    except Exception:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()
        font_detail = ImageFont.load_default()
        
    # Draw simple border
    draw.rectangle([(2, 2), (width - 3, height - 3)], outline=(255, 100, 100, 255), width=2)
    
    # Draw header
    draw.text((20, 20), "MUGEN EXTRACTOR ERROR", fill=(255, 100, 100, 255), font=font_title)
    
    # Draw main message
    draw.text((20, 55), message, fill=(255, 255, 255, 255), font=font_body)
    
    if details:
        y = 95
        for detail in details:
            draw.text((20, y), detail, fill=(200, 200, 200, 255), font=font_detail)
            y += 22
            
    return img

def get_animation_frames_pil(sprites_db, shared_palette, actions, action_id, padding=10, square_canvas=False):
    """
    Given parsed SFF database and AIR actions, returns a list of PIL Images (RGBA)
    representing the aligned frames of the animation.
    """
    err_w = 512
    err_h = 512 if square_canvas else 256
    
    available_action_ids = sorted(list(actions.keys()))
    
    if action_id not in actions:
        msg = f"Action ID {action_id} not found in AIR file"
        details = [
            f"Available Action IDs: {', '.join(map(str, available_action_ids[:15]))}" + ("..." if len(available_action_ids) > 15 else ""),
            "Check LoadMugenCharacter node output for the full list.",
            "Please enter a valid Action ID in GetMugenAnimation node."
        ]
        print(f"[Mugen] Error: {msg}")
        return [create_error_image(msg, details, width=err_w, height=err_h)]
        
    frames = actions[action_id]
    if not frames:
        msg = f"Action ID {action_id} has no frames defined"
        details = [
            "This action exists in the AIR file but contains no frames.",
            "Please select another Action ID."
        ]
        print(f"[Mugen] Error: {msg}")
        return [create_error_image(msg, details, width=err_w, height=err_h)]
        
    # 1. Calculate bounding box of all frames to align them
    bboxes = []
    valid_frames = []
    
    for f_idx, frame in enumerate(frames):
        group = frame['group']
        image = frame['image']
        
        if group == -1:
            # Dummy frame
            continue
            
        key = (group, image)
        if key not in sprites_db:
            continue
            
        sprite_entry = sprites_db[key]
        raw_img = sprite_entry['raw_image']
        if raw_img is None:
            continue
            
        w, h = raw_img.size
        axisx = sprite_entry['axisx']
        axisy = sprite_entry['axisy']
        offset_x = frame['offset_x']
        offset_y = frame['offset_y']
        
        # Left, Right, Top, Bottom relative to player origin (0, 0)
        # Flip mode from AIR
        flip_mode = frame['flip'].upper()
        
        min_x = -axisx + offset_x
        max_x = -axisx + offset_x + w
        min_y = -axisy + offset_y
        max_y = -axisy + offset_y + h
        
        bboxes.append((min_x, max_x, min_y, max_y))
        valid_frames.append((frame, sprite_entry))
        
    if not bboxes:
        msg = f"No valid sprites found for Action ID {action_id}"
        details = [
            "The action is defined, but none of its group/image keys",
            "exist in the loaded SFF sprite database.",
            f"Check if SFF and AIR match. Frame keys: " + ", ".join(f"({f['group']},{f['image']})" for f in frames[:5]) + ("..." if len(frames) > 5 else "")
        ]
        print(f"[Mugen] Error: {msg}")
        return [create_error_image(msg, details, width=err_w, height=err_h)]
        
    # Global bounding box
    global_min_x = min(b[0] for b in bboxes)
    global_max_x = max(b[1] for b in bboxes)
    global_min_y = min(b[2] for b in bboxes)
    global_max_y = max(b[3] for b in bboxes)
    
    canvas_w = (global_max_x - global_min_x) + (2 * padding)
    canvas_h = (global_max_y - global_min_y) + (2 * padding)
    
    if square_canvas:
        max_dim = max(canvas_w, canvas_h)
        canvas_w = max_dim
        canvas_h = max_dim
        
        # Adjust offset to center the character bounding box inside the square canvas
        offset_x_centering = (max_dim - ((global_max_x - global_min_x) + (2 * padding))) // 2
        offset_y_centering = (max_dim - ((global_max_y - global_min_y) + (2 * padding))) // 2
    else:
        offset_x_centering = 0
        offset_y_centering = 0
        
    pil_frames = []
    
    # 2. Render each frame onto the common canvas
    for frame, sprite_entry in valid_frames:
        raw_img = sprite_entry['raw_image']
        w, h = raw_img.size
        axisx = sprite_entry['axisx']
        axisy = sprite_entry['axisy']
        offset_x = frame['offset_x']
        offset_y = frame['offset_y']
        
        img_copy = raw_img.copy()
        if sprite_entry['palette'] == 1 and shared_palette:
            img_copy.putpalette(shared_palette)
            
        rgba_img = img_copy.convert('RGBA')
        
        # Apply transparency (index 0)
        orig_pixels = img_copy.load()
        rgba_pixels = rgba_img.load()
        for y in range(h):
            for x in range(w):
                if orig_pixels[x, y] == 0:
                    rgba_pixels[x, y] = (0, 0, 0, 0)
                    
        # Apply flip if specified in AIR file
        flip_mode = frame['flip'].upper()
        if 'H' in flip_mode and 'V' in flip_mode:
            rgba_img = rgba_img.transpose(Image.Transpose.ROTATE_180)
        elif 'H' in flip_mode:
            rgba_img = rgba_img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        elif 'V' in flip_mode:
            rgba_img = rgba_img.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        # Place on canvas
        canvas = Image.new('RGBA', (canvas_w, canvas_h), (0, 0, 0, 0))
        
        paste_x = (-axisx + offset_x) - global_min_x + padding + offset_x_centering
        paste_y = (-axisy + offset_y) - global_min_y + padding + offset_y_centering
        
        canvas.paste(rgba_img, (paste_x, paste_y), rgba_img)
        pil_frames.append(canvas)
        
    return pil_frames

def upscale_air_line(line, scale=4):
    """
    Upscales collision boxes and frame line offsets in a single line from the AIR file.
    """
    ending = ""
    if line.endswith("\r\n"):
        ending = "\r\n"
        line = line[:-2]
    elif line.endswith("\n"):
        ending = "\n"
        line = line[:-1]
    elif line.endswith("\r"):
        ending = "\r"
        line = line[:-1]
        
    comment_idx = line.find(';')
    comment = ""
    code_part = line
    if comment_idx != -1:
        code_part = line[:comment_idx]
        comment = line[comment_idx:]
        
    code_part_stripped = code_part.strip()
    if not code_part_stripped:
        return line + ending
        
    # 1. Match collision box coordinate line (e.g. Clsn2[0] = -49, -80, 64, 1)
    clsn_match = re.match(
        r'^(\s*Clsn[12](?:Default)?\s*\[\s*\d+\s*\]\s*=\s*)(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)(.*)$',
        code_part,
        re.IGNORECASE
    )
    if clsn_match:
        prefix = clsn_match.group(1)
        x1 = int(clsn_match.group(2)) * scale
        y1 = int(clsn_match.group(3)) * scale
        x2 = int(clsn_match.group(4)) * scale
        y2 = int(clsn_match.group(5)) * scale
        suffix = clsn_match.group(6)
        return f"{prefix}{x1},{y1},{x2},{y2}{suffix}{comment}{ending}"
        
    # 2. Match frame line (e.g. group, image, offset_x, offset_y, duration[, flip, blending])
    frame_match = re.match(
        r'^(\s*)(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)(.*)$',
        code_part
    )
    if frame_match:
        indent = frame_match.group(1)
        group = frame_match.group(2)
        image = frame_match.group(3)
        ox = int(frame_match.group(4)) * scale
        oy = int(frame_match.group(5)) * scale
        dur = frame_match.group(6)
        suffix = frame_match.group(7)
        return f"{indent}{group},{image}, {ox},{oy}, {dur}{suffix}{comment}{ending}"
        
    return line + ending

def custom_quantize(rgba_img, orig_palette):
    import numpy as np
    
    # 1. Convert RGBA to RGB and use PIL's built-in fast C-quantization
    rgb_img = rgba_img.convert('RGB')
    
    # Create template palette image
    pal_img = Image.new('P', (1, 1))
    pal_img.putpalette(orig_palette)
    
    # Fast C-quantize
    quantized = rgb_img.quantize(palette=pal_img)
    
    # 2. Get numpy arrays for fast manipulation
    px = np.array(quantized)
    alpha = np.array(rgba_img.getchannel('A'))
    
    # 3. Force transparent pixels (alpha < 128) to index 0
    px[alpha < 128] = 0
    
    # 4. Force opaque pixels that got mapped to index 0 to map to the next closest color
    palette_colors = [tuple(orig_palette[i*3:(i+1)*3]) for i in range(256)]
    bg_color = palette_colors[0]
    
    best_fallback = 1
    min_dist = 999999
    for i in range(1, len(palette_colors)):
        dist = sum((bg_color[c] - palette_colors[i][c])**2 for c in range(3))
        if dist < min_dist:
            min_dist = dist
            best_fallback = i
            
    px[(alpha >= 128) & (px == 0)] = best_fallback
    
    # Convert numpy back to PIL Image
    img_out = Image.fromarray(px, mode='P')
    img_out.putpalette(orig_palette)
    return img_out

def save_mugen_animation_pil(sprites_db, shared_palette, actions, action_id, pil_canvas_frames, padding=10, square_canvas=False):
    import math
    
    if action_id not in actions:
        raise ValueError(f"Action ID {action_id} not found in actions")
        
    original_frames = actions[action_id]
    
    # 0. Cache original sprite metadata to avoid in-place state mutation issues
    orig_sprites_meta = {}
    for key, sprite_entry in sprites_db.items():
        if sprite_entry.get('raw_image') is not None:
            w, h = sprite_entry['raw_image'].size
            pal = sprite_entry['raw_image'].getpalette()
        else:
            w, h = 1, 1
            pal = None
        orig_sprites_meta[key] = {
            'w': w,
            'h': h,
            'axisx': sprite_entry['axisx'],
            'axisy': sprite_entry['axisy'],
            'palette': pal
        }
        
    bboxes = []
    valid_frames_info = []
    
    for f_idx, frame in enumerate(original_frames):
        group = frame['group']
        image = frame['image']
        
        if group == -1:
            continue
            
        key = (group, image)
        if key not in orig_sprites_meta:
            continue
            
        meta = orig_sprites_meta[key]
        w, h = meta['w'], meta['h']
        axisx = meta['axisx']
        axisy = meta['axisy']
        offset_x = frame['offset_x']
        offset_y = frame['offset_y']
        
        min_x = -axisx + offset_x
        max_x = -axisx + offset_x + w
        min_y = -axisy + offset_y
        max_y = -axisy + offset_y + h
        
        bboxes.append((min_x, max_x, min_y, max_y))
        valid_frames_info.append((frame, key))
        
    if not bboxes:
        return
        
    global_min_x = min(b[0] for b in bboxes)
    global_max_x = max(b[1] for b in bboxes)
    global_min_y = min(b[2] for b in bboxes)
    global_max_y = max(b[3] for b in bboxes)
    
    canvas_w = (global_max_x - global_min_x) + (2 * padding)
    canvas_h = (global_max_y - global_min_y) + (2 * padding)
    
    # Determine spatial scale
    new_w, new_h = pil_canvas_frames[0].size
    original_canvas_dim = max(canvas_w, canvas_h) if square_canvas else canvas_w
    processed_canvas_dim = new_w
    scale_spatial = max(1, round(processed_canvas_dim / original_canvas_dim))
    print(f"[Mugen] Detected spatial scale: {scale_spatial}x")
    
    N = len(original_frames)
    M = len(pil_canvas_frames)
    print(f"[Mugen] Temporal mapping: {N} original frames -> {M} processed frames")
    
    new_frames = ActionList(name=getattr(original_frames, 'name', ''))
    
    # Distribute durations
    new_durations = [1] * M
    for i in range(N):
        orig_dur = original_frames[i]['duration']
        start_j = round(i * M / N)
        end_j = round((i + 1) * M / N)
        sub_count = end_j - start_j
        if sub_count <= 0:
            continue
            
        if orig_dur == -1:
            for sj in range(start_j, end_j - 1):
                new_durations[sj] = 1
            new_durations[end_j - 1] = -1
            continue
            
        base_dur = orig_dur // sub_count
        rem = orig_dur % sub_count
        for sub_idx in range(sub_count):
            sj = start_j + sub_idx
            dur_val = base_dur + 1 if sub_idx < rem else base_dur
            new_durations[sj] = max(1, dur_val)
            
    # Centering offsets if square_canvas is True
    if square_canvas:
        max_dim = max(canvas_w, canvas_h)
        offset_x_centering = (max_dim - canvas_w) // 2
        offset_y_centering = (max_dim - canvas_h) // 2
    else:
        offset_x_centering = 0
        offset_y_centering = 0
        
    # Group and base image numbering for new intermediate frames
    target_group = valid_frames_info[0][0]['group']
    existing_image_nos = [k[1] for k in orig_sprites_meta.keys() if k[0] == target_group]
    next_img_no = max(existing_image_nos) + 1 if existing_image_nos else 1000
    
    orig_palettes = {}
    for frame, key in valid_frames_info:
        meta = orig_sprites_meta[key]
        pal = meta['palette']
        if pal:
            orig_palettes[key] = pal
                
    def lerp(val1, val2, t):
        return val1 * (1.0 - t) + val2 * t
        
    for j in range(M):
        if M > 1 and N > 1:
            r = j * (N - 1) / (M - 1)
        else:
            r = 0.0
            
        left_idx = int(math.floor(r))
        right_idx = int(math.ceil(r))
        t = r - left_idx
        
        left_frame = original_frames[left_idx]
        right_frame = original_frames[right_idx]
        
        if left_frame['group'] == -1 or right_frame['group'] == -1:
            new_frames.append({
                'group': -1,
                'image': 0,
                'offset_x': round(lerp(left_frame['offset_x'], right_frame['offset_x'], t) * scale_spatial),
                'offset_y': round(lerp(left_frame['offset_y'], right_frame['offset_y'], t) * scale_spatial),
                'duration': new_durations[j],
                'flip': left_frame['flip'] if t < 0.5 else right_frame['flip'],
                'blending': left_frame['blending'] if t < 0.5 else right_frame['blending']
            })
            continue
            
        key_left = (left_frame['group'], left_frame['image'])
        key_right = (right_frame['group'], right_frame['image'])
        
        if key_left not in orig_sprites_meta or key_right not in orig_sprites_meta:
            continue
            
        meta_left = orig_sprites_meta[key_left]
        meta_right = orig_sprites_meta[key_right]
        
        w_l, h_l = meta_left['w'], meta_left['h']
        w_r, h_r = meta_right['w'], meta_right['h']
        
        interp_w = round(lerp(w_l, w_r, t))
        interp_h = round(lerp(h_l, h_r, t))
        
        interp_axisx = round(lerp(meta_left['axisx'], meta_right['axisx'], t))
        interp_axisy = round(lerp(meta_left['axisy'], meta_right['axisy'], t))
        
        # Calculate paste coordinates using original cached pivots
        paste_x_l = (-meta_left['axisx'] + left_frame['offset_x']) - global_min_x + padding + offset_x_centering
        paste_y_l = (-meta_left['axisy'] + left_frame['offset_y']) - global_min_y + padding + offset_y_centering
        
        paste_x_r = (-meta_right['axisx'] + right_frame['offset_x']) - global_min_x + padding + offset_x_centering
        paste_y_r = (-meta_right['axisy'] + right_frame['offset_y']) - global_min_y + padding + offset_y_centering
        
        interp_paste_x = lerp(paste_x_l, paste_x_r, t)
        interp_paste_y = lerp(paste_y_l, paste_y_r, t)
        
        crop_x1 = round(interp_paste_x * scale_spatial)
        crop_y1 = round(interp_paste_y * scale_spatial)
        crop_x2 = crop_x1 + round(interp_w * scale_spatial)
        crop_y2 = crop_y1 + round(interp_h * scale_spatial)
        
        cropped_sprite = pil_canvas_frames[j].crop((crop_x1, crop_y1, crop_x2, crop_y2))
        
        flip_mode = left_frame['flip'] if t < 0.5 else right_frame['flip']
        flip_mode = flip_mode.upper()
        if 'H' in flip_mode and 'V' in flip_mode:
            cropped_sprite = cropped_sprite.transpose(Image.Transpose.ROTATE_180)
        elif 'H' in flip_mode:
            cropped_sprite = cropped_sprite.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        elif 'V' in flip_mode:
            cropped_sprite = cropped_sprite.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            
        orig_pal = orig_palettes.get(key_left) if t < 0.5 else orig_palettes.get(key_right)
        if not orig_pal:
            orig_pal = shared_palette
            
        quantized_sprite = custom_quantize(cropped_sprite, orig_pal)
        
        pcx_buf = io.BytesIO()
        quantized_sprite.save(pcx_buf, format="PCX")
        pcx_bytes = pcx_buf.getvalue()
        
        if t < 0.01:
            g_no, i_no = key_left
        elif t > 0.99:
            g_no, i_no = key_right
        else:
            g_no = target_group
            i_no = next_img_no
            next_img_no += 1
            
        sprites_db[(g_no, i_no)] = {
            'group': g_no,
            'image': i_no,
            'axisx': round(interp_axisx * scale_spatial),
            'axisy': round(interp_axisy * scale_spatial),
            'offset': 0,
            'length': len(pcx_bytes),
            'index': 0,
            'palette': 1 if shared_palette else 0,
            'raw_image': quantized_sprite,
            'pcx_data': pcx_bytes,
            'upscaled': True
        }
        
        new_frames.append({
            'group': g_no,
            'image': i_no,
            'offset_x': round(lerp(left_frame['offset_x'], right_frame['offset_x'], t) * scale_spatial),
            'offset_y': round(lerp(left_frame['offset_y'], right_frame['offset_y'], t) * scale_spatial),
            'duration': new_durations[j],
            'flip': flip_mode,
            'blending': left_frame['blending'] if t < 0.5 else right_frame['blending']
        })
        
    actions[action_id] = new_frames

def save_mugen_character(sprites_db, shared_palette, actions, sff_path_out, air_path_in, air_path_out, upscaled_actions, default_scale=4):
    sorted_keys = sorted(list(sprites_db.keys()))
    total_sprites = len(sorted_keys)
    
    print(f"[Mugen] Saving SFF to {sff_path_out} ({total_sprites} sprites total)")
    with open(sff_path_out, 'wb') as f:
        f.write(b'ElecbyteSpr\x00')
        f.write(struct.pack('<BBBB', 1, 0, 1, 1))
        
        unique_groups = len(set(key[0] for key in sorted_keys))
        f.write(struct.pack('<III', unique_groups, total_sprites, 512))
        f.write(b'\x00' * 484)
        
        current_offset = 512
        for idx, key in enumerate(sorted_keys):
            if idx % 100 == 0:
                print(f"[Mugen] SFF save progress: {idx}/{total_sprites} sprites written...")
                
            entry = sprites_db[key]
            
            new_axisx = entry['axisx']
            new_axisy = entry['axisy']
            pcx_data = entry.get('pcx_data', b"")
            length = entry['length']
            
            if not entry.get('upscaled', False) and default_scale > 1:
                new_axisx = entry['axisx'] * default_scale
                new_axisy = entry['axisy'] * default_scale
                if length > 0 and entry.get('raw_image') is not None:
                    img = entry['raw_image']
                    if img.mode == 'L':
                        img = img.convert('P')
                    new_w = img.size[0] * default_scale
                    new_h = img.size[1] * default_scale
                    img_scaled = img.resize((new_w, new_h), Image.Resampling.NEAREST)
                    
                    pcx_buf = io.BytesIO()
                    img_scaled.save(pcx_buf, format="PCX")
                    pcx_data = pcx_buf.getvalue()
                    length = len(pcx_data)
                    
            if idx == len(sorted_keys) - 1:
                next_sf = 0
            else:
                next_sf = current_offset + 32 + length
                
            header_19 = struct.pack(
                '<IIhhHHHB',
                next_sf,
                length,
                new_axisx,
                new_axisy,
                entry['group'],
                entry['image'],
                entry.get('index', 0),
                entry['palette']
            )
            header_32 = header_19 + b'\x00' * 13
            f.write(header_32)
            
            if length > 0 and pcx_data:
                f.write(pcx_data)
                
            current_offset = next_sf
            
    print("[Mugen] SFF saved successfully.")
    
    # Save AIR
    print(f"[Mugen] Saving AIR to {air_path_out}")
    lines = []
    with open(air_path_in, 'r', errors='ignore') as f:
        lines = f.readlines()
        
    out_lines = []
    action_header_re = re.compile(r'^\[\s*Begin\s+Action\s+(\d+)\s*\]', re.IGNORECASE)
    
    current_action_id = None
    action_written = False
    
    def write_new_action_frames(out_lines, frames):
        for frame in frames:
            flip_str = f", {frame['flip']}" if frame['flip'] else ""
            blending_str = f", {frame['blending']}" if frame['blending'] else ""
            out_lines.append(f"  {frame['group']},{frame['image']}, {frame['offset_x']},{frame['offset_y']}, {frame['duration']}{flip_str}{blending_str}\n")
            
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        raw_line = line.strip()
        
        header_match = action_header_re.match(raw_line)
        if header_match:
            if current_action_id in upscaled_actions and not action_written:
                write_new_action_frames(out_lines, actions[current_action_id])
                action_written = True
                
            current_action_id = int(header_match.group(1))
            action_written = False
            out_lines.append(line)
            idx += 1
            continue
            
        if current_action_id is not None:
            scale = upscaled_actions.get(current_action_id, default_scale)
            
            comment_idx = line.find(';')
            code_part = line[:comment_idx] if comment_idx != -1 else line
            code_part_stripped = code_part.strip()
            
            frame_match = re.match(
                r'^\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)',
                code_part_stripped
            )
            
            if frame_match:
                if current_action_id not in upscaled_actions:
                    out_lines.append(upscale_air_line(line, default_scale))
                else:
                    if not action_written:
                        write_new_action_frames(out_lines, actions[current_action_id])
                        action_written = True
                idx += 1
                continue
                
            clsn_match = re.match(
                r'^\s*Clsn[12](?:Default)?\s*\[\s*\d+\s*\]\s*=\s*',
                code_part_stripped,
                re.IGNORECASE
            )
            if clsn_match:
                out_lines.append(upscale_air_line(line, scale))
                idx += 1
                continue
                
            out_lines.append(line)
            idx += 1
            continue
            
        out_lines.append(line)
        idx += 1
        
    if current_action_id in upscaled_actions and not action_written:
        write_new_action_frames(out_lines, actions[current_action_id])
        
    with open(air_path_out, 'w', encoding='utf-8', errors='ignore') as f:
        f.writelines(out_lines)
        
    print("[Mugen] AIR saved successfully.")
