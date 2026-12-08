"""Data for the TV app (oscars.raviudeshi.com/tv/, wrapped by the Android TV app in tv-app/).

Every Oscar nominee since 2015 plus this year's contenders (10%+ to be nominated somewhere) that stream on one of the
eight paid services, with posters, backdrops and each service's Android TV deep link from JustWatch.

Usage: python3 tv.py --site ../site      (reads site/index.html from public.py, writes site/tv/tv.json)
Keeps JustWatch ids for past films in tv_cache.json next to this file, so daily runs only look up new films.
"""
import argparse, datetime, glob, gzip, io, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
JW = "https://apis.justwatch.com/graphql"
CACHE = os.path.join(HERE, "tv_cache.json")
NODES = os.path.join(HERE, "tv_nodes.json.gz")   # JustWatch's answers (where each film streams, links, posters)
JW_EVERY = 7   # days: streaming links are refreshed weekly (Ravi, 2026-12-01); new films are looked up any day
NOM_MIN = 10   # this year's contenders: 10%+ to be nominated in at least one category

# service -> JustWatch package technical names (direct subscriptions only; Amazon/Roku/Apple "channels" are left out)
SERVICES = [   # biggest to smallest by US subscribers or viewers (Ravi, 2026-12-02)
    ("Netflix", ["netflix", "netflixbasicwithads"]),
    ("Prime Video", ["amazonprime", "amazonprimevideowithads"]),
    ("HBO Max", ["max"]),
    ("Disney+", ["disneyplus"]),
    ("Hulu", ["hulu"]),
    ("Paramount+", ["paramountplus", "paramountplusessential", "paramountpluspremium"]),
    ("Peacock", ["peacocktv", "peacocktvpremium"]),
    ("Apple TV", ["appletvplus"]),
    # free (Kanopy and Hoopla need a library card)
    ("Kanopy", ["kanopy"]),
    ("Hoopla", ["hoopla"]),
    ("YouTube", ["youtubefree"]),   # YouTube's free movies with ads, not rentals
    ("Roku Channel", ["rokuchannel"]),
    ("Tubi", ["tubitv"]),
    ("Pluto TV", ["plutotv"]),
    ("Plex", ["plex"]),
]
FREE = ["Kanopy", "Hoopla", "YouTube", "Roku Channel", "Tubi", "Pluto TV", "Plex"]
PKG = {t: name for name, ts in SERVICES for t in ts}

FIELDS = """id content(country:US,language:"en"){title originalReleaseYear posterUrl backdrops{backdropUrl} shortDescription
 runtime ageCertification genres{shortName} externalIds{tmdbId imdbId} credits{role name} scoring{tomatoMeter certifiedFresh imdbVotes}}
 offers(country:US,platform:WEB){monetizationType package{technicalName} standardWebURL deeplinkURL(platform:ANDROID_TV) availableTo dateCreated}"""
GENRE = {"act": "Action", "ani": "Animation", "cmy": "Comedy", "crm": "Crime", "doc": "Documentary", "drm": "Drama",
         "fnt": "Fantasy", "hst": "History", "hrr": "Horror", "fml": "Family", "msc": "Music", "trl": "Thriller",
         "rma": "Romance", "scf": "Sci-Fi", "spt": "Sport", "war": "War", "wsn": "Western", "rly": "Reality", "eur": "European"}


JW_BUDGET = 10 * 60   # seconds of JustWatch time per run; after that the run keeps what it has (and the cache fills in tomorrow)
_jw_start = None


def post(query, variables=None, tries=4):
    """JustWatch GraphQL. The daily build has just made hundreds of calls, so a 429 (too many requests) waits and retries."""
    global _jw_start
    _jw_start = _jw_start or time.time()
    if time.time() - _jw_start > JW_BUDGET:
        return {}
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    for t in range(tries):
        try:
            req = urllib.request.Request(JW, data=body, headers={"content-type": "application/json", "user-agent": "Mozilla/5.0"})
            return json.load(urllib.request.urlopen(req, timeout=40))
        except Exception as e:
            if t == tries - 1:
                print("tv: justwatch failed:", e, file=sys.stderr)
                break
            time.sleep((10 if "429" in str(e) else 2) * (t + 1))
    return {}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("&", "and")).strip()


def find_jw(title, tmdb, year):
    """JustWatch id for a past film: the search hit with the same TMDB id, else same title within a year."""
    q = "query S($q:String!){popularTitles(country:US,first:8,filter:{searchQuery:$q,objectTypes:[MOVIE]}){edges{node{id content(country:US,language:\"en\"){title originalReleaseYear externalIds{tmdbId}}}}}}"
    d = post(q, {"q": title})
    if "data" not in d:
        return False   # JustWatch didn't answer: try again tomorrow (None means it answered and has no match)
    nodes = [e["node"] for e in (((d.get("data") or {}).get("popularTitles") or {}).get("edges") or [])]
    # only films from the right year (some past films carry another film's TMDB id, e.g. a 2024 "Carol")
    nodes = [n for n in nodes if abs((n["content"].get("originalReleaseYear") or 0) - year) <= 1]
    for n in nodes:
        if tmdb and str((n["content"].get("externalIds") or {}).get("tmdbId") or "") == str(tmdb):
            return n["id"]
    for n in nodes:
        if norm(n["content"].get("title")) == norm(title):
            return n["id"]
    return None


# More movies (Ravi, 2026-12-05): popular, well-reviewed feature films on the family's services that aren't Oscar
# films, for their own tab in the TV app. Tomatometer 80%+, enough IMDb votes that a tiny 100% can't sneak in, no
# documentaries, no shorts or hour-long specials.
MORE_RT, MORE_VOTES, MORE_MIN_RUNTIME, MORE_MAX, MIXED_RT = 80, 10000, 70, 1500, 60
POOL_Q = """query P($f:TitleFilter,$s:PopularTitlesSorting!,$a:String,$n:Int!){popularTitles(country:US,first:$n,after:$a,sortBy:$s,filter:$f){
 pageInfo{endCursor hasNextPage} edges{node{id content(country:US,language:"en"){runtime genres{shortName} scoring{tomatoMeter imdbVotes}}}}}}"""


def more_pool():
    """{jw id: {"pop": popularity rank (lower is more popular), "v": IMDb votes}}: JustWatch's most popular films across
    all the services (this week's), plus each service's own most popular and best-rated ones, so older films and cult
    classics come along too. Asked weekly with the streaming links."""
    pk = {p["technicalName"]: p["shortName"] for p in ((post('{packages(country:US,platform:WEB){shortName technicalName}}').get("data") or {}).get("packages") or [])}
    if not pk:
        return {}
    pool = {}

    def run(pkgs, sort, pages, base, votes=MORE_VOTES, n=100, unscored=False, rt=MORE_RT):
        f = {"objectTypes": ["MOVIE"], "packages": pkgs, "excludeGenres": ["doc", "rly"], "imdbVotes": {"min": votes}}
        if not unscored:
            f["tomatoMeter"] = {"min": rt}
        after, i = None, 0
        for _ in range(pages):
            d = ((post(POOL_Q, {"f": f, "s": sort, "a": after, "n": n}).get("data") or {}).get("popularTitles")) or {}
            for e in d.get("edges") or []:
                nd, i = e["node"], i + 1
                c = nd.get("content") or {}
                if (c.get("runtime") or 0) < MORE_MIN_RUNTIME or any(g.get("shortName") == "doc" for g in c.get("genres") or []):
                    continue
                if unscored and (c.get("scoring") or {}).get("tomatoMeter") is not None:
                    continue
                mixed = (c.get("scoring") or {}).get("tomatoMeter") is not None and c["scoring"]["tomatoMeter"] < MORE_RT
                if mixed and nd["id"] in pool:
                    continue
                old = pool.get(nd["id"])
                if not old or old["pop"] > base + i:
                    pool[nd["id"]] = {"pop": base + i, "v": int((c.get("scoring") or {}).get("imdbVotes") or 0)}
                    if mixed:
                        pool[nd["id"]]["mx"] = 1   # 60-79%: only in the Popular page's "mixed reviews" row
                    if unscored:
                        pool[nd["id"]]["u"] = 1   # JustWatch has no Tomatometer (Locke): checked on Rotten Tomatoes itself
            after = (d.get("pageInfo") or {}).get("endCursor")
            if not (d.get("pageInfo") or {}).get("hasNextPage"):
                break
    allp = [pk[t] for _, ts in SERVICES for t in ts if t in pk]
    run(allp, "POPULAR", 5, 0)                       # this week's most popular, across every service
    run(allp, "POPULAR", 3, 0, unscored=True)        # popular films JustWatch has no score for (Locke, 2026-12-05)
    run(allp, "POPULAR", 2, 0, rt=MIXED_RT)          # popular with mixed reviews (Home Alone, 66%): one row on Popular (Ravi, 2026-12-05)
    for _, ts in SERVICES:
        mine = [pk[t] for t in ts if t in pk]
        if mine:
            run(mine, "POPULAR", 1, 1000)            # each service's own popular films
            run(mine, "IMDB_SCORE", 1, 3000, votes=50000, n=60)   # and its best-loved older ones
    # new on the services in the last 30 days (for the New page; Ravi, 2026-12-05)
    q = POOL_Q.replace("popularTitles(country:US,first:$n,after:$a,sortBy:$s,filter:$f)", "newTitles(country:US,first:$n,after:$a,date:$d,filter:$f)") \
              .replace("$s:PopularTitlesSorting!,", "$d:Date!,").replace("edges{node{id content", "edges{node{... on Movie{id content").replace("imdbVotes}}}}}}", "imdbVotes}}}}}}}")
    f = {"objectTypes": ["MOVIE"], "packages": allp, "excludeGenres": ["doc", "rly"], "tomatoMeter": {"min": MORE_RT}, "imdbVotes": {"min": MORE_VOTES}}
    for back in range(30):
        day = (datetime.date.today() - datetime.timedelta(days=back)).isoformat()
        after, i = None, 0
        for _ in range(3):
            d = ((post(q, {"f": f, "d": day, "a": after, "n": 100}).get("data") or {}).get("newTitles")) or {}
            for e in d.get("edges") or []:
                nd, i = e.get("node") or {}, i + 1
                c = nd.get("content") or {}
                if not nd.get("id") or (c.get("runtime") or 0) < MORE_MIN_RUNTIME:
                    continue
                pool.setdefault(nd["id"], {"pop": 6000 + back * 100 + i, "v": int((c.get("scoring") or {}).get("imdbVotes") or 0)})
            after = (d.get("pageInfo") or {}).get("endCursor")
            if not (d.get("pageInfo") or {}).get("hasNextPage"):
                break
    print(f"tv: more movies pool {len(pool)} films", file=sys.stderr)
    return pool


