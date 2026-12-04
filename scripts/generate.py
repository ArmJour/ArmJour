#!/usr/bin/env python3
"""
Terminal-style GitHub profile cards.

Pulls live stats from the GitHub GraphQL API and renders four SVG cards
(neofetch, ls ~/projects, languages, activity heatmap) in a dark and a
light variant, then refreshes the project-links line in README.md.

Usage:
    GH_TOKEN=... GH_LOGIN=armjour python scripts/generate.py
    python scripts/generate.py --demo            # offline preview with sample data
    python scripts/generate.py --avatar me.png   # use a local image for the ASCII art
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import random
import re
import sys
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
CONFIG = ROOT / "config.json"
README = ROOT / "README.md"

FONT = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,'DejaVu Sans Mono','Liberation Mono',monospace"
CHAR_W = 0.6  # monospace advance width as a fraction of font-size

THEMES = {
    "dark": {
        "bg": "#0d1117", "bar": "#161b22", "border": "#30363d", "accent_border": "#1f6feb",
        "text": "#e6edf3", "muted": "#7d8590", "dim": "#484f58", "blue": "#58a6ff",
        "green": "#3fb950", "track": "#30363d", "rule": "#21262d",
        "heat": ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"],
    },
    "light": {
        "bg": "#ffffff", "bar": "#f6f8fa", "border": "#d0d7de", "accent_border": "#54aeff",
        "text": "#1f2328", "muted": "#656d76", "dim": "#afb8c1", "blue": "#0969da",
        "green": "#1a7f37", "track": "#eaeef2", "rule": "#eaeef2",
        "heat": ["#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
    },
}

LANG_ABBR = {
    "Python": "Py", "JavaScript": "JS", "TypeScript": "TS", "Java": "Jv", "C#": "C#",
    "C++": "C++", "C": "C", "HTML": "<>", "CSS": "{}", "SCSS": "{}", "ShaderLab": "Sh",
    "HLSL": "Hl", "GLSL": "Gl", "Go": "Go", "Rust": "Rs", "Shell": "$_", "Kotlin": "Kt",
    "Dart": "Dt", "GDScript": "Gd", "PHP": "php", "Jupyter Notebook": "Jn", "Lua": "Lu",
    "Ruby": "Rb", "Swift": "Sw", "Vue": "V", "Dockerfile": "Dk", "PowerShell": "PS",
}
LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


# ----------------------------------------------------------------------------- data

QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    login name createdAt avatarUrl(size: 256)
    followers { totalCount }
    following { totalCount }
    allRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC) { totalCount }
    pinnedItems(first: 6, types: REPOSITORY) {
      nodes { ... on Repository { name url stargazerCount primaryLanguage { name color } } }
    }
    repositories(first: 100, after: $cursor, ownerAffiliations: OWNER, isFork: false,
                 privacy: PUBLIC, orderBy: {field: PUSHED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        name url stargazerCount createdAt pushedAt primaryLanguage { name color }
        languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount contributionLevel } }
      }
    }
  }
}
"""


def gql(token: str, variables: dict) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": QUERY, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "profile-cards"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        payload = json.load(r)
    if payload.get("errors"):
        sys.exit(f"GitHub API error: {payload['errors']}")
    return payload["data"]["user"]


def fetch(login: str, token: str) -> dict:
    user = gql(token, {"login": login, "cursor": None})
    repos = list(user["repositories"]["nodes"])
    page = user["repositories"]["pageInfo"]
    while page["hasNextPage"]:
        more = gql(token, {"login": login, "cursor": page["endCursor"]})["repositories"]
        repos += more["nodes"]
        page = more["pageInfo"]

    lang_bytes: dict[str, int] = {}
    lang_color: dict[str, str] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            n = edge["node"]["name"]
            lang_bytes[n] = lang_bytes.get(n, 0) + edge["size"]
            lang_color[n] = edge["node"]["color"] or "#8b949e"

    days = [d for w in user["contributionsCollection"]["contributionCalendar"]["weeks"]
            for d in w["contributionDays"]]

    def repo_card(r):
        lang = r.get("primaryLanguage") or {}
        return {"name": r["name"], "url": r["url"], "stars": r["stargazerCount"],
                "lang": lang.get("name"), "color": lang.get("color"),
                "created": r.get("createdAt", ""), "pushed": r.get("pushedAt", "")}

    return {
        "login": user["login"],
        "name": user["name"] or user["login"],
        "created": user["createdAt"][:10],
        "avatar_url": user["avatarUrl"],
        "followers": user["followers"]["totalCount"],
        "following": user["following"]["totalCount"],
        "repo_count": user["allRepos"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in repos),
        "pinned": [repo_card(r) for r in user["pinnedItems"]["nodes"] if r],
        "recent": [repo_card(r) for r in repos],
        "lang_bytes": lang_bytes,
        "lang_color": lang_color,
        "days": [{"date": d["date"], "count": d["contributionCount"],
                  "level": LEVELS.get(d["contributionLevel"], 0)} for d in days],
        "total_contrib": user["contributionsCollection"]["contributionCalendar"]["totalContributions"],
    }


