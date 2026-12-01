package com.raviudeshi.oscarstv;

import android.content.pm.PackageManager;

/** The Android TV app for each streaming service (newest package name first). */
final class Services {
    private Services() { }

    static String[] packages(String svc) {
        if (svc == null) return new String[0];
        switch (svc) {
            case "Netflix": return new String[]{"com.netflix.ninja"};
            case "Prime Video": return new String[]{"com.amazon.amazonvideo.livingroom"};
            case "Hulu": return new String[]{"com.hulu.livingroomplus"};
            case "Disney+": return new String[]{"com.disney.disneyplus"};
            case "HBO Max": return new String[]{"com.wbd.stream", "com.hbo.hbonow"};
            case "Apple TV": return new String[]{"com.apple.atve.androidtv.appletv"};
            case "Peacock": return new String[]{"com.peacocktv.peacockandroid"};
            case "Paramount+": return new String[]{"com.cbs.ott"};
            default: return new String[0];
        }
    }

    /** The installed app for a service, or null. */
    static String installed(PackageManager pm, String svc) {
        for (String p : packages(svc)) {
            try {
                pm.getPackageInfo(p, 0);
                return p;
            } catch (PackageManager.NameNotFoundException ignored) { }
        }
        return null;
    }
}