def nodes(ids):
    """{jw id: node} for many ids, 20 per request."""
    out, ids = {}, list(ids)
    chunks = [ids[i:i + 20] for i in range(0, len(ids), 20)]

    def one(chunk):
        q = "{" + " ".join(f'n{i}:node(id:"{j}"){{... on Movie{{{FIELDS}}}}}' for i, j in enumerate(chunk)) + "}"
        d = (post(q).get("data") or {})
        return {chunk[i]: d.get(f"n{i}") for i in range(len(chunk)) if d.get(f"n{i}")}
    with ThreadPoolExecutor(max_workers=2) as ex:
        for r in ex.map(one, chunks):
            out.update(r)
    return out


def rt_ids(tmdbs):
    """{tmdb id: Rotten Tomatoes path like "m/anora"} from Wikidata."""
    out, ids = {}, sorted({str(t) for t in tmdbs if t})
    for i in range(0, len(ids), 150):
        q = "SELECT ?t ?rt WHERE { VALUES ?t {" + " ".join(f'"{t}"' for t in ids[i:i + 150]) + "} ?i wdt:P4947 ?t; wdt:P1258 ?rt }"
        try:
            req = urllib.request.Request("https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": q}),
                                         headers={"accept": "application/sparql-results+json", "user-agent": "oscars-watch/1.0"})
            for b in json.load(urllib.request.urlopen(req, timeout=60))["results"]["bindings"]:
                out.setdefault(b["t"]["value"], b["rt"]["value"])
        except Exception as e:
            print("tv: wikidata failed:", e, file=sys.stderr)
    return out


def rt_scores(path, title=None):
    """Tomatometer for all critics and for top critics from a Rotten Tomatoes page: {"id", "c", "cf", "t"} or None."""
    try:
        req = urllib.request.Request("https://www.rottentomatoes.com/" + path, headers={"user-agent": "Mozilla/5.0"})
        h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    except Exception:
        return None
    if title:   # a guessed address: make sure it is this film
        t = re.search(r'<meta property="og:title" content="([^"]*)"', h)
        if not t or norm(t.group(1)) != norm(title):
            return None
    out = {"id": path}
    for key, k in (("criticsScore", "c"), ("criticsTop", "t")):
        blk = re.search(r'"' + key + r'":\{([^}]*)\}', h)
        if blk:
            sp = re.search(r'"scorePercent":"(\d+)%"', blk.group(1))
            if sp:
                out[k] = int(sp.group(1))
                if k == "c" and '"certified":true' in blk.group(1):
                    out["cf"] = True
    return out


def add_rt(films, info, cache, today):
    """Adds rt (all critics), rtt (top critics) and fresh to each film. Re-checks this year's films daily, past films weekly."""
    need = []
    for f in films:
        n = info.get(f.get("jw"))
        if not n:
            continue
        c = cache.get("rt:" + f["jw"]) or {}
        age = (today - datetime.date.fromisoformat(c["at"])).days if c.get("at") else 999
        if age >= (1 if f.get("race") else 7):
            need.append(f)
    tm = {f["jw"]: str(((info[f["jw"]].get("content") or {}).get("externalIds") or {}).get("tmdbId") or "") for f in need}
    ids = rt_ids(tm.values())

    def one(f):
        old = cache.get("rt:" + f["jw"]) or {}
        path = old.get("id") or ids.get(tm[f["jw"]])
        if path:
            return f, rt_scores(path)
        ct = info[f["jw"]].get("content") or {}
        slug = re.sub(r"[^a-z0-9]+", "_", (ct.get("title") or f["title"]).lower().replace("&", "and").replace("'", "")).strip("_")
        for guess in (f"m/{slug}", f"m/{slug}_{ct.get('originalReleaseYear')}"):
            r = rt_scores(guess, ct.get("title") or f["title"])
            if r:
                return f, r
        return f, None
    with ThreadPoolExecutor(max_workers=6) as ex:
        for f, r in ex.map(one, need):
            if r:
                cache["rt:" + f["jw"]] = dict(r, at=today.isoformat())
            elif "rt:" + f["jw"] in cache:
                cache["rt:" + f["jw"]]["at"] = today.isoformat()
            else:
                cache["rt:" + f["jw"]] = {"at": today.isoformat()}
    print(f"tv: Rotten Tomatoes checked {len(need)} films", file=sys.stderr)


PHOTO_YEARS = (2027, 2026)   # cast photos: a first try on the two newest Oscar years



TRAILER_PREFIX = {"marvel", "studios", "s", "disney", "pixar", "and", "the", "official", "dreamworks", "netflix", "a24", "new", "hbo", "max", "amazon", "apple", "focus", "features", "trailer", "teaser"}


def trailer_for(vtitle, title, year):
    """Is this YouTube video title a trailer for this film? Checked on every clip, because a loose match put the
    Finnish trailer for Project Hail Mary ("Operaatio Ave Maria") behind the Ave Maria short (Ravi, 2026-12-03).
    The film's title has to be there with nothing before it but a studio name, no other film's number after it,
    no year more than a year off, and no fan-made concepts or TV series."""
    n, want = norm(vtitle), norm(re.split(r" or \(|: | - ", title)[0])
    if not want or f" {want} " not in f" {n} ":
        return False
    if re.search(r"concept|fan made|fanmade|tv series|syfy|reaction|review|explained", n):
        return False
    pre, post = n[:f" {n} ".index(f" {want} ")].split(), n[f" {n} ".index(f" {want} ") + len(want):].split()
    if any(w not in TRAILER_PREFIX and not w.isdigit() for w in pre):
        return False
    if post and post[0].isdigit() and len(post[0]) <= 2 and not want.split()[-1].isdigit():
        return False   # "K-Pop Demon Hunters 2": the sequel
    ys = [int(y) for y in re.findall(r"\b(19[2-9]\d|20[0-4]\d)\b", vtitle) if y not in want.split()]
    return not (year and ys and all(abs(y - int(year)) > 2 for y in ys))


def youtube_search(title, year):
    """First YouTube result that is a trailer for this title (the trailer plays inside the TV page, never in the YouTube app)."""
    u = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(f"{title} {year or ''} official trailer")
    try:
        h = urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": "Mozilla/5.0", "accept-language": "en-US"}), timeout=20).read().decode("utf-8", "replace")
    except Exception:
        return False
    want = norm(re.split(r" or \(|: | - ", title)[0])
    for vid, name in re.findall(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"(.*?)"', h)[:5]:
        n = norm(name.encode().decode("unicode_escape", "ignore") if "\\u" in name else name)
        if "trailer" in n and trailer_for(name, title, year) and embeddable(vid):
            return vid
    return None


def video_title(vid):
    try:
        return json.load(urllib.request.urlopen(urllib.request.Request("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}"),
                                                                       headers={"user-agent": "Mozilla/5.0"}), timeout=15)).get("title") or ""
    except Exception:
        return ""


