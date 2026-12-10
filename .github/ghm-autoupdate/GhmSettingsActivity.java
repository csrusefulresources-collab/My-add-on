package com.ghm.autoupdate;

import android.app.Activity;
import android.os.Bundle;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.CompoundButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * "Check for updates" screen. Opens from Android's App info > App settings link, from the long-press
 * shortcut on the app icon, or from GhmProvider.openUpdateScreen(context).
 */
public class GhmSettingsActivity extends Activity {
    private TextView status;
    private TextView notes;
    private Button check;
    private Button update;
    private GhmProvider.Info found;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        setTitle("Check for updates");
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        ScrollView sv = new ScrollView(this);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad, pad, pad);
        sv.addView(box);

        TextView head = new TextView(this);
        head.setText("Check for updates");
        head.setTextSize(22);
        box.addView(head);

        TextView cur = new TextView(this);
        cur.setText("Your version: " + GhmProvider.installedName() + " (build " + GhmProvider.installedCode() + ")");
        cur.setPadding(0, pad / 2, 0, pad / 2);
        box.addView(cur);

        status = new TextView(this);
        status.setTextSize(18);
        box.addView(status);

        notes = new TextView(this);
        notes.setPadding(0, pad / 2, 0, pad / 2);
        box.addView(notes);

        update = new Button(this);
        update.setText("Update");
        update.setVisibility(View.GONE);
        update.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (found != null) GhmProvider.startDownload(GhmSettingsActivity.this, found);
            }
        });
        box.addView(update);

        CheckBox beta = new CheckBox(this);
        beta.setText("Also offer beta versions");
        beta.setChecked(GhmProvider.betaEnabled());
        beta.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            @Override public void onCheckedChanged(CompoundButton b, boolean on) {
                GhmProvider.setBeta(on);
                doCheck();
            }
        });
        box.addView(beta);

        check = new Button(this);
        check.setText("Check again");
        check.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { doCheck(); }
        });
        box.addView(check);

        setContentView(sv);
        doCheck();
    }

    private void doCheck() {
        status.setText("Checking for updates...");
        notes.setText("");
        update.setVisibility(View.GONE);
        check.setEnabled(false);
        GhmProvider.checkNow(new GhmProvider.Callback() {
            @Override public void done(GhmProvider.Info info, String error) {
                check.setEnabled(true);
                if (error != null) {
                    status.setText("Could not check for updates. Please check your internet connection and tap Check again. (" + error + ")");
                } else if (info == null || info.code <= GhmProvider.installedCode()) {
                    status.setText("You are on the latest version.");
                } else {
                    found = info;
                    status.setText("Update available: version " + info.name);
                    notes.setText(info.notes.length() > 0 ? "What's new:\n" + info.notes : "");
                    update.setVisibility(View.VISIBLE);
                }
            }
        });
    }
}