def demo_data() -> dict:
    """Sample data shaped like the screenshot, for offline previews."""
    rng = random.Random(7)
    today = dt.date.today()
    days = []
    for i in range(364, -1, -1):
        d = today - dt.timedelta(days=i)
        c = 0 if rng.random() < 0.72 else rng.choice([1, 1, 2, 3, 4, 6, 9])
        if i < 7:
            c = rng.choice([1, 2, 3])  # 7-day streak like the screenshot
        days.append({"date": d.isoformat(), "count": c,
                     "level": 0 if c == 0 else min(4, 1 + c // 3)})
    created = today.replace(year=today.year - 2) - dt.timedelta(days=65)
    projects = [("unity-docs-scraper", "Python", "#3572A5"), ("teikyo-server-config", None, None),
                ("tugas-git-245150207111043", None, None), ("Studi-Kasus-DAA-C7", "Python", "#3572A5"),
                ("WhosThere", "HTML", "#e34c26"), ("Hausser", "C#", "#178600")]
    return {
        "login": "armjour", "name": "Raditya Arsyad", "created": created.isoformat(),
        "avatar_url": None, "followers": 9, "following": 9, "repo_count": 17, "stars": 0,
        "pinned": [{"name": n, "url": f"https://github.com/armjour/{n}", "stars": 0,
                    "lang": l, "color": c} for n, l, c in projects],
        "recent": [{"name": n, "url": f"https://github.com/armjour/{n}", "stars": 0, "lang": l, "color": c,
                    "created": f"2026-{12 - i:02d}-01", "pushed": f"2026-11-{28 - 3 * ((i * 5) % 6):02d}"}
                   for i, (n, l, c) in enumerate([("armjour", None, None)] + projects)],
        "lang_bytes": {"Java": 280, "C#": 280, "ShaderLab": 250, "Python": 60, "HLSL": 50, "CSS": 40, "Shell": 40},
        "lang_color": {"Java": "#b07219", "C#": "#178600", "ShaderLab": "#222c37", "Python": "#3572A5",
                       "HLSL": "#aace60", "CSS": "#563d7c", "Shell": "#89e051"},
        "days": days, "total_contrib": sum(d["count"] for d in days),
    }


# ----------------------------------------------------------------------------- stats

def uptime(created: str) -> str:
    c = dt.date.fromisoformat(created)
    t = dt.date.today()
    months = (t.year - c.year) * 12 + t.month - c.month - (t.day < c.day)
    y, m = divmod(max(months, 0), 12)
    parts = [f"{y} year{'s' * (y != 1)}"] if y else []
    parts.append(f"{m} month{'s' * (m != 1)}")
    return ", ".join(parts)


def streaks(days: list[dict]) -> tuple[int, int]:
    counts = [d["count"] for d in sorted(days, key=lambda d: d["date"])]
    best = run = 0
    for c in counts:
        run = run + 1 if c else 0
        best = max(best, run)
    cur = 0
    tail = counts[:-1] if counts and counts[-1] == 0 else counts  # today not done yet ≠ broken
    for c in reversed(tail):
        if not c:
            break
        cur += 1
    return cur, best


def top_languages(data: dict, cfg: dict) -> list[tuple[str, float, str]]:
    excl = set(cfg.get("exclude_languages", []))
    langs = {k: v for k, v in data["lang_bytes"].items() if k not in excl}
    total = sum(langs.values()) or 1
    ranked = sorted(langs.items(), key=lambda kv: -kv[1])[: cfg.get("language_count", 5)]
    overrides = cfg.get("language_colors", {})
    return [(n, 100 * b / total, overrides.get(n) or data["lang_color"].get(n, "#8b949e")) for n, b in ranked]


def pick_projects(data: dict, cfg: dict) -> list[dict]:
    """Choose the repos for `ls ~/projects`.

    project_source:
      "newest"  - most recently created public repos (default)
      "updated" - most recently pushed-to public repos
      "pinned"  - the repos pinned on your profile
      "list"    - exactly the names in "projects"
    Forks, the profile repo itself (<login>/<login>) and "exclude_projects" are skipped.
    """
    source = cfg.get("project_source", "newest")
    count = cfg.get("project_count", 6)
    login = data["login"].lower()
    skip = {n.lower() for n in cfg.get("exclude_projects", [])} | {login}

    if source == "list":
        pool = {r["name"].lower(): r for r in data["pinned"] + data["recent"]}
        return [pool.get(n.lower(), {"name": n, "url": f"https://github.com/{data['login']}/{n}",
                                      "stars": 0, "lang": None, "color": None})
                for n in cfg.get("projects", [])]
    if source == "pinned":
        repos = data["pinned"]
    else:
        key = "created" if source == "newest" else "pushed"
        repos = sorted(data["recent"], key=lambda r: r.get(key, ""), reverse=True)
    return [r for r in repos if r["name"].lower() not in skip][:count]


# ----------------------------------------------------------------------------- colour helpers

def hex2rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb2hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in rgb)


def lum(rgb) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def mix(a, b, t: float):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def readable(color: str, bg: str, minimum: float = 1.8) -> str:
    """Nudge a language colour toward white/black until it stands out on the card."""
    c, b = hex2rgb(color), hex2rgb(bg)
    target = (230, 237, 243) if lum(b) < 0.5 else (31, 35, 40)
    t = 0.0
    while contrast(c, b) < minimum and t < 1:
        t += 0.1
        c = mix(hex2rgb(color), target, t)
    return rgb2hex(c)


# ----------------------------------------------------------------------------- svg pieces

def svg_open(w: int, h: int, title: str, extra_css: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(title)}"><title>{escape(title)}</title>'
            f'<style>text{{font-family:{FONT}}}.b{{font-weight:700}}'
            f'.cur{{animation:blink 1.1s steps(1) infinite}}@keyframes blink{{50%{{opacity:0}}}}{extra_css}</style>')


def window(w: int, h: int, t: dict) -> str:
    """Rounded card with a macOS-style title bar."""
    return (f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="10" fill="{t["bg"]}" stroke="{t["border"]}"/>'
            f'<path d="M0.5 36V10.5a10 10 0 0 1 10-10h{w - 21}a10 10 0 0 1 10 10V36z" fill="{t["bar"]}"/>'
            f'<line x1="0.5" y1="36" x2="{w - 0.5}" y2="36" stroke="{t["border"]}"/>'
            '<circle cx="20" cy="18" r="6" fill="#ff5f57"/><circle cx="40" cy="18" r="6" fill="#febc2e"/>'
            '<circle cx="60" cy="18" r="6" fill="#28c840"/>')


def prompt(x: int, y: int, cmd: str, t: dict, size: int = 15) -> str:
    cw = size * CHAR_W
    cur_x = x + (len(cmd) + 3) * cw
    return (f'<text x="{x}" y="{y}" font-size="{size}" class="b" xml:space="preserve">'
            f'<tspan fill="{t["green"]}">$</tspan><tspan fill="{t["text"]}"> {escape(cmd)}</tspan></text>'
            f'<rect class="cur" x="{cur_x:.1f}" y="{y - size * 0.85:.1f}" width="{cw * 0.9:.1f}" '
            f'height="{size * 1.05:.1f}" fill="{t["green"]}"/>')


def lang_icon(x: float, y: float, name: str | None, color: str | None, t: dict, s: int = 18) -> str:
    if not name:
        return ""
    fill = readable(color or "#8b949e", t["bg"], 1.4)
    fg = "#ffffff" if lum(hex2rgb(fill)) < 0.45 else "#0d1117"
    abbr = escape(LANG_ABBR.get(name, name[:2]))
    fs = 8 if len(abbr) > 2 else 9
    return (f'<rect x="{x}" y="{y}" width="{s}" height="{s}" rx="4" fill="{fill}"/>'
            f'<text x="{x + s / 2}" y="{y + s / 2 + fs * 0.36:.1f}" font-size="{fs}" class="b" '
            f'text-anchor="middle" fill="{fg}">{abbr}</text>')


# ----------------------------------------------------------------------------- ascii avatar

RAMP = " .,:-=+*cs#%S$@"


def load_avatar(data: dict, avatar_path: str | None):
    from PIL import Image, ImageDraw, ImageFilter
    if avatar_path:
        return Image.open(avatar_path).convert("RGBA")
    for url in filter(None, [data.get("avatar_url"), f"https://github.com/{data['login']}.png?size=256"]):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "profile-cards"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return Image.open(io.BytesIO(r.read())).convert("RGBA")
        except Exception as e:  # noqa: BLE001
            print(f"warning: couldn't fetch avatar from {url}: {e}", file=sys.stderr)
    print("warning: using a placeholder figure; pass --avatar path/to/image to use your own", file=sys.stderr)
    # demo placeholder: a soft figure on a transparent background
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((88, 30, 168, 110), fill=(200, 210, 200, 255))
    d.polygon([(60, 250), (90, 130), (166, 130), (196, 250)], fill=(70, 190, 110, 255))
    d.ellipse((96, 120, 160, 175), fill=(120, 220, 150, 255))
    return img.filter(ImageFilter.GaussianBlur(3))


def background_mask(px, blank: set, cols: int, rows: int, tol: float = 52) -> set:
    """Flood-fill inward over pixels close to the dominant edge colour.

    GitHub avatars are often a subject on a flat backdrop; this blanks that backdrop so
    only the subject is drawn. Returns an empty set when the backdrop is too varied
    (a photo), in which case the caller falls back to focus-based fading.
    """
    def inside(x, y):
        return 0 <= x < cols and 0 <= y < rows and (x, y) not in blank

    border = [(x, y) for x in range(cols) for y in range(rows) if inside(x, y) and
              any(not inside(nx, ny) for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))]
    if not border:
        return set()
    ref = sorted(px[p][:3] for p in border)[len(border) // 2]

    def dist(c):
        return sum((a - b) ** 2 for a, b in zip(c[:3], ref)) ** 0.5

    if sum(dist(px[p]) < tol for p in border) < 0.6 * len(border):
        return set()
    seen, stack = set(), [p for p in border if dist(px[p]) < tol]
    while stack:
        x, y = stack.pop()
        if (x, y) in seen:
            continue
        seen.add((x, y))
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if inside(nx, ny) and (nx, ny) not in seen and dist(px[(nx, ny)]) < tol:
                stack.append((nx, ny))
    return seen


def ascii_art(img, cols: int, mode: str, t: dict, theme: str, opts: dict) -> list[list[tuple[str, str]]]:
    """Turn the avatar into coloured ASCII.

    opts: crop ("circle"|"square"), remove_bg (bool), edges (0-1 weight of outlines),
          focus (0 = off; higher fades low-detail areas such as a blurred backdrop harder)
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps
    side = min(img.size)  # centre-crop to a square like GitHub does
    l, tp = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((l, tp, l + side, tp + side)).resize((512, 512), Image.LANCZOS)
    alpha = img.getchannel("A")
    if opts.get("crop", "circle") == "circle":
        circle = Image.new("L", img.size, 0)
        ImageDraw.Draw(circle).ellipse((0, 0, 511, 511), fill=255)
        alpha = ImageChops.multiply(alpha, circle)

    rgb = ImageOps.autocontrast(img.convert("RGB"), cutoff=1)
    rgb = rgb.filter(ImageFilter.UnsharpMask(radius=3, percent=160, threshold=2))
    gray = rgb.convert("L")
    edges = ImageOps.autocontrast(gray.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(2)), cutoff=2)
    detail = ImageChops.difference(gray, gray.filter(ImageFilter.GaussianBlur(12)))
    detail = ImageOps.autocontrast(detail.filter(ImageFilter.GaussianBlur(16)), cutoff=2)

    rows = round(cols * 0.5)  # character cells are ~2x taller than wide
    small = Image.merge("RGBA", (*rgb.split(), alpha)).resize((cols, rows), Image.LANCZOS)
    em, dm = edges.resize((cols, rows), Image.BOX), detail.resize((cols, rows), Image.BOX)
    px = {(x, y): small.getpixel((x, y)) for x in range(cols) for y in range(rows)}

    blank = {p for p, c in px.items() if c[3] < 128}
    flat_bg = background_mask(px, blank, cols, rows) if opts.get("remove_bg", True) else set()
    blank |= flat_bg
    focus = 0 if flat_bg else float(opts.get("focus", 0.5))
    ew = float(opts.get("edges", 0.3))

    fg = [lum(px[p][:3]) ** 0.5 for p in px if p not in blank] or [0, 1]
    lo, span = min(fg), (max(fg) - min(fg)) or 1
    dark = theme == "dark"
    base = hex2rgb(t["text"])
    out = []
    for yy in range(rows):
        line = []
        for xx in range(cols):
            if (xx, yy) in blank:
                line.append((" ", ""))
                continue
            r, g, b, _ = px[(xx, yy)]
            L = (lum((r, g, b)) ** 0.5 - lo) / span
            tone = L if dark else 1 - L  # how strongly this pixel "inks" on the card
            v = (1 - ew) * tone + ew * em.getpixel((xx, yy)) / 255
            v = min(1.0, max(0.0, v)) ** 1.1
            if focus:  # fade blurry, dim backdrop; keep detailed or strongly-toned areas (skin, face)
                keep = max(dm.getpixel((xx, yy)) / 255 / focus, tone ** 1.5 * 1.3)
                v *= 0.12 + 0.88 * min(1.0, keep)
            v = max(v, 0.07)  # keep a faint dot so the silhouette stays visible
            ch = RAMP[min(len(RAMP) - 1, int(v * (len(RAMP) - 1) + 0.5))]
            if mode == "green":
                col = mix(hex2rgb(t["dim"]), hex2rgb(t["green"]), v)
            elif mode == "mono":
                col = mix(hex2rgb(t["dim"]), base, v)
            else:  # avatar colours, lifted toward the text colour so they read on the card
                col = mix((r, g, b), base, 0.25)
            col = tuple((int(c) // 24) * 24 for c in col)  # quantise so runs can merge
            line.append((ch, rgb2hex(col)))
        out.append(line)
    return out


# ----------------------------------------------------------------------------- cards

def neofetch_card(data, cfg, t, theme, avatar) -> str:
    login = data["login"]
    host = f"{login}@github"
    name = cfg.get("name") or data["name"]
    langs = ", ".join(n for n, _, _ in top_languages(data, cfg)[:4])
    cur, best = streaks(data["days"])
    W = 50  # info column width in characters

    def kv(label, value, width, lead=". "):
        head = f"{lead}{label}: "
        value = str(value)
        dots = max(3, width - len(head) - len(value) - 1)
        return [(lead, "muted"), (f"{label}: ", "text"), ("." * dots, "dim"), (f" {value}", "text")]

    def section(title):
        return [("- ", "muted"), (title, "blue"), (" " + "-" * (W - len(title) - 3), "dim")]

    half = (W - 3) // 2

    def pair(l1, v1, l2, v2):
        return kv(l1, v1, half + 1) + [(" | ", "muted")] + kv(l2, v2, W - half - 4, lead="")

    lines = [
        [(host, "blue_b"), (" " + "-" * (W - len(host) - 1), "dim")],
        kv("Name", name, W),
        kv("Role", cfg.get("role", "Developer"), W),
        kv("Uptime", uptime(data["created"]) + " on GitHub", W),
        kv("Languages", langs, W),
        [],
        section("Contact"),
        kv("GitHub", f"github.com/{login}", W),
        *[kv(k, v, W) for k, v in cfg.get("contact", {}).items()],
        [],
        section("GitHub Stats"),
        pair("Repos", data["repo_count"], "Stars", data["stars"]),
        pair("Followers", data["followers"], "Following", data["following"]),
        pair("Contributions", data["total_contrib"], "Active days", sum(1 for d in data["days"] if d["count"])),
        pair("Streak", f"{cur}d", "Best streak", f"{best}d"),
    ]

    art = ascii_art(avatar, cfg.get("ascii_columns", 72), cfg.get("ascii_color", "avatar"), t, theme, {
        "crop": cfg.get("ascii_crop", "circle"), "remove_bg": cfg.get("ascii_remove_bg", True),
        "edges": cfg.get("ascii_edges", 0.3), "focus": cfg.get("ascii_focus", 0.5)})
    afs, alh = 7, 7.9  # ascii font-size / line height
    art_w = len(art[0]) * afs * CHAR_W
    art_h = len(art) * alh
    fs, lh = 12.5, 19
    info_w = W * fs * CHAR_W
    pad = 24
    top = 58
    body_h = max(art_h, len(lines) * lh)
    width = int(pad + art_w + 36 + info_w + pad)
    height = int(top + body_h + 64)

    cls = {"muted": t["muted"], "dim": t["dim"], "text": t["text"], "blue": t["blue"], "blue_b": t["blue"]}

    # ---- animation timeline (seconds). CSS only, so it runs inside GitHub's <img> sandbox
    # and restarts every time the README is opened.
    cmd = "neofetch"
    t_type, per_char = 0.6, 0.11              # start typing, delay per keystroke
    t_out = t_type + len(cmd) * per_char + 0.35  # "Enter" pressed, output starts
    row_step, line_step = 0.022, 0.055
    t_end = t_out + max(len(art) * row_step, len(lines) * line_step) + 0.15

    def delay(sec):
        return f' style="animation-delay:{sec:.2f}s"'

    css = ('.a{opacity:0;animation:show .01s linear forwards}@keyframes show{to{opacity:1}}'
           '.h{animation:hide .01s linear forwards}@keyframes hide{to{opacity:0}}'
           f'.tc{{animation:type {len(cmd) * per_char:.2f}s steps({len(cmd)},end) {t_type:.2f}s forwards}}'
           f'@keyframes type{{to{{transform:translateX({len(cmd) * 13 * CHAR_W:.1f}px)}}}}'
           '@media (prefers-reduced-motion:reduce){.a{animation:none;opacity:1}.h{display:none}}')
    s = [svg_open(width, height, f"{name}: neofetch-style profile card", css)]
    s.append(f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" '
             f'fill="{t["bg"]}" stroke="{t["accent_border"]}"/>')

    # first prompt + typed command, one glyph at a time
    ps1 = f"{host}:~$ "
    cw = 13 * CHAR_W
    s.append(f'<text x="{pad}" y="34" font-size="13" class="b" xml:space="preserve" '
             f'textLength="{len(ps1) * cw:.1f}" lengthAdjust="spacing">'
             f'<tspan fill="{t["blue"]}">{host}</tspan><tspan fill="{t["text"]}">:~$ </tspan></text>')
    cx0 = pad + len(ps1) * cw
    for i, ch in enumerate(cmd):
        s.append(f'<text class="a b" x="{cx0 + i * cw:.1f}" y="34" font-size="13" fill="{t["text"]}"'
                 f'{delay(t_type + (i + 1) * per_char - 0.01)}>{escape(ch)}</text>')
    # typing cursor: blinks while idle, slides along while typing, vanishes on Enter
    s.append(f'<g class="h"{delay(t_out)}><rect class="tc" x="{cx0:.1f}" y="23" width="{cw * 0.95:.1f}" '
             f'height="14" fill="{t["text"]}"/></g>')

    # ascii avatar, printed top to bottom
    ay = top + (body_h - art_h) / 2
    for i, row in enumerate(art):
        runs, cur_txt, cur_col = [], "", None
        for ch, col in row:
            if ch == " ":
                col = cur_col  # spaces don't need their own colour
            if col != cur_col and cur_txt:
                runs.append((cur_txt, cur_col))
                cur_txt = ""
            cur_txt += ch
            cur_col = col
        if cur_txt:
            runs.append((cur_txt, cur_col))
        if not "".join(r[0] for r in runs).strip():
            continue
        spans = "".join(f'<tspan fill="{c or t["dim"]}">{escape(txt)}</tspan>' for txt, c in runs)
        s.append(f'<text class="a" x="{pad}" y="{ay + (i + 1) * alh:.1f}" font-size="{afs}" xml:space="preserve" '
                 f'textLength="{art_w:.1f}" lengthAdjust="spacingAndGlyphs"{delay(t_out + i * row_step)}>'
                 f'{spans}</text>')

    # info column, line by line
    ix = pad + art_w + 36
    bold = ' class="b"'
    for i, line in enumerate(lines):
        if not line:
            continue
        spans = "".join(f'<tspan fill="{cls[k]}"{bold if k.startswith("blue") else ""}>'
                        f'{escape(txt)}</tspan>' for txt, k in line)
        n = sum(len(txt) for txt, _ in line)
        s.append(f'<text class="a" x="{ix:.1f}" y="{top + (i + 1) * lh}" font-size="{fs}" xml:space="preserve" '
                 f'textLength="{n * fs * CHAR_W:.1f}" lengthAdjust="spacing"{delay(t_out + i * line_step)}>'
                 f'{spans}</text>')

    # closing prompt with a blinking cursor
    by = height - 26
    s.append(f'<g class="a"{delay(t_end)}>'
             f'<text x="{pad}" y="{by}" font-size="13" class="b" xml:space="preserve" '
             f'textLength="{len(ps1) * cw:.1f}" lengthAdjust="spacing">'
             f'<tspan fill="{t["blue"]}">{host}</tspan><tspan fill="{t["text"]}">:~$ </tspan></text>'
             f'<rect class="cur" x="{pad + len(ps1) * cw:.1f}" y="{by - 11}" width="{cw * 0.95:.1f}" '
             f'height="14" fill="{t["text"]}"/></g>')
    s.append("</svg>")
    return "".join(s)


def projects_card(projects, t) -> str:
    width, row_h, top = 700, 46, 104
    height = top + row_h * len(projects) + 16
    s = [svg_open(width, height, "ls ~/projects"), window(width, height, t), prompt(28, 76, "ls ~/projects", t)]
    for i, p in enumerate(projects):
        y = top + i * row_h
        cy = y + row_h / 2
        if i:
            s.append(f'<line x1="28" y1="{y}" x2="{width - 28}" y2="{y}" stroke="{t["rule"]}"/>')
        s.append(f'<text x="28" y="{cy + 4}" font-size="12" fill="{t["green"]}" opacity=".8">drwx</text>')
        nx = 82
        if p.get("lang"):
            s.append(lang_icon(82, cy - 9, p["lang"], p.get("color"), t))
            nx = 110
        name = p["name"] if len(p["name"]) <= 24 else p["name"][:23] + "…"
        s.append(f'<text x="{nx}" y="{cy + 5}" font-size="15" class="b" fill="{t["blue"]}">{escape(name)}/</text>')
        s.append(f'<text x="{width - 28}" y="{cy + 5}" font-size="13" text-anchor="end" fill="{t["green"]}">'
                 f'★ {p.get("stars", 0)}</text>')
    s.append("</svg>")
    return "".join(s)


def languages_card(langs, t) -> str:
    width, row_h, top = 700, 38, 100
    height = top + row_h * len(langs) + 14
    s = [svg_open(width, height, "Most used languages"), window(width, height, t),
         prompt(28, 76, "cat languages.txt", t)]
    peak = max((p for _, p, _ in langs), default=1) or 1
    bx, bw = 210, 400
    for i, (name, pct, color) in enumerate(langs):
        cy = top + i * row_h + row_h / 2
        c = readable(color, t["bg"])
        s.append(lang_icon(28, cy - 10, name, color, t, 20))
        s.append(f'<text x="58" y="{cy + 4.5}" font-size="13" class="b" fill="{t["text"]}">{escape(name)}</text>')
        s.append(f'<rect x="{bx}" y="{cy - 6}" width="{bw}" height="12" rx="6" fill="{t["track"]}"/>')
        s.append(f'<rect x="{bx}" y="{cy - 6}" width="{max(12, bw * pct / peak):.1f}" height="12" rx="6" fill="{c}"/>')
        s.append(f'<text x="{width - 28}" y="{cy + 4}" font-size="12" text-anchor="end" '
                 f'fill="{t["muted"]}">{pct:.0f}%</text>')
    s.append("</svg>")
    return "".join(s)


def activity_card(data, t, weeks: int = 26) -> str:
    days = sorted(data["days"], key=lambda d: d["date"])
    today = dt.date.fromisoformat(days[-1]["date"]) if days else dt.date.today()
    # align columns to Sunday-start weeks like GitHub
    start = today - dt.timedelta(days=(today.weekday() + 1) % 7 + 7 * (weeks - 1))
    by_date = {d["date"]: d for d in days}
    cell, gap = 13, 4
    gx, gy = 28, 100
    width = 700
    height = gy + 7 * (cell + gap) + 26
    cur, best = streaks(days)
    year_total = sum(d["count"] for d in days if d["date"].startswith(str(today.year)))

    s = [svg_open(width, height, "Contribution activity, last 26 weeks"), window(width, height, t),
         prompt(28, 76, "git log --since=26.weeks", t)]
    for w in range(weeks):
        for dow in range(7):
            d = start + dt.timedelta(days=w * 7 + dow)
            if d > today:
                continue
            lvl = by_date.get(d.isoformat(), {}).get("level", 0)
            s.append(f'<rect x="{gx + w * (cell + gap)}" y="{gy + dow * (cell + gap)}" width="{cell}" '
                     f'height="{cell}" rx="3" fill="{t["heat"][lvl]}"><title>{d}: '
                     f'{by_date.get(d.isoformat(), {}).get("count", 0)}</title></rect>')

    sx = gx + weeks * (cell + gap) + 44
    stats = [("STREAK", f"{cur} day{'s' * (cur != 1)}"), ("LONGEST", f"{best} day{'s' * (best != 1)}"),
             (f"CONTRIBUTIONS IN {today.year}", f"{year_total}")]
    for i, (label, value) in enumerate(stats):
        y = gy + 8 + i * 44
        s.append(f'<text x="{sx}" y="{y}" font-size="10" letter-spacing="1" fill="{t["muted"]}">{label}</text>')
        s.append(f'<text x="{sx}" y="{y + 24}" font-size="22" class="b" fill="{t["text"]}">{value}</text>')
    s.append("</svg>")
    return "".join(s)


# ----------------------------------------------------------------------------- readme

CARD_FILE = re.compile(r"(neofetch|projects|languages|activity)-(dark|light)(?:\.[0-9a-f]{8})?\.svg")


def write_cards(cards: dict[str, str]) -> dict[str, str]:
    """Write each card under a content-hashed name, e.g. neofetch-dark.1a2b3c4d.svg.

    GitHub caches README images by URL for several minutes, so a fixed file name keeps
    showing the old card after an update. A new name per version forces a fresh fetch.
    """
    names = {}
    for key, svg in cards.items():
        names[key] = f"{key}.{hashlib.sha1(svg.encode()).hexdigest()[:8]}.svg"
    keep = set(names.values())
    for old in ASSETS.glob("*.svg"):
        if CARD_FILE.fullmatch(old.name) and old.name not in keep:
            old.unlink()
    for key, svg in cards.items():
        (ASSETS / names[key]).write_text(svg, encoding="utf-8")
    return names


def update_readme(projects, names: dict[str, str]):
    if not README.exists():
        return
    links = " · ".join(f'<a href="{p["url"]}">{escape(p["name"])}</a>' for p in projects)
    text = README.read_text(encoding="utf-8")
    text = re.sub(r"(<!-- PROJECTS:START -->).*?(<!-- PROJECTS:END -->)",
                  lambda m: f"{m.group(1)}\n{links}\n{m.group(2)}", text, flags=re.S)
    text = CARD_FILE.sub(lambda m: names.get(f"{m.group(1)}-{m.group(2)}", m.group(0)), text)
    README.write_text(text, encoding="utf-8")


# ----------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="render with sample data (no network)")
    ap.add_argument("--avatar", help="local image to use for the ASCII art")
    args = ap.parse_args()

    cfg = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    if args.demo:
        data = demo_data()
    else:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        login = cfg.get("username") or os.environ.get("GH_LOGIN")
        if not token or not login:
            sys.exit("Set GH_TOKEN and a username (config.json or GH_LOGIN), or run with --demo.")
        data = fetch(login, token)

    avatar = load_avatar(data, args.avatar or cfg.get("avatar_path"))
    projects = pick_projects(data, cfg)
    langs = top_languages(data, cfg)

    ASSETS.mkdir(exist_ok=True)
    cards = {}
    for theme, t in THEMES.items():
        cards[f"neofetch-{theme}"] = neofetch_card(data, cfg, t, theme, avatar)
        cards[f"projects-{theme}"] = projects_card(projects, t)
        cards[f"languages-{theme}"] = languages_card(langs, t)
        cards[f"activity-{theme}"] = activity_card(data, t)
    names = write_cards(cards)
    update_readme(projects, names)
    print(f"Wrote 8 cards to {ASSETS} for {data['login']}")


if __name__ == "__main__":
    main()