def embeddable(vid, need_word=False):
    """A trailer we can play inside the page. Studios can block embedding (oEmbed answers 401/403); "YouTube Movies"
    uploads are the paid film itself ("This video requires payment"), and full features or clips aren't trailers.
    need_word: the video's title must say trailer or teaser (Wikidata's ids are often the paid film)."""
    try:
        r = json.load(urllib.request.urlopen(urllib.request.Request("https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}"),
                                                                    headers={"user-agent": "Mozilla/5.0"}), timeout=15))
    except urllib.error.HTTPError as e:
        return e.code not in (401, 403, 404)
    except Exception:
        return True
    title = (r.get("title") or "").lower()
    if (r.get("author_name") or "") == "YouTube Movies" or "full feature" in title or "full movie" in title:
        return False
    return not need_word or "trailer" in title or "teaser" in title


def trailers(films, info, cache, today, budget=500):
    """{film id: YouTube id}: Wikidata's trailer when it has one, else a YouTube search. Kept in tv_cache.json; misses retry after 30 days."""
    def tmdb(f):
        return str(((info.get(f.get("jw")) or {}).get("content") or {}).get("externalIds", {}).get("tmdbId") or "")
    todo = []
    for f in films:
        c = cache.get("yt:" + f["id"])
        if not info.get(f.get("jw")):
            continue
        if c is None or (c.get("v") is None and (today - datetime.date.fromisoformat(c["at"])).days > 30):
            todo.append(f)
    todo = todo[:budget]
    if todo:
        ids = sorted({tmdb(f) for f in todo if tmdb(f)})
        wd = {}
        for i in range(0, len(ids), 200):
            q = "SELECT ?t ?yt WHERE { VALUES ?t {%s} ?f wdt:P4947 ?t ; wdt:P1651 ?yt }" % " ".join(f'"{x}"' for x in ids[i:i + 200])
            try:
                r = json.load(urllib.request.urlopen(urllib.request.Request("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q),
                                                                            headers={"user-agent": "oscars-watch-tv/1.0"}), timeout=60))
                for b in r["results"]["bindings"]:
                    wd.setdefault(b["t"]["value"], b["yt"]["value"])
            except Exception as e:
                print("tv: wikidata trailers failed:", e, file=sys.stderr)

        def one(f):
            v = wd.get(tmdb(f))
            c = (info[f["jw"]].get("content") or {})
            if v and embeddable(v, need_word=True) and trailer_for(video_title(v), c.get("title") or f["title"], c.get("originalReleaseYear")):
                return f, v
            c = (info[f["jw"]].get("content") or {})
            time.sleep(0.4)
            return f, youtube_search(c.get("title") or f["title"], c.get("originalReleaseYear"))
        with ThreadPoolExecutor(max_workers=3) as ex:
            for f, v in ex.map(one, todo):
                if v is not False:
                    cache["yt:" + f["id"]] = {"v": v, "at": today.isoformat()}
        print(f"tv: trailers looked up for {len(todo)} films", file=sys.stderr)
    return {f["id"]: (cache.get("yt:" + f["id"]) or {}).get("v") for f in films}


def cast_photos(tmdbs):
    """{tmdb id: {actor name: photo URL}} from Wikidata (cast members with a Commons picture)."""
    out, ids = {}, sorted({str(t) for t in tmdbs if t})
    for i in range(0, len(ids), 60):
        q = ("SELECT ?t ?name ?img WHERE { VALUES ?t {" + " ".join(f'"{t}"' for t in ids[i:i + 60]) +
             '} ?f wdt:P4947 ?t; wdt:P161 ?a. ?a wdt:P18 ?img; rdfs:label ?name. FILTER(lang(?name)="en") }')
        try:
            req = urllib.request.Request("https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": q}),
                                         headers={"accept": "application/sparql-results+json", "user-agent": "oscars-watch/1.0"})
            for b in json.load(urllib.request.urlopen(req, timeout=90))["results"]["bindings"]:
                url = b["img"]["value"].replace("http://", "https://") + "?width=240"
                out.setdefault(b["t"]["value"], {}).setdefault(norm(b["name"]["value"]), url)
        except Exception as e:
            print("tv: cast photos failed:", e, file=sys.stderr)
    return out


def cast_list(credits, photos):
    """Top-billed actors: names only, or {n: name, c: character, p: photo} when photos are on for this film."""
    actors = [x for x in credits if x.get("role") == "ACTOR"]
    if photos is None:
        return [x["name"] for x in actors[:5]]
    return [{k: v for k, v in {"n": x["name"], "c": x.get("characterName"), "p": photos.get(norm(x["name"]))}.items() if v} for x in actors[:8]]


def img(path, profile):
    return ("https://images.justwatch.com" + path.replace("{profile}", profile).replace("{format}", "jpg")) if path else None



# ---------- Android TV home screen rows ----------
# The app builds whatever rows are listed here (in this order), keeps the films on the family's services,
# shows up to 30 per row and skips a film already shown in an earlier row. Changing rows needs no reinstall.
ATL = {"Best Picture", "Best Director", "Best Actor", "Best Actress", "Best Supporting Actor", "Best Supporting Actress",
       "Best Original Screenplay", "Best Adapted Screenplay"}


def acclaim(f):
    n = f.get("noms") or []
    return 3 * len(ATL & set(n)) + len(n) + 2 * len(f.get("wins") or []) + max(0, (f.get("rt") or 0) - 85) / 2


def favorite(f):
    """Oscar favorites: a past feature that wasn't up for Best Picture but was loved or showered with nominations."""
    n = f.get("noms") or []
    if not n or "Best Picture" in n or f.get("kind") == "short":
        return False
    atl, rt = len(ATL & set(n)), f.get("rt") or 0
    if rt and rt < 75:
        return False
    return (rt >= 90 and atl >= 1) or len(n) >= 4 or atl >= 2 or (rt >= 95 and len(n) >= 2)


def channels(films, more, year, today=None):
    """The app's rows on the Android TV home screen (Ravi, 2026-12-07: just three): Popular on streaming,
    Leaving streaming soon (within a month, soonest first) and This year's Oscars (the race, likeliest first).
    The app keeps each film to its first row and to the services you have."""
    today = today or datetime.date.today()
    def top_nom(f):
        r = f.get("race") or []
        return r[0].get("nom", 0) if r else 0
    good = [f for f in films + more if not f.get("po") and not f.get("mx")]   # 80%+ only, as on the app's pages
    pop = sorted((f for f in good if f.get("pop")), key=lambda f: f["pop"])
    def ends(f):
        d = []
        for o in (f.get("offers") or {}).values():
            try:
                e = datetime.date.fromisoformat(str(o.get("end"))[:10])
            except Exception:
                continue
            if 0 <= (e - today).days <= 31:
                d.append(e)
        return min(d) if d else None
    lv = sorted((f for f in good if ends(f)), key=ends)
    race = sorted((f for f in films if f.get("race")), key=lambda f: -top_nom(f))
    rows = [("popular", "Popular on streaming", pop), ("leaving", "Leaving streaming soon", lv), ("race", "This year's Oscars", race)]
    return [{"key": k, "name": n, "films": [f["id"] for f in fs]} for k, n, fs in rows]


def title_logos(films, cache, today, budget=150):
    """{tmdb id: logo URL}: each film's title logo from TMDB (English, else no-language), for the full-screen movie
    page (Ravi, 2026-12-03). Needs TMDB_API_KEY; kept in tv_cache.json as logo:<tmdb>, misses re-checked monthly."""
    key = os.environ.get("TMDB_API_KEY", "").strip()
    ids = sorted({f["tmdb"] for f in films if f.get("tmdb")})
    if key:
        auth = {"Authorization": f"Bearer {key}"} if len(key) > 40 else {}
        todo = [t for t in ids if "logo:" + t not in cache or (not cache["logo:" + t].get("v") and
                (today - datetime.date.fromisoformat(cache["logo:" + t]["at"])).days > 30)][:budget]

        def one(t):
            u = f"https://api.themoviedb.org/3/movie/{t}/images?include_image_language=en,null" + ("" if auth else f"&api_key={key}")
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
            except Exception:
                return t, False
            logos = sorted(d.get("logos") or [], key=lambda x: (x.get("iso_639_1") != "en", -(x.get("vote_average") or 0)))
            return t, ("https://image.tmdb.org/t/p/w500" + logos[0]["file_path"]) if logos else None
        with ThreadPoolExecutor(max_workers=4) as ex:
            for t, v in ex.map(one, todo):
                if v is not False:
                    cache["logo:" + t] = {"v": v, "at": today.isoformat()}
        if todo:
            print(f"tv: title logos looked up for {len(todo)} films", file=sys.stderr)
    return {t: (cache.get("logo:" + t) or {}).get("v") for t in ids}


