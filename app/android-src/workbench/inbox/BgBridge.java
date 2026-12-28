package com.local.workbench.inbox;

import java.util.Collections;
import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class BgBridge {
    public static volatile Impl impl;

    public interface Impl {
        boolean bootStart();

        List<String[]> installedApps();

        boolean keepAlive();

        boolean notifEnabled();

        boolean notifGranted();

        void setBootStart(boolean z);

        void setKeepAlive(boolean z);

        void setNotifEnabled(boolean z);

        void startService();

        void stopService();
    }

    private BgBridge() {
    }

    public static boolean notifGranted() {
        try {
            return impl != null && impl.notifGranted();
        } catch (Throwable th) {
            return false;
        }
    }

    public static boolean notifEnabled() {
        try {
            return impl != null && impl.notifEnabled();
        } catch (Throwable th) {
            return false;
        }
    }

    public static void setNotifEnabled(boolean z) {
        try {
            if (impl != null) {
                impl.setNotifEnabled(z);
            }
        } catch (Throwable th) {
        }
    }

    public static boolean keepAlive() {
        try {
            return impl != null && impl.keepAlive();
        } catch (Throwable th) {
            return false;
        }
    }

    public static void setKeepAlive(boolean z) {
        try {
            if (impl != null) {
                impl.setKeepAlive(z);
            }
        } catch (Throwable th) {
        }
        try {
            if (impl == null) {
                return;
            }
            if (!z) {
                impl.stopService();
            } else {
                impl.startService();
            }
        } catch (Throwable th2) {
        }
    }

    public static boolean bootStart() {
        try {
            return impl != null && impl.bootStart();
        } catch (Throwable th) {
            return false;
        }
    }

    public static void setBootStart(boolean z) {
        try {
            if (impl != null) {
                impl.setBootStart(z);
            }
        } catch (Throwable th) {
        }
    }

    public static List<String[]> installedApps() {
        try {
            List<String[]> listInstalledApps = impl == null ? null : impl.installedApps();
            return listInstalledApps == null ? Collections.emptyList() : listInstalledApps;
        } catch (Throwable th) {
            return Collections.emptyList();
        }
    }
}
