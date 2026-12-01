"""Data for the TV app (oscars.raviudeshi.com/tv/, wrapped by the Android TV app in tv-app/).

Every Oscar nominee since 2015 plus this year's contenders (10%+ to be nominated somewhere) that stream on one of the
eight paid services, with posters, backdrops and each service's Android TV deep link from JustWatch.

Usage: python3 tv.py --site ../site      (reads site/index.html from public.py, writes site/tv/tv.json)
Keeps JustWatch ids for past films in tv_cache.json next to this file, so daily runs only look up new films.
"""
import argparse, glob, json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
JW = "https://apis.justwatch.com/graphql"
CACHE = os.path.join(HERE, "tv_cache.json")
NOM_MIN = 10   # this year's contenders: 10%+ to be nominated in at least one category

# service -> JustWatch package technical names (direct subscriptions only; Amazon/Roku/Apple "channels" are left out)
SERVICES = [
    ("Netflix", ["netflix", "netflixbasicwithads"]),
    ("HBO Max", ["max"]),
    ("Disney+", ["disneyplus"]),
    ("Hulu", ["hulu"]),
    ("Prime Video", ["amazonprime", "amazonprimevideowithads"]),
    ("Apple TV", ["appletvplus"]),
    ("Peacock", ["peacocktv", "peacocktvpremium"]),
    ("Paramount+", ["paramountplus", "paramountplusessential", "paramountpluspremium"]),
]
PKG = {t: name for name, ts in SERVICES for t in ts}

FIELDS = """id content(country:US,language:"en"){title originalReleaseYear posterUrl backdrops{backdropUrl} shortDescription
 runtime ageCertification genres{shortName} externalIds{tmdbId} credits{role name} scoring{tomatoMeter certifiedFresh}}
 offers(country:US,platform:WEB){monetizationType package{technicalName} standardWebURL deeplinkURL(platform:ANDROID_TV)}"""
GENRE = {"act": "Action", "ani": "Animation", "cmy": "Comedy", "crm": "Crime", "doc": "Documentary", "drm": "Drama",
         "fnt": "Fantasy", "hst": "History", "hrr": "Horror", "fml": "Family", "msc": "Music", "trl": "Thriller",
         "rma": "Romance", "scf": "Sci-Fi", "spt": "Sport", "war": "War", "wsn": "Western", "rly": "Reality", "eur": "European"}


def post(query, variables=None, tries=3):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    for t in range(tries):
        try:
            req = urllib.request.Request(JW, data=body, headers={"content-type": "application/json", "user-agent": "Mozilla/5.0"})
            return json.load(urllib.request.urlopen(req, timeout=40))
        except Exception as e:
            if t == tries - 1:
                print("tv: justwatch failed:", e, file=sys.stderr)
            time.sleep(2 * (t + 1))
    return {}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("&", "and")).strip()


def find_jw(title, tmdb, year):
    """JustWatch id for a past film: the search hit with the same TMDB id, else same title within a year."""
    q = "query S($q:String!){popularTitles(country:US,first:8,filter:{searchQuery:$q,objectTypes:[MOVIE]}){edges{node{id content(country:US,language:\"en\"){title originalReleaseYear externalIds{tmdbId}}}}}}"
    d = post(q, {"q": title})
    nodes = [e["node"] for e in (((d.get("data") or {}).get("popularTitles") or {}).get("edges") or [])]
    for n in nodes:
        if tmdb and str((n["content"].get("externalIds") or {}).get("tmdbId") or "") == str(tmdb):
            return n["id"]
    for n in nodes:
        c = n["content"]
        if norm(c.get("title")) == norm(title) and abs((c.get("originalReleaseYear") or 0) - year) <= 1:
            return n["id"]
    return None


def nodes(ids):
    """{jw id: node} for many ids, 20 per request."""
    out, ids = {}, list(ids)
    chunks = [ids[i:i + 20] for i in range(0, len(ids), 20)]

    def one(chunk):
        q = "{" + " ".join(f'n{i}:node(id:"{j}"){{... on Movie{{{FIELDS}}}}}' for i, j in enumerate(chunk)) + "}"
        d = (post(q).get("data") or {})
        return {chunk[i]: d.get(f"n{i}") for i in range(len(chunk)) if d.get(f"n{i}")}
    with ThreadPoolExecutor(max_workers=4) as ex:
        for r in ex.map(one, chunks):
            out.update(r)
    return out


