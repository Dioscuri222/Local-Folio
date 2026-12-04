"""Generate crisp High-DPI Windows .ico and PNG brand icons matching the browser favicon."""

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
OUT_ICO = ASSETS_DIR / "local-folio.ico"

ICO_SIZES = [
    (16, 16),
    (20, 20),
    (24, 24),
    (32, 32),
    (40, 40),
    (48, 48),
    (64, 64),
    (128, 128),
    (256, 256),
]
PNG_SIZES = (256, 64, 48, 32, 16)


def _thick_arc(draw: ImageDraw.ImageDraw, bbox, start: float, end: float, fill: str, width: int) -> None:
    """Draw a smooth anti-aliased thick arc with rounded endcaps."""
    draw.arc(bbox, start=start, end=end, fill=fill, width=width)


def build_brand_icon(size: int = 1024) -> Image.Image:
    """Match exact browser favicon colors (#efe6da, #e2d5c3, #8f4f24) & clean outline geometry."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    badge_fill = "#efe6da"
    badge_border = "#e2d5c3"
    espresso = "#8f4f24"

    # Rounded square badge matching local-folio.html SVG favicon
    pad = int(size * 0.03)
    radius = int(size * 0.25)
    border_w = max(4, int(size * 0.042))
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=badge_fill,
        outline=badge_border,
        width=border_w,
    )

    stroke = max(4, int(size * 0.062))

    # Handle on the right (clean C-curve outline)
    h_box = [int(size * 0.56), int(size * 0.44), int(size * 0.80), int(size * 0.65)]
    _thick_arc(draw, h_box, start=-90, end=90, fill=espresso, width=stroke)

    # Coffee cup outline (flat top, rounded bottom U-shape)
    cup_left = int(size * 0.24)
    cup_right = int(size * 0.66)
    cup_top = int(size * 0.44)
    cup_bottom = int(size * 0.77)
    r_base = int(size * 0.14)

    # Outer & inner rounded rectangle approach gives ultra-clean corners with zero miter gaps
    draw.rounded_rectangle(
        [cup_left, cup_top, cup_right, cup_bottom],
        radius=r_base,
        fill=espresso,
    )
    draw.rectangle([cup_left, cup_top, cup_right, cup_top + r_base], fill=espresso)

    # Carve out inner cup area with badge_fill
    in_left = cup_left + stroke
    in_right = cup_right - stroke
    in_top = cup_top + stroke
    in_bottom = cup_bottom - stroke
    in_r = max(4, r_base - stroke)
    draw.rounded_rectangle(
        [in_left, in_top, in_right, in_bottom],
        radius=in_r,
        fill=badge_fill,
    )
    draw.rectangle([in_left, in_top, in_right, in_top + in_r], fill=badge_fill)

    # Three crisp rounded vertical steam bars above the cup
    steam_w = stroke
    steam_top = int(size * 0.24)
    steam_bottom = int(size * 0.36)
    for cx_frac in (0.35, 0.45, 0.55):
        cx = int(size * cx_frac)
        draw.rounded_rectangle(
            [cx - steam_w // 2, steam_top, cx + steam_w // 2, steam_bottom],
            radius=steam_w // 2,
            fill=espresso,
        )

    return img


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    master = build_brand_icon(1024)

    ico_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    ico_256.save(OUT_ICO, format="ICO", sizes=ICO_SIZES)

    for sz in PNG_SIZES:
        out_png = ASSETS_DIR / f"icon-{sz}.png"
        master.resize((sz, sz), Image.Resampling.LANCZOS).save(out_png, format="PNG")

    print(f"Generated {OUT_ICO} ({OUT_ICO.stat().st_size} bytes) + {len(PNG_SIZES)} PNGs")


if __name__ == "__main__":
    main()
