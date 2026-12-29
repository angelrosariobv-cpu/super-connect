"""Generate the Super Connect application icon and small UI assets.

Usage:
    python scripts/generate_icons.py

Produces:
    assets/icon.ico            multi-resolution Windows icon
    assets/icon.png            high-resolution PNG used by the README/UI
    src/ui/styles/chevron_down.png  combo-box arrow (QSS url is relative)
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
STYLES = ROOT / "src" / "ui" / "styles"
S = 1024  # supersampled master canvas


def _vertical_gradient(size: tuple[int, int], top: str, bottom: str) -> Image.Image:
    gradient = Image.linear_gradient("L").resize(size, Image.Resampling.BICUBIC)
    return ImageOps.colorize(gradient, black=top, white=bottom).convert("RGBA")


def _rounded_mask(size: int, box: tuple[int, int, int, int], radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    return mask


def _with_mask(layer: Image.Image, mask: Image.Image) -> Image.Image:
    result = layer.copy()
    alpha = ImageChops.multiply(result.getchannel("A"), mask)
    result.putalpha(alpha)
    return result


def _polygon_mask(points: list[tuple[int, int]]) -> Image.Image:
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).polygon(points, fill=255)
    return mask


def _draw_glyphs() -> tuple[Image.Image, Image.Image, Image.Image]:
    """Return (controller_layer, controller_glow, bolt_layer)."""

    # --- Controller mask: rounded body plus two rounded grips -------------
    glyph_mask = Image.new("L", (S, S), 0)
    draw = ImageDraw.Draw(glyph_mask)
    draw.rounded_rectangle((100, 345, 630, 590), radius=118, fill=255)
    draw.line([(190, 535), (150, 724)], fill=255, width=164)
    draw.ellipse((62, 636, 238, 812), fill=255)
    draw.line([(550, 535), (588, 724)], fill=255, width=164)
    draw.ellipse((502, 636, 678, 812), fill=255)

    controller = _vertical_gradient((S, S), "#FFFFFF", "#A8C8FF")
    controller.putalpha(glyph_mask)

    # Soft cool glow behind the controller.
    glow_alpha = glyph_mask.filter(ImageFilter.GaussianBlur(64))
    controller_glow = Image.new("RGBA", (S, S), (40, 120, 255, 0))
    controller_glow.putalpha(glow_alpha.point(lambda value: int(value * 0.55)))

    # --- Cutouts (D-pad, buttons, sticks) in dark navy ---------------------
    details = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(details)
    navy = (14, 25, 46, 255)
    # D-pad on the left.
    d.rounded_rectangle((156, 438, 286, 478), radius=19, fill=navy)
    d.rounded_rectangle((201, 393, 241, 523), radius=19, fill=navy)
    # ABXY dots on the right.
    dots = [
        ((560, 438), (40, 224, 255, 255)),
        ((582, 481), (255, 207, 63, 255)),
        ((560, 524), (255, 94, 122, 255)),
        ((538, 481), (92, 255, 157, 255)),
    ]
    for (cx, cy), color in dots:
        d.ellipse((cx - 25, cy - 25, cx + 25, cy + 25), fill=color)
    # Thumbsticks.
    for cx in (346, 438):
        d.ellipse((cx - 33, 552 - 33, cx + 33, 552 + 33), fill=navy)
        d.ellipse((cx - 20, 552 - 20, cx + 20, 552 + 20), fill=(80, 122, 196, 255))
    # Subtle center status light.
    d.ellipse((378, 414, 414, 450), fill=(28, 216, 242, 255))
    controller = Image.alpha_composite(controller, details)

    # --- Lightning bolt (neon orange) --------------------------------------
    bolt_points = [
        (704, 108),
        (430, 560),
        (606, 560),
        (520, 916),
        (846, 432),
        (652, 432),
        (752, 108),
    ]
    bolt_mask = _polygon_mask(bolt_points).filter(ImageFilter.GaussianBlur(1.2))
    bolt = _vertical_gradient((S, S), "#FFE36A", "#FF6A1A")
    bolt.putalpha(bolt_mask)
    return controller, controller_glow, bolt


def build_master_icon() -> Image.Image:
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # Rounded-square silhouette with a deep navy gradient.
    outer_mask = _rounded_mask(S, (36, 36, S - 36, S - 36), 232)
    background = _vertical_gradient((S, S), "#15233D", "#060A12")

    # Ambient neon glows clipped to the tile.
    ambient = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    a = ImageDraw.Draw(ambient)
    a.ellipse((-120, -180, 560, 520), fill=(32, 108, 255, 170))
    a.ellipse((520, 560, 1120, 1160), fill=(255, 96, 32, 190))
    a.ellipse((610, -160, 1140, 360), fill=(122, 72, 255, 100))
    ambient = ambient.filter(ImageFilter.GaussianBlur(150))
    ambient = _with_mask(ambient, outer_mask)
    tile = Image.alpha_composite(background, ambient)
    tile = _with_mask(tile, outer_mask)
    canvas = Image.alpha_composite(canvas, tile)

    # Thin luminous inner border.
    border = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border)
    bd.rounded_rectangle((40, 40, S - 40, S - 40), radius=228, outline=(146, 190, 255, 92), width=9)
    bd.rounded_rectangle((58, 58, S - 58, S - 58), radius=212, outline=(255, 255, 255, 20), width=3)
    canvas = Image.alpha_composite(canvas, _with_mask(border, outer_mask))

    controller, controller_glow, bolt = _draw_glyphs()

    # Draw controller slightly left/up so the bolt reads as the hero shape.
    controller_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    controller_layer.alpha_composite(controller_glow, (-18, 36))
    controller_layer.alpha_composite(controller_glow, (-18, 36))
    controller_layer.alpha_composite(controller, (-18, 36))
    canvas = Image.alpha_composite(canvas, controller_layer)

    # Bolt glow + bolt.
    bolt_glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bolt_alpha = bolt.getchannel("A").filter(ImageFilter.GaussianBlur(42))
    bolt_glow.putalpha(bolt_alpha.point(lambda value: int(value * 0.95)))
    bolt_glow_color = Image.new("RGBA", (S, S), (255, 112, 24, 0))
    bolt_glow_color.putalpha(bolt_glow.getchannel("A"))
    canvas = Image.alpha_composite(canvas, bolt_glow_color)
    # Crisp dark edge under the bolt for separation, then the gradient fill.
    edge_mask = bolt.getchannel("A").filter(ImageFilter.MaxFilter(13))
    edge = Image.new("RGBA", (S, S), (33, 12, 8, 0))
    edge.putalpha(edge_mask.point(lambda value: int(value * 0.55)))
    canvas = Image.alpha_composite(canvas, edge)
    canvas = Image.alpha_composite(canvas, bolt)

    # Small highlight along the upper-left of the bolt.
    highlight = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.line([(690, 160), (498, 498)], fill=(255, 255, 255, 125), width=11)
    highlight.putalpha(ImageChops.multiply(highlight.getchannel("A"), bolt.getchannel("A")))
    canvas = Image.alpha_composite(canvas, highlight)

    # Final safety: nothing outside the rounded tile.
    canvas.putalpha(ImageChops.multiply(canvas.getchannel("A"), outer_mask))
    return canvas


def build_chevron() -> Image.Image:
    chevron = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(chevron)
    draw.line([(14, 23), (32, 41), (50, 23)], fill=(148, 163, 184, 255), width=7, joint="curve")
    return chevron


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    STYLES.mkdir(parents=True, exist_ok=True)

    master = build_master_icon()
    png_path = ASSETS / "icon.png"
    master.resize((512, 512), Image.Resampling.LANCZOS).save(png_path, format="PNG")

    ico_path = ASSETS / "icon.ico"
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    preview_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
        master.resize((512, 512), Image.Resampling.LANCZOS).save(preview_dir / "icon_preview.png")

    chevron = build_chevron()
    chevron.resize((24, 24), Image.Resampling.LANCZOS).save(STYLES / "chevron_down.png")

    print(f"Generated {png_path.relative_to(ROOT)}")
    print(f"Generated {ico_path.relative_to(ROOT)} ({ico_path.stat().st_size:,} bytes)")
    print(f"Generated {(STYLES / 'chevron_down.png').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
