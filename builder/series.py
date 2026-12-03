"""Film series from Wikidata ("part of the series", P179), for the website and the TV app.

lookup(tmdb_ids) -> {tmdb id: {"n": 2, "of": 3, "name": "The Godfather", "first": {"tmdb", "title", "year"},
                               "universe": "Marvel Cinematic Universe"}}
- "n"/"of"/"name": the film's place in its smallest real series (2 to 8 films), counted by release date.
- "universe": a big shared world (more than 8 films, like Marvel or Star Wars). We only say "part of" it and never
  number it, since nobody should watch 20 films first (Ravi, 2026-12-02).
Answers are cached in series.json next to this file and re-checked every 30 days.
"""
import datetime, json, os, sys, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "series.json")
WIKIDATA = "https://query.wikidata.org/sparql"
EVERY = 30      # days between re-checks of a film
SMALL = 8       # a series with more films than this is a "universe"
# Wikidata also files films under studio catalogues, critics' lists, TV strands and Marvel "phases"; only these kinds count:
KINDS = {"Q24856", "Q13593818", "Q56884562", "Q196600", "Q130371093", "Q3275581", "Q559618",   # film series, trilogy, animated
         "Q2656974", "Q2617970", "Q1443637", "Q67655225"}                                      # series, franchise, universes, -logies
SKIP = {"634649": ["The Amazing Spider-Man"]}   # tmdb -> series Wikidata gets wrong (No Way Home has a cameo, not a place)
NOT = ("list of", "phase", "saga", "feature film", "in film", "people and places")


def _q(q):
    r = urllib.request.Request(WIKIDATA, data=urllib.parse.urlencode({"query": q}).encode(),
                               headers={"Accept": "application/sparql-results+json", "Content-Type": "application/x-www-form-urlencoded",
                                        "User-Agent": "oscars-death-race-tracker/2.0 (personal list)"})
    return json.load(urllib.request.urlopen(r, timeout=90))["results"]["bindings"]


def _name(label):
    if label.startswith("Eon "):
        label = label[4:]
    for cut in (" (film series)", " film series", " (franchise)", " franchise", " (film franchise)", " series"):
        if label.endswith(cut):
            label = label[: -len(cut)]
    return label


def _fetch(ids):
    """{tmdb: [series qid]} and {series qid: {"label", "films": [(date, tmdb, title)]}} for these films."""
    memb, series = {}, {}
    for i in range(0, len(ids), 120):
        vals = " ".join(f'"{t}"' for t in ids[i:i + 120])
        for b in _q("SELECT DISTINCT ?tmdb ?ser WHERE { VALUES ?tmdb { %s } ?film wdt:P4947 ?tmdb . ?film wdt:P179 ?ser . }" % vals):
            memb.setdefault(b["tmdb"]["value"], []).append(b["ser"]["value"].rsplit("/", 1)[-1])
    qids = sorted({s for v in memb.values() for s in v})
    for i in range(0, len(qids), 40):
        vals = " ".join(f"wd:{s}" for s in qids[i:i + 40])
        rows = _q("SELECT ?ser ?serLabel ?m ?tmdb ?mLabel (MIN(?d) AS ?date) WHERE { VALUES ?ser { %s } ?m wdt:P179 ?ser . "
                  "?m wdt:P4947 ?tmdb . OPTIONAL { ?m wdt:P577 ?d } "
                  "SERVICE wikibase:label { bd:serviceParam wikibase:language \"en,mul\". } } GROUP BY ?ser ?serLabel ?m ?tmdb ?mLabel" % vals)
        for b in rows:
            s = series.setdefault(b["ser"]["value"].rsplit("/", 1)[-1], {"label": b["serLabel"]["value"], "films": {}})
            s["films"][b["m"]["value"]] = ((b.get("date") or {}).get("value", "9999")[:10], b["tmdb"]["value"], b["mLabel"]["value"])
    kinds = {}
    for i in range(0, len(qids), 150):
        vals = " ".join(f"wd:{s}" for s in qids[i:i + 150])
        for b in _q("SELECT ?ser ?t WHERE { VALUES ?ser { %s } ?ser wdt:P31 ?t . }" % vals):
            kinds.setdefault(b["ser"]["value"].rsplit("/", 1)[-1], set()).add(b["t"]["value"].rsplit("/", 1)[-1])
    for q in list(series):
        s = series[q]
        lab = s["label"].lower()
        if not kinds.get(q, set()) & KINDS or "Q431289" in kinds.get(q, ()) or any(w in lab for w in NOT) or lab.endswith(" films"):
            del series[q]
            continue
        s["films"] = sorted(s["films"].values())
    return memb, series


def _pick(tmdb, qids, series, today):
    small, big = None, None
    for q in qids:
        s = series.get(q)
        if not s or s["label"].startswith("Q") or s["label"] in SKIP.get(tmdb, ()):
            continue
        films, seen = [], set()   # released films only (plus this one), each once
        for f in s["films"]:
            if f[1] not in seen and (f[0] <= today or f[1] == tmdb):
                seen.add(f[1])
                films.append(f)
        s = dict(s, films=films)
        if len(films) < 2:
            continue
        if len(films) > SMALL:
            if not big or len(films) > len(big["films"]):
                big = s
        elif not small or len(films) < len(small["films"]):
            small = s
    out = {}
    if small:
        order = [f[1] for f in small["films"]]
        first = small["films"][0]
        out.update(n=order.index(tmdb) + 1, of=len(order), name=_name(small["label"]),
                   first={"tmdb": first[1], "title": first[2], "year": int(first[0][:4]) if first[0][:4].isdigit() and first[0] != "9999" else None})
    if big:
        out["universe"] = _name(big["label"])
    if out.get("n"):
        out["line"] = f'Film {out["n"]} of {out["of"]} in {_the(out["name"])}'
    if out.get("universe"):
        out["uline"] = f'Part of {_the(out["universe"])}'
    return out or None


def _the(name):
    """"The Godfather" -> "The Godfather series", "Marvel Cinematic Universe" -> "the Marvel Cinematic Universe"."""
    low = name.lower()
    kind = any(low.endswith(w) for w in ("trilogy", "anthology", "verse", "universe", "saga", "duology"))
    if name.startswith("The "):
        return name if kind else f"{name} series"
    return f"the {name}" if kind else f"the {name} series"


def lookup(tmdb_ids, today=None):
    today = today or datetime.date.today().isoformat()
    try:
        cache = json.load(open(CACHE))
    except Exception:
        cache = {}
    ids = sorted({str(t) for t in tmdb_ids if t})
    stale = [t for t in ids if t not in cache or
             (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(cache[t]["at"])).days >= EVERY]
    if stale:
        try:
            memb, series = _fetch(stale)
            for t in stale:
                cache[t] = {"at": today, "s": _pick(t, memb.get(t, []), series, today)}
            json.dump(cache, open(CACHE, "w"), separators=(",", ":"), sort_keys=True)
        except Exception as e:   # keep what we had; try again next run
            print("series lookup failed:", e, file=sys.stderr)
    return {t: cache[t]["s"] for t in ids if t in cache and cache[t]["s"]}


if __name__ == "__main__":
    for t, s in lookup(sys.argv[1:]).items():
        print(t, s)
