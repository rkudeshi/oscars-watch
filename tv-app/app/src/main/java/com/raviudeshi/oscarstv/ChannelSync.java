package com.raviudeshi.oscarstv;

import android.app.Activity;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.tv.TvContract;
import android.net.Uri;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.List;
import java.util.Set;

/**
 * Rows on the Android TV home screen, only from the services switched on in the app. The site lists the rows.
 * Selecting a poster opens that movie's page in the app.
 */
final class ChannelSync {
    private static final String TAG = "OscarsTV";
    private static final List<String> DEFAULT_ON = Arrays.asList("Netflix", "HBO Max", "Disney+", "Hulu", "Prime Video");
    private static final int MAX = 30;

    private ChannelSync() { }

    static void schedule(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        if (js == null || js.getPendingJob(1) != null) return;
        js.schedule(new JobInfo.Builder(1, new ComponentName(c, ChannelJob.class))
                .setPeriodic(24L * 60 * 60 * 1000)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .build());
    }

    /**
     * Rebuilds the rows that tv.json lists under "channels" (this year's contenders, Best Picture winners, Best Picture
     * nominees, Oscar favorites), so rows can change on the site without a new app. A film shows in its first row only.
     * Pass the activity on app start, so new rows can ask to be shown. Runs off the main thread.
     */
    static synchronized void sync(Context c, Activity askFrom) {
        try {
            JSONObject d = new JSONObject(fetch(MainActivity.SITE + "tv.json"));
            Set<String> on = services(c);
            JSONArray films = d.getJSONArray("films");
            Map<String, JSONObject> byId = new HashMap<>();
            for (int i = 0; i < films.length(); i++) byId.put(films.getJSONObject(i).optString("id"), films.getJSONObject(i));
            JSONArray rows = d.optJSONArray("channels");
            if (rows == null) rows = oldRows(d, films);
            Set<String> shown = new HashSet<>(), keys = new HashSet<>();
            List<Long> ask = new ArrayList<>();
            for (int r = 0; r < rows.length(); r++) {
                JSONObject row = rows.getJSONObject(r);
                JSONArray ids = row.getJSONArray("films");
                List<JSONObject> pick = new ArrayList<>();
                for (int i = 0; i < ids.length() && pick.size() < MAX; i++) {
                    JSONObject f = byId.get(ids.getString(i));
                    if (f == null || shown.contains(f.optString("id")) || !onServices(f, on)) continue;
                    pick.add(f);
                    shown.add(f.optString("id"));
                }
                String key = row.getString("key");
                keys.add(key);
                fill(c, ask, key, row.getString("name"), pick);
            }
            removeOthers(c, keys);
            if (askFrom != null && !ask.isEmpty()) askFrom.runOnUiThread(() -> MainActivity.askToShow(askFrom, ask));
        } catch (Exception e) {
            Log.w(TAG, "home screen rows not updated", e);
        }
    }

    /** Rows for a tv.json from before "channels" existed. */
    private static JSONArray oldRows(JSONObject d, JSONArray films) throws Exception {
        JSONArray race = new JSONArray(), bp = new JSONArray();
        for (int i = 0; i < films.length(); i++) {
            JSONObject f = films.getJSONObject(i);
            if (f.has("race")) race.put(f.optString("id"));
            JSONArray w = f.optJSONArray("wins");
            if (w != null && w.toString().contains("\"Best Picture\"")) bp.put(f.optString("id"));
        }
        return new JSONArray()
                .put(new JSONObject().put("key", "race").put("name", d.optInt("year") + " Oscar contenders").put("films", race))
                .put(new JSONObject().put("key", "bp").put("name", "Best Picture winners").put("films", bp));
    }

    /** Drops rows the site no longer lists. */
    private static void removeOthers(Context c, Set<String> keys) {
        ContentResolver cr = c.getContentResolver();
        List<Long> gone = new ArrayList<>();
        try (Cursor q = cr.query(TvContract.Channels.CONTENT_URI,
                new String[]{TvContract.Channels._ID, TvContract.Channels.COLUMN_INTERNAL_PROVIDER_ID}, null, null, null)) {
            while (q != null && q.moveToNext()) if (!keys.contains(q.getString(1))) gone.add(q.getLong(0));
        }
        for (long id : gone) cr.delete(TvContract.buildChannelUri(id), null, null);
    }

    private static Set<String> services(Context c) {
        SharedPreferences p = c.getSharedPreferences("tv", Context.MODE_PRIVATE);
        Set<String> on = new HashSet<>(DEFAULT_ON);
        try {
            String s = p.getString("services", null);
            if (s != null) {
                on.clear();
                JSONArray a = new JSONArray(s);
                for (int i = 0; i < a.length(); i++) on.add(a.getString(i));
            }
        } catch (Exception ignored) { }
        return on;
    }

