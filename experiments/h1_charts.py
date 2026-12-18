"""Draw the two H1 and H2 charts from the saved results.     python3 experiments/h1_charts.py

Reads experiments/results/h1/h1_results.json and writes two SVG files under docs/charts/:

  h1_catch_and_false_alarms.svg   every arm on the in-library test contracts: how many planted
                                  errors it caught, and how many correct postings it wrongly rejected
  h2_decisions_right_by_tier.svg  the share of decisions each approach got right as the model
                                  gets stronger, against the two library levels that need no model

No model calls and no plotting package: the files are written directly, so `make h1` can rebuild
them anywhere. Colours follow the system's light or dark setting. Hovering a mark in a browser
shows its exact value.
"""
from __future__ import annotations

import json
import os
import sys
from xml.sax.saxutils import escape

sys.path.insert(0, ".")

RES = os.path.join("experiments", "results", "h1", "h1_results.json")
OUT = os.path.join("docs", "charts")
TIERS = [("claude-haiku-5-5", "Haiku 5.5"), ("claude-sonnet-5-5", "Sonnet 5.5"), ("claude-opus-5-5", "Opus 5.5")]
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"

STYLE = """
  .bg { fill: #ffffff; } .ink { fill: #191919; } .ink2 { fill: #666666; }
  .grid { stroke: #e6e6e6; stroke-width: 1; } .axis { stroke: #c8c8c8; stroke-width: 1; }
  .s1 { fill: #257de0; } .s1l { stroke: #257de0; } .s2 { fill: #f47230; } .s2l { stroke: #f47230; }
  .ref { stroke: #8a8a8a; } .ring { stroke: #ffffff; }
  text { font-family: %s; }
  @media (prefers-color-scheme: dark) {
    .bg { fill: #191919; } .ink { fill: #efefef; } .ink2 { fill: #9c9c9c; }
    .grid { stroke: #2e2e2e; } .axis { stroke: #4a4a4a; }
    .s1 { fill: #338ced; } .s1l { stroke: #338ced; } .s2 { fill: #e76624; } .s2l { stroke: #e76624; }
    .ref { stroke: #8a8a8a; } .ring { stroke: #191919; }
  }
""" % FONT


def pct(x: float, digits: int = 0) -> str:
    return ("%." + str(digits) + "f%%") % (100 * x)


def svg(width: int, height: int, title: str, desc: str, body: list) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-labelledby="t d">\n'
            '<title id="t">%s</title>\n<desc id="d">%s</desc>\n<style>%s</style>\n<rect class="bg" width="%d" height="%d"/>\n%s\n</svg>\n'
            % (width, height, width, height, escape(title), escape(desc), STYLE, width, height, "\n".join(body)))


def text(x, y, s, cls="ink", size=12, anchor="start", weight=400):
    return '<text x="%.1f" y="%.1f" class="%s" font-size="%d" text-anchor="%s" font-weight="%d">%s</text>' % (
        x, y, cls, size, anchor, weight, escape(s))


def stat(res, arm, scope, key):
    o = res["arms"][arm]["by_scope"][scope]["over_seeds"][key]
    return o["mean"], o["min"], o["max"], o["n"]


