package com.local.workbench;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * S1-B native notification poller.
 * Reads the PC-side read-only projection GET /api/notifications?since=<ts>, keeps a
 * stable-id seen set plus a since watermark in SharedPreferences, and posts at most
 * one Android notification per stable id. Runs while WorkbenchService is alive;
 * if the app process is killed this poller is gone too (no false real-time promise).
 */
public final class WorkbenchNotifications {
    private static final String TAG = "wb-notify";
    private static final String PREF = "wb_notify_v2";
    private static final String CH = "wb_task_high";
    private static volatile boolean sStarted = false;

    private WorkbenchNotifications() {}

    public static void start(final Context context) {
        Log.i(TAG, "start() entered, ctx=" + (context != null));
        if (context == null) return;
        final Context ctx = context.getApplicationContext() != null ? context.getApplicationContext() : context;
        synchronized (WorkbenchNotifications.class) {
            if (sStarted) return;
            sStarted = true;
        }
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                Log.i(TAG, "poller thread running");
                while (true) {
                    try { tick(ctx); } catch (Throwable e) { Log.w(TAG, "tick failed: " + e); }
                    try { Thread.sleep(3000L); } catch (InterruptedException e) { return; }
                }
            }
        }, "wb-notify-loop");
        t.setDaemon(true);
        t.start();
        Log.i(TAG, "poller started");
    }

    private static String trim(String s) { return s == null ? "" : s.trim(); }

    /** Called by NotificationOpenActivity when a notification PendingIntent is tapped. */
    public static void rememberDeepLink(Context context, Intent intent) {
        if (context == null || intent == null) return;
        try {
            String kind = trim(intent.getStringExtra("wb_notify_kind"));
            if (kind.length() == 0) return;
            JSONObject j = new JSONObject();
            j.put("kind", kind);
            j.put("task_id", trim(intent.getStringExtra("wb_task_id")));
            j.put("session_id", trim(intent.getStringExtra("wb_session_id")));
            j.put("approval_id", trim(intent.getStringExtra("wb_approval_id")));
            j.put("ts", System.currentTimeMillis());
            context.getSharedPreferences("wb_deeplink_v1", Context.MODE_PRIVATE).edit()
                   .putString("pending", j.toString()).apply();
        } catch (Throwable ignored) {}
    }

    /** One-shot consume for the new UI local bridge; stale links (>10 min) are dropped. */
    public static String consumeDeepLink(Context context) {
        if (context == null) return "";
        try {
            SharedPreferences sp = context.getSharedPreferences("wb_deeplink_v1", Context.MODE_PRIVATE);
            String s = sp.getString("pending", "");
            if (s == null || s.length() == 0) return "";
            sp.edit().remove("pending").apply();
            JSONObject j = new JSONObject(s);
            if (System.currentTimeMillis() - j.optLong("ts", 0) > 600000L) return "";
            return j.toString();
        } catch (Throwable e) { return ""; }
    }

    private static void tick(Context context) {
        try {
            PcChat.Cfg cfg = PcChat.load();
            if (cfg == null) { Log.w(TAG, "cfg is null"); return; }
            if (trim(cfg.token).length() == 0) { Log.w(TAG, "token empty"); return; }
            SharedPreferences sp = context.getSharedPreferences(PREF, Context.MODE_PRIVATE);
            boolean first = !sp.contains("since");
            double since = 0.0;
            if (!first) {
                try { since = Double.parseDouble(sp.getString("since", "0")); } catch (Throwable ignored) {}
            }
            String base = "";
            try { base = PcChat.chooseBase(cfg); } catch (Throwable ignored) {}
            if (base == null || base.length() == 0) base = cfg.base;
            base = trim(base);
            while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
            if (!base.startsWith("http")) { Log.w(TAG, "base invalid"); return; }
            String url = base + "/api/notifications?since=" + String.valueOf(since);
            HttpURLConnection con = null;
            try {
                con = (HttpURLConnection) new URL(url).openConnection();
                con.setConnectTimeout(5000);
                con.setReadTimeout(6000);
                con.setRequestMethod("GET");
                con.setRequestProperty("X-WB-Token", trim(cfg.token));
                con.setRequestProperty("Accept", "application/json");
                int code = con.getResponseCode();
                if (code != 200) { Log.w(TAG, "http " + code); return; }
                InputStream in = con.getInputStream();
                BufferedReader br = new BufferedReader(new InputStreamReader(in, "UTF-8"));
                StringBuilder sb = new StringBuilder();
                String line;
                while ((line = br.readLine()) != null) {
                    sb.append(line);
                    if (sb.length() > 2 * 1024 * 1024) return;
                }
                JSONObject root = new JSONObject(sb.toString());
                JSONArray items = root.optJSONArray("items");
                if (items == null) return;
                double now = root.optDouble("now", System.currentTimeMillis() / 1000.0);
                if (first) Log.i(TAG, "baseline items=" + items.length());
                else Log.d(TAG, "poll items=" + items.length());
                SharedPreferences.Editor ed = sp.edit();
                java.util.HashSet<String> seen = loadSeen(sp);
                for (int i = 0; i < items.length(); i++) {
                    JSONObject it = items.optJSONObject(i);
                    if (it == null) continue;
                    String id = trim(it.optString("id", ""));
                    if (id.length() == 0) continue;
                    String kind = trim(it.optString("kind", ""));
                    boolean already = seen.contains(id);
                    if (already) continue;
                    seen.add(id);
                    // First run only records the baseline; avoid replaying all old tasks.
                    // A currently-pending approval is worth surfacing even on first run.
                    if (first && !"approval_pending".equals(kind)) continue;
                    post(context, id, kind, it);
                }
                JSONArray arr = new JSONArray();
                for (String id : seen) arr.put(id);
                ed.putString("seen", arr.toString());
                ed.putString("since", String.valueOf(now));
                ed.apply();
            } finally {
                if (con != null) try { con.disconnect(); } catch (Throwable ignored) {}
            }
        } catch (Throwable e) {
            Log.w(TAG, "poll failed: " + e);
        }
    }

    private static java.util.HashSet<String> loadSeen(SharedPreferences sp) {
        java.util.HashSet<String> set = new java.util.HashSet<String>();
        try {
            JSONArray arr = new JSONArray(sp.getString("seen", "[]"));
            for (int i = 0; i < arr.length(); i++) {
                String s = arr.optString(i, "");
                if (s != null && s.length() > 0) set.add(s);
            }
        } catch (Throwable ignored) {}
        return set;
    }

    private static void post(Context context, String id, String kind, JSONObject it) {
        try {
            String title = "私人工作台";
            String body = "有新状态更新，点开查看。";
            if ("task_done".equals(kind)) { title = "任务完成"; body = "有 1 个任务已完成，点开查看结果。"; }
            else if ("task_failed".equals(kind)) { title = "任务失败"; body = "有 1 个任务未完成，点开查看原因。"; }
            else if ("approval_pending".equals(kind)) { title = "有一项操作待确认"; body = "打开工作台查看并决定是否确认。"; }
            else if ("mode_switched".equals(kind)) { title = "模型切换完成"; body = "模型已就绪。"; }
            else if ("mode_failed".equals(kind)) { title = "模型切换失败"; body = "打开工作台查看原因。"; }
            NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            try { Notifier.ensureChannels(context); } catch (Throwable ignored) {}
            int nid = id.hashCode() & 0x7fffffff;
            Intent intent = new Intent(context, NotificationOpenActivity.class);
            intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_NEW_TASK);
            intent.putExtra("wb_notify_kind", kind);
            intent.putExtra("wb_task_id", it.optString("task_id", ""));
            intent.putExtra("wb_session_id", it.optString("session_id", ""));
            intent.putExtra("wb_approval_id", it.optString("approval_id", ""));
            intent.putExtra("wb_notification_id", id);
            PendingIntent pi = PendingIntent.getActivity(context, nid, intent,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b;
            if (Build.VERSION.SDK_INT >= 26) b = new Notification.Builder(context, CH);
            else {
                b = new Notification.Builder(context);
                b.setPriority(Notification.PRIORITY_HIGH);
            }
            b.setSmallIcon(context.getApplicationInfo().icon)
             .setContentTitle(title).setContentText(body)
             .setStyle(new Notification.BigTextStyle().bigText(body))
             .setContentIntent(pi).setAutoCancel(true).setWhen(System.currentTimeMillis());
            nm.notify(nid, b.build());
        } catch (Throwable e) {
            Log.w(TAG, "post failed: " + e);
        }
    }
}
