package com.local.workbench;

import android.content.Context;
import android.content.SharedPreferences;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PcPrefs {
    public static final String AUTO = "auto";
    static final String KEY_ENGINE = "engine";
    public static final String LOCAL = "local";
    static final String NAME = "wb_pc";
    private static volatile Context sCtx;

    private PcPrefs() {
    }

    public static void init(Context context) {
        if (context != null) {
            sCtx = context.getApplicationContext();
        }
    }

    private static SharedPreferences sp() {
        Context context = sCtx;
        if (context == null) {
            return null;
        }
        return context.getSharedPreferences(NAME, 0);
    }

    public static String engine() {
        try {
            SharedPreferences sharedPreferencesSp = sp();
            return (sharedPreferencesSp != null && "local".equals(sharedPreferencesSp.getString(KEY_ENGINE, AUTO))) ? "local" : AUTO;
        } catch (Throwable th) {
            return AUTO;
        }
    }

    public static boolean allowPc() {
        return AUTO.equals(engine());
    }

    public static String lastBase() {
        try {
            SharedPreferences sharedPreferencesSp = sp();
            return sharedPreferencesSp != null ? sharedPreferencesSp.getString("last_base", "") : "";
        } catch (Throwable th) {
            return "";
        }
    }

    public static void setLastBase(String str) {
        try {
            SharedPreferences sharedPreferencesSp = sp();
            if (sharedPreferencesSp != null && str != null && str.length() > 0) {
                sharedPreferencesSp.edit().putString("last_base", str).apply();
            }
        } catch (Throwable th) {
        }
    }

    public static void setEngine(String str) {
        String str2 = "local";
        try {
            SharedPreferences sharedPreferencesSp = sp();
            if (sharedPreferencesSp == null) {
                return;
            }
            SharedPreferences.Editor editorEdit = sharedPreferencesSp.edit();
            if (!"local".equals(str)) {
                str2 = AUTO;
            }
            editorEdit.putString(KEY_ENGINE, str2).apply();
        } catch (Throwable th) {
        }
    }

    public static String normalize(String str) {
        if ("local".equals(str)) {
            return "local";
        }
        return AUTO;
    }
}
