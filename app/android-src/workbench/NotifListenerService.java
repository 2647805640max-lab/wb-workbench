package com.local.workbench;

import android.app.Notification;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.os.Bundle;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import com.local.workbench.core.LlmService;
import com.local.workbench.inbox.Inbox;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class NotifListenerService extends NotificationListenerService {
    private static final String TAG = "wb-notif";

    public static boolean granted(Context context) {
        try {
            String string = Settings.Secure.getString(context.getContentResolver(), "enabled_notification_listeners");
            if (string != null && string.length() != 0) {
                String packageName = context.getPackageName();
                for (String str : string.split(":")) {
                    if (str != null && str.startsWith(packageName + "/")) {
                        return true;
                    }
                }
                return false;
            }
            return false;
        } catch (Throwable th) {
        }
    }

    public static void openSettings(Context context) {
        try {
            Intent intent = new Intent("android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS");
            intent.addFlags(268435456);
            context.startActivity(intent);
        } catch (Throwable th) {
            Log.w(TAG, "打不开通知使用权设置：" + th);
        }
    }

    @Override // android.service.notification.NotificationListenerService
    public void onNotificationPosted(StatusBarNotification statusBarNotification) {
        try {
            handle(statusBarNotification);
        } catch (Throwable th) {
        }
    }

    @Override // android.service.notification.NotificationListenerService
    public void onListenerConnected() {
        super.onListenerConnected();
        Log.i(TAG, "通知监听已连接");
    }

    private void handle(StatusBarNotification statusBarNotification) {
        Context applicationContext;
        String packageName;
        Notification notification;
        if (statusBarNotification == null || (applicationContext = getApplicationContext()) == null || !BgPrefs.notifEnabled(applicationContext) || (packageName = statusBarNotification.getPackageName()) == null || packageName.equals(applicationContext.getPackageName()) || (notification = statusBarNotification.getNotification()) == null || (notification.flags & 2) != 0 || (notification.flags & LlmService.DEFAULT_MAX_TOKENS) != 0) {
            return;
        }
        Inbox inboxForFiles = Inbox.forFiles(applicationContext.getFilesDir());
        if (inboxForFiles.notifAllowed(packageName)) {
            Bundle bundle = notification.extras;
            String strFirstNonEmpty = firstNonEmpty(text(bundle, "android.title"), text(bundle, "android.title.big"));
            String strFirstNonEmpty2 = firstNonEmpty(text(bundle, "android.text"), text(bundle, "android.bigText"), text(bundle, "android.subText"), text(bundle, "android.infoText"), text(bundle, "android.summaryText"), lines(bundle));
            boolean z = strFirstNonEmpty.length() == 0 && strFirstNonEmpty2.length() == 0;
            if (z) {
                strFirstNonEmpty = "（这条通知没有可读文本）";
            }
            inboxForFiles.addNotification(packageName, labelOf(applicationContext, packageName), strFirstNonEmpty, strFirstNonEmpty2, statusBarNotification.getPostTime() > 0 ? statusBarNotification.getPostTime() : notification.when, z);
        }
    }

    private static String text(Bundle bundle, String str) {
        if (bundle == null) {
            return "";
        }
        try {
            return str(bundle.getCharSequence(str)).trim();
        } catch (Throwable th) {
            return "";
        }
    }

    private static String lines(Bundle bundle) {
        if (bundle == null) {
            return "";
        }
        try {
            CharSequence[] charSequenceArray = bundle.getCharSequenceArray("android.textLines");
            if (charSequenceArray == null) {
                return "";
            }
            StringBuilder sb = new StringBuilder();
            for (CharSequence charSequence : charSequenceArray) {
                String strTrim = str(charSequence).trim();
                if (strTrim.length() != 0) {
                    if (sb.length() > 0) {
                        sb.append(" / ");
                    }
                    sb.append(strTrim);
                    if (sb.length() > 500) {
                        break;
                    }
                }
            }
            return sb.toString();
        } catch (Throwable th) {
            return "";
        }
    }

    private static String firstNonEmpty(String... strArr) {
        if (strArr == null) {
            return "";
        }
        for (String str : strArr) {
            if (str != null && str.length() > 0) {
                return str;
            }
        }
        return "";
    }

    private static String str(CharSequence charSequence) {
        return charSequence == null ? "" : charSequence.toString();
    }

    private static String labelOf(Context context, String str) {
        try {
            PackageManager packageManager = context.getPackageManager();
            return String.valueOf(packageManager.getApplicationLabel(packageManager.getApplicationInfo(str, 0)));
        } catch (Throwable th) {
            return "";
        }
    }

    public static List<String[]> installedAppsWithNotifications(Context context) {
        String str;
        ArrayList arrayList = new ArrayList();
        try {
            PackageManager packageManager = context.getPackageManager();
            List<ResolveInfo> listQueryIntentActivities = packageManager.queryIntentActivities(new Intent("android.intent.action.MAIN").addCategory("android.intent.category.LAUNCHER"), 0);
            TreeMap treeMap = new TreeMap();
            for (ResolveInfo resolveInfo : listQueryIntentActivities) {
                if (resolveInfo != null && resolveInfo.activityInfo != null && (str = resolveInfo.activityInfo.packageName) != null && !str.equals(context.getPackageName())) {
                    String strValueOf = String.valueOf(resolveInfo.loadLabel(packageManager));
                    treeMap.put(strValueOf + "\u0000" + str, strValueOf);
                }
            }
            for (Map.Entry entry : treeMap.entrySet()) {
                String str2 = (String) entry.getKey();
                arrayList.add(new String[]{str2.substring(str2.indexOf(0) + 1), (String) entry.getValue()});
            }
        } catch (Throwable th) {
        }
        return arrayList;
    }
}
