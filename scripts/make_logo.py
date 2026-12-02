"""Generates assets/logo.* (SVG, PNG sizes, ICO) - run: python scripts/make_logo.py   (needs Pillow)"""
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
OUT.mkdir(exist_ok=True)
S = 2048  # supersampled canvas, scaled down for crisp edges
STOPS = [(0.0, (14, 165, 233)), (0.5, (20, 184, 166)), (1.0, (43, 182, 115))]  # sky -> teal -> green


def grad(size):
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            for (t0, c0), (t1, c1) in zip(STOPS, STOPS[1:]):
                if t0 <= t <= t1:
                    k = (t - t0) / (t1 - t0)
                    px[x, y] = tuple(int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
                    break
    return img


def rr(draw, box, r, fill):
    draw.rounded_rectangle(box, radius=r, fill=fill)


def build():
    k = S / 512.0
    bg = grad(S).convert("RGBA")
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(112 * k), fill=255)
    art = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    boxes = [((190, 96, 452, 316), 90), ((130, 146, 392, 366), 150), ((70, 196, 332, 416), 255)]  # back, mid, front
    for (x0, y0, x1, y1), alpha in boxes:
        rr(d, tuple(int(v * k) for v in (x0, y0, x1, y1)), int(30 * k), (255, 255, 255, alpha))
    # front window details
    x0, y0, x1, y1 = (70, 196, 332, 416)
    d.rounded_rectangle(tuple(int(v * k) for v in (x0, y0, x1, y0 + 56)), radius=int(30 * k), fill=(245, 158, 11, 255))
    d.rectangle(tuple(int(v * k) for v in (x0, y0 + 30, x1, y0 + 56)), fill=(245, 158, 11, 255))
    for i, c in enumerate([(244, 63, 94, 255), (255, 255, 255, 255), (43, 182, 115, 255)]):
        cx, cy, r = x0 + 30 + i * 28, y0 + 28, 8
        d.ellipse(tuple(int(v * k) for v in (cx - r, cy - r, cx + r, cy + r)), fill=c)
    for j, w in enumerate([190, 130, 160]):
        yy = y0 + 86 + j * 36
        rr(d, tuple(int(v * k) for v in (x0 + 28, yy, x0 + 28 + w, yy + 16)), int(8 * k), (14, 165, 233, 235 - j * 25))
    art = Image.alpha_composite(bg, layer)
    art.putalpha(mask)
    return art


def main():
    full = build()
    for size in (512, 256, 128, 64, 48, 32, 16):
        full.resize((size, size), Image.LANCZOS).save(OUT / f"logo_{size}.png")
    full.resize((512, 512), Image.LANCZOS).save(OUT / "logo.png")
    full.resize((256, 256), Image.LANCZOS).save(OUT / "logo.ico",
                                               sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="SessionForge logo">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#0EA5E9"/><stop offset="0.5" stop-color="#14B8A6"/><stop offset="1" stop-color="#2BB673"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#g)"/>
  <rect x="190" y="96" width="262" height="220" rx="30" fill="#fff" fill-opacity="0.35"/>
  <rect x="130" y="146" width="262" height="220" rx="30" fill="#fff" fill-opacity="0.59"/>
  <rect x="70" y="196" width="262" height="220" rx="30" fill="#fff"/>
  <path d="M70 226a30 30 0 0 1 30-30h202a30 30 0 0 1 30 30v26H70z" fill="#F59E0B"/>
  <circle cx="100" cy="224" r="8" fill="#F43F5E"/><circle cx="128" cy="224" r="8" fill="#fff"/><circle cx="156" cy="224" r="8" fill="#2BB673"/>
  <rect x="98" y="282" width="190" height="16" rx="8" fill="#0EA5E9" fill-opacity="0.92"/>
  <rect x="98" y="318" width="130" height="16" rx="8" fill="#0EA5E9" fill-opacity="0.82"/>
  <rect x="98" y="354" width="160" height="16" rx="8" fill="#0EA5E9" fill-opacity="0.72"/>
</svg>
'''
    (OUT / "logo.svg").write_text(svg, encoding="utf-8")
    print("logo files written to", OUT)


if __name__ == "__main__":
    main()
