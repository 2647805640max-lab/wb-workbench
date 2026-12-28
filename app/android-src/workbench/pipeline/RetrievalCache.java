package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class RetrievalCache {
    public static final int MAX_ENTRIES = 32;
    public static final long TTL_MS = 30000;
    private long expirations;
    private long hits;
    private final LinkedHashMap<String, Entry> map;
    private volatile int maxEntries;
    private long misses;
    private volatile long ttlMs;
    private long writes;

    public static final class Entry {
        public final int candidates;
        public final long createdAt;
        public final int filteredByScope;
        public final PayloadGuard.Report guard;
        public final List<Evidence> sources;

        Entry(List<Evidence> list, int i, int i2, long j) {
            this(list, i, i2, j, null);
        }

        Entry(List<Evidence> list, int i, int i2, long j, PayloadGuard.Report report) {
            this.sources = Collections.unmodifiableList(new ArrayList(list));
            this.candidates = i;
            this.filteredByScope = i2;
            this.createdAt = j;
            this.guard = report == null ? null : report.copy();
        }
    }

    public RetrievalCache() {
        this(32, 30000L);
    }

    public RetrievalCache(int i, long j) {
        this.maxEntries = i <= 0 ? 32 : i;
        this.ttlMs = j <= 0 ? 30000L : j;
        this.map = new LinkedHashMap<String, Entry>(16, 0.75f, true) { // from class: com.local.workbench.pipeline.RetrievalCache.1
            private static final long serialVersionUID = 1;

            @Override // java.util.LinkedHashMap
            protected boolean removeEldestEntry(Map.Entry<String, Entry> entry) {
                return size() > RetrievalCache.this.maxEntries;
            }
        };
    }

    public static String key(String str, boolean z) {
        if (str == null) {
            str = "";
        }
        return str + "|" + (z ? "1" : "0");
    }

    public synchronized Entry get(String str) {
        if (str == null) {
            return null;
        }
        Entry entry = this.map.get(str);
        if (entry == null) {
            this.misses++;
            return null;
        }
        long jCurrentTimeMillis = System.currentTimeMillis() - entry.createdAt;
        if (jCurrentTimeMillis >= 0 && jCurrentTimeMillis <= this.ttlMs) {
            this.hits++;
            return entry;
        }
        this.map.remove(str);
        this.expirations++;
        this.misses++;
        return null;
    }

    public synchronized void put(String str, List<Evidence> list, int i, int i2) {
        put(str, list, i, i2, null);
    }

    public synchronized void put(String str, List<Evidence> list, int i, int i2, PayloadGuard.Report report) {
        if (str == null || list == null) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        for (int i3 = 0; i3 < list.size(); i3++) {
            Evidence evidence = list.get(i3);
            if (evidence != null) {
                arrayList.add(evidence);
            }
        }
        this.map.put(str, new Entry(arrayList, i, i2, System.currentTimeMillis(), report));
        this.writes++;
    }

    public synchronized void clear() {
        this.map.clear();
    }

    public synchronized int size() {
        return this.map.size();
    }

    public int maxEntries() {
        return this.maxEntries;
    }

    public long ttlMs() {
        return this.ttlMs;
    }

    public void setTtlMs(long j) {
        if (j <= 0) {
            j = 0;
        }
        this.ttlMs = j;
    }

    public void setMaxEntries(int i) {
        if (i <= 0) {
            i = 32;
        }
        this.maxEntries = i;
    }

    public synchronized List<String> keys() {
        return new ArrayList(this.map.keySet());
    }

    public synchronized JSONObject stats() {
        JSONObject jSONObject;
        jSONObject = new JSONObject();
        try {
            long j = this.hits + this.misses;
            jSONObject.put("ttlMs", Long.valueOf(this.ttlMs));
            jSONObject.put("maxEntries", Integer.valueOf(this.maxEntries));
            jSONObject.put("entries", Integer.valueOf(this.map.size()));
            jSONObject.put("hits", Long.valueOf(this.hits));
            jSONObject.put("misses", Long.valueOf(this.misses));
            jSONObject.put("hitRate", Double.valueOf(j > 0 ? this.hits / j : 0.0d));
            jSONObject.put("writes", Long.valueOf(this.writes));
            jSONObject.put("expirations", Long.valueOf(this.expirations));
        } catch (Throwable th) {
        }
        return jSONObject;
    }
}