def img(path, profile):
    return ("https://images.justwatch.com" + path.replace("{profile}", profile).replace("{format}", "jpg")) if path else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", required=True, help="site folder from public.py (reads index.html, writes tv/tv.json)")
    a = ap.parse_args()
    h = open(os.path.join(a.site, "index.html")).read()
    i = h.index("const DATA = ") + len("const DATA = ")
    data, _ = json.JSONDecoder().raw_decode(h, i)
    cur_year = max(int(y) for y in data["past"]) + 1
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}

    films = []   # {id, key, oscar, title, jw, noms, wins, best?, tmdb?}
    # this year's race
    best, noms = {}, {}
    for c in data["categories"]:
        for r in c["rows"]:
            if (r.get("pts") or 0) < NOM_MIN:
                continue
            noms.setdefault(r["key"], []).append({"cat": c["label"], "nom": round(r["pts"]), "win": round(r.get("win") or 0)})
    for k, ns in noms.items():
        f = data["films"].get(k) or {}
        if f.get("jw"):
            ns.sort(key=lambda n: -n["nom"])
            films.append({"id": f"{cur_year}-{k}", "key": k, "oscar": cur_year, "title": f.get("film") or k, "jw": f["jw"], "race": ns})
    # past ceremonies
    for path in sorted(glob.glob(os.path.join(HERE, "past_*.json"))):
        p = json.load(open(path))
        y = int(p["year"])
        nm, won = {}, {}
        for c in p["categories"]:
            for r in c["rows"]:
                nm.setdefault(r["key"], []).append(c["label"])
                if r.get("winner"):
                    won.setdefault(r["key"], []).append(c["label"])
        todo = []
        for k, cats in nm.items():
            f = p["films"].get(k) or {}
            sub = (f.get("offers") or {}).get("sub") or []
            ck = f"{y}-{k}"
            item = {"id": ck, "key": k, "oscar": y, "title": f.get("film") or k, "noms": cats, "wins": won.get(k, []), "tmdb": f.get("tmdb")}
            if ck in cache:
                item["jw"] = cache[ck]
            elif sub:   # only look up films the site already knows stream somewhere
                todo.append(item)
            films.append(item)
        with ThreadPoolExecutor(max_workers=6) as ex:
            for item, jid in zip(todo, ex.map(lambda it: find_jw(it["title"], it["tmdb"], p.get("films_year") or y - 1), todo)):
                item["jw"] = jid
                cache[item["id"]] = jid
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)

    info = nodes({f["jw"] for f in films if f.get("jw")})
    out = []
    for f in films:
        n = info.get(f.get("jw"))
        if not n:
            continue
        offers = {}
        for o in n.get("offers") or []:
            svc = PKG.get((o.get("package") or {}).get("technicalName"))
            if not svc or o.get("monetizationType") not in ("FLATRATE", "ADS", "FREE"):
                continue
            prev = offers.get(svc)
            if not prev or (not prev.get("tv") and o.get("deeplinkURL")):
                offers[svc] = {"tv": o.get("deeplinkURL"), "web": o.get("standardWebURL")}
        if not offers:
            continue
        c = n.get("content") or {}
        cr = c.get("credits") or []
        bd = (c.get("backdrops") or [{}])[0].get("backdropUrl") if c.get("backdrops") else None
        sc = c.get("scoring") or {}
        cats = [r["cat"] for r in f.get("race", [])] or f.get("noms", [])
        kind = "short" if all("Short" in x for x in cats) else "doc" if "Best Documentary Feature" in cats else "feature"
        out.append({k: v for k, v in {
            "id": f["id"], "oscar": f["oscar"], "title": c.get("title") or f["title"], "year": c.get("originalReleaseYear"),
            "kind": kind, "race": f.get("race"), "noms": f.get("noms"), "wins": f.get("wins") or None,
            "poster": img(c.get("posterUrl"), "s332"), "backdrop": img(bd, "s1440"),
            "desc": c.get("shortDescription"), "runtime": c.get("runtime"), "rating": c.get("ageCertification"),
            "rt": sc.get("tomatoMeter"), "fresh": sc.get("certifiedFresh") or None,
            "genres": [GENRE.get(g["shortName"], g["shortName"]) for g in (c.get("genres") or [])][:3],
            "director": [x["name"] for x in cr if x.get("role") == "DIRECTOR"][:2],
            "cast": [x["name"] for x in cr if x.get("role") == "ACTOR"][:5],
            "offers": offers,
        }.items() if v not in (None, [], {})})
    os.makedirs(os.path.join(a.site, "tv"), exist_ok=True)
    doc = {"updated": data.get("updated"), "year": cur_year, "services": [s for s, _ in SERVICES], "films": out}
    json.dump(doc, open(os.path.join(a.site, "tv", "tv.json"), "w"), separators=(",", ":"))
    tpl = os.path.join(HERE, "tv.html")
    if os.path.exists(tpl):
        open(os.path.join(a.site, "tv", "index.html"), "w").write(open(tpl).read())
    by = {}
    for x in out:
        for s in x["offers"]:
            by[s] = by.get(s, 0) + 1
    print(f"tv: {len(out)} films streaming ({sum(1 for x in out if x['oscar'] == cur_year)} from {cur_year}); " +
          ", ".join(f"{s} {by.get(s, 0)}" for s, _ in SERVICES), file=sys.stderr)


if __name__ == "__main__":
    main()
