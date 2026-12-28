package com.local.workbench;

import android.R;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class WorkbenchService extends Service {
    public static final String ACTION_HOLD = "com.local.workbench.HOLD_BG";
    public static final String ACTION_RELEASE = "com.local.workbench.RELEASE_BG";
    public static final String ACTION_START = "com.local.workbench.START_BG";
    public static final String ACTION_STOP = "com.local.workbench.STOP_BG";
    private static final String CHANNEL_ID = "wb_bg";
    private static final int NOTIF_ID = 1001;
    public static final String TAG = "wb-service";
    private volatile boolean stopRequested;
    private static final Object HOLD_LOCK = new Object();
    private static int sHoldCount = 0;
    private static volatile boolean sRunning = false;

    @Override // android.app.Service
    public void onCreate() {
        super.onCreate();
        sRunning = true;
        try {
            createChannel(this);
            startForeground(NOTIF_ID, buildNotification(this));
        } catch (Throwable th) {
            Log.w(TAG, "前台通知启动失败：" + th);
        }
        new Thread(new Runnable() { // from class: com.local.workbench.WorkbenchService.1
            @Override // java.lang.Runnable
            public void run() {
                try {
                    Thread.sleep(1200L);
                } catch (InterruptedException e) {
                }
                if (WorkbenchService.this.stopRequested) {
                    return;
                }
                AppCore.ensureQuietly(WorkbenchService.this);
                AndroidAutomation.startLoop(WorkbenchService.this);
                Log.i(WorkbenchService.TAG, "核心初始化：" + (AppCore.ready() ? "ok" : "失败 " + AppCore.lastError()));
            }
        }, "wb-bg-init").start();
    }

    @Override // android.app.Service
    public int onStartCommand(Intent intent, int i, int i2) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            this.stopRequested = true;
            BgPrefs.setKeepAlive(this, false);
            resetHolds();
            stopForeground(true);
            stopSelf();
            return 2;
        }
        if (!ACTION_HOLD.equals(action) && !ACTION_RELEASE.equals(action)) {
            return 1;
        }
        if (holdCount() <= 0 && !BgPrefs.keepAlive(this)) {
            stopForeground(true);
            stopSelf();
            return 2;
        }
        try {
            startForeground(NOTIF_ID, buildNotification(this));
        } catch (Throwable th) {
            Log.w(TAG, "前台通知刷新失败：" + th);
        }
        return 1;
    }

    @Override // android.app.Service
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override // android.app.Service
    public void onDestroy() {
        this.stopRequested = true;
        sRunning = false;
        resetHolds();
        try {
            stopForeground(true);
        } catch (Throwable th) {
        }
        super.onDestroy();
    }

    private static void createChannel(Context context) {
        NotificationManager notificationManager;
        if (Build.VERSION.SDK_INT >= 26 && (notificationManager = (NotificationManager) context.getSystemService("notification")) != null) {
            NotificationChannel notificationChannel = new NotificationChannel(CHANNEL_ID, "后台运行", 2);
            notificationChannel.setDescription("工作台在后台抓取与整理数据时显示");
            notificationChannel.setShowBadge(false);
            notificationManager.createNotificationChannel(notificationChannel);
        }
    }

    private static Notification buildNotification(Context context) {
        Intent intent = new Intent(context, (Class<?>) MainActivity.class);
        intent.setFlags(335544320);
        PendingIntent activity = PendingIntent.getActivity(context, 0, intent, pendingFlags());
        Intent intent2 = new Intent(context, (Class<?>) WorkbenchService.class);
        intent2.setAction(ACTION_STOP);
        PendingIntent service = PendingIntent.getService(context, 1, intent2, pendingFlags());
        boolean z = holdCount() > 0;
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(context, CHANNEL_ID) : new Notification.Builder(context);
        builder.setContentTitle(z ? "私人工作台正在生成…" : "私人工作台").setContentText(z ? "生成期间保持后台运行，完成后自动收起" : "后台运行中：抓取与整理不会停").setSmallIcon(R.drawable.stat_notify_sync).setOngoing(true).setContentIntent(activity).addAction(new Notification.Action.Builder(R.drawable.ic_menu_close_clear_cancel, "停止常驻", service).build());
        return builder.build();
    }

    private static int pendingFlags() {
        return 201326592;
    }

    public static void start(Context context) {
        try {
            Intent intent = new Intent(context, (Class<?>) WorkbenchService.class);
            intent.setAction(ACTION_START);
            if (Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Throwable th) {
            Log.w(TAG, "启动常驻失败：" + th);
        }
    }

    public static void stop(Context context) {
        try {
            Intent intent = new Intent(context, (Class<?>) WorkbenchService.class);
            intent.setAction(ACTION_STOP);
            context.startService(intent);
        } catch (Throwable th) {
        }
    }

    public static synchronized int hold(Context context) {
        int i;
        synchronized (HOLD_LOCK) {
            sHoldCount++;
            i = sHoldCount;
        }
        try {
            Intent intent = new Intent(context, (Class<?>) WorkbenchService.class);
            intent.setAction(ACTION_HOLD);
            if (!sRunning && Build.VERSION.SDK_INT >= 26) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Throwable th) {
            Log.w(TAG, "临时保活启动失败：" + th);
        }
        return i;
    }

    public static synchronized int release(Context context) {
        int i;
        synchronized (HOLD_LOCK) {
            if (sHoldCount > 0) {
                sHoldCount--;
            }
            i = sHoldCount;
        }
        try {
            if (!sRunning) {
                return i;
            }
            if (i <= 0 && !BgPrefs.keepAlive(context)) {
                context.stopService(new Intent(context, (Class<?>) WorkbenchService.class));
            } else {
                Intent intent = new Intent(context, (Class<?>) WorkbenchService.class);
                intent.setAction(ACTION_RELEASE);
                context.startService(intent);
            }
        } catch (Throwable th) {
            Log.w(TAG, "临时保活释放失败：" + th);
        }
        return i;
    }

    static int holdCount() {
        int i;
        synchronized (HOLD_LOCK) {
            i = sHoldCount;
        }
        return i;
    }

    private static void resetHolds() {
        synchronized (HOLD_LOCK) {
            sHoldCount = 0;
        }
    }
}
