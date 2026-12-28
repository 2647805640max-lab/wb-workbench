package com.local.workbench.core;

import com.local.workbench.kernel.PluginHost;
import java.util.List;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
@Deprecated
public final class ToolRegistry {
    private final com.local.workbench.kernel.ToolRegistry delegate;

    public interface ToolImpl {
        Object run(Object obj) throws Exception;
    }

    public ToolRegistry(ModuleRegistry moduleRegistry, PluginHost.StateSource stateSource) {
        this.delegate = new com.local.workbench.kernel.ToolRegistry(moduleRegistry, stateSource);
    }

    public com.local.workbench.kernel.ToolRegistry delegate() {
        return this.delegate;
    }

    public synchronized void register(String str, String str2, JSONObject jSONObject, final ToolImpl toolImpl) {
        this.delegate.register(str, str2, jSONObject, toolImpl == null ? null : new com.local.workbench.kernel.ToolRegistry.ToolImpl() { // from class: com.local.workbench.core.ToolRegistry.1
            @Override // com.local.workbench.kernel.ToolRegistry.ToolImpl
            public Object run(Object obj) throws Exception {
                return toolImpl.run(obj);
            }
        });
    }

    public synchronized void unregisterPlugin(String str) {
        this.delegate.unregisterPlugin(str);
    }

    public synchronized boolean has(String str) {
        return this.delegate.has(str);
    }

    public synchronized List<String> ids() {
        return this.delegate.ids();
    }
}
