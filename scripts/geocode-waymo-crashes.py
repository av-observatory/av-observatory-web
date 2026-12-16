#!/usr/bin/env python3
"""Place Waymo's published rider-only crashes in Level-13 S2 cells.

NHTSA redacts crash coordinates, address and ZIP in the public SGO file.
Waymo's Safety Impact "CSV2 - Crashes with SGO ID and Group Membership"
publishes each rider-only crash's location description ("Turk Street at
Leavenworth Street", "parking lot at 3609 S. Congress Avenue") plus county and,
for most crashes, ZIP code. This script geocodes those descriptions against
Overture Maps road segments and address points, then assigns the S2 cell.

Usage:
  python3 scripts/geocode-waymo-crashes.py --csv2 <path or URL> [--overture-cache DIR]

Inputs : Waymo CSV2; Overture Maps release (transportation segments, address
         points; fetched from the public S3 bucket and cached per county).
Outputs: data-state/waymo_crash_geocodes.json (cache keyed by SGO report ID;
         re-geocodes only new or changed descriptions)
         public/data/waymo_crash_cells.csv (one row per CSV2 crash row; no
         address text or coordinates, only the S2 cell and match quality)

Requires pyarrow and shapely. Match methods, best first:
  intersection   the two named streets cross (or come within 60 m)
  near-approach  named streets come within 250 m without crossing
  freeway        a street (or second route) meets an I-/US-/state route within 400 m
  address        exact house number on the named street
  address-block  median of address points on that block / nearest number
  street-zip     a single named street, nearest point to the ZIP centroid
  zip-centroid   ZIP centroid only (not used for cell-level analysis)
  unmatched
When a street pair crosses in more than one place, the crossing nearest the
crash's ZIP centroid is used (or, without ZIP, one inside Waymo's footprint).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from urllib.request import urlopen

import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import shapely
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public/data"
CACHE = ROOT / "data-state/waymo_crash_geocodes.json"
OUT = DATA / "waymo_crash_cells.csv"
OVERTURE_RELEASE = "2026-11-18.0"
GEOCODER_VERSION = "2"

# --- S2 helpers (same arithmetic as build-waymo-s2-vintages.py) ------------
POS_TO_IJ = [[0, 1, 3, 2], [0, 2, 3, 1], [3, 2, 0, 1], [3, 1, 0, 2]]
IJ_TO_POS = [[0, 1, 3, 2], [0, 3, 1, 2], [2, 3, 1, 0], [2, 1, 3, 0]]
POS_TO_ORIENTATION = [1, 0, 0, 3]


def _st_to_uv(s):
    return (1 / 3.0) * (4 * s * s - 1) if s >= 0.5 else (1 / 3.0) * (1 - 4 * (1 - s) * (1 - s))


def _uv_to_st(u):
    return 0.5 * math.sqrt(1 + 3 * u) if u >= 0 else 1 - 0.5 * math.sqrt(1 - 3 * u)


def cell_polygon(cell_id: str) -> list[tuple[float, float]]:
    cid = int(cell_id)
    level = 30 - ((cid & -cid).bit_length() - 1) // 2
    face = cid >> 61
    orientation, i, j = face & 1, 0, 0
    for k in range(1, level + 1):
        pos = (cid >> (61 - 2 * k)) & 3
        ij = POS_TO_IJ[orientation][pos]
        i, j = (i << 1) | (ij >> 1), (j << 1) | (ij & 1)
        orientation ^= POS_TO_ORIENTATION[pos]
    size = 1 << level
    u = (_st_to_uv(i / size), _st_to_uv((i + 1) / size))
    v = (_st_to_uv(j / size), _st_to_uv((j + 1) / size))
    ring = []
    for k in range(4):
        x, y, z = _xyz(face, u[(k >> 1) ^ (k & 1)], v[k >> 1])
        ring.append((math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))))
    return ring


def _xyz(face, u, v):
    return [(1, u, v), (-u, 1, v), (-u, -v, 1), (-1, -v, -u), (v, -1, -u), (v, u, -1)][face]


def cell_id_for(lon: float, lat: float, level: int = 13) -> str:
    phi, theta = math.radians(lat), math.radians(lon)
    x, y, z = math.cos(phi) * math.cos(theta), math.cos(phi) * math.sin(theta), math.sin(phi)
    ax = max(range(3), key=lambda a: abs((x, y, z)[a]))
    face = ax if (x, y, z)[ax] >= 0 else ax + 3
    u, v = {0: (y / x, z / x), 1: (-x / y, z / y), 2: (-x / z, -y / z),
            3: (z / x, y / x), 4: (z / y, -x / y), 5: (-y / z, -x / z)}[face]
    i = min(max(int(_uv_to_st(u) * (1 << 30)), 0), (1 << 30) - 1)
    j = min(max(int(_uv_to_st(v) * (1 << 30)), 0), (1 << 30) - 1)
    orientation, bits = face & 1, 0
    for k in range(29, 29 - level, -1):
        pos = IJ_TO_POS[orientation][(((i >> k) & 1) << 1) | ((j >> k) & 1)]
        bits = (bits << 2) | pos
        orientation ^= POS_TO_ORIENTATION[pos]
    return str((face << 61) | (bits << (61 - 2 * level)) | (1 << (60 - 2 * level)))


# --- Street-name normalization ---------------------------------------------
TYPES = {
    "street": "st", "st": "st", "str": "st", "avenue": "ave", "ave": "ave", "av": "ave", "aveue": "ave",
    "avenu": "ave", "boulevard": "blvd", "blvd": "blvd", "bl": "blvd", "drive": "dr", "dr": "dr",
    "road": "rd", "rd": "rd", "lane": "ln", "ln": "ln", "place": "pl", "pl": "pl", "court": "ct",
    "ct": "ct", "way": "way", "parkway": "pkwy", "pkwy": "pkwy", "highway": "hwy", "hwy": "hwy",
    "terrace": "ter", "ter": "ter", "circle": "cir", "cir": "cir", "trail": "trl", "trl": "trl",
    "square": "sq", "sq": "sq", "plaza": "plz", "plz": "plz", "expressway": "expy", "expy": "expy",
    "freeway": "fwy", "fwy": "fwy", "loop": "loop", "alley": "aly", "aly": "aly", "row": "row",
    "walk": "walk", "path": "path", "crossing": "xing", "xing": "xing", "pike": "pike",
    "causeway": "cswy", "cswy": "cswy", "crescent": "cres", "cres": "cres", "mall": "mall",
    "frontage": "frontage", "run": "run", "pass": "pass", "bypass": "byp", "esplanade": "esplanade",
    "promenade": "promenade", "commons": "cmns", "center": "ctr", "ctr": "ctr", "point": "pt",
}
DIRS = {"n": "n", "north": "n", "s": "s", "south": "s", "e": "e", "east": "e", "w": "w", "west": "w",
        "ne": "ne", "northeast": "ne", "nw": "nw", "northwest": "nw", "se": "se", "southeast": "se",
        "sw": "sw", "southwest": "sw"}
ORDINALS = {w: f"{i}{'th' if 10 <= i % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(i % 10, 'th')}"
            for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh "
                                  "twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth "
                                  "nineteenth twentieth".split(), 1)}
WORDS = {"mt": "mount", "ft": "fort", "mlk": "martin luther king", "jr": "jr", "junior": "jr"}


def tokens(name: str) -> list[str]:
    s = name.lower().replace("&", " and ")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[.,'’`\"]", "", s)
    s = re.sub(r"[-/]", " ", s)
    toks = [ORDINALS.get(t, t) for t in s.split()]
    if len(toks) > 1 and toks[0] == "the":
        toks = toks[1:]
    if toks and toks[-1] not in TYPES:
        last = toks[-1]
        for prefix, canon in (("stree", "street"), ("aven", "avenue"), ("aveu", "avenue"), ("boul", "boulevard"), ("blv", "boulevard")):
            if last.startswith(prefix):
                toks[-1] = canon
    out = []
    for n, t in enumerate(toks):
        if t == "st" and n == 0 and len(toks) > 1:
            out.append("saint")
        elif t == "dr" and n == 0 and len(toks) > 2:
            out.append("doctor")
        else:
            out.extend(WORDS.get(t, t).split())
    return out


def keys(name: str) -> tuple[str, str, str]:
    """(full key with type + directionals, key without directionals, bare core)."""
    t = tokens(name)
    if not t:
        return "", "", ""
    dirs_pre, dirs_post, typ = [], [], ""
    while len(t) > 1 and t[0] in DIRS:
        dirs_pre.append(DIRS[t.pop(0)])
    while len(t) > 1 and t[-1] in DIRS:
        dirs_post.append(DIRS[t.pop()])
    if len(t) > 1 and t[-1] in TYPES:
        typ = TYPES[t.pop()]
    while len(t) > 1 and t[-1] in DIRS:
        dirs_post.append(DIRS[t.pop()])
    core = " ".join(t)
    with_type = f"{core} {typ}".strip()
    full = " ".join(dirs_pre + [with_type] + dirs_post)
    return full, with_type, core


# --- Description parsing ---------------------------------------------------
FREEWAY = re.compile(r"\b(interstate|i-\d|u\.?s\.? route|us-\d|state route|sr[- ]\d|highway \d|exit \d|on-?ramp|off-?ramp|loop \d{3})", re.I)
CONNECTOR = re.compile(
    r"\s+(?:at|near|and|by|approaching|past|off of|off|outside|in front of|just (?:north|south|east|west) of|"
    r"(?:north|south|east|west) of|between)\s+|\s*(?:&|/|@)\s*", re.I)
LEADING = re.compile(
    r"^(?:based on .*?:\s*|the collision occurred at:?\s*|near\s+the\s+|near\s+|the\s+intersection\s+of\s+|"
    r"intersection\s+of\s+|the\s+entrance\s+to\s+(?:a\s+)?|(?:the|a|an)\s+)", re.I)
PLACE_WORDS = re.compile(r"^(?:(?:a|an|the)\s+)?(?:\w+\s+)?(parking lot|parking garage|garage|lot|alley|driveway|"
                         r"parking structure|private drive|service road|entrance|exit|curb|loading zone)\b", re.I)
ADDRESS = re.compile(r"(?:^|\s)(\d{1,6})(?:\s*-\s*\d{1,6})?\s+(?!(?:st|nd|rd|th)\b)(block\s+of\s+)?"
                     r"((?:[nsew]\.?\s+|north\s+|south\s+|east\s+|west\s+)?[a-z0-9][a-z0-9 .'\-]*?)"
                     r"(?=,|\s+near\s|\s+at\s|\s+in\s|\s+and\s|\s+between\s|/|$)", re.I)


ROUTE_PATTERNS = [
    (re.compile(r"\binterstate\s+(?:highway\s+)?(\d+)|\bi[- ]?h?[- ]?(\d+)\b|\bih[- ]?(\d+)", re.I), "I"),
    (re.compile(r"\bu\.?\s?s\.?\s*(?:route|highway|hwy)?\s*[- ]?(\d+)", re.I), "US"),
    (re.compile(r"\b(?:state\s+route|state\s+highway|sr|loop|highway|hwy|route)\s*[- ]?(\d+)", re.I), "SR"),
]


def routes_in(text: str) -> list[tuple[str, str]]:
    found, rest = [], text
    for pattern, kind in ROUTE_PATTERNS:
        for m in pattern.finditer(rest):
            ref = next(g for g in m.groups() if g)
            if (kind, ref) not in found:
                found.append((kind, ref))
        rest = pattern.sub(" ", rest)
    return found


def surface_streets(text: str) -> list[str]:
    parts = [p for p in CONNECTOR.split(text) if p and p.strip()]
    out = []
    for p in parts:
        if routes_in(p) or re.search(r"\b(on-?ramp|off-?ramp|ramp|exit|frontage|freeway|highway|interstate)\b", p, re.I):
            continue
        s = clean_street(p)
        if s and keys(s)[2] and not PLACE_WORDS.match(s):
            out.append(s)
    return out


def clean_street(s: str) -> str:
    s = re.sub(r"\s+(?:in|on the|on|,).*$", "", s.strip(), flags=re.I) if re.search(r"\s(in|on the)\s", s) else s
    s = re.split(r",|;|\s+\(", s)[0]
    s = re.sub(r"^(?:the|a|an)\s+", "", s.strip(), flags=re.I)
    return s.strip(" .")


def parse(desc: str) -> dict:
    d = re.sub(r"\s+", " ", desc.strip())
    while True:
        new = LEADING.sub("", d)
        if new == d:
            break
        d = new
    if not d:
        return {"kind": "empty"}
    if FREEWAY.search(d):
        return {"kind": "freeway", "text": d, "routes": routes_in(d), "streets": surface_streets(d)}
    m = ADDRESS.search(d)
    if m and not re.match(r"^\d+(st|nd|rd|th)\b", d[m.start(1):], re.I):
        street = clean_street(m.group(3))
        if street and keys(street)[2] and not keys(street)[2].isdigit():
            return {"kind": "block" if m.group(2) else "address", "number": int(m.group(1)), "street": street}
    parts = [p for p in CONNECTOR.split(d) if p and p.strip()]
    pm = PLACE_WORDS.match(parts[0]) if parts else None
    if pm:  # "parking lot on X", "an alley between X and Y"
        rest = parts[0][pm.end():]
        rest = re.sub(r"^\s*(?:on|of|off of|off|along|behind|adjacent to|next to)\s+", "", rest, flags=re.I)
        parts = ([rest] if rest.strip() else []) + parts[1:]
    streets = [clean_street(p) for p in parts]
    streets = [s for s in streets if s and keys(s)[2]]
    if len(streets) >= 2:
        return {"kind": "pair", "a": streets[0], "b": streets[1],
                "near": bool(re.search(r"\s(near|approaching|past|of|outside|by|between)\s", d, re.I))}
    if len(streets) == 1:
        return {"kind": "street", "a": streets[0]}
    return {"kind": "unparsed", "text": d}


# --- Overture data per county ----------------------------------------------
class County:
    def __init__(self, roads_path: Path, addr_path: Path):
        rt = pq.read_table(roads_path)
        names = rt.column("names").to_pylist()
        self.routes = defaultdict(list)
        for idx, rs in enumerate(rt.column("routes").to_pylist()):
            for r in rs or []:
                net, ref = (r.get("network") or ""), (r.get("ref") or "").strip()
                if not ref.isdigit() or not net.startswith("US:"):
                    continue
                kind = "I" if net == "US:I" else "US" if net == "US:US" else "SR"
                self.routes[(kind, ref)].append(idx)
        geoms = shapely.from_wkb(rt.column("geometry").to_pylist())
        b = shapely.bounds(geoms)
        self.lat0 = float(statistics.median((b[:, 1] + b[:, 3]) / 2))
        self.kx, self.ky = 111320 * math.cos(math.radians(self.lat0)), 110540
        self.geoms = [shapely.transform(g, lambda c: c * [self.kx, self.ky]) for g in geoms]
        self.by_full, self.by_type, self.by_core = defaultdict(list), defaultdict(list), defaultdict(list)
        for idx, n in enumerate(names):
            values = set()
            if n:
                if n.get("primary"):
                    values.add(n["primary"])
                for r in n.get("rules") or []:
                    if r.get("value"):
                        values.add(r["value"])
            for v in values:
                full, typ, core = keys(v)
                if core:
                    self.by_full[full].append(idx)
                    self.by_type[typ].append(idx)
                    self.by_core[core].append(idx)
        at = pq.read_table(addr_path)
        bb = at.column("bbox").to_pylist()
        self.addr = defaultdict(list)       # core -> [(number, x, y, postcode)]
        zip_pts = defaultdict(list)
        for num, street, post, box in zip(at.column("number").to_pylist(), at.column("street").to_pylist(),
                                         at.column("postcode").to_pylist(), bb):
            if not box:
                continue
            x, y = box["xmin"] * self.kx, box["ymin"] * self.ky
            z = (post or "")[:5]
            if z:
                zip_pts[z].append((x, y))
            m = re.match(r"^\s*(\d+)", num or "")
            if m and street:
                self.addr[keys(street)[2]].append((int(m.group(1)), x, y, z, keys(street)[1]))
        self.zip_centroid = {z: (statistics.median(p[0] for p in pts), statistics.median(p[1] for p in pts))
                             for z, pts in zip_pts.items() if len(pts) >= 5}

    def street_levels(self, name: str) -> list:
        """Geometries for a street name, most specific match first (exact, no directional, bare name)."""
        full, typ, core = keys(name)
        out, seen = [], set()
        for table, key in ((self.by_full, full), (self.by_type, typ), (self.by_core, core)):
            idx = tuple(sorted(set(table.get(key, ()))))
            if idx and idx not in seen:
                seen.add(idx)
                out.append(unary_union([self.geoms[i] for i in idx]))
        return out

    def route(self, kind: str, ref: str):
        idx = self.routes.get((kind, ref)) or next((v for (k, r), v in self.routes.items() if r == ref), None)
        return unary_union([self.geoms[i] for i in idx]) if idx else None

    def to_lonlat(self, x, y):
        return x / self.kx, y / self.ky

    def street(self, name: str):
        full, typ, core = keys(name)
        for table, key in ((self.by_full, full), (self.by_type, typ), (self.by_core, core)):
            idx = table.get(key)
            if idx:
                return unary_union([self.geoms[i] for i in idx]), table is not self.by_core
        return None, False


def choose(points, zip_xy, footprint):
    """Pick among candidate points: nearest the ZIP centroid, else inside Waymo's footprint."""
    if not points:
        return None, ""
    clusters = []
    for p in points:
        for c in clusters:
            if math.dist(c[0], p) < 150:
                c.append(p)
                break
        else:
            clusters.append([p])
    cands = [(statistics.mean(q[0] for q in c), statistics.mean(q[1] for q in c)) for c in clusters]
    if len(cands) == 1:
        note = ""
        if zip_xy and math.dist(cands[0], zip_xy) > 6000:
            note = "far-from-zip"
        return cands[0], note
    if zip_xy:
        best = min(cands, key=lambda c: math.dist(c, zip_xy))
        return best, f"{len(cands)} crossings; nearest ZIP" + ("; far-from-zip" if math.dist(best, zip_xy) > 6000 else "")
    inside = [c for c in cands if footprint(c)]
    return (inside or cands)[0], f"{len(cands)} crossings; " + ("in footprint" if inside else "ambiguous")


