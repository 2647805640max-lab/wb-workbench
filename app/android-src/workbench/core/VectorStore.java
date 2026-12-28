package com.local.workbench.core;

import android.util.Log;
import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.ModelManager;
import com.local.workbench.NativeLlama;
import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.pipeline.AnswerPolicy;
import java.io.File;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Collections;
import java.util.Comparator;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.regex.Pattern;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class VectorStore {
    public static final int CHUNK_MIN = 24;
    public static final int CHUNK_OVERLAP = 80;
    public static final int CHUNK_TARGET = 400;
    private static final Pattern COLLECTION_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{0,31}(:[a-z][a-z0-9-]{0,31})?$");
    public static final long DAY_MS = 86400000;
    private static final int EMBED_CTX = 1024;
    public static final String EMBED_MODEL_ID = "qwen3-embedding-0.6b-q8_0";
    private static final int EMBED_QUEUE_MAX = 32;
    public static final double SCORE_THRESHOLD = 0.01d;
    public static final int SEARCH_LIMIT_MAX = 50;
    public static final int SEARCH_LIMIT_MIN = 1;
    public static final int SEARCH_SCAN_LIMIT = 5000;
    public static final String SHARED_PREFIX = "shared:";
    private static final String TAG = "WB-VectorStore";
    public static final double WINDOW_UNKNOWN_PENALTY = 0.5d;
    private final Db db;
    private NativeLlama embedder;
    private final Object embedLock = new Object();
    private final AtomicInteger embedPending = new AtomicInteger(0);
    private boolean embedderReady = false;
    private boolean embedFailed = false;
    private String embedError = null;

    public static final class TimeWindow {
        public static final TimeWindow NONE = new TimeWindow(0, 0);
        public final long from;
        public final long to;

        public TimeWindow(long j, long j2) {
            this.from = j;
            this.to = j2;
        }

        public static TimeWindow of(long j, long j2) {
            return new TimeWindow(j, j2);
        }

        public static TimeWindow lastDays(long j, long j2) {
            if (j <= 0) {
                return NONE;
            }
            long j3 = j2 - (j * VectorStore.DAY_MS);
            return j3 < 0 ? new TimeWindow(0L, j2) : new TimeWindow(j3, j2);
        }

        public static TimeWindow today(long j) {
            try {
                Calendar calendar = Calendar.getInstance();
                calendar.setTimeInMillis(j);
                calendar.set(11, 0);
                calendar.set(12, 0);
                calendar.set(13, 0);
                calendar.set(14, 0);
                return new TimeWindow(calendar.getTimeInMillis(), j);
            } catch (Throwable th) {
                return lastDays(1L, j);
            }
        }

        public boolean isConstrained() {
            return this.from > 0 || this.to > 0;
        }

        public boolean contains(long j) {
            if (j <= 0) {
                return false;
            }
            if (this.from <= 0 || j >= this.from) {
                return this.to <= 0 || j <= this.to;
            }
            return false;
        }

        public boolean outside(long j) {
            if (j <= 0) {
                return false;
            }
            return !contains(j);
        }

        public String toString() {
            return "TimeWindow[" + this.from + "," + this.to + "]";
        }
    }

    public static final class Piece {
        public final int charEnd;
        public final int charStart;
        public final String text;

        Piece(String str, int i, int i2) {
            this.text = str;
            this.charStart = i;
            this.charEnd = i2;
        }
    }

    public static final class Hit {
        public final String id;
        public final JSONObject meta;
        public final long publishedAt;
        public final double score;
        public final String text;

        Hit(String str, double d, String str2, JSONObject jSONObject) {
            this(str, d, str2, jSONObject, 0L);
        }

        Hit(String str, double d, String str2, JSONObject jSONObject, long j) {
            this.id = str;
            this.score = d;
            this.text = str2;
            this.meta = jSONObject;
            this.publishedAt = j;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                double d = this.score;
                if (Double.isNaN(d) || Double.isInfinite(d)) {
                    d = 0.0d;
                }
                jSONObject.put("score", Math.round(d * 10000.0d) / 10000.0d);
                jSONObject.put("text", this.text == null ? "" : this.text);
                jSONObject.put("meta", this.meta == null ? new JSONObject() : this.meta);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public VectorStore(Db db) {
        this.db = db;
    }

    public int upsert(String str, String str2, String str3, JSONObject jSONObject, String str4) {
        return upsert(str, str2, str3, jSONObject, str4, publishedAtOf(jSONObject));
    }

    public int upsert(final String str, final String str2, String str3, JSONObject jSONObject, final String str4, final long j) {
        if (!collectionOwnedBy(str, str4)) {
            throw new IllegalArgumentException("集合不属于本模块：" + str4);
        }
        final String str5 = str3 == null ? "" : str3;
        final List<Piece> listChunk = chunk(str5);
        boolean zEnsureEmbedder = ensureEmbedder();
        final ArrayList arrayList = new ArrayList();
        int i = 0;
        while (true) {
            float[] fArrEmbed = null;
            if (i >= listChunk.size()) {
                break;
            }
            if (zEnsureEmbedder && (fArrEmbed = embed(listChunk.get(i).text)) == null) {
                zEnsureEmbedder = false;
            }
            arrayList.add(fArrEmbed);
            i++;
        }
        final long jCurrentTimeMillis = System.currentTimeMillis();
        final String string = jSONObject == null ? "{}" : jSONObject.toString();
        final String strOptString = jSONObject == null ? null : jSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, null);
        final String strOptString2 = jSONObject == null ? null : jSONObject.optString("source_uri", null);
        final String strSha1 = sha1(str5);
        final int iConsistentDim = consistentDim(arrayList);
        final boolean z = zEnsureEmbedder && iConsistentDim > 0;
        if (zEnsureEmbedder && iConsistentDim <= 0) {
            Log.w(TAG, "向量维度不一致（module=" + str + "，doc=" + str2 + "），本篇降级为关键词模式（不写向量）");
        }
        this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.core.VectorStore.1
            @Override // java.lang.Runnable
            public void run() {
                Set setCollectionsOfDoc = VectorStore.this.collectionsOfDoc(str, str2);
                VectorStore.this.db.exec("INSERT OR REPLACE INTO doc(id, module, collection, title, source_uri, content, meta, hash, created_at, updated_at, deleted_at) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)", new Object[]{str2, str, str4, strOptString, strOptString2, str5, string, strSha1, Long.valueOf(jCurrentTimeMillis), Long.valueOf(jCurrentTimeMillis)});
                VectorStore.this.db.exec("DELETE FROM vec WHERE module=? AND chunk_id IN (SELECT id FROM chunk WHERE module=? AND doc_id=?)", new Object[]{str, str, str2});
                VectorStore.this.db.exec("DELETE FROM chunk WHERE module=? AND doc_id=?", new Object[]{str, str2});
                int i2 = 0;
                while (i2 < listChunk.size()) {
                    Piece piece = (Piece) listChunk.get(i2);
                    String str6 = str2 + "#" + i2;
                    Set set = setCollectionsOfDoc;
                    int i3 = i2;
                    VectorStore.this.db.exec("INSERT OR REPLACE INTO chunk(id, module, doc_id, collection, ordinal, text, char_start, char_end, hash, created_at, published_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", new Object[]{str6, str, str2, str4, Integer.valueOf(i2), piece.text, Integer.valueOf(piece.charStart), Integer.valueOf(piece.charEnd), VectorStore.sha1(piece.text), Long.valueOf(jCurrentTimeMillis), Long.valueOf(j)});
                    float[] fArr = (float[]) arrayList.get(i3);
                    if (z && fArr != null) {
                        VectorStore.this.db.exec("INSERT OR REPLACE INTO vec(module, chunk_id, collection, model_id, dim, vec, updated_at) VALUES(?,?,?,?,?,?,?)", new Object[]{str, str6, str4, VectorStore.EMBED_MODEL_ID, Integer.valueOf(fArr.length), VectorStore.encodeVector(fArr), Long.valueOf(jCurrentTimeMillis)});
                    }
                    i2 = i3 + 1;
                    setCollectionsOfDoc = set;
                }
                Set set2 = setCollectionsOfDoc;
                set2.add(str4);
                VectorStore.this.db.exec("INSERT OR REPLACE INTO vec_collection(module, collection, model_id, dim, chunk_count, updated_at) VALUES(?,?,?,?,?,?)", new Object[]{str, str4, z ? VectorStore.EMBED_MODEL_ID : null, iConsistentDim > 0 ? Integer.valueOf(iConsistentDim) : null, Integer.valueOf(VectorStore.this.countChunks(str, str4)), Long.valueOf(jCurrentTimeMillis)});
                VectorStore.this.recountCollections(str, set2, jCurrentTimeMillis);
            }
        });
        return listChunk.size();
    }

    public static long publishedAtOf(JSONObject jSONObject) {
        if (jSONObject == null) {
            return 0L;
        }
        try {
            long jOptLong = jSONObject.optLong("publishedAt", 0L);
            if (jOptLong > 0) {
                return jOptLong;
            }
            long jOptLong2 = jSONObject.optLong("time", 0L);
            if (jOptLong2 > 0) {
                return jOptLong2;
            }
            long jOptLong3 = jSONObject.optLong("published_at", 0L);
            if (jOptLong3 > 0) {
                return jOptLong3;
            }
            return 0L;
        } catch (Throwable th) {
            return 0L;
        }
    }

    public static int backfillPublishedAt(Db db, int i) {
        long jPublishedAtOf;
        if (db == null) {
            return 0;
        }
        if (i <= 0) {
            i = 2000;
        }
        try {
            Db.Result resultQueryResult = db.queryResult("SELECT c.id, c.module, d.meta FROM chunk c LEFT JOIN doc d ON d.module = c.module AND d.id = c.doc_id WHERE c.published_at IS NULL OR c.published_at = 0 LIMIT " + i, null);
            if (resultQueryResult == null || resultQueryResult.rows == null) {
                return 0;
            }
            int i2 = 0;
            for (int i3 = 0; i3 < resultQueryResult.rows.size(); i3++) {
                try {
                    Object[] objArr = resultQueryResult.rows.get(i3);
                    if (objArr != null && objArr.length >= 3) {
                        String strValueOf = "";
                        String strValueOf2 = objArr[0] == null ? "" : String.valueOf(objArr[0]);
                        if (objArr[1] != null) {
                            strValueOf = String.valueOf(objArr[1]);
                        }
                        if (strValueOf2.length() != 0 && strValueOf.length() != 0) {
                            if (objArr[2] != null) {
                                try {
                                    jPublishedAtOf = publishedAtOf(new JSONObject(String.valueOf(objArr[2])));
                                } catch (Throwable th) {
                                    jPublishedAtOf = 0;
                                }
                            } else {
                                jPublishedAtOf = 0;
                            }
                            if (jPublishedAtOf > 0) {
                                try {
                                    db.exec("UPDATE chunk SET published_at=? WHERE module=? AND id=?", new Object[]{Long.valueOf(jPublishedAtOf), strValueOf, strValueOf2});
                                    i2++;
                                } catch (Throwable th2) {
                                }
                            }
                        }
                    }
                } catch (Throwable th3) {
                    return i2;
                }
            }
            return i2;
        } catch (Throwable th4) {
            return 0;
        }
    }

    public void delete(final String str, final String str2) {
        this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.core.VectorStore.2
            @Override // java.lang.Runnable
            public void run() {
                long jCurrentTimeMillis = System.currentTimeMillis();
                Set setCollectionsOfDoc = VectorStore.this.collectionsOfDoc(str, str2);
                VectorStore.this.db.exec("DELETE FROM vec WHERE module=? AND chunk_id IN (SELECT id FROM chunk WHERE module=? AND doc_id=?)", new Object[]{str, str, str2});
                VectorStore.this.db.exec("DELETE FROM chunk WHERE module=? AND doc_id=?", new Object[]{str, str2});
                VectorStore.this.db.exec("DELETE FROM doc WHERE module=? AND id=?", new Object[]{str, str2});
                VectorStore.this.recountCollections(str, setCollectionsOfDoc, jCurrentTimeMillis);
            }
        });
    }

    /* JADX INFO: Access modifiers changed from: private */
    public Set<String> collectionsOfDoc(String str, String str2) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        try {
            Db.Result resultQueryResult = this.db.queryResult("SELECT DISTINCT collection FROM chunk WHERE module=? AND doc_id=?", new Object[]{str, str2});
            for (int i = 0; i < resultQueryResult.rows.size(); i++) {
                addCollection(linkedHashSet, resultQueryResult.rows.get(i)[0]);
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "读取文档旧集合失败（module=" + str + "，doc=" + str2 + "）：" + e.getMessage());
        }
        try {
            Db.Result resultQueryResult2 = this.db.queryResult("SELECT collection FROM doc WHERE module=? AND id=?", new Object[]{str, str2});
            for (int i2 = 0; i2 < resultQueryResult2.rows.size(); i2++) {
                addCollection(linkedHashSet, resultQueryResult2.rows.get(i2)[0]);
            }
        } catch (RuntimeException e2) {
            Log.w(TAG, "读取文档集合失败（module=" + str + "，doc=" + str2 + "）：" + e2.getMessage());
        }
        return linkedHashSet;
    }

    private static void addCollection(Set<String> set, Object obj) {
        if (obj == null) {
            return;
        }
        String strValueOf = String.valueOf(obj);
        if (strValueOf.length() > 0) {
            set.add(strValueOf);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public int countChunks(String str, String str2) {
        Db.Result resultQueryResult = this.db.queryResult("SELECT COUNT(*) AS c FROM chunk WHERE module=? AND collection=?", new Object[]{str, str2});
        if (resultQueryResult.rows.isEmpty() || !(resultQueryResult.rows.get(0)[0] instanceof Number)) {
            return 0;
        }
        return ((Number) resultQueryResult.rows.get(0)[0]).intValue();
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void recountCollections(String str, Set<String> set, long j) {
        if (set == null || set.isEmpty()) {
            return;
        }
        for (String str2 : set) {
            if (str2 != null && str2.length() != 0) {
                this.db.exec("UPDATE vec_collection SET chunk_count=?, updated_at=? WHERE module=? AND collection=?", new Object[]{Integer.valueOf(countChunks(str, str2)), Long.valueOf(j), str, str2});
            }
        }
    }

    public List<Hit> search(String str, String str2, int i, String str3) {
        return search(str, str2, i, str3, TimeWindow.NONE);
    }

    public List<Hit> search(String str, String str2, int i, String str3, TimeWindow timeWindow) {
        List<Hit> listSearchByKeyword;
        ArrayList arrayList = new ArrayList();
        if (str2 == null || str2.trim().length() == 0 || i <= 0) {
            return arrayList;
        }
        if (!collectionAccessible(str, str3)) {
            Log.w(TAG, "检索被拒：集合不属于本模块（module=" + str + "，collection=" + str3 + "）");
            return arrayList;
        }
        int iClampLimit = clampLimit(i);
        if (timeWindow == null) {
            timeWindow = TimeWindow.NONE;
        }
        float[] fArrEmbed = embed(str2);
        boolean z = fArrEmbed != null && fArrEmbed.length > 0;
        if (z) {
            listSearchByKeyword = searchByVector(str, fArrEmbed, iClampLimit, str3, timeWindow);
        } else {
            listSearchByKeyword = searchByKeyword(str, str2, iClampLimit, str3, timeWindow);
        }
        if (z && listSearchByKeyword.isEmpty()) {
            listSearchByKeyword = searchByKeyword(str, str2, iClampLimit, str3, timeWindow);
        }
        for (int i2 = 0; i2 < listSearchByKeyword.size(); i2++) {
            arrayList.add(listSearchByKeyword.get(i2));
        }
        return arrayList;
    }

    public static int clampLimit(int i) {
        if (i < 1) {
            return 1;
        }
        if (i > 50) {
            return 50;
        }
        return i;
    }

    private List<Hit> searchByVector(String str, float[] fArr, int i, String str2, TimeWindow timeWindow) {
        ArrayList arrayList = new ArrayList();
        boolean zIsSharedCollection = isSharedCollection(str2);
        StringBuilder sb = new StringBuilder("SELECT v.module, v.chunk_id, v.vec, c.published_at FROM vec v LEFT JOIN chunk c ON c.module = v.module AND c.id = v.chunk_id WHERE v.model_id=? AND v.dim=?");
        ArrayList arrayList2 = new ArrayList();
        arrayList2.add(EMBED_MODEL_ID);
        arrayList2.add(Integer.valueOf(fArr.length));
        appendScope(sb, arrayList2, str, str2, zIsSharedCollection, "v.");
        sb.append(" ORDER BY v.module ASC, v.chunk_id ASC LIMIT ").append(5000);
        try {
            Db.Result resultQueryResult = this.db.queryResult(sb.toString(), arrayList2.toArray(), 5000);
            warnIfScanLimit("向量", str, str2, resultQueryResult.rows.size());
            ArrayList arrayList3 = new ArrayList();
            ArrayList arrayList4 = new ArrayList();
            ArrayList arrayList5 = new ArrayList();
            ArrayList arrayList6 = new ArrayList();
            char c = 0;
            int i2 = 0;
            while (i2 < resultQueryResult.rows.size()) {
                Object[] objArr = resultQueryResult.rows.get(i2);
                String strValueOf = objArr[c] == null ? str : String.valueOf(objArr[c]);
                String strValueOf2 = objArr[1] == null ? null : String.valueOf(objArr[1]);
                float[] fArrDecodeVector = decodeVector(objArr[2]);
                if (strValueOf2 == null) {
                    resultQueryResult = resultQueryResult;
                } else if (fArrDecodeVector == null) {
                    resultQueryResult = resultQueryResult;
                } else {
                    long jLongValue = (objArr.length <= 3 || !(objArr[3] instanceof Number)) ? 0L : ((Number) objArr[3]).longValue();
                    if (timeWindow == null || !timeWindow.isConstrained() || !timeWindow.outside(jLongValue)) {
                        double dCosine = cosine(fArr, fArrDecodeVector);
                        if (dCosine > 0.01d) {
                            if ((jLongValue <= 0) && timeWindow != null && timeWindow.isConstrained()) {
                                dCosine *= 0.5d;
                            }
                            arrayList3.add(new double[]{dCosine});
                            arrayList4.add(strValueOf2);
                            arrayList5.add(strValueOf);
                            arrayList6.add(Long.valueOf(jLongValue));
                        }
                    }
                }
                i2++;
                c = 0;
                resultQueryResult = resultQueryResult;
            }
            sortByScore(arrayList3, arrayList4, arrayList5);
            for (int i3 = 0; i3 < arrayList4.size() && arrayList.size() < i; i3++) {
                Hit hitBuildHit = buildHit((String) arrayList5.get(i3), (String) arrayList4.get(i3), ((double[]) arrayList3.get(i3))[0], EffectJournal.KIND_VECTOR, ((Long) arrayList6.get(i3)).longValue());
                if (hitBuildHit != null) {
                    arrayList.add(hitBuildHit);
                }
            }
            return arrayList;
        } catch (Db.LimitException e) {
            Log.e(TAG, "向量检索候选集超过 5000 行（module=" + str + "，collection=" + str2 + "）：" + e.getMessage());
            return arrayList;
        } catch (RuntimeException e2) {
            Log.e(TAG, "向量检索查询失败（module=" + str + "，collection=" + str2 + "）", e2);
            return arrayList;
        }
    }

    private List<Hit> searchByKeyword(String str, String str2, int i, String str3, TimeWindow timeWindow) {
        int i2;
        ArrayList arrayList = new ArrayList();
        boolean zIsSharedCollection = isSharedCollection(str3);
        StringBuilder sb = new StringBuilder("SELECT module, id, text, published_at FROM chunk WHERE 1=1");
        ArrayList arrayList2 = new ArrayList();
        appendScope(sb, arrayList2, str, str3, zIsSharedCollection, "");
        sb.append(" ORDER BY module ASC, id ASC LIMIT ").append(5000);
        try {
            Db.Result resultQueryResult = this.db.queryResult(sb.toString(), arrayList2.toArray(), 5000);
            warnIfScanLimit("关键词", str, str3, resultQueryResult.rows.size());
            List<String> listQueryTerms = queryTerms(str2);
            String lowerCase = str2.toLowerCase(Locale.US);
            ArrayList arrayList3 = new ArrayList();
            int i3 = 0;
            while (i3 < resultQueryResult.rows.size()) {
                Object[] objArr = resultQueryResult.rows.get(i3);
                String strValueOf = objArr[0] == null ? str : String.valueOf(objArr[0]);
                boolean z = true;
                String strValueOf2 = objArr[1] == null ? null : String.valueOf(objArr[1]);
                String strValueOf3 = objArr[2] == null ? "" : String.valueOf(objArr[2]);
                if (strValueOf2 == null) {
                    i2 = i3;
                } else {
                    long jLongValue = (objArr.length <= 3 || !(objArr[3] instanceof Number)) ? 0L : ((Number) objArr[3]).longValue();
                    if (timeWindow != null && timeWindow.isConstrained() && timeWindow.outside(jLongValue)) {
                        i2 = i3;
                    } else {
                        double dKeywordScore = keywordScore(listQueryTerms, strValueOf3, lowerCase);
                        if (dKeywordScore <= 0.0d) {
                            i2 = i3;
                        } else {
                            if (jLongValue > 0) {
                                z = false;
                            }
                            if (z && timeWindow != null && timeWindow.isConstrained()) {
                                dKeywordScore *= 0.5d;
                            }
                            i2 = i3;
                            Hit hitBuildHit = buildHit(strValueOf, strValueOf2, dKeywordScore, "keyword", jLongValue);
                            if (hitBuildHit != null) {
                                arrayList3.add(hitBuildHit);
                            }
                        }
                    }
                }
                i3 = i2 + 1;
            }
            Collections.sort(arrayList3, new Comparator<Hit>() { // from class: com.local.workbench.core.VectorStore.3
                @Override // java.util.Comparator
                public int compare(Hit hit, Hit hit2) {
                    if (hit2.score > hit.score) {
                        return 1;
                    }
                    if (hit2.score < hit.score) {
                        return -1;
                    }
                    return hit.id.compareTo(hit2.id);
                }
            });
            for (int i4 = 0; i4 < arrayList3.size() && arrayList.size() < i; i4++) {
                arrayList.add((Hit) arrayList3.get(i4));
            }
            return arrayList;
        } catch (Db.LimitException e) {
            Log.e(TAG, "关键词检索候选集超过 5000 行（module=" + str + "，collection=" + str3 + "）：" + e.getMessage());
            return arrayList;
        } catch (RuntimeException e2) {
            Log.e(TAG, "关键词检索查询失败（module=" + str + "，collection=" + str3 + "）", e2);
            return arrayList;
        }
    }

    private static void appendScope(StringBuilder sb, List<Object> list, String str, String str2, boolean z, String str3) {
        if (str2 != null && str2.length() > 0) {
            sb.append(" AND ").append(str3).append("collection=?");
            list.add(str2);
            if (!z) {
                sb.append(" AND ").append(str3).append("module=?");
                list.add(str);
                return;
            }
            return;
        }
        sb.append(" AND (").append(str3).append("module=? OR ").append(str3).append("collection LIKE ?)");
        list.add(str);
        list.add("shared:%");
    }

    static boolean isSharedCollection(String str) {
        return str != null && str.startsWith("shared:") && str.length() > "shared:".length();
    }

    public static boolean collectionOwnedBy(String str, String str2) {
        if (str == null || str.length() == 0 || str2 == null || str2.length() == 0 || !COLLECTION_PATTERN.matcher(str2).matches()) {
            return false;
        }
        if (isSharedCollection(str2)) {
            return true;
        }
        return str2.startsWith(str + ":");
    }

    public static boolean collectionAccessible(String str, String str2) {
        if (str2 == null || str2.length() == 0) {
            return true;
        }
        return collectionOwnedBy(str, str2);
    }

    private static void warnIfScanLimit(String str, String str2, String str3, int i) {
        if (i >= 5000) {
            Log.w(TAG, str + "检索候选集达到上限 5000 行，结果可能不完整（module=" + str2 + "，collection=" + str3 + "）");
        }
    }

    private Hit buildHit(String str, String str2, double d, String str3) {
        return buildHit(str, str2, d, str3, 0L);
    }

    private Hit buildHit(String str, String str2, double d, String str3, long j) {
        try {
            Db.Result resultQueryResult = this.db.queryResult("SELECT c.text, c.collection, c.ordinal, c.doc_id, d.meta, d.title FROM chunk c LEFT JOIN doc d ON d.module=c.module AND d.id=c.doc_id WHERE c.module=? AND c.id=?", new Object[]{str, str2});
            if (resultQueryResult.rows.isEmpty()) {
                return null;
            }
            Object[] objArr = resultQueryResult.rows.get(0);
            String strValueOf = objArr[0] == null ? "" : String.valueOf(objArr[0]);
            String strValueOf2 = objArr[1] == null ? "" : String.valueOf(objArr[1]);
            String strValueOf3 = objArr[3] == null ? "" : String.valueOf(objArr[3]);
            JSONObject jSONObject = new JSONObject();
            if (objArr[4] != null) {
                try {
                    JSONObject jSONObject2 = new JSONObject(String.valueOf(objArr[4]));
                    Iterator<String> itKeys = jSONObject2.keys();
                    while (itKeys.hasNext()) {
                        String next = itKeys.next();
                        jSONObject.put(next, jSONObject2.get(next));
                    }
                } catch (Throwable th) {
                }
            }
            if (objArr[5] != null && jSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "").length() == 0) {
                try {
                    jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, String.valueOf(objArr[5]));
                } catch (Throwable th2) {
                }
            }
            try {
                jSONObject.put("docId", strValueOf3);
                jSONObject.put("collection", strValueOf2);
                jSONObject.put("module", str);
                jSONObject.put("ordinal", Integer.valueOf(toInt(objArr[2], 0)));
                jSONObject.put("mode", str3);
                jSONObject.put("publishedAt", Long.valueOf(j));
                jSONObject.put("timeUnknown", Boolean.valueOf(j <= 0));
            } catch (Throwable th3) {
            }
            return new Hit(str2, d, strValueOf, jSONObject, j);
        } catch (RuntimeException e) {
            Log.w(TAG, "组装命中失败（module=" + str + "，chunk=" + str2 + "）", e);
            return null;
        }
    }

    private static void sortByScore(final List<double[]> list, final List<String> list2, final List<String> list3) {
        ArrayList arrayList = new ArrayList();
        for (int i = 0; i < list2.size(); i++) {
            arrayList.add(Integer.valueOf(i));
        }
        Collections.sort(arrayList, new Comparator<Integer>() { // from class: com.local.workbench.core.VectorStore.4
            @Override // java.util.Comparator
            public int compare(Integer num, Integer num2) {
                double d = ((double[]) list.get(num.intValue()))[0];
                double d2 = ((double[]) list.get(num2.intValue()))[0];
                if (d2 > d) {
                    return 1;
                }
                if (d2 < d) {
                    return -1;
                }
                int iCompareTo = ((String) list3.get(num.intValue())).compareTo((String) list3.get(num2.intValue()));
                return iCompareTo != 0 ? iCompareTo : ((String) list2.get(num.intValue())).compareTo((String) list2.get(num2.intValue()));
            }
        });
        ArrayList arrayList2 = new ArrayList();
        ArrayList arrayList3 = new ArrayList();
        ArrayList arrayList4 = new ArrayList();
        for (int i2 = 0; i2 < arrayList.size(); i2++) {
            int iIntValue = ((Integer) arrayList.get(i2)).intValue();
            arrayList2.add(list.get(iIntValue));
            arrayList3.add(list2.get(iIntValue));
            arrayList4.add(list3.get(iIntValue));
        }
        list.clear();
        list.addAll(arrayList2);
        list2.clear();
        list2.addAll(arrayList3);
        list3.clear();
        list3.addAll(arrayList4);
    }

    public List<Piece> chunk(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        String strReplace = stripFrontmatter(str).replace("\r\n", "\n").replace('\r', '\n');
        ArrayList arrayList2 = new ArrayList();
        for (String str2 : strReplace.split("\\n\\s*\\n+")) {
            String strTrim = str2.trim();
            if (strTrim.length() != 0) {
                if (strTrim.length() > 400) {
                    splitLongParagraph(strTrim, arrayList2);
                } else {
                    arrayList2.add(strTrim);
                }
            }
        }
        StringBuilder sb = new StringBuilder();
        int length = 0;
        for (int i = 0; i < arrayList2.size(); i++) {
            String str3 = (String) arrayList2.get(i);
            if (sb.length() > length && sb.length() + 1 + str3.length() > 400) {
                String strTrim2 = sb.toString().trim();
                addPiece(strTrim2, strReplace, arrayList);
                sb.setLength(0);
                if (strTrim2.length() > 0) {
                    if (strTrim2.length() > 80) {
                        strTrim2 = strTrim2.substring(strTrim2.length() - 80);
                    }
                    sb.append(strTrim2).append('\n');
                    length = sb.length();
                } else {
                    length = 0;
                }
            }
            if (sb.length() > 0) {
                sb.append('\n');
            }
            sb.append(str3);
        }
        if (sb.length() > length && (sb.length() - length >= 24 || arrayList.isEmpty())) {
            addPiece(sb.toString(), strReplace, arrayList);
        }
        return arrayList;
    }

    private static void addPiece(String str, String str2, List<Piece> list) {
        if (str == null) {
            return;
        }
        String strTrim = str.trim();
        if (strTrim.length() < 24) {
            return;
        }
        if (list.isEmpty() || !list.get(list.size() - 1).text.equals(strTrim)) {
            int iIndexOf = str2.indexOf(strTrim);
            if (iIndexOf < 0) {
                iIndexOf = 0;
            }
            list.add(new Piece(strTrim, iIndexOf, strTrim.length() + iIndexOf));
        }
    }

    private static void splitLongParagraph(String str, List<String> list) {
        int i;
        int length = str.length();
        int iMax = Math.max(1, AnswerPolicy.MAX_ANSWER_TOKENS);
        int iMax2 = 0;
        while (iMax2 < length) {
            int iMin = Math.min(length, iMax2 + CHUNK_TARGET);
            if (iMin < length) {
                int iMin2 = Math.min(length, iMax2 + iMax);
                int i2 = iMin - 1;
                while (true) {
                    if (i2 < iMin2) {
                        i = -1;
                        break;
                    }
                    char cCharAt = str.charAt(i2);
                    if (cCharAt != 12290 && cCharAt != 65281 && cCharAt != 65311 && cCharAt != 65307 && cCharAt != '.' && cCharAt != '!' && cCharAt != '?' && cCharAt != ';' && cCharAt != '\n') {
                        i2--;
                    } else {
                        i = i2 + 1;
                        break;
                    }
                }
                if (i > iMax2 + 24) {
                    iMin = i;
                }
            }
            String strTrim = str.substring(iMax2, iMin).trim();
            if (strTrim.length() >= 24) {
                list.add(strTrim);
            } else if (strTrim.length() > 0 && !list.isEmpty()) {
                list.add(list.remove(list.size() - 1) + strTrim);
            }
            if (iMin < length) {
                iMax2 = Math.max(iMin - 80, iMax2 + 1);
            } else {
                return;
            }
        }
    }

    static String stripFrontmatter(String str) {
        int iIndexOf;
        if (str == null) {
            return "";
        }
        if (str.startsWith("\ufeff")) {
            str = str.substring(1);
        }
        if (!str.startsWith("---") || (iIndexOf = str.indexOf(10)) < 0 || !str.substring(0, iIndexOf).trim().equals("---")) {
            return str;
        }
        int i = iIndexOf + 1;
        while (i <= str.length()) {
            int iIndexOf2 = str.indexOf(10, i);
            String strTrim = (iIndexOf2 < 0 ? str.substring(i) : str.substring(i, iIndexOf2)).trim();
            if (strTrim.equals("---") || strTrim.equals("...")) {
                return iIndexOf2 < 0 ? "" : str.substring(iIndexOf2 + 1);
            }
            if (iIndexOf2 < 0) {
                break;
            }
            i = iIndexOf2 + 1;
        }
        return str;
    }

    static List<String> queryTerms(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        for (String str2 : str.toLowerCase(Locale.US).split("[\\s,，。；;：:、!?！？()（）\\[\\]【】\"'“”‘’<>《》|/\\\\]+")) {
            String strTrim = str2.trim();
            if (strTrim.length() != 0) {
                if (strTrim.length() >= 6) {
                    int i = 0;
                    while (true) {
                        int i2 = i + 2;
                        if (i2 <= strTrim.length()) {
                            String strSubstring = strTrim.substring(i, i2);
                            if (!arrayList.contains(strSubstring)) {
                                arrayList.add(strSubstring);
                            }
                            i++;
                        }
                    }
                } else if (!arrayList.contains(strTrim)) {
                    arrayList.add(strTrim);
                }
            }
        }
        return arrayList;
    }

    static double keywordScore(List<String> list, String str, String str2) {
        if (list == null || list.isEmpty()) {
            return 0.0d;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        if (lowerCase.contains(str2)) {
            return 0.95d;
        }
        int i = 0;
        for (int i2 = 0; i2 < list.size(); i2++) {
            if (lowerCase.contains(list.get(i2))) {
                i++;
            }
        }
        if (i == 0) {
            return 0.0d;
        }
        return ((double) i) / ((double) list.size());
    }

    public float[] embed(String str) {
        if (str == null || str.length() == 0 || !ensureEmbedder()) {
            return null;
        }
        if (this.embedPending.incrementAndGet() > 32) {
            this.embedPending.decrementAndGet();
            return null;
        }
        try {
            synchronized (this.embedLock) {
                try {
                    float[] fArrEmbed = this.embedder.embed(str);
                    if (fArrEmbed != null && fArrEmbed.length != 0) {
                        this.embedPending.decrementAndGet();
                        return fArrEmbed;
                    }
                    this.embedFailed = true;
                    this.embedError = "embed 返回空";
                    this.embedPending.decrementAndGet();
                    return null;
                } catch (Throwable th) {
                    this.embedFailed = true;
                    this.embedError = String.valueOf(th.getMessage());
                    this.embedPending.decrementAndGet();
                    return null;
                }
            }
        } catch (Throwable th2) {
            this.embedPending.decrementAndGet();
            throw th2;
        }
    }

    private boolean ensureEmbedder() {
        boolean zLoad;
        synchronized (this.embedLock) {
            if (this.embedderReady) {
                return true;
            }
            if (this.embedFailed) {
                return false;
            }
            if (!NativeLlama.available()) {
                this.embedError = "原生库未加载";
                return false;
            }
            try {
                File fileEmbedFile = ModelManager.embedFile();
                if (fileEmbedFile != null && fileEmbedFile.exists() && fileEmbedFile.length() > 0) {
                    NativeLlama nativeLlama = new NativeLlama();
                    try {
                        zLoad = nativeLlama.load(fileEmbedFile.getAbsolutePath(), defaultThreads(), EMBED_CTX, true);
                    } catch (Throwable th) {
                        this.embedError = String.valueOf(th.getMessage());
                        zLoad = false;
                    }
                    if (!zLoad && defaultThreads() > 2) {
                        try {
                            zLoad = nativeLlama.load(fileEmbedFile.getAbsolutePath(), 2, EMBED_CTX, true);
                        } catch (Throwable th2) {
                        }
                    }
                    if (!zLoad) {
                        try {
                            nativeLlama.free();
                        } catch (Throwable th3) {
                        }
                        this.embedFailed = true;
                        if (this.embedError == null) {
                            this.embedError = "embedding 模型加载失败";
                        }
                        return false;
                    }
                    this.embedder = nativeLlama;
                    this.embedderReady = true;
                    this.embedError = null;
                    return true;
                }
                this.embedError = "embedding 模型缺失";
                return false;
            } catch (Throwable th4) {
                this.embedError = "模型路径不可用";
                return false;
            }
        }
    }

    public String status() {
        synchronized (this.embedLock) {
            if (this.embedderReady) {
                return "ok";
            }
            if (this.embedFailed) {
                return "degraded (keyword): " + (this.embedError == null ? "" : this.embedError);
            }
            return "unavailable";
        }
    }

    public boolean vectorReady() {
        synchronized (this.embedLock) {
            if (this.embedderReady) {
                return true;
            }
            if (this.embedFailed) {
                return false;
            }
            try {
                File fileEmbedFile = ModelManager.embedFile();
                return fileEmbedFile != null && fileEmbedFile.exists() && fileEmbedFile.length() > 0 && NativeLlama.available();
            } catch (Throwable th) {
                return false;
            }
        }
    }

    public void release() {
        synchronized (this.embedLock) {
            if (this.embedder != null) {
                try {
                    this.embedder.free();
                } catch (Throwable th) {
                }
                this.embedder = null;
            }
            this.embedderReady = false;
        }
    }

    private static int defaultThreads() {
        return Math.max(2, Math.min(4, Runtime.getRuntime().availableProcessors()));
    }

    public static byte[] encodeVector(float[] fArr) {
        if (fArr == null) {
            return null;
        }
        for (float f : fArr) {
            if (Float.isNaN(f) || Float.isInfinite(f)) {
                return null;
            }
        }
        ByteBuffer byteBufferOrder = ByteBuffer.allocate(fArr.length * 4).order(ByteOrder.LITTLE_ENDIAN);
        byteBufferOrder.asFloatBuffer().put(fArr);
        return byteBufferOrder.array();
    }

    public static float[] decodeVector(Object obj) {
        if (!(obj instanceof byte[])) {
            return null;
        }
        byte[] bArr = (byte[]) obj;
        if (bArr.length < 4 || bArr.length % 4 != 0) {
            return null;
        }
        try {
            ByteBuffer byteBufferOrder = ByteBuffer.wrap(bArr).order(ByteOrder.LITTLE_ENDIAN);
            float[] fArr = new float[bArr.length / 4];
            byteBufferOrder.asFloatBuffer().get(fArr);
            return fArr;
        } catch (Throwable th) {
            return null;
        }
    }

    public static int consistentDim(List<float[]> list) {
        if (list == null || list.isEmpty()) {
            return 0;
        }
        int length = 0;
        for (int i = 0; i < list.size(); i++) {
            float[] fArr = list.get(i);
            if (fArr == null || fArr.length == 0) {
                return 0;
            }
            if (length == 0) {
                length = fArr.length;
            } else if (fArr.length != length) {
                return 0;
            }
        }
        return length;
    }

    public static double cosine(float[] fArr, float[] fArr2) {
        if (fArr == null || fArr2 == null) {
            return 0.0d;
        }
        int iMin = Math.min(fArr.length, fArr2.length);
        double d = 0.0d;
        double d2 = 0.0d;
        double d3 = 0.0d;
        for (int i = 0; i < iMin; i++) {
            double d4 = fArr[i];
            double d5 = fArr2[i];
            d2 += d4 * d5;
            d += d4 * d4;
            d3 += d5 * d5;
        }
        if (d <= 0.0d || d3 <= 0.0d) {
            return 0.0d;
        }
        double dSqrt = d2 / Math.sqrt(d * d3);
        if (Double.isNaN(dSqrt) || Double.isInfinite(dSqrt)) {
            return 0.0d;
        }
        return dSqrt;
    }

    private static int toInt(Object obj, int i) {
        if (obj == null) {
            return i;
        }
        if (obj instanceof Number) {
            return ((Number) obj).intValue();
        }
        try {
            return Integer.parseInt(String.valueOf(obj).trim());
        } catch (Throwable th) {
            return i;
        }
    }

    static String sha1(String str) {
        try {
            byte[] bArrDigest = MessageDigest.getInstance("SHA-1").digest(str.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder(bArrDigest.length * 2);
            for (byte b : bArrDigest) {
                String hexString = Integer.toHexString(b & 255);
                if (hexString.length() == 1) {
                    sb.append('0');
                }
                sb.append(hexString);
            }
            return sb.toString();
        } catch (Throwable th) {
            return String.valueOf(str.hashCode());
        }
    }
}
