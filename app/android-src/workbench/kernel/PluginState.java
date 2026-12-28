package com.local.workbench.kernel;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PluginState {
    public static final String ACTIVE = "active";
    public static final String AVAILABLE = "available";
    public static final String BLOCKED = "blocked";
    public static final String INSTALLED = "installed";
    public static final String UNINSTALLED = "uninstalled";

    private PluginState() {
    }

    public static boolean isValid(String str) {
        return AVAILABLE.equals(str) || INSTALLED.equals(str) || ACTIVE.equals(str) || BLOCKED.equals(str) || UNINSTALLED.equals(str);
    }

    public static String describe(String str) {
        if (AVAILABLE.equals(str)) {
            return "可用（未安装）";
        }
        if (INSTALLED.equals(str)) {
            return "已安装（未激活）";
        }
        if (ACTIVE.equals(str)) {
            return "已激活";
        }
        if (BLOCKED.equals(str)) {
            return "被阻塞（依赖未满足）";
        }
        return UNINSTALLED.equals(str) ? "已卸载" : "未知状态";
    }
}
