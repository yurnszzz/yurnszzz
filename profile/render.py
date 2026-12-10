"""Render the GitHub profile from the repository root, or any working directory.

GITHUB_TOKEN supplies GitHub GraphQL data. For a local authenticated refresh,
pass --github-cli. PROFILE_OFFLINE=1 uses a labelled, deterministic sample.
STATIC=1 writes the settled composition with no animation elements.
"""
import argparse
import base64
import datetime
import html
import io
import json
import math
import os
import random
import re
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image


ROOT = Path(__file__).resolve().parent
CARD_DIR = ROOT / "cards"
USERNAME = "yurnszzz"
STATIC = os.environ.get("STATIC") == "1"
OFFLINE = os.environ.get("PROFILE_OFFLINE") == "1"
INK, MUTED, BG, BORDER = "#F3EEE6", "#A29C94", "#0F1012", "#26292E"
ORANGE, BUTTER, SAGE, BLUSH = "#FF8A3D", "#FFD45C", "#8FD694", "#FF9EB1"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", SAGE, BUTTER, ORANGE]
ICONS = json.loads((ROOT / "icons.json").read_text(encoding="utf-8"))


def esc(value):
    return html.escape(str(value), quote=True)


def fmt(value):
    return f"{value:,}"


def font_path(family, weight):
    slug = "fragment-mono" if family == "Mono" else "bricolage-grotesque"
    return ROOT / "fonts" / f"{slug}-latin-{weight}-normal.woff"


@lru_cache(maxsize=4)
def metrics(family, weight):
    with TTFont(font_path(family, weight)) as font:
        units = font["head"].unitsPerEm
        widths = font["hmtx"].metrics
        return {code: widths[name][0] / units for code, name in font.getBestCmap().items()}


@lru_cache(maxsize=192)
def embedded_font(family, weight, characters):
    with TTFont(font_path(family, weight), recalcTimestamp=False) as font:
        options = subset.Options()
        options.layout_features = []
        shrink = subset.Subsetter(options=options)
        shrink.populate(text=characters)
        shrink.subset(font)
        font.flavor = "woff"
        buffer = io.BytesIO()
        font.save(buffer)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return (f"@font-face{{font-family:{family};font-weight:{weight};"
            f"src:url(data:font/woff;base64,{encoded}) format('woff')}}")


class Card:
    def __init__(self, width, height, title, description=""):
        self.width, self.height = width, height
        self.title, self.description = title, description
        self.parts, self.definitions, self.styles = [], [], []

    def add(self, markup):
        self.parts.append(markup)

    def defs(self, markup):
        self.definitions.append(markup)

    def style(self, css):
        self.styles.append(css)

    def measure(self, value, size, weight=500, mono=False):
        widths = metrics("Mono" if mono else "Bricolage", 400 if mono else weight)
        return size * sum(widths.get(ord(char), 0.6) for char in str(value))

    def text(self, x, y, value, size=16, weight=500, fill=INK, mono=False, anchor="start", extra=""):
        family = "Mono" if mono else "Bricolage"
        return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" '
                f'font-weight="{400 if mono else weight}" fill="{fill}" '
                f'text-anchor="{anchor}" {extra}>{esc(value)}</text>')

    def icon(self, slug, x, y, size, color=None):
        brand = ICONS[slug]
        return (f'<g transform="translate({x} {y}) scale({size / 24:.6f})">'
                f'<path fill="{color or brand["color"]}" d="{brand["path"]}"/></g>')

    def svg(self, static):
        # Keep the standalone static export free of SMIL, including animations
        # referenced from defs. The same settled artwork serves reduced motion.
        tree = ET.fromstring('<svg xmlns:xlink="http://www.w3.org/1999/xlink">'
                             + "<defs>" + "".join(self.definitions) + "</defs>"
                             + "".join(self.parts) + "</svg>")
        if static:
            for parent in tree.iter():
                for child in list(parent):
                    if child.tag in {"animate", "animateMotion", "animateTransform", "set"} or (
                            "motion" in child.get("class", "").split()):
                        parent.remove(child)
        used = defaultdict(set)
        for item in tree.iter("text"):
            family = item.get("font-family", "Bricolage")
            weight = int(item.get("font-weight", 500))
            used[family, weight].update("".join(item.itertext()))
        faces = "".join(embedded_font(f, w, "".join(sorted(chars))) for (f, w), chars in sorted(used.items()))
        stop = ("*{animation:none!important;transition:none!important}"
                ".motion{display:none!important}.still{display:inline!important}")
        css = (faces + "text{font-kerning:none;font-variant-ligatures:none}.still{display:none}"
               + "".join(self.styles) + "@media(prefers-reduced-motion:reduce){" + stop + "}"
               + (stop if static else ""))
        css = "\n".join(line.rstrip() for line in css.splitlines())
        # Namespaced xlink:href works in older SVG image viewers as well.
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        content = "".join(ET.tostring(child, encoding="unicode") for child in tree)
        w, h = self.width, self.height
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
               f'width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc">'
               f'<title id="title">{esc(self.title)}</title><desc id="desc">{esc(self.description)}</desc>'
               f'<style>{css}</style><rect x="1" y="1" width="{w-2}" height="{h-2}" rx="18" '
               f'fill="{BG}" stroke="{BORDER}" stroke-width="2"/>{content}</svg>\n')
        return svg.encode()

    def save(self, stem):
        # A <picture> source also respects the reader's preference in browsers
        # that don't pass the host document's media preference into SVG images.
        settled = self.svg(static=True)
        for directory, contents in [(CARD_DIR, settled if STATIC else self.svg(static=False)),
                                    (CARD_DIR / "static", settled)]:
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / (stem + ".svg")
            if not path.exists() or path.read_bytes() != contents:
                temp = path.with_suffix(".svg.tmp")
                temp.write_bytes(contents)
                temp.replace(path)


def download(url, payload=None, token=None):
    headers = {"User-Agent": "yurnszzz-profile-renderer", "Accept": "*/*"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=payload, headers=headers)
    with urllib.request.urlopen(request, timeout=18) as response:
        return response.read()


def graphql(query, variables, cli):
    payload = json.dumps({"query": query, "variables": variables}).encode()
    if cli:
        result = subprocess.run(["gh", "api", "graphql", "--input", "-"], input=payload,
                                capture_output=True, check=True, timeout=35).stdout
    else:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            raise ValueError("GITHUB_TOKEN is unset")
        result = download("https://api.github.com/graphql", payload, token)
    decoded = json.loads(result)
    if decoded.get("errors"):
        raise ValueError("GitHub GraphQL returned errors")
    return decoded["data"]


def sample_data(today):
    start = today - datetime.timedelta(days=364)
    rng = random.Random(533)
    days = [(start + datetime.timedelta(days=i), rng.choice([0, 0, 0, 1, 2, 4, 6, 9])) for i in range(365)]
    return dict(github_source="Sample data", days=days, total=sum(n for _, n in days), commits=213,
                prs=18, issues=7, stars=32, followers=24, repos=16, contributed_to=9, years=3,
                languages=[("Python", 5500), ("JavaScript", 2600), ("HTML", 1200), ("CSS", 700)])


def github_data(today, cli):
    start = today - datetime.timedelta(days=364)
    query = """query($login:String!, $start:DateTime!, $end:DateTime!) {
      user(login:$login) { createdAt followers { totalCount }
        repositoriesContributedTo(privacy:PUBLIC,includeUserRepositories:false) {totalCount}
        contributionsCollection(from:$start,to:$end) {
          totalCommitContributions totalPullRequestContributions totalIssueContributions
          contributionCalendar { weeks { contributionDays { date contributionCount } } }
        }
      }
    }"""
    args = dict(login=USERNAME, start=start.isoformat() + "T00:00:00Z", end=today.isoformat() + "T23:59:59Z")
    u = graphql(query, args, cli)["user"]
    cc = u["contributionsCollection"]
    calendar = {datetime.date.fromisoformat(d["date"]): d["contributionCount"]
                for week in cc["contributionCalendar"]["weeks"] for d in week["contributionDays"]}
    days = [(day, calendar.get(day, 0)) for day in (start + datetime.timedelta(days=i) for i in range(365))]
    created = datetime.date.fromisoformat(u["createdAt"][:10])
    owned_query = """query($login:String!, $after:String) {user(login:$login) {
      repositories(first:50,after:$after,privacy:PUBLIC,ownerAffiliations:OWNER) {
        nodes { id stargazerCount languages(first:100) {edges {size node {name}} pageInfo {hasNextPage endCursor}} }
        totalCount pageInfo {hasNextPage endCursor}
      }}}"""
    extra_langs = """query($id:ID!, $after:String!) {node(id:$id) {... on Repository {
        languages(first:100,after:$after) {edges {size node {name}} pageInfo {hasNextPage endCursor}} }}}"""
    stars, cursor, langs = 0, None, Counter()
    while True:
        repos = graphql(owned_query, dict(login=USERNAME, after=cursor), cli)["user"]["repositories"]
        for repo in repos["nodes"]:
            stars += repo["stargazerCount"]
            page = repo["languages"]
            while True:
                for edge in page["edges"]:
                    langs[edge["node"]["name"]] += edge["size"]
                if not page["pageInfo"]["hasNextPage"]:
                    break
                page = graphql(extra_langs, dict(id=repo["id"], after=page["pageInfo"]["endCursor"]), cli)["node"]["languages"]
        if not repos["pageInfo"]["hasNextPage"]:
            break
        cursor = repos["pageInfo"]["endCursor"]
    return dict(github_source="GitHub", days=days, total=sum(n for _, n in days), commits=cc["totalCommitContributions"],
                prs=cc["totalPullRequestContributions"], issues=cc["totalIssueContributions"],
                followers=u["followers"]["totalCount"], contributed_to=u["repositoriesContributedTo"]["totalCount"],
                repos=repos["totalCount"], stars=stars, languages=sorted(langs.items(), key=lambda x: (-x[1], x[0])),
                years=today.year - created.year - ((today.month, today.day) < (created.month, created.day)))


class AchievementPage(HTMLParser):
    """GitHub renders a summary per badge and often repeats it in the sidebar."""
    def __init__(self):
        super().__init__()
        self.badges = {}
        self.badge = None
        self.in_summary = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "summary":
            self.in_summary = "achievement-card" in attrs.get("class", "").split()
            self.badge = None
        alt = attrs.get("alt", "")
        if tag == "img" and alt.startswith("Achievement: "):
            name = alt.removeprefix("Achievement: ").strip()
            img = attrs.get("src", "")
            # GitHub asset filenames also encode the tier when the chip is absent.
            tier = next((i for suffix, i in [("-gold-",4), ("-silver-",3), ("-bronze-",2)] if suffix in img), 1)
            self.badges[name] = max(self.badges.get(name, 1), tier)
            if self.in_summary:
                self.badge = name

    def handle_endtag(self, tag):
        if tag == "summary":
            self.in_summary = False
            self.badge = None

    def handle_data(self, text):
        match = re.fullmatch(r"\s*[x×]\s*(\d+)\s*", text, re.I)
        if self.badge and match:
            self.badges[self.badge] = max(self.badges[self.badge], int(match[1]))


def profile_data(cli):
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date()
    try:
        if OFFLINE:
            raise ValueError("offline mode")
        data = github_data(today, cli)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("Using labelled sample GitHub data:", exc)
        data = sample_data(today)
    try:
        if OFFLINE:
            raise ValueError("offline mode")
        page = download(f"https://github.com/{USERNAME}?tab=achievements").decode("utf-8")
        parser = AchievementPage()
        parser.feed(page)
        if not parser.badges and ('octolytics-dimension-user_login' not in page or USERNAME not in page):
            raise ValueError("profile page unavailable")
        data.update(achievements=list(parser.badges.items()), achievement_source="GitHub")
    except (OSError, ValueError) as exc:
        print("Using labelled sample achievements:", exc)
        data.update(achievements=[("Pull Shark", 2), ("Quickdraw", 1), ("Pair Extraordinaire", 1)],
                    achievement_source="Sample data")
    try:
        if OFFLINE:
            raise ValueError("offline mode")
        avatar = Image.open(io.BytesIO(download(f"https://avatars.githubusercontent.com/{USERNAME}?s=400"))).convert("RGB")
    except (OSError, ValueError):
        avatar = Image.open(ROOT / "avatar.jpg").convert("RGB") if (ROOT / "avatar.jpg").exists() else None
    data["avatar"] = avatar
    print(f'Analytics: {data["github_source"]}. Achievements: {data["achievement_source"]}.')
    return data



