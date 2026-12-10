package com.ghm.autoupdate;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Checks for an update every 12 hours in the background and shows a notification when there is one. */
public class GhmJobService extends JobService {
    @Override
    public boolean onStartJob(final JobParameters params) {
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    GhmProvider.Info i = GhmProvider.checkSilently();
                    if (i != null) GhmProvider.notifyUpdate(GhmJobService.this, i);
                } catch (Throwable ignored) {
                }
                jobFinished(params, false);
            }
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return true;
    }
}
