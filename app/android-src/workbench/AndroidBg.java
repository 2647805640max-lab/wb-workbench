package com.local.workbench;

import android.content.Context;
import com.local.workbench.inbox.BgBridge;
import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AndroidBg implements BgBridge.Impl {
    private final Context ctx;

    public AndroidBg(Context context) {
        this.ctx = context.getApplicationContext() != null ? context.getApplicationContext() : context;
    }

    public static void install(Context context) {
        if (context == null) {
            return;
        }
        try {
            BgBridge.impl = new AndroidBg(context);
        } catch (Throwable th) {
        }
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public boolean notifGranted() {
        return NotifListenerService.granted(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public boolean notifEnabled() {
        return BgPrefs.notifEnabled(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public void setNotifEnabled(boolean z) {
        BgPrefs.setNotifEnabled(this.ctx, z);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public boolean keepAlive() {
        return BgPrefs.keepAlive(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public void setKeepAlive(boolean z) {
        BgPrefs.setKeepAlive(this.ctx, z);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public boolean bootStart() {
        return BgPrefs.bootStart(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public void setBootStart(boolean z) {
        BgPrefs.setBootStart(this.ctx, z);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public void startService() {
        WorkbenchService.start(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public void stopService() {
        WorkbenchService.stop(this.ctx);
    }

    @Override // com.local.workbench.inbox.BgBridge.Impl
    public List<String[]> installedApps() {
        return NotifListenerService.installedAppsWithNotifications(this.ctx);
    }
}
