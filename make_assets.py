"""Generate the app icon and sidebar logo from assets/icon_source.png."""

from pathlib import Path

from PIL import Image

ASSETS = Path(__file__).resolve().parent / "assets"
SOURCE = ASSETS / "icon_source.png"
CONTENT_RATIO = 0.88  # subject fills 88% of the square, 6% breathing room
BG_TOLERANCE = 45


def corner_background(image: Image.Image) -> tuple[int, int, int]:
    """Average a few corner patches to estimate an opaque artwork background."""
    w, h = image.size
    patch = max(4, min(w, h) // 64)
    points = [(4, 4), (w - patch - 4, 4), (4, h - patch - 4),
              (w - patch - 4, h - patch - 4)]
    total = [0, 0, 0]
    count = 0
    for x0, y0 in points:
        for y in range(y0, y0 + patch):
            for x in range(x0, x0 + patch):
                pixel = image.getpixel((x, y))
                for i in range(3):
                    total[i] += pixel[i]
                count += 1
    return tuple(round(channel / count) for channel in total)


def content_box(image: Image.Image, background) -> tuple[int, int, int, int]:
    """Return the sampled bounding box of pixels differing from ``background``."""
    w, h = image.size
    step = max(1, min(w, h) // 512)
    xs: list[int] = []
    ys: list[int] = []
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = image.getpixel((x, y))[:3]
            if (abs(r - background[0]) + abs(g - background[1])
                    + abs(b - background[2])) > BG_TOLERANCE:
                xs.append(x)
                ys.append(y)
    if not xs:
        return (0, 0, w - 1, h - 1)
    return (min(xs), min(ys), max(xs), max(ys))


def build() -> None:
    """Regenerate ``logo.png`` and ``icon.ico`` from the source artwork."""
    source = Image.open(SOURCE).convert("RGBA")
    alpha = source.getchannel("A")

    if alpha.getextrema()[0] < 255:
        # Cut-out artwork: trim to the visible pixels, keep transparency.
        box = alpha.getbbox() or (0, 0, source.width, source.height)
        subject = source.crop(box)
        canvas_fill = (0, 0, 0, 0)
    else:
        background = corner_background(source)
        subject = source.crop(content_box(source, background))
        canvas_fill = background + (255,)

    subject_w, subject_h = subject.size
    side = round(max(subject_w, subject_h) / CONTENT_RATIO)
    canvas = Image.new("RGBA", (side, side), canvas_fill)
    canvas.alpha_composite(subject, ((side - subject_w) // 2,
                                     (side - subject_h) // 2))

    logo = canvas.resize((512, 512), Image.LANCZOS)
    logo.save(ASSETS / "logo.png")

    canvas.save(
        ASSETS / "icon.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
               (128, 128), (256, 256)],
    )
    print(f"assets written: {ASSETS}  (subject {subject_w}x{subject_h},"
          f" canvas {side}x{side})")


if __name__ == "__main__":
    build()
