package com.local.workbench.pipeline;

import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class CacheStats {
    private static volatile AnswerCache answerCache;
    private static volatile RetrievalCache retrievalCache;

    private CacheStats() {
    }

    public static void registerAnswerCache(AnswerCache answerCache2) {
        answerCache = answerCache2;
    }

    public static void registerRetrievalCache(RetrievalCache retrievalCache2) {
        retrievalCache = retrievalCache2;
    }

    public static JSONObject answerStats() {
        AnswerCache answerCache2 = answerCache;
        if (answerCache2 == null) {
            return null;
        }
        try {
            return answerCache2.stats();
        } catch (Throwable th) {
            return null;
        }
    }

    public static JSONObject retrievalStats() {
        RetrievalCache retrievalCache2 = retrievalCache;
        if (retrievalCache2 == null) {
            return null;
        }
        try {
            return retrievalCache2.stats();
        } catch (Throwable th) {
            return null;
        }
    }

    /* JADX WARN: Code duplicated, block: B:13:0x001f A[Catch: all -> 0x001b, TRY_LEAVE, TryCatch #0 {all -> 0x001b, blocks: (B:9:0x0015, B:13:0x001f), top: B:16:0x0015 }] */
    public static JSONObject all() {
        JSONObject jSONObjectAnswerStats = answerStats();
        JSONObject jSONObjectRetrievalStats = retrievalStats();
        if (jSONObjectAnswerStats == null && jSONObjectRetrievalStats == null) {
            return null;
        }
        JSONObject jSONObject = new JSONObject();
        if (jSONObjectAnswerStats != null) {
            try {
                jSONObject.put("answer", jSONObjectAnswerStats);
                if (jSONObjectRetrievalStats != null) {
                    jSONObject.put("retrieval", jSONObjectRetrievalStats);
                }
            } catch (Throwable th) {
            }
        } else if (jSONObjectRetrievalStats != null) {
            jSONObject.put("retrieval", jSONObjectRetrievalStats);
        }
        return jSONObject;
    }
}
