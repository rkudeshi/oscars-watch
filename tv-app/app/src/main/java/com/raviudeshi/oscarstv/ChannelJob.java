package com.raviudeshi.oscarstv;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Daily refresh of the home screen rows. */
public class ChannelJob extends JobService {
    @Override
    public boolean onStartJob(JobParameters p) {
        new Thread(() -> {
            ChannelSync.sync(getApplicationContext(), null);
            jobFinished(p, false);
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters p) { return true; }
}
