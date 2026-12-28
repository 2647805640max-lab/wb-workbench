package com.local.workbench;

import android.content.Context;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AppCore {
    private static volatile boolean initializing;
    private static volatile String lastError;
    private static volatile LocalServer server;

    private AppCore() {
    }

    public static LocalServer get() {
        return server;
    }

    public static String lastError() {
        return lastError == null ? "" : lastError;
    }

    public static boolean ready() {
        return server != null;
    }

    public static synchronized LocalServer ensure(Context context) {
        if (server != null) {
            return server;
        }
        if (context == null) {
            throw new IllegalStateException("没有 Context，无法初始化");
        }
        if (context.getApplicationContext() != null) {
            context = context.getApplicationContext();
        }
        initializing = true;
        try {
            Startup.stage("AppCore.ensure start");
            ModelManager.init(context);
            ModelManager.ensureFromAssets();
            ModelManager.ensureEmbedFromAssets();
            KeyStore.init(context);
            AndroidBg.install(context);
            AndroidAutomation.install(context);
            LocalServer localServer = new LocalServer(context);
            Startup.stage("AppCore LocalServer ok");
            localServer.start();
            Startup.stage("AppCore server bound=" + localServer.waitBound(3000L));
            server = localServer;
            lastError = null;
            initializing = false;
            return localServer;
        } catch (Throwable th) {
            try {
                lastError = String.valueOf(th);
                Startup.stage("AppCore.ensure failed: " + th);
                throw new IllegalStateException("核心初始化失败：" + th, th);
            } catch (Throwable th2) {
                initializing = false;
                throw th2;
            }
        }
    }

    public static void ensureQuietly(Context context) {
        try {
            ensure(context);
        } catch (Throwable th) {
        }
    }
}
