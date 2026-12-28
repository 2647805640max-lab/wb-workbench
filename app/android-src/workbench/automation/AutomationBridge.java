package com.local.workbench.automation;

import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AutomationBridge {
    public static volatile Impl impl;

    public interface Impl {
        JSONObject runNow(Rule rule);
    }

    private AutomationBridge() {
    }

    public static JSONObject runNow(Rule rule) {
        JSONObject jSONObject = new JSONObject();
        try {
            if (impl == null) {
                jSONObject.put("ok", false);
                jSONObject.put("message", "自动化引擎未就绪（App 侧没有注入执行器）");
                return jSONObject;
            }
            JSONObject jSONObjectRunNow = impl.runNow(rule);
            return jSONObjectRunNow == null ? jSONObject.put("ok", false) : jSONObjectRunNow;
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("message", String.valueOf(th));
            } catch (Throwable th2) {
            }
            return jSONObject;
        }
    }
}
