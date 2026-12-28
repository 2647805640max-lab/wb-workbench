package com.local.workbench.pipeline;

import com.local.workbench.kb.KbExtractor;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class JevClassifier implements IntentRouter.DecidingClassifier {
    public static final double JEV_MIN_MARGIN = 0.05d;
    public static final double JEV_SCORE_THRESHOLD = 0.45d;
    private static final Map<String, String[]> PROTOTYPES;
    private final Embedder embedder;
    private String lastQuery;
    private float[] lastQueryVector;
    private final Map<String, float[]> cache = new HashMap();
    private boolean failed = false;

    public interface Embedder {
        float[] embed(String str);
    }

    static {
        LinkedHashMap linkedHashMap = new LinkedHashMap();
        linkedHashMap.put(IntentRouter.INTENT_STATS_QUERY, new String[]{"本机有多少条新闻", "一共有多少个文件", "统计一下本机存了多少条"});
        linkedHashMap.put(IntentRouter.INTENT_RAG_SEARCH, new String[]{"总结我的笔记", "我的知识库讲了什么", "根据本机资料回答这个问题"});
        linkedHashMap.put(IntentRouter.INTENT_CHITCHAT, new String[]{"你好", "你是谁", "谢谢"});
        linkedHashMap.put(IntentRouter.INTENT_CLOUD, new String[]{"今天天气怎么样", "最新的国际局势", "帮我翻译一句英文"});
        linkedHashMap.put(IntentRouter.INTENT_ACTION, new String[]{"打开设置", "安装这个插件"});
        linkedHashMap.put(IntentRouter.INTENT_NEWS, new String[]{"今天的新闻有哪些", "最新消息", "新闻速览"});
        PROTOTYPES = linkedHashMap;
    }

    public JevClassifier(Embedder embedder) {
        this.embedder = embedder;
    }

    @Override // com.local.workbench.pipeline.IntentRouter.Classifier
    public String[] labels() {
        return (String[]) IntentRouter.INTENTS.clone();
    }

    @Override // com.local.workbench.pipeline.IntentRouter.Classifier
    public double similarity(String str, String str2) {
        if (this.embedder == null || str == null || str2 == null) {
            return 0.0d;
        }
        return similarityTo(str2, queryVector(str));
    }

    private double similarityTo(String str, float[] fArr) {
        String[] strArrPrototypes;
        double d = 0.0d;
        if (fArr == null || isZeroVector(fArr) || (strArrPrototypes = prototypes(str)) == null || strArrPrototypes.length == 0) {
            return 0.0d;
        }
        for (int i = 0; i < strArrPrototypes.length; i++) {
            float[] fArrPrototypeVector = prototypeVector(str, i);
            if (fArrPrototypeVector != null && !isZeroVector(fArrPrototypeVector)) {
                double dScoreOf = scoreOf(cosine(fArr, fArrPrototypeVector));
                if (dScoreOf > d) {
                    d = dScoreOf;
                }
            }
        }
        return d;
    }

    @Override // com.local.workbench.pipeline.IntentRouter.DecidingClassifier
    public IntentRouter.DecidingClassifier.DecisionInfo decideResult(String str) {
        Decision decisionDecide = decide(str);
        return new IntentRouter.DecidingClassifier.DecisionInfo(decisionDecide.intent, decisionDecide.score, decisionDecide.margin, decisionDecide.confident);
    }

    public static final class Decision {
        public final boolean confident;
        public final String intent;
        public final double margin;
        public final double score;

        public Decision(String str, double d, double d2, boolean z) {
            this.intent = str;
            this.score = d;
            this.margin = d2;
            this.confident = z;
        }
    }

    public Decision decide(String str) {
        String[] strArrLabels = labels();
        float[] fArrQueryVector = (this.embedder == null || str == null) ? null : queryVector(str);
        boolean z = false;
        String str2 = null;
        double d = 0.0d;
        double d2 = 0.0d;
        for (String str3 : strArrLabels) {
            if (str3 != null && str3.length() != 0) {
                double dSimilarityTo = similarityTo(str3, fArrQueryVector);
                if (dSimilarityTo > d) {
                    str2 = str3;
                    d2 = d;
                    d = dSimilarityTo;
                } else if (dSimilarityTo > d2) {
                    d2 = dSimilarityTo;
                }
            }
        }
        if (str2 == null || d <= 0.0d) {
            return new Decision(null, 0.0d, 0.0d, false);
        }
        double d3 = d - d2;
        if (d >= 0.45d && d3 >= 0.05d) {
            z = true;
        }
        return new Decision(str2, d, d3, z);
    }

    public boolean available() {
        return (this.embedder == null || this.failed) ? false : true;
    }

    public void clearCache() {
        this.cache.clear();
        this.lastQuery = null;
        this.lastQueryVector = null;
        this.failed = false;
    }

    public String[] prototypes(String str) {
        String[] strArr = PROTOTYPES.get(str);
        if (strArr == null) {
            return null;
        }
        return (String[]) strArr.clone();
    }

    public Map<String, String[]> allPrototypes() {
        LinkedHashMap linkedHashMap = new LinkedHashMap();
        for (Map.Entry<String, String[]> entry : PROTOTYPES.entrySet()) {
            linkedHashMap.put(entry.getKey(), (String[]) entry.getValue().clone());
        }
        return linkedHashMap;
    }

    private float[] prototypeVector(String str, int i) {
        String str2 = str + "#" + i;
        if (this.cache.containsKey(str2)) {
            return this.cache.get(str2);
        }
        String[] strArr = PROTOTYPES.get(str);
        if (strArr == null || i < 0 || i >= strArr.length) {
            return null;
        }
        float[] fArrEmbedSafely = embedSafely(strArr[i]);
        this.cache.put(str2, fArrEmbedSafely);
        return fArrEmbedSafely;
    }

    private float[] queryVector(String str) {
        if (str != null && str.equals(this.lastQuery) && this.lastQueryVector != null) {
            return this.lastQueryVector;
        }
        float[] fArrEmbedSafely = embedSafely(str);
        this.lastQuery = str;
        this.lastQueryVector = fArrEmbedSafely;
        return fArrEmbedSafely;
    }

    private float[] embedSafely(String str) {
        if (this.embedder == null || str == null) {
            this.failed = true;
            return null;
        }
        if (this.failed) {
            return null;
        }
        try {
            float[] fArrEmbed = this.embedder.embed(str);
            if (fArrEmbed != null && fArrEmbed.length != 0) {
                return fArrEmbed;
            }
            this.failed = true;
            return null;
        } catch (Throwable th) {
            this.failed = true;
            return null;
        }
    }

    static boolean isZeroVector(float[] fArr) {
        if (fArr == null || fArr.length == 0) {
            return true;
        }
        for (float f : fArr) {
            if (f != KbExtractor.TEMPERATURE) {
                return false;
            }
        }
        return true;
    }

    static double cosine(float[] fArr, float[] fArr2) {
        if (fArr == null || fArr2 == null || fArr.length != fArr2.length || fArr.length == 0) {
            return 0.0d;
        }
        double d = 0.0d;
        double d2 = 0.0d;
        double d3 = 0.0d;
        for (int i = 0; i < fArr.length; i++) {
            d2 += ((double) fArr[i]) * ((double) fArr2[i]);
            d += ((double) fArr[i]) * ((double) fArr[i]);
            d3 += ((double) fArr2[i]) * ((double) fArr2[i]);
        }
        if (d <= 0.0d || d3 <= 0.0d) {
            return 0.0d;
        }
        double dSqrt = d2 / (Math.sqrt(d) * Math.sqrt(d3));
        if (dSqrt > 1.0d) {
            dSqrt = 1.0d;
        }
        if (dSqrt < -1.0d) {
            return -1.0d;
        }
        return dSqrt;
    }

    static double scoreOf(double d) {
        if (d < 0.0d) {
            return 0.0d;
        }
        if (d > 1.0d) {
            return 1.0d;
        }
        return d;
    }
}
