package com.local.workbench;

import android.R;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.util.Log;
import com.local.workbench.automation.AutomationBridge;
import com.local.workbench.automation.Rule;
import com.local.workbench.automation.RuleStore;
import com.local.workbench.automation.WebWatch;
import com.local.workbench.inbox.Inbox;
import com.local.workbench.kernel.PluginHost;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.List;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AndroidAutomation implements AutomationBridge.Impl {
    private static final String CHANNEL_ID = "wb_auto";
    private static final int MAX_BYTES = 524288;
    private static final String TAG = "wb-auto";
    private final Context ctx;

    public AndroidAutomation(Context context) {
        this.ctx = context.getApplicationContext() != null ? context.getApplicationContext() : context;
    }

    public static void install(Context context) {
        if (context == null) {
            return;
        }
        try {
            AutomationBridge.impl = new AndroidAutomation(context);
        } catch (Throwable th) {
        }
    }

    public static void startLoop(final Context context) {
        if (context.getApplicationContext() != null) {
            context = context.getApplicationContext();
        }
        Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.AndroidAutomation.1
            @Override // java.lang.Runnable
            public void run() {
                while (true) {
                    try {
                        Thread.sleep(PluginHost.DEFAULT_FUSE_RESET_MS);
                        try {
                            AndroidAutomation.tick(context);
                        } catch (Throwable th) {
                            Log.w(AndroidAutomation.TAG, "调度 tick 失败：" + th);
                        }
                    } catch (InterruptedException e) {
                        return;
                    }
                }
            }
        }, "wb-auto-loop");
        thread.setDaemon(true);
        thread.start();
    }

    public static void tick(Context context) {
        RuleStore ruleStoreForFiles = RuleStore.forFiles(context.getFilesDir());
        List<Rule> listLoad = ruleStoreForFiles.load();
        if (listLoad.isEmpty()) {
            return;
        }
        long jCurrentTimeMillis = System.currentTimeMillis();
        for (Rule rule : listLoad) {
            if (rule.isDue(jCurrentTimeMillis)) {
                try {
                    JSONObject jSONObjectRunRule = runRule(context, rule);
                    int i = 0;
                    boolean zOptBoolean = jSONObjectRunRule.optBoolean("ok", false);
                    rule.lastRunTs = jCurrentTimeMillis;
                    if (!zOptBoolean) {
                        i = rule.failCount + 1;
                    }
                    rule.failCount = i;
                    ruleStoreForFiles.upsert(rule);
                    ruleStoreForFiles.appendHistory(rule.id, rule.name, zOptBoolean, jSONObjectRunRule.optString("message", ""), jCurrentTimeMillis);
                } catch (Throwable th) {
                    rule.lastRunTs = jCurrentTimeMillis;
                    rule.failCount++;
                    ruleStoreForFiles.upsert(rule);
                    ruleStoreForFiles.appendHistory(rule.id, rule.name, false, String.valueOf(th), jCurrentTimeMillis);
                }
            }
        }
    }

    @Override // com.local.workbench.automation.AutomationBridge.Impl
    public JSONObject runNow(Rule rule) {
        return runRule(this.ctx, rule);
    }

    private static JSONObject runRule(Context context, Rule rule) {
        JSONObject jSONObject = new JSONObject();
        try {
            if (rule == null) {
                jSONObject.put("ok", false);
                jSONObject.put("message", "规则为空");
                return jSONObject;
            }
            if (Rule.ACTION_NOTIFY.equals(rule.actionType)) {
                postNotification(context, rule.name, rule.text);
                jSONObject.put("ok", true);
                jSONObject.put("message", "已发通知");
                return jSONObject;
            }
            if (Rule.ACTION_INBOX_DIGEST.equals(rule.actionType)) {
                Inbox inboxForFiles = Inbox.forFiles(context.getFilesDir());
                List<Inbox.Item> listRecent = inboxForFiles.recent(Inbox.KIND_SHARE, 3);
                List<Inbox.Item> listRecent2 = inboxForFiles.recent(Inbox.KIND_NOTIF, 3);
                String str = "收件箱：分享 " + inboxForFiles.stats().shareCount + " 条 / 通知 " + inboxForFiles.stats().notifCount + " 条";
                if (!listRecent.isEmpty()) {
                    str = str + "；最新分享：" + listRecent.get(0).title;
                }
                if (!listRecent2.isEmpty()) {
                    str = str + "；最新通知：" + listRecent2.get(0).title;
                }
                postNotification(context, rule.name, str);
                jSONObject.put("ok", true);
                jSONObject.put("message", str);
                return jSONObject;
            }
            return watchOnce(context, rule);
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("message", String.valueOf(th));
            } catch (Throwable th2) {
            }
            return jSONObject;
        }
    }

    private static JSONObject watchOnce(Context context, Rule rule) {
        JSONObject jSONObject = new JSONObject();
        String strTrim = rule.url == null ? "" : rule.url.trim();
        if (strTrim.length() == 0) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("message", "规则没填网址");
            } catch (Throwable th) {
            }
            return jSONObject;
        }
        String strHtmlToText = WebWatch.htmlToText(httpGet(strTrim));
        List<String> listLines = WebWatch.lines(strHtmlToText);
        String strFingerprint = WebWatch.fingerprint(strHtmlToText);
        File file = new File(new File(context.getFilesDir(), "rules"), "watch");
        file.mkdirs();
        String strSubstring = WebWatch.fingerprint(strTrim).substring(0, 16);
        File file2 = new File(file, strSubstring + ".txt");
        File file3 = new File(file, strSubstring + ".fp");
        String small = readSmall(file3);
        List<String> listLines2 = file2.isFile() ? WebWatch.lines(readSmall(file2)) : null;
        if (!strFingerprint.equals(small)) {
            List<String> listFilter = WebWatch.filter(WebWatch.addedLines(listLines2, listLines), rule.include, rule.exclude);
            writeSmall(file2, strHtmlToText);
            writeSmall(file3, strFingerprint);
            if (listFilter.isEmpty()) {
                try {
                    jSONObject.put("ok", true);
                    jSONObject.put("changed", false);
                    jSONObject.put("message", listLines2 == null ? "首次抓取已建立基线" : "有变化但都不匹配条件");
                } catch (Throwable th2) {
                }
                return jSONObject;
            }
            String strSummarize = WebWatch.summarize(listFilter, 3, 160);
            Inbox.Item itemAddShare = Inbox.forFiles(context.getFilesDir()).addShare("[监控] " + (rule.name.length() == 0 ? strTrim : rule.name), strSummarize, "automation:" + strTrim, System.currentTimeMillis());
            postNotification(context, "监控有新变化：" + rule.name, strSummarize);
            try {
                jSONObject.put("ok", true);
                jSONObject.put("changed", true);
                jSONObject.put("message", strSummarize);
                if (itemAddShare != null) {
                    jSONObject.put("inboxId", itemAddShare.id);
                }
            } catch (Throwable th3) {
            }
            return jSONObject;
        }
        try {
            jSONObject.put("ok", true);
            jSONObject.put("changed", false);
            jSONObject.put("message", "内容没变");
        } catch (Throwable th4) {
        }
        return jSONObject;
    }

    private static String httpGet(String str) {
        Object th;
        HttpURLConnection httpURLConnection;
        try {
            httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection.setConnectTimeout(12000);
                httpURLConnection.setReadTimeout(PcChat.TASK_READ_TIMEOUT_MS);
                httpURLConnection.setRequestMethod("GET");
                httpURLConnection.setRequestProperty("User-Agent", "WorkbenchWatch/1.0");
                httpURLConnection.setInstanceFollowRedirects(true);
                int responseCode = httpURLConnection.getResponseCode();
                if (responseCode >= 200 && responseCode < 300) {
                    BufferedReader bufferedReader = new BufferedReader(new InputStreamReader(httpURLConnection.getInputStream(), "UTF-8"));
                    StringBuilder sb = new StringBuilder();
                    int length = 0;
                    do {
                        String line = bufferedReader.readLine();
                        if (line == null) {
                            break;
                        }
                        sb.append(line).append('\n');
                        length += line.length();
                    } while (length <= 524288);
                    bufferedReader.close();
                    String string = sb.toString();
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th2) {
                        }
                    }
                    return string;
                }
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th3) {
                    }
                }
                return "";
            } catch (Throwable th4) {
                th = th4;
                try {
                    Log.w(TAG, "抓取失败：" + th);
                    return "";
                } finally {
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th5) {
                        }
                    }
                }
            }
        } catch (Throwable th6) {
            th = th6;
            httpURLConnection = null;
        }
    }

    private static String readSmall(File file) {
        if (file == null || !file.isFile()) {
            return "";
        }
        BufferedReader bufferedReader = null;
        try {
            BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"));
            try {
                StringBuilder sb = new StringBuilder();
                while (true) {
                    String line = bufferedReader2.readLine();
                    if (line == null) {
                        break;
                    }
                    sb.append(line).append('\n');
                }
                String string = sb.toString();
                try {
                    bufferedReader2.close();
                } catch (Throwable th) {
                }
                return string;
            } catch (Throwable th2) {
                bufferedReader = bufferedReader2;
                if (bufferedReader != null) {
                    try {
                        bufferedReader.close();
                    } catch (Throwable th3) {
                    }
                }
                return "";
            }
        } catch (Throwable th4) {
        }
    }

    private static void writeSmall(File file, String str) {
        try {
            OutputStreamWriter outputStreamWriter = new OutputStreamWriter(new FileOutputStream(file, false), "UTF-8");
            if (str == null) {
                str = "";
            }
            outputStreamWriter.write(str);
            outputStreamWriter.flush();
            outputStreamWriter.close();
        } catch (Throwable th) {
        }
    }

    private static void postNotification(Context context, String str, String str2) {
        try {
            NotificationManager notificationManager = (NotificationManager) context.getSystemService("notification");
            if (notificationManager == null) {
                return;
            }
            if (Build.VERSION.SDK_INT >= 26) {
                notificationManager.createNotificationChannel(new NotificationChannel(CHANNEL_ID, "自动化提醒", 3));
            }
            Intent intent = new Intent(context, (Class<?>) MainActivity.class);
            intent.setFlags(335544320);
            PendingIntent activity = PendingIntent.getActivity(context, 0, intent, 134217728 | 67108864);
            Notification.Builder builder = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(context, CHANNEL_ID) : new Notification.Builder(context);
            if (str == null) {
                str = "工作台自动化";
            }
            Notification.Builder contentTitle = builder.setContentTitle(str);
            if (str2 == null) {
                str2 = "";
            }
            contentTitle.setContentText(str2).setSmallIcon(R.drawable.stat_notify_sync).setAutoCancel(true).setContentIntent(activity);
            notificationManager.notify((int) (System.currentTimeMillis() % 100000), builder.build());
        } catch (Throwable th) {
            Log.w(TAG, "发通知失败：" + th);
        }
    }
}
