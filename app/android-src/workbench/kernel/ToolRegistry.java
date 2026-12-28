package com.local.workbench.kernel;

import com.local.workbench.core.ModuleRegistry;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ToolRegistry {
    public static final String HOST_CALLER = "shell";
    public static final String LLM_CALLER = "llm";
    private final ModuleRegistry modules;
    private final PluginHost.StateSource states;
    private final Map<String, Entry> tools = new LinkedHashMap();

    public interface ToolImpl {
        Object run(Object obj) throws Exception;
    }

    public static final class Entry {
        public final String id;
        public final ToolImpl impl;
        public final JSONObject name;
        public final String pluginId;

        Entry(String str, String str2, JSONObject jSONObject, ToolImpl toolImpl) {
            this.id = str;
            this.pluginId = str2;
            this.name = jSONObject == null ? new JSONObject() : jSONObject;
            this.impl = toolImpl;
        }

        public String getId() {
            return this.id;
        }

        public String getPluginId() {
            return this.pluginId;
        }

        public JSONObject getName() {
            return this.name;
        }
    }

    public ToolRegistry(ModuleRegistry moduleRegistry, PluginHost.StateSource stateSource) {
        this.modules = moduleRegistry;
        this.states = stateSource;
    }

    public synchronized void register(String str, String str2, JSONObject jSONObject, ToolImpl toolImpl) {
        try {
            if (str == null || str2 == null) {
                throw new PluginError("E_TOOL_UNDECLARED", "工具 id 不能为空");
            }
            if (!str2.startsWith(str + ".")) {
                throw new PluginError("E_MANIFEST_NAMESPACE", "工具 id 必须以 " + str + ". 开头：" + str2);
            }
            ModuleRegistry.Manifest manifest = this.modules == null ? null : this.modules.get(str);
            if (manifest == null || !manifest.hasTool(str2)) {
                throw new PluginError("E_TOOL_UNDECLARED", "插件 " + str + " 未在清单里声明工具 " + str2);
            }
            this.tools.put(str2, new Entry(str2, str, jSONObject, toolImpl));
        } catch (Throwable th) {
            throw th;
        }
    }

    public synchronized void declare(String str, String str2, JSONObject jSONObject) {
        if (str == null || str2 == null) {
            return;
        }
        Entry entry = this.tools.get(str2);
        if (entry != null && !entry.pluginId.equals(str)) {
            throw new PluginError("E_MANIFEST_NAMESPACE", "工具 id 已被占用：" + str2);
        }
        this.tools.put(str2, new Entry(str2, str, jSONObject, entry == null ? null : entry.impl));
    }

    public synchronized void unregisterPlugin(String str) {
        if (str == null) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        for (Map.Entry<String, Entry> entry : this.tools.entrySet()) {
            if (str.equals(entry.getValue().pluginId)) {
                arrayList.add(entry.getKey());
            }
        }
        for (int i = 0; i < arrayList.size(); i++) {
            this.tools.remove(arrayList.get(i));
        }
    }

    public synchronized Entry get(String str) {
        return str == null ? null : this.tools.get(str);
    }

    /* JADX WARN: Code duplicated, block: B:10:0x0010  */
    public synchronized boolean has(String str) {
        boolean z;
        if (str == null) {
            z = false;
        } else if (this.tools.containsKey(str)) {
            z = true;
        } else {
            z = false;
        }
        return z;
    }

    public synchronized List<String> ids() {
        return new ArrayList(this.tools.keySet());
    }

    public synchronized List<Entry> list() {
        return new ArrayList(this.tools.values());
    }

    public Object call(String str, Object obj, String str2) {
        Entry entry = get(str);
        if (entry == null) {
            throw new PluginError("E_TOOL_NOT_FOUND", "工具不存在：" + str);
        }
        if (!isHostCaller(str2)) {
            throw new PluginError("E_PERMISSION", "工具只能由宿主或 llm 通道调用");
        }
        String strStateOf = this.states == null ? null : this.states.stateOf(entry.pluginId);
        if (this.states == null) {
            throw new PluginError("E_UNAVAILABLE", "工具 " + str + " 所属插件状态未知（没有状态源），拒绝调用");
        }
        if (strStateOf == null || !PluginState.ACTIVE.equals(strStateOf)) {
            StringBuilder sbAppend = new StringBuilder().append("工具 ").append(str).append(" 所属插件未激活（");
            if (strStateOf == null) {
                strStateOf = "unknown";
            }
            throw new PluginError("E_UNAVAILABLE", sbAppend.append(strStateOf).append("）").toString());
        }
        checkInput(entry, obj);
        try {
            return entry.impl != null ? entry.impl.run(obj) : null;
        } catch (PluginError e) {
            throw e;
        } catch (Throwable th) {
            throw new PluginError("E_TOOL_FAILED", "工具 " + str + " 执行失败：" + msg(th), th);
        }
    }

    public static boolean isHostCaller(String str) {
        return "shell".equals(str) || "llm".equals(str);
    }

    private void checkInput(Entry entry, Object obj) {
        JSONObject jSONObject;
        ModuleRegistry.Manifest manifest = this.modules == null ? null : this.modules.get(entry.pluginId);
        if (manifest == null || (jSONObject = manifest.toolInput(entry.id)) == null || jSONObject.length() == 0) {
            return;
        }
        JSONObject jSONObject2 = obj instanceof JSONObject ? (JSONObject) obj : null;
        Iterator<String> itKeys = jSONObject.keys();
        while (itKeys.hasNext()) {
            String next = itKeys.next();
            Object objOpt = jSONObject2 == null ? null : jSONObject2.opt(next);
            if (objOpt == null || objOpt == JSONObject.NULL) {
                throw new PluginError("E_INVALID", "工具 " + entry.id + " 缺少参数：" + next);
            }
        }
    }

    private static String msg(Throwable th) {
        if (th == null) {
            return "未知错误";
        }
        String message = th.getMessage();
        if (message == null || message.length() == 0) {
            message = String.valueOf(th);
        }
        return message.replace("\n", " ");
    }
}