    private static boolean onServices(JSONObject f, Set<String> on) {
        JSONObject o = f.optJSONObject("offers");
        if (o == null) return false;
        for (String s : on) if (o.has(s)) return true;
        return false;
    }

    private static long channel(Context c, List<Long> ask, String key, String name) {
        ContentResolver cr = c.getContentResolver();
        long id = -1;
        try (Cursor q = cr.query(TvContract.Channels.CONTENT_URI,
                new String[]{TvContract.Channels._ID, TvContract.Channels.COLUMN_INTERNAL_PROVIDER_ID}, null, null, null)) {
            while (q != null && q.moveToNext()) if (key.equals(q.getString(1))) id = q.getLong(0);
        }
        ContentValues v = new ContentValues();
        v.put(TvContract.Channels.COLUMN_TYPE, TvContract.Channels.TYPE_PREVIEW);
        v.put(TvContract.Channels.COLUMN_DISPLAY_NAME, name);
        v.put(TvContract.Channels.COLUMN_INTERNAL_PROVIDER_ID, key);
        v.put(TvContract.Channels.COLUMN_APP_LINK_INTENT_URI, new Intent(c, MainActivity.class).toUri(Intent.URI_INTENT_SCHEME));
        if (id >= 0) {
            cr.update(TvContract.buildChannelUri(id), v, null, null);
            return id;
        }
        Uri u = cr.insert(TvContract.Channels.CONTENT_URI, v);
        if (u == null) return -1;
        id = ContentUris.parseId(u);
        try {
            Bitmap logo = BitmapFactory.decodeResource(c.getResources(), R.mipmap.ic_launcher);
            try (OutputStream out = cr.openOutputStream(TvContract.buildChannelLogoUri(id))) {
                logo.compress(Bitmap.CompressFormat.PNG, 100, out);
            }
        } catch (Exception e) { Log.w(TAG, "channel logo", e); }
        ask.add(id);   // a new row asks Android TV to show it on the home screen
        return id;
    }

    private static void fill(Context c, List<Long> ask, String key, String name, List<JSONObject> films) {
        long ch = channel(c, ask, key, name);
        if (ch < 0) return;
        ContentResolver cr = c.getContentResolver();
        cr.delete(TvContract.buildPreviewProgramsUriForChannel(ch), null, null);
        int n = Math.min(MAX, films.size());
        ContentValues[] rows = new ContentValues[n];
        for (int i = 0; i < n; i++) {
            JSONObject f = films.get(i);
            ContentValues v = new ContentValues();
            v.put(TvContract.PreviewPrograms.COLUMN_CHANNEL_ID, ch);
            v.put(TvContract.PreviewPrograms.COLUMN_TYPE, TvContract.PreviewPrograms.TYPE_MOVIE);
            v.put(TvContract.PreviewPrograms.COLUMN_TITLE, f.optString("title"));
            v.put(TvContract.PreviewPrograms.COLUMN_SHORT_DESCRIPTION, f.optString("desc"));
            if (f.has("poster")) {
                v.put(TvContract.PreviewPrograms.COLUMN_POSTER_ART_URI, f.optString("poster"));
                v.put(TvContract.PreviewPrograms.COLUMN_POSTER_ART_ASPECT_RATIO, TvContract.PreviewPrograms.ASPECT_RATIO_2_3);
            }
            if (f.has("year")) v.put(TvContract.PreviewPrograms.COLUMN_RELEASE_DATE, String.valueOf(f.optInt("year")));
            if (f.has("runtime")) v.put(TvContract.PreviewPrograms.COLUMN_DURATION_MILLIS, f.optInt("runtime") * 60000);
            v.put(TvContract.PreviewPrograms.COLUMN_INTERNAL_PROVIDER_ID, f.optString("id"));
            v.put(TvContract.PreviewPrograms.COLUMN_WEIGHT, n - i);
            v.put(TvContract.PreviewPrograms.COLUMN_INTENT_URI,
                    new Intent(c, MainActivity.class).putExtra("film", f.optString("id")).toUri(Intent.URI_INTENT_SCHEME));
            rows[i] = v;
        }
        cr.bulkInsert(TvContract.PreviewPrograms.CONTENT_URI, rows);
        Log.i(TAG, name + ": " + n + " films");
    }

    private static String fetch(String url) throws Exception {
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout(15000);
        h.setReadTimeout(30000);
        h.setUseCaches(false);
        try (InputStream in = h.getInputStream()) {
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int r;
            while ((r = in.read(buf)) > 0) b.write(buf, 0, r);
            return b.toString("UTF-8");
        } finally {
            h.disconnect();
        }
    }
}
