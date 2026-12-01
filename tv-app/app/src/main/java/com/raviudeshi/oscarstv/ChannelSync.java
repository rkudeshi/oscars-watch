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
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Two rows on the Android TV home screen: this year's race and the Best Picture winners, both only from the
 * services switched on in the app. Selecting a poster opens that movie's page in the app.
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

    /** Rebuilds both rows. Pass the activity on app start, so a new row can ask to be shown. Runs off the main thread. */
    static synchronized void sync(Context c, Activity askFrom) {
        try {
            JSONObject d = new JSONObject(fetch(MainActivity.SITE + "tv.json"));
            int year = d.getInt("year");
            Set<String> on = services(c);
            JSONArray films = d.getJSONArray("films");
            List<JSONObject> race = new ArrayList<>(), bp = new ArrayList<>();
            for (int i = 0; i < films.length(); i++) {
                JSONObject f = films.getJSONObject(i);
                if (!onServices(f, on)) continue;
                if (f.has("race")) race.add(f);
                JSONArray w = f.optJSONArray("wins");
                if (w != null && w.toString().contains("\"Best Picture\"")) bp.add(f);
            }
            race.sort((a, b) -> Integer.compare(topNom(b), topNom(a)));
            bp.sort((a, b) -> Integer.compare(b.optInt("oscar"), a.optInt("oscar")));
            fill(c, askFrom, "race", "The " + year + " Oscar race", race);
            fill(c, null, "bp", "Best Picture winners", bp);
        } catch (Exception e) {
            Log.w(TAG, "home screen rows not updated", e);
        }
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

    private static int topNom(JSONObject f) {
        JSONArray r = f.optJSONArray("race");
        return r == null || r.length() == 0 ? 0 : r.optJSONObject(0).optInt("nom");
    }

    private static long channel(Context c, Activity askFrom, String key, String name) {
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
        if (askFrom != null) {   // ask Android TV to show the new row on the home screen
            final long cid = id;
            askFrom.runOnUiThread(() -> {
                try {
                    askFrom.startActivityForResult(new Intent(TvContract.ACTION_REQUEST_CHANNEL_BROWSABLE).putExtra(TvContract.EXTRA_CHANNEL_ID, cid), 7);
                } catch (Exception e) { Log.w(TAG, "request browsable", e); }
            });
        }
        return id;
    }

    private static void fill(Context c, Activity askFrom, String key, String name, List<JSONObject> films) {
        long ch = channel(c, askFrom, key, name);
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
