"""Sammelt Unwetterwarnungen für den aktuellen Ort, den nächsten Hafen und die Route -> alerts.json.
Quellen: NWS (USA), WMO Severe Weather Information Centre (übrige Länder), GDACS (Wirbelstürme),
Open-Meteo (Böen/Wellen entlang der Route, eigene Auswertung, keine amtliche Warnung).
Fällt eine Quelle aus, steht das in "errors" – die Seite darf dann nie "keine Warnungen" behaupten."""
import json, math, re, sys, time, urllib.error, urllib.request, datetime as dt
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "reiseplan-warnungen (github.com/sethz/rp-k7m2x)", "Accept": "application/geo+json, application/json, */*"}
CC = {"Hawaii (USA)": 840, "USA": 840, "Französisch-Polynesien": 258, "Fidschi": 242, "Neukaledonien": 540, "Australien": 36,
      "Papua-Neuguinea": 598, "Japan": 392, "Südkorea": 410, "Taiwan": 158, "China": 344, "Vietnam": 704, "Thailand": 764, "Singapur": 702,
      "Malaysia": 458, "Sri Lanka": 144, "Malediven": 462, "Mauritius": 480, "Südafrika": 710, "Namibia": 516, "Kap Verde": 132,
      "Spanien": 724, "Frankreich": 250, "Italien": 380}
# Länder, die nur Regionsnamen statt Flächen melden: nur diese Regionen zählen für den Hafen
REGION = {"Sydney": "New South Wales|NSW|Sydney", "Newcastle": "New South Wales|NSW|Hunter|Newcastle", "Cairns": "Queensland|QLD|Cairns",
          "Marseille": "Bouches", "Savona": "Ligur", "Durban": "KwaZulu|Durban|eThekwini", "Port Elizabeth": "Eastern Cape|Nelson Mandela",
          "Cape Town": "Western Cape|Cape Town|Peninsula"}
LVL = {"Extreme": 3, "Severe": 2, "Moderate": 1}
WMO = "https://severeweather.wmo.int/"
RADIUS = 30            # km: Warnungen bis zu dieser Entfernung vom Hafen zählen mit
H = 3600_000

def get(url, timeout=60, tries=3):
    for a in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 404) or a == tries - 1: raise
        except Exception:
            if a == tries - 1: raise
        time.sleep(3)

def ms(s):
    if not s: return None
    d = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp() * 1000)

# --- Geometrie ---
def vec(la, lo):
    la, lo = math.radians(la), math.radians(lo)
    return (math.cos(la)*math.cos(lo), math.cos(la)*math.sin(lo), math.sin(la))
def ang(a, b): return math.acos(max(-1, min(1, sum(x*y for x, y in zip(a, b)))))
def km(a, b): return ang(vec(*a), vec(*b)) * 6371
def slerp(a, b, f):
    w = ang(a, b)
    if w < 1e-9: return a
    s1, s2 = math.sin((1-f)*w)/math.sin(w), math.sin(f*w)/math.sin(w)
    return tuple(x*s1 + y*s2 for x, y in zip(a, b))
def latlon(p): return math.degrees(math.asin(p[2])), math.degrees(math.atan2(p[1], p[0]))
def where(stops, t):
    """(art, index, lat, lon) zum Zeitpunkt t – gleiche Rechnung wie die Seite."""
    for i, s in enumerate(stops):
        if (s["arr"] is None or t >= s["arr"]) and (s["dep"] is None or t < s["dep"]):
            return "port", i, s["lat"], s["lon"]
        if i + 1 < len(stops) and s["dep"] <= t < stops[i+1]["arr"]:
            b = stops[i+1]
            pts = [vec(s["lat"], s["lon"])] + [vec(*w) for w in s.get("wp", [])] + [vec(b["lat"], b["lon"])]
            d = (t - s["dep"]) / (b["arr"] - s["dep"]) * sum(ang(pts[k], pts[k+1]) for k in range(len(pts)-1))
            for k in range(len(pts)-1):
                w = ang(pts[k], pts[k+1])
                if d <= w or k == len(pts)-2:
                    return ("sea", i, *latlon(slerp(pts[k], pts[k+1], min(1, d/w) if w else 0)))
                d -= w
    return None
