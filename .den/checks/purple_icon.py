#!/usr/bin/env python3
"""clarity/purple-icon: the launcher icon is the purple lightbulb (the About page's icon).

    purple_icon.py --res budget/android/app/src/main/res [--apk APK --aapt2 PATH]

Source tree: fg (transparent corners, opaque bulb inside the 66/108 dp safe circle), bg (opaque,
purple dominant with hue 250-290, no near-white), mono present, both adaptive XMLs point at the three
layers, legacy mipmaps the right size and purple dominant. APK: the drawable-nodpi layers in the
built APK are the tree's files byte for byte.
"""
import argparse
import colorsys
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument("--res", required=True)
ap.add_argument("--apk")
ap.add_argument("--aapt2")
a = ap.parse_args()
res = Path(a.res)
nod = res / "drawable-nodpi"
fail = []


def hue_purple(rgb):
    r, g, b = (c / 255 for c in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return 250 <= h * 360 <= 290 and s > 0.2


def purple_share(im, alpha_min=200):
    im = im.convert("RGBA").resize((64, 64))
    px = [p for p in im.getdata() if p[3] >= alpha_min]
    return sum(hue_purple(p) for p in px) / max(len(px), 1), len(px)


layers = {k: nod / f"ic_launcher_{k}.png" for k in ("fg", "bg", "mono")}
for k, p in layers.items():
    if not p.is_file():
        fail.append(f"{p} missing")

if not fail:
    # foreground
    fg = Image.open(layers["fg"]).convert("RGBA").resize((432, 432))
    A = fg.getchannel("A").load()
    corners = max(A[x, y] for x in (0, 1, 430, 431) for y in (0, 1, 430, 431))
    if corners > 8:
        fail.append(f"fg corners are not transparent (alpha {corners})")
    out = inside = 0
    for y in range(0, 432, 2):
        for x in range(0, 432, 2):
            if A[x, y] > 32:
                if (x - 216) ** 2 + (y - 216) ** 2 > 132 ** 2:
                    out += 1
                else:
                    inside += 1
    if out:
        fail.append(f"fg has {out} opaque samples outside the 66/108 dp safe circle")
    if inside < 0.25 * (3.1416 * 66 ** 2):
        fail.append(f"fg bulb too small or missing ({inside} opaque samples inside the safe circle)")
    if A[216, 216] < 250:
        fail.append("fg centre is not opaque: no bulb in the middle")
    # the bulb is pale blue glass with a navy outline: its opaque pixels are not purple
    share, n = purple_share(fg)
    if share > 0.2:
        fail.append(f"fg opaque pixels are {share:.0%} purple: background baked into the foreground")

    # background
    bg = Image.open(layers["bg"]).convert("RGBA")
    amin = bg.getchannel("A").getextrema()[0]
    if amin < 255:
        fail.append(f"bg is not fully opaque (min alpha {amin})")
    bpx = list(bg.convert("RGB").getdata())
    white = sum(1 for p in bpx if min(p) > 200)
    if white:
        fail.append(f"bg has {white} near-white pixels")
    share, _ = purple_share(bg)
    if share < 0.9:
        fail.append(f"bg is only {share:.0%} purple (hue 250-290)")

    # monochrome
    mono = Image.open(layers["mono"]).convert("RGBA")
    ma = mono.getchannel("A")
    if ma.getextrema()[1] < 200 or ma.getextrema()[0] > 8:
        fail.append("mono layer has no silhouette on transparency")

# adaptive XML
for n in ("ic_launcher", "ic_launcher_round"):
    x = res / "mipmap-anydpi-v26" / f"{n}.xml"
    t = x.read_text() if x.is_file() else ""
    for tag, k in (("background", "bg"), ("foreground", "fg"), ("monochrome", "mono")):
        if not re.search(rf'<{tag}\s+android:drawable="@drawable/ic_launcher_{k}"', t):
            fail.append(f"{x}: no <{tag} android:drawable=\"@drawable/ic_launcher_{k}\">")

# legacy mipmaps
for d, px in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
    for n in ("ic_launcher", "ic_launcher_round"):
        p = res / f"mipmap-{d}" / f"{n}.png"
        if not p.is_file():
            fail.append(f"{p} missing")
            continue
        im = Image.open(p)
        if im.size != (px, px):
            fail.append(f"{p} is {im.size}, want {px}x{px}")
        share, _ = purple_share(im)
        if share < 0.4:
            fail.append(f"{p} is only {share:.0%} purple")

if a.apk and not fail:
    rt = subprocess.run([a.aapt2, "dump", "resources", a.apk], capture_output=True, text=True).stdout
    z = zipfile.ZipFile(a.apk)
    for k, p in layers.items():
        m = re.search(rf"drawable/ic_launcher_{k}\n(?:\s+\(.*\) \(file\) (\S+) type=PNG\n?)+", rt)
        files = re.findall(r"\(file\) (\S+) type=PNG", m.group(0)) if m else []
        if not files:
            fail.append(f"{a.apk}: no drawable/ic_launcher_{k} PNG in the resource table")
        for f in files:
            if z.read(f) != p.read_bytes():
                fail.append(f"{a.apk}: {f} is not {p.name} byte for byte")
    if not fail:
        print("apk: fg/bg/mono layers match the tree byte for byte")

if fail:
    sys.exit("purple icon FAILED:\n- " + "\n- ".join(fail))
print("purple icon: source tree OK")
