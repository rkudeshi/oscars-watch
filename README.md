# Oscars Watch

The 2027 Oscars death race: every film with a real shot at a nomination, Gold Derby's combined odds, daily odds history and where to watch each film in the US.

Live at https://oscars.raviudeshi.com

## How it updates

A GitHub Actions workflow (`.github/workflows/daily.yml`) runs every morning at 5:17 AM Pacific. It runs `builder/build.py --public`, which fetches Gold Derby's odds, JustWatch, The Numbers, Wikidata, Wikipedia and The Movie Spoiler, adds the day to `builder/history.json`, and commits the refreshed caches. `builder/public.py` then trims the data to the Oscars keys, packs the images and the workflow deploys `site/` to GitHub Pages. Run it by hand from the Actions tab (Daily odds refresh, Run workflow).

Watch marks you set on the site stay in your own browser.

## The page

`builder/template.html` is this site's own page (Watch, Odds, Ranked and Moves, each with its own link: `#watch`, `#odds`, `#ranked`, `#moves`, plus past Oscars years). It is separate from Ravi's private movie tracker, so change it here directly. `people.json` holds hand fixes: `left_theaters` marks a film as out of theaters when JustWatch still lists stale showtimes.
