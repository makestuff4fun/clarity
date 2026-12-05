#!/usr/bin/env python3
"""Build Clarity's Android launcher icon from the purple lightbulb (assets/icon/icon.png).

Rerun from budget/:  python3 tool/make_launcher_icon.py [--preview /tmp/clarity-purple-icon-preview.png]

Writes android/app/src/main/res/:
  drawable-nodpi/ic_launcher_fg.png   the bulb (arrow, $) on transparent, inside the 66/108 dp safe circle
  drawable-nodpi/ic_launcher_bg.png   the purple gradient and glow, full bleed, opaque, no white
  drawable-nodpi/ic_launcher_mono.png single-colour line art of the bulb, for Android themed icons
  mipmap-*/ic_launcher{,_round}.png   legacy icons (48-192 px) composed from bg + fg

How the bulb is separated: every background pixel of the source is purple (red > green), while every
bulb pixel (navy outline, pale blue glass, cyan arrow, white highlights) has green >= red. So the mask
is green - red > -12, keep the largest connected blob, fill its holes, smooth the edge. The background
is a least-squares fit (quadratic gradient + three gaussian glows around the bulb) to the purple
pixels only, so it extends to full bleed without the source's white rounded corners. Do NOT use
icon-adaptive-foreground.png: it is the whole square icon with white corners.
"""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy import ndimage

B = Path(__file__).resolve().parent.parent
SRC = B / "assets/icon/icon.png"
RES = B / "android/app/src/main/res"
N = 432                      # 108 dp at xxxhdpi
SAFE_R = 132                 # 66 dp diameter safe circle -> radius 132 px at 432
FIT_DISC = 0.44              # fit the background inside this radius of the source (fraction of width)
FIT_R = 122                  # keep the bulb a few px inside it
LEGACY = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def bulb_mask(rgb):
    r, g = rgb[..., 0].astype(int), rgb[..., 1].astype(int)
    m = (g - r) > -12
    # the source's rounded-square rim (white margin, grey shadow) also has green ~ red: the bulb
    # stays > 150 px from every edge of the 1024 source, so ignore a 110 px border
    k = rgb.shape[0] * 110 // 1024
    m[:k] = m[-k:] = False
    m[:, :k] = m[:, -k:] = False
    lab, n = ndimage.label(m)
    sizes = ndimage.sum(m, lab, range(1, n + 1))
    m = lab == (1 + int(np.argmax(sizes)))
    m = ndimage.binary_closing(m, iterations=3)
    m = ndimage.binary_fill_holes(m)
    m = ndimage.binary_opening(m, iterations=2)
    return m


def fit_background(rgb, mask, centre):
    """Per-channel least squares over the purple pixels (away from the bulb and the white corners)."""
    h, w = mask.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    r, g, b = (rgb[..., i].astype(int) for i in range(3))
    away = ~ndimage.binary_dilation(mask, iterations=6)
    purple = (r > g + 15) & (b > r) & (np.hypot(xx - w / 2, yy - h / 2) < FIT_DISC * w)
    sel = away & purple
    feats = features(xx[sel], yy[sel], centre, w)
    coefs = [np.linalg.lstsq(feats, rgb[..., i][sel].astype(float), rcond=None)[0] for i in range(3)]
    return coefs


