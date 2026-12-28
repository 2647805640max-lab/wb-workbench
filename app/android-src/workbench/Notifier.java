package com.local.workbench;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
final class Notifier {
    private static final String CH_HIGH = "wb_task_high";
    private static final String CH_LOW = "wb_task_low";

    private Notifier() {
    }

    static void ensureChannels(Context context) {
        NotificationManager notificationManager;
        if (Build.VERSION.SDK_INT >= 26 && (notificationManager = (NotificationManager) context.getSystemService("notification")) != null) {
            try {
                NotificationChannel notificationChannel = new NotificationChannel(CH_HIGH, "任务完成（弹窗）", 4);
                notificationChannel.setDescription("PC 上的任务跑完时弹出横幅并提醒");
                notificationChannel.enableVibration(true);
                notificationChannel.setShowBadge(true);
                notificationManager.createNotificationChannel(notificationChannel);
                NotificationChannel notificationChannel2 = new NotificationChannel(CH_LOW, "任务完成（静默）", 2);
                notificationChannel2.setDescription("只进通知栏，不响不震");
                notificationChannel2.setShowBadge(true);
                notificationManager.createNotificationChannel(notificationChannel2);
            } catch (Throwable th) {
            }
        }
    }

    static boolean granted(Context context) {
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                return context.checkSelfPermission("android.permission.POST_NOTIFICATIONS") == 0;
            }
            NotificationManager notificationManager = (NotificationManager) context.getSystemService("notification");
            return notificationManager == null || notificationManager.areNotificationsEnabled();
        } catch (Throwable th) {
            return false;
        }
    }

    static int post(Context context, String str, String str2, boolean z) {
        Notification.Builder builder;
        if (str == null || str.length() == 0) {
            str = "PC 任务完成";
        }
        if (str2 == null) {
            str2 = "";
        }
        ensureChannels(context);
        try {
            NotificationManager notificationManager = (NotificationManager) context.getSystemService("notification");
            if (notificationManager == null) {
                return -1;
            }
            int iCurrentTimeMillis = (int) (System.currentTimeMillis() % 100000);
            Intent intent = new Intent(context, (Class<?>) MainActivity.class);
            intent.setFlags(805306368);
            PendingIntent activity = PendingIntent.getActivity(context, iCurrentTimeMillis, intent, 201326592);
            if (Build.VERSION.SDK_INT >= 26) {
                builder = new Notification.Builder(context, z ? CH_HIGH : CH_LOW);
            } else {
                builder = new Notification.Builder(context);
                builder.setPriority(z ? 1 : -1);
                if (z) {
                    builder.setDefaults(-1);
                }
            }
            builder.setSmallIcon(context.getApplicationInfo().icon).setContentTitle(str).setContentText(str2).setStyle(new Notification.BigTextStyle().bigText(str2)).setContentIntent(activity).setAutoCancel(true).setWhen(System.currentTimeMillis());
            notificationManager.notify(iCurrentTimeMillis, builder.build());
            return iCurrentTimeMillis;
        } catch (Throwable th) {
            return -1;
        }
    }
}
