package com.local.workbench.core;

import android.content.Context;
import com.local.workbench.ModelManager;
import com.local.workbench.kernel.PluginHost;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Core {
    public static final String HOST_SUBJECT = "shell";
    private static final int MAX_TOKENS = 64;
    public static final String VERSION = "0.1.0";
    private static volatile Core instance;
    private final Context appContext;
    private final ConnectionPool connections;
    private String currentHostToken;
    private final Db db;
    private final ConnectionPool.Lease dbLease;
    private final LlmService llm;
    private final ModelRegistry models;
    private final ModuleRegistry modules;
    private final PluginHost plugins;
    private final Vault vault;
    private final VectorStore vectorStore;
    private final Map<String, String> tokens = new LinkedHashMap();
    private volatile boolean tokenIssued = false;

    private Core(Context context) {
        this.appContext = context.getApplicationContext() != null ? context.getApplicationContext() : context;
        try {
            ModelManager.init(this.appContext);
        } catch (Throwable th) {
        }
        this.connections = ConnectionPool.of(this.appContext);
        ConnectionPool.Lease leaseBorrow = this.connections == null ? null : this.connections.borrow();
        this.dbLease = leaseBorrow;
        Db db = leaseBorrow != null ? leaseBorrow.db() : null;
        this.db = db == null ? Db.create(this.appContext) : db;
        this.vectorStore = new VectorStore(this.db);
        this.llm = new LlmService();
        this.models = new ModelRegistry();
        this.modules = new ModuleRegistry(this.appContext);
        try {
            this.modules.reload();
        } catch (Throwable th2) {
        }
        this.vault = new Vault(this.appContext);
        this.plugins = new PluginHost(this.db, this.modules);
        try {
            this.plugins.autoActivateBuiltins();
        } catch (Throwable th3) {
        }
    }

    public static synchronized void init(Context context) {
        if (context == null) {
            return;
        }
        if (instance != null) {
            return;
        }
        Core core = new Core(context);
        instance = core;
        try {
            new Thread(new Runnable() { // from class: com.local.workbench.core.Core.1
                @Override // java.lang.Runnable
                public void run() {
                    LegacyMigration.run(Core.this.db, Core.this.appContext);
                }
            }, "core-legacy-migrate").start();
        } catch (Throwable th) {
        }
    }

    public static Core get() {
        return instance;
    }

    public static boolean isReady() {
        return instance != null;
    }

    public static synchronized void shutdown() {
        Core core = instance;
        instance = null;
        if (core == null) {
            return;
        }
        try {
            core.vectorStore.release();
        } catch (Throwable th) {
        }
        try {
            core.llm.release();
        } catch (Throwable th2) {
        }
        try {
            if (core.dbLease != null) {
                core.dbLease.release();
            }
        } catch (Throwable th3) {
        }
        try {
            if (core.connections != null) {
                core.connections.dispose();
            }
        } catch (Throwable th4) {
        }
        try {
            if (core.dbLease == null && core.db != null) {
                core.db.close();
            }
        } catch (Throwable th5) {
        }
    }

    public Context context() {
        return this.appContext;
    }

    public Db db() {
        return this.db;
    }

    public ConnectionPool.Lease borrowDb() {
        if (this.connections == null) {
            return null;
        }
        return this.connections.borrow();
    }

    public ConnectionPool connections() {
        return this.connections;
    }

    public VectorStore vectors() {
        return this.vectorStore;
    }

    public LlmService llm() {
        return this.llm;
    }

    public ModelRegistry models() {
        return this.models;
    }

    public ModuleRegistry modules() {
        return this.modules;
    }

    public Vault vault() {
        return this.vault;
    }

    public PluginHost plugins() {
        return this.plugins;
    }

    public synchronized String issueToken() {
        return issueToken("shell");
    }

    public synchronized String issueToken(String str) {
        String string;
        String key;
        string = UUID.randomUUID().toString();
        if (str == null) {
            str = "shell";
        }
        this.tokens.put(string, str);
        if ("shell".equals(str)) {
            this.currentHostToken = string;
        }
        while (this.tokens.size() > 64) {
            Iterator<Map.Entry<String, String>> it = this.tokens.entrySet().iterator();
            while (true) {
                if (!it.hasNext()) {
                    key = null;
                    break;
                }
                Map.Entry<String, String> next = it.next();
                if (!next.getKey().equals(string) && !next.getKey().equals(this.currentHostToken)) {
                    key = next.getKey();
                    break;
                }
            }
            if (key == null) {
                break;
            }
            this.tokens.remove(key);
        }
        this.tokenIssued = true;
        return string;
    }

    public synchronized boolean verifyToken(String str) {
        boolean zConstantTimeEquals = false;
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() != 0 && !this.tokens.isEmpty()) {
            Iterator<String> it = this.tokens.keySet().iterator();
            while (it.hasNext()) {
                zConstantTimeEquals |= constantTimeEquals(it.next(), strTrim);
            }
            return zConstantTimeEquals;
        }
        return false;
    }

    public synchronized boolean verifyToken(String str, String str2) {
        boolean z = false;
        if (str == null || str2 == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() != 0 && !this.tokens.isEmpty()) {
            for (Map.Entry<String, String> entry : this.tokens.entrySet()) {
                if (constantTimeEquals(entry.getKey(), strTrim) && entry.getValue() != null && entry.getValue().equals(str2)) {
                    z = true;
                }
            }
            return z;
        }
        return false;
    }

    public synchronized String tokenSubject(String str) {
        if (str == null) {
            return null;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return null;
        }
        for (Map.Entry<String, String> entry : this.tokens.entrySet()) {
            if (constantTimeEquals(entry.getKey(), strTrim)) {
                return entry.getValue();
            }
        }
        return null;
    }

    public synchronized int revokeTokens(String str) {
        int i = 0;
        if (str == null) {
            return 0;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return 0;
        }
        if ("shell".equals(strTrim)) {
            return 0;
        }
        Iterator<Map.Entry<String, String>> it = this.tokens.entrySet().iterator();
        while (it.hasNext()) {
            if (strTrim.equals(it.next().getValue())) {
                it.remove();
                i++;
            }
        }
        return i;
    }

    public synchronized int tokenCount(String str) {
        int i = 0;
        if (str == null) {
            return 0;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return 0;
        }
        Iterator<Map.Entry<String, String>> it = this.tokens.entrySet().iterator();
        while (it.hasNext()) {
            if (strTrim.equals(it.next().getValue())) {
                i++;
            }
        }
        return i;
    }

    public boolean tokenRequired() {
        return true;
    }

    public boolean tokenIssued() {
        return this.tokenIssued;
    }

    private static boolean constantTimeEquals(String str, String str2) {
        if (str == null || str2 == null) {
            return false;
        }
        int length = str.length() ^ str2.length();
        int iMin = Math.min(str.length(), str2.length());
        for (int i = 0; i < iMin; i++) {
            length |= str.charAt(i) ^ str2.charAt(i);
        }
        return length == 0;
    }

    public JSONObject health() {
        JSONObject jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        jSONArray.put("db");
        jSONArray.put("vec");
        jSONArray.put("llm");
        jSONArray.put(ModuleRegistry.ASSETS_DIR);
        jSONArray.put("plugins");
        jSONArray.put("views");
        try {
            if (this.vectorStore.vectorReady()) {
                jSONArray.put("vec:vector");
            }
            jSONObject.put("ok", true);
            jSONObject.put("version", VERSION);
            jSONObject.put("capabilities", jSONArray);
            String strUpgradeError = this.db.upgradeError();
            if (strUpgradeError != null && strUpgradeError.length() > 0) {
                jSONObject.put("upgradeError", strUpgradeError);
                jSONObject.put("ok", false);
            }
        } catch (Throwable th) {
        }
        return jSONObject;
    }
}
