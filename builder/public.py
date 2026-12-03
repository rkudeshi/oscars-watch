"""Public Oscars-only site (GitHub Pages: rkudeshi/oscars-watch -> oscars.raviudeshi.com).

Takes a finished build (out/index.html + out/img.sheet*.jpg from `build.py --public`) and writes the site folder.
The page itself is this repo's own template.html (Oscars only; it no longer shares a template with Ravi's private
tracker). This step keeps only the Oscars keys in DATA (a safety net: nothing personal can leak even if a build adds
keys), re-packs the image sheets, and adds CNAME and .nojekyll.

Usage: python3 public.py --src out --dst site     (site/ then gets index.html, img.sheet*.jpg, CNAME, .nojekyll)
"""
import argparse, glob, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from imgsheets import internalize, externalize, _img, _uri

DOMAIN = "oscars.raviudeshi.com"
KEEP = ["updated", "built", "today", "source", "default_cutoff", "keep_docs", "photos", "past", "win_weights",
        "categories", "films", "hist"]
FILM_DROP = {"letterboxd", "plot_spoiler", "spoiler"}   # no The Movie Spoiler on the public site

def _thumb(uri, w=120):
    """A small poster for the Streaming page (it lists hundreds)."""
    if not uri or not uri.startswith("data:image"):
        return None
    im = _img(uri)
    im.thumbnail((w, w * 3 // 2))
    return _uri(im, 80)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="private build output folder (index.html + img.sheet*.jpg)")
    ap.add_argument("--dst", required=True)
    a = ap.parse_args()
    h = open(os.path.join(a.src, "index.html")).read()
    head = "const DATA = "
    i = h.index(head) + len(head)
    data, j = json.JSONDecoder().raw_decode(h, i)
    data = internalize(data, a.src)
    pub = {k: data[k] for k in KEEP if k in data}
    pub["films"] = {k: {kk: vv for kk, vv in f.items() if kk not in FILM_DROP} for k, f in data["films"].items()}
    pub["public"] = True
    # sequels and series (series.py, Wikidata): shown on each film page, here and in the TV app
    try:
        import series
        pasts = [f for y in (pub.get("past") or {}).values() for f in y["films"].values()]
        found = series.lookup([f.get("tmdb") for f in pub["films"].values()] + [f.get("tmdb") for f in pasts])
        for f in list(pub["films"].values()) + pasts:
            sr = found.get(str(f.get("tmdb") or ""))
            if sr:
                f["series"] = {k: v for k, v in {"line": sr.get("line"), "uline": sr.get("uline"), "n": sr.get("n"),
                                                 "first": sr["first"]["title"] if sr.get("n", 1) > 1 else None,
                                                 "firstYear": sr["first"].get("year") if sr.get("n", 1) > 1 else None}.items() if v}
    except Exception as e:
        print("public.py: series skipped:", e, file=sys.stderr)
    os.makedirs(a.dst, exist_ok=True)
    for old in glob.glob(os.path.join(a.dst, "img.sheet*.jpg")) + glob.glob(os.path.join(a.dst, "past-*")) + glob.glob(os.path.join(a.dst, "stream*")):
        os.remove(old)
    # Past years load when opened: each goes to past-<year>.json (with its own image sheets and its performers'
    # photos), and the page keeps only what the By year page needs. Keeps index.html small with ten-plus years.
    acting = ("Best Actress", "Best Actor", "Best Supporting Actress", "Best Supporting Actor")
    photos = pub.get("photos") or {}
    live_names = {r.get("person") for c in pub.get("categories", []) for r in c.get("rows", [])}
    stream = []   # every nominated film streaming now, all past years (the Streaming page loads stream.json)
    for y, p in list((pub.get("past") or {}).items()):
        noms, wins, kinds = {}, {}, {}
        for c in p["categories"]:
            for r in c["rows"]:
                kinds.setdefault(r["key"], set()).add(c["label"])
        # short: only in the short categories; doc: up for Best Documentary Feature; everything else a feature
        kinds = {k: "short" if all("Short" in l for l in ls) else "doc" if "Best Documentary Feature" in ls else "feature" for k, ls in kinds.items()}
        for c in p["categories"]:
            for r in c["rows"]:
                noms[r["key"]] = noms.get(r["key"], 0) + 1
                if r.get("winner"):
                    wins.setdefault(r["key"], []).append(c["label"])
        for k, f in p["films"].items():
            sub = (f.get("offers") or {}).get("sub") or []
            if k in noms and sub:
                stream.append({"key": k, "film": f.get("film"), "year": int(y), "sub": sub, "noms": noms[k], "kind": kinds.get(k, "feature"),
                               "wins": wins.get(k, []), "poster": _thumb(f.get("poster")), "rt": (f.get("details") or {}).get("rt")})
        name = f"past-{y}.json"
        names = {r["title"] for c in p["categories"] if c["label"] in acting for r in c["rows"]}
        full = dict(p, photos={n: photos[n] for n in names if photos.get(n)})
        full = externalize(full, a.dst, f"past-{y}", quality=80, subsampling=2)
        open(os.path.join(a.dst, name), "w").write(json.dumps(full, separators=(",", ":")))
        pub["past"][y] = {"year": p["year"], "ordinal": p["ordinal"], "films_year": p.get("films_year"), "lazy": name,
                          "categories": [{"label": c["label"], "rows": [dict({"key": r["key"]}, **({"winner": 1} if r.get("winner") else {}),
                                                                           **({"pct": r.get("pct")} if c["label"] == "Best Picture" else {})) for r in c["rows"]]}
                                         for c in p["categories"]],
                          "films": {k: {"film": f.get("film")} for k, f in p["films"].items()}}
    pub["photos"] = {n: u for n, u in photos.items() if n in live_names}
    st = externalize({"films": [x for x in stream if x]}, a.dst, "stream", quality=80, subsampling=2)
    open(os.path.join(a.dst, "stream.json"), "w").write(json.dumps(st, separators=(",", ":")))
    pub = externalize(pub, a.dst, "img", quality=80, subsampling=2)
    blob = json.dumps(pub, separators=(",", ":")).replace("</", "<\\/")
    h = h[:i] + blob + h[j:]

    open(os.path.join(a.dst, "index.html"), "w").write(h)
    open(os.path.join(a.dst, "CNAME"), "w").write(DOMAIN + "\n")
    open(os.path.join(a.dst, ".nojekyll"), "w").write("")
    leftovers = [w for w in ("diary", "dfilms", "xposters", "theater_names", "letterboxd") if f'"{w}"' in blob]
    if leftovers:
        raise SystemExit(f"public.py: private keys still in DATA: {leftovers}")
    print(f"public site: {len(pub['films'])} films, {len(glob.glob(os.path.join(a.dst, 'img.sheet*.jpg')))} image sheets, "
          f"index.html {os.path.getsize(os.path.join(a.dst, 'index.html'))//1024} KB, {len(pub.get('past') or {})} past years in past-<year>.json", file=sys.stderr)


if __name__ == "__main__":
    main()