def framed_backdrops(films, cache, today, budget=150):
    """{tmdb id: backdrop URL}: of each film's textless TMDB backdrops, the one whose left side is quiet and whose subject
    sits to the right, since the film page puts its title and text on the left (Ravi liked Sound of Metal, not Dune;
    2026-12-03). Scored on small copies: picture detail on the right minus detail on the left, a bright left side
    counts against it, TMDB votes break ties. Kept in tv_cache.json as bd:<tmdb>, re-checked every 60 days."""
    key = os.environ.get("TMDB_API_KEY", "").strip()
    ids = sorted({f["tmdb"] for f in films if f.get("tmdb")})
    try:
        from PIL import Image, ImageFilter, ImageStat
    except Exception:
        Image = None
    if key and Image:
        auth = {"Authorization": f"Bearer {key}"} if len(key) > 40 else {}
        todo = [t for t in ids if "bd:" + t not in cache or (today - datetime.date.fromisoformat(cache["bd:" + t]["at"])).days > 60][:budget]

        def score(path, vote):
            try:
                im = Image.open(io.BytesIO(urllib.request.urlopen("https://image.tmdb.org/t/p/w300" + path, timeout=20).read())).convert("L")
            except Exception:
                return None
            w, h = im.size
            ed = im.filter(ImageFilter.FIND_EDGES)
            el = ImageStat.Stat(ed.crop((0, 0, int(w * .42), h))).mean[0]
            er = ImageStat.Stat(ed.crop((int(w * .45), 0, w, h))).mean[0]
            lum = ImageStat.Stat(im.crop((0, 0, int(w * .42), h))).mean[0] / 255
            return (er - el) / (er + el + 1) + .02 * (vote or 0) - .6 * max(0, lum - .5)

        def one(t):
            u = f"https://api.themoviedb.org/3/movie/{t}/images?include_image_language=null" + ("" if auth else f"&api_key={key}")
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
            except Exception:
                return t, False
            bds = [b for b in d.get("backdrops") or [] if (b.get("aspect_ratio") or 0) > 1.6 and (b.get("width") or 0) >= 1280]
            bds = sorted(bds, key=lambda b: -(b.get("vote_average") or 0))[:6]
            best = max(((score(b["file_path"], b.get("vote_average")), b["file_path"]) for b in bds), key=lambda x: x[0] if x[0] is not None else -9, default=(None, None))
            return t, best[1] if best[0] is not None else None
        with ThreadPoolExecutor(max_workers=6) as ex:
            for t, v in ex.map(one, todo):
                if v is not False:
                    cache["bd:" + t] = {"v": v, "at": today.isoformat()}
        if todo:
            print(f"tv: backdrops framed for {len(todo)} films", file=sys.stderr)
    return {t: "https://image.tmdb.org/t/p/original" + cache["bd:" + t]["v"] for t in ids if (cache.get("bd:" + t) or {}).get("v")}


