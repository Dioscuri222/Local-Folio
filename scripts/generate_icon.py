"""Generate the multi-size Windows .ico brand icon for Local-Folio."""

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_ICO = ROOT / "assets" / "local-folio.ico"


def build_brand_icon(size: int = 512) -> Image.Image:
    """Draw the Local-Folio coffee-cup brand icon matching the SVG favicon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square badge (#efe6da fill, #e2d5c3 border)
    pad = int(size * 0.03)
    radius = int(size * 0.24)
    border_w = max(2, int(size * 0.045))
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill="#efe6da",
        outline="#e2d5c3",
        width=border_w,
    )

    # Coffee cup geometry in espresso brown (#8f4f24)
    stroke = max(3, int(size * 0.055))
    ink = "#8f4f24"

    # Cup body (rounded bottom U-shape)
    cup_left = int(size * 0.25)
    cup_right = int(size * 0.68)
    cup_top = int(size * 0.43)
    cup_bottom = int(size * 0.77)

    # Draw cup walls and rounded base using thick lines + arc
    r_base = int(size * 0.11)
    draw.line([(cup_left, cup_top), (cup_left, cup_bottom - r_base)], fill=ink, width=stroke)
    draw.line([(cup_right, cup_top), (cup_right, cup_bottom - r_base)], fill=ink, width=stroke)
    draw.line([(cup_left, cup_top), (cup_right, cup_top)], fill=ink, width=stroke)
    draw.arc(
        [cup_left, cup_bottom - 2 * r_base, cup_left + 2 * r_base, cup_bottom],
        start=90,
        end=180,
        fill=ink,
        width=stroke,
    )
    draw.arc(
        [cup_right - 2 * r_base, cup_bottom - 2 * r_base, cup_right, cup_bottom],
        start=0,
        end=90,
        fill=ink,
        width=stroke,
    )
    draw.line(
        [(cup_left + r_base, cup_bottom), (cup_right - r_base, cup_bottom)],
        fill=ink,
        width=stroke,
    )

    # Cup handle on the right
    handle_left = cup_right - int(stroke * 0.4)
    handle_right = int(size * 0.81)
    handle_top = int(size * 0.47)
    handle_bottom = int(size * 0.67)
    draw.arc(
        [handle_left - int(size * 0.08), handle_top, handle_right, handle_bottom],
        start=-90,
        end=90,
        fill=ink,
        width=stroke,
    )

    # Three vertical steam lines above cup
    steam_top = int(size * 0.23)
    steam_bottom = int(size * 0.34)
    for frac in (0.35, 0.465, 0.58):
        sx = int(size * frac)
        draw.line([(sx, steam_top), (sx, steam_bottom)], fill=ink, width=stroke)

    return img


def main() -> None:
    OUT_ICO.parent.mkdir(parents=True, exist_ok=True)
    master = build_brand_icon(512)
    sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(OUT_ICO, format="ICO", sizes=sizes)
    print(f"Generated {OUT_ICO} ({OUT_ICO.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