def geocode(rec: dict, county: County, footprint) -> dict:
    p = parse(rec["desc"])
    zip_xy = county.zip_centroid.get(rec["zip"]) if rec["zip"] else None
    out = {"parse": p["kind"], "method": "unmatched", "note": ""}

    def done(xy, method, note=""):
        lon, lat = county.to_lonlat(*xy)
        out.update(lon=round(lon, 6), lat=round(lat, 6), method=method, note=note)
        return out

    if p["kind"] == "pair":
        la, lb = county.street_levels(p["a"]), county.street_levels(p["b"])
        combos = sorted(((i, j) for i in range(len(la)) for j in range(len(lb))), key=lambda ij: (max(ij), sum(ij)))
        best_gap = None
        for i, j in combos:
            a, b = la[i], lb[j]
            inter = a.intersection(b)
            parts = getattr(inter, "geoms", [inter])
            pts = [(g.x, g.y) for g in parts if g.geom_type == "Point" and not g.is_empty]
            pts += [(g.centroid.x, g.centroid.y) for g in parts if g.geom_type in ("LineString", "MultiLineString") and not g.is_empty]
            if pts:
                xy, note = choose(pts, zip_xy, footprint)
                return done(xy, "intersection", "; ".join(x for x in (note, f"name level {i}/{j}" if i or j else "") if x))
            pa_, pb_ = nearest_points(a, b)
            gap = pa_.distance(pb_)
            if best_gap is None or gap < best_gap[0]:
                best_gap = (gap, ((pa_.x + pb_.x) / 2, (pa_.y + pb_.y) / 2))
        # streets that stop just short of each other, or "A near B" without a crossing
        if best_gap and best_gap[0] <= (250 if p["near"] else 60):
            xy, note = choose([best_gap[1]], zip_xy, footprint)
            return done(xy, "intersection" if best_gap[0] <= 60 else "near-approach",
                        f"gap {best_gap[0]:.0f} m" + (f"; {note}" if note else ""))
        single = (la or lb or [None])[0]
        if single is not None and zip_xy:
            q = nearest_points(single, Point(zip_xy))[0]
            return done((q.x, q.y), "street-zip", "cross street not found")
    if p["kind"] == "freeway":
        geoms = [county.route(*r) for r in p["routes"]]
        geoms = [g for g in geoms if g is not None]
        streets = [lv[0] for lv in (county.street_levels(s) for s in p["streets"]) if lv]
        pair = (streets[0], geoms[0]) if streets and geoms else (geoms[0], geoms[1]) if len(geoms) >= 2 else None
        if pair is not None:
            pa_, pb_ = nearest_points(*pair)
            gap = pa_.distance(pb_)
            if gap <= 400:
                xy, note = choose([((pa_.x + pb_.x) / 2, (pa_.y + pb_.y) / 2)], zip_xy, footprint)
                return done(xy, "freeway", f"gap {gap:.0f} m" + (f"; {note}" if note else ""))
    if p["kind"] in ("address", "block"):
        full, typ, core = keys(p["street"])
        cands = county.addr.get(core, [])
        typed = [c for c in cands if c[4] == typ] or cands
        if rec["zip"]:
            typed = [c for c in typed if c[3] == rec["zip"]] or typed
        n = p["number"]
        if p["kind"] == "address":
            exact = [c for c in typed if c[0] == n]
            if exact:
                pts = [(c[1], c[2]) for c in exact]
                xy, note = choose(pts, zip_xy, footprint)
                return done(xy, "address", note)
            near = sorted((c for c in typed if abs(c[0] - n) <= 200), key=lambda c: abs(c[0] - n))
        else:
            near = [c for c in typed if n <= c[0] < n + 100]
        if near:
            xy, note = choose([(c[1], c[2]) for c in near[:15]], zip_xy, footprint)
            return done(xy, "address-block", note)
        s, _ = county.street(p["street"])
        if s is not None and zip_xy:
            q = nearest_points(s, Point(zip_xy))[0]
            return done((q.x, q.y), "street-zip", "house number not found")
    if p["kind"] == "street":
        s, _ = county.street(p["a"])
        if s is not None and zip_xy:
            q = nearest_points(s, Point(zip_xy))[0]
            return done((q.x, q.y), "street-zip", "single street")
    if zip_xy:
        return done(zip_xy, "zip-centroid", p["kind"])
    out["note"] = p["kind"]
    return out


