package com.local.workbench;

import android.content.Context;
import android.content.SharedPreferences;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class BgPrefs {
    public static final String KEY_BOOT_START = "boot_start";
    public static final String KEY_KEEP_ALIVE = "keep_alive";
    public static final String KEY_NOTIF_ENABLED = "notif_enabled";
    private static final String NAME = "wb_bg";

    private BgPrefs() {
    }

    private static SharedPreferences sp(Context context) {
        return context.getApplicationContext().getSharedPreferences(NAME, 0);
    }

    public static boolean keepAlive(Context context) {
        return sp(context).getBoolean(KEY_KEEP_ALIVE, false);
    }

    public static void setKeepAlive(Context context, boolean z) {
        sp(context).edit().putBoolean(KEY_KEEP_ALIVE, z).apply();
    }

    public static boolean bootStart(Context context) {
        return sp(context).getBoolean(KEY_BOOT_START, true);
    }

    public static void setBootStart(Context context, boolean z) {
        sp(context).edit().putBoolean(KEY_BOOT_START, z).apply();
    }

    public static boolean notifEnabled(Context context) {
        return sp(context).getBoolean(KEY_NOTIF_ENABLED, false);
    }

    public static void setNotifEnabled(Context context, boolean z) {
        sp(context).edit().putBoolean(KEY_NOTIF_ENABLED, z).apply();
    }
}
