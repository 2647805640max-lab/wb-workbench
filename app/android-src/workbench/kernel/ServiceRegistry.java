package com.local.workbench.kernel;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ServiceRegistry {
    private final Map<String, Entry> services = new LinkedHashMap();

    public interface ServiceImpl {
        Object call(String str, Object[] objArr) throws Exception;

        boolean hasMethod(String str);
    }

    public static final class ServiceException extends RuntimeException {
        public final String code;

        public ServiceException(String str, String str2) {
            super(str2);
            this.code = str == null ? "E_SERVICE_FAILED" : str;
        }

        public ServiceException(String str, String str2, Throwable th) {
            super(str2, th);
            this.code = str == null ? "E_SERVICE_FAILED" : str;
        }

        public String getCode() {
            return this.code;
        }
    }

    public static final class Entry {
        public final boolean declared;
        public final String id;
        public final ServiceImpl impl;
        public final boolean implemented;
        public final JSONObject meta;
        public final String pluginId;

        Entry(String str, String str2, JSONObject jSONObject, boolean z, boolean z2, ServiceImpl serviceImpl) {
            this.id = str2;
            this.pluginId = str;
            this.meta = jSONObject == null ? new JSONObject() : jSONObject;
            this.declared = z;
            this.implemented = z2;
            this.impl = serviceImpl;
        }

        public String getId() {
            return this.id;
        }

        public String getPluginId() {
            return this.pluginId;
        }

        public JSONObject getMeta() {
            return this.meta;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("plugin", this.pluginId);
                jSONObject.put("declared", this.declared);
                jSONObject.put("implemented", this.implemented);
                jSONObject.put("meta", this.meta);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public synchronized void declare(String str, String str2, JSONObject jSONObject) {
        if (str == null || str2 == null) {
            return;
        }
        Entry entry = this.services.get(str2);
        if (entry != null && !entry.pluginId.equals(str)) {
            throw new PluginError("E_MANIFEST_NAMESPACE", "服务 id 已被占用：" + str2);
        }
        this.services.put(str2, new Entry(str, str2, jSONObject, true, entry != null && entry.implemented, entry == null ? null : entry.impl));
    }

    public synchronized void register(String str, String str2, JSONObject jSONObject) {
        try {
            if (str == null || str2 == null) {
                throw new PluginError("E_SERVICE_UNDECLARED", "服务 id 不能为空");
            }
            if (!str2.startsWith(str + ".")) {
                throw new PluginError("E_MANIFEST_NAMESPACE", "服务 id 必须以 " + str + ". 开头：" + str2);
            }
            Entry entry = this.services.get(str2);
            if (entry != null && !entry.pluginId.equals(str)) {
                throw new PluginError("E_MANIFEST_NAMESPACE", "服务 id 已被别的插件占用：" + str2);
            }
            this.services.put(str2, new Entry(str, str2, jSONObject, true, true, entry == null ? null : entry.impl));
        } catch (Throwable th) {
            throw th;
        }
    }

    public synchronized void bindImpl(String str, String str2, ServiceImpl serviceImpl) {
        try {
            if (str == null || str2 == null) {
                throw new PluginError("E_SERVICE_UNDECLARED", "服务 id 不能为空");
            }
            Entry entry = this.services.get(str2);
            if (entry != null) {
                if (!entry.pluginId.equals(str)) {
                    throw new PluginError("E_MANIFEST_NAMESPACE", "服务 " + str2 + " 属于插件 " + entry.pluginId + "，不能由 " + str + " 绑定实现");
                }
                this.services.put(str2, new Entry(str, str2, entry.meta, true, serviceImpl != null, serviceImpl));
            } else {
                if (!str2.startsWith(str + ".")) {
                    throw new PluginError("E_MANIFEST_NAMESPACE", "服务 id 必须以 " + str + ". 开头：" + str2);
                }
                this.services.put(str2, new Entry(str, str2, null, true, serviceImpl != null, serviceImpl));
            }
        } catch (Throwable th) {
            throw th;
        }
    }

    public synchronized void unregisterPlugin(String str) {
        if (str == null) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        for (Map.Entry<String, Entry> entry : this.services.entrySet()) {
            if (str.equals(entry.getValue().pluginId)) {
                arrayList.add(entry.getKey());
            }
        }
        for (int i = 0; i < arrayList.size(); i++) {
            this.services.remove(arrayList.get(i));
        }
    }

    public synchronized void clear() {
        this.services.clear();
    }

    public synchronized List<Entry> list() {
        return new ArrayList(this.services.values());
    }

    public synchronized Entry get(String str) {
        if (str == null) {
            return null;
        }
        return this.services.get(str);
    }

    public synchronized List<Entry> listByPlugin(String str) {
        ArrayList arrayList;
        arrayList = new ArrayList();
        for (Entry entry : this.services.values()) {
            if (entry.pluginId.equals(str)) {
                arrayList.add(entry);
            }
        }
        return arrayList;
    }

    public synchronized List<String> ids() {
        return new ArrayList(this.services.keySet());
    }

    public synchronized int size() {
        return this.services.size();
    }

    public synchronized boolean isDeclared(String str, String str2) {
        Entry entry;
        entry = this.services.get(str2);
        return entry != null && entry.declared && entry.pluginId.equals(str);
    }

    public synchronized boolean isImplemented(String str) {
        Entry entry;
        entry = this.services.get(str);
        return entry != null && entry.implemented;
    }

    /* JADX WARN: Code duplicated, block: B:10:0x0010  */
    public synchronized boolean has(String str) {
        boolean z;
        if (str == null) {
            z = false;
        } else if (this.services.containsKey(str)) {
            z = true;
        } else {
            z = false;
        }
        return z;
    }

    public Object call(String str, String str2, Object[] objArr) {
        Entry entry = get(str);
        if (entry == null) {
            throw new ServiceException("E_SERVICE_NOT_FOUND", "服务不存在：" + str);
        }
        if (entry.impl == null) {
            throw new ServiceException("E_SERVICE_NOT_FOUND", "服务还没有实现：" + str);
        }
        try {
            if (!entry.impl.hasMethod(str2)) {
                throw new ServiceException("E_METHOD_NOT_FOUND", "服务 " + str + " 没有方法 " + str2);
            }
            try {
                ServiceImpl serviceImpl = entry.impl;
                if (objArr == null) {
                    objArr = new Object[0];
                }
                return serviceImpl.call(str2, objArr);
            } catch (Throwable th) {
                throw new ServiceException("E_SERVICE_FAILED", "服务 " + str + "." + str2 + " 执行失败：" + th, th);
            }
        } catch (Throwable th2) {
            throw new ServiceException("E_SERVICE_FAILED", "服务方法检查失败：" + th2, th2);
        }
    }
}
