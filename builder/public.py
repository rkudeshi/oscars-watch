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
from imgsheets import internalize, externalize

DOMAIN = "oscars.raviudeshi.com"
KEEP = ["updated", "built", "today", "source", "default_cutoff", "keep_docs", "photos", "past", "win_weights",
        "categories", "films", "hist"]
FILM_DROP = {"letterboxd", "plot_spoiler", "spoiler"}   # no The Movie Spoiler on the public site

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
    os.makedirs(a.dst, exist_ok=True)
    for old in glob.glob(os.path.join(a.dst, "img.sheet*.jpg")):
        os.remove(old)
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
          f"index.html {os.path.getsize(os.path.join(a.dst, 'index.html'))//1024} KB", file=sys.stderr)


if __name__ == "__main__":
    main()
