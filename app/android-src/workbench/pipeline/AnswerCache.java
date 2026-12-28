package com.local.workbench.pipeline;

import com.local.workbench.MagnetPlayerActivity;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AnswerCache {
    public static final int MAX_ANSWER_CHARS = 8192;
    public static final int MAX_ENTRIES = 16;
    public static final long TTL_MS = 120000;
    private final Map<String, LinkedHashMap<String, Entry>> buckets;
    private final Clock clock;
    private volatile boolean enabled;
    private long evictions;
    private long expirations;
    private long hits;
    private volatile int maxEntriesPerBucket;
    private long misses;
    private volatile long ttlMs;
    private long writes;

    public interface Clock {
        public static final Clock SYSTEM = new Clock() { // from class: com.local.workbench.pipeline.AnswerCache.Clock.1
            @Override // com.local.workbench.pipeline.AnswerCache.Clock
            public long now() {
                return System.currentTimeMillis();
            }
        };

        long now();
    }

    public static final class Mode {
        public static final String ENGINE_CLOUD = "cloud";
        public static final String ENGINE_LOCAL = "local";
        public final String engine;
        public final boolean think;
        public final String variant;
        public final boolean withLocalEvidence;

        public Mode(String str, boolean z, boolean z2) {
            this(str, z, z2, "");
        }

        public Mode(String str, boolean z, boolean z2, String str2) {
            this.engine = str == null ? "local" : str;
            this.withLocalEvidence = z;
            this.think = z2;
            this.variant = str2 == null ? "" : str2;
        }

        public static Mode local(boolean z) {
            return new Mode("local", z, false);
        }

        public static Mode local(boolean z, boolean z2) {
            return new Mode("local", z, z2);
        }

        public static Mode cloud(boolean z, boolean z2) {
            return new Mode(ENGINE_CLOUD, z, z2);
        }

        public Mode withVariant(String str) {
            return new Mode(this.engine, this.withLocalEvidence, this.think, str);
        }

        public String id() {
            StringBuilder sb = new StringBuilder(32);
            sb.append(this.engine).append('/');
            sb.append(this.withLocalEvidence ? "with-local" : "no-local").append('/');
            sb.append(this.think ? "think" : "no-think");
            String strHashHex = this.variant.length() > 32 ? hashHex(this.variant) : sanitize(this.variant);
            if (strHashHex.length() > 0) {
                sb.append('/').append(strHashHex);
            }
            return sb.toString();
        }

        private static String sanitize(String str) {
            if (str == null || str.length() == 0) {
                return "";
            }
            StringBuilder sb = new StringBuilder(str.length());
            for (int i = 0; i < str.length(); i++) {
                char cCharAt = str.charAt(i);
                if ((cCharAt < 'a' || cCharAt > 'z') && ((cCharAt < 'A' || cCharAt > 'Z') && ((cCharAt < '0' || cCharAt > '9') && cCharAt != '-' && cCharAt != '_'))) {
                    cCharAt = '_';
                }
                sb.append(cCharAt);
            }
            return sb.toString();
        }

        private static String hashHex(String str) {
            int iHashCode = str.hashCode();
            StringBuilder sb = new StringBuilder(8);
            for (int i = 0; i < 4; i++) {
                int i2 = (iHashCode >>> (i * 8)) & 255;
                sb.append(Character.forDigit((i2 >>> 4) & 15, 16));
                sb.append(Character.forDigit(i2 & 15, 16));
            }
            return sb.toString();
        }

        public boolean equals(Object obj) {
            if (this == obj) {
                return true;
            }
            if (!(obj instanceof Mode)) {
                return false;
            }
            Mode mode = (Mode) obj;
            return this.withLocalEvidence == mode.withLocalEvidence && this.think == mode.think && this.engine.equals(mode.engine) && this.variant.equals(mode.variant);
        }

        public int hashCode() {
            return (((((this.engine.hashCode() * 31) + (this.withLocalEvidence ? 1 : 0)) * 31) + (this.think ? 1 : 0)) * 31) + this.variant.hashCode();
        }

        public String toString() {
            return id();
        }
    }

    public static final class Source {
        public final String checksum;
        public final String id;
        public final String kind;
        public final String ref;
        public final double score;
        public final String sourceId;
        public final String text;
        public final long time;
        public final String title;

        public Source(String str, String str2, String str3, String str4, String str5, long j, double d, String str6, String str7) {
            this.id = str == null ? "" : str;
            this.sourceId = str2 == null ? "" : str2;
            this.kind = str3 == null ? "" : str3;
            this.title = str4 == null ? "" : str4;
            this.ref = str5 == null ? "" : str5;
            this.time = j;
            this.score = d;
            this.checksum = str6 == null ? "" : str6;
            this.text = str7 == null ? "" : str7;
        }

        public static Source from(Evidence evidence) {
            String strPreviewText;
            if (evidence == null) {
                return null;
            }
            try {
                strPreviewText = evidence.previewText();
            } catch (Throwable th) {
                strPreviewText = "";
            }
            return new Source(evidence.id, evidence.sourceId, evidence.kind, evidence.title, evidence.ref, evidence.time, evidence.score, evidence.checksum, strPreviewText);
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("sourceId", this.sourceId);
                jSONObject.put("kind", this.kind);
                jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, this.title);
                jSONObject.put("ref", this.ref);
                jSONObject.put("score", Math.round(this.score * 1000.0d) / 1000.0d);
                jSONObject.put("checksum", this.checksum);
                jSONObject.put("time", this.time);
                jSONObject.put("text", this.text);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class Entry {
        public final String answer;
        public final long createdAt;
        public volatile int hits;
        public volatile long lastHitAt;
        public final String modeId;
        public final String question;
        public final List<Source> sources;

        Entry(String str, String str2, List<Source> list, long j, String str3) {
            List<Source> listUnmodifiableList;
            this.question = str == null ? "" : str;
            this.answer = str2 == null ? "" : str2;
            if (list == null) {
                listUnmodifiableList = Collections.emptyList();
            } else {
                listUnmodifiableList = Collections.unmodifiableList(new ArrayList(list));
            }
            this.sources = listUnmodifiableList;
            this.createdAt = j;
            this.modeId = str3 == null ? "" : str3;
            this.lastHitAt = j;
            this.hits = 0;
        }

        public boolean isExpired(long j, long j2) {
            long j3 = j - this.createdAt;
            return j3 < 0 || j3 > j2;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("question", this.question);
                jSONObject.put("answer", this.answer);
                jSONObject.put("mode", this.modeId);
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; i < this.sources.size(); i++) {
                    jSONArray.put(this.sources.get(i).toJson());
                }
                jSONObject.put("sources", jSONArray);
                jSONObject.put("createdAt", this.createdAt);
                jSONObject.put("lastHitAt", this.lastHitAt);
                jSONObject.put("hits", this.hits);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public AnswerCache() {
        this(16, TTL_MS, Clock.SYSTEM);
    }

    public AnswerCache(int i, long j) {
        this(i, j, Clock.SYSTEM);
    }

    public AnswerCache(int i, long j, Clock clock) {
        this.buckets = new LinkedHashMap();
        this.enabled = true;
        this.maxEntriesPerBucket = i <= 0 ? 16 : i;
        this.ttlMs = j <= 0 ? TTL_MS : j;
        this.clock = clock == null ? Clock.SYSTEM : clock;
    }

    public void setTtlMs(long j) {
        if (j <= 0) {
            j = 0;
        }
        this.ttlMs = j;
    }

    public void setMaxEntriesPerBucket(int i) {
        if (i <= 0) {
            i = 16;
        }
        this.maxEntriesPerBucket = i;
    }

    public void setEnabled(boolean z) {
        this.enabled = z;
    }

    public boolean enabled() {
        return this.enabled;
    }

    public synchronized JSONObject stats() {
        JSONObject jSONObject;
        jSONObject = new JSONObject();
        try {
            long j = this.hits + this.misses;
            jSONObject.put("ttlMs", Long.valueOf(this.ttlMs));
            jSONObject.put("maxEntriesPerBucket", Integer.valueOf(this.maxEntriesPerBucket));
            jSONObject.put("entries", Integer.valueOf(size()));
            jSONObject.put("buckets", Integer.valueOf(this.buckets.size()));
            jSONObject.put("hits", Long.valueOf(this.hits));
            jSONObject.put("misses", Long.valueOf(this.misses));
            jSONObject.put("hitRate", Double.valueOf(j > 0 ? this.hits / j : 0.0d));
            jSONObject.put("writes", Long.valueOf(this.writes));
            jSONObject.put("evictions", Long.valueOf(this.evictions));
            jSONObject.put("expirations", Long.valueOf(this.expirations));
            jSONObject.put("enabled", Boolean.valueOf(this.enabled));
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public synchronized Entry get(String str, Mode mode) {
        if (mode == null) {
            return null;
        }
        if (!this.enabled) {
            this.misses++;
            return null;
        }
        LinkedHashMap<String, Entry> linkedHashMap = this.buckets.get(mode.id());
        if (linkedHashMap == null) {
            this.misses++;
            return null;
        }
        String strNormalizeQuestion = normalizeQuestion(str);
        Entry entry = linkedHashMap.get(strNormalizeQuestion);
        if (entry == null) {
            this.misses++;
            return null;
        }
        long jNow = this.clock.now();
        if (entry.isExpired(jNow, this.ttlMs)) {
            linkedHashMap.remove(strNormalizeQuestion);
            this.expirations++;
            this.misses++;
            return null;
        }
        entry.hits++;
        entry.lastHitAt = jNow;
        this.hits++;
        return entry;
    }

    public synchronized void put(String str, Mode mode, String str2, List<Source> list) {
        if (mode == null) {
            return;
        }
        if (this.enabled) {
            if (str2 != null && str2.trim().length() != 0) {
                if (str2.length() > 8192) {
                    return;
                }
                String strId = mode.id();
                LinkedHashMap<String, Entry> linkedHashMapNewBucket = this.buckets.get(strId);
                if (linkedHashMapNewBucket == null) {
                    linkedHashMapNewBucket = newBucket();
                    this.buckets.put(strId, linkedHashMapNewBucket);
                }
                ArrayList arrayList = new ArrayList();
                if (list != null) {
                    for (int i = 0; i < list.size(); i++) {
                        Source source = list.get(i);
                        if (source != null) {
                            arrayList.add(source);
                        }
                    }
                }
                long jNow = this.clock.now();
                String strNormalizeQuestion = normalizeQuestion(str);
                linkedHashMapNewBucket.remove(strNormalizeQuestion);
                linkedHashMapNewBucket.put(strNormalizeQuestion, new Entry(strNormalizeQuestion, str2, arrayList, jNow, strId));
                this.writes++;
                evictIfOver(linkedHashMapNewBucket);
            }
        }
    }

    public synchronized void putEvidence(String str, Mode mode, String str2, List<Evidence> list) {
        ArrayList arrayList = new ArrayList();
        if (list != null) {
            for (int i = 0; i < list.size(); i++) {
                Source sourceFrom = Source.from(list.get(i));
                if (sourceFrom != null) {
                    arrayList.add(sourceFrom);
                }
            }
        }
        put(str, mode, str2, arrayList);
    }

    public synchronized void clear() {
        this.buckets.clear();
    }

    public synchronized int size() {
        int iPurgeExpired;
        long jNow = this.clock.now();
        Iterator<Map.Entry<String, LinkedHashMap<String, Entry>>> it = this.buckets.entrySet().iterator();
        iPurgeExpired = 0;
        while (it.hasNext()) {
            iPurgeExpired += purgeExpired(it.next().getValue(), jNow);
        }
        return iPurgeExpired;
    }

    public synchronized int size(Mode mode) {
        if (mode == null) {
            return 0;
        }
        LinkedHashMap<String, Entry> linkedHashMap = this.buckets.get(mode.id());
        if (linkedHashMap == null) {
            return 0;
        }
        return purgeExpired(linkedHashMap, this.clock.now());
    }

    public int maxEntriesPerBucket() {
        return this.maxEntriesPerBucket;
    }

    public long ttlMs() {
        return this.ttlMs;
    }

    public synchronized int bucketCount() {
        return this.buckets.size();
    }

    public synchronized List<String> bucketIds() {
        return new ArrayList(this.buckets.keySet());
    }

    public static String normalizeQuestion(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(str.length());
        boolean z = false;
        boolean z2 = false;
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (isSpace(cCharAt)) {
                if (z2) {
                    z = true;
                }
            } else {
                if (z) {
                    sb.append(' ');
                    z = false;
                }
                sb.append(toLowerAscii(foldPunctuation(cCharAt)));
                z2 = true;
            }
        }
        return sb.toString();
    }

    public static String key(String str, Mode mode) {
        return (mode == null ? "" : mode.id()) + "|" + normalizeQuestion(str);
    }

    private static boolean isSpace(char c) {
        return Character.isWhitespace(c) || Character.isSpaceChar(c);
    }

    private static char foldPunctuation(char c) {
        if (c >= 65281 && c <= 65374) {
            return (char) (c - 65248);
        }
        switch (c) {
            case 8216:
                return '\'';
            case 8217:
                return '\'';
            case 8220:
                return '\"';
            case 8221:
                return '\"';
            case 12288:
                return ' ';
            case 12289:
                return ',';
            case 12290:
                return '.';
            case 12296:
                return '<';
            case 12297:
                return '>';
            case 12298:
                return '<';
            case 12299:
                return '>';
            case 12300:
                return '\"';
            case 12301:
                return '\"';
            case 12302:
                return '\"';
            case 12303:
                return '\"';
            case 12304:
                return '[';
            case 12305:
                return ']';
            case 12308:
                return '[';
            case 12309:
                return ']';
            default:
                return c;
        }
    }

    private static char toLowerAscii(char c) {
        if (c >= 'A' && c <= 'Z') {
            return (char) ((c - 'A') + 97);
        }
        return c;
    }

    private LinkedHashMap<String, Entry> newBucket() {
        return new LinkedHashMap<>(16, 0.75f, true);
    }

    private void evictIfOver(LinkedHashMap<String, Entry> linkedHashMap) {
        int i = this.maxEntriesPerBucket;
        while (linkedHashMap.size() > i) {
            Iterator<String> it = linkedHashMap.keySet().iterator();
            String next = it.hasNext() ? it.next() : null;
            if (next != null) {
                linkedHashMap.remove(next);
                this.evictions++;
            } else {
                return;
            }
        }
    }

    private int purgeExpired(LinkedHashMap<String, Entry> linkedHashMap, long j) {
        Iterator<Map.Entry<String, Entry>> it = linkedHashMap.entrySet().iterator();
        while (it.hasNext()) {
            if (it.next().getValue().isExpired(j, this.ttlMs)) {
                it.remove();
                this.expirations++;
            }
        }
        return linkedHashMap.size();
    }
}