def subject_x(films, cache, budget=300):
    """Where the subject sits across each film's backdrop (0 = left edge, 1 = right), so the film page can slide a
    centered subject out from under the title and text (Ravi, 2026-12-03: Paul in Dune was hidden behind the text).
    The largest face OpenCV finds, else the centre of a spectral-residual saliency map. No OpenCV installed: skipped.
    Cached in tv_cache.json as bx:<image path>; backdrops rarely change, so no re-check."""
    try:
        import cv2
        import numpy as np
        cv2.CascadeClassifier
    except Exception:
        return
    import threading
    tl = threading.local()   # OpenCV's face finders can't be shared between threads

    def cascades():
        if not hasattr(tl, "c"):
            tl.c = [cv2.CascadeClassifier(cv2.data.haarcascades + n) for n in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml")]
        return tl.c

    def key(u):
        return "bx:" + u.split("/")[-1]

    def small(u):
        return u.replace("/original/", "/w780/").replace("/w1280/", "/w780/").replace("/s1920/", "/s1440/")

    def one(u):
        try:
            a = np.frombuffer(urllib.request.urlopen(urllib.request.Request(small(u), headers={"User-Agent": "Mozilla/5.0 (OscarsWatch TV)"}), timeout=20).read(), np.uint8)
            im = cv2.imdecode(a, cv2.IMREAD_GRAYSCALE)
        except Exception:
            return u, None
        if im is None:
            return u, None
        h, w = im.shape
        g = cv2.equalizeHist(im)
        faces = []
        casc = cascades()
        for c, flip in ((casc[0], 0), (casc[1], 0), (casc[1], 1)):
            gg = cv2.flip(g, 1) if flip else g
            for (x, y, fw, fh) in c.detectMultiScale(gg, 1.1, 6, minSize=(int(h * .07), int(h * .07))):
                faces.append((fh, (w - x - fw / 2) if flip else (x + fw / 2)))
        if faces:
            return u, round(max(faces)[1] / w, 3)
        sm = cv2.resize(g, (128, 72)).astype(np.float32)
        F = np.fft.fft2(sm)
        A = np.log(np.abs(F) + 1e-6)
        m = np.abs(np.fft.ifft2(np.exp(A - cv2.blur(A, (3, 3)) + 1j * np.angle(F)))) ** 2
        col = cv2.GaussianBlur(m, (0, 0), 3).sum(0)
        return u, round(float((col / col.sum() * (np.arange(128) + .5) / 128).sum()), 3)

    todo = list(dict.fromkeys(f["backdrop"] for f in films if f.get("backdrop") and key(f["backdrop"]) not in cache))[:budget]
    with ThreadPoolExecutor(max_workers=6) as ex:
        for u, v in ex.map(one, todo):
            if v is not None:
                cache[key(u)] = v
    if todo:
        print(f"tv: found the subject in {len(todo)} backdrops", file=sys.stderr)
    for f in films:
        if f.get("backdrop") and key(f["backdrop"]) in cache:
            f["bx"] = cache[key(f["backdrop"])]


def poster_picks(films):
    """Posters Ravi's eye would pick: where the usual poster carries actor names, studio logos, laurels or dates, a cleaner
    TMDB poster chosen by hand (poster_picks.json, tmdb id -> file path; Ravi, 2026-12-03). TMDB images need no key."""
    try:
        picks = json.load(open(os.path.join(HERE, "poster_picks.json")))
    except Exception:
        return
    key = os.environ.get("TMDB_API_KEY", "").strip()
    for f in films:
        p = picks.get(str(f.get("tmdb") or ""))
        if p and p.get("poster"):
            f["poster"] = "https://image.tmdb.org/t/p/w780" + p["poster"]
        elif p and p.get("lang") and key:   # the poster in the film's own language, so it matches the title the app uses
            t, auth = str(f["tmdb"]), ({"Authorization": f"Bearer {key}"} if len(key) > 40 else {})
            u = f"https://api.themoviedb.org/3/movie/{t}/images?include_image_language={p['lang']}" + ("" if auth else f"&api_key={key}")
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
                ps = sorted([x for x in d.get("posters") or [] if x.get("iso_639_1") == p["lang"]], key=lambda x: -(x.get("vote_average") or 0))
                if ps:
                    f["poster"] = "https://image.tmdb.org/t/p/w780" + ps[0]["file_path"]
            except Exception as e:
                print(f"tv: poster pick for {t} failed: {e}", file=sys.stderr)


# Wikidata's film genres, folded into the TV app's genre names. Stricter than JustWatch's tags, which call Marshall
# (a courtroom drama) an action comedy (Ravi's dad, 2026-12-03).
GENRE_WORDS = [
    ("Animation", ("animated", "animation")),
    ("Documentary", ("documentary",)),
    ("Dark comedy", ("black comedy", "satir")),
    ("Dramedy", ("comedy drama", "comedy-drama", "tragicomedy")),
    ("Drama", ("drama", "melodrama")),
    ("Action", ("action", "superhero", "martial arts", "spy film", "swashbuckler", "heist")),
    ("Thriller", ("thriller", "suspense", "mystery", "neo-noir", "conspiracy")),
    ("Crime", ("crime", "gangster", "heist", "neo-noir", "film noir", "legal drama", "trial film")),
    ("Sci-Fi", ("science fiction", "dystopian", "cyberpunk", "space opera", "time-travel", "post-apocalyptic", "apocalyptic")),
    ("Fantasy", ("fantasy", "fairy tale", "sword and sorcery")),
    ("History", ("historical", "period drama", "biographical", "docudrama", "epic film")),
    ("War", ("war film", "anti-war")),
    ("Music", ("musical", "music film", "concert film", "jukebox")),
    ("Romance", ("romance", "romantic")),
    ("Family", ("family film", "children's film")),
    ("Horror", ("horror", "zombie", "slasher")),
    ("Sport", ("sport", "boxing", "baseball", "basketball", "football")),
]


def strict_genres(films, cache, today):
    """Each film's genres from Wikidata (P136 via its TMDB id), cached as wg:<tmdb> for 90 days, set as f["gs"].
    Comedy means a straight comedy; dark comedies and comedy-dramas are rows of their own. Animated films are never
    filed under the comedies, and documentaries keep only Documentary, Music, Sport and History. Films Wikidata
    doesn't know keep JustWatch's genres."""
    ids = sorted({f["tmdb"] for f in films if f.get("tmdb")})
    todo = [t for t in ids if "wg:" + t not in cache or (today - datetime.date.fromisoformat(cache["wg:" + t]["at"])).days > 90]
    for i in range(0, len(todo), 200):
        part = todo[i:i + 200]
        q = 'SELECT ?t ?gl WHERE { VALUES ?t {%s} ?f wdt:P4947 ?t ; wdt:P136 ?g . ?g rdfs:label ?gl FILTER(lang(?gl)="en") }' % " ".join(f'"{x}"' for x in part)
        try:
            r = json.load(urllib.request.urlopen(urllib.request.Request("https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q),
                                                                        headers={"user-agent": "oscars-watch-tv/1.0"}), timeout=60))
        except Exception as e:
            print("tv: wikidata genres failed:", e, file=sys.stderr)
            continue
        got = {}
        for b in r["results"]["bindings"]:
            got.setdefault(b["t"]["value"], []).append(b["gl"]["value"].lower())
        for t in part:
            cache["wg:" + t] = {"v": sorted(set(got.get(t, []))), "at": today.isoformat()}
    for f in films:
        labels = (cache.get("wg:" + str(f.get("tmdb") or "")) or {}).get("v") or []
        if not labels:   # Wikidata doesn't know it: JustWatch's genres, but still no animated "comedies"
            jw = f.get("genres") or []
            f["gs"] = [g for g in jw if not ("Animation" in jw and g == "Comedy")]
            continue
        gs = [g for g, words in GENRE_WORDS if any(w in l for l in labels for w in words)]
        # Comedy only for out-and-out comedies; dark comedies and comedy-dramas get their own rows (Ravi's dad, 2026-12-03)
        if any(("comedy film" in l and "black" not in l) or l in ("comedy", "musical comedy", "parody film", "romantic comedy", "farce") for l in labels):
            gs.insert(0, "Comedy")
        if "Animation" in (f.get("genres") or []) and "Animation" not in gs:
            gs.insert(0, "Animation")
        if "Documentary" in (f.get("genres") or []) or "Documentary" in gs:
            gs = ["Documentary"] + [g for g in gs if g in ("Music", "Sport", "History")]
        if "Animation" in gs:   # cartoons can be funny, but they live in Animation
            gs = [g for g in gs if g not in ("Comedy", "Dark comedy", "Dramedy")]
        jw = f.get("genres") or []
        f["gs"] = gs or [g for g in jw if not ("Animation" in jw and g == "Comedy")]


IMDB = "https://caching.graphql.imdb.com/"


def imdb_plots(films, cache, today):
    """Spoiler-free loglines (Ravi, 2026-12-05: JustWatch's descriptions, from TMDB, can give away half the film):
    IMDb's one-line plot outline for each film, 100 per request, cached as plot:<imdb id> for 60 days. Films IMDb
    has no outline for keep the old description."""
    ids = sorted({f["imdb"] for f in films if f.get("imdb")})
    todo = [i for i in ids if "plot:" + i not in cache or (today - datetime.date.fromisoformat(cache["plot:" + i]["at"])).days > 60]
    for k in range(0, len(todo), 100):
        part = todo[k:k + 100]
        q = "query P($ids:[ID!]!){titles(ids:$ids){id plot{plotText{plainText}}}}"
        try:
            req = urllib.request.Request(IMDB, data=json.dumps({"query": q, "variables": {"ids": part}}).encode(),
                                         headers={"content-type": "application/json", "x-imdb-client-name": "imdb-web-next-localized", "user-agent": "Mozilla/5.0"})
            got = {t["id"]: (((t.get("plot") or {}).get("plotText") or {}).get("plainText")) for t in (json.load(urllib.request.urlopen(req, timeout=40)).get("data") or {}).get("titles") or [] if t}
        except Exception as e:
            print("tv: imdb plots failed:", e, file=sys.stderr)
            break
        for i in part:
            cache["plot:" + i] = {"v": got.get(i), "at": today.isoformat()}
    n = 0
    for f in films:
        v = (cache.get("plot:" + (f.get("imdb") or "")) or {}).get("v")
        if v and len(v) > 25:
            f["desc"], n = v.strip(), n + 1
    print(f"tv: IMDb loglines for {n} of {len(films)} films ({len(todo)} looked up)", file=sys.stderr)


VID_ORDER = ["Trailer", "Teaser", "Featurette", "Behind the Scenes", "Clip", "Bloopers"]


def film_videos(films, cache, today, budget=250):
    """A film's other videos for the Trailer button (Ravi, 2026-12-05): trailers, teasers, featurettes, behind the
    scenes. TMDB's list of each film's YouTube videos when TMDB_API_KEY is set (official ones first, 8 at most); without
    a key, a YouTube search stands in. Cached as vids:<tmdb> for 30 days; search results are replaced once TMDB can answer."""
    key = os.environ.get("TMDB_API_KEY", "").strip()
    auth = {"Authorization": f"Bearer {key}"} if len(key) > 40 else {}
    by = {f["tmdb"]: f for f in films if f.get("tmdb")}
    old = lambda t: (today - datetime.date.fromisoformat(cache["vids:" + t]["at"])).days > 30
    todo = [t for t in by if "vids:" + t not in cache or old(t) or (key and cache["vids:" + t].get("src") == "yt")]
    todo.sort(key=lambda t: (by[t].get("pop") or 0) if by[t].get("more") else -1)   # Oscar films, then the most popular
    todo = todo[:budget]

    def tmdb(t):
        u = f"https://api.themoviedb.org/3/movie/{t}/videos?language=en-US" + ("" if auth else f"&api_key={key}")
        try:
            d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
        except Exception:
            return t, False
        vs = [v for v in d.get("results") or [] if v.get("site") == "YouTube" and v.get("type") in VID_ORDER and v.get("key")]
        vs.sort(key=lambda v: (VID_ORDER.index(v["type"]), not v.get("official"), v.get("published_at") or ""))
        return t, [{"k": v["type"], "n": (v.get("name") or v["type"])[:70], "v": v["key"]} for v in vs[:8]]

    def search(t):
        f = by[t]
        out, seen = [], set()
        for extra in ("official trailer", "featurette behind the scenes"):
            u = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(f"{f['title']} {f.get('year') or ''} {extra}")
            try:
                h = urllib.request.urlopen(urllib.request.Request(u, headers={"user-agent": "Mozilla/5.0", "accept-language": "en-US"}), timeout=20).read().decode("utf-8", "replace")
            except Exception:
                return t, False
            for vid, name in re.findall(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"(.*?)"', h)[:8]:
                try:
                    name = json.loads('"' + name + '"') if "\\" in name else name
                except Exception:
                    continue
                n = norm(name)
                kind = next((k for k, w in (("Teaser", "teaser"), ("Trailer", "trailer"), ("Featurette", "featurette"), ("Behind the Scenes", "behind the scenes"),
                                            ("Behind the Scenes", "making of"), ("Clip", "clip")) if w in n), None)
                if not kind or vid in seen or not trailer_for(name, f["title"], f.get("year")) or re.search(r"\b(reaction|review|explained|ending|recap)\b", n):
                    continue
                seen.add(vid)
                out.append({"k": kind, "n": name[:70], "v": vid})
            time.sleep(0.3)
        # the studio's own uploads read cleanest: no dubbed or subtitled versions, no re-uploads with cast lists, at most
        # two trailers and one teaser
        foreign = r"\b(hindi|tamil|telugu|italiano|ufficiale|espa\u00f1ol|subtitulado|doblado|latino|deutsch|fran\u00e7ais|vf|vostfr|legendado|dublado|castellano|zee)\b"
        out = [v for v in out if not re.search(foreign, v["n"].lower())]
        out.sort(key=lambda v: (VID_ORDER.index(v["k"]), "official" not in v["n"].lower(), len(v["n"])))
        keep, per = [], {}
        for v in out:
            per[v["k"]] = per.get(v["k"], 0) + 1
            if per[v["k"]] <= {"Trailer": 2, "Teaser": 1}.get(v["k"], 2):
                keep.append(v)
        return t, keep[:6]
    with ThreadPoolExecutor(max_workers=4 if key else 2) as ex:
        for t, v in ex.map(tmdb if key else search, todo):
            if v is not False:
                cache["vids:" + t] = {"v": v, "at": today.isoformat(), **({} if key else {"src": "yt"})}
    if todo:
        print(f"tv: videos looked up for {len(todo)} films", file=sys.stderr)
    for t, f in by.items():
        vs = (cache.get("vids:" + t) or {}).get("v") or []
        if f.get("yt") and not any(v["v"] == f["yt"] for v in vs):
            vs = [{"k": "Trailer", "n": "Main trailer", "v": f["yt"]}] + vs
        if len(vs) > 1:
            f["vids"] = vs[:8]

WD = "https://query.wikidata.org/sparql"
OSCAR_NAME = {"Best Original Score": "Best Score", "Best Original Song": "Best Song", "Best Foreign Language Film": "Best International Film",
              "Best International Feature Film": "Best International Film", "Best Art Direction": "Best Production Design",
              "Best Makeup": "Best Makeup and Hairstyling", "Best Documentary Feature Film": "Best Documentary Feature",
              "Best Animated Feature Film": "Best Animated Feature", "Best Sound Effects Editing": "Best Sound Editing",
              "Best Original Musical or Comedy Score": "Best Score", "Best Original Dramatic Score": "Best Score",
              "Best Writing (Adapted Screenplay)": "Best Adapted Screenplay", "Best Writing (Original Screenplay)": "Best Original Screenplay",
              "Best Effects, Visual Effects": "Best Visual Effects", "Best Film": "Best Picture",
              "Best Writing, Original Screenplay": "Best Original Screenplay", "Best Writing, Adapted Screenplay": "Best Adapted Screenplay",
              "Best Original Score, no Musical": "Best Score", "Best Original Dramatic or Comedy Score": "Best Score", "Best Art Direction, Color": "Best Production Design",
              "Best Art Direction, Black and White": "Best Production Design", "Best Cinematography, Color": "Best Cinematography",
              "Best Cinematography, Black-and-White": "Best Cinematography", "Best Costume Design, Color": "Best Costume Design",
              "Best Costume Design, Black-and-White": "Best Costume Design", "Best Special Effects": "Best Visual Effects"}


def _wd(q):
    r = urllib.request.Request(WD, data=urllib.parse.urlencode({"query": q}).encode(),
                               headers={"Accept": "application/sparql-results+json", "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "oscars-watch-tv/1.0"})
    return json.load(urllib.request.urlopen(r, timeout=90))["results"]["bindings"]


def film_links(films, cache, today):
    """Directors (with a photo), collections and every film's Oscar history, for Watch Good Movies (Ravi, 2026-12-05).
    Wikidata (by TMDB id, cached wl:<tmdb> for 90 days): each film's directors and their Commons photo, and its Academy
    Award nominations and wins, including ones filed on the people (acting, directing) "for" this film, with the
    ceremony's year. With TMDB_API_KEY, TMDB's collection (with its art) and the directors' TMDB portraits too
    (tc:<tmdb>). Without it, collections come from Wikidata's film series (series.py)."""
    ids = sorted({f["tmdb"] for f in films if f.get("tmdb")})
    todo = [t for t in ids if "wl:" + t not in cache or (today - datetime.date.fromisoformat(cache["wl:" + t]["at"])).days > 90]
    def ask(q, tries=3):
        for k in range(tries):
            try:
                return _wd(q)
            except Exception as e:
                if k == tries - 1:
                    print("tv: wikidata links failed:", e, file=sys.stderr)
                    return None
                time.sleep(3 * (k + 1))
    YR = 'OPTIONAL { ?s pq:P805 ?c . ?c wdt:P585 ?cd } OPTIONAL { ?s pq:P585 ?sd } BIND(YEAR(COALESCE(?cd, ?sd)) AS ?y) }'
    names = {}   # award QID -> category ("Best Actress"), or None when it isn't a competitive Oscar
    q = lambda b, k: b[k]["value"].rsplit("/", 1)[-1]
    t0 = time.time()
    for i in range(0, len(todo), 60):
        if time.time() - t0 > 600:   # ten minutes a run at most; the rest fill in on later days
            break
        part = todo[i:i + 60]
        got = {t: {"d": {}, "n": set(), "w": set(), "y": []} for t in part}
        # look the films up by TMDB id first: queries keyed on the items themselves stay fast (string joins time out)
        r0 = ask('SELECT ?t ?f WHERE { VALUES ?t {%s} ?f wdt:P4947 ?t }' % " ".join(f'"{t}"' for t in part))
        if r0 is None:
            continue
        tid = {q(b, "f"): b["t"]["value"] for b in r0}
        if not tid:
            for t in part:
                cache["wl:" + t] = {"at": today.isoformat(), "d": [], "o": None}
            continue
        fv = " ".join("wd:" + x for x in tid)
        r1 = ask('SELECT ?f ?dl ?img WHERE { VALUES ?f {%s} ?f wdt:P57 ?d . ?d rdfs:label ?dl FILTER(lang(?dl)="en") OPTIONAL { ?d wdt:P18 ?img } }' % fv)
        # nominations and wins filed on the film, then on people "for" the film (acting, directing)
        r2 = ask(('SELECT ?f ?k ?a ?y WHERE { VALUES ?f {%s} { ?f p:P1411 ?s . ?s ps:P1411 ?a . BIND("n" AS ?k) } UNION { ?f p:P166 ?s . ?s ps:P166 ?a . BIND("w" AS ?k) } ' + YR) % fv)
        r3 = ask(('SELECT ?f ?k ?a ?y WHERE { VALUES ?f {%s} { ?s pq:P1686 ?f . ?x p:P1411 ?s . ?s ps:P1411 ?a . BIND("n" AS ?k) } UNION { ?s pq:P1686 ?f . ?x p:P166 ?s . ?s ps:P166 ?a . BIND("w" AS ?k) } ' + YR) % fv)
        if r1 is None or r2 is None or r3 is None:
            continue
        new = {q(b, "a") for b in r2 + r3} - set(names)
        for j in range(0, len(new), 200):
            chunk = list(new)[j:j + 200]
            r4 = ask('SELECT ?a ?al WHERE { VALUES ?a {%s} ?a rdfs:label ?al FILTER(lang(?al)="en") }' % " ".join("wd:" + x for x in chunk)) or []
            for x in chunk:
                names.setdefault(x, None)
            for b in r4:
                al = b["al"]["value"]
                if al.startswith("Academy Award for Best"):
                    cat = al.replace("Academy Award for ", "")
                    names[q(b, "a")] = OSCAR_NAME.get(cat, cat)
        for b in r1:
            got[tid[q(b, "f")]]["d"].setdefault(b["dl"]["value"], (b.get("img") or {}).get("value"))
        for b in r2 + r3:
            cat = names.get(q(b, "a"))
            if not cat:
                continue
            g = got[tid[q(b, "f")]]
            g[b["k"]["value"]].add(cat)
            if b.get("y"):
                g["y"].append(int(b["y"]["value"]))
        for t, g in got.items():
            y = max(set(g["y"]), key=g["y"].count) if g["y"] else None
            cache["wl:" + t] = {"at": today.isoformat(), "d": [[n, p] for n, p in g["d"].items()],
                                "o": {"n": sorted(g["n"] | g["w"]), "w": sorted(g["w"]), "y": y} if g["n"] or g["w"] else None}
    # TMDB: collections and portraits
    key = os.environ.get("TMDB_API_KEY", "").strip()
    auth = {"Authorization": f"Bearer {key}"} if len(key) > 40 else {}
    if key:
        tt = [t for t in ids if "tc:" + t not in cache or (today - datetime.date.fromisoformat(cache["tc:" + t]["at"])).days > 90][:2500]

        def one(t):
            u = f"https://api.themoviedb.org/3/movie/{t}?append_to_response=credits" + ("" if auth else f"&api_key={key}")
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
            except Exception:
                return t, None
            c = d.get("belongs_to_collection") or None
            dirs = [[x["name"], x.get("profile_path")] for x in (d.get("credits") or {}).get("crew") or [] if x.get("job") == "Director"]
            return t, {"c": c and {k: c.get(k) for k in ("id", "name", "poster_path", "backdrop_path")}, "d": dirs}
        with ThreadPoolExecutor(max_workers=6) as ex:
            for t, v in ex.map(one, tt):
                if v is not None:
                    cache["tc:" + t] = dict(v, at=today.isoformat())
    # Oscar history for films the Oscar lists don't cover (before 2015, or never on them)
    n = 0
    for f in films:
        o = (cache.get("wl:" + str(f.get("tmdb") or "")) or {}).get("o")
        if o and not f.get("noms") and not f.get("race"):
            f["noms"], f["oscar"] = o["n"], o.get("y") or ((f.get("year") or 0) + 1)
            if o["w"]:
                f["wins"] = o["w"]
            n += 1
    # directors with three or more films
    by_dir, photo = {}, {}
    for f in films:
        t = str(f.get("tmdb") or "")
        tc = (cache.get("tc:" + t) or {}).get("d") or []
        wl = (cache.get("wl:" + t) or {}).get("d") or []
        for name, p in tc:
            if p:
                photo.setdefault(name, "https://image.tmdb.org/t/p/w300_and_h300_face" + p)
        for name, p in wl:
            if p:
                photo.setdefault(name, "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(urllib.parse.unquote(p.rsplit("/", 1)[-1])) + "?width=300")
        for name in f.get("director") or []:
            by_dir.setdefault(name, []).append(f)
    dirs = []
    for name, fs in by_dir.items():
        if len(fs) >= 3:
            fs.sort(key=lambda f: -(f.get("year") or 0))
            dirs.append({"name": name, "photo": photo.get(name), "films": [f["id"] for f in fs]})
    dirs.sort(key=lambda d: -len(d["films"]))
    # collections: TMDB's when we have them, else Wikidata's series
    cols = {}
    for f in films:
        c = (cache.get("tc:" + str(f.get("tmdb") or "")) or {}).get("c")
        if c:
            k = "c" + str(c["id"])
            e = cols.setdefault(k, {"id": k, "name": re.sub(r" (Collection|Trilogy)$", lambda m: "" if m.group(1) == "Collection" else m.group(0), c["name"]),
                                    "art": c.get("backdrop_path") and "https://image.tmdb.org/t/p/w1280" + c["backdrop_path"],
                                    "poster": c.get("poster_path") and "https://image.tmdb.org/t/p/w500" + c["poster_path"], "films": []})
            e["films"].append(f)
    # Wikidata's series fill in films TMDB hasn't answered for yet (or every film, without the key)
    if True:
        inc = {f["id"] for e in cols.values() for f in e["films"]}
        try:
            import series
            found = series.lookup(f.get("tmdb") for f in films)
        except Exception as e:
            found = {}
            print("tv: series for collections skipped:", e, file=sys.stderr)
        for f in films:
            if f["id"] in inc or "tc:" + str(f.get("tmdb") or "") in cache:
                continue
            sr = found.get(f.get("tmdb")) or {}
            name = sr.get("name") or sr.get("universe")
            if name:
                cols.setdefault("s:" + name, {"id": "s:" + name, "name": name, "films": []})["films"].append(f)
    # every film in a TMDB collection, streaming or not, so the app can show the whole series with the missing ones
    # dimmed (Ravi, 2026-12-05: "aren't there like 40 James Bond films?"). Cached cc:<id> for 30 days.
    by_tmdb = {str(f.get("tmdb")): f for f in films if f.get("tmdb")}
    if key:
        need = [k[1:] for k in cols if k.startswith("c") and ("cc:" + k[1:] not in cache or (today - datetime.date.fromisoformat(cache["cc:" + k[1:]]["at"])).days > 30)]

        def part(cid):
            u = f"https://api.themoviedb.org/3/collection/{cid}" + ("" if auth else f"?api_key={key}")
            try:
                d = json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json", **auth}), timeout=20))
            except Exception:
                return cid, None
            return cid, [[str(x["id"]), x.get("title"), (x.get("release_date") or "")[:10], x.get("poster_path")] for x in d.get("parts") or []]
        with ThreadPoolExecutor(max_workers=6) as ex:
            for cid, v in ex.map(part, need):
                if v is not None:
                    cache["cc:" + cid] = {"at": today.isoformat(), "p": v}
    out = []
    for e in cols.values():
        fs = sorted(e["films"], key=lambda f: f.get("year") or 0)
        parts = (cache.get("cc:" + e["id"][1:]) or {}).get("p") if e["id"].startswith("c") else None
        if parts:
            parts = sorted((x for x in parts if x[2] or x[0] in by_tmdb), key=lambda x: x[2] or "9999")
            e["parts"] = [{"id": by_tmdb[t]["id"]} if t in by_tmdb else {k: v for k, v in {"t": title, "d": d or None,
                          "p": pp and "https://image.tmdb.org/t/p/w342" + pp}.items() if v} for t, title, d, pp in parts]
            fs = [by_tmdb[t] for t, *_ in parts if t in by_tmdb] + [f for f in fs if str(f.get("tmdb")) not in {x[0] for x in parts}]
        if len(fs) < (1 if len(e.get("parts") or []) >= 2 else 2):
            continue
        e["films"] = [f["id"] for f in fs]
        e["art"] = e.get("art") or next((f.get("backdrop") for f in fs if f.get("backdrop")), None)
        e["n"] = len(fs)
        out.append({k: v for k, v in e.items() if v})
    out.sort(key=lambda e: -sum((x.get("votes") or 0) for x in films if x["id"] in e["films"]) - 1e6 * sum(1 for x in films if x["id"] in e["films"] and x.get("noms")))
    print(f"tv: Oscar history added for {n} films, {len(dirs)} directors, {len(out)} collections", file=sys.stderr)
    return dirs, out


def add_series(films):
    """Sequels and series (series.py, from Wikidata): "Film 2 of 3 in The Godfather series", "Part of the Marvel
    Cinematic Universe", and the first film's id when it is in the app too, for a "Start with" button."""
    try:
        import series
        found = series.lookup(f.get("tmdb") for f in films)
    except Exception as e:
        print("tv: series skipped:", e, file=sys.stderr)
        return
    by_tmdb = {f.get("tmdb"): f["id"] for f in films if f.get("tmdb")}
    for f in films:
        s = found.get(f.get("tmdb"))
        if not s:
            continue
        f["series"] = {k: v for k, v in {"line": s.get("line"), "uline": s.get("uline"), "n": s.get("n"),
                                         "first": s["first"]["title"] if s.get("n", 1) > 1 else None,
                                         "firstYear": s["first"].get("year") if s.get("n", 1) > 1 else None,
                                         "firstId": by_tmdb.get(s["first"]["tmdb"]) if s.get("n", 1) > 1 else None}.items() if v}


PICKS = os.path.join(HERE, "picks.json")


def add_picks(films):
    """Ravi's picks: his Letterboxd 4.5 and 5 star films (builder/picks.json), matched by title and year (Ravi, 2026-12-05)."""
    path = PICKS
    if not os.path.exists(path):
        return
    def key(t):
        t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower().replace("&", "and")
        return re.sub(r"[^a-z0-9]", "", t)
    by = {}
    for f in films:
        by.setdefault(key(f.get("title")), []).append(f)
    n = 0
    for title, year, stars, when in json.load(open(path))["films"]:
        for f in by.get(key(title), []):
            if abs((f.get("year") or 0) - year) <= 1:
                f["pk"], f["pkd"] = stars, when; n += 1
                break
    print(f"tv: {n} of Ravi's picks are in the app", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", required=True, help="site folder from public.py (reads index.html, writes tv/tv.json)")
    ap.add_argument("--quick", action="store_true", help="no JustWatch calls: reuse the saved streaming links (used when only the app changed)")
    ap.add_argument("--weekly", action="store_true", help="ask JustWatch for everything again today")
    a = ap.parse_args()
    h = open(os.path.join(a.site, "index.html")).read()
    i = h.index("const DATA = ") + len("const DATA = ")
    data, _ = json.JSONDecoder().raw_decode(h, i)
    cur_year = max(int(y) for y in data["past"]) + 1
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}

    today = datetime.date.today()
    saved = json.load(gzip.open(NODES, "rt")) if os.path.exists(NODES) else {}
    weekly = (today - datetime.date.fromisoformat(saved.get("at", "2000-01-01"))).days >= JW_EVERY and not (a.quick and saved) or a.weekly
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
        if not weekly:
            todo = [it for it in todo if it["oscar"] >= cur_year - 1 and not (a.quick and saved)]   # other days: only the newest ceremony
        with ThreadPoolExecutor(max_workers=6) as ex:
            for item, jid in zip(todo, ex.map(lambda it: find_jw(it["title"], it["tmdb"], p.get("films_year") or y - 1), todo)):
                if jid is not False:
                    item["jw"] = jid
                    cache[item["id"]] = jid
    pool = saved.get("more") or {}
    if (weekly or not pool) and not a.quick:
        fresh = more_pool()
        if len(fresh) >= 0.8 * len(pool):   # a bad JustWatch day keeps last week's list
            pool = fresh
    oscar_jw = {f["jw"] for f in films if f.get("jw")}
    more = [{"id": "m-" + j, "jw": j, "title": "", "more": p} for j, p in pool.items() if j not in oscar_jw]
    # Ravi's picks (his Letterboxd 4.5 and 5 star films) come in even when they aren't in the pool (Ravi, 2026-12-05)
    picks = json.load(open(PICKS))["films"] if os.path.exists(PICKS) else []
    todo = [x for x in picks if f"pk:{x[0]}|{x[1]}" not in cache] if not a.quick else []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for x, jid in zip(todo, ex.map(lambda x: find_jw(x[0], None, x[1]), todo)):
            if jid is not False:
                cache[f"pk:{x[0]}|{x[1]}"] = jid
    have = oscar_jw | set(pool)
    pick_jw = {cache.get(f"pk:{x[0]}|{x[1]}") for x in picks} - {None}
    for x in picks:
        j = cache.get(f"pk:{x[0]}|{x[1]}")
        if j and j not in have:
            have.add(j)
            more.append({"id": "m-" + j, "jw": j, "title": "", "more": {"pop": 90000, "v": 0, "pk": 1}})
    ids = oscar_jw | {m["jw"] for m in more}
    if weekly:
        info = nodes(ids)
        if info and len(info) >= 0.8 * len(saved.get("nodes") or {}):   # a bad JustWatch day (or no answer at all) keeps last week's answers
            saved = {"at": today.isoformat(), "nodes": info, "more": pool}
        else:
            info = dict(saved.get("nodes") or {}, **info)
            saved["nodes"], saved["more"] = info, pool
    else:
        info = saved.get("nodes") or {}
        new = ids - set(info)
        if new and not a.quick:
            info.update(nodes(new))
            saved["nodes"] = info
        saved["more"] = pool
    print(f"tv: {'weekly JustWatch refresh' if weekly else 'streaming links from ' + saved.get('at', '?')}, {len(info)} films", file=sys.stderr)
    with gzip.open(NODES, "wt") as z:
        json.dump(saved, z, separators=(",", ":"))
    add_rt([m for m in more if m["more"].get("u")], info, cache, today)
    add_rt([f for f in films if f.get("jw") and info.get(f["jw"]) and any(PKG.get((o.get("package") or {}).get("technicalName")) for o in info[f["jw"]].get("offers") or [])],
           info, cache, today)
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    pics = cast_photos(str(((info[f["jw"]].get("content") or {}).get("externalIds") or {}).get("tmdbId") or "")
                       for f in films if f["oscar"] in PHOTO_YEARS and info.get(f.get("jw")))
    yt = trailers(films + more, info, cache, today) if not a.quick else {f["id"]: (cache.get("yt:" + f["id"]) or {}).get("v") for f in films + more}
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    out, more_out, picks_out = [], [], []
    oscar_tmdb = {str(((info.get(f.get("jw")) or {}).get("content") or {}).get("externalIds", {}).get("tmdbId") or "") for f in films} - {""}
    for f in films + more:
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
                offers[svc] = {k: v for k, v in {"tv": o.get("deeplinkURL"), "web": o.get("standardWebURL"), "end": o.get("availableTo"), "new": o.get("dateCreated")}.items() if v}
        if not offers:
            continue
        c = n.get("content") or {}
        cr = c.get("credits") or []
        bd = (c.get("backdrops") or [{}])[0].get("backdropUrl") if c.get("backdrops") else None
        sc = c.get("scoring") or {}
        rt = cache.get("rt:" + f["jw"]) or {}
        if f.get("more"):
            m = f["more"]
            tm = str((c.get("externalIds") or {}).get("tmdbId") or "")
            rtv = sc.get("tomatoMeter") if sc.get("tomatoMeter") is not None else (cache.get("rt:" + f["jw"]) or {}).get("c")
            # a pick that misses the 80% bar shows only on Ravi's picks (po)
            ispk = m.get("pk") or f["jw"] in pick_jw
            po = ispk and ((rtv or 0) < (MIXED_RT if m.get("mx") else MORE_RT) or any(g["shortName"] == "doc" for g in c.get("genres") or []) or (c.get("runtime") or 0) < MORE_MIN_RUNTIME)
            if tm in oscar_tmdb:
                continue
            if ispk:
                pass
            elif (rtv or 0) < (MIXED_RT if m.get("mx") else MORE_RT) or any(g["shortName"] == "doc" for g in c.get("genres") or []) \
                    or (c.get("runtime") or 0) < MORE_MIN_RUNTIME:
                continue
            (picks_out if m.get("pk") or po else more_out).append({k: v for k, v in {
                "id": f["id"], "more": 1, "po": 1 if po else None, "mx": None if po else (1 if m.get("mx") and (rtv or 0) < MORE_RT else None), "pop": m["pop"], "votes": m["v"], "title": c.get("title"), "year": c.get("originalReleaseYear"),
                "kind": "feature", "poster": img(c.get("posterUrl"), "s718"), "backdrop": img(bd, "s1920"),
                "desc": c.get("shortDescription"), "runtime": c.get("runtime"), "rating": c.get("ageCertification"),
                "rt": rtv, "fresh": sc.get("certifiedFresh") or (cache.get("rt:" + f["jw"]) or {}).get("cf") or None,
                "genres": [GENRE.get(g["shortName"], g["shortName"]) for g in (c.get("genres") or [])][:3],
                "director": [x["name"] for x in cr if x.get("role") == "DIRECTOR"][:2], "cast": cast_list(cr, None),
                "offers": offers, "yt": yt.get(f["id"]), "tmdb": tm or None, "imdb": (c.get("externalIds") or {}).get("imdbId"),
            }.items() if v not in (None, [], {})})
            continue
        cats = [r["cat"] for r in f.get("race", [])] or f.get("noms", [])
        kind = "short" if all("Short" in x for x in cats) else "doc" if "Best Documentary Feature" in cats else "feature"
        if kind == "short" and (c.get("runtime") or 0) > 45:
            continue   # a short matched to a feature of the same name (Sing, Skin, Parvaneh as A Man Called Ove)
        out.append({k: v for k, v in {
            "id": f["id"], "oscar": f["oscar"], "title": c.get("title") or f["title"], "year": c.get("originalReleaseYear"),
            "kind": kind, "race": f.get("race"), "noms": f.get("noms"), "wins": f.get("wins") or None,
            "poster": img(c.get("posterUrl"), "s718"), "backdrop": img(bd, "s1920"),
            "desc": c.get("shortDescription"), "runtime": c.get("runtime"), "rating": c.get("ageCertification"),
            "rt": rt.get("c", sc.get("tomatoMeter")), "fresh": (rt.get("cf") if "c" in rt else sc.get("certifiedFresh")) or None, "rtt": rt.get("t"),
            "genres": [GENRE.get(g["shortName"], g["shortName"]) for g in (c.get("genres") or [])][:3],
            "director": [x["name"] for x in cr if x.get("role") == "DIRECTOR"][:2],
            "cast": cast_list(cr, pics.get(str((c.get("externalIds") or {}).get("tmdbId") or ""), {}) if f["oscar"] in PHOTO_YEARS else None),
            "offers": offers, "yt": yt.get(f["id"]), "tmdb": str((c.get("externalIds") or {}).get("tmdbId") or "") or None, "imdb": (c.get("externalIds") or {}).get("imdbId"),
            # popularity and votes from the good-movies pool, so Oscar films rank with everything else (Watch Good Movies)
            "pop": (pool.get(f["jw"]) or {}).get("pop"), "votes": (pool.get(f["jw"]) or {}).get("v") or (sc.get("imdbVotes") and int(sc["imdbVotes"])),
        }.items() if v not in (None, [], {})})
    os.makedirs(os.path.join(a.site, "tv"), exist_ok=True)
    doc = {"updated": data.get("updated"), "year": cur_year, "services": [s for s, _ in SERVICES], "free": FREE, "films": out}
    # a bad JustWatch day must never empty the TV app: keep the last good list when today's is much shorter
    last_path = os.path.join(HERE, "tv_last.json")
    last = json.load(open(last_path)) if os.path.exists(last_path) else None
    if last and len(out) < 0.8 * len(last.get("films", [])):
        print(f"tv: only {len(out)} films today (last good run had {len(last['films'])}); keeping the last good list", file=sys.stderr)
        doc = last
    else:
        json.dump(doc, open(last_path, "w"), separators=(",", ":"))
    more_out.sort(key=lambda m: m["pop"])
    doc["more"] = more_out[:MORE_MAX] if len(more_out) >= 0.8 * len((last or {}).get("more") or []) else last["more"]
    if doc is not last:
        json.dump(doc, open(last_path, "w"), separators=(",", ":"))
    doc["more"] = [m for m in doc["more"] if not m.get("pk")] + picks_out   # picks ride outside the cap
    both = doc["films"] + doc["more"]
    add_picks(both)
    add_series(both)
    strict_genres(both, cache, today)
    imdb_plots(both, cache, today)
    film_videos(both, cache, today)
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    poster_picks(both)
    for f in both:   # a title in all capitals (LA BOLA NEGRA, from Gold Derby) gets normal capitals
        t = f.get("title") or ""
        if len(t) > 4 and t.isupper():
            f["title"] = " ".join(w if len(w) <= 3 and w in ("II", "III", "IV", "USA", "UK") else w.capitalize() for w in t.split(" "))
    logos = title_logos(both, cache, today, budget=300)
    bds = framed_backdrops(both, cache, today, budget=300)
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    for f in both:
        if logos.get(f.get("tmdb")):
            f["logo"] = logos[f["tmdb"]]
    for f in both:
        if bds.get(f.get("tmdb")):
            f["backdrop"] = bds[f["tmdb"]]
    subject_x(both, cache, budget=600)
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    doc["directors"], doc["collections"] = film_links(both, cache, today)
    json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    doc["channels"] = channels(doc["films"], doc["more"], doc["year"], today)
    json.dump(doc, open(os.path.join(a.site, "tv", "tv.json"), "w"), separators=(",", ":"))
    tpl = os.path.join(HERE, "tv.html")
    if os.path.exists(tpl):
        open(os.path.join(a.site, "tv", "index.html"), "w").write(open(tpl).read())
    for old in sorted(glob.glob(os.path.join(HERE, "tv_versions", "*.html"))):   # older looks, still openable from Settings
        d = os.path.join(a.site, "tv", os.path.basename(old)[:-5])
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "index.html"), "w").write(open(old).read())
    by = {}
    for x in out:
        for s in x["offers"]:
            by[s] = by.get(s, 0) + 1
    print(f"tv: {len(doc['more'])} more movies", file=sys.stderr)
    print(f"tv: {len(out)} films streaming ({sum(1 for x in out if x['oscar'] == cur_year)} from {cur_year}); " +
          ", ".join(f"{s} {by.get(s, 0)}" for s, _ in SERVICES), file=sys.stderr)


if __name__ == "__main__":
    main()