# --- Footprint cells -------------------------------------------------------
def footprint_cells():
    ids = set()
    with (DATA / "waymo_s2_benchmark.csv").open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            ids.add(r["s2_cell"])
    ids = sorted(ids)
    polys = [Polygon(cell_polygon(c)) for c in ids]
    return ids, polys


def read_csv2(location: str) -> list[dict]:
    if location.startswith("https://"):
        with urlopen(location, timeout=120) as resp:
            text = resp.read().decode("utf-8-sig")
    else:
        text = Path(location).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def extract(cache_dir: Path, state: str, county: str, bbox) -> tuple[Path, Path]:
    stem = f"{state}__{county}".replace(" ", "_")
    rp, ap = cache_dir / f"{stem}__roads.parquet", cache_dir / f"{stem}__addresses.parquet"
    if rp.exists() and ap.exists():
        return rp, ap
    cache_dir.mkdir(parents=True, exist_ok=True)
    s3 = pafs.S3FileSystem(anonymous=True, region="us-west-2")
    root = f"overturemaps-us-west-2/release/{OVERTURE_RELEASE}"
    xmin, xmax, ymin, ymax = bbox[0] - 0.01, bbox[1] + 0.01, bbox[2] - 0.01, bbox[3] + 0.01
    f = ((pc.field("bbox", "xmin") <= xmax) & (pc.field("bbox", "xmax") >= xmin)
         & (pc.field("bbox", "ymin") <= ymax) & (pc.field("bbox", "ymax") >= ymin))
    roads = ds.dataset(f"{root}/theme=transportation/type=segment/", filesystem=s3, format="parquet")
    pq.write_table(roads.to_table(columns=["id", "names", "class", "routes", "geometry"],
                                  filter=f & (pc.field("subtype") == "road")), rp)
    addrs = ds.dataset(f"{root}/theme=addresses/type=address/", filesystem=s3, format="parquet")
    pq.write_table(addrs.to_table(columns=["number", "street", "postcode", "bbox"], filter=f), ap)
    return rp, ap


