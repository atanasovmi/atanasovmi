"""Draw every picture on the profile page.

    python tools/build_assets.py

Needs numpy, fontTools and the open fonts TeX Gyre Pagella, Inter and
JetBrains Mono. Text is turned into outlines, so the SVGs look the same on
every machine. Set FONT_DIR if the fonts live somewhere unusual.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import numpy as np
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

# --------------------------------------------------------------------------
# Colours (blue and sand, the same pair as the quote card at the bottom)
# --------------------------------------------------------------------------
THEMES = {
    "dark": dict(
        bg="#0D1A2B", bg2="#12253E", border="#24456A", grid="#7DB4E8",
        grid_op=0.07, ink="#F6EFDD", muted="#94ADC8", blue="#3A86C8",
        blue_lo="#2F6599", blue_hi="#79B8F0", sand="#E8D5A8", slate="#9AA6B4",
        violet="#A595E0", teal="#4FBFA8", coral="#E8907A", tile="#10213A",
    ),
    "light": dict(
        bg="#FCFAF4", bg2="#F5F0E3", border="#E3D9C0", grid="#3A86C8",
        grid_op=0.10, ink="#12304F", muted="#566C86", blue="#3A86C8",
        blue_lo="#1F5A8F", blue_hi="#86B9E6", sand="#B7812A", slate="#7A828C",
        violet="#6F5BC0", teal="#238B78", coral="#BE573F", tile="#FFFDF8",
    ),
}


# --------------------------------------------------------------------------
# Fonts: glyph outlines with kerning
# --------------------------------------------------------------------------
def find_font(filename: str) -> Path:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    roots = [
        Path(os.environ["FONT_DIR"]) if os.environ.get("FONT_DIR") else None,
        local / "Programs" / "MiKTeX" / "fonts" / "opentype" / "public",
        local / "Microsoft" / "Windows" / "Fonts",
        Path("C:/Windows/Fonts"),
        Path("/usr/local/texlive"),
        Path("/usr/share/texmf/fonts/opentype/public"),
        Path("/usr/share/fonts"),
        home / "Library" / "Fonts",
    ]
    for root in roots:
        if root and root.is_dir():
            for hit in root.rglob(filename):
                return hit
    raise FileNotFoundError(f"{filename} not found; set FONT_DIR")


def pair_kerning(font: TTFont):
    """Return kern(left, right) in font units, read from the GPOS 'kern' feature."""
    if "GPOS" not in font:
        return lambda a, b: 0
    table = font["GPOS"].table
    wanted = set()
    for record in table.FeatureList.FeatureRecord:
        if record.FeatureTag == "kern":
            wanted.update(record.Feature.LookupListIndex)
    subtables = []
    for index in sorted(wanted):
        lookup = table.LookupList.Lookup[index]
        for sub in lookup.SubTable:
            kind = lookup.LookupType
            if kind == 9:
                kind, sub = sub.ExtensionLookupType, sub.ExtSubTable
            if kind == 2:
                subtables.append((sub, {g: i for i, g in enumerate(sub.Coverage.glyphs)}))

    def kern(a: str, b: str) -> int:
        for sub, coverage in subtables:
            if a not in coverage:
                continue
            if sub.Format == 1:
                for pair in sub.PairSet[coverage[a]].PairValueRecord:
                    if pair.SecondGlyph == b:
                        return getattr(pair.Value1, "XAdvance", 0) or 0
            else:
                c1 = sub.ClassDef1.classDefs.get(a, 0)
                c2 = sub.ClassDef2.classDefs.get(b, 0)
                value = sub.Class1Record[c1].Class2Record[c2].Value1
                return (getattr(value, "XAdvance", 0) or 0) if value else 0
        return 0

    return kern


class Face:
    def __init__(self, key: str, filename: str):
        self.key = key
        font = TTFont(find_font(filename))
        self.glyphs = font.getGlyphSet()
        self.cmap = font.getBestCmap()
        self.upm = font["head"].unitsPerEm
        self.kern = pair_kerning(font)
        self._paths: dict[str, str] = {}

    def layout(self, text: str, tracking: float = 0.0):
        """Glyph names with their x positions (font units) and the total width."""
        x, previous, out = 0.0, None, []
        for char in text:
            name = self.cmap.get(ord(char), ".notdef")
            if previous:
                x += self.kern(previous, name)
            out.append((name, x))
            x += self.glyphs[name].width + tracking * self.upm
            previous = name
        return out, x - tracking * self.upm

    def outline(self, name: str) -> str:
        if name not in self._paths:
            pen = SVGPathPen(self.glyphs)
            self.glyphs[name].draw(pen)
            self._paths[name] = pen.getCommands()
        return self._paths[name]

    def width(self, text: str, size: float, tracking: float = 0.0) -> float:
        return self.layout(text, tracking)[1] * size / self.upm


FACES = {
    "serif": Face("s", "texgyrepagella-regular.otf"),
    "sans": Face("a", "Inter-Regular.otf"),
    "semi": Face("b", "Inter-SemiBold.otf"),
    "mono": Face("m", "JetBrainsMono-Regular.otf"),
}


# --------------------------------------------------------------------------
# A very small SVG canvas
# --------------------------------------------------------------------------
def n(value: float) -> str:
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


class Canvas:
    def __init__(self, width: int, height: int, title: str, desc: str):
        self.w, self.h = width, height
        self.title, self.desc = title, desc
        self.defs: list[str] = []
        self.glyph_defs: dict[str, str] = {}
        self.body: list[str] = []
        self.css: list[str] = []

    def add(self, markup: str):
        self.body.append(markup)

    def text(self, x, y, string, face="sans", size=20, fill="#000", anchor="start",
             tracking=0.0, opacity=None, cls=None):
        font = FACES[face]
        placed, units = font.layout(string, tracking)
        scale = size / font.upm
        if anchor == "middle":
            x -= units * scale / 2
        elif anchor == "end":
            x -= units * scale
        uses = []
        for name, offset in placed:
            path = font.outline(name)
            if not path:
                continue
            key = f"{font.key}{name}".replace(".", "_")
            self.glyph_defs[key] = path
            uses.append(f'<use href="#{key}" x="{n(offset)}"/>')
        extra = f' fill-opacity="{opacity}"' if opacity is not None else ""
        group = (f'<g transform="translate({n(x)} {n(y)}) scale({scale:.5f} {-scale:.5f})" '
                 f'fill="{fill}"{extra}>{"".join(uses)}</g>')
        self.add(f'<g class="{cls}">{group}</g>' if cls else group)

    def card(self, t, radius=22):
        """Rounded background with faint graph paper."""
        w, h = self.w, self.h
        self.defs.append(
            f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{t["bg"]}"/>'
            f'<stop offset="1" stop-color="{t["bg2"]}"/></linearGradient>'
            f'<pattern id="paper" width="30" height="30" patternUnits="userSpaceOnUse">'
            f'<path d="M30 0H0V30" fill="none" stroke="{t["grid"]}" '
            f'stroke-opacity="{t["grid_op"]}"/></pattern>'
        )
        self.add(f'<rect x=".75" y=".75" width="{w - 1.5}" height="{h - 1.5}" rx="{radius}" '
                 f'fill="url(#bg)"/>')
        self.add(f'<rect x=".75" y=".75" width="{w - 1.5}" height="{h - 1.5}" rx="{radius}" '
                 f'fill="url(#paper)" stroke="{t["border"]}" stroke-width="1.5"/>')

    def save(self, filename: str):
        glyphs = "".join(f'<path id="{k}" d="{d}"/>' for k, d in sorted(self.glyph_defs.items()))
        css = "".join(self.css)
        if css:
            css += "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" height="{self.h}" role="img" aria-labelledby="t d">'
            f'<title id="t">{self.title}</title><desc id="d">{self.desc}</desc>'
            f"<style>{css}</style><defs>{''.join(self.defs)}{glyphs}</defs>"
            f"{''.join(self.body)}</svg>\n"
        )
        (ASSETS / filename).write_text(svg, encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------
# Banner: many possible paths from one starting point
# --------------------------------------------------------------------------
PATHS, STEPS, SEED = 200, 80, 2022  # 2022: the year I started at the bank


def simulate() -> np.ndarray:
    """Geometric Brownian motion, returned as log(S_t / S_0)."""
    mu, sigma = 0.07, 0.34
    dt = 1 / STEPS
    z = np.random.default_rng(SEED).standard_normal((PATHS, STEPS))
    log_s = np.cumsum((mu - 0.5 * sigma**2) * dt + sigma * math.sqrt(dt) * z, axis=1)
    return np.hstack([np.zeros((PATHS, 1)), log_s])


def polyline(xs, ys) -> str:
    """Compact path: absolute start, then relative steps without rounding drift."""
    px, py = round(float(xs[0]), 1), round(float(ys[0]), 1)
    parts = [f"M{n(px)} {n(py)}l"]
    for x, y in zip(xs[1:], ys[1:]):
        dx, dy = round(float(x) - px, 1), round(float(y) - py, 1)
        parts.append(f"{n(dx)} {n(dy)} ")
        px, py = round(px + dx, 1), round(py + dy, 1)
    return "".join(parts).rstrip()


def fan(c: Canvas, t, x0, x1, y0, half_height, hist_width):
    log_s = simulate()
    scale = half_height / np.abs(log_s).max()  # nothing gets clipped
    ys = y0 - log_s * scale
    xs = np.linspace(x0, x1, STEPS + 1)
    end = log_s[:, -1]
    low, high = np.quantile(end, [0.33, 0.67])

    # The highlighted path: finishes well, without being the luckiest one.
    target = np.quantile(end, 0.86)
    calm = [i for i in range(PATHS) if log_s[i].min() > -0.12]
    hero = min(calm, key=lambda i: abs(end[i] - target))

    delays = np.random.default_rng(SEED + 1).integers(0, 8, PATHS)
    for i in range(PATHS):
        if i == hero:
            continue
        colour = t["blue_lo"] if end[i] < low else t["blue_hi"] if end[i] > high else t["blue"]
        c.add(f'<path class="p d{delays[i]}" pathLength="1" stroke="{colour}" '
              f'stroke-opacity=".27" d="{polyline(xs, ys[i])}"/>')

    # Where all the paths ended up.
    bins = np.arange(y0 - half_height, y0 + half_height + 1, 9.0)
    counts, edges = np.histogram(ys[:, -1], bins=bins)
    for count, top, bottom in zip(counts, edges[:-1], edges[1:]):
        if not count:
            continue
        mine = top <= ys[hero, -1] < bottom
        colour, alpha = (t["sand"], 1) if mine else (t["blue"], 0.75)
        c.add(f'<rect class="bar" x="{n(x1 + 14)}" y="{n(top + 1)}" '
              f'width="{n(hist_width * count / counts.max())}" height="7" rx="2" '
              f'fill="{colour}" fill-opacity="{alpha}"/>')

    line = polyline(xs, ys[hero])
    c.add(f'<path class="glow" pathLength="1" stroke="{t["sand"]}" d="{line}"/>')
    c.add(f'<path class="hl" pathLength="1" stroke="{t["sand"]}" d="{line}"/>')
    c.add(f'<circle cx="{n(x0)}" cy="{n(y0)}" r="5" fill="{t["sand"]}"/>')
    c.add(f'<circle class="halo" cx="{n(x1)}" cy="{n(ys[hero, -1])}" r="11" fill="{t["sand"]}" '
          f'fill-opacity=".25"/>')
    c.add(f'<circle class="dot" cx="{n(x1)}" cy="{n(ys[hero, -1])}" r="5" fill="{t["sand"]}"/>')

    c.css.append(
        ".p,.hl,.glow{fill:none;stroke-linejoin:round;stroke-linecap:round;stroke-dasharray:1 1}"
        ".p{stroke-width:1;animation:draw 2.8s cubic-bezier(.35,.5,.35,1) both}"
        + "".join(f".d{k}{{animation-delay:{k * 0.11:.2f}s}}" for k in range(8))
        + ".hl{stroke-width:2.6;animation:draw 3.4s .9s cubic-bezier(.4,.2,.3,1) both}"
        ".glow{stroke-width:9;stroke-opacity:.16;animation:draw 3.4s .9s cubic-bezier(.4,.2,.3,1) both}"
        "@keyframes draw{from{stroke-dashoffset:1;opacity:0}2%{opacity:1}to{stroke-dashoffset:0}}"
        ".bar{transform-box:fill-box;transform-origin:left;animation:grow .9s 2.9s ease-out both}"
        "@keyframes grow{from{transform:scaleX(0)}}"
        ".dot{animation:show .5s 4.2s both}"
        ".halo{transform-box:fill-box;transform-origin:center;"
        "animation:show .5s 4.2s both,breathe 3.2s 4.7s ease-in-out infinite}"
        "@keyframes show{from{opacity:0}}"
        "@keyframes breathe{50%{transform:scale(1.7);opacity:.35}}"
    )


def banner(theme: str, mobile: bool):
    t = THEMES[theme]
    desc = (f"{PATHS} simulated random price paths fan out from a single point. "
            "One of them is highlighted. A histogram on the right shows where they all ended.")
    line1 = "Banker by training, now studying business IT."
    line2 = "Pointing computers at shy stocks, coral reefs and qubits."
    caption = f"fig. 0 · {PATHS} possible paths, one taken · seed {SEED}"
    if not mobile:
        c = Canvas(1200, 400, "Mihael Atanasov", desc)
        c.card(t)
        fan(c, t, x0=636, x1=1072, y0=214, half_height=166, hist_width=84)
        c.text(62, 92, "BERN, SWITZERLAND", "mono", 17, t["muted"], tracking=0.16)
        c.text(58, 188, "Mihael Atanasov", "serif", 70, t["ink"])
        c.add(f'<rect x="62" y="218" width="54" height="3" rx="1.5" fill="{t["sand"]}"/>')
        c.text(62, 264, line1, "sans", 21, t["muted"])
        c.text(62, 298, line2, "sans", 21, t["ink"])
        c.text(62, 368, caption, "mono", 14, t["muted"])
        c.save(f"banner-{theme}.svg")
    else:
        c = Canvas(600, 630, "Mihael Atanasov", desc)
        c.card(t)
        fan(c, t, x0=36, x1=476, y0=450, half_height=124, hist_width=76)
        c.text(36, 62, "BERN, SWITZERLAND", "mono", 19, t["muted"], tracking=0.16)
        c.text(32, 134, "Mihael Atanasov", "serif", 62, t["ink"])
        c.text(36, 182, "Banker by training, now studying", "sans", 26, t["muted"])
        c.text(36, 216, "business IT.", "sans", 26, t["muted"])
        c.text(36, 264, "Pointing computers at shy stocks,", "sans", 26, t["ink"])
        c.text(36, 298, "coral reefs and qubits.", "sans", 26, t["ink"])
        c.text(36, 600, f"fig. 0 · one path taken · seed {SEED}", "mono", 18, t["muted"])
        c.save(f"banner-{theme}-mobile.svg")


# --------------------------------------------------------------------------
# Project figures (600 x 330)
# --------------------------------------------------------------------------
def figure(title, desc, t, caption):
    c = Canvas(600, 330, title, desc)
    c.card(t, radius=18)
    c.text(24, 306, caption, "mono", 16, t["muted"])
    return c


def fig_radar(theme):
    t = THEMES[theme]
    c = figure("Liquidity radar", "Schematic: a radar sweep picking up securities next to "
               "a small order book with a gap between bids and asks.", t,
               "fig. 1 · liquidity radar (schematic)")
    cx, cy, r = 160, 146, 112
    for k in (1, 2, 3):
        c.add(f'<circle cx="{cx}" cy="{cy}" r="{n(r * k / 3)}" fill="none" '
              f'stroke="{t["blue"]}" stroke-opacity=".45"/>')
    c.add(f'<path d="M{cx - r} {cy}H{cx + r}M{cx} {cy - r}V{cy + r}" stroke="{t["blue"]}" '
          f'stroke-opacity=".22" fill="none"/>')
    # Sweep: thin wedges that fade behind the leading edge (angles clockwise from 12).
    def point(angle, radius):
        a = math.radians(angle - 90)
        return cx + radius * math.cos(a), cy + radius * math.sin(a)

    wedges = []
    for k in range(18):
        (ax, ay), (bx, by) = point(-3.6 * (k + 1), r), point(-3.6 * k, r)
        wedges.append(f'<path d="M{cx} {cy}L{n(ax)} {n(ay)}A{r} {r} 0 0 1 {n(bx)} {n(by)}Z" '
                      f'fill="{t["blue"]}" fill-opacity="{0.34 * (1 - k / 18):.3f}"/>')
    lx, ly = point(0, r)
    wedges.append(f'<path d="M{cx} {cy}L{n(lx)} {n(ly)}" stroke="{t["blue_hi"]}" stroke-width="2"/>')
    c.add(f'<g class="sweep">{"".join(wedges)}</g>')

    rng = np.random.default_rng(7)
    period = 7.0
    for _ in range(15):
        angle, radius = rng.uniform(0, 360), r * math.sqrt(rng.uniform(0.05, 0.9))
        x, y = point(angle, radius)
        size = rng.choice([2.6, 3.2, 4.0, 5.4])
        colour = t["sand"] if size > 3.5 else t["blue_hi"]
        delay = angle / 360 * period - period
        c.add(f'<circle class="blip" style="animation-delay:{delay:.2f}s" cx="{n(x)}" '
              f'cy="{n(y)}" r="{size}" fill="{colour}"/>')

    # Order book: asks above, bids below, the spread in between.
    base = 318
    c.text(base, 50, "order book", "semi", 17, t["ink"])
    asks = [(150, 68), (104, 88), (62, 108)]
    bids = [(84, 170), (132, 190), (196, 210)]
    for i, (w, y) in enumerate(asks):
        c.add(f'<rect class="lvl l{i}" x="{base}" y="{y}" width="{w}" height="13" rx="3" '
              f'fill="{t["sand"]}" fill-opacity=".85"/>')
    for i, (w, y) in enumerate(bids):
        c.add(f'<rect class="lvl l{i + 3}" x="{base}" y="{y}" width="{w}" height="13" rx="3" '
              f'fill="{t["blue"]}"/>')
    c.add(f'<path d="M{base} 130H{base + 232}M{base} 162H{base + 232}" stroke="{t["muted"]}" '
          f'stroke-dasharray="4 5" stroke-opacity=".7" fill="none"/>')
    c.text(base + 232, 80, "ask", "mono", 15, t["muted"], anchor="end")
    c.text(base + 232, 220, "bid", "mono", 15, t["muted"], anchor="end")
    c.text(base + 116, 151, "spread", "mono", 16, t["ink"], anchor="middle")
    c.css.append(
        f".sweep{{transform-origin:{cx}px {cy}px;animation:turn {period}s linear infinite}}"
        "@keyframes turn{to{transform:rotate(360deg)}}"
        f".blip{{animation:blip {period}s linear infinite}}"
        "@keyframes blip{0%{opacity:1}55%{opacity:.28}96%{opacity:.18}100%{opacity:1}}"
        ".lvl{transform-box:fill-box;transform-origin:left;animation:lvl 4.6s ease-in-out infinite}"
        + "".join(f".l{i}{{animation-delay:{-i * 0.77:.2f}s}}" for i in range(6))
        + "@keyframes lvl{50%{transform:scaleX(.82)}}"
    )
    c.save(f"fig-radar-{theme}.svg")


def fig_clocks(theme):
    t = THEMES[theme]
    data = json.loads((ROOT / "tools" / "clocks.json").read_text(encoding="utf-8"))
    c = figure("Three clocks", "Recorded coral spawning around three cycles. The mean resultant "
               "length is 0.72 for the year, 0.57 for the Moon and 0.90 for the Sun.", t,
               "fig. 2 · coral spawning on three clocks (real data)")
    k, cy = 0.66, 132
    for i, (dial, cx) in enumerate(zip(data["dials"], (102, 300, 498))):
        ax, ay = dial["arrow"]
        angle = math.atan2(ay, ax)
        hx, hy = ax - 17 * math.cos(angle - 0.5), ay - 17 * math.sin(angle - 0.5)
        gx, gy = ax - 17 * math.cos(angle + 0.5), ay - 17 * math.sin(angle + 0.5)
        c.add(f'<g transform="translate({cx} {cy}) scale({k})">'
              f'<circle r="138" fill="none" stroke="{t["blue"]}" stroke-opacity=".28" '
              f'stroke-dasharray="2 7" stroke-width="1.6"/>'
              f'<circle r="54" fill="none" stroke="{t["blue"]}" stroke-opacity=".5"/>'
              f'<path class="rose r{i}" d="{dial["rose"]}" fill="{t["blue"]}" fill-opacity=".88"/>'
              f'<g class="hand h{i}"><path d="M0 0L{ax} {ay}M{n(hx)} {n(hy)}L{ax} {ay}'
              f'L{n(gx)} {n(gy)}" fill="none" stroke="{t["sand"]}" stroke-width="7" '
              f'stroke-linecap="round" stroke-linejoin="round"/></g>'
              f'<circle r="7" fill="{t["sand"]}"/></g>')
        c.text(cx, 30, ("warmest week", "full moon", "sunset")[i], "mono", 15, t["muted"],
               anchor="middle")
        c.text(cx, 248, dial["label"], "semi", 19, t["ink"], anchor="middle")
        c.text(cx, 272, f"R = {dial['r_bar']:.2f}", "mono", 16, t["muted"], anchor="middle")
        width = FACES["mono"].width(f"R = {dial['r_bar']:.2f}", 16)
        c.add(f'<rect x="{n(cx - width / 2)}" y="257" width="9" height="1.4" fill="{t["muted"]}"/>')
    c.css.append(
        ".hand{transform-origin:0 0;animation:hand 1.6s cubic-bezier(.3,1.3,.5,1) both}"
        ".rose{animation:fade 1.2s both}"
        ".r1{animation-delay:.25s}.r2{animation-delay:.5s}"
        ".h0{animation-delay:.7s}.h1{animation-delay:.95s}.h2{animation-delay:1.2s}"
        "@keyframes hand{from{transform:scale(0)}}@keyframes fade{from{opacity:0}}"
    )
    c.save(f"fig-clocks-{theme}.svg")


def fig_harness(theme):
    t = THEMES[theme]
    c = figure("Accuracy against cost", "Five versions of the classifier. Zero-shot 89 percent "
               "at 152 tokens, memory bank 96 percent at 440, double check 85 percent at 345, "
               "sharp labels 96 percent at 729, meta harness 93 percent at 695.", t,
               "fig. 3 · accuracy vs. tokens per ticket (real runs)")
    left, right, top, bottom = 62, 566, 30, 252

    def sx(tokens):
        return left + tokens / 820 * (right - left)

    def sy(acc):
        return bottom - (acc - 82) / (99 - 82) * (bottom - top)

    for acc in (85, 90, 95):
        c.add(f'<path d="M{left} {n(sy(acc))}H{right}" stroke="{t["muted"]}" stroke-opacity=".22"/>')
        c.text(left - 10, sy(acc) + 5, f"{acc}%", "mono", 15, t["muted"], anchor="end")
    c.add(f'<path d="M{left} {top - 6}V{bottom}H{right}" fill="none" stroke="{t["muted"]}" '
          f'stroke-opacity=".6"/>')
    c.text(right, bottom + 24, "tokens per ticket →", "mono", 15, t["muted"], anchor="end")
    c.add(f'<path class="front" pathLength="1" d="M{n(sx(152))} {n(sy(89))}L{n(sx(440))} '
          f'{n(sy(96))}H{right}" fill="none" stroke="{t["sand"]}" stroke-width="2.4"/>')
    points = [  # tokens, accuracy, label, dx, dy, anchor, on the frontier
        (152, 89, "zero-shot", -12, -8, "end", True),
        (440, 96, "memory bank", -10, -14, "end", True),
        (345, 85, "double-check", 14, 5, "start", False),
        (729, 96, "sharper labels", 0, -16, "middle", False),
        (695, 93, "“meta” harness", 0, 30, "middle", False),
    ]
    for i, (tokens, acc, label, dx, dy, anchor, best) in enumerate(points):
        x, y = sx(tokens), sy(acc)
        fill = t["sand"] if best else t["blue"]
        c.add(f'<circle class="pt k{i}" cx="{n(x)}" cy="{n(y)}" r="{8 if best else 7}" '
              f'fill="{fill}"/>')
        c.text(x + dx, y + dy, label, "semi" if best else "sans", 16,
               t["ink"] if best else t["muted"], anchor=anchor, cls=f"lb k{i}")
    c.css.append(
        ".pt{transform-box:fill-box;transform-origin:center;animation:pop .5s cubic-bezier(.3,1.6,.5,1) both}"
        ".lb{animation:fade .5s both}"
        + "".join(f".k{i}{{animation-delay:{0.15 + i * 0.22:.2f}s}}" for i in range(5))
        + ".front{stroke-dasharray:1 1;animation:draw 1s 1.3s ease-in-out both}"
        "@keyframes pop{from{transform:scale(0)}}@keyframes fade{from{opacity:0}}"
        "@keyframes draw{from{stroke-dashoffset:1;opacity:0}3%{opacity:1}}"
    )
    c.save(f"fig-harness-{theme}.svg")


def fig_mentor(theme):
    t = THEMES[theme]
    c = figure("Documents in, answers out", "Schematic: documents become points in a vector "
               "space, a question finds its nearest neighbours, and a chat answers.", t,
               "fig. 4 · docs in, answers out (schematic)")
    for i, (x, y) in enumerate([(34, 56), (46, 96), (30, 138)]):
        c.add(f'<g class="doc o{i}"><rect x="{x}" y="{y}" width="74" height="92" rx="7" '
              f'fill="{t["tile"]}" stroke="{t["blue"]}" stroke-width="1.6"/>'
              + "".join(f'<rect x="{x + 11}" y="{y + 16 + 14 * j}" width="{[52, 40, 48, 30, 44][j]}" '
                        f'height="4" rx="2" fill="{t["muted"]}" fill-opacity=".6"/>' for j in range(5))
              + "</g>")
    c.add(f'<path class="flow" d="M126 146H178" fill="none" stroke="{t["muted"]}" stroke-width="2"/>')
    c.add(f'<path d="M172 140L180 146L172 152" fill="none" stroke="{t["muted"]}" stroke-width="2"/>')

    rng = np.random.default_rng(11)
    cloud = np.vstack([rng.normal(centre, 20, (16, 2))
                       for centre in ((236, 90), (330, 120), (268, 212))])
    query = np.array([300.0, 150.0])
    nearest = np.argsort(np.linalg.norm(cloud - query, axis=1))[:4]
    for i in nearest:
        c.add(f'<path class="link" pathLength="1" d="M{n(query[0])} {n(query[1])}'
              f'L{n(cloud[i][0])} {n(cloud[i][1])}" stroke="{t["sand"]}" stroke-width="1.6"/>')
    for i, (x, y) in enumerate(cloud):
        near = i in nearest
        c.add(f'<circle class="v v{i % 4}" cx="{n(x)}" cy="{n(y)}" r="{5 if near else 3.6}" '
              f'fill="{t["sand"] if near else t["blue"]}"/>')
    c.add(f'<circle class="q" cx="{n(query[0])}" cy="{n(query[1])}" r="8" fill="{t["ink"]}"/>')

    c.add(f'<rect x="392" y="62" width="176" height="44" rx="14" fill="{t["blue"]}"/>')
    c.text(480, 90, "how do I start?", "sans", 17, "#FFFFFF", anchor="middle")
    c.add(f'<rect x="384" y="126" width="184" height="98" rx="14" fill="{t["tile"]}" '
          f'stroke="{t["border"]}" stroke-width="1.5"/>')
    for j, width in enumerate((150, 134, 156, 92)):
        c.add(f'<rect class="ans a{j}" x="400" y="{146 + 18 * j}" width="{width}" height="6" '
              f'rx="3" fill="{t["muted"]}"/>')
    c.css.append(
        ".doc{animation:bob 5s ease-in-out infinite}.o1{animation-delay:-1.6s}.o2{animation-delay:-3.2s}"
        "@keyframes bob{50%{transform:translateY(-5px)}}"
        ".flow{stroke-dasharray:6 6;animation:march 1.2s linear infinite}"
        "@keyframes march{to{stroke-dashoffset:-12}}"
        ".v{animation:twinkle 4s ease-in-out infinite}.v1{animation-delay:-1s}"
        ".v2{animation-delay:-2s}.v3{animation-delay:-3s}@keyframes twinkle{50%{opacity:.5}}"
        ".link{stroke-dasharray:1 1;animation:reach 6s ease-in-out infinite}"
        "@keyframes reach{0%,8%{stroke-dashoffset:1;opacity:0}30%,88%{stroke-dashoffset:0;opacity:1}"
        "100%{stroke-dashoffset:0;opacity:0}}"
        ".ans{transform-box:fill-box;transform-origin:left;animation:type 9s ease-out infinite}"
        ".a1{animation-delay:.25s}.a2{animation-delay:.5s}.a3{animation-delay:.75s}"
        "@keyframes type{0%{transform:scaleX(0)}8%,94%{transform:scaleX(1);opacity:1}"
        "97%,100%{transform:scaleX(1);opacity:0}}"
    )
    c.save(f"fig-mentor-{theme}.svg")


# --------------------------------------------------------------------------
# Toolbox, drawn like a periodic table: one block and one colour per group
# --------------------------------------------------------------------------
GROUPS = [  # name, colour, columns on a wide screen (every block is 4 rows), tools
    ("Languages", "blue", 2, [
        ("Py", "Python"), ("R", "R"), ("Sq", "SQL"), ("Ml", "MATLAB"),
        ("Sh", "Bash"), ("Ht", "HTML"), ("Cs", "CSS"), ("Tx", "LaTeX")]),
    ("Data & ML", "sand", 3, [
        ("Pd", "pandas"), ("Np", "NumPy"), ("Pl", "Polars"), ("Sc", "SciPy"),
        ("Sk", "scikit-learn"), ("Mp", "Matplotlib"), ("Px", "Plotly"), ("Gg", "ggplot2"),
        ("Tv", "tidyverse"), ("Jn", "Jupyter"), ("Co", "Colab"), ("Ca", "Claude API")]),
    ("Quantum", "violet", 1, [
        ("Qk", "Qiskit"), ("Ae", "Qiskit Aer"), ("Pn", "PennyLane"), ("Qa", "OpenQASM")]),
    ("Apps & databases", "teal", 2, [
        ("Fk", "Flask"), ("Fa", "FastAPI"), ("Ng", "NiceGUI"), ("St", "Streamlit"),
        ("Bs", "Bootstrap"), ("Sa", "SQLAlchemy"), ("My", "MySQL"), ("Qd", "Qdrant")]),
    ("Cloud & DevOps", "slate", 2, [
        ("Gt", "Git"), ("Ac", "Actions"), ("Dk", "Docker"), ("Pm", "Podman"),
        ("Aw", "AWS"), ("Tf", "Terraform"), ("Pt", "pytest"), ("Cw", "CloudWatch")]),
    ("Banking & process", "coral", 1, [
        ("Bb", "Bloomberg"), ("Vb", "Excel VBA"), ("Bp", "BPMN"), ("Ad", "ADONIS")]),
]


def tile(c: Canvas, t, x, y, w, h, symbol, name, colour, name_size):
    box = f'x="{n(x + 1)}" y="{n(y + 1)}" width="{w - 2}" height="{h - 2}" rx="11"'
    c.add(f'<rect {box} fill="{t["tile"]}"/>')
    c.add(f'<rect {box} fill="{colour}" fill-opacity=".11" stroke="{colour}" stroke-width="1.6"/>')
    c.add(f'<rect x="{n(x + 12)}" y="{n(y + 11)}" width="18" height="3" rx="1.5" fill="{colour}"/>')
    c.text(x + w / 2, y + h * 0.60, symbol, "serif", 34, t["ink"], anchor="middle")
    c.text(x + w / 2, y + h - 14, name, "sans", name_size, t["muted"], anchor="middle")


def legend_item(c: Canvas, t, x, y, label, colour, size):
    c.add(f'<rect x="{n(x)}" y="{n(y - 12)}" width="13" height="13" rx="3.5" fill="{colour}"/>')
    c.text(x + 21, y, label, "sans", size, t["ink"])


def toolbox(theme: str, mobile: bool):
    t = THEMES[theme]
    listing = ". ".join(f"{name}: {', '.join(tool for _, tool in tools)}"
                        for name, _, _, tools in GROUPS)
    listing = listing.replace("&", "and")
    if not mobile:
        w, h, gap, block_gap, rows = 94, 96, 8, 16, 4
        columns = sum(group[2] for group in GROUPS)
        width = columns * w + (columns - len(GROUPS)) * gap + (len(GROUPS) - 1) * block_gap
        grid = rows * h + (rows - 1) * gap
        c = Canvas(width, grid + 48, "Toolbox", listing)
        left = 0
        for _, colour, span, tools in GROUPS:
            for i, (symbol, name) in enumerate(tools):
                tile(c, t, left + (i % span) * (w + gap), (i // span) * (h + gap), w, h,
                     symbol, name, t[colour], 13.5)
            left += span * w + (span - 1) * gap + block_gap
        size, space = 16, 36
        widths = [21 + FACES["sans"].width(name, size) for name, *_ in GROUPS]
        x = (width - sum(widths) - space * (len(widths) - 1)) / 2
        for (name, colour, *_), item in zip(GROUPS, widths):
            legend_item(c, t, x, grid + 36, name, t[colour], size)
            x += item + space
        c.save(f"toolbox-{theme}.svg")
    else:
        # Phones get the dark picture in both themes, so it needs its own background.
        w, h, gap, columns, width = 105, 88, 9, 5, 600
        flat = [(symbol, name, colour) for _, colour, _, tools in GROUPS for symbol, name in tools]
        rows = math.ceil(len(flat) / columns)
        pad = (width - columns * w - (columns - 1) * gap) / 2
        grid = rows * h + (rows - 1) * gap
        c = Canvas(width, int(grid + 2 * pad + 118), "Toolbox", listing)
        c.card(t, radius=20)
        for i, (symbol, name, colour) in enumerate(flat):
            tile(c, t, pad + (i % columns) * (w + gap), pad + (i // columns) * (h + gap), w, h,
                 symbol, name, t[colour], 15.5)
        for i, (name, colour, *_) in enumerate(GROUPS):
            legend_item(c, t, pad + 14 + (i % 2) * 290, pad + grid + 46 + (i // 2) * 34,
                        name, t[colour], 21)
        c.save(f"toolbox-{theme}-mobile.svg")


def main():
    ASSETS.mkdir(exist_ok=True)
    # Phones get one dark version: GitHub can't mix a width and a theme rule safely.
    banner("dark", mobile=True)
    toolbox("dark", mobile=True)
    for theme in THEMES:
        banner(theme, mobile=False)
        toolbox(theme, mobile=False)
        fig_radar(theme)
        fig_clocks(theme)
        fig_harness(theme)
        fig_mentor(theme)
    total = 0
    for path in sorted(ASSETS.glob("*.svg")):
        total += path.stat().st_size
        print(f"{path.stat().st_size / 1024:8.1f} KB  {path.name}")
    print(f"{total / 1024:8.1f} KB  total")


if __name__ == "__main__":
    main()
