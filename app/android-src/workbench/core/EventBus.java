package com.local.workbench.core;

import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
@Deprecated
public final class EventBus {
    private final com.local.workbench.kernel.EventBus delegate = new com.local.workbench.kernel.EventBus();

    public interface Listener {
        void onEvent(String str, Object obj);
    }

    public EventBus(ModuleRegistry moduleRegistry) {
    }

    public com.local.workbench.kernel.EventBus delegate() {
        return this.delegate;
    }

    public void subscribe(String str, final String str2, final Listener listener) {
        if (listener == null) {
            return;
        }
        this.delegate.subscribe(str, str2, new com.local.workbench.kernel.EventBus.Sink() { // from class: com.local.workbench.core.EventBus.1
            @Override // com.local.workbench.kernel.EventBus.Sink
            public void onEvent(JSONObject jSONObject) {
                listener.onEvent(str2, jSONObject);
            }
        });
    }

    public void unsubscribe(String str, String str2, Listener listener) {
        this.delegate.unsubscribePlugin(str);
    }

    public void unsubscribePlugin(String str) {
        this.delegate.unsubscribePlugin(str);
    }

    public int subscriberCount(String str) {
        return this.delegate.subscriberCount(str);
    }

    public int emit(String str, String str2, Object obj) {
        return this.delegate.publish(str2, obj instanceof JSONObject ? (JSONObject) obj : null);
    }
}
