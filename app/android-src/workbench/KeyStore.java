package com.local.workbench;

import android.content.Context;
import android.content.SharedPreferences;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class KeyStore {
    static final String KEY_API_KEY = "deepseek_api_key";
    static final String PREFS = "workbench";
    private static volatile Context appContext;

    private KeyStore() {
    }

    public static void init(Context context) {
        if (context == null) {
            return;
        }
        Context applicationContext = context.getApplicationContext();
        if (applicationContext != null) {
            context = applicationContext;
        }
        appContext = context;
    }

    public static String getKey() {
        String string;
        SharedPreferences sharedPreferencesPrefs = prefs();
        if (sharedPreferencesPrefs == null || (string = sharedPreferencesPrefs.getString(KEY_API_KEY, null)) == null) {
            return null;
        }
        String strTrim = string.trim();
        if (strTrim.isEmpty()) {
            return null;
        }
        return strTrim;
    }

    public static boolean hasKey() {
        return getKey() != null;
    }

    public static void setKey(String str) {
        SharedPreferences sharedPreferencesPrefs = prefs();
        if (sharedPreferencesPrefs == null) {
            return;
        }
        if (str == null || str.trim().isEmpty()) {
            sharedPreferencesPrefs.edit().remove(KEY_API_KEY).apply();
        } else {
            sharedPreferencesPrefs.edit().putString(KEY_API_KEY, str.trim()).apply();
        }
    }

    public static void clear() {
        SharedPreferences sharedPreferencesPrefs = prefs();
        if (sharedPreferencesPrefs == null) {
            return;
        }
        sharedPreferencesPrefs.edit().remove(KEY_API_KEY).apply();
    }

    private static SharedPreferences prefs() {
        Context context = appContext;
        if (context == null) {
            return null;
        }
        return context.getSharedPreferences(PREFS, 0);
    }
}
