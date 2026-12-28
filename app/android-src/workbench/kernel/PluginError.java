package com.local.workbench.kernel;

import com.local.workbench.core.Diagnostics;
import com.local.workbench.core.VectorStore;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public class PluginError extends RuntimeException {
    private final String code;

    public PluginError(String str, String str2) {
        super(str2 == null ? str : str2);
        this.code = str == null ? "E_INTERNAL" : str;
    }

    public PluginError(String str, String str2, Throwable th) {
        super(str2 == null ? str : str2, th);
        this.code = str == null ? "E_INTERNAL" : str;
    }

    public String getCode() {
        return this.code;
    }

    public int getStatus() {
        if (this.code == null) {
            return Diagnostics.MAX_LIMIT;
        }
        if ("E_PERMISSION".equals(this.code) || "E_SERVICE_UNDECLARED".equals(this.code) || "E_EVENT_NOT_DECLARED".equals(this.code) || "E_TOOL_NOT_DECLARED".equals(this.code) || "E_TOOL_FORBIDDEN".equals(this.code) || "E_EVENT_FORBIDDEN".equals(this.code) || "E_MANIFEST_NAMESPACE".equals(this.code) || "E_MANIFEST_EFFECT".equals(this.code)) {
            return 403;
        }
        if ("E_NOT_FOUND".equals(this.code) || "E_METHOD_NOT_FOUND".equals(this.code) || "E_TOOL_NOT_FOUND".equals(this.code) || "E_SERVICE_NOT_FOUND".equals(this.code)) {
            return 404;
        }
        if ("E_CONFLICT".equals(this.code) || "E_BLOCKED".equals(this.code) || "E_DEPENDENCY_CYCLE".equals(this.code) || "E_SERVICE_VERSION".equals(this.code)) {
            return 409;
        }
        if ("E_UNAVAILABLE".equals(this.code) || PluginHost.CODE_TIMEOUT.equals(this.code)) {
            return 503;
        }
        return "E_INTERNAL".equals(this.code) ? Diagnostics.MAX_LIMIT : VectorStore.CHUNK_TARGET;
    }
}