# Profile portrait, introduction, and toolkit
def profile_portrait(avatar):
    """Crop the user's photo; an unavailable photo gets an explicit monogram."""
    if avatar is None:
        from PIL import ImageDraw
        portrait = Image.new("RGB", (240, 240), "#242825")
        pen = ImageDraw.Draw(portrait)
        pen.ellipse((-55, 132, 228, 416), fill="#334138")
        pen.polygon([(57, 61), (77, 61), (77, 113), (111, 113), (111, 61),
                     (131, 61), (131, 180), (111, 180), (111, 134), (77, 134),
                     (77, 180), (57, 180)], fill="#F3EEE6")
        pen.polygon([(144, 62), (178, 62), (196, 80), (196, 100), (177, 100),
                     (177, 83), (144, 83)], fill="#FF8A3D")
        pen.polygon([(143, 99), (196, 135), (196, 161), (177, 180),
                     (144, 180), (144, 159), (175, 159), (175, 145), (143, 124)],
                    fill="#FF8A3D")
    else:
        portrait = avatar.convert("RGB")
        side = min(portrait.size)
        x, y = (portrait.width - side) // 2, (portrait.height - side) // 2
        portrait = portrait.crop((x, y, x + side, y + side)).resize((240, 240), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    portrait.save(buffer, format="JPEG", quality=86, optimize=True)
    return portrait, "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def hero_portrait(c, data, portrait, uri):
    cx, cy, radius, orbit_radius = 274, 275, 150, 224
    c.defs(f'''<radialGradient id="portraitGlow"><stop stop-color="{ORANGE}" stop-opacity=".16"/>
      <stop offset=".62" stop-color="#68442C" stop-opacity=".25"/><stop offset="1" stop-color="{BG}" stop-opacity="0"/></radialGradient>
      <linearGradient id="portraitRing" x2="1" y2="1" gradientUnits="objectBoundingBox"><stop stop-color="{ORANGE}"/>
      <stop offset=".47" stop-color="{BUTTER}"/><stop offset=".78" stop-color="{SAGE}"/><stop offset="1" stop-color="{ORANGE}"/></linearGradient>
      <linearGradient id="portraitScan" x2="0" y2="1"><stop stop-color="{BUTTER}" stop-opacity="0"/>
      <stop offset=".88" stop-color="{BUTTER}" stop-opacity=".19"/><stop offset=".96" stop-color="#FFFFFF" stop-opacity=".55"/>
      <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></linearGradient>
      <clipPath id="portraitDisk"><circle cx="{cx}" cy="{cy}" r="{radius}"/></clipPath>
      <clipPath id="portraitBay"><rect x="16" y="16" width="515" height="525" rx="16"/></clipPath>''')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="260" fill="url(#portraitGlow)"/>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{orbit_radius}" fill="none" stroke="#514C42" stroke-dasharray="2 7"/>')
    days = data["days"]
    # Exactly 52 Sunday-based weeks, ending with the latest calendar week.
    totals = [0] * 52
    if days:
        reference = days[-1][0].toordinal()
        last_sunday = reference - (days[-1][0].weekday() + 1) % 7
        for date, count in days:
            index = 51 + (date.toordinal() - last_sunday) // 7
            if 0 <= index < 52:
                totals[index] += count
    maximum = max(1, max(totals))
    for index, count in enumerate(totals):
        angle = 360 * index / 52
        scaled = math.sqrt(count / maximum)
        color = HEAT[1 + round((len(HEAT) - 2) * scaled)] if count else "#353934"
        c.add(f'<path d="M{cx} {cy-169}v{-7-24*scaled:.1f}" transform="rotate({angle:.2f} {cx} {cy})" stroke="{color}" stroke-width="6" stroke-linecap="round"/>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="157" fill="none" stroke="#3D3A32" stroke-width="2"/>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="157" fill="none" stroke="url(#portraitRing)" stroke-width="4.5" stroke-dasharray="762 224.5" stroke-linecap="round" class="gradientRing"/>')
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{radius+1}" fill="#16181B" stroke="#5D584E"/>')
    image = f'<image x="{cx-radius}" y="{cy-radius}" width="{2*radius}" height="{2*radius}" href="{uri}" clip-path="url(#portraitDisk)"/>'
    c.defs(f'<g id="heroImage">{image}</g>')
    c.add('<use href="#heroImage" class="still"/>')
    if not STATIC:
        rng = random.Random(214)
        tile_count, diameter = 24, radius * 2
        tile_size = diameter / tile_count
        sampled = portrait.resize((tile_count, tile_count), Image.Resampling.BOX)
        tiles = []
        for row in range(tile_count):
            for col in range(tile_count):
                nx, ny = (col + .5) / tile_count * 2 - 1, (row + .5) / tile_count * 2 - 1
                if nx * nx + ny * ny > 1:
                    continue
                x, y = cx - radius + col * tile_size, cy - radius + row * tile_size
                angle = math.atan2(ny, nx) + rng.uniform(-.65, .65)
                distance = rng.uniform(48, 132)
                dx, dy = distance * math.cos(angle), distance * math.sin(angle)
                rotation = rng.randrange(-145, 146)
                color = "#%02x%02x%02x" % sampled.getpixel((col, row))
                tiles.append(f'<rect class="photoTile" x="{x:.1f}" y="{y:.1f}" width="{tile_size-.25:.2f}" height="{tile_size-.25:.2f}" rx="1.3" fill="{color}" style="--dx:{dx:.1f}px;--dy:{dy:.1f}px;--r:{rotation}deg;--lag:{rng.uniform(0,.65):.2f}s"/>')
        c.add('<g class="motion" clip-path="url(#portraitBay)">' + ''.join(tiles) + '</g>')
        c.add('<use href="#heroImage" class="motion portraitPhoto"/>')
        c.add(f'<g class="motion" clip-path="url(#portraitDisk)"><rect x="{cx-radius}" y="{cy-radius-53}" width="{diameter}" height="53" fill="url(#portraitScan)" class="photoScan"/></g>')
    orbit = [("python", "#79B4DA"), ("git", "#F67B62"), ("jupyter", "#F39054"), ("mysql", "#76A9C2"),
             ("github", INK), ("scikitlearn", "#F6AA58"), ("docker", "#68ABDC"), ("javascript", BUTTER)]
    satellites = []
    for i, (slug, tint) in enumerate(orbit):
        angle = -.5 * math.pi + (i + .35) * math.tau / len(orbit)
        x, y = cx + orbit_radius * math.cos(angle), cy + orbit_radius * math.sin(angle)
        badge = ('<circle r="21.5" fill="#17191C" stroke="#3B3B36" stroke-width="1.4"/>'
                 + c.icon(slug, -10.5, -10.5, 21, tint))
        satellites.append(f'<g transform="translate({x:.2f} {y:.2f})"><g class="counterOrbit">{badge}</g></g>')
    c.add(f'<g class="techOrbit">{"".join(satellites)}</g>')
    c.style(f'''
      @media (prefers-reduced-motion:no-preference) {{
        .gradientRing,.techOrbit {{transform-origin:{cx}px {cy}px;animation:spinPortrait 9s linear infinite}}
        .techOrbit {{animation-duration:60s}}
        .counterOrbit {{transform-origin:0 0;animation:spinPortrait 60s linear infinite reverse}}
        .photoTile {{transform-box:fill-box;transform-origin:center;animation:tileFlight 14s cubic-bezier(.25,.78,.28,1) infinite;animation-delay:calc(-1.35s + var(--lag))}}
        .portraitPhoto {{animation:photoExposure 14s -1.35s ease-in-out infinite}}
        .photoScan {{animation:scanExposure 14s -1.35s linear infinite}}
      }}
      @keyframes spinPortrait {{to {{transform:rotate(360deg)}}}}
      @keyframes tileFlight {{
        0%,100% {{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.35)}}
        15%,76% {{opacity:1;transform:translate(0,0) rotate(0deg) scale(1)}}
        94% {{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r)) scale(.35)}}
      }}
      @keyframes photoExposure {{0%,15%,86%,100% {{opacity:0}} 24%,74% {{opacity:1}}}}
      @keyframes scanExposure {{0%,30% {{opacity:0;transform:translateY(0)}}
        32% {{opacity:1;transform:translateY(0)}} 48% {{opacity:1;transform:translateY(354px)}}
        49%,100% {{opacity:0;transform:translateY(354px)}}}}
    ''')
    bubble = "Open to work"
    bw = c.measure(bubble, 15, mono=True) + 47
    bx, by = cx + 53, cy + 99
    c.add(f'<rect x="{bx}" y="{by}" width="{bw:.1f}" height="37" rx="18.5" fill="#192820" stroke="{BG}" stroke-width="4"/>')
    c.add(f'<circle cx="{bx+18}" cy="{by+18.5}" r="5" fill="{SAGE}"/>')
    c.add(c.text(bx+32, by+24, bubble, 15, fill=SAGE, mono=True))
    if data["avatar"] is None:
        c.add(c.text(cx, 537, "Initials · photo unavailable", 12, fill=MUTED, mono=True, anchor="middle"))


def hero_roles(c, x, y):
    roles = ["Open to IT Risk Assistant & Technology Risk roles", "Information Systems student",
             "IT audit & governance researcher", "Data science practitioner"]
    role_size = 21
    c.add('<g class="still">' + c.text(x, y, roles[0], role_size, fill=ORANGE, mono=True) + '</g>')
    if STATIC:
        return
    for i, role in enumerate(roles):
        width = c.measure(role, role_size, mono=True)
        c.defs(f'<clipPath id="roleClip{i}"><rect x="{x}" y="{y-27}" width="{width+1:.2f}" height="36" class="roleWidth{i}"/></clipPath>')
        c.add(f'<g class="motion role{i}"><g clip-path="url(#roleClip{i})">' + c.text(x, y, role, role_size, fill=ORANGE, mono=True) +
              f'</g><g class="roleCursor{i}"><rect x="{x+1}" y="{y-17}" width="10" height="21" rx="1" fill="{ORANGE}"/></g></g>')
        delay = -(2 + (len(roles) - i) * 4)
        c.style(f'''
          .role{i} {{opacity:0}}
          @media (prefers-reduced-motion:no-preference) {{
            .role{i} {{animation:roleShow 16s {delay}s linear infinite}}
            .roleWidth{i} {{animation:type{i} 16s {delay}s steps({len(role)},end) infinite}}
            .roleCursor{i} {{animation:cursor{i} 16s {delay}s steps({len(role)},end) infinite}}
          }}
          @keyframes type{i} {{0%,24%,100% {{width:0}} 8%,19% {{width:{width+1:.2f}px}}}}
          @keyframes cursor{i} {{0%,24%,100% {{transform:translateX(0)}} 8%,19% {{transform:translateX({width:.2f}px)}}}}
        ''')
    c.style('@keyframes roleShow {0%,24.8%{opacity:1} 25%,99.99%{opacity:0}}')


def render_header(data, portrait, uri):
    c = Card(1280, 560, "Hasan Shofiyyur Rahman", "Open to IT Risk Assistant, IT Risk Management and Technology Risk positions. Information Systems student at UPN Veteran Jakarta.")
    hero_portrait(c, data, portrait, uri)
    x = 552
    c.add(c.text(x, 61, "~/github $ whoami", 17, fill=SAGE, mono=True))
    c.add(c.text(1236, 61, "@yurnszzz", 14, fill=MUTED, mono=True, anchor="end"))
    c.add(c.text(x-3, 140, "Hasan Shofiyyur", 70, 800, extra='letter-spacing="-2"'))
    c.add(c.text(x-3, 206, "Rahman", 70, 800, extra='letter-spacing="-2"'))
    hero_roles(c, x, 255)
    glyphs = [
        '<path d="M16 8c0 5-6 10-6 10S4 13 4 8a6 6 0 1 1 12 0Z"/><circle cx="10" cy="8" r="2"/>',
        '<path d="m1 7 9-4 9 4-9 4-9-4Zm4 3v4c3 3 7 3 10 0v-4m4-3v7"/>',
        '<path d="M2 4c4-1 6 0 8 2 2-2 5-3 8-2v12c-3-1-6-1-8 1-2-2-5-2-8-1V4Zm8 2v11"/>',
    ]
    lines = ["Tangerang Selatan, Indonesia",
             'S1 Sistem Informasi · UPN "Veteran" Jakarta · 2024 intake',
             "Learning COBIT 2019, TOGAF ADM, and deep learning"]
    for i, (symbol, line) in enumerate(zip(glyphs, lines)):
        yy = 312 + i * 35
        c.add(f'<g transform="translate({x} {yy-17})" fill="none" stroke="{[ORANGE,BUTTER,SAGE][i]}" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.55">{symbol}</g>')
        c.add(c.text(x+31, yy, line, 20, fill=INK))
    c.add(f'<path d="M{x} 413H1236" stroke="{BORDER}"/>')
    labels = [("followers", "Followers"), ("stars", "Stars"), ("repos", "Public repos"), ("total", "Contributions · 1yr")]
    for i, (key, label) in enumerate(labels):
        xx = x + i * 165
        c.add(c.text(xx, 467, fmt(data[key]), 36, 800))
        c.add(c.text(xx, 495, label, 14, fill=MUTED, mono=True))
    c.add(c.text(x, 532, data["github_source"], 12, fill=BUTTER if "sample" in data["github_source"].lower() else MUTED, mono=True))
    c.save("header")


def render_chat(uri):
    c = Card(1280, 600, "About Hasan", "Eight messages on IT risk, the Telkom internship, research, and student leadership.")
    c.defs('<clipPath id="miniAvatar"><circle cx="61" cy="44" r="24"/></clipPath>')
    c.add('<path d="M2 19q0-17 17-17h1242q17 0 17 17v66H2Z" fill="#17191C"/>')
    c.add(f'<circle cx="61" cy="44" r="26" stroke="#454844" fill="{BG}"/><image href="{uri}" x="37" y="20" width="48" height="48" clip-path="url(#miniAvatar)"/>')
    c.add(f'<circle cx="80" cy="62" r="6.3" fill="{SAGE}" stroke="#17191C" stroke-width="2.5"/>')
    c.add(c.text(101, 42, "Hasan Shofiyyur Rahman", 24, 700))
    c.add(c.text(102, 65, "online · usually replies in a commit", 13, fill=SAGE, mono=True))
    c.add(c.text(1238, 50, "ABOUT ME", 13, fill=MUTED, mono=True, anchor="end", extra='letter-spacing="1"'))
    c.add(f'<path d="M2 85h1276" stroke="{BORDER}"/>')
    messages = [
        "What kind of work are you looking for?",
        "I’m open to IT Risk Assistant and other IT risk positions.",
        "What did you work on at Telkom?",
        "I reviewed IT controls, mapped Azure responsibilities, and wrote continuity exercises.",
        "What have you published?",
        "Three papers on information systems design and cybersecurity, including a hospital EMR assessment.",
        "What keeps you busy outside class?",
        "I lead BSO Ar-Risalah FIK and build data projects in Python.",
    ]
    c.style('''@media (prefers-reduced-motion:no-preference) {
        .typingDot {animation:dotBounce .88s var(--delay) ease-in-out infinite}
      } @keyframes dotBounce {0%,62%,100%{transform:translateY(0);opacity:.55}
        30%{transform:translateY(-4px);opacity:1}}''')
    y = 105
    for i, message in enumerate(messages):
        reply = i % 2 == 1
        size = 20
        lines = [""]
        for word in message.split():
            candidate = (lines[-1] + " " + word).strip()
            if lines[-1] and c.measure(candidate, size) > 635:
                lines.append(word)
            else:
                lines[-1] = candidate
        width = max(c.measure(line, size) for line in lines) + 40
        height = 41 + 23 * (len(lines) - 1)
        x = 1236 - width if reply else 44
        fill = ORANGE if reply else "#222529"
        ink = "#261910" if reply else INK
        small_x = 1236 - 68 if reply else 44
        tail_x = x + width if reply else x
        sign = 1 if reply else -1
        c.add(f'<g class="chatLine{i}"><rect x="{x:.2f}" y="{y}" width="{width:.2f}" height="{height}" rx="18.5" fill="{fill}"/>')
        c.add(f'<path d="M{tail_x-sign*12:.2f} {y+height-2}q{sign*8} 3 {sign*17} 2q{-sign*6} -4 {-sign*7} -13Z" fill="{fill}"/>')
        for j, line in enumerate(lines):
            c.add(c.text(x+20, y+27+23*j, line, size, fill=ink))
        c.add('</g>')
        if not STATIC:
            dots = ''.join(f'<circle class="typingDot" style="--delay:{-j*.14}s" cx="{small_x+21+j*13}" cy="{y+21}" r="3.5" fill="{ink}"/>' for j in range(3))
            c.add(f'<g class="motion chatDots{i}" opacity="0"><rect x="{small_x}" y="{y}" width="68" height="41" rx="20" fill="{fill}"/>{dots}</g>')
        start = 1 + i * 9.8
        reveal = start + (5 if reply else 3.8)
        c.style(f'''
            @media (prefers-reduced-motion:no-preference) {{
              .chatLine{i} {{animation:chatLine{i} 22s -3.2s infinite}}
              .chatDots{i} {{animation:chatDots{i} 22s -3.2s infinite}}
            }}
            @keyframes chatLine{i} {{0%,{reveal:.2f}% {{opacity:0;transform:translate({sign*11}px,6px)}}
              {reveal+1.3:.2f}%{{opacity:1;transform:translate({-sign}px,-.6px)}}
              {reveal+2.3:.2f}%,96%{{opacity:1;transform:none}}100%{{opacity:0;transform:translateY(-3px)}}}}
            @keyframes chatDots{i} {{0%,{start-.1:.2f}%,{reveal+.45:.2f}%,100% {{opacity:0}}
              {start+.5:.2f}%,{reveal-.45:.2f}% {{opacity:1}}}}
        ''')
        y += height + 14
    c.height = y + 12
    c.save("about")


# Each orbit uses official brand artwork or a small diagram for an unbranded method.
TOOL_ORBITS = [
    ("Code & engineering", ORANGE, [
        ("Python", "python", "#34688A"), ("Java", "openjdk", "#A3452F"),
        ("JavaScript", "javascript", "#886C08"), ("C", "c", "#395675"),
        ("PHP", "php", "#565E84"), ("CSS", "css3", "#205D87"),
        ("HTML", "html5", "#A33F22"), ("Git", "git", "#AC4029"),
        ("GitHub", "github", "#282B2B"), ("Docker", "docker", "#206493"),
        ("VS Code", "visualstudiocode", "#176796"), ("MySQL", "mysql", "#245A70"),
    ]),
    ("Data, AI & cloud", BUTTER, [
        ("pandas", "pandas", "#272240"), ("NumPy", "numpy", "#245E79"),
        ("scikit-learn", "scikitlearn", "#A05B16"), ("Jupyter", "jupyter", "#B24F23"),
        ("Kaggle", "kaggle", "#16637D"), ("Matplotlib", "matplotlib", ""),
        ("Firebase", "firebase", "#A65311"), ("IBM Granite", "ibm", "#344969"),
        ("LangChain", "langchain", "#225250"), ("Excel", "microsoftexcel", "#21623C"),
        ("Azure", "microsoftazure", "#235F89"), ("RAG", "", "RAG"),
    ]),
    ("Risk & governance", SAGE, [
        ("COBIT 2019", "", "COBIT"), ("COSO", "", "COSO"),
        ("ITIL v3", "", "ITIL3"), ("ITIL 4", "", "ITIL4"),
        ("NIST CSF 2.0", "nistcsf", ""), ("OCTAVE Allegro", "", "OCT"),
        ("TOGAF ADM", "", "TOGAF"), ("WebQual 4.0", "", "WQ"),
        ("ITGC", "", "ITGC"), ("EUC", "", "EUC"),
        ("Azure CUECs", "microsoftazure", "#235F89"), ("Business continuity", "", "BCP"),
    ]),
]


# Small illustrations distinguish methods that have no distributable brand mark.
# Official artwork is stored separately so its colors and proportions are preserved.
METHOD_DIAGRAMS = {
    "RAG": "M3 3h8v10H3z M6 6h3m-3 3h2 M12 7h3l3 3 M13 14h8v6h-5l-3 2z",
    "COBIT": "M12 2 21 7l-9 5-9-5z M3 12l9 5 9-5 M3 17l9 5 9-5",
    "COSO": "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5v10 M3 12l9 5 9-5",
    "ITIL3": "M6 6a8 8 0 0 1 13 2l1 3 M20 6v5h-5 M18 18a8 8 0 0 1-13-2l-1-3 M4 18v-5h5",
    "ITIL4": "M5 7a8 8 0 0 1 14 2l1 2 M20 6v5h-5 M19 17a8 8 0 0 1-14-2l-1-2 M4 18v-5h5 M10 12l2 2 3-4",
    "OCT": "M12 2 21 6v6c0 5-4 8-9 10-5-2-9-5-9-10V6z M7 13l3-3 3 3 4-5",
    "TOGAF": "M9 2h6v5H9z M12 7v4 M4 15v-4h16v4 M1 15h6v6H1z M9 15h6v6H9z M17 15h6v6h-6z M12 11v4",
    "WQ": "M2 3h20v15H2z M2 7h20 M6 14l3-4 3 3 5-4 M9 21h6",
    "ITGC": "M3 5h9m5 0h4 M3 12h2m5 0h11 M3 19h11m5 0h2 M12 2v6m-7 1v6m9 1v6",
    "EUC": "M2 3h20v14H2z M8 21h8m-4-4v4 M6 7h5v6H6z M14 7h4m-4 3h4m-4 3h4",
    "BCP": "M3 11a9 9 0 1 1 2 7 M3 6v5h5 M7 14h3l2-5 2 7 2-4h3",
}
PUBLISHERS = {"COBIT 2019": "ISACA", "ITIL v3": "Office of Government Commerce", "ITIL 4": "AXELOS",
              "NIST CSF 2.0": "NIST", "OCTAVE Allegro": "Carnegie Mellon SEI", "TOGAF ADM": "The Open Group"}


def tool_ball(c, name, slug, tone, ball_id, marks):
    if slug in marks:
        mark = marks[slug]
        glyph = (f'<svg x="-20" y="-20" width="40" height="40" viewBox="{esc(mark["viewBox"])}">'
                 f'{mark["body"]}</svg>')
    elif slug:
        glyph = c.icon(slug, -16, -16, 32, tone)
    else:
        scope = {"COBIT": "ISACA", "COSO": "COSO", "ITIL3": "OGC", "ITIL4": "AXELOS",
                 "OCT": "SEI", "TOGAF": "Open Group", "WQ": "WebQual"}.get(tone)
        placement = "translate(-11.7 -19) scale(.975)" if scope else "translate(-15.6 -15.6) scale(1.3)"
        glyph = (f'<g transform="{placement}" fill="none" stroke="#374637" '
                 f'stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'
                 f'<path d="{METHOD_DIAGRAMS[tone]}"/></g>')
        if scope:
            size = min(11, 49 / c.measure(scope, 1, 700))
            glyph += c.text(0, 16, scope, size, 700, "#293B31", anchor="middle")
    c.defs(f'<g id="{ball_id}"><title>{esc(name)}</title>'
           '<ellipse cx="1" cy="35" rx="24" ry="5" fill="url(#ballShadow)"/>'
           '<circle r="32" fill="url(#creamBall)"/><circle r="32" fill="url(#ballRim)"/>'
           + glyph + '<path d="M-24-11Q-21-24-7-26" fill="none" stroke="white" stroke-opacity=".82" '
           'stroke-width="3" stroke-linecap="round"/><ellipse cx="10" cy="-24" rx="2.1" ry="1.4" fill="#FFF" opacity=".8"/></g>')


def draw_tool_ring(c, number, title, accent, tools, marks):
    cy = 185 + number * 203
    rx, ry = 520, 38
    duration = (30, 36, 42)[number]
    direction = -1 if number == 1 else 1
    c.add(c.text(640, cy-73, title.upper(), 16, fill=accent, mono=True, anchor="middle",
                 extra='letter-spacing="1.5"'))
    c.add(f'<g transform="translate(640 {cy})">')
    track = (f'<ellipse rx="{rx}" ry="{ry}" fill="none" stroke="{accent}" stroke-opacity=".42" '
             'stroke-width="1.5" stroke-dasharray="2 7" stroke-linecap="round"/>')
    c.add(track)
    near, far, still, captions = [], [], [], []
    frames = 72
    first = ("Python", "Matplotlib", "NIST CSF 2.0")[number]
    first_index = next(i for i, tool in enumerate(tools) if tool[0] == first)
    for i, (name, slug, tone) in enumerate(tools):
        ball_id = f"ball{number}-{i}"
        tool_ball(c, name, slug, tone, ball_id, marks)
        # Zero angle is center-front. The settled frame spotlights a tool in each group.
        phase = ((i - first_index) % len(tools)) / len(tools)
        points, scales, brightness, front, label_alpha = [], [], [], [], []
        for step in range(frames+1):
            angle = math.tau * (phase + direction * step / frames)
            depth = math.cos(angle)
            points.append(f"{rx*math.sin(angle):.1f} {ry*depth:.1f}")
            scales.append(f"{.87+.25*depth:.3f}")
            brightness.append(f"{.80+.20*depth:.3f}")
            front.append(depth >= -1e-8)
            # The centered caption belongs to the nearest ball for its whole slot.
            distance = abs((phase + direction * step / frames + .5) % 1 - .5) * len(tools)
            label_alpha.append(f"{min(1, max(0, (0.5-distance)*6)):.2f}")
        # A matte under the shaded surface keeps rear logos from bleeding through at the ends.
        matte = f'<circle r="32" fill="{BG}"/>'
        still.append((math.cos(phase * math.tau),
                      f'<g transform="translate({points[0]}) scale({scales[0]})">{matte}'
                      f'<use href="#{ball_id}" opacity="{brightness[0]}"/></g>'))
        issuer = PUBLISHERS.get(name)
        label = name + ("  ·  " + issuer if issuer and not name.startswith(issuer) else "")
        caption = c.text(0, 96, label, 18, 700, INK, anchor="middle")
        if i == first_index:
            captions.append(f'<g class="still">{caption}</g>')
        if STATIC:
            continue
        timing = f'dur="{duration}s" repeatCount="indefinite"'
        mover_id = f"orbit{number}-{i}"
        c.defs(f'<g id="{mover_id}" class="motion"><g transform="translate({points[0]})">'
               f'<animateTransform attributeName="transform" type="translate" values="{";".join(points)}" {timing}/>'
               f'<g transform="scale({scales[0]})">'
               f'<animateTransform attributeName="transform" type="scale" values="{";".join(scales)}" {timing}/>'
               f'{matte}<use href="#{ball_id}" opacity="{brightness[0]}">'
               f'<animate attributeName="opacity" values="{";".join(brightness)}" {timing}/></use></g></g></g>')
        # Paint whole far-side balls first. Switch layers at the ellipse's ends so
        # a foreground ball always passes in front of its returning neighbor.
        for layer, near_side in ((near, True), (far, False)):
            changes = [(0, front[0] == near_side)]
            for frame in range(1, frames+1):
                if front[frame] != front[frame-1]:
                    changes.append((frame, front[frame] == near_side))
            if changes[-1][0] != frames:
                changes.append((frames, changes[0][1]))
            times = ";".join(f"{frame/frames:.5f}" for frame, _ in changes)
            states = ";".join("visible" if shown else "hidden" for _, shown in changes)
            layer.append(f'<g visibility="{states.split(";")[0]}"><animate attributeName="visibility" '
                         f'calcMode="discrete" keyTimes="{times}" values="{states}" {timing}/>'
                         f'<use href="#{mover_id}"/></g>')
        captions.append(f'<g class="motion" opacity="{label_alpha[0]}">'
                        f'<animate attributeName="opacity" values="{";".join(label_alpha)}" {timing}/>{caption}</g>')
    c.add('<g class="still">' + "".join(orb for _, orb in sorted(still)) + '</g>')
    c.add('<g class="motion">' + "".join(far + near) + '</g>')
    c.add("".join(captions) + '</g>')


def render_stack():
    marks = json.loads((ROOT / "marks.json").read_text(encoding="utf-8"))
    description = ". ".join(f"{title}: " + ", ".join(name for name, _, _ in tools)
                            for title, _, tools in TOOL_ORBITS)
    c = Card(1280, 720, "Tech stack", description)
    c.add(c.text(42, 54, "Tech stack", 33, 800))
    c.add(c.text(1238, 49, "36 tools & methods", 14, fill=MUTED, mono=True, anchor="end"))
    c.defs('''<radialGradient id="creamBall" cx=".35" cy=".26" r=".78">
      <stop stop-color="white"/><stop offset=".38" stop-color="#F8F3EA"/>
      <stop offset=".74" stop-color="#E1D9CC"/><stop offset="1" stop-color="#B7AD9E"/></radialGradient>
      <radialGradient id="ballRim" cx=".48" cy=".42" r=".61"><stop offset=".67" stop-color="#655B4E" stop-opacity="0"/>
      <stop offset=".92" stop-color="#746B60" stop-opacity=".16"/><stop offset="1" stop-color="#554F47" stop-opacity=".55"/></radialGradient>
      <radialGradient id="ballShadow"><stop stop-color="#000" stop-opacity=".65"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>''')
    c.add(f'<path d="M42 73H1238" stroke="{BORDER}"/>')
    for number, (title, accent, tools) in enumerate(TOOL_ORBITS):
        draw_tool_ring(c, number, title, accent, tools, marks)
    c.save("stack")


def render_identity(data):
    portrait, uri = profile_portrait(data["avatar"])
    render_header(data, portrait, uri)
    render_chat(uri)
    render_stack()


def chart_head(c, width, title, subtitle, source):
    inset = 27 if width == 630 else 42
    c.add(c.text(inset, 49, title, 33, 800))
    c.add(c.text(inset, 76, subtitle, 13, fill=MUTED))
    c.add(c.text(width - inset, 45, source, 11, fill=MUTED, mono=True, anchor="end"))


def shade(hex_color, factor):
    rgb = [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{min(255, round(channel * factor)):02x}" for channel in rgb)


def chart_polygon(points, fill, extra=""):
    coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return f'<polygon points="{coords}" fill="{fill}" {extra}/>'


def fitted(c, value, size, max_width, weight=800, mono=False):
    return min(size, size * max_width / max(1, c.measure(value, size, weight, mono)))


def chart_stats(d):
    c = Card(630, 340, "GitHub stats", "Commits, pull requests and issues during the past 365 days. External repos counts public repositories recently contributed to, excluding the user's own repositories.")
    chart_head(c, 630, "GitHub stats", "Commits, PRs and issues over 365 days · recent external repositories", d["github_source"])
    metrics = [("Commits", d["commits"], ORANGE), ("PRs", d["prs"], BUTTER),
               ("Issues", d["issues"], BLUSH), ("Ext. repos", d["contributed_to"], SAGE)]
    peak = max(1, *(value for _, value, _ in metrics))
    c.style("""
      @keyframes bar-rise{from{transform:scaleY(.025)}to{transform:scaleY(1)}}
      @keyframes bar-number{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}
      @keyframes coin-flip{0%,70%,100%{transform:scaleX(1)}82%{transform:scaleX(.055)}92%{transform:scaleX(1)}}
      .bar3{animation:bar-rise 1.15s cubic-bezier(.2,.8,.2,1) backwards}
      .bar-val{animation:bar-number .5s ease-out backwards}
      .coin{transform-origin:510px 184px;animation:coin-flip 6s ease-in-out infinite}
    """)
    c.add('<path d="M31 268 68 236H382L346 268Z" fill="#1b1c1d" stroke="#373737"/>')
    for x in range(47, 345, 36):
        c.add(f'<path d="M{x} 268l37 -32" stroke="#2c2c2a"/>')
    c.add('<path d="M50 252h315M403 101v200" fill="none" stroke="#303031"/>')
    for i, (label, value, color) in enumerate(metrics):
        x, floor, w, dx, dy = 52 + 81 * i, 256, 40, 11, -8
        h = 1 if not value else 12 + 106 * math.log1p(value) / math.log1p(peak)
        c.add(f'<g class="bar3" style="transform-origin:{x}px {floor}px;animation-delay:{i * .1:.1f}s">')
        c.add(chart_polygon([(x, floor), (x + w, floor), (x + w, floor - h), (x, floor - h)], shade(color, .82)))
        c.add(chart_polygon([(x + w, floor), (x + w + dx, floor + dy), (x + w + dx, floor - h + dy), (x + w, floor - h)], shade(color, .52)))
        c.add(chart_polygon([(x, floor - h), (x + dx, floor - h + dy), (x + w + dx, floor - h + dy), (x + w, floor - h)], color))
        c.add("</g>")
        c.add(c.text(x + 25, floor - h - 17, fmt(value), 16, 700, color, anchor="middle",
                     extra=f'class="bar-val" style="animation-delay:{.75 + i * .1:.2f}s"'))
        c.add(c.text(x + 24, 292, label, 11, fill=MUTED, mono=True, anchor="middle"))
    # This deliberately local ranking is independent of GitHub's achievement badges.
    score = d["commits"] + 4 * d["prs"] + 2 * d["issues"] + 3 * d["contributed_to"]
    grade = next(rank for cutoff, rank in [(1000, "S"), (500, "A+"), (250, "A"), (120, "A-"), (40, "B+"), (0, "B")] if score >= cutoff)
    c.defs('<linearGradient id="mint" x2=".83" y2="1"><stop stop-color="#fff1af"/><stop offset=".36" stop-color="#ffcf65"/><stop offset=".7" stop-color="#d89c3f"/><stop offset="1" stop-color="#ffd976"/></linearGradient>')
    c.add('<ellipse cx="510" cy="258" rx="55" ry="6" fill="#08090a"/><g class="coin">')
    c.add('<circle cx="514" cy="187" r="60" fill="#80552a"/><circle cx="510" cy="184" r="60" fill="url(#mint)" stroke="#ffdc86" stroke-width="2"/>')
    for i in range(48):
        c.add(f'<path d="M510 127v4" transform="rotate({7.5 * i} 510 184)" stroke="#92713d" stroke-width="1.4"/>')
    c.add('<circle cx="510" cy="184" r="49" fill="none" stroke="#9b793c"/><circle cx="510" cy="184" r="46" fill="none" stroke="#ffe6a0"/>')
    c.add(c.text(510, 201, grade, 55, 800, "#523b20", anchor="middle"))
    c.add('</g>')
    c.add(c.text(510, 287, "Activity rank", 17, 700, anchor="middle"))
    c.add(c.text(510, 308, "CUSTOM SCALE  B–S", 10, fill=MUTED, mono=True, anchor="middle"))
    c.save("stats")


def ellipse_xy(cx, cy, rx, ry, angle):
    return (cx + rx * math.cos(angle), cy + ry * math.sin(angle))


def xy(point):
    return f"{point[0]:.2f} {point[1]:.2f}"


def ellipse_arc(cx, cy, rx, ry, start, end):
    # Two arcs also cover a full-circle slice when a repository has only one language.
    mid = (start + end) / 2
    sweep = int(end >= start)
    return " ".join(f"A{rx} {ry} 0 0 {sweep} {xy(ellipse_xy(cx, cy, rx, ry, a))}" for a in (mid, end))


def chart_languages(d):
    c = Card(630, 340, "Most used languages", "Languages by byte count in public repositories.")
    chart_head(c, 630, "Most used languages", "Share of language bytes in public repositories", d["github_source"])
    entries = [(name, count) for name, count in d["languages"] if count > 0]
    total = sum(n for _, n in entries)
    if not total:
        c.add(c.text(315, 195, "No language bytes recorded", 23, 700, MUTED, anchor="middle"))
        c.save("languages")
        return
    rows = entries[:5] + ([("Other", sum(n for _, n in entries[5:]))] if len(entries) > 5 else [])
    palette = [ORANGE, BUTTER, SAGE, BLUSH, "#B4C1A5", "#BDA58D"]
    cx, cy, rx, ry, irx, iry, depth = 153, 195, 116, 65, 52, 29, 20
    c.add('<ellipse cx="154" cy="238" rx="113" ry="34" fill="#090a0b"/>')
    c.style("""
      @keyframes slice-in{from{opacity:0;transform:translateY(-21px)}to{opacity:1;transform:translateY(0)}}
      @keyframes top-lift{0%,38%,100%{transform:none}57%,76%{transform:translateY(-8px)}}
      .slice-in{animation:slice-in .8s ease-out backwards}.top-lift{animation:top-lift 5s ease-in-out infinite}
    """)
    slices = []
    start = -math.pi * .67
    for i, (name, n) in enumerate(rows):
        end = start + 2 * math.pi * n / total
        col = palette[i]
        sector = (f'M{xy(ellipse_xy(cx,cy,rx,ry,start))} {ellipse_arc(cx,cy,rx,ry,start,end)} '
                  f'L{xy(ellipse_xy(cx,cy,irx,iry,end))} {ellipse_arc(cx,cy,irx,iry,end,start)}Z')
        walls = []
        # Down-facing outside walls and the back wall inside the hole are visible from this angle.
        for rad_x, rad_y, half, tone in [(rx, ry, 0, .60), (irx, iry, -math.pi, .48)]:
            for turn in (-1, 0, 1):
                a = max(start, half + 2 * turn * math.pi)
                b = min(end, half + (2 * turn + 1) * math.pi)
                if b <= a:
                    continue
                wall = (f'M{xy(ellipse_xy(cx,cy,rad_x,rad_y,a))} {ellipse_arc(cx,cy,rad_x,rad_y,a,b)} '
                        f'l0 {depth} {ellipse_arc(cx,cy+depth,rad_x,rad_y,b,a)}Z')
                walls.append(f'<path d="{wall}" fill="{shade(col, tone)}"/>')
        for angle in (start, end):
            outer = ellipse_xy(cx, cy, rx, ry, angle)
            inner = ellipse_xy(cx, cy, irx, iry, angle)
            walls.insert(0, chart_polygon([outer, inner, (inner[0], inner[1] + depth), (outer[0], outer[1] + depth)], shade(col, .55)))
        lift = ' class="top-lift"' if i == 0 else ''
        shape = (f'<g class="slice-in" style="animation-delay:{i * .09}s"><title>{esc(name)} · {n / total:.1%}</title><g{lift}>'
                 + "".join(walls) + f'<path d="{sector}" fill="{col}" stroke="{BG}" stroke-width="1.5" stroke-linejoin="round"/></g></g>')
        slices.append((math.sin((start + end) / 2), shape))
        start = end
    for _, shape in sorted(slices):
        c.add(shape)
    c.add(c.text(153, 295, f"{len(entries)} language" + ("s" if len(entries) != 1 else ""), 11, fill=MUTED, mono=True, anchor="middle"))
    y0 = 197 - 16 * (len(rows) - 1)
    for i, (name, n) in enumerate(rows):
        y = y0 + 32 * i
        c.add(f'<rect x="302" y="{y-10}" width="10" height="10" rx="3" fill="{palette[i]}"/>')
        c.add(c.text(324, y, name, fitted(c, name, 16, 180, 700), 700))
        c.add(c.text(601, y, f"{n / total:.1%}", 13, fill=MUTED, mono=True, anchor="end"))
        if i < len(rows) - 1:
            c.add(f'<path d="M302 {y+11}h299" stroke="{BORDER}"/>')
    c.save("languages")


def streak_range(first, last):
    if first is None:
        return "No active days"
    if first == last:
        return first.strftime("%d %b %Y")
    if first.year == last.year:
        return f"{first:%d %b} – {last:%d %b %Y}"
    return f"{first:%d %b %Y} – {last:%d %b %Y}"


def chart_streak(d):
    days = d["days"]
    c = Card(1280, 249, "Contribution streak", "Daily activity and consecutive contribution days in the displayed year.")
    chart_head(c, 1280, "Contribution streak", "Consecutive days with at least one contribution in the past year", d["github_source"])
    current = best = 0
    current_start = current_end = best_start = best_end = run_start = None
    previous = None
    for day, n in days:
        if n:
            if not run_start or previous is None or day != previous + datetime.timedelta(days=1):
                run_start = day
            length = (day - run_start).days + 1
            if length > best:
                best, best_start, best_end = length, run_start, day
            if (days[-1][0] - day).days <= 1:
                current, current_start, current_end = length, run_start, day
        else:
            run_start = None
        previous = day
    c.add(f'<path d="M429 105v111M841 105v111" stroke="{BORDER}"/>')
    for i, (label, number, dates, accent) in enumerate([
        ("Total contributions", d["total"], streak_range(days[0][0], days[-1][0]) if days else "No dates available", SAGE),
        ("Current streak", current, streak_range(current_start, current_end), ORANGE),
        ("Longest streak", best, streak_range(best_start, best_end), BUTTER),
    ]):
        x = [134, 551, 964][i]
        c.add(c.text(x, 124, label, 17, 700, accent))
        value = fmt(number)
        size = fitted(c, value, 55, 190)
        c.add(c.text(x, 179, value, size, 800))
        if i:
            c.add(c.text(x + c.measure(value, size, 800) + 9, 176, "day" if number == 1 else "days", 17, fill=MUTED))
        c.add(c.text(x, 207, dates, 12, fill=MUTED, mono=True))
    c.add('<g transform="translate(46 130)"><rect width="62" height="62" rx="18" fill="#1c2621"/>')
    for j in range(9):
        x, y = 14 + 12 * (j % 3), 14 + 12 * (j // 3)
        c.add(f'<rect x="{x}" y="{y}" width="9" height="9" rx="2" fill="{HEAT[[2,3,1,3,2,4,1,3,2][j]]}"/>')
    c.add('</g>')
    c.style("@keyframes flicker{0%,100%{transform:scale(1,.96)}48%{transform:scale(.92,1.1)}74%{transform:scale(1.06,.99)}}.flame{animation:flicker 1.8s ease-in-out infinite;transform-origin:496px 179px}")
    c.add('<circle cx="496" cy="160" r="35" fill="#241d18" stroke="#49382a" stroke-width="4"/>')
    target = max(7, 7 * math.ceil(current / 7))
    c.add(f'<circle cx="496" cy="160" r="35" fill="none" stroke="{ORANGE}" stroke-width="4" stroke-linecap="round" pathLength="100" stroke-dasharray="{100 * current / target:.2f} 101" transform="rotate(-90 496 160)"><title>{current} of {target} days</title></circle>')
    c.add('<g class="flame"><path d="M498 135c4 12-3 12 4 22 2-3 3-6 3-9 7 7 11 17 5 25-7 11-24 10-29-2-3-8 2-15 7-20-1 7 1 10 3 11 6-9 1-15 7-27Z" fill="#ff8a3d"/><path d="M496 158c3 7 10 10 6 16-3 5-10 5-13 1-4-7 3-12 7-17Z" fill="#ffd45c"/></g>')
    c.add('<g transform="translate(874 130)"><rect width="62" height="62" rx="18" fill="#28241a"/><path d="M18 48V14m2 2q7-4 15 0t12-1l-5 8 5 7q-7 4-14 0t-13 0" fill="none" stroke="#ffd45c" stroke-width="3" stroke-linejoin="round"/><path d="M15 49h11" stroke="#ffd45c" stroke-width="3"/></g>')
    c.save("streak")


def chart_tetris(d):
    c = Card(1280, 458, "Contribution Tetris", "A gantry crane places each day into the contribution calendar. A callout marks the busiest day.")
    days = d["days"]
    date_counts = dict(days)
    end = days[-1][0] if days else datetime.date.today()
    sunday = end - datetime.timedelta(days=((end.weekday() + 1) % 7) + 52 * 7)
    first = max(sunday, days[0][0]) if days else end
    count = sum(n for day, n in days if first <= day <= end)
    heading = f"{fmt(count)} contribution{'s' if count != 1 else ''} in the last year"
    chart_head(c, 1280, heading, "Contribution Tetris", d["github_source"])
    pitch, x0, y0, side = 21.5, 102, 195, 17
    last_x = x0 + 52 * pitch
    c.defs('<linearGradient id="sweep"><stop stop-color="#fff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".38"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>')
    mask = []
    c.add(f'<path d="M{x0-19} 106H{last_x+29}" stroke="#383832" stroke-width="7"/><path d="M{x0-19} 103H{last_x+29}" stroke="#77694b" stroke-width="1.5"/>')
    for col in range(0, 53, 4):
        x = x0 + pitch * col
        c.add(f'<path d="M{x} 110l-4 5h8Z" fill="#4e493c"/>')
    for row, label in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        c.add(c.text(81, y0 + row * pitch + 12, label, 12, fill=MUTED, mono=True, anchor="end"))
    c.style("""
      @keyframes clear-block{0%,84%,100%{transform:scale(1)}88%{transform:scale(1.15)}94%,99%{transform:scale(.05)}}
      @keyframes trolley{0%,5%{transform:translateX(0)}60%,83%{transform:translateX(1118px);animation-timing-function:ease-in-out}98%,100%{transform:translateX(0)}}
      @keyframes grid-sweep{0%,64%{transform:translateX(-150px)}80%,100%{transform:translateX(1300px)}}
      @keyframes peak-tip{0%,61%,97%,100%{opacity:0}65%,86%{opacity:1}}
      @keyframes pulse-day{0%,100%{stroke-opacity:.5}50%{stroke-opacity:1}}
      .cell{transform-box:fill-box;transform-origin:center;animation:clear-block 16s -5s infinite}
      .trolley{animation:trolley 16s -5s linear infinite}
      .sweeper{animation:grid-sweep 16s -5s linear infinite}
      .peakTip{animation:peak-tip 16s -5s ease infinite}
      .falling{animation:var(--drop) 16s var(--phase) linear infinite}
      .today{animation:pulse-day 2s ease-in-out infinite}
    """)
    peak = max([(n, day) for day, n in days if day >= sunday], default=(0, end))[0]
    busiest = next((day for day, n in days if day >= sunday and n == peak), end)
    labels = []
    last_month = None
    col_keyframes = []
    # Each column begins its fall when the trolley reaches its x coordinate.
    load_frames, cable_frames = [], []
    for col in range(53):
        x = x0 + pitch * col
        week = sunday + datetime.timedelta(weeks=col)
        start = 5 + 55 * col / 52
        land = start + 2.5
        col_keyframes.append(
            f'@keyframes drop{col}{{0%,{start:.3f}%{{transform:translateY(var(--travel));opacity:0;animation-timing-function:ease-in}}'
            f'{start+.15:.3f}%{{opacity:1}}{land-.8:.3f}%{{transform:translateY(3.5px);opacity:1;animation-timing-function:ease-out}}'
            f'{land-.34:.3f}%{{transform:translateY(-1.6px)}}'
            f'{land:.3f}%,90%{{transform:none;opacity:1}}96%,100%{{transform:none;opacity:0}}}}'
        )
        load_frames.append(f'{start:.3f}%{{transform:translateY(0);opacity:1}}{start+.44:.3f}%{{transform:translateY(11px);opacity:.8}}{start+.65:.3f}%{{transform:translateY(20px);opacity:0}}{start+.84:.3f}%{{transform:translateY(0);opacity:0}}')
        cable_frames.append(f'{start:.3f}%,{start+.87:.3f}%{{transform:scaleY(1)}}{start+.35:.3f}%{{transform:scaleY(1.16)}}')
        valid_week = [week + datetime.timedelta(days=r) for r in range(7) if first <= week + datetime.timedelta(days=r) <= end]
        if valid_week and valid_week[-1].month != last_month:
            if not labels or col - labels[-1][0] > 2:
                labels.append((col, valid_week[-1].strftime("%b")))
            last_month = valid_week[-1].month
        for row in range(7):
            day = week + datetime.timedelta(days=row)
            y = y0 + pitch * row
            n = date_counts.get(day)
            if n is None:
                c.add(f'<rect x="{x}" y="{y}" width="{side}" height="{side}" rx="3" fill="#151618" stroke="#222427" stroke-dasharray="2 3"/>')
                continue
            # Empty sockets keep the calendar legible while the crane lays each row.
            c.add(f'<rect x="{x}" y="{y}" width="{side}" height="{side}" rx="3" fill="#141619" stroke="#222529" stroke-width=".7"/>')
            phase = -5 + (6-row) * .022
            c.add(f'<g class="falling" style="--drop:drop{col};--travel:{155-y:.1f}px;--phase:{phase:.3f}s">')
            level = min(5, 1 + int(4 * n / max(1, peak))) if n else 0
            tip = f"{day:%d %b %Y} · {n} contribution" + ("s" if n != 1 else "")
            c.add(f'<rect class="cell" x="{x}" y="{y}" width="{side}" height="{side}" rx="3" fill="{HEAT[level]}"><title>{esc(tip)}</title></rect>')
            mask.append(f'<rect x="{x}" y="{y}" width="{side}" height="{side}" rx="3" fill="white"/>')
            if day == end:
                c.add(f'<rect class="today" x="{x-1.5}" y="{y-1.5}" width="{side+3}" height="{side+3}" rx="4" fill="none" stroke="{INK}" stroke-width="1.4"/>')
            if day == busiest and peak:
                c.add(f'<path d="M{x+5} {y+8}l3 -3 3 3 -3 3Z" fill="#32291e"><title>Busiest day · {esc(tip)}</title></path>')
            c.add("</g>")
    c.style("".join(col_keyframes))
    c.style('@keyframes load-drop{0%,4%,63%,100%{transform:translateY(0);opacity:1}' + ''.join(load_frames) + '}'
            + '@keyframes cable-bob{0%,100%{transform:scaleY(1)}' + ''.join(cable_frames) + '}'
            + '.load{animation:load-drop 16s -5s linear infinite}.cable{transform-origin:0 114px;animation:cable-bob 16s -5s linear infinite}')
    for col, month in labels:
        c.add(c.text(x0 + pitch * col, 181, month, 12, fill=MUTED, mono=True))
    crane = ('<path d="M-21 109h42l-4 8h-34Z" fill="#9e7334"/><rect x="-23" y="97" width="46" height="13" rx="4" fill="#ffd45c"/>'
             '<path d="m-12 99-5 7m14-7-5 7m14-7-5 7" stroke="#86602d" stroke-width="2.5"/>'
             '<path d="M12 99h6" stroke="#fff1ba" stroke-width="2" stroke-linecap="round"/>'
             '<circle cx="-14" cy="114" r="4" fill="#dcb878"/><circle cx="14" cy="114" r="4" fill="#dcb878"/>'
             '<g class="cable"><path d="M-1.6 117v13m3.2-13v13" fill="none" stroke="#c6ac7a" stroke-width="1.7"/>'
             '<circle cx="0" cy="132" r="3.3" fill="#e4c281"/><path d="m-2 133-6 6 2 6m8-12 6 6-2 6" fill="none" stroke="#e5d5b5" stroke-width="2.4" stroke-linejoin="round"/></g>'
             '<g class="load"><rect x="-5.5" y="140" width="11" height="11" rx="2" fill="#ff8a3d"/><path d="M-3 142.5h5" stroke="#ffc397"/></g>')
    c.add(f'<g transform="translate({x0+8} 0)"><g class="trolley">{crane}</g></g>')
    c.defs('<mask id="cell-mask">' + "".join(mask) + '</mask>')
    c.add('<g class="motion" mask="url(#cell-mask)"><rect class="sweeper" x="0" y="190" width="105" height="153" fill="url(#sweep)"/></g>')
    if peak:
        offset = (busiest - sunday).days
        px, py = x0 + (offset // 7) * pitch + side/2, y0 + (offset % 7) * pitch + side/2
        tip = f"Busiest day · {busiest:%d %b} · {fmt(peak)} contribution{'s' if peak != 1 else ''}"
        w = c.measure(tip, 13, mono=True) + 30
        left = max(x0, min(px - w/2, last_x+side-w))
        c.add(f'<g class="peakTip"><path d="M{px:.2f} {py+8:.2f}V360" fill="none" stroke="{BUTTER}" stroke-opacity=".7" stroke-dasharray="2 4"/><rect x="{left:.2f}" y="360" width="{w:.2f}" height="29" rx="8" fill="{INK}"/>')
        c.add(c.text(left + 15, 379, tip, 13, fill=BG, mono=True) + '</g>')
    else:
        c.add(c.text(x0, 380, "No contributions in this period", 13, fill=MUTED, mono=True))
    c.add(f'<path d="M42 407h1196" stroke="{BORDER}"/>')
    c.add(c.text(42, 436, streak_range(first, end), 13, fill=MUTED, mono=True))
    c.add(c.text(1039, 436, "Less", 12, fill=MUTED, mono=True, anchor="end"))
    for j, col in enumerate(HEAT):
        c.add(f'<rect x="{1051+21*j}" y="422" width="17" height="17" rx="3" fill="{col}"/>')
    c.add(c.text(1185, 436, "More", 12, fill=MUTED, mono=True))
    c.save("tetris")


def chart_activity(d):
    c = Card(1280, 350, "Contribution activity", "Daily contribution counts during the last 60 days.")
    days = d["days"][-60:]
    chart_head(c, 1280, "Contribution activity", "Daily contributions across the last 60 days", d["github_source"])
    if not days:
        c.add(c.text(640, 210, "No daily activity recorded", 24, 700, MUTED, anchor="middle"))
        c.save("activity")
        return
    x0, x1, floor, height = 83, 1209, 281, 127
    dx, dy = 13, -11
    high = max(n for _, n in days)
    axis_max = max(1, high)
    c.defs('<linearGradient id="face" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#d87a38"/><stop offset=".56" stop-color="#8f532e"/><stop offset="1" stop-color="#412d22"/></linearGradient>')
    c.style("""
      @keyframes ribbon-rise{from{transform:scaleY(.01)}to{transform:scaleY(1)}}
      @keyframes tag-in{from{opacity:0}to{opacity:1}}
      .ribbon{transform-origin:0 281px;animation:ribbon-rise 1.3s cubic-bezier(.16,.74,.22,1) both}
      .peak-tag{animation:tag-in .5s 1.1s ease-out backwards}
    """)
    for i in range(11):
        x = x0 + (x1 - x0) * i / 10
        c.add(f'<path d="M{x:.1f} {floor+6}l32 -26" stroke="#32302b"/>')
    for offset in (0, 8, 16, 24):
        c.add(f'<path d="M{x0+offset} {floor+6-offset*.8}h{x1-x0}" stroke="#34312c"/>')
    for v in sorted(set([0, high // 2, high])):
        y = floor - height * v / axis_max
        c.add(c.text(62, y + 4, fmt(v), 11, fill=MUTED, mono=True, anchor="end"))
        if v:
            c.add(f'<path d="M{x0} {y}h{x1-x0+dx}" stroke="#2b2c2c" stroke-dasharray="3 7"/>')
    points = [(x0 + (x1 - x0) * i / max(1, len(days) - 1), floor - height * n / axis_max) for i, (_, n) in enumerate(days)]
    coords = " L".join(xy(p) for p in points)
    c.add('<g class="ribbon">')
    c.add(f'<path d="M{x0} {floor} L{coords} L{points[-1][0]} {floor}Z" fill="url(#face)"/>')
    for i, (a, b) in enumerate(zip(points, points[1:])):
        magnitude = (days[i][1] + days[i+1][1]) / (2 * axis_max)
        roof = f"#{255:02x}{round(212 - 74*magnitude):02x}{round(92 - 31*magnitude):02x}"
        c.add(chart_polygon([a, b, (b[0]+dx, b[1]+dy), (a[0]+dx, a[1]+dy)], roof, f'stroke="{roof}" stroke-width=".6"'))
    a = points[-1]
    c.add(chart_polygon([a, (a[0]+dx, a[1]+dy), (a[0]+dx, floor+dy), (a[0], floor)], "#76502e"))
    c.add(f'<path d="M{coords}" fill="none" stroke="#ffce79" stroke-width="1.1" stroke-linejoin="round"/>')
    ridge = "M" + " L".join(xy((x + dx * .48, y + dy * .48)) for x, y in points)
    c.add(f'<g class="motion"><circle r="5" stroke="#422d22" stroke-width="2" fill="#fff2ca"><animateMotion dur="11s" repeatCount="indefinite" path="{ridge}"/></circle></g></g>')
    peak_i = next(i for i, (_, n) in enumerate(days) if n == high)
    px, py = points[peak_i]
    tag = f"{fmt(high)} on {days[peak_i][0]:%d %b}"
    tw = c.measure(tag, 12, 500, True) + 24
    tx = min(x1 - tw, max(x0, px - tw / 2))
    ty = min(floor - 52, py - 48)
    c.add(f'<g class="peak-tag"><path d="M{px} {py-2}L{min(tx+tw-8,max(tx+8,px))} {ty+23}" stroke="#a58b5c"/><circle cx="{px}" cy="{py}" r="3" fill="{BUTTER}"/><rect x="{tx}" y="{ty}" width="{tw}" height="24" rx="6" fill="#302a20" stroke="#68573d"/>')
    c.add(c.text(tx + tw / 2, ty + 16, tag, 12, fill=BUTTER, mono=True, anchor="middle"))
    c.add('</g>')
    for i in sorted(set(round((len(days) - 1) * j / 4) for j in range(5))):
        c.add(c.text(points[i][0], 319, days[i][0].strftime("%d %b"), 12, fill=MUTED, mono=True, anchor="middle"))
    c.save("activity")


def chart_trophies(d):
    c = Card(1280, 371, "Trophy cabinet", "Seven custom milestones with bronze, silver and gold tiers.")
    chart_head(c, 1280, "Trophy cabinet", "III bronze   /   II silver   /   I gold     ·     Commits, PRs and issues cover the past 365 days", d["github_source"])
    metals = {
        "bronze": ("#674432", "#bf8056", "#f0b384", "#946045", "#daa783"),
        "silver": ("#555b5c", "#acb1aa", "#f4eee0", "#7b817f", "#d9dad1"),
        "gold": ("#73572a", "#dba34b", "#ffe8a1", "#ad7d36", "#ffda7a"),
    }
    for metal, stops in metals.items():
        fill_stops = "".join(f'<stop offset="{i / 4}" stop-color="{col}"/>' for i, col in enumerate(stops))
        for moving in (False, True):
            key = metal + ("-spin" if moving else "")
            spin = '<animateTransform attributeName="gradientTransform" type="translate" values="-.26 0;.24 0;-.26 0" dur="5s" repeatCount="indefinite"/>' if moving else ""
            motion_class = ' class="motion"' if moving else ""
            c.defs(f'<linearGradient id="{key}"{motion_class} spreadMethod="reflect">{fill_stops}{spin}</linearGradient>')
    c.defs('<linearGradient id="light" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#ffdfa5" stop-opacity=".12"/><stop offset="1" stop-color="#ffdfa5" stop-opacity="0"/></linearGradient>')
    c.style('@keyframes cup-float{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}.cup-float{animation:cup-float 4s ease-in-out infinite}')
    specs = [("Commits", "commits", 100, 500), ("Stars", "stars", 10, 50), ("Pull requests", "prs", 15, 75),
             ("Repositories", "repos", 15, 50), ("Followers", "followers", 15, 75), ("Issues", "issues", 10, 50),
             ("Account age", "years", 2, 5)]
    for i, (label, key, silver, gold) in enumerate(specs):
        n = d[key]
        metal, engraving, target = ("gold", "I", gold) if n >= gold else (("silver", "II", gold) if n >= silver else ("bronze", "III", silver))
        dark, mid, light, _, accent = metals[metal]
        x = 125 + i * (1030 / 6)
        c.add(f'<g transform="translate({x:.2f} 0)"><title>{esc(label)} · {n} · {metal}</title>')
        c.add('<path d="M-21 107h42l43 108H-64Z" fill="url(#light)"/><path d="M-16 106h32" stroke="#a69a7d" stroke-opacity=".55" stroke-linecap="round"/>')
        c.add('<ellipse cx="0" cy="239" rx="51" ry="6" fill="#0a0b0c"/>')
        c.add('<path d="m-50 221 15-7h69l16 7-14 7h-71Z" fill="#3b3933" stroke="#514b3e"/><path d="m-50 221 15 7h71l14-7v9l-14 8h-71l-15-8Z" fill="#262625" stroke="#464238"/>')
        c.add(f'<g class="cup-float" style="animation-delay:{-i * .39:.2f}s">')
        handles = "M-25 137h-13c-3 16 2 29 20 30m43-30h13c3 16-2 29-20 30"
        c.add(f'<path d="{handles}" fill="none" stroke="{dark}" stroke-width="7" stroke-linecap="round"/><path d="{handles}" fill="none" stroke="{mid}" stroke-width="3" stroke-linecap="round"/>')
        shape = 'M-29 131Q0 135 29 131C28 154 22 171 7 178L5 188Q4 195 17 197L20 202H-20L-17 197Q-4 195-5 188L-7 178Q-25 170-29 131Z'
        c.add(f'<path class="still" d="{shape}" fill="url(#{metal})" stroke="{mid}"/><path class="motion" d="{shape}" fill="url(#{metal}-spin)" stroke="{mid}"/>')
        c.add(f'<ellipse cy="131" rx="29" ry="4" fill="{light}"/><ellipse cy="130.4" rx="25" ry="1.8" fill="{dark}" opacity=".65"/><path d="M-23 143q2 13 8 19" fill="none" stroke="{light}" opacity=".65" stroke-width="2" stroke-linecap="round"/>')
        c.add(c.text(0, 162, engraving, 18, 800, dark, anchor="middle"))
        c.add(f'<path d="M-21 202h42v4q-21 3-42 0Z" fill="{dark}"/><path d="M-20 202h40" stroke="{light}"/></g>')
        c.add(c.text(0, 266, label, 17, 700, anchor="middle"))
        value = fmt(n) if key != "years" else f"{fmt(n)} yr"
        c.add(c.text(0, 294, value, fitted(c, value, 24, 145), 800, accent, anchor="middle"))
        c.add(f'<rect x="-58" y="308" width="116" height="5" rx="2.5" fill="#2d2d2c"/>')
        if n:
            c.add(f'<rect x="-58" y="308" width="{116 * min(1,n/target):.2f}" height="5" rx="2.5" fill="{accent}"/>')
        progress = "Gold earned" if metal == "gold" else f'{"Gold" if metal == "silver" else "Silver"} at {target}'
        c.add(c.text(0, 336, progress, 11, fill=MUTED, mono=True, anchor="middle"))
        c.add('</g>')
    c.save("trophies")


def badge_glyph(name):
    # The shapes use a common 52×52 drawing area, centered at the origin.
    key = "".join(ch for ch in name.lower() if ch.isalnum())
    if "shark" in key:
        return '<path d="M-23 5q8-8 16-8l3-13 11 10q6 0 14 7L11 4l7 4q-8 5-16 4l-8 6 1-9q-7 0-12-3l-7 4 2-7-2-6Z"/><circle cx="8" cy="-2" r="1.7" fill="currentColor" stroke="none"/><path d="m3 2-2 3m-2-4-2 3"/>'
    if "quickdraw" in key:
        return '<path d="M8-21-9 2h11L-6 21 16-6H5Z"/><path d="M-20-9h10m-15 8h11m-4 8h4"/>'
    if "extraordinaire" in key or "pair" in key:
        return '<path d="m-14-15-9 7 9 7m28 2 9 7-9 7M-7 13l14-26"/><circle cx="-12" cy="14" r="4"/><circle cx="12" cy="-14" r="4"/>'
    if "yolo" in key:
        return '<path d="m-17 10 9-15q9-11 26-12-1 17-12 26l-16 7 3-8Zm-1 4-5 7 8-3m7-25-6 1-7 9 10-1M6 10l-1 6-8 6 1-10"/><circle cx="7" cy="-6" r="3.2"/>'
    if "starstruck" in key or "star" in key:
        return '<path d="m0-21 5.7 13 14 1.4-10.7 9.2 3 13.7L0 9l-12 7.3 3-13.7-10.7-9.2 14-1.4Z"/><path d="m18-19-2 4m-37 19 4-1m19 18 2 3"/>'
    if "galaxy" in key or "brain" in key:
        return '<path d="M-2-12q-4-9-12-4-6 3-4 9-7 4-4 11 1 5 7 6 1 8 9 6l4-4ZM3-12q4-9 12-4 6 3 4 9 7 4 4 11-1 5-7 6-1 8-9 6l-4-4Z"/><path d="M-2-5q-8 4-10-4m-7 14q7 1 8-5M3-2q9 0 9-7m1 11 5 5"/>'
    if "arctic" in key or "vault" in key:
        return '<path d="M0-22v44m-19-33 38 22m-38 0 38-22M-6-17l6 5 6-5M-6 17l6-5 6 5M-18-3l6-3-1-6m26 24-1-6 6-3m-36 6 6 3-1 6m26-24-1 6 6 3"/>'
    if "sponsor" in key or "heart" in key:
        return '<path d="M0 19-18 1q-10-13 2-20 9-5 16 5Q7-24 16-19 28-12 18 1Z"/><path d="m-9 0 6 6 13-14"/>'
    if "mars" in key or "helicopter" in key:
        return '<path d="M-21-13h42M0-12v10m-7 0h14l6 10H-13Zm-5 14-4 6m28-6 4 6m-35 0h10m15 0h10"/><circle cx="0" cy="2" r="1"/>'
    if "open" in key:
        return '<path d="M-5 17a18 18 0 1 1 10 0L2 5a6 6 0 1 0-4 0Z"/>'
    return '<path d="m0-20 5 12 12 6L5 4 0 17-5 4-17-2l12-6Z"/><path d="m16 8 2 5 5 2-5 2-2 5-2-5-5-2 5-2Z"/>'


def chart_achievements(d):
    slots = d["achievements"]
    cols = min(6, max(1, len(slots)))
    rows = max(1, math.ceil(len(slots) / cols))
    c = Card(1280, 110 + 157 * rows, "GitHub achievements", "Badges and earned tiers displayed on the public GitHub profile.")
    chart_head(c, 1280, "GitHub achievements", "Badges earned on GitHub", d["achievement_source"])
    if not slots:
        c.add(c.text(640, 164, "No public achievements to display", 23, 700, MUTED, anchor="middle"))
        c.save("achievements")
        return
    c.style("""
      @keyframes badge-arrive{from{opacity:0;transform:rotate(-28deg) scale(.66)}to{opacity:1;transform:none}}
      @keyframes badge-flip{0%,75%,89%,100%{transform:scaleX(1)}82%{transform:scaleX(.06)}}
      .badge-in{animation:badge-arrive .85s cubic-bezier(.2,.75,.2,1) backwards}
      .badge-flip{animation:badge-flip 13s ease-in-out infinite}
    """)
    for row in range(rows):
        group = slots[row*cols:(row+1)*cols]
        spacing = min(230, 1190 / len(group))
        x0 = 640 - (len(group) - 1) * spacing / 2
        cy = 161 + row * 157
        if len(group) > 1:
            c.add(f'<path d="M{x0} {cy}h{(len(group)-1)*spacing}" stroke="#37352f" stroke-dasharray="2 8"/>')
        for j, (name, tier) in enumerate(group):
            i = row * cols + j
            x, col = x0 + j * spacing, [ORANGE, SAGE, BUTTER, BLUSH][i % 4]
            c.add(f'<g transform="translate({x:.2f} {cy})"><g class="badge-in" style="animation-delay:{i*.09:.2f}s"><g class="badge-flip" style="animation-delay:{-i*1.35:.2f}s">')
            outer = [(0, -49), (43, -25), (43, 25), (0, 49), (-43, 25), (-43, -25)]
            inner = [(x1*.83, y1*.83) for x1, y1 in outer]
            c.add(chart_polygon(outer, shade(col, .20), f'stroke="{shade(col,.72)}" stroke-width="2" stroke-linejoin="round"'))
            c.add(chart_polygon(inner, shade(col, .14), f'stroke="{shade(col,.46)}" stroke-width="1"'))
            c.add(f'<path d="m-42-24 42-24 41 24" stroke="{col}" stroke-width="2" fill="none" stroke-linejoin="round"/>')
            c.add(f'<g color="{col}" fill="none" stroke="{col}" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.4">{badge_glyph(name)}</g>')
            c.add('</g></g>')
            if tier > 1:
                chip = f"×{tier}"
                w = c.measure(chip, 12, 700, True) + 14
                c.add(f'<rect x="20" y="20" width="{w}" height="21" rx="10" fill="{col}" stroke="{BG}"/>')
                c.add(c.text(20 + w/2, 35, chip, 12, 700, BG, mono=True, anchor="middle"))
            # Two lines keep long official names readable in multi-badge rows.
            if c.measure(name, 17, 700) <= spacing - 13:
                lines = [name]
            else:
                words = name.split()
                split = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:])))) if len(words) > 1 else 1
                lines = [" ".join(words[:split]), " ".join(words[split:])]
            for k, line in enumerate(filter(None, lines)):
                c.add(c.text(0, 76 + 19*k, line, fitted(c, line, 17, spacing - 12, 700), 700, anchor="middle"))
            c.add('</g>')
    c.save("achievements")


def render_analytics(data):
    chart_stats(data)
    chart_languages(data)
    chart_streak(data)
    chart_tetris(data)
    chart_activity(data)
    chart_trophies(data)
    chart_achievements(data)



# Experience, repositories and destinations are shared by the artwork and README.
ROLE = "IT Risk & Service Continuity Management Intern"
COMPANY = "Telekomunikasi Indonesia Tbk."
PERIOD = "10 Aug 2026 – 14 Dec 2026"
WORK = [
    ("Risk assessment", "Reviewed risk assessment workpapers for IT general controls (ITGC) and end-user computing (EUC) using COBIT 2019 and COSO. Recommended clearer links between IT controls and financial statement assertions."),
    ("Application inventory", "Reconciled the application inventory with the IT catalog in Excel, identifying missing entries and inconsistent application names ahead of the 2027 IT risk assessment."),
    ("Cloud controls", "Mapped Microsoft Azure’s Complementary User Entity Controls (CUECs) to internal IT controls to clarify Telkom’s responsibilities for cloud services."),
    ("Business continuity", "Drafted scenarios and scripts for four business continuity exercises covering an earthquake, a cyberattack, an infrastructure outage, and an application failure."),
]
PROJECTS = [
    ("heart", "Heart Disease Prediction", "heart-disease-prediction", ORANGE,
     ["Compares three classifiers for heart disease risk and", "uses an LLM to explain model predictions."],
     "Python", [("scikitlearn", "scikit-learn"), ("pandas", "pandas"), ("jupyter", "Jupyter")]),
    ("housing", "Tangsel House Pricing", "Pengembangan-Model-Machine-Learning-Berbasis-Regresi-Untuk-Valuasi-Harga-Hunian-di-Tangerang-Selatan", BLUSH,
     ["Estimates residential prices in Tangerang Selatan", "from property listings with a random forest regressor."],
     "Python", [("scikitlearn", "scikit-learn"), ("pandas", "pandas")]),
    ("ngabers", "Ngabers Al-Qur’an", "ngabers-al-quran", SAGE,
     ["Distributes Qur’an verses for group recitation and", "brings a mushaf reader, hadith, and dhikr into one app."],
     "JavaScript", [("html5", "HTML"), ("css3", "CSS")]),
    ("onboarding", "AI-Powered Onboarding Buddy", "AI-Powered-Onboarding-Buddy-System", BUTTER,
     ["Retrieves company documents to answer onboarding", "questions. Built for IBM SkillsBuild × Hacktiv8."],
     "Python", [("ibm", "Granite"), ("langchain", "LangChain")]),
]
LINKS = [
    ("gmail", "Email", "mailto:hasanshofiyyur@gmail.com"),
    ("linkedin", "LinkedIn", "https://www.linkedin.com/in/hasan-shofiyyur-rahman-b03340320/"),
    ("github", "GitHub", "https://github.com/yurnszzz"),
    ("vercel", "Portfolio", "https://portofolio-hasan-shofiyyur-rahman.vercel.app/"),
    ("googlescholar", "Scholar", "https://scholar.google.com/citations?user=eWdyj7kAAAAJ&hl=id"),
    ("kaggle", "Kaggle", "https://www.kaggle.com/hasansr"),
    ("instagram", "Instagram", "https://www.instagram.com/yurnsz/"),
]
FOOTER = "Thanks for stopping by — let's build something that scales."


def wrap(c, text, width, size, weight=500, mono=False, slug=False):
    lines, line = [], ""
    words = re.findall(r"[^-]+-?", text) if slug else text.split()
    for word in words:
        candidate = line + ("" if slug or not line else " ") + word
        if line and c.measure(candidate, size, weight, mono) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    return lines + [line]


def render_experience():
    c = Card(1280, 520, f"{COMPANY} · {ROLE}", PERIOD + ". " + " ".join(body for _, body in WORK))
    c.add('<path d="M432 42V478" fill="none" stroke="#36383A"/>')
    c.add(c.text(42, 59, "WORK EXPERIENCE", 14, fill=ORANGE, mono=True))
    c.add(c.text(42, 142, "Telekomunikasi", 49, 800))
    c.add(c.text(42, 198, "Indonesia Tbk.", 49, 800))
    c.add(c.text(44, 262, "IT Risk & Service Continuity", 24, 700))
    c.add(c.text(44, 293, "Management Intern", 24, 700))
    c.add(c.text(44, 354, PERIOD, 17, fill=BUTTER, mono=True))
    c.add('<g fill="none" stroke="#53544C" stroke-width="1.4">'
          '<path d="M48 438h80l14 -23 16 44 18 -37 11 16h193"/><circle cx="48" cy="438" r="3"/>'
          '</g><circle class="pulse" cx="380" cy="438" r="3" fill="#8FD694"/>')
    c.style("@keyframes signal{50%{opacity:.30}}.pulse{animation:signal 4s ease-in-out infinite}")
    symbols = [
        '<path d="M4 2h10l4 4v14H4zM13 2v5h5M7 11h8m-8 4h6"/>',
        '<rect x="2" y="3" width="18" height="16" rx="2"/><path d="M2 8h18M8 8v11m-6-6h18"/>',
        '<path d="M6 17a4 4 0 0 1-.8-7.9A6.4 6.4 0 0 1 17.5 8a4.6 4.6 0 0 1-.5 9H6Z"/>',
        '<path d="M3 9a8 8 0 0 1 14-4l2 2m0-5v5h-5M19 13a8 8 0 0 1-14 4l-2-2m0 5v-5h5"/>',
    ]
    for i, (title, body) in enumerate(WORK):
        y = 58 + 120*i
        color = (ORANGE, BUTTER, SAGE, BLUSH)[i]
        c.add(f'<g transform="translate(464 {y-19})" stroke="{color}" stroke-linejoin="round" '
              f'stroke-linecap="round" stroke-width="1.5" fill="none">{symbols[i]}</g>')
        c.add(c.text(503, y, title, 24, 700, color))
        for j, line in enumerate(wrap(c, body, 720, 18)):
            c.add(c.text(503, y+29+22*j, line, 18))
        if i < 3:
            c.add(f'<path d="M464 {y+89}H1238" stroke="{BORDER}"/>')
    c.save("experience")


def render_projects():
    dark = "#211E1A"
    for key, name, repo, color, description, language, tech in PROJECTS:
        c = Card(630, 304, name, f"{repo}. " + " ".join(description))
        c.add(f'<rect x="1" y="1" width="628" height="302" rx="18" fill="{color}" stroke="{BORDER}" stroke-width="2"/>')
        c.add('<g transform="translate(28 26)" fill="none" stroke="#211E1A" stroke-width="1.7" '
              'stroke-linejoin="round"><path d="M2 2h14v17H4a2 2 0 0 1-2-2Zm0 14q0-2 3-2h11M6 3v6l2-1 2 1V3"/></g>')
        c.add(c.text(57, 42, "yurnszzz", 16, fill=dark, mono=True))
        c.add('<rect x="525" y="19" width="76" height="32" rx="16" fill="none" stroke="#211E1A" stroke-opacity=".55"/>')
        c.add(c.text(563, 41, "Public", 15, fill=dark, mono=True, anchor="middle"))
        size = min(38, 572 / c.measure(name, 1, 800))
        c.add(c.text(27, 100, name, size, 800, dark))
        for j, line in enumerate(wrap(c, repo, 572, 14, mono=True, slug=True)):
            c.add(c.text(29, 131+18*j, line, 14, fill=dark, mono=True))
        for j, line in enumerate(description):
            c.add(c.text(29, 193+23*j, line, 21, 500, dark))
        c.add('<path d="M29 235H601" stroke="#211E1A" stroke-opacity=".25"/>')
        x = 29
        for slug, label in [({"Python":"python","JavaScript":"javascript"}[language], language), *tech]:
            w = c.measure(label, 14, mono=True) + 41
            primary = x == 29
            tint = color if primary else dark
            c.add(f'<rect x="{x:.1f}" y="251" width="{w:.1f}" height="31" rx="15.5" fill="{dark if primary else "none"}" '
                  f'stroke="{dark}" stroke-opacity=".38"/>')
            c.add(c.icon(slug, x+10, 258, 16, tint))
            c.add(c.text(round(x+32, 1), 272, label, 14, fill=tint, mono=True))
            x += w + 8
        c.add('<g class="repo-arrow" transform="translate(579 259)" stroke="#211E1A" fill="none" stroke-width="2">'
              '<path d="M1 17 17 1M2 1h15v15"/></g>')
        c.style("@keyframes arrow{50%{transform:translate(582px,256px)}}"
                ".repo-arrow{animation:arrow 5.5s ease-in-out infinite}")
        c.save("project-" + key)


def render_links():
    for i, (slug, label, url) in enumerate(LINKS):
        c = Card(180, 76, label, url)
        col = [ORANGE, BUTTER, SAGE, BLUSH][i%4]
        w = c.measure(label, 21, 700)
        x = (180 - (24 + 10 + w)) / 2
        c.add(c.icon(slug, x, 22, 24, col))
        c.add(c.text(x+34, 42, label, 21, 700))
        c.defs(f'<linearGradient id="glow"><stop stop-color="{BG}"/><stop offset=".5" stop-color="{col}"/>'
               f'<stop offset="1" stop-color="{BG}"/></linearGradient>')
        c.add('<path class="glow" d="M18 60H162" stroke="url(#glow)" stroke-width="2.5"/>')
        c.style('@keyframes glow{50%{opacity:.48;stroke-width:1}}.glow{animation:glow 3.5s ease-in-out infinite}')
        c.save("link-" + slug)
    c = Card(1280, 118, FOOTER)
    size = 25
    w = c.measure(FOOTER, size, mono=True)
    x = (1280-w-16)/2
    c.defs(f'<clipPath id="typed"><rect class="reveal" x="{x}" y="32" width="{w+2}" height="52"/></clipPath>')
    c.add('<g clip-path="url(#typed)">' + c.text(x, 68, FOOTER, size, mono=True) + '</g>')
    c.add(f'<rect class="caret" x="{x+w+5}" y="46" width="11" height="27" fill="{ORANGE}"/>')
    c.style(f'@keyframes reveal{{0%{{width:0}}70%,100%{{width:{w+2}px}}}}'
            f'@keyframes travel{{0%{{transform:translateX(-{w}px)}}70%,100%{{transform:none}}}}'
            f'.reveal{{animation:reveal 12s steps({len(FOOTER)},end) -9s infinite}}'
            f'.caret{{animation:travel 12s steps({len(FOOTER)},end) -9s infinite}}')
    c.save("footer")


def image_tag(stem, alt, width="100%", url=None):
    tag = (f'<picture><source media="(prefers-reduced-motion: reduce)" srcset="./profile/cards/static/{stem}.svg" />'
           f'<img src="./profile/cards/{stem}.svg" width="{width}" alt="{esc(alt)}" /></picture>')
    return f'<a href="{esc(url)}">{tag}</a>' if url else tag


def center(*children):
    return '<p align="center">\n  ' + '\n  '.join(children) + '\n</p>'


def write_readme():
    blocks = [
        center(image_tag("header", "Hasan Shofiyyur Rahman (@yurnszzz) · Information Systems, UPN Veteran Jakarta · Open to IT Risk Assistant and other IT risk roles")),
        center('<img src="https://komarev.com/ghpvc/?username=yurnszzz&amp;label=Profile%20views&amp;color=FF8A3D&amp;style=flat-square" alt="Profile views" />'),
        center(image_tag("about", "About Hasan · Information Systems student, published researcher, and BSO Ar-Risalah FIK president")),
        center(image_tag("experience", f"{COMPANY} · {ROLE} · {PERIOD}. " + " ".join(body for _, body in WORK))),
        center(image_tag("stack", "36 tools, frameworks, and methods in engineering, data science, and IT governance")),
        center(image_tag("stats", "GitHub contribution statistics", "49%"), image_tag("languages", "Most used languages by bytes", "49%")),
    ]
    for stem, alt in [("streak","Current and longest contribution streaks in the past year"),
                      ("tetris","Contribution Tetris · daily GitHub contributions over the past year"),
                      ("activity","Contribution activity over the last 60 days"),
                      ("trophies","Trophy cabinet · personal milestones calculated from GitHub activity"),
                      ("achievements","GitHub achievement badges and earned tiers")]:
        blocks.append(center(image_tag(stem, alt)))
    for i in (0, 2):
        blocks.append(center(*(image_tag("project-"+key, f"{name} · {' '.join(desc)}", "49%",
                                        f"https://github.com/{USERNAME}/{repo}")
                               for key, name, repo, _, desc, _, _ in PROJECTS[i:i+2])))
    blocks.extend([center(*(image_tag("link-"+slug, label, "13.4%", url) for slug,label,url in LINKS)),
                   center(image_tag("footer", FOOTER))])
    (ROOT.parent / "README.md").write_bytes(("\n\n".join(blocks) + "\n").encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-cli", action="store_true", help="use the signed-in gh CLI for local GraphQL access")
    args = parser.parse_args()
    CARD_DIR.mkdir(parents=True, exist_ok=True)
    data = profile_data(args.github_cli)
    render_identity(data)
    render_experience()
    render_analytics(data)
    render_projects()
    render_links()
    write_readme()


if __name__ == "__main__":
    main()
