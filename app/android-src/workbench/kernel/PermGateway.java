package com.local.workbench.kernel;

import com.local.workbench.core.ModuleRegistry;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PermGateway {
    public static final String KIND_COLLECTION = "collection";
    public static final String KIND_PERMISSION = "permission";
    public static final String KIND_SQL = "sql";
    public static final String KIND_FS = "fs";
    public static final String KIND_NET = "net";
    public static final String[] KINDS = {KIND_PERMISSION, KIND_SQL, "collection", KIND_FS, KIND_NET};
    private static final Map<String, Counts> STATS = new ConcurrentHashMap();

    private static final class Counts {
        final Map<String, Long> byKind;
        long lastAt;
        String lastKind;
        long total;

        private Counts() {
            this.byKind = new LinkedHashMap();
            this.lastKind = "";
            this.lastAt = 0L;
        }
    }

    private PermGateway() {
    }

    public static void record(String str, String str2) {
        if (str == null) {
            return;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0 || "shell".equals(strTrim)) {
            return;
        }
        String strTrim2 = (str2 == null || str2.trim().length() == 0) ? "other" : str2.trim();
        synchronized (STATS) {
            Counts counts = STATS.get(strTrim);
            if (counts == null) {
                counts = new Counts();
                STATS.put(strTrim, counts);
            }
            Long l = counts.byKind.get(strTrim2);
            counts.byKind.put(strTrim2, Long.valueOf(l == null ? 1L : l.longValue() + 1));
            counts.total++;
            counts.lastKind = strTrim2;
            counts.lastAt = System.currentTimeMillis();
        }
    }

    public static long total(String str) {
        long j = 0;
        if (str == null) {
            return 0L;
        }
        synchronized (STATS) {
            Counts counts = STATS.get(str.trim());
            if (counts != null) {
                j = counts.total;
            }
        }
        return j;
    }

    public static long count(String str, String str2) {
        long jLongValue = 0;
        if (str == null || str2 == null) {
            return 0L;
        }
        synchronized (STATS) {
            Counts counts = STATS.get(str.trim());
            if (counts == null) {
                return 0L;
            }
            Long l = counts.byKind.get(str2.trim());
            if (l != null) {
                jLongValue = l.longValue();
            }
            return jLongValue;
        }
    }

    public static JSONObject stats(String str) {
        long j;
        long j2;
        JSONObject jSONObject = new JSONObject();
        JSONObject jSONObject2 = new JSONObject();
        String str2 = "";
        synchronized (STATS) {
            Counts counts = str == null ? null : STATS.get(str.trim());
            int i = 0;
            j = 0;
            if (counts != null) {
                long j3 = counts.total;
                str2 = counts.lastKind;
                j2 = counts.lastAt;
                while (i < KINDS.length) {
                    Long l = counts.byKind.get(KINDS[i]);
                    put(jSONObject2, KINDS[i], Long.valueOf(l == null ? 0L : l.longValue()));
                    i++;
                }
                for (Map.Entry<String, Long> entry : counts.byKind.entrySet()) {
                    if (!jSONObject2.has(entry.getKey())) {
                        put(jSONObject2, entry.getKey(), entry.getValue());
                    }
                }
                j = j3;
            } else {
                while (i < KINDS.length) {
                    put(jSONObject2, KINDS[i], 0L);
                    i++;
                }
                j2 = 0;
            }
        }
        put(jSONObject, "total", Long.valueOf(j));
        put(jSONObject, "byKind", jSONObject2);
        put(jSONObject, "lastKind", str2);
        put(jSONObject, "lastAt", Long.valueOf(j2));
        return jSONObject;
    }

    public static void reset() {
        synchronized (STATS) {
            STATS.clear();
        }
    }

    public static JSONObject ownManifest(ModuleRegistry.Manifest manifest) {
        if (manifest == null) {
            return null;
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("id", manifest.id);
            jSONObject.put("version", manifest.version);
            jSONObject.put("name", copyObject(manifest.name));
            JSONArray jSONArray = new JSONArray();
            if (manifest.permissions != null) {
                for (int i = 0; i < manifest.permissions.size(); i++) {
                    jSONArray.put(manifest.permissions.get(i));
                }
            }
            jSONObject.put("permissions", jSONArray);
            jSONObject.put("services", copyArray(manifest.services));
            jSONObject.put("events", copyArray(manifest.events));
            jSONObject.put("tools", copyArray(manifest.tools));
            jSONObject.put("dependencies", copyArray(manifest.dependencies));
            jSONObject.put("effects", effectsOf(manifest));
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public static JSONObject effectsOf(ModuleRegistry.Manifest manifest) {
        JSONObject jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        JSONArray jSONArray2 = new JSONArray();
        if (manifest != null) {
            JSONObject jSONObject2 = manifest.effects;
            if (jSONObject2 != null) {
                JSONArray jSONArrayOptJSONArray = jSONObject2.optJSONArray("tables");
                if (jSONArrayOptJSONArray != null) {
                    for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                        jSONArray.put(jSONArrayOptJSONArray.opt(i));
                    }
                }
                JSONArray jSONArrayOptJSONArray2 = jSONObject2.optJSONArray("collections");
                if (jSONArrayOptJSONArray2 != null) {
                    for (int i2 = 0; i2 < jSONArrayOptJSONArray2.length(); i2++) {
                        jSONArray2.put(jSONArrayOptJSONArray2.opt(i2));
                    }
                }
            }
            if (manifest.plugin != null && manifest.plugin.effects != null) {
                if (jSONArray.length() == 0) {
                    List<String> list = manifest.plugin.effects.tables;
                    for (int i3 = 0; i3 < list.size(); i3++) {
                        jSONArray.put(list.get(i3));
                    }
                }
                if (jSONArray2.length() == 0) {
                    List<String> list2 = manifest.plugin.effects.collections;
                    for (int i4 = 0; i4 < list2.size(); i4++) {
                        jSONArray2.put(list2.get(i4));
                    }
                }
            }
        }
        try {
            jSONObject.put("tables", jSONArray);
            jSONObject.put("collections", jSONArray2);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    private static void put(JSONObject jSONObject, String str, Object obj) {
        try {
            jSONObject.put(str, obj);
        } catch (Throwable th) {
        }
    }

    private static JSONObject copyObject(JSONObject jSONObject) {
        if (jSONObject == null) {
            return new JSONObject();
        }
        try {
            return new JSONObject(jSONObject.toString());
        } catch (Throwable th) {
            JSONObject jSONObject2 = new JSONObject();
            try {
                Iterator<String> itKeys = jSONObject.keys();
                while (itKeys.hasNext()) {
                    String next = itKeys.next();
                    jSONObject2.put(next, jSONObject.opt(next));
                }
            } catch (Throwable th2) {
            }
            return jSONObject2;
        }
    }

    private static JSONArray copyArray(JSONArray jSONArray) {
        if (jSONArray == null) {
            return new JSONArray();
        }
        try {
            return new JSONArray(jSONArray.toString());
        } catch (Throwable th) {
            JSONArray jSONArray2 = new JSONArray();
            for (int i = 0; i < jSONArray.length(); i++) {
                jSONArray2.put(jSONArray.opt(i));
            }
            return jSONArray2;
        }
    }
}