FLAG_COLUMNS = {
    "is_in_transport": "Is NHTSA Reportable In-Transport",
    "is_low_delta_v": "Is NHTSA Reportable In-Transport Delta-V Less than 1 MPH",
    "is_police_reported": "Is Police-Reported",
    "is_any_injury": "Is Any-Injury-Reported",
    "is_any_airbag": "Is Any Vehicle Airbag Deployment",
    "is_ego_airbag": "Is Ego Vehicle Airbag Deployment",
    "is_serious_injury_plus": "Is Suspected Serious Injury+",
    "is_fatal": "Is Any Fatal Injury",
}
OUT_FIELDS = ["sgo_report_id", "sgo_report_version", "sgo_amendment", "year_month", "state", "county",
              "road_type", "crash_type", *FLAG_COLUMNS, "s2_cell", "in_s2_footprint", "geocode_method",
              "cell_level_ok", "source_release"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv2", required=True, help="Waymo CSV2 path or https URL")
    ap.add_argument("--release", required=True, help="Waymo release end month, e.g. 202609")
    ap.add_argument("--overture-cache", default="/tmp/av-observatory-overture")
    args = ap.parse_args()

    rows = read_csv2(args.csv2)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    ids, polys = footprint_cells()
    tree = STRtree(polys)
    boxes = defaultdict(lambda: [999, -999, 999, -999])
    # County boxes from county-coded per-release files.
    for path in sorted(DATA.glob("waymo_s2_20????.csv")):
        with path.open(newline="") as fh:
            for r in csv.DictReader(fh):
                if r["state"]:
                    x0, y0, x1, y1 = shapely.bounds(shapely.from_geojson(r["geometry_geojson"]))
                    b = boxes[(r["state"], r["county"])]
                    b[:] = [min(b[0], x0), max(b[1], x1), min(b[2], y0), max(b[3], y1)]

    counties: dict[tuple, County] = {}
    stats = defaultdict(int)
    out_rows = []
    for r in rows:
        rid = r["SGO Report ID"].strip()
        rec = {"desc": r["Location Address / Description"].strip(), "zip": (r.get("Zip Code") or "").strip()[:5]}
        sig = hashlib.sha256(f"{GEOCODER_VERSION}|{OVERTURE_RELEASE}|{r['State']}|{r['County']}|{rec['desc']}|{rec['zip']}".encode()).hexdigest()[:16]
        key = f"{rid}|{r['SGO Report Version'].strip()}|{rec['desc']}"
        hit = cache.get(key)
        if not hit or hit.get("sig") != sig:
            ck = (r["State"].strip(), r["County"].strip())
            if ck not in boxes:
                hit = {"sig": sig, "method": "unmatched", "note": "county outside S2 footprint"}
            else:
                if ck not in counties:
                    print(f"Loading Overture data for {ck[1]}, {ck[0]}", flush=True)
                    counties[ck] = County(*extract(Path(args.overture_cache), ck[0], ck[1], boxes[ck]))
                cty = counties[ck]

                def footprint(xy, cty=cty):
                    lon, lat = cty.to_lonlat(*xy)
                    return len(tree.query(Point(lon, lat), predicate="within")) > 0

                hit = {"sig": sig, **geocode(rec, cty, footprint)}
            cache[key] = hit
        stats[hit["method"]] += 1
        cell, inside = "", ""
        if "lon" in hit:
            found = tree.query(Point(hit["lon"], hit["lat"]), predicate="within")
            cell = ids[found[0]] if len(found) else cell_id_for(hit["lon"], hit["lat"])
            inside = "True" if len(found) else "False"
        out_rows.append({
            "sgo_report_id": rid, "sgo_report_version": r["SGO Report Version"].strip(),
            "sgo_amendment": r["SGO Amendment"].strip(), "year_month": r["Year Month"].strip(),
            "state": r["State"].strip(), "county": r["County"].strip(), "road_type": r.get("Road Type", "").strip(),
            "crash_type": r["Crash Type"].strip(),
            **{k: (r.get(v, "").strip() == "True") for k, v in FLAG_COLUMNS.items()},
            "s2_cell": cell, "in_s2_footprint": inside, "geocode_method": hit["method"],
            "cell_level_ok": hit["method"] in ("intersection", "near-approach", "freeway", "address", "address-block")
                             and "far-from-zip" not in hit.get("note", ""),
            "source_release": args.release,
        })
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(dict(sorted(cache.items())), indent=1) + "\n")
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=OUT_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(out_rows)
    ok = sum(r["cell_level_ok"] for r in out_rows)
    inside = sum(r["in_s2_footprint"] == "True" for r in out_rows if r["cell_level_ok"])
    print(f"{len(out_rows)} crashes: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items(), key=lambda kv: -kv[1])))
    print(f"Cell-level locations: {ok} ({ok / len(out_rows):.1%}); inside Waymo's S2 footprint: {inside} ({inside / max(ok, 1):.1%})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
