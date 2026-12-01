"""Generate crisp High-DPI Windows .ico and PNG brand icons for Local-Folio."""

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


def build_brand_icon(size: int = 1024) -> Image.Image:
    """Draw a bold, solid-silhouette Local-Folio coffee-cup icon on a 1024px master canvas."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    badge_fill = "#f3eadc"
    badge_border = "#d6c4ae"
    espresso = "#7a3e18"

    # Outer rounded square badge with minimal margin so Taskbar size matches Windows Terminal
    pad = int(size * 0.04)
    radius = int(size * 0.22)
    border_w = max(4, int(size * 0.028))
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=badge_fill,
        outline=badge_border,
        width=border_w,
    )

    # Solid C-shaped handle on the right (drawn before cup body so inner join is seamless)
    h_outer = [int(size * 0.54), int(size * 0.43), int(size * 0.84), int(size * 0.69)]
    h_inner = [int(size * 0.60), int(size * 0.49), int(size * 0.77), int(size * 0.63)]
    draw.ellipse(h_outer, fill=espresso)
    draw.ellipse(h_inner, fill=badge_fill)

    # Solid filled coffee-cup body (flat top + generous rounded bottom)
    cup_left = int(size * 0.21)
    cup_right = int(size * 0.68)
    cup_top = int(size * 0.39)
    cup_bottom = int(size * 0.76)
    cup_r = int(size * 0.16)
    draw.rounded_rectangle([cup_left, cup_top, cup_right, cup_bottom], radius=cup_r, fill=espresso)
    # Square off top corners of the cup body cleanly
    draw.rectangle([cup_left, cup_top, cup_right, cup_top + cup_r], fill=espresso)

    # Subtle cream highlight stripe on cup for crisp depth at small sizes
    hl_pad = int(size * 0.045)
    draw.rounded_rectangle(
        [cup_left + hl_pad, cup_top + int(size * 0.045), cup_left + hl_pad + int(size * 0.045), cup_bottom - int(size * 0.11)],
        radius=int(size * 0.022),
        fill="#a36238",
    )

    # Bold solid saucer pill underneath the cup
    saucer_top = int(size * 0.80)
    saucer_bottom = int(size * 0.865)
    draw.rounded_rectangle(
        [int(size * 0.17), saucer_top, int(size * 0.72), saucer_bottom],
        radius=int((saucer_bottom - saucer_top) / 2),
        fill=espresso,
    )

    # Two bold rounded-pill steam bars above the cup (readable even at 16px/24px)
    steam_w = int(size * 0.068)
    steam_top = int(size * 0.18)
    steam_bottom = int(size * 0.33)
    for cx_frac in (0.37, 0.52):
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

    # Save multi-resolution Windows .ico with explicit Lanczos downscaling
    ico_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    ico_256.save(OUT_ICO, format="ICO", sizes=ICO_SIZES)

    # Save crisp PNG layers for tkinter iconphoto()
    for sz in PNG_SIZES:
        out_png = ASSETS_DIR / f"icon-{sz}.png"
        master.resize((sz, sz), Image.Resampling.LANCZOS).save(out_png, format="PNG")

    print(f"Generated {OUT_ICO} ({OUT_ICO.stat().st_size} bytes) + {len(PNG_SIZES)} PNGs")


if __name__ == "__main__":
    main()
