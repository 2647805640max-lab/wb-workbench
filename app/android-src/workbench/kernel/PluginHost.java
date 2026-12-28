package com.local.workbench.kernel;

import android.content.Context;
import com.local.workbench.core.Db;
import com.local.workbench.core.Diagnostics;
import com.local.workbench.core.ModuleRegistry;
import com.local.workbench.core.SemVer;
import com.local.workbench.core.VectorStore;
import com.local.workbench.pipeline.IntentRouter;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PluginHost {
    public static final String CODE_DEGRADED = "E_PLUGIN_DEGRADED";
    public static final String CODE_TIMEOUT = "E_TIMEOUT";
    public static final int DEFAULT_CALL_TIMEOUT_MS = 5000;
    public static final int DEFAULT_FAILURE_THRESHOLD = 3;
    public static final long DEFAULT_FUSE_RESET_MS = 60000;
    public static final String HOST_CALLER = "shell";
    public static final String LLM_CALLER = "llm";
    private volatile int callTimeoutMs;
    private final Db db;
    private volatile Dispatcher dispatcher;
    private final EventBus events;
    private volatile int failureThreshold;
    private volatile long fuseResetMs;
    private final Map<String, Fuse> fuses;
    private final EffectJournal journal;
    private final ModuleRegistry modules;
    private final ServiceRegistry services;
    private final ToolRegistry tools;
    public static final String[] BUILTIN_PLUGINS = {"chat", IntentRouter.TARGET_KNOWLEDGE, "news", "purify", "settings", "inbox", "automation", "imagegen", Diagnostics.PACKAGE_DIR};
    private static final ExecutorService CALL_EXECUTOR = Executors.newCachedThreadPool(new ThreadFactory() { // from class: com.local.workbench.kernel.PluginHost.1
        @Override // java.util.concurrent.ThreadFactory
        public Thread newThread(Runnable runnable) {
            Thread thread = new Thread(runnable, "wb-plugin-call");
            thread.setDaemon(true);
            return thread;
        }
    });
    public static final String[] LEGACY_PLUGIN_IDS = {"hello", "data-log", "dev-hello"};

    public interface CallerAwareDispatcher extends Dispatcher {
        JSONObject dispatchAs(String str, String str2, String str3, String str4, String str5, JSONObject jSONObject);
    }

    public interface Dispatcher {
        JSONObject dispatch(String str, String str2, String str3, String str4, JSONObject jSONObject);
    }

    public interface StateSource {
        String stateOf(String str);
    }

    static final class Fuse {
        int failures;
        String lastCode;
        boolean open;
        long openedAt;
        final String pluginId;
        boolean probing;

        Fuse(String str) {
            this.pluginId = str;
        }
    }

    public static final class PluginException extends Exception {
        public final String code;
        public final String pluginId;
        public final int status;
        public final String targetId;
        public final boolean timeout;

        public PluginException(String str, String str2) {
            this(str, PluginHost.statusOfCode(str), str2, null, null, false);
        }

        public PluginException(String str, int i, String str2) {
            this(str, i, str2, null, null, false);
        }

        public PluginException(String str, String str2, Throwable th) {
            this(str, PluginHost.statusOfCode(str), str2, null, null, false, th);
        }

        public PluginException(String str, int i, String str2, String str3, String str4, boolean z) {
            this(str, i, str2, str3, str4, z, null);
        }

        public PluginException(String str, int i, String str2, String str3, String str4, boolean z, Throwable th) {
            super(str2, th);
            this.code = str == null ? "E_INTERNAL" : str;
            this.status = i;
            this.pluginId = str3;
            this.targetId = str4;
            this.timeout = z;
        }

        public int getStatus() {
            return this.status;
        }

        public String getCode() {
            return this.code;
        }

        public String getPluginId() {
            return this.pluginId;
        }

        public String getTargetId() {
            return this.targetId;
        }

        public boolean isTimeout() {
            return this.timeout;
        }
    }

    public static int statusOfCode(String str) {
        if (str == null) {
            return Diagnostics.MAX_LIMIT;
        }
        if ("E_PERMISSION".equals(str)) {
            return 403;
        }
        if ("E_INVALID".equals(str)) {
            return VectorStore.CHUNK_TARGET;
        }
        if ("E_NOT_FOUND".equals(str) || "E_SERVICE_NOT_FOUND".equals(str) || "E_TOOL_NOT_FOUND".equals(str) || "E_EVENT_NOT_DECLARED".equals(str) || "E_METHOD_NOT_FOUND".equals(str)) {
            return 404;
        }
        if ("E_CONFLICT".equals(str) || "E_DEPENDENCY_CYCLE".equals(str)) {
            return 409;
        }
        if ("E_UNAVAILABLE".equals(str)) {
            return 503;
        }
        if (CODE_TIMEOUT.equals(str)) {
            return 504;
        }
        if (CODE_DEGRADED.equals(str)) {
            return 503;
        }
        return Diagnostics.MAX_LIMIT;
    }

    public static final class PluginInfo {
        public final boolean degraded;
        public final JSONArray dependencies;
        public final JSONObject effects;
        public final JSONArray events;
        public final JSONObject fuse;
        public final String id;
        public final JSONObject name;
        public final JSONArray services;
        public final String state;
        public final JSONArray tools;
        public final String version;

        PluginInfo(String str, JSONObject jSONObject, String str2, String str3, JSONArray jSONArray, JSONArray jSONArray2, JSONArray jSONArray3, JSONArray jSONArray4, JSONObject jSONObject2) {
            this(str, jSONObject, str2, str3, jSONArray, jSONArray2, jSONArray3, jSONArray4, jSONObject2, null);
        }

        PluginInfo(String str, JSONObject jSONObject, String str2, String str3, JSONArray jSONArray, JSONArray jSONArray2, JSONArray jSONArray3, JSONArray jSONArray4, JSONObject jSONObject2, JSONObject jSONObject3) {
            this.id = str;
            this.name = jSONObject == null ? new JSONObject() : jSONObject;
            this.version = str2 == null ? "" : str2;
            this.state = str3;
            this.services = jSONArray == null ? new JSONArray() : jSONArray;
            this.events = jSONArray2 == null ? new JSONArray() : jSONArray2;
            this.tools = jSONArray3 == null ? new JSONArray() : jSONArray3;
            this.dependencies = jSONArray4 == null ? new JSONArray() : jSONArray4;
            this.effects = jSONObject2 == null ? new JSONObject() : jSONObject2;
            this.fuse = jSONObject3 == null ? new JSONObject() : jSONObject3;
            this.degraded = "open".equals(this.fuse.optString(EffectJournal.KIND_STATE, "closed"));
        }

        public String getId() {
            return this.id;
        }

        public String getState() {
            return this.state;
        }

        public JSONObject getName() {
            return this.name;
        }

        public String getVersion() {
            return this.version;
        }

        public JSONArray getServices() {
            return this.services;
        }

        public JSONArray getEvents() {
            return this.events;
        }

        public JSONArray getTools() {
            return this.tools;
        }

        public JSONArray getDependencies() {
            return this.dependencies;
        }

        public JSONObject getEffects() {
            return this.effects;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("name", this.name);
                jSONObject.put("version", this.version);
                jSONObject.put(EffectJournal.KIND_STATE, this.state);
                jSONObject.put("services", this.services);
                jSONObject.put("events", this.events);
                jSONObject.put("tools", this.tools);
                jSONObject.put("dependencies", this.dependencies);
                jSONObject.put("effects", this.effects);
                jSONObject.put("degraded", Boolean.valueOf(this.degraded));
                jSONObject.put("fuse", this.fuse);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public PluginHost(Db db, ModuleRegistry moduleRegistry) {
        this.fuses = new LinkedHashMap();
        this.callTimeoutMs = 5000;
        this.failureThreshold = 3;
        this.fuseResetMs = DEFAULT_FUSE_RESET_MS;
        this.db = db;
        this.modules = moduleRegistry;
        this.services = new ServiceRegistry();
        this.events = new EventBus();
        this.journal = new EffectJournal(db);
        this.tools = new ToolRegistry(moduleRegistry, new StateSource() { // from class: com.local.workbench.kernel.PluginHost.2
            @Override // com.local.workbench.kernel.PluginHost.StateSource
            public String stateOf(String str) {
                return PluginHost.this.stateOf(str);
            }
        });
        this.callTimeoutMs = intProp("wb.plugin.timeout.ms", 5000);
        this.failureThreshold = intProp("wb.plugin.fuse.threshold", 3);
        this.fuseResetMs = intProp("wb.plugin.fuse.reset.ms", 60000);
        try {
            pruneLegacyPlugins();
        } catch (Throwable th) {
        }
    }

    public PluginHost(Db db, Context context) {
        this(db, new ModuleRegistry(context));
        try {
            this.modules.reload();
        } catch (Throwable th) {
        }
    }

    public ServiceRegistry services() {
        return this.services;
    }

    public EventBus events() {
        return this.events;
    }

    public ToolRegistry tools() {
        return this.tools;
    }

    public EffectJournal journal() {
        return this.journal;
    }

    public ModuleRegistry modules() {
        return this.modules;
    }

    public void setDispatcher(Dispatcher dispatcher) {
        this.dispatcher = dispatcher;
    }

    public Dispatcher dispatcher() {
        return this.dispatcher;
    }

    private static int intProp(String str, int i) {
        int i2;
        try {
            String property = System.getProperty(str);
            return (property == null || property.trim().length() == 0 || (i2 = Integer.parseInt(property.trim())) < 0) ? i : i2;
        } catch (Throwable th) {
            return i;
        }
    }

    public void setCallTimeoutMs(int i) {
        this.callTimeoutMs = i;
    }

    public int callTimeoutMs() {
        return this.callTimeoutMs;
    }

    public void setFailureThreshold(int i) {
        if (i > 0) {
            this.failureThreshold = i;
        }
    }

    public int failureThreshold() {
        return this.failureThreshold;
    }

    public void setFuseResetMs(long j) {
        if (j < 0) {
            j = 0;
        }
        this.fuseResetMs = j;
    }

    public long fuseResetMs() {
        return this.fuseResetMs;
    }

    private synchronized Fuse fuseOf(String str) {
        if (str == null) {
            return null;
        }
        Fuse fuse = this.fuses.get(str);
        if (fuse == null) {
            fuse = new Fuse(str);
            this.fuses.put(str, fuse);
        }
        return fuse;
    }

    /* JADX WARN: Code duplicated, block: B:10:0x0010  */
    public synchronized boolean resetFuse(String str) {
        boolean z;
        if (str == null) {
            z = false;
        } else if (this.fuses.remove(str) != null) {
            z = true;
        } else {
            z = false;
        }
        return z;
    }

    private boolean halfOpen(Fuse fuse) {
        return fuse != null && fuse.open && this.fuseResetMs > 0 && System.currentTimeMillis() - fuse.openedAt >= this.fuseResetMs;
    }

    public synchronized boolean isDegraded(String str) {
        Fuse fuse;
        fuse = str == null ? null : this.fuses.get(str);
        return (fuse == null || !fuse.open || halfOpen(fuse)) ? false : true;
    }

    public synchronized JSONObject fuseStatus(String str) {
        JSONObject jSONObject;
        jSONObject = new JSONObject();
        Fuse fuse = str == null ? null : this.fuses.get(str);
        String str2 = "closed";
        if (fuse != null && fuse.open) {
            str2 = halfOpen(fuse) ? "half-open" : "open";
        }
        Object obj = str;
        if (str == null) {
            try {
                obj = JSONObject.NULL;
            } catch (Throwable th) {
            }
        }
        jSONObject.put("pluginId", obj);
        jSONObject.put(EffectJournal.KIND_STATE, str2);
        jSONObject.put("degraded", Boolean.valueOf("open".equals(str2)));
        jSONObject.put("failures", Integer.valueOf(fuse == null ? 0 : fuse.failures));
        jSONObject.put("threshold", Integer.valueOf(this.failureThreshold));
        long j = 0;
        jSONObject.put("openedAt", Long.valueOf(fuse == null ? 0L : fuse.openedAt));
        if (fuse != null && fuse.open && this.fuseResetMs > 0) {
            j = fuse.openedAt + this.fuseResetMs;
        }
        jSONObject.put("resetAt", Long.valueOf(j));
        jSONObject.put("lastCode", (fuse == null || fuse.lastCode == null) ? JSONObject.NULL : fuse.lastCode);
        jSONObject.put("timeoutMs", Integer.valueOf(this.callTimeoutMs));
        return jSONObject;
    }

    private PluginException fuseGuard(String str, String str2) {
        synchronized (this) {
            Fuse fuse = str == null ? null : this.fuses.get(str);
            if (fuse != null && fuse.open) {
                if (halfOpen(fuse) && !fuse.probing) {
                    fuse.probing = true;
                    return null;
                }
                return new PluginException(CODE_DEGRADED, 503, "插件 " + str + " 连续失败已被熔断，已停用它的服务 / 工具调用", str, str2, false);
            }
            return null;
        }
    }

    private synchronized void clearProbing(String str) {
        if (str == null) {
            return;
        }
        Fuse fuse = this.fuses.get(str);
        if (fuse != null) {
            fuse.probing = false;
        }
    }

    private void recordFailure(String str, String str2) {
        if (str == null) {
            return;
        }
        synchronized (this) {
            Fuse fuseFuseOf = fuseOf(str);
            fuseFuseOf.failures++;
            fuseFuseOf.lastCode = str2;
            if (fuseFuseOf.probing) {
                fuseFuseOf.probing = false;
                fuseFuseOf.open = true;
                fuseFuseOf.openedAt = System.currentTimeMillis();
            } else {
                if (fuseFuseOf.failures >= this.failureThreshold) {
                    fuseFuseOf.open = true;
                    fuseFuseOf.openedAt = System.currentTimeMillis();
                }
            }
        }
    }

    private void recordSuccess(String str) {
        if (str == null) {
            return;
        }
        synchronized (this) {
            Fuse fuse = str == null ? null : this.fuses.get(str);
            if (fuse == null) {
                return;
            }
            fuse.failures = 0;
            fuse.open = false;
            fuse.probing = false;
            fuse.openedAt = 0L;
        }
    }

    private static boolean isPluginFault(String str) {
        return "E_SERVICE_FAILED".equals(str) || "E_TOOL_FAILED".equals(str) || CODE_TIMEOUT.equals(str) || "E_BAD_RESULT".equals(str) || "E_INTERNAL".equals(str);
    }

    private Object callWithTimeout(Callable<Object> callable, String str, String str2, String str3) throws PluginException {
        int i = this.callTimeoutMs;
        if (i <= 0) {
            try {
                return callable.call();
            } catch (PluginException e) {
                throw e;
            } catch (Exception e2) {
                throw new PluginException(str3, Diagnostics.MAX_LIMIT, "插件 " + str + " 的 " + str2 + " 执行失败：" + msg(e2), str, str2, false, e2);
            }
        }
        try {
            Future futureSubmit = CALL_EXECUTOR.submit(callable);
            try {
                return futureSubmit.get(i, TimeUnit.MILLISECONDS);
            } catch (InterruptedException e3) {
                futureSubmit.cancel(true);
                Thread.currentThread().interrupt();
                throw new PluginException("E_INTERNAL", Diagnostics.MAX_LIMIT, "插件调用被中断：" + str + "." + str2, str, str2, false, e3);
            } catch (ExecutionException e4) {
                Throwable cause = e4.getCause();
                ExecutionException cause2 = e4;
                if (cause != null) {
                    cause2 = e4.getCause();
                }
                Throwable th = cause2;
                if (th instanceof PluginException) {
                    throw ((PluginException) th);
                }
                if (th instanceof PluginError) {
                    PluginError pluginError = (PluginError) th;
                    throw new PluginException(pluginError.getCode(), statusOfCode(pluginError.getCode()), pluginError.getMessage(), str, str2, false, th);
                }
                throw new PluginException(str3, Diagnostics.MAX_LIMIT, "插件 " + str + " 的 " + str2 + " 执行失败：" + msg(th), str, str2, false, th);
            } catch (TimeoutException e5) {
                futureSubmit.cancel(true);
                throw new PluginException(CODE_TIMEOUT, 504, "插件 " + str + " 的 " + str2 + " 调用超时（" + i + " ms）", str, str2, true);
            }
        } catch (Throwable th2) {
            throw new PluginException("E_INTERNAL", Diagnostics.MAX_LIMIT, "插件调用线程池不可用：" + msg(th2), str, str2, false, th2);
        }
    }

    public synchronized String stateOf(String str) {
        if (str == null) {
            return PluginState.AVAILABLE;
        }
        Db.Result resultQueryResult = this.db.queryResult("SELECT state FROM plugin_state WHERE plugin_id = ?", new Object[]{str});
        if (resultQueryResult != null && !resultQueryResult.rows.isEmpty()) {
            Object obj = resultQueryResult.rows.get(0)[0];
            String strValueOf = obj == null ? "" : String.valueOf(obj);
            if (!PluginState.isValid(strValueOf)) {
                strValueOf = PluginState.AVAILABLE;
            }
            return strValueOf;
        }
        return PluginState.AVAILABLE;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void setState(String str, String str2, String str3, boolean z) {
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (z) {
            this.db.exec("INSERT OR REPLACE INTO plugin_state(plugin_id, state, version, installed_at, updated_at) VALUES(?,?,?,?,?)", new Object[]{str, str2, str3, Long.valueOf(jCurrentTimeMillis), Long.valueOf(jCurrentTimeMillis)});
        } else if (this.db.exec("UPDATE plugin_state SET state = ?, version = ?, updated_at = ? WHERE plugin_id = ?", new Object[]{str2, str3, Long.valueOf(jCurrentTimeMillis), str}) <= 0) {
            this.db.exec("INSERT OR REPLACE INTO plugin_state(plugin_id, state, version, installed_at, updated_at) VALUES(?,?,?,?,?)", new Object[]{str, str2, str3, Long.valueOf(jCurrentTimeMillis), Long.valueOf(jCurrentTimeMillis)});
        }
    }

    public static boolean isBuiltin(String str) {
        if (str == null) {
            return false;
        }
        for (int i = 0; i < BUILTIN_PLUGINS.length; i++) {
            if (BUILTIN_PLUGINS[i].equals(str)) {
                return true;
            }
        }
        return false;
    }

    public synchronized boolean canAccessData(String str) {
        if (str == null) {
            return false;
        }
        String strStateOf = stateOf(str);
        if (PluginState.ACTIVE.equals(strStateOf)) {
            return true;
        }
        return PluginState.AVAILABLE.equals(strStateOf) && isBuiltin(str);
    }

    public synchronized void autoActivateBuiltins() {
        if (this.modules == null) {
            return;
        }
        for (int i = 0; i < BUILTIN_PLUGINS.length; i++) {
            String str = BUILTIN_PLUGINS[i];
            ModuleRegistry.Manifest manifest = this.modules.get(str);
            if (manifest != null) {
                if (PluginState.AVAILABLE.equals(stateOf(str))) {
                    setState(str, PluginState.ACTIVE, manifest.version, true);
                }
                declareInterfaces(manifest);
                try {
                    createDeclaredTables(str);
                } catch (Throwable th) {
                }
            }
        }
    }

    public synchronized void install(final String str) throws PluginException {
        final ModuleRegistry.Manifest manifestRequireModule = requireModule(str);
        resetFuse(str);
        String strStateOf = stateOf(str);
        if (!PluginState.INSTALLED.equals(strStateOf) && !PluginState.ACTIVE.equals(strStateOf)) {
            if (hasDependencyCycle(str)) {
                throw new PluginException("E_DEPENDENCY_CYCLE", "插件依赖成环：" + str);
            }
            String strCheckDependencies = checkDependencies(manifestRequireModule, false);
            if (strCheckDependencies != null) {
                setState(str, PluginState.BLOCKED, manifestRequireModule.version, false);
                throw new PluginException("E_CONFLICT", strCheckDependencies);
            }
            try {
                this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.kernel.PluginHost.3
                    @Override // java.lang.Runnable
                    public void run() {
                        PluginHost.this.setState(str, PluginState.INSTALLED, manifestRequireModule.version, true);
                        PluginHost.this.createDeclaredTables(str);
                    }
                });
                declareInterfaces(manifestRequireModule);
            } catch (RuntimeException e) {
                throw new PluginException("E_INTERNAL", "安装失败（已回滚）：" + msg(e), e);
            }
        }
    }

    public synchronized void activate(final String str) throws PluginException {
        final ModuleRegistry.Manifest manifestRequireModule = requireModule(str);
        resetFuse(str);
        String strStateOf = stateOf(str);
        if (PluginState.ACTIVE.equals(strStateOf)) {
            return;
        }
        if (!PluginState.INSTALLED.equals(strStateOf) && !PluginState.BLOCKED.equals(strStateOf)) {
            throw new PluginException("E_CONFLICT", "当前状态不能激活：" + PluginState.describe(strStateOf));
        }
        if (hasDependencyCycle(str)) {
            throw new PluginException("E_DEPENDENCY_CYCLE", "插件依赖成环：" + str);
        }
        String strCheckDependencies = checkDependencies(manifestRequireModule, true);
        if (strCheckDependencies != null) {
            setState(str, PluginState.BLOCKED, manifestRequireModule.version, false);
            throw new PluginException("E_CONFLICT", strCheckDependencies);
        }
        try {
            this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.kernel.PluginHost.4
                @Override // java.lang.Runnable
                public void run() {
                    PluginHost.this.setState(str, PluginState.ACTIVE, manifestRequireModule.version, false);
                    PluginHost.this.createDeclaredTables(str);
                }
            });
            declareInterfaces(manifestRequireModule);
            resetFuse(str);
        } catch (RuntimeException e) {
            throw new PluginException("E_INTERNAL", "激活失败（已回滚）：" + msg(e), e);
        }
    }

    public synchronized void deactivate(String str) throws PluginException {
        ModuleRegistry.Manifest manifestRequireModule = requireModule(str);
        String strStateOf = stateOf(str);
        if (PluginState.INSTALLED.equals(strStateOf)) {
            return;
        }
        if (!PluginState.ACTIVE.equals(strStateOf)) {
            throw new PluginException("E_CONFLICT", "当前状态不能停用：" + PluginState.describe(strStateOf));
        }
        setState(str, PluginState.INSTALLED, manifestRequireModule.version, false);
        unregisterInterfaces(str);
    }

    private void unregisterInterfaces(String str) {
        if (str == null) {
            return;
        }
        try {
            this.events.unsubscribePlugin(str);
        } catch (Throwable th) {
        }
        try {
            this.services.unregisterPlugin(str);
        } catch (Throwable th2) {
        }
        try {
            this.tools.unregisterPlugin(str);
        } catch (Throwable th3) {
        }
    }

    private static boolean isOptionalDep(JSONObject jSONObject) {
        if (jSONObject == null || !jSONObject.has("optional")) {
            return true;
        }
        Object objOpt = jSONObject.opt("optional");
        if (objOpt instanceof Boolean) {
            return ((Boolean) objOpt).booleanValue();
        }
        return true;
    }

    public synchronized JSONObject uninstall(final String str) throws PluginException {
        final JSONObject[] jSONObjectArr;
        final ModuleRegistry.Manifest manifestRequireModule = requireModule(str);
        if (PluginState.ACTIVE.equals(stateOf(str))) {
            deactivate(str);
        }
        jSONObjectArr = new JSONObject[1];
        try {
            this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.kernel.PluginHost.5
                @Override // java.lang.Runnable
                public void run() {
                    jSONObjectArr[0] = PluginHost.this.journal.undo(str, new EffectJournal.DbCleaner(PluginHost.this.db));
                    PluginHost.this.setState(str, PluginState.UNINSTALLED, manifestRequireModule.version, false);
                }
            });
            unregisterInterfaces(str);
            resetFuse(str);
        } catch (RuntimeException e) {
            throw new PluginException("E_INTERNAL", "清理失败（已回滚）：" + msg(e), e);
        }
        return jSONObjectArr[0] == null ? new JSONObject() : jSONObjectArr[0];
    }

    public synchronized void pruneLegacyPlugins() {
        for (int i = 0; i < LEGACY_PLUGIN_IDS.length; i++) {
            final String str = LEGACY_PLUGIN_IDS[i];
            if (this.modules == null || this.modules.get(str) == null) {
                try {
                    this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.kernel.PluginHost.6
                        @Override // java.lang.Runnable
                        public void run() {
                            PluginHost.this.journal.undo(str, new EffectJournal.DbCleaner(PluginHost.this.db));
                            PluginHost.this.db.exec("DELETE FROM plugin_state WHERE plugin_id = ?", new Object[]{str});
                        }
                    });
                } catch (Throwable th) {
                }
                try {
                    this.services.unregisterPlugin(str);
                } catch (Throwable th2) {
                }
                try {
                    this.tools.unregisterPlugin(str);
                } catch (Throwable th3) {
                }
                try {
                    this.events.unsubscribePlugin(str);
                } catch (Throwable th4) {
                }
            }
        }
    }

    private ModuleRegistry.Manifest requireModule(String str) throws PluginException {
        ModuleRegistry.Manifest manifest = this.modules == null ? null : this.modules.get(str);
        if (manifest == null) {
            throw new PluginException("E_NOT_FOUND", "插件不存在：" + str);
        }
        return manifest;
    }

    private String checkDependencies(ModuleRegistry.Manifest manifest, boolean z) {
        if (manifest == null || manifest.dependencies == null) {
            return null;
        }
        for (int i = 0; i < manifest.dependencies.length(); i++) {
            JSONObject jSONObjectOptJSONObject = manifest.dependencies.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                String strTrim = jSONObjectOptJSONObject.optString("id", "").trim();
                if (strTrim.length() == 0) {
                    continue;
                } else {
                    boolean zIsOptionalDep = isOptionalDep(jSONObjectOptJSONObject);
                    ModuleRegistry.Manifest manifest2 = this.modules == null ? null : this.modules.get(strTrim);
                    if (manifest2 == null) {
                        if (!zIsOptionalDep) {
                            return "依赖插件不存在：" + strTrim;
                        }
                    } else {
                        String strTrim2 = jSONObjectOptJSONObject.optString("version", "*").trim();
                        if (strTrim2.length() > 0 && !"*".equals(strTrim2) && !SemVer.satisfies(manifest2.version, strTrim2)) {
                            return "依赖插件版本不满足：" + strTrim + " 需要 " + strTrim2 + "，实际 " + manifest2.version;
                        }
                        if (z) {
                            String strStateOf = stateOf(strTrim);
                            if (!PluginState.ACTIVE.equals(strStateOf)) {
                                return "依赖插件未激活：" + strTrim + "（当前状态：" + PluginState.describe(strStateOf) + "）";
                            }
                        } else {
                            continue;
                        }
                    }
                }
            }
        }
        return null;
    }

    private boolean hasDependencyCycle(String str) {
        return cycle(str, new HashSet(), new HashSet());
    }

    private boolean cycle(String str, Set<String> set, Set<String> set2) {
        if (str == null) {
            return false;
        }
        if (set.contains(str)) {
            return true;
        }
        if (set2.contains(str)) {
            return false;
        }
        set.add(str);
        ModuleRegistry.Manifest manifest = this.modules == null ? null : this.modules.get(str);
        if (manifest != null && manifest.dependencies != null) {
            for (int i = 0; i < manifest.dependencies.length(); i++) {
                JSONObject jSONObjectOptJSONObject = manifest.dependencies.optJSONObject(i);
                if (jSONObjectOptJSONObject != null && !isOptionalDep(jSONObjectOptJSONObject)) {
                    String strTrim = jSONObjectOptJSONObject.optString("id", "").trim();
                    if (strTrim.length() != 0 && cycle(strTrim, set, set2)) {
                        return true;
                    }
                }
            }
        }
        set.remove(str);
        set2.add(str);
        return false;
    }

    public synchronized List<PluginInfo> plugins() {
        ArrayList arrayList;
        arrayList = new ArrayList();
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        if (this.modules != null) {
            List<ModuleRegistry.Manifest> list = this.modules.list();
            for (int i = 0; i < list.size(); i++) {
                ModuleRegistry.Manifest manifest = list.get(i);
                if (linkedHashSet.add(manifest.id)) {
                    arrayList.add(infoOf(manifest));
                }
            }
        }
        Db.Result resultQueryResult = this.db.queryResult("SELECT plugin_id FROM plugin_state ORDER BY plugin_id", null);
        if (resultQueryResult != null) {
            for (int i2 = 0; i2 < resultQueryResult.rows.size(); i2++) {
                String strValueOf = String.valueOf(resultQueryResult.rows.get(i2)[0]);
                if (linkedHashSet.add(strValueOf)) {
                    arrayList.add(new PluginInfo(strValueOf, new JSONObject(), "", stateOf(strValueOf), null, null, null, null, null));
                }
            }
        }
        return arrayList;
    }

    private PluginInfo infoOf(ModuleRegistry.Manifest manifest) {
        return new PluginInfo(manifest.id, manifest.name, manifest.version, stateOf(manifest.id), manifest.services, manifest.events, manifest.tools, manifest.dependencies, manifest.effects, fuseStatus(manifest.id));
    }

    private void declareInterfaces(ModuleRegistry.Manifest manifest) {
        if (manifest == null) {
            return;
        }
        if (manifest.services != null) {
            for (int i = 0; i < manifest.services.length(); i++) {
                JSONObject jSONObjectOptJSONObject = manifest.services.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    String strTrim = jSONObjectOptJSONObject.optString("id", "").trim();
                    if (strTrim.length() != 0) {
                        try {
                            this.services.declare(manifest.id, strTrim, jSONObjectOptJSONObject);
                        } catch (Throwable th) {
                        }
                    }
                }
            }
        }
        if (manifest.tools != null) {
            for (int i2 = 0; i2 < manifest.tools.length(); i2++) {
                JSONObject jSONObjectOptJSONObject2 = manifest.tools.optJSONObject(i2);
                if (jSONObjectOptJSONObject2 != null) {
                    String strTrim2 = jSONObjectOptJSONObject2.optString("id", "").trim();
                    if (strTrim2.length() != 0) {
                        try {
                            this.tools.declare(manifest.id, strTrim2, jSONObjectOptJSONObject2.optJSONObject("name"));
                        } catch (Throwable th2) {
                        }
                    }
                }
            }
        }
    }

    public Object invokeService(final String str, final String str2, final String str3, final JSONObject jSONObject) throws PluginException {
        requireModule(str);
        ServiceRegistry.Entry entry = this.services.get(str2);
        if (entry == null) {
            throw new PluginException("E_SERVICE_NOT_FOUND", "插件未声明该服务：" + str2);
        }
        String str4 = entry.pluginId == null ? str : entry.pluginId;
        if (!str4.equals(str)) {
            throw new PluginException("E_PERMISSION", statusOfCode("E_PERMISSION"), "服务 " + str2 + " 属于插件 " + str4 + "，不能由 " + str + " 调用", str, str2, false);
        }
        if (!canAccessData(str4)) {
            throw new PluginException("E_CONFLICT", "插件未激活：" + str4);
        }
        PluginException pluginExceptionFuseGuard = fuseGuard(str4, str2);
        if (pluginExceptionFuseGuard != null) {
            throw pluginExceptionFuseGuard;
        }
        try {
            Object objCallWithTimeout = callWithTimeout(new Callable<Object>() { // from class: com.local.workbench.kernel.PluginHost.7
                @Override // java.util.concurrent.Callable
                public Object call() throws Exception {
                    return PluginHost.this.invokeServiceOnce(str, str2, str3, jSONObject);
                }
            }, str4, str2, "E_SERVICE_FAILED");
            recordSuccess(str4);
            return objCallWithTimeout;
        } catch (PluginException e) {
            if (isPluginFault(e.code)) {
                recordFailure(str4, e.code);
            } else {
                clearProbing(str4);
            }
            throw e;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public Object invokeServiceOnce(String str, String str2, String str3, JSONObject jSONObject) throws PluginException {
        JSONObject jSONObjectDispatch;
        ServiceRegistry.Entry entry = this.services.get(str2);
        if (entry != null && entry.pluginId != null && !entry.pluginId.equals(str)) {
            throw new PluginException("E_PERMISSION", statusOfCode("E_PERMISSION"), "服务 " + str2 + " 属于插件 " + entry.pluginId + "，不能由 " + str + " 调用", str, str2, false);
        }
        if (entry != null && entry.impl != null) {
            try {
                return this.services.call(str2, str3, toArgs(jSONObject));
            } catch (ServiceRegistry.ServiceException e) {
                throw new PluginException(e.code, statusOfCode(e.code), e.getMessage(), str, str2, false, e);
            } catch (Throwable th) {
                throw new PluginException("E_SERVICE_FAILED", Diagnostics.MAX_LIMIT, "插件服务执行失败：" + msg(th), str, str2, false, th);
            }
        }
        Dispatcher dispatcher = this.dispatcher;
        if (dispatcher == null) {
            throw new PluginException("E_UNAVAILABLE", "当前没有可用的插件运行时（JS 侧）");
        }
        try {
            if (dispatcher instanceof CallerAwareDispatcher) {
                jSONObjectDispatch = ((CallerAwareDispatcher) dispatcher).dispatchAs(str, "service", str, str2, str3, jSONObject);
            } else {
                jSONObjectDispatch = dispatcher.dispatch("service", str, str2, str3, jSONObject);
            }
            if (jSONObjectDispatch == null) {
                throw new PluginException("E_SERVICE_NOT_FOUND", "JS 侧没有实现该服务：" + str2);
            }
            return jSONObjectDispatch;
        } catch (Throwable th2) {
            throw new PluginException("E_SERVICE_FAILED", Diagnostics.MAX_LIMIT, "插件服务执行失败：" + msg(th2), str, str2, false, th2);
        }
    }

    public Object callTool(String str, String str2, JSONObject jSONObject) throws PluginException {
        return callToolAs("shell", str, str2, jSONObject);
    }

    public Object callToolAs(String str, final String str2, final String str3, final JSONObject jSONObject) throws PluginException {
        requireModule(str2);
        ToolRegistry.Entry entry = this.tools.get(str3);
        if (entry == null) {
            throw new PluginException("E_TOOL_NOT_FOUND", "插件未声明该工具：" + str3);
        }
        String str4 = entry.pluginId == null ? str2 : entry.pluginId;
        if (!str4.equals(str2)) {
            throw new PluginException("E_PERMISSION", statusOfCode("E_PERMISSION"), "工具 " + str3 + " 属于插件 " + str4 + "，不能由 " + str2 + " 调用", str2, str3, false);
        }
        final String strTrim = str == null ? "" : str.trim();
        if (strTrim.length() == 0) {
            throw new PluginException("E_PERMISSION", statusOfCode("E_PERMISSION"), "工具调用缺少真实调用方身份（拒绝）", str2, str3, false);
        }
        if (!isPrivilegedCaller(strTrim) && !strTrim.equals(str4)) {
            throw new PluginException("E_PERMISSION", statusOfCode("E_PERMISSION"), "插件 " + strTrim + " 不能调用别的插件的工具 " + str3 + "（工具只允许宿主与本插件调用）", strTrim, str3, false);
        }
        if (!PluginState.ACTIVE.equals(stateOf(str4))) {
            throw new PluginException("E_CONFLICT", "插件未激活：" + str4);
        }
        PluginException pluginExceptionFuseGuard = fuseGuard(str4, str3);
        if (pluginExceptionFuseGuard != null) {
            throw pluginExceptionFuseGuard;
        }
        try {
            Object objCallWithTimeout = callWithTimeout(new Callable<Object>() { // from class: com.local.workbench.kernel.PluginHost.8
                @Override // java.util.concurrent.Callable
                public Object call() throws Exception {
                    return PluginHost.this.callToolOnce(strTrim, str2, str3, jSONObject);
                }
            }, str4, str3, "E_TOOL_FAILED");
            recordSuccess(str4);
            return objCallWithTimeout;
        } catch (PluginException e) {
            if (isPluginFault(e.code)) {
                recordFailure(str4, e.code);
            } else {
                clearProbing(str4);
            }
            throw e;
        }
    }

    public static boolean isPrivilegedCaller(String str) {
        return "shell".equals(str) || "llm".equals(str);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public Object callToolOnce(String str, String str2, String str3, JSONObject jSONObject) throws PluginException {
        JSONObject jSONObjectDispatch;
        ToolRegistry.Entry entry = this.tools.get(str3);
        if (entry != null && entry.impl != null) {
            try {
                return this.tools.call(str3, jSONObject, "shell");
            } catch (PluginError e) {
                throw new PluginException(e.getCode(), statusOfCode(e.getCode()), e.getMessage(), str2, str3, false, e);
            } catch (Throwable th) {
                throw new PluginException("E_TOOL_FAILED", Diagnostics.MAX_LIMIT, "插件工具执行失败：" + msg(th), str2, str3, false, th);
            }
        }
        Dispatcher dispatcher = this.dispatcher;
        if (dispatcher == null) {
            throw new PluginException("E_UNAVAILABLE", "当前没有可用的插件运行时（JS 侧）");
        }
        try {
            if (dispatcher instanceof CallerAwareDispatcher) {
                jSONObjectDispatch = ((CallerAwareDispatcher) dispatcher).dispatchAs(str, "tool", str2, str3, null, jSONObject);
            } else {
                jSONObjectDispatch = dispatcher.dispatch("tool", str2, str3, null, jSONObject);
            }
            if (jSONObjectDispatch == null) {
                throw new PluginException("E_TOOL_NOT_FOUND", "JS 侧没有实现该工具：" + str3);
            }
            return jSONObjectDispatch;
        } catch (Throwable th2) {
            throw new PluginException("E_TOOL_FAILED", Diagnostics.MAX_LIMIT, "插件工具执行失败：" + msg(th2), str2, str3, false, th2);
        }
    }

    public int publishEvent(String str, String str2, JSONObject jSONObject) throws PluginException {
        if (!requireModule(str).hasEvent(str2)) {
            throw new PluginException("E_EVENT_NOT_DECLARED", "插件未声明该事件：" + str2);
        }
        return this.events.publish(str2, jSONObject);
    }

    /* JADX INFO: Access modifiers changed from: private */
    /* JADX WARN: Code duplicated, block: B:51:0x00ba  */
    /* JADX WARN: Code duplicated, block: B:66:0x00bf A[SYNTHETIC] */
    public void createDeclaredTables(String str) {
        ModuleRegistry.Manifest manifest = this.modules == null ? null : this.modules.get(str);
        if (manifest == null) {
            return;
        }
        PluginManifest pluginManifestManifestOf = manifest.plugin != null ? manifest.plugin : manifestOf(manifest);
        if (pluginManifestManifestOf != null) {
            for (int i = 0; i < pluginManifestManifestOf.effects.tables.size(); i++) {
                String str2 = pluginManifestManifestOf.effects.tables.get(i);
                if (PluginManifest.isPluginTableOf(str2, str)) {
                    createTable(str2);
                    this.journal.record(str, EffectJournal.KIND_TABLE, str2);
                }
            }
            for (int i2 = 0; i2 < pluginManifestManifestOf.effects.collections.size(); i2++) {
                String str3 = pluginManifestManifestOf.effects.collections.get(i2);
                if (EffectJournal.belongsTo(str, "collection", str3)) {
                    this.journal.record(str, "collection", str3);
                }
            }
        }
        JSONArray jSONArrayRawEffectsArray = rawEffectsArray(str);
        if (jSONArrayRawEffectsArray != null) {
            for (int i3 = 0; i3 < jSONArrayRawEffectsArray.length(); i3++) {
                JSONObject jSONObjectOptJSONObject = jSONArrayRawEffectsArray.optJSONObject(i3);
                if (jSONObjectOptJSONObject != null) {
                    String strTrim = jSONObjectOptJSONObject.optString("kind", "").trim();
                    String strTrim2 = jSONObjectOptJSONObject.optString("target", "").trim();
                    if (strTrim.length() != 0 && strTrim2.length() != 0) {
                        if (EffectJournal.KIND_TABLE.equals(strTrim)) {
                            if (PluginManifest.isPluginTableOf(strTrim2, str)) {
                                createTable(strTrim2);
                                if (!EffectJournal.belongsTo(str, strTrim, strTrim2)) {
                                    this.journal.record(str, strTrim, strTrim2);
                                }
                            }
                        } else if (!EffectJournal.belongsTo(str, strTrim, strTrim2)) {
                            this.journal.record(str, strTrim, strTrim2);
                        }
                    }
                }
            }
        }
    }

    private void createTable(String str) {
        this.db.exec("CREATE TABLE IF NOT EXISTS \"" + str + "\"(id TEXT PRIMARY KEY, payload TEXT, created_at INTEGER, updated_at INTEGER)");
    }

    private JSONArray rawEffectsArray(String str) {
        String manifestText = readManifestText(this.modules == null ? null : this.modules.context(), str);
        if (manifestText == null) {
            return null;
        }
        try {
            Object objOpt = new JSONObject(manifestText).opt("effects");
            if (objOpt instanceof JSONArray) {
                return (JSONArray) objOpt;
            }
        } catch (Throwable th) {
        }
        return null;
    }

    private PluginManifest manifestOf(ModuleRegistry.Manifest manifest) {
        if (manifest == null) {
            return null;
        }
        String manifestText = readManifestText(this.modules == null ? null : this.modules.context(), manifest.id);
        if (manifestText != null) {
            try {
                return PluginManifest.parse(new JSONObject(manifestText));
            } catch (Throwable th) {
            }
        }
        return null;
    }

    private String readManifestText(Context context, String str) {
        byte[] file;
        if (str == null) {
            return null;
        }
        if (this.modules != null) {
            try {
                File fileManifestFileOf = this.modules.manifestFileOf(str);
                file = fileManifestFileOf != null ? readFile(fileManifestFileOf) : null;
            } catch (Throwable th) {
                file = null;
            }
        } else {
            file = null;
        }
        if (file == null && context != null) {
            try {
                file = readAll(context.getAssets().open("modules/" + str + "/module.json"));
            } catch (Throwable th2) {
            }
        }
        if (file == null && context != null) {
            try {
                File file2 = new File(new File(context.getExternalFilesDir(null), ModuleRegistry.ASSETS_DIR), str + "/module.json");
                if (file2.exists()) {
                    file = readFile(file2);
                }
            } catch (Throwable th3) {
            }
        }
        if (file == null) {
            return null;
        }
        try {
            return new String(file, "UTF-8");
        } catch (Throwable th4) {
            return null;
        }
    }

    private static byte[] readAll(InputStream inputStream) {
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try {
            try {
                byte[] bArr = new byte[4096];
                while (true) {
                    int i = inputStream.read(bArr);
                    if (i <= 0) {
                        break;
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
                if (inputStream != null) {
                    inputStream.close();
                }
            } catch (Throwable th) {
                if (inputStream != null) {
                    inputStream.close();
                }
            }
        } catch (Throwable th2) {
        }
        return byteArrayOutputStream.toByteArray();
    }

    private static byte[] readFile(File file) {
        try {
            return readAll(new FileInputStream(file));
        } catch (Throwable th) {
            return null;
        }
    }

    public void onTableCreated(String str, String str2) {
        if (EffectJournal.belongsTo(str, EffectJournal.KIND_TABLE, str2)) {
            this.journal.record(str, EffectJournal.KIND_TABLE, str2);
        }
    }

    public void onTableDropped(String str, String str2) {
        this.journal.forget(str, EffectJournal.KIND_TABLE, str2);
    }

    private static Object[] toArgs(JSONObject jSONObject) {
        if (jSONObject == null) {
            return new Object[0];
        }
        int length = jSONObject.length();
        Object[] objArr = new Object[length];
        Iterator<String> itKeys = jSONObject.keys();
        for (int i = 0; itKeys.hasNext() && i < length; i++) {
            objArr[i] = jSONObject.opt(itKeys.next());
        }
        return objArr;
    }

    private static String msg(Throwable th) {
        if (th == null) {
            return "未知错误";
        }
        String message = th.getMessage();
        if (message == null || message.length() == 0) {
            return String.valueOf(th);
        }
        return message.replace("\n", " ");
    }
}
