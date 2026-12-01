# Oscars Watch

The 2027 Oscars death race: every film with a real shot at a nomination, Gold Derby's combined odds, daily odds history and where to watch each film in the US.

Live at https://oscars.raviudeshi.com

## How it updates

A GitHub Actions workflow (`.github/workflows/daily.yml`) runs every morning at 5:17 AM Pacific. It runs `builder/build.py --public`, which fetches Gold Derby's odds, JustWatch, The Numbers, Wikidata, Wikipedia and The Movie Spoiler, adds the day to `builder/history.json`, and commits the refreshed caches. `builder/public.py` then trims the data to the Oscars keys, packs the images and the workflow deploys `site/` to GitHub Pages. Run it by hand from the Actions tab (Daily odds refresh, Run workflow).

Watch marks you set on the site stay in your own browser.

## The page

`builder/template.html` is this site's own page (Watch, Odds, Ranked and Moves, each with its own link: `#watch`, `#odds`, `#ranked`, `#moves`, plus past Oscars years). It is separate from Ravi's private movie tracker, so change it here directly. `people.json` holds hand fixes: `left_theaters` marks a film as out of theaters when JustWatch still lists stale showtimes.

## TV app

`https://oscars.raviudeshi.com/tv/` is a ten-foot page for Android TV: Oscar nominees since 2015 and this year's contenders that stream on Netflix, HBO Max, Disney+, Hulu, Prime Video, Apple TV, Peacock or Paramount+, grouped by service or by Oscar year, with on/off switches for each service. `builder/tv.py` makes its data (`site/tv/tv.json`) in the daily run, including each service's Android TV deep link from JustWatch; `builder/tv.html` is the page.

`tv-app/` is the Android TV app: a full-screen WebView of that page that sends remote buttons to it, opens movies in the streaming apps, and adds two rows to the Android TV home screen (this year's race and Best Picture winners). `.github/workflows/tv-app.yml` builds it; on main it publishes the APK as the `tv-app` release, and the site serves it at `https://oscars.raviudeshi.com/tv.apk`.

Install on an Android TV (no computer): install **Downloader** (by AFTVnews) from the Play Store, allow it to install unknown apps when asked, open it and enter `oscars.raviudeshi.com/tv.apk`, then press Install.

For updates that install over the old app, add two repository secrets: `TV_KEYSTORE_B64` (a base64 keystore with key alias `oscarstv`) and `TV_KEYSTORE_PASSWORD`. Without them each build is signed with a throwaway key, so a new version needs the old one uninstalled first. The page itself updates every day without reinstalling.