def features(x, y, centre, w):
    u, v = (x - w / 2) / w, (y - w / 2) / w
    rr = ((x - centre[0]) ** 2 + (y - centre[1]) ** 2) / w ** 2
    return np.stack([np.ones_like(u), u, v, u * v, u * u, v * v,
                     np.exp(-rr / 0.02), np.exp(-rr / 0.06), np.exp(-rr / 0.18)], axis=-1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", default="/tmp/clarity-purple-icon-preview.png")
    a = ap.parse_args()

    src = Image.open(SRC).convert("RGB")
    rgb = np.asarray(src)
    W = rgb.shape[1]
    mask = bulb_mask(rgb)
    ys, xs = np.nonzero(mask)
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    reach = np.sqrt(((xs - cx) ** 2 + (ys - cy) ** 2).max())
    s = FIT_R / reach                         # output px per source px

    # foreground: source pixels, alpha from the mask (feathered), placed centred on 432
    alpha = Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2))
    rgba = src.copy()
    rgba.putalpha(alpha)
    box = (int(cx - reach) - 2, int(cy - reach) - 2, int(cx + reach) + 3, int(cy + reach) + 3)
    crop = rgba.crop(box)
    size = round(crop.width * s)
    crop = crop.resize((size, size), Image.LANCZOS)
    fg = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    ox = round(N / 2 - (cx - box[0]) * s)
    oy = round(N / 2 - (cy - box[1]) * s)
    fg.alpha_composite(crop, (ox, oy))
    fa = np.asarray(fg).copy()
    fa[fa[..., 3] == 0, :3] = 0
    fg = Image.fromarray(fa)

    # background: the fitted purple, evaluated at the source coordinates each output pixel maps to
    coefs = fit_background(rgb, mask, (cx, cy))
    oy_, ox_ = np.mgrid[0:N, 0:N].astype(float)
    sx, sy = cx + (ox_ + 0.5 - N / 2) / s, cy + (oy_ + 0.5 - N / 2) / s
    # beyond the fitted disc, hold the colour of its edge instead of extrapolating the quadratic
    dx, dy = sx - W / 2, sy - W / 2
    d = np.hypot(dx, dy)
    k = np.minimum(1, FIT_DISC * W / np.maximum(d, 1e-6))
    F = features(W / 2 + dx * k, W / 2 + dy * k, (cx, cy), W)
    bg = np.stack([F @ c for c in coefs], axis=-1)
    # stay purple, never near-white: green below red, blue capped, then clip to bytes
    bg[..., 2] = np.minimum(bg[..., 2], 225)
    bg[..., 0] = np.clip(bg[..., 0], 30, 200)
    bg[..., 1] = np.minimum(bg[..., 1], bg[..., 0] - 15)
    bg = np.clip(bg, 0, 255)
    bg = Image.fromarray(np.round(bg).astype(np.uint8), "RGB")

    # monochrome: the bulb's dark line work (outline, arrow, $, screw base) as one colour
    lum = np.asarray(fg.convert("L")).astype(float)
    line = np.clip((175 - lum) / 50, 0, 1) * (np.asarray(fg)[..., 3] / 255)
    mono = Image.new("RGBA", (N, N), (255, 255, 255, 0))
    mono.putalpha(Image.fromarray(np.round(line * 255).astype(np.uint8)))

    nod = RES / "drawable-nodpi"
    fg.save(nod / "ic_launcher_fg.png", optimize=True)
    bg.save(nod / "ic_launcher_bg.png", optimize=True)
    mono.save(nod / "ic_launcher_mono.png", optimize=True)

    full = bg.convert("RGBA")
    full.alpha_composite(fg)
    visible = full.crop((N // 6, N // 6, N - N // 6, N - N // 6))       # the 72 dp a launcher shows
    for d, px in LEGACY.items():
        sq = visible.resize((px, px), Image.LANCZOS)
        sq.save(RES / f"mipmap-{d}/ic_launcher.png", optimize=True)
        big = visible.resize((px * 4, px * 4), Image.LANCZOS)
        m = Image.new("L", big.size, 0)
        ImageDraw.Draw(m).ellipse((0, 0, big.width - 1, big.height - 1), fill=255)
        big.putalpha(m)
        big.resize((px, px), Image.LANCZOS).save(RES / f"mipmap-{d}/ic_launcher_round.png", optimize=True)

    if a.preview:
        preview(full).save(a.preview)
        print("preview:", a.preview)
    print(f"bulb {xs.max() - xs.min() + 1}x{ys.max() - ys.min() + 1} src px, scale {s:.3f}, "
          f"reach {reach * s:.0f}/{SAFE_R} px")


def preview(full):
    """512 px tall strip: the 108 dp layer under a circle mask and under a squircle mask."""
    out = Image.new("RGBA", (1024 + 48, 512 + 32), (236, 236, 236, 255))
    big = full.resize((512 * 108 // 72, 512 * 108 // 72), Image.LANCZOS)
    o = (big.width - 512) // 2
    big = big.crop((o, o, o + 512, o + 512))
    circ = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(circ).ellipse((0, 0, 511, 511), fill=255)
    yy, xx = np.mgrid[0:512, 0:512]
    sq = ((np.abs(xx - 255.5) / 256) ** 5 + (np.abs(yy - 255.5) / 256) ** 5) <= 1
    for i, m in enumerate((circ, Image.fromarray((sq * 255).astype(np.uint8)))):
        tile = big.copy()
        tile.putalpha(m)
        out.alpha_composite(tile, (16 + i * (512 + 16), 16))
    return out


if __name__ == "__main__":
    main()