def ring(la, lo):
    """Mittelpunkt plus 8 Punkte im Umkreis."""
    out = [(la, lo)]
    for k in range(8):
        b = k * math.pi / 4
        out.append((la + RADIUS/111.2*math.cos(b), lo + RADIUS/111.2*math.sin(b)/math.cos(math.radians(la))))
    return out
def inside(p, poly):
    y, x = p; c = False; j = len(poly) - 1
    for i in range(len(poly)):
        yi, xi = poly[i]; yj, xj = poly[j]
        if (yi > y) != (yj > y) and x < (xj-xi)*(y-yi)/(yj-yi)+xi: c = not c
        j = i
    return c

# --- USA ---
def nws(place):
    found = {}
    for n, (la, lo) in enumerate(ring(place["lat"], place["lon"]) if place["kind"] == "port" else [(place["lat"], place["lon"])]):
        try:
            d = json.loads(get(f"https://api.weather.gov/alerts/active?point={la:.3f},{lo:.3f}"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404) and n: continue      # Umkreispunkt außerhalb des Gebiets
            raise
        for f in d["features"]:
            p = f["properties"]
            if p.get("status") != "Actual" or p["event"].startswith("Test") or p["id"] in found: continue
            found[p["id"]] = {"id": p["id"], "lvl": LVL.get(p["severity"], 0), "event": p["event"], "head": p.get("headline") or p["event"],
                              "text": " ".join((p.get("description") or "").split())[:900], "do": " ".join((p.get("instruction") or "").split())[:600],
                              "area": (p.get("areaDesc") or "")[:200], "from": ms(p.get("onset") or p.get("effective")),
                              "until": ms(p.get("ends") or p.get("expires")), "near": n > 0, "src": "NWS"}
    return list(found.values())

# --- übrige Länder über die WMO ---
def walk(o):
    if isinstance(o, dict):
        if "guid" in o: yield o
        for x in o.values(): yield from walk(x)
    elif isinstance(o, list):
        for x in o: yield from walk(x)
_wmo = {}
def wmo_data():
    if not _wmo:
        _wmo["items"] = json.loads(get(WMO + "json/wmo_all.json", 120))["items"]
        pre = {}                                          # Kennung des Wetterdienstes (z. B. "au-bom-en") -> Ländercode
        for s in walk(json.loads(get(WMO + "json/sources.json", 120))):
            m = re.match(r"urn:oid:2\.49\.0\.\d+\.(\d+)\.", str(s["guid"]))
            if m and s.get("sourceId") and s.get("capAlertFeed") and s.get("capAlertFeedStatus") == "operating":
                pre[s["sourceId"]] = int(m[1])
        if len(pre) < 30: raise ValueError("WMO-Quellenliste nicht lesbar")
        _wmo["cc"] = set(pre.values())
        for it in _wmo["items"]: it["cc"] = pre.get((it.get("capURL") or it.get("url") or "").split("/")[0])
    return _wmo
BASES = ["v2/cap-alerts/", "cap-alerts/", "v2/json/", "json/"]
def cap(path):
    last = None
    for b in list(BASES):
        try:
            raw = get(WMO + b + path, 40, 2); root = ET.fromstring(raw)
            if b != BASES[0]: BASES.remove(b); BASES.insert(0, b)
            return root
        except (urllib.error.HTTPError, ET.ParseError) as e: last = e
    raise last
def parse_cap(root, place):
    for e in root.iter(): e.tag = e.tag.split("}")[-1]
    if (root.findtext("status") or "Actual") != "Actual" or root.findtext("msgType") == "Cancel": return []
    infos = root.findall("info")
    en = [i for i in infos if (i.findtext("language") or "").lower().startswith("en")]
    out, pts = [], ring(place["lat"], place["lon"])
    for i in en or infos:
        lvl = LVL.get(i.findtext("severity"), 0)
        if not lvl or i.findtext("responseType") == "AllClear": continue
        hit, names, geo = None, [], False
        for a in i.findall("area"):
            shapes = []
            for pg in a.findall("polygon"):
                q = [tuple(map(float, c.split(",")[:2])) for c in (pg.text or "").split()]
                if len(q) > 2: shapes.append([n for n, p in enumerate(pts) if inside(p, q)]
                                             + ([9] if any(km(q0, pts[0]) <= RADIUS for q0 in q) else []))
            for c in a.findall("circle"):
                m = re.match(r"\s*([-\d.]+),([-\d.]+)\s+([\d.]+)", c.text or "")
                if m:
                    d = km((float(m[1]), float(m[2])), pts[0]) - float(m[3])
                    shapes.append([0] if d <= 0 else [9] if d <= RADIUS else [])
            geo = geo or bool(shapes)
            h = [x for s in shapes for x in s]
            if h:
                hit = min(h) if hit is None else min(hit, min(h)); names.append(a.findtext("areaDesc") or "")
            elif not shapes: names.append(a.findtext("areaDesc") or "")
        if geo and hit is None: continue
        out.append({"id": root.findtext("identifier"), "lvl": lvl, "event": i.findtext("event") or "", "head": i.findtext("headline") or i.findtext("event") or "",
                    "text": " ".join((i.findtext("description") or "").split())[:900], "do": " ".join((i.findtext("instruction") or "").split())[:600],
                    "area": " ".join(", ".join(n for n in names if n).split()), "from": ms(i.findtext("onset") or i.findtext("effective") or root.findtext("sent")),
                    "until": ms(i.findtext("expires")), "near": bool(hit), "vague": not geo, "src": i.findtext("senderName") or "WMO"})
    return out
def world(place, now, errors):
    w = wmo_data(); cc = CC.get(place["land"])
    if cc not in w["cc"]: return None                    # Land liefert dort keine Warnungen
    its = [i for i in w["items"] if i["cc"] == cc and int(i.get("s") or 0) >= 2]
    its.sort(key=lambda i: -int(i.get("s") or 0))
    if len(its) > 600: errors.append(f"{place['land']}: nur 600 von {len(its)} Warnungen geprüft")
    def one(i):
        try: return parse_cap(cap(i.get("capURL") or i.get("url")), place)
        except Exception as e: return e
    with ThreadPoolExecutor(12) as ex: res = list(ex.map(one, its[:600]))
    bad = [r for r in res if isinstance(r, Exception)]
    if bad: errors.append(f"{place['land']}: {len(bad)} von {len(res)} Warnungen nicht lesbar ({str(bad[0])[:80]})")
    seen, out = set(), []
    for a in (a for r in res if isinstance(r, list) for a in r):
        k = (a["event"], a["area"], a["until"])
        if (a["until"] or 9e15) > now and k not in seen: seen.add(k); out.append(a)
    if place["key"] in REGION:
        out = [a for a in out if not a["vague"] or not a["area"] or re.search(REGION[place["key"]], a["area"], re.I)]
    for a in out: a["area"] = a["area"][:200]
    exact = [a for a in out if not a["vague"]]
    return exact + sorted((a for a in out if a["vague"]), key=lambda a: -a["lvl"])[:5]

# --- Wirbelstürme ---
def cyclones(track, now):
    d0 = dt.datetime.fromtimestamp(now/1000, dt.timezone.utc)
    url = ("https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH?eventlist=TC&alertlevel=red;orange;green"
           f"&fromdate={(d0-dt.timedelta(days=21)).date()}&todate={(d0+dt.timedelta(days=1)).date()}")
    raw = get(url); out = []
    for f in (json.loads(raw)["features"] if raw.strip() else []):
        p = f["properties"]
        if str(p.get("iscurrent")).lower() != "true" or f["geometry"]["type"] != "Point": continue
        lo, la = f["geometry"]["coordinates"][:2]
        d, t = min((km((la, lo), x[1:]), x[0]) for x in track)
        if d > 1200: continue
        sev = (p.get("severitydata") or {}).get("severity") or 0
        out.append({"id": f"gdacs{p['eventid']}", "lvl": 3 if d < 500 and sev >= 118 else 2 if d < 800 else 1, "event": "Tropical Cyclone", "head": p.get("name") or "",
                    "title": f"Wirbelsturm {p.get('eventname') or ''} in Routennähe".replace("  ", " "),
                    "text": f"Wind bis etwa {round(sev)} km/h. Der Sturm liegt derzeit rund {round(d, -1):.0f} km von einem Punkt der Route entfernt, an dem das Schiff laut Plan in den nächsten 5 Tagen vorbeikommt.",
                    "do": "", "area": "", "from": None, "until": now + 24*H, "at": t, "near": False, "src": "GDACS"})
    return out

# --- Böen und Wellen entlang der Route ---
def route(track):
    q = f"latitude={','.join(f'{x[1]:.2f}' for x in track)}&longitude={','.join(f'{x[2]:.2f}' for x in track)}&forecast_days=7&timezone=GMT&timeformat=unixtime"
    lst = lambda r: r if isinstance(r, list) else [r]
    g = lst(json.loads(get("https://api.open-meteo.com/v1/forecast?" + q + "&hourly=wind_gusts_10m")))
    w = lst(json.loads(get("https://marine-api.open-meteo.com/v1/marine?" + q + "&hourly=wave_height")))
    def at(loc, key, t):
        h = loc["hourly"]
        v = [x for s, x in zip(h["time"], h[key]) if x is not None and abs(s*1000 - t) <= 3*H]
        return max(v) if v else None
    rows = [(x[0], at(a, "wind_gusts_10m", x[0]), at(b, "wave_height", x[0])) for x, a, b in zip(track, g, w)]
    if not any(r[1] is not None for r in rows): raise ValueError("keine Winddaten")
    out, cur = [], None
    for t, gu, wa in rows:
        if (gu or 0) >= 75 or (wa or 0) >= 4:
            if not cur: cur = {"a": t, "b": t, "g": 0, "w": 0}; out.append(cur)
            cur["b"], cur["g"], cur["w"] = t, max(cur["g"], gu or 0), max(cur["w"], wa or 0)
        else: cur = None
    return [{"id": f"route{c['a']}", "lvl": 2 if c["g"] >= 100 or c["w"] >= 6 else 1, "event": "", "head": "",
             "title": "Stürmische Fahrt erwartet" if c["w"] >= 4 else "Sturmböen erwartet",
             "text": f"Vorhersage: Böen bis {round(c['g'])} km/h" + (f", Wellen bis {c['w']:.1f} m".replace(".", ",") if c["w"] else "") + ".",
             "do": "", "area": "", "from": c["a"] - 3*H, "until": c["b"] + 3*H, "near": False, "src": "Open-Meteo"} for c in out]

def main():
    now = int(time.time() * 1000); stops = json.load(open("stops.json"))
    errors, alerts, checked, uncovered = [], [], [], []
    here = where(stops, now)
    places = []
    if here:
        kind, i, la, lo = here
        if kind == "port": places.append({**stops[i], "kind": "port"})
        nxt = [s for s in stops if s["arr"] and now < s["arr"] <= now + 96*H]
        places += [{**s, "kind": "port"} for s in nxt]
        if kind == "sea" and 840 in (CC.get(stops[i]["land"]), CC.get(stops[i+1]["land"])):
            places.append({"kind": "sea", "key": "sea", "name": "Schiffsposition", "land": "USA", "lat": la, "lon": lo, "arr": now, "dep": now + 6*H})
    for p in places:
        try:
            res = nws(p) if CC.get(p["land"]) == 840 else world(p, now, errors)
        except Exception as e:
            if not (p["kind"] == "sea" and isinstance(e, urllib.error.HTTPError) and e.code in (400, 404)):
                errors.append(f"{p['name']}: {type(e).__name__} {str(e)[:100]}")
            continue
        if res is None: uncovered.append(p["name"]); continue
        if p["kind"] == "port": checked.append(p["name"])
        alerts += [{**a, "place": p["name"], "tz": p.get("tz"), "arr": p["arr"], "dep": p["dep"]} for a in res]
    track = []
    for k in range(0, 121, 6):
        x = where(stops, now + k*H)
        if x: track.append((now + k*H, x[2], x[3]))
    for name, fn in (("Wirbelstürme", lambda: cyclones(track, now)), ("Route", lambda: route(track))):
        if not track: break
        try: alerts += [{**a, "place": "Route"} for a in fn()]; checked.append(name)
        except Exception as e: errors.append(f"{name}: {type(e).__name__} {str(e)[:100]}")
    out = {"generated": now, "checked": checked, "uncovered": uncovered, "errors": errors, "alerts": alerts}
    json.dump(out, open("alerts.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({**out, "alerts": [(a["place"], a["lvl"], a["event"] or a.get("title"), a["near"]) for a in alerts]}, ensure_ascii=False, indent=1))
if __name__ == "__main__": main()
