package com.raviudeshi.oscarstv;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Android TV asks for the home screen rows after install, and the daily job is set up again after a restart. */
public class ChannelReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        ChannelSync.schedule(c);
        PendingResult r = goAsync();
        new Thread(() -> {
            ChannelSync.sync(c.getApplicationContext(), null);
            r.finish();
        }).start();
    }
}
