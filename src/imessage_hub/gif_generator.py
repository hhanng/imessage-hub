"""Local animated GIF generator for iMessage Hub (zero API keys required).

Supports three modes:
1. Text / Sticker / Meme GIF (`generate_text_gif`): animated reaction/caption GIFs
   with Vietnamese + English Unicode font support, themes, and motion styles.
2. Image-to-GIF (`generate_image_gif`): animate any local photo or AI-generated image
   with smooth looping motion (`bounce`, `zoom`, `shake`, `spin`, `float`, `party`)
   and optional caption overlay.
3. Video-to-GIF (`generate_video_gif`): convert a short local video clip into a
   palette-optimized looping GIF via `ffmpeg`.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from imessage_hub.gif_search import MAX_GIF_BYTES
from imessage_hub.security import validate_attachment_path

THEMES: dict[str, dict[str, Any]] = {
    "pink": {
        "bg_top": (255, 226, 236),
        "bg_bottom": (255, 183, 197),
        "text": (31, 42, 27),
        "outline": (255, 255, 255),
        "accent": (224, 141, 160),
        "particles": [(255, 255, 255), (255, 122, 162), (255, 209, 102), (224, 141, 160)],
    },
    "neon": {
        "bg_top": (15, 18, 38),
        "bg_bottom": (38, 16, 66),
        "text": (255, 255, 255),
        "outline": (255, 62, 165),
        "accent": (56, 239, 255),
        "particles": [(56, 239, 255), (255, 62, 165), (173, 255, 47), (255, 214, 10)],
    },
    "dark": {
        "bg_top": (24, 24, 28),
        "bg_bottom": (42, 42, 50),
        "text": (248, 248, 250),
        "outline": (12, 12, 16),
        "accent": (255, 183, 197),
        "particles": [(255, 183, 197), (160, 216, 255), (255, 230, 128), (220, 220, 230)],
    },
    "pastel": {
        "bg_top": (232, 244, 255),
        "bg_bottom": (246, 228, 255),
        "text": (45, 42, 68),
        "outline": (255, 255, 255),
        "accent": (155, 125, 220),
        "particles": [(255, 179, 198), (160, 216, 255), (255, 223, 138), (181, 234, 215)],
    },
    "gold": {
        "bg_top": (36, 26, 14),
        "bg_bottom": (88, 60, 18),
        "text": (255, 245, 204),
        "outline": (42, 24, 4),
        "accent": (255, 208, 70),
        "particles": [(255, 215, 0), (255, 245, 180), (255, 170, 50), (255, 255, 255)],
    },
    "mint": {
        "bg_top": (224, 252, 240),
        "bg_bottom": (166, 235, 212),
        "text": (20, 58, 46),
        "outline": (255, 255, 255),
        "accent": (36, 160, 125),
        "particles": [(255, 255, 255), (36, 160, 125), (255, 209, 102), (104, 211, 178)],
    },
}

_FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _slugify(text: str, fallback: str = "custom-gif") -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (clean[:36] or fallback)


def _make_gradient(width: int, height: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    base = Image.new("RGB", (width, height))
    pixels = base.load()
    denom = max(1, height - 1)
    for y in range(height):
        t = y / denom
        r = int(top[0] + (bottom[0] - top[0]) * t)
        g = int(top[1] + (bottom[1] - top[1]) * t)
        b = int(top[2] + (bottom[2] - top[2]) * t)
        for x in range(width):
            pixels[x, y] = (r, g, b)
    return base


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> list[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _fit_text_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: int,
    max_height: int,
    start_size: int = 58,
    min_size: int = 20,
) -> tuple[Any, list[str], int]:
    for size in range(start_size, min_size - 1, -4):
        font = _load_font(size)
        lines = _wrap_text(draw, text, font, max_width)
        line_h = int(size * 1.24)
        total_h = line_h * len(lines)
        widest = max((draw.textbbox((0, 0), line, font=font)[2] for line in lines), default=0)
        if total_h <= max_height and widest <= max_width:
            return font, lines, line_h
    font = _load_font(min_size)
    return font, _wrap_text(draw, text, font, max_width), int(min_size * 1.24)


def _draw_outlined_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    *,
    font: Any,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int],
    stroke_width: int = 3,
) -> None:
    draw.text(
        xy,
        text,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=outline,
        anchor="mm",
    )


def _draw_particles(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    height: int,
    frame_idx: int,
    num_frames: int,
    style: str,
    palette: list[tuple[int, int, int]],
) -> None:
    phase = (frame_idx / max(1, num_frames)) * 2 * math.pi
    count = 24 if style in {"confetti", "party"} else 14
    for i in range(count):
        color = palette[i % len(palette)]
        seed_x = ((i * 73 + 29) % 100) / 100.0
        seed_y = ((i * 41 + 17) % 100) / 100.0
        if style in {"confetti", "party"}:
            x = int((seed_x * width + math.sin(phase + i) * 18) % width)
            y = int(((seed_y + frame_idx / max(1, num_frames)) % 1.0) * height)
            w = 7 + (i % 5)
            h = 4 + (i % 4)
            draw.rounded_rectangle([x, y, x + w, y + h], radius=2, fill=color)
        else:
            x = int(seed_x * width + math.cos(phase + i * 0.9) * 12)
            y = int(seed_y * height + math.sin(phase + i * 1.1) * 12)
            r = 3 + int(3 * (0.5 + 0.5 * math.sin(phase * 2 + i)))
            if style == "sparkle":
                draw.line([(x - r * 2, y), (x + r * 2, y)], fill=color, width=2)
                draw.line([(x, y - r * 2), (x, y + r * 2)], fill=color, width=2)
            else:
                draw.ellipse([x - r, y - r, x + r, y + r], fill=color)


def _save_frames_as_gif(
    frames: list[Image.Image],
    *,
    dest_dir: Path,
    slug: str,
    fps: int,
) -> dict[str, Any]:
    if not frames:
        raise ValueError("Cannot save GIF with zero frames.")
    dest_dir.mkdir(parents=True, exist_ok=True)
    duration_ms = max(30, int(round(1000 / max(1, fps))))

    palette_frames = [
        frame.convert("RGB").quantize(colors=128, method=Image.Quantize.MEDIANCUT)
        for frame in frames
    ]
    digest = hashlib.sha256(f"{slug}:{len(frames)}:{fps}:{frames[0].size}".encode("utf-8")).hexdigest()[:10]
    out_path = dest_dir / f"{_slugify(slug)}-{digest}.gif"

    palette_frames[0].save(
        out_path,
        save_all=True,
        append_images=palette_frames[1:],
        duration=duration_ms,
        loop=0,
        optimize=True,
    )
    size_bytes = out_path.stat().st_size
    if size_bytes > MAX_GIF_BYTES:
        out_path.unlink(missing_ok=True)
        raise ValueError(f"Generated GIF exceeded {MAX_GIF_BYTES // (1024 * 1024)} MB limit.")

    header = out_path.read_bytes()[:6]
    if header not in {b"GIF87a", b"GIF89a"}:
        out_path.unlink(missing_ok=True)
        raise ValueError("Generated file did not produce a valid GIF header.")

    return {
        "path": str(out_path),
        "bytes": size_bytes,
        "frames": len(frames),
        "fps": fps,
        "width": frames[0].width,
        "height": frames[0].height,
    }


def generate_text_gif(
    text: str,
    dest_dir: Path,
    *,
    subtitle: str = "",
    style: str = "bounce",
    theme: str = "pink",
    width: int = 480,
    height: int = 320,
    fps: int = 12,
    num_frames: int = 18,
) -> dict[str, Any]:
    """Generate an animated text/reaction/meme GIF locally using Pillow."""
    cleaned_text = (text or "").strip()
    if not cleaned_text:
        raise ValueError("Provide non-empty `text` to generate a text GIF.")

    style_key = (style or "bounce").strip().lower()
    theme_cfg = THEMES.get((theme or "pink").strip().lower(), THEMES["pink"])
    w = max(240, min(int(width), 640))
    h = max(180, min(int(height), 640))
    clamped_fps = max(6, min(int(fps), 20))
    clamped_frames = max(8, min(int(num_frames), 36))

    bg = _make_gradient(w, h, theme_cfg["bg_top"], theme_cfg["bg_bottom"])
    probe = ImageDraw.Draw(bg)
    main_font, lines, line_h = _fit_text_lines(
        probe,
        cleaned_text,
        max_width=int(w * 0.84),
        max_height=int(h * (0.56 if subtitle else 0.72)),
    )
    sub_font = _load_font(max(16, int(h * 0.065))) if subtitle.strip() else None

    frames: list[Image.Image] = []
    for idx in range(clamped_frames):
        frame = bg.copy()
        draw = ImageDraw.Draw(frame)
        phase = (idx / clamped_frames) * 2 * math.pi

        _draw_particles(
            draw,
            width=w,
            height=h,
            frame_idx=idx,
            num_frames=clamped_frames,
            style=style_key,
            palette=theme_cfg["particles"],
        )

        # Subtle animated card border
        pad = 12
        draw.rounded_rectangle(
            [pad, pad, w - pad, h - pad],
            radius=22,
            outline=theme_cfg["accent"],
            width=3,
        )

        total_text_h = line_h * len(lines)
        base_y = (h / 2) - (total_text_h / 2) + (line_h / 2) - (16 if subtitle.strip() else 0)

        for li, line in enumerate(lines):
            x_off = 0.0
            y_off = 0.0
            if style_key == "bounce":
                y_off = -abs(math.sin(phase)) * 14
            elif style_key == "wave":
                y_off = math.sin(phase + li * 0.9) * 10
                x_off = math.cos(phase + li * 0.7) * 6
            elif style_key == "pulse":
                y_off = math.sin(phase) * 5
            elif style_key == "meme":
                y_off = math.sin(phase * 2) * 3

            _draw_outlined_text(
                draw,
                (w / 2 + x_off, base_y + li * line_h + y_off),
                line,
                font=main_font,
                fill=theme_cfg["text"],
                outline=theme_cfg["outline"],
                stroke_width=3,
            )

        if subtitle.strip() and sub_font is not None:
            _draw_outlined_text(
                draw,
                (w / 2, h - 40 + math.sin(phase) * 3),
                subtitle.strip()[:60],
                font=sub_font,
                fill=theme_cfg["accent"],
                outline=theme_cfg["outline"],
                stroke_width=2,
            )

        frames.append(frame)

    info = _save_frames_as_gif(frames, dest_dir=dest_dir, slug=cleaned_text, fps=clamped_fps)
    info.update({"mode": "text", "style": style_key, "theme": theme})
    return info


def generate_image_gif(
    image_path: str,
    dest_dir: Path,
    *,
    text: str = "",
    motion: str = "bounce",
    theme: str = "pink",
    width: int = 480,
    fps: int = 12,
    num_frames: int = 18,
) -> dict[str, Any]:
    """Animate any validated local image into a looping GIF with optional caption overlay."""
    validated = validate_attachment_path(image_path)
    motion_key = (motion or "bounce").strip().lower()
    theme_cfg = THEMES.get((theme or "pink").strip().lower(), THEMES["pink"])
    target_w = max(240, min(int(width), 640))
    clamped_fps = max(6, min(int(fps), 20))
    clamped_frames = max(8, min(int(num_frames), 36))

    with Image.open(validated.path) as raw_img:
        src = raw_img.convert("RGBA")
        aspect = src.height / max(1, src.width)
        target_h = max(180, min(int(round(target_w * aspect)), 640))
        src = src.resize((target_w, target_h), Image.Resampling.LANCZOS)

    bg = _make_gradient(target_w, target_h, theme_cfg["bg_top"], theme_cfg["bg_bottom"])
    caption = (text or "").strip()
    cap_font = _load_font(max(20, int(target_h * 0.085))) if caption else None

    frames: list[Image.Image] = []
    for idx in range(clamped_frames):
        phase = (idx / clamped_frames) * 2 * math.pi
        canvas = bg.copy().convert("RGBA")
        img = src

        if motion_key == "zoom":
            scale = 1.0 + 0.08 * (0.5 + 0.5 * math.sin(phase))
            nw, nh = int(target_w * scale), int(target_h * scale)
            scaled = img.resize((nw, nh), Image.Resampling.LANCZOS)
            left = (nw - target_w) // 2
            top = (nh - target_h) // 2
            canvas.alpha_composite(scaled.crop((left, top, left + target_w, top + target_h)))
        elif motion_key == "spin":
            angle = (idx / clamped_frames) * 360.0
            rot = img.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
            canvas.alpha_composite(rot)
        elif motion_key == "shake":
            dx = int(round(math.sin(phase * 3) * 10))
            dy = int(round(math.cos(phase * 2) * 5))
            canvas.alpha_composite(img, dest=(dx, dy))
        elif motion_key == "float":
            dy = int(round(math.sin(phase) * 10))
            canvas.alpha_composite(img, dest=(0, dy))
        else:  # bounce or party
            dy = int(round(-abs(math.sin(phase)) * 14))
            canvas.alpha_composite(img, dest=(0, dy))

        rgb = canvas.convert("RGB")
        draw = ImageDraw.Draw(rgb)
        if motion_key == "party":
            _draw_particles(
                draw,
                width=target_w,
                height=target_h,
                frame_idx=idx,
                num_frames=clamped_frames,
                style="party",
                palette=theme_cfg["particles"],
            )
        if caption and cap_font is not None:
            _draw_outlined_text(
                draw,
                (target_w / 2, target_h - max(28, int(target_h * 0.1))),
                caption[:70],
                font=cap_font,
                fill=(255, 255, 255),
                outline=(18, 18, 22),
                stroke_width=3,
            )
        frames.append(rgb)

    info = _save_frames_as_gif(
        frames,
        dest_dir=dest_dir,
        slug=caption or validated.path.stem,
        fps=clamped_fps,
    )
    info.update({"mode": "image", "motion": motion_key, "source_image": str(validated.path)})
    return info


def generate_video_gif(
    video_path: str,
    dest_dir: Path,
    *,
    start_seconds: float = 0.0,
    duration_seconds: float = 4.0,
    width: int = 420,
    fps: int = 12,
) -> dict[str, Any]:
    """Convert a short local video clip into a palette-optimized looping GIF using ffmpeg."""
    validated = validate_attachment_path(video_path)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg is not installed. Install with: brew install ffmpeg")

    dest_dir.mkdir(parents=True, exist_ok=True)
    start = max(0.0, float(start_seconds))
    dur = max(0.5, min(float(duration_seconds), 12.0))
    clamped_w = max(200, min(int(width), 640))
    clamped_fps = max(6, min(int(fps), 20))

    digest = hashlib.sha256(f"{validated.sha256}:{start}:{dur}:{clamped_w}:{clamped_fps}".encode()).hexdigest()[:10]
    out_path = dest_dir / f"{_slugify(validated.path.stem)}-{digest}.gif"

    with tempfile.TemporaryDirectory() as tmpdir:
        palette_path = Path(tmpdir) / "palette.png"
        vf_base = f"fps={clamped_fps},scale={clamped_w}:-1:flags=lanczos"

        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-ss",
                str(start),
                "-t",
                str(dur),
                "-i",
                str(validated.path),
                "-vf",
                f"{vf_base},palettegen",
                str(palette_path),
            ],
            capture_output=True,
            check=True,
            timeout=45,
        )
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-ss",
                str(start),
                "-t",
                str(dur),
                "-i",
                str(validated.path),
                "-i",
                str(palette_path),
                "-lavfi",
                f"{vf_base} [x]; [x][1:v] paletteuse",
                str(out_path),
            ],
            capture_output=True,
            check=True,
            timeout=45,
        )

    size_bytes = out_path.stat().st_size
    if size_bytes > MAX_GIF_BYTES:
        out_path.unlink(missing_ok=True)
        raise ValueError(f"Generated video GIF exceeded {MAX_GIF_BYTES // (1024 * 1024)} MB limit. Try shorter duration or smaller width.")

    return {
        "mode": "video",
        "path": str(out_path),
        "bytes": size_bytes,
        "fps": clamped_fps,
        "width": clamped_w,
        "duration_seconds": dur,
        "source_video": str(validated.path),
    }
