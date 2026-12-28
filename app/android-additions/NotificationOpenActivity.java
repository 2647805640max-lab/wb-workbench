package com.local.workbench;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/** S1-B notification tap: stash stable ids in SharedPreferences, then bring MainActivity forward. */
public class NotificationOpenActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        try { WorkbenchNotifications.rememberDeepLink(this, getIntent()); } catch (Throwable ignored) {}
        try {
            Intent m = new Intent(this, MainActivity.class);
            m.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            startActivity(m);
        } catch (Throwable ignored) {}
        finish();
    }
}