def chart_h1(res) -> str:
    rows = [("Rule library, no model", [("a:brief", "Brief"), ("a:curated", "Curated"), ("a:exact", "Exact")]),
            ("A model writes its own rules", [("b:" + m, n) for m, n in TIERS]),
            ("A model judges, no solver", [("c:" + m, n) for m, n in TIERS])]
    W, left, pw, gap, top, rh, gh = 860, 250, 270, 44, 96, 26, 30
    panels = [("catch", "Planted errors caught", 0.6, 1.0, [0.6, 0.7, 0.8, 0.9, 1.0]),
              ("false_alarm", "Correct postings wrongly rejected", 0.0, 0.4, [0.0, 0.1, 0.2, 0.3, 0.4])]
    n_rows = sum(len(g[1]) for g in rows)
    H = top + n_rows * rh + len(rows) * gh + 44
    scope = next(iter(res["arms"]["a:curated"]["by_scope"]["in_library"]["per_seed"].values()))
    b = [text(20, 30, "What each approach caught, and what it wrongly rejected", size=16, weight=600),
         text(20, 50, "%d in-library test contracts, %d wrong and %d correct postings. A bar is the range across three seeds." % (
             scope["contracts"], scope["n_wrong"], scope["n_clean"]), "ink2", 12)]
    for i, (key, label, lo, hi, ticks) in enumerate(panels):
        x0 = left + i * (pw + gap)
        b.append(text(x0, top - 22, label, size=12, weight=600))
        for t in ticks:
            x = x0 + pw * (t - lo) / (hi - lo)
            b.append('<line class="grid" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (x, x, top - 8, H - 40))
            b.append(text(x, H - 24, pct(t), "ink2", 11, "middle"))
    y = top
    for group, arms in rows:
        b.append(text(20, y + 14, group, "ink2", 11, weight=600))
        y += gh
        for arm, name in arms:
            cy = y - 10
            b.append(text(left - 14, cy + 4, name, size=12, anchor="end"))
            for i, (key, label, lo, hi, _) in enumerate(panels):
                x0 = left + i * (pw + gap)
                mean, mn, mx, n = stat(res, arm, "in_library", key)
                sx = lambda v: x0 + pw * (min(max(v, lo), hi) - lo) / (hi - lo)   # noqa: E731
                tip = "%s, %s: %s" % (name, label.lower(), pct(mean, 1)) + (
                    " (%s to %s over %d seeds)" % (pct(mn, 1), pct(mx, 1), n) if n > 1 else " (one seed)")
                g = ['<g><title>%s</title>' % escape(tip)]
                if mx - mn > 0.004:
                    g.append('<line class="s1l" stroke-width="2" stroke-linecap="round" opacity="0.45" x1="%.1f" x2="%.1f" y1="%d" y2="%d"/>' % (
                        sx(mn), sx(mx), cy, cy))
                g.append('<circle class="s1 ring" stroke-width="2" cx="%.1f" cy="%d" r="5.5"/>' % (sx(mean), cy))
                g.append('<rect x="%d" y="%d" width="%d" height="%d" fill="transparent"/></g>' % (x0, cy - rh // 2, pw, rh))
                b.append("".join(g))
                # the value, to the right of the mark (or its range), or to the left when there is no room
                edge = sx(mx) if mx - mn > 0.004 else sx(mean)
                if edge + 44 <= x0 + pw + gap - 4:
                    b.append(text(edge + 10, cy + 4, pct(mean), "ink2", 11))
                else:
                    b.append(text((sx(mn) if mx - mn > 0.004 else sx(mean)) - 10, cy + 4, pct(mean), "ink2", 11, "end"))
            y += rh
    return svg(W, H, "H1: planted errors caught and correct postings wrongly rejected, by approach",
               "Dot plot of nine approaches on the in-library test contracts. Values are in experiments/results/h1/H1_H2_TABLES.md.", b)


def chart_h2(res) -> str:
    W, H, left, right, top, bottom = 860, 430, 64, 250, 84, 56
    pw, ph, lo, hi = W - left - right, H - top - bottom, 0.50, 1.00
    sx = lambda i: left + 40 + (pw - 80) * i / 2.0            # noqa: E731
    sy = lambda v: top + ph * (hi - v) / (hi - lo)            # noqa: E731
    b = [text(20, 30, "Decisions right as the model gets stronger", size=16, weight=600),
         text(20, 50, "Share of all postings decided correctly, in-library test contracts. The library uses no model, so its level is flat.", "ink2", 12)]
    for t in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
        b.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % (left, left + pw, sy(t), sy(t)))
        b.append(text(left - 8, sy(t) + 4, pct(t), "ink2", 11, "end"))
    for i, (_, name) in enumerate(TIERS):
        b.append(text(sx(i), H - bottom + 22, name, "ink2", 12, "middle"))
    b.append(text(left + pw / 2.0, H - 10, "Model tier", "ink2", 11, "middle"))
    refs = [("a:exact", "Library, exact"), ("a:curated", "Library, curated")]
    ends = []
    for arm, name in refs:
        v = stat(res, arm, "in_library", "correct")[0]
        b.append('<g><title>%s: %s, no model</title><line class="ref" stroke-width="1.5" stroke-dasharray="5 4" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/></g>' % (
            escape(name), pct(v, 1), left, left + pw, sy(v), sy(v)))
        ends.append([sy(v), "%s  %s" % (name, pct(v)), None])
    series = [("b", "s1", "A model writes its own rules"), ("c", "s2", "A model judges, no solver")]
    for arm, cls, name in series:
        pts = [stat(res, "%s:%s" % (arm, m), "in_library", "correct") for m, _ in TIERS]
        b.append('<polyline class="%sl" fill="none" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="%s"/>' % (
            cls, " ".join("%.1f,%.1f" % (sx(i), sy(p[0])) for i, p in enumerate(pts))))
        for i, (mean, mn, mx, n) in enumerate(pts):
            tip = "%s, %s: %s decided right" % (name, TIERS[i][1], pct(mean, 1)) + (
                " (%s to %s over %d seeds)" % (pct(mn, 1), pct(mx, 1), n) if n > 1 else " (one seed)")
            g = '<g><title>%s</title>' % escape(tip)
            if mx - mn > 0.004:
                g += '<line class="%sl" stroke-width="2" stroke-linecap="round" opacity="0.45" x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f"/>' % (
                    cls, sx(i), sx(i), sy(mn), sy(mx))
            g += '<circle class="%s ring" stroke-width="2" cx="%.1f" cy="%.1f" r="5"/>' % (cls, sx(i), sy(mean))
            g += '<circle cx="%.1f" cy="%.1f" r="14" fill="transparent"/></g>' % (sx(i), sy(mean))
            b.append(g)
        ends.append([sy(pts[-1][0]), "%s  %s" % (name, pct(pts[-1][0])), cls])
        b.append(text(sx(0) - 12, sy(pts[0][0]) + (4 if arm == "b" else -9), pct(pts[0][0]), "ink2", 11, "end"))
    # direct labels at the right edge, spread so they do not overlap; a leader ties each to its line
    ends.sort(key=lambda e: e[0])
    placed = []
    for e in ends:
        y = e[0] if not placed else max(e[0], placed[-1] + 17)
        placed.append(y)
    shift = max(0.0, placed[-1] - (top + ph)) if placed else 0.0
    for e, y in zip(ends, placed):
        y -= shift
        x = left + pw + 26
        b.append('<line class="axis" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % (left + pw + 2, x - 4, e[0], y))
        if e[2]:
            b.append('<circle class="%s" cx="%d" cy="%.1f" r="4"/>' % (e[2], x + 4, y))
        else:
            b.append('<line class="ref" stroke-width="1.5" stroke-dasharray="3 3" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % (x - 1, x + 9, y, y))
        b.append(text(x + 14, y + 4, e[1], size=12))
    return svg(W, H, "H2: share of decisions right by model tier, against the rule library",
               "Line chart with two model-based approaches over three model tiers and two flat reference lines for the rule library. "
               "Values are in experiments/results/h1/H1_H2_TABLES.md.", b)


def main() -> int:
    with open(RES) as f:
        res = json.load(f)
    os.makedirs(OUT, exist_ok=True)
    for name, fn in (("h1_catch_and_false_alarms.svg", chart_h1), ("h2_decisions_right_by_tier.svg", chart_h2)):
        path = os.path.join(OUT, name)
        with open(path, "w") as f:
            f.write(fn(res))
        print("wrote %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
