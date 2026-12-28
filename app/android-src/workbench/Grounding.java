package com.local.workbench;

import android.content.Context;
import com.local.workbench.core.ConnectionPool;
import com.local.workbench.core.Core;
import com.local.workbench.core.Db;
import com.local.workbench.core.ModuleRegistry;
import com.local.workbench.core.VectorStore;
import com.local.workbench.pipeline.AnswerPolicy;
import com.local.workbench.pipeline.CloudPayload;
import com.local.workbench.pipeline.IntentRouter;
import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Grounding {
    private static final long DAY_MS = 86400000;
    public static final String KIND_NEWS = "news";
    public static final String KIND_NOTE = "note";
    public static final int MAX_HISTORY_ITEM_CHARS = 300;
    public static final int MAX_HISTORY_TOTAL_CHARS = 600;
    public static final int MAX_HISTORY_TURNS = 3;
    public static final int MAX_NEWS_SOURCES = 3;
    public static final int MAX_NOTE_SOURCES = 4;
    public static final int MAX_RELATIVE_DAYS = 30;
    public static final int MAX_SOURCES = 6;
    public static final int MAX_SOURCE_CHARS = 300;
    public static final int MAX_TOTAL_SOURCE_CHARS = 1200;
    private static final double MIN_KEYWORD = 0.25d;
    public static final String MODE_CHAT = "chat";
    public static final String MODE_GROUNDED = "grounded";
    public static final int NEWS_LOOKBACK = 32;
    public static final String NEWS_VECTOR_MODULE = "news";
    public static final int NEWS_VECTOR_TOP = 24;
    private static final double NOTE_MIN_VECTOR = 0.25d;
    public static final int NOTE_SEARCH_TOP = 12;
    public static final String NO_EVIDENCE_TEXT = "本机资料里没有找到相关内容，所以不猜。\n你可以试试：\n1. 先去「知识库」导入笔记或重建索引，再问一次；\n2. 想看新闻，打开「新闻」页点「刷新」抓取一轮；\n3. 需要通用回答，打开「深度思考」把问题交给云端模型。";
    private static final long RECENT_WINDOW_MS = 345600000;
    private static final long TODAY_WINDOW_MS = 129600000;
    private static final double VECTOR_HIT_BONUS = 0.25d;
    public static final double WINDOW_UNKNOWN_PENALTY = 0.5d;
    private static final double W_FRESH = 0.1d;
    private static final double W_KEYWORD = 0.3d;
    private static final double W_VECTOR = 0.6d;
    private static volatile Context appContext;
    private static volatile Db dbOverride;
    private static volatile NoteSearcher noteSearcher;
    private static volatile ConnectionPool.Lease ownLease;
    private static final String[] GREET_WORDS = {"你好", "您好", "嗨", "hi", "hello", "hey", "在吗", "在不在", "早上好", "上午好", "中午好", "下午好", "晚上好", "早安", "晚安", "谢谢", "多谢", "感谢", "辛苦了", "再见", "拜拜", "好的", "ok"};
    private static final String[] META_WORDS = {"你是谁", "你叫什么", "你是什么", "介绍一下你", "你能做什么", "你会什么", "能做什么", "有什么功能", "怎么用", "如何使用", "怎么使用", "能帮我做什么", "你能帮我", "你支持什么", "有什么能力", "你是哪个模型", "你是谁呀"};
    private static final String[] FACTUAL_WORDS = {"笔记", "文档", "文件", "新闻", "资讯", "记录", "日记", "日程", "待办", "总结", "查找", "搜索", "列出", "哪些", "多少", "几号", "什么时候", "时间", "数据", "知识库", "我的", "上次", "之前", "这篇", "内容", "摘要", "链接", "天气", "股票", "汇率", "翻译", "代码", "报错", "地址", "价格"};
    private static final String[] TODAY_WORDS = {"今天", "今日", "当天", "本日", "今早", "今晨", "今晚", "今儿", "本日新闻"};
    private static final String[] RECENT_WORDS = {"最近", "最新", "近期", "这几天", "近几天", "这两天", "最近几天", "刚刚"};
    private static final Pattern RELATIVE_DAYS = Pattern.compile("(?:最近|近|过去|前)(\\d+|[一二三四五六七八九十两])天");
    private static final String[] COMMUNITY_SOURCES = {"热帖", "热榜", "知乎", "贴吧", "微博", "论坛", "段子", "水贴", "小红书", "贴吧热"};
    public static final String NEWS_VECTOR_COLLECTION = "news:news";
    public static final String[][] NEWS_VECTOR_TARGETS = {new String[]{"news", NEWS_VECTOR_COLLECTION}, new String[]{"news", null}, new String[]{"newsvec", "newsvec:news"}};
    private static final String[][] DOMAIN_KEYWORDS = {new String[]{"finance", "财经", "金融", "股市", "股票", "基金", "汇率", "黄金", "债券", "比特币", "楼市"}, new String[]{"tech", "科技", "ai", "人工智能", "芯片", "手机", "数码", "互联网", "软件", "量子", "模型"}, new String[]{"world", "国际", "全球", "美国", "日本", "欧洲", "外交", "俄乌", "联合国"}, new String[]{"sport", "体育", "足球", "篮球", "nba", "网球", "奥运", "英超", "球队"}, new String[]{"entertainment", "娱乐", "影视", "明星", "电影", "音乐", "综艺", "演唱会"}, new String[]{"life", "生活", "健康", "美食", "旅游", "天气", "养生", "职场"}};
    private static final Comparator<Source> SCORE_DESC = new Comparator<Source>() { // from class: com.local.workbench.Grounding.1
        @Override // java.util.Comparator
        public int compare(Source source, Source source2) {
            if (source2.score > source.score) {
                return 1;
            }
            if (source2.score < source.score) {
                return -1;
            }
            return (source.title == null ? "" : source.title).compareTo(source2.title != null ? source2.title : "");
        }
    };
    private static volatile NewsVectorSearcher newsVectorSearcher = new CoreNewsVectorSearcher();

    public interface NewsVectorSearcher {
        Map<String, Double> search(String str, int i);
    }

    public interface NewsVectorSearcherWindowed extends NewsVectorSearcher {
        Map<String, Double> search(String str, int i, VectorStore.TimeWindow timeWindow);
    }

    public interface NoteSearcher {
        List<JSONObject> search(String str, int i);
    }

    private Grounding() {
    }

    public static final class Source {
        public final String chunkId;
        public final String kind;
        public final long publishedAt;
        public final String ref;
        public final double score;
        public final String sourceId;
        public final String text;
        public final String title;

        public Source(String str, String str2, String str3, String str4, double d) {
            this(str, str2, str3, str4, d, "", str3, 0L);
        }

        public Source(String str, String str2, String str3, String str4, double d, String str5, String str6) {
            this(str, str2, str3, str4, d, str5, str6, 0L);
        }

        public Source(String str, String str2, String str3, String str4, double d, String str5, String str6, long j) {
            this.kind = str == null ? "note" : str;
            this.title = str2 == null ? "" : str2;
            this.ref = str3 == null ? "" : str3;
            this.text = str4 == null ? "" : str4;
            this.score = d;
            this.chunkId = str5 == null ? "" : str5;
            this.sourceId = str6 == null ? this.ref : str6;
            this.publishedAt = j;
        }

        public boolean isNews() {
            return "news".equals(this.kind);
        }

        public String toString() {
            return this.kind + ":" + this.title + " (" + this.ref + ") " + this.score;
        }
    }

    static final class CoreNewsVectorSearcher implements NewsVectorSearcherWindowed {
        CoreNewsVectorSearcher() {
        }

        @Override // com.local.workbench.Grounding.NewsVectorSearcher
        public Map<String, Double> search(String str, int i) {
            return search(str, i, VectorStore.TimeWindow.NONE);
        }

        @Override // com.local.workbench.Grounding.NewsVectorSearcherWindowed
        public Map<String, Double> search(String str, int i, VectorStore.TimeWindow timeWindow) {
            HashMap map = new HashMap();
            try {
                Core core = Core.get();
                if (core != null && core.vectors() != null) {
                    List listNewsVectorTargets = Grounding.newsVectorTargets();
                    for (int i2 = 0; i2 < listNewsVectorTargets.size() && map.isEmpty(); i2++) {
                        List<VectorStore.Hit> listSearch = core.vectors().search(((String[]) listNewsVectorTargets.get(i2))[0], str, i, ((String[]) listNewsVectorTargets.get(i2))[1], timeWindow);
                        if (listSearch != null) {
                            for (int i3 = 0; i3 < listSearch.size(); i3++) {
                                VectorStore.Hit hit = listSearch.get(i3);
                                if (hit != null) {
                                    String strArticleIdOf = articleIdOf(hit.id);
                                    if (strArticleIdOf.length() != 0) {
                                        Double d = (Double) map.get(strArticleIdOf);
                                        double d2 = hit.score;
                                        if (d == null || d2 > d.doubleValue()) {
                                            map.put(strArticleIdOf, Double.valueOf(d2));
                                        }
                                    }
                                }
                            }
                        }
                    }
                    return map;
                }
                return map;
            } catch (Throwable th) {
                return map;
            }
        }

        static String articleIdOf(String str) {
            if (str == null) {
                return "";
            }
            int iIndexOf = str.indexOf(35);
            if (iIndexOf > 0) {
                str = str.substring(0, iIndexOf);
            }
            if (str.startsWith("news:")) {
                return str.substring("news:".length());
            }
            return str;
        }
    }

    public static void setNoteSearcher(NoteSearcher noteSearcher2) {
        noteSearcher = noteSearcher2;
    }

    public static void setNewsVectorSearcher(NewsVectorSearcher newsVectorSearcher2) {
        if (newsVectorSearcher2 == null) {
            newsVectorSearcher2 = new CoreNewsVectorSearcher();
        }
        newsVectorSearcher = newsVectorSearcher2;
    }

    public static void init(Context context) {
        if (context == null) {
            context = null;
        } else {
            try {
                if (context.getApplicationContext() != null) {
                    context = context.getApplicationContext();
                }
            } catch (Throwable th) {
                appContext = null;
                return;
            }
        }
        appContext = context;
    }

    public static void setDbForTest(Db db) {
        dbOverride = db;
    }

    public static List<Source> retrieve(String str, boolean z) {
        return retrieveInternal(str, z, null, false);
    }

    public static List<Source> retrieve(String str, boolean z, VectorStore.TimeWindow timeWindow) {
        if (timeWindow == null) {
            timeWindow = VectorStore.TimeWindow.NONE;
        }
        return retrieveInternal(str, z, timeWindow, true);
    }

    public static VectorStore.TimeWindow timeWindowFor(String str) {
        long jTimeWindowLength = timeWindowLength(str);
        if (jTimeWindowLength <= 0) {
            return VectorStore.TimeWindow.NONE;
        }
        long jCurrentTimeMillis = System.currentTimeMillis();
        return VectorStore.TimeWindow.of(jCurrentTimeMillis - jTimeWindowLength, jCurrentTimeMillis);
    }

    private static List<Source> retrieveInternal(String str, boolean z, VectorStore.TimeWindow timeWindow, boolean z2) {
        ArrayList arrayList = new ArrayList();
        String strCollapse = collapse(str);
        if (strCollapse.isEmpty()) {
            return arrayList;
        }
        List<Source> listRetrieveNotes = retrieveNotes(strCollapse);
        List listRetrieveNews = z ? retrieveNews(strCollapse, timeWindow, z2) : new ArrayList();
        ArrayList arrayList2 = new ArrayList();
        addTop(arrayList2, listRetrieveNotes, 4);
        addTop(arrayList2, listRetrieveNews, 3);
        List<Source> listDedupe = dedupe(arrayList2);
        Collections.sort(listDedupe, SCORE_DESC);
        return applyBudget(listDedupe);
    }

    public static boolean isChitchat(String str) {
        String strCollapse = collapse(str);
        if (strCollapse.isEmpty()) {
            return false;
        }
        String strReplaceAll = strCollapse.toLowerCase(Locale.US).replaceAll("^[\\s，。！？!?、,.…~～:：;；]+", "").replaceAll("[\\s，。！？!?、,.…~～:：;；]+$", "");
        if (strReplaceAll.isEmpty() || strReplaceAll.length() > 40) {
            return false;
        }
        for (int i = 0; i < FACTUAL_WORDS.length; i++) {
            if (strReplaceAll.contains(FACTUAL_WORDS[i])) {
                return false;
            }
        }
        for (int i2 = 0; i2 < META_WORDS.length; i2++) {
            if (strReplaceAll.contains(META_WORDS[i2])) {
                return true;
            }
        }
        for (int i3 = 0; i3 < GREET_WORDS.length; i3++) {
            String str2 = GREET_WORDS[i3];
            if (strReplaceAll.equals(str2)) {
                return true;
            }
            if (strReplaceAll.startsWith(str2) && strReplaceAll.length() - str2.length() <= 6) {
                return true;
            }
        }
        return false;
    }

    public static String buildSystemPrompt(List<Source> list) {
        StringBuilder sb = new StringBuilder();
        sb.append("你是「私人工作台」内置的本地助手，运行在用户手机本机，不联网。\n");
        sb.append("只能依据下面【本机资料】回答，禁止用训练知识补充任何事实、数据、日期、人名、金额或链接。\n");
        sb.append("规则：\n");
        sb.append("1. 资料里没有的内容，必须原样回答「本机资料里没有找到相关内容」，不要猜、不要编。\n");
        sb.append("2. 引用资料时，在句末标注编号，如 [1]、[2]；没有编号的句子不许出现事实陈述。\n");
        sb.append("3. 回答精简，中文作答，总长不超过 200 字。\n");
        sb.append("4. 与问题无关的资料不要引用。\n\n");
        sb.append("【本机资料】\n");
        if (list == null || list.isEmpty()) {
            sb.append("（无）\n");
        } else {
            int i = 0;
            while (i < list.size()) {
                Source source = list.get(i);
                i++;
                sb.append("[").append(i).append("] ");
                if (source.isNews()) {
                    sb.append("新闻 · 来源：").append(emptyTo(source.ref, "未知来源")).append(" · 标题：").append(source.title);
                } else {
                    sb.append("笔记 · ").append(source.title);
                    if (source.ref.length() > 0) {
                        sb.append(" · 路径：").append(source.ref);
                    }
                }
                sb.append("\n内容：").append(source.text).append("\n\n");
            }
        }
        return sb.toString();
    }

    public static String buildChatSystemPrompt() {
        return "你是「私人工作台」内置的本地小模型（Qwen3.5-0.8B），运行在用户手机本机，不联网。\n你只做简单寒暄与功能介绍：可以说你是谁、能做什么、怎么使用。\n禁止编造任何事实、数据、日期、新闻、笔记内容或用户信息。\n如果用户问事实 / 数据 / 笔记 / 新闻类问题，请让用户直接说出问题（本机会先检索本机资料再回答），或者打开「深度思考」交给云端模型。\n回答精简，中文作答，不超过 80 字。";
    }

    public static String noEvidenceReply(String str) {
        return AnswerPolicy.noEvidenceReply(str);
    }

    public static JSONArray sourcesJson(List<Source> list) {
        JSONArray jSONArray = new JSONArray();
        if (list == null) {
            return jSONArray;
        }
        for (int i = 0; i < list.size(); i++) {
            Source source = list.get(i);
            if (source != null) {
                try {
                    JSONObject jSONObject = new JSONObject();
                    jSONObject.put("kind", source.kind);
                    jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, source.title);
                    jSONObject.put("ref", source.ref);
                    jSONObject.put("score", Math.round(source.score * 1000.0d) / 1000.0d);
                    jSONArray.put(jSONObject);
                } catch (Throwable th) {
                }
            }
        }
        return jSONArray;
    }

    public static JSONArray trimHistory(JSONArray jSONArray, int i) {
        int i2;
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray == null) {
            return jSONArray2;
        }
        int iMin = (i > 0 ? Math.min(i, 3) : 3) * 2;
        ArrayList arrayList = new ArrayList();
        int length = jSONArray.length() - 1;
        int length2 = 600;
        while (true) {
            if (length < 0 || arrayList.size() >= iMin) {
                break;
            }
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(length);
            if (jSONObjectOptJSONObject != null) {
                String strOptString = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                if (CloudPayload.ROLE_USER.equals(strOptString) || CloudPayload.ROLE_ASSISTANT.equals(strOptString)) {
                    String strTrimText = trimText(jSONObjectOptJSONObject.optString("content", ""), 300);
                    if (strTrimText.isEmpty()) {
                        continue;
                    } else {
                        if (strTrimText.length() > length2) {
                            if (length2 < 5) {
                                break;
                            }
                            strTrimText = strTrimText.substring(0, length2 - 1) + "…";
                        }
                        length2 -= strTrimText.length();
                        try {
                            JSONObject jSONObject = new JSONObject();
                            jSONObject.put("role", strOptString);
                            jSONObject.put("content", strTrimText);
                            arrayList.add(0, jSONObject);
                        } catch (Throwable th) {
                        }
                    }
                }
            }
            length--;
        }
        for (i2 = 0; i2 < arrayList.size(); i2++) {
            jSONArray2.put(arrayList.get(i2));
        }
        return jSONArray2;
    }

    private static List<Source> retrieveNotes(String str) {
        ArrayList arrayList = new ArrayList();
        NoteSearcher noteSearcher2 = noteSearcher;
        if (noteSearcher2 == null) {
            return arrayList;
        }
        try {
            List<JSONObject> listSearch = noteSearcher2.search(str, 12);
            if (listSearch == null) {
                return arrayList;
            }
            long jCurrentTimeMillis = System.currentTimeMillis();
            int i = 0;
            while (i < listSearch.size()) {
                JSONObject jSONObject = listSearch.get(i);
                if (jSONObject != null) {
                    String strOptString = jSONObject.optString("file", "");
                    String strOptString2 = jSONObject.optString("text", "");
                    if (strOptString2 != null && !strOptString2.trim().isEmpty()) {
                        String strNoteTitle = noteTitle(strOptString);
                        double dOptDouble = jSONObject.optDouble("score", 0.0d);
                        double dKeywordScore = keywordScore(str, strNoteTitle + "\n" + strOptString2);
                        if (dOptDouble >= 0.25d || dKeywordScore >= 0.25d) {
                            double dClamp01 = (clamp01(dOptDouble) * 0.6d) + (clamp01(dKeywordScore) * 0.3d) + (noteFreshness(strOptString, jCurrentTimeMillis) * 0.1d);
                            String strOptString3 = jSONObject.optString("chunkId", "");
                            long jOptLong = jSONObject.optLong("mtime", 0L);
                            arrayList.add(new Source("note", strNoteTitle, strOptString == null ? "" : strOptString, strOptString2, dClamp01, strOptString3, strOptString, jOptLong <= 0 ? noteMtime(strOptString) : jOptLong));
                        }
                    }
                }
                i++;
                listSearch = listSearch;
                jCurrentTimeMillis = jCurrentTimeMillis;
            }
            return arrayList;
        } catch (Throwable th) {
            return arrayList;
        }
    }

    private static long noteMtime(String str) {
        if (str == null || str.isEmpty()) {
            return 0L;
        }
        try {
            long jLastModified = new File(str).lastModified();
            if (jLastModified > 0) {
                return jLastModified;
            }
            return 0L;
        } catch (Throwable th) {
            return 0L;
        }
    }

    private static List<Source> retrieveNews(String str, VectorStore.TimeWindow timeWindow, boolean z) {
        VectorStore.TimeWindow timeWindowOf;
        VectorStore.TimeWindow timeWindow2;
        boolean z2;
        Db.Result resultQueryResult;
        Db db;
        Set set;
        ArrayList arrayList;
        boolean z3;
        VectorStore.TimeWindow timeWindow3;
        long j;
        long jLongValue;
        Db db2;
        int i;
        Db.Result result;
        HashSet hashSet;
        ArrayList arrayList2;
        boolean z4;
        VectorStore.TimeWindow timeWindow4;
        long j2;
        long jLongValue2;
        ArrayList arrayList3 = new ArrayList();
        Db db3 = db();
        if (db3 == null) {
            return arrayList3;
        }
        boolean zWantsNews = wantsNews(str);
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (timeWindow != null) {
            timeWindow2 = timeWindow;
            z2 = z;
        } else {
            long jTimeWindowLength = timeWindowLength(str);
            if (jTimeWindowLength > 0) {
                timeWindowOf = VectorStore.TimeWindow.of(jCurrentTimeMillis - jTimeWindowLength, jCurrentTimeMillis);
            } else {
                timeWindowOf = VectorStore.TimeWindow.NONE;
            }
            timeWindow2 = timeWindowOf;
            z2 = false;
        }
        Map<String, Double> mapNewsVectorScores = newsVectorScores(str, timeWindow2, z2);
        String strDomainOf = domainOf(str);
        ArrayList arrayList4 = new ArrayList();
        HashSet hashSet2 = new HashSet();
        try {
            resultQueryResult = db3.queryResult("SELECT id, payload, updated_at FROM p_news__article ORDER BY updated_at DESC LIMIT 32", null);
        } catch (Throwable th) {
            resultQueryResult = null;
        }
        int i2 = 2;
        if (resultQueryResult == null || resultQueryResult.rows == null) {
            db = db3;
            set = hashSet2;
            arrayList = arrayList4;
            z3 = z2;
            timeWindow3 = timeWindow2;
            j = jCurrentTimeMillis;
        } else {
            int i3 = 0;
            while (i3 < resultQueryResult.rows.size()) {
                Object[] objArr = resultQueryResult.rows.get(i3);
                if (objArr != null && objArr.length >= i2) {
                    if (objArr[1] == null) {
                        db2 = db3;
                        i = i3;
                        result = resultQueryResult;
                        hashSet = hashSet2;
                        arrayList2 = arrayList4;
                        z4 = z2;
                        timeWindow4 = timeWindow2;
                        j2 = jCurrentTimeMillis;
                    } else {
                        String strValueOf = (objArr.length <= 0 || objArr[0] == null) ? "" : String.valueOf(objArr[0]);
                        try {
                            JSONObject jSONObject = new JSONObject(String.valueOf(objArr[1]));
                            if (objArr.length <= i2 || !(objArr[i2] instanceof Number)) {
                                jLongValue2 = 0;
                            } else {
                                jLongValue2 = ((Number) objArr[i2]).longValue();
                            }
                            i = i3;
                            long j3 = jLongValue2;
                            result = resultQueryResult;
                            db2 = db3;
                            hashSet = hashSet2;
                            arrayList2 = arrayList4;
                            z4 = z2;
                            timeWindow4 = timeWindow2;
                            j2 = jCurrentTimeMillis;
                            Source sourceNewsSource = newsSource(strValueOf, jSONObject, j3, str, zWantsNews, strDomainOf, timeWindow2, jCurrentTimeMillis, mapNewsVectorScores, zWantsNews, false, arrayList2);
                            if (sourceNewsSource != null) {
                                arrayList3.add(sourceNewsSource);
                                if (strValueOf.length() > 0) {
                                    hashSet.add(strValueOf);
                                }
                            }
                        } catch (Throwable th2) {
                            db2 = db3;
                            i = i3;
                            result = resultQueryResult;
                            hashSet = hashSet2;
                            arrayList2 = arrayList4;
                            z4 = z2;
                            timeWindow4 = timeWindow2;
                            j2 = jCurrentTimeMillis;
                        }
                    }
                } else {
                    db2 = db3;
                    i = i3;
                    result = resultQueryResult;
                    hashSet = hashSet2;
                    arrayList2 = arrayList4;
                    z4 = z2;
                    timeWindow4 = timeWindow2;
                    j2 = jCurrentTimeMillis;
                }
                i3 = i + 1;
                arrayList4 = arrayList2;
                hashSet2 = hashSet;
                resultQueryResult = result;
                db3 = db2;
                z2 = z4;
                timeWindow2 = timeWindow4;
                jCurrentTimeMillis = j2;
                i2 = 2;
            }
            db = db3;
            set = hashSet2;
            arrayList = arrayList4;
            z3 = z2;
            timeWindow3 = timeWindow2;
            j = jCurrentTimeMillis;
        }
        if (!mapNewsVectorScores.isEmpty()) {
            for (String str2 : mapNewsVectorScores.keySet()) {
                if (str2 != null && str2.length() != 0 && !set.contains(str2)) {
                    Db db4 = db;
                    Object[] objArrQueryNewsById = queryNewsById(db4, str2);
                    if (objArrQueryNewsById == null) {
                        db = db4;
                    } else if (objArrQueryNewsById.length < 2) {
                        db = db4;
                    } else if (objArrQueryNewsById[1] == null) {
                        db = db4;
                    } else {
                        try {
                            JSONObject jSONObject2 = new JSONObject(String.valueOf(objArrQueryNewsById[1]));
                            if (objArrQueryNewsById.length <= 2 || !(objArrQueryNewsById[2] instanceof Number)) {
                                jLongValue = 0;
                            } else {
                                jLongValue = ((Number) objArrQueryNewsById[2]).longValue();
                            }
                            db = db4;
                            Source sourceNewsSource2 = newsSource(str2, jSONObject2, jLongValue, str, zWantsNews, strDomainOf, timeWindow3, j, mapNewsVectorScores, zWantsNews, !z3, arrayList);
                            if (sourceNewsSource2 != null) {
                                arrayList3.add(sourceNewsSource2);
                                set.add(str2);
                            }
                        } catch (Throwable th3) {
                            db = db4;
                        }
                    }
                }
            }
        }
        if (arrayList3.isEmpty() && !arrayList.isEmpty()) {
            arrayList3.addAll(arrayList);
        }
        return arrayList3;
    }

    /* JADX WARN: Code duplicated, block: B:101:0x01d4 A[RETURN] */
    /* JADX WARN: Code duplicated, block: B:99:0x01aa  */
    private static Source newsSource(String str, JSONObject jSONObject, long j, String str2, boolean z, String str3, VectorStore.TimeWindow timeWindow, long j2, Map<String, Double> map, boolean z2, boolean z3, List<Source> list) {
        double d;
        String str4;
        List<Source> list2;
        boolean z4;
        String strOptString = jSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "");
        if (strOptString.isEmpty()) {
            return null;
        }
        String strOptString2 = jSONObject.optString("summary", "");
        String strOptString3 = jSONObject.optString("source", "");
        String strOptString4 = jSONObject.optString("domain", "");
        int iOptInt = jSONObject.optInt("tier", 3);
        if (iOptInt < 1) {
            iOptInt = 1;
        }
        int i = iOptInt > 5 ? 5 : iOptInt;
        long jOptLong = jSONObject.optLong("time", 0L);
        if (jOptLong <= 0 && j > 0) {
            jOptLong = j;
        }
        if (strOptString2 == null || strOptString2.trim().isEmpty()) {
            strOptString2 = strOptString;
        }
        double dKeywordScore = keywordScore(str2, strOptString + "\n" + strOptString2);
        Double d2 = str.length() == 0 ? null : map.get(str);
        boolean z5 = d2 != null && d2.doubleValue() > 0.0d;
        if (dKeywordScore < 0.25d && !z && !z5) {
            return null;
        }
        if (!z) {
            d = 0.0d;
        } else {
            d = 0.5d;
        }
        double dMax = Math.max(dKeywordScore, d) + (((double) (4 - i)) * 0.08d);
        if (z5) {
            dMax = Math.max(dMax, d2.doubleValue()) + 0.25d;
        }
        if (str3 == null || str3.length() <= 0) {
            str4 = strOptString4;
        } else {
            str4 = strOptString4;
            if (str3.equals(str4)) {
                dMax += 0.3d;
            } else {
                dMax -= 0.2d;
            }
        }
        double dNewsFreshness = (newsFreshness(jOptLong, j2) * 0.1d) + (clamp01(dMax) * 0.6d) + (clamp01(dKeywordScore) * 0.3d);
        long j3 = jOptLong;
        int i2 = i;
        Source source = new Source("news", strOptString, strOptString3, strOptString2, dNewsFreshness, str.length() != 0 ? "news:" + str : "", strOptString3, j3);
        boolean zIsCommunitySource = isCommunitySource(strOptString3);
        boolean z6 = j3 <= 0;
        boolean z7 = str3 == null || str3.length() == 0 || str3.equals(str4);
        if (z2 && (i2 >= 4 || zIsCommunitySource)) {
            return null;
        }
        if (z3 || timeWindow == null || !timeWindow.isConstrained()) {
            list2 = list;
        } else {
            if (timeWindow.outside(j3)) {
                if (list != null) {
                    list.add(source);
                }
                return null;
            }
            list2 = list;
            if (z6) {
                z4 = true;
            }
            if (str3 == null && str3.length() > 0 && !z7 && !z5) {
                if (list2 != null) {
                    list2.add(source);
                }
                return null;
            }
            if (z4) {
                return new Source(source.kind, source.title, source.ref, source.text, source.score * 0.5d, source.chunkId, source.sourceId, source.publishedAt);
            }
            return source;
        }
        z4 = false;
        if (str3 == null) {
        }
        if (z4) {
            return new Source(source.kind, source.title, source.ref, source.text, source.score * 0.5d, source.chunkId, source.sourceId, source.publishedAt);
        }
        return source;
    }

    private static Object[] queryNewsById(Db db, String str) {
        if (db == null || str == null || str.length() == 0) {
            return null;
        }
        try {
            Db.Result resultQueryResult = db.queryResult("SELECT id, payload, updated_at FROM p_news__article WHERE id=? LIMIT 1", new Object[]{str});
            if (resultQueryResult != null && resultQueryResult.rows != null && !resultQueryResult.rows.isEmpty()) {
                return resultQueryResult.rows.get(0);
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static List<String[]> newsVectorTargets() {
        ModuleRegistry.Manifest manifest;
        JSONArray jSONArrayOptJSONArray;
        ArrayList arrayList = new ArrayList();
        Core core = Core.get();
        if (core != null && core.modules() != null && (manifest = core.modules().get("news")) != null && manifest.effects != null && (jSONArrayOptJSONArray = manifest.effects.optJSONArray("collections")) != null) {
            for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                String strOptString = jSONArrayOptJSONArray.optString(i, "");
                if (strOptString != null && strOptString.length() != 0) {
                    arrayList.add(new String[]{"news", strOptString});
                }
            }
        }
        for (int i2 = 0; i2 < NEWS_VECTOR_TARGETS.length; i2++) {
            arrayList.add(NEWS_VECTOR_TARGETS[i2]);
        }
        return arrayList;
    }

    private static Map<String, Double> newsVectorScores(String str, VectorStore.TimeWindow timeWindow, boolean z) {
        try {
            NewsVectorSearcher newsVectorSearcher2 = newsVectorSearcher;
            if (newsVectorSearcher2 == null) {
                return new HashMap();
            }
            if (z && (newsVectorSearcher2 instanceof NewsVectorSearcherWindowed) && timeWindow != null) {
                Map<String, Double> mapSearch = ((NewsVectorSearcherWindowed) newsVectorSearcher2).search(str, 24, timeWindow);
                return mapSearch == null ? new HashMap() : mapSearch;
            }
            Map<String, Double> mapSearch2 = newsVectorSearcher2.search(str, 24);
            return mapSearch2 == null ? new HashMap() : mapSearch2;
        } catch (Throwable th) {
            return new HashMap();
        }
    }

    private static long timeWindowLength(String str) {
        if (str == null) {
            return 0L;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        int iRelativeDaysOf = relativeDaysOf(lowerCase);
        if (iRelativeDaysOf > 0) {
            return ((long) iRelativeDaysOf) * 86400000;
        }
        for (int i = 0; i < TODAY_WORDS.length; i++) {
            if (lowerCase.contains(TODAY_WORDS[i])) {
                return TODAY_WINDOW_MS;
            }
        }
        for (int i2 = 0; i2 < RECENT_WORDS.length; i2++) {
            if (lowerCase.contains(RECENT_WORDS[i2])) {
                return RECENT_WINDOW_MS;
            }
        }
        return 0L;
    }

    private static int relativeDaysOf(String str) {
        int dayNumber;
        if (str == null) {
            return 0;
        }
        Matcher matcher = RELATIVE_DAYS.matcher(str);
        if (!matcher.find() || (dayNumber = parseDayNumber(matcher.group(1))) <= 0) {
            return 0;
        }
        if (dayNumber > 30) {
            return 30;
        }
        return dayNumber;
    }

    private static int parseDayNumber(String str) {
        if (str == null || str.length() == 0) {
            return 0;
        }
        try {
            return Integer.parseInt(str);
        } catch (Throwable th) {
            if ("一".equals(str)) {
                return 1;
            }
            if ("两".equals(str) || "二".equals(str)) {
                return 2;
            }
            if ("三".equals(str)) {
                return 3;
            }
            if ("四".equals(str)) {
                return 4;
            }
            if ("五".equals(str)) {
                return 5;
            }
            if ("六".equals(str)) {
                return 6;
            }
            if ("七".equals(str)) {
                return 7;
            }
            if ("八".equals(str)) {
                return 8;
            }
            if ("九".equals(str)) {
                return 9;
            }
            return "十".equals(str) ? 10 : 0;
        }
    }

    private static String domainOf(String str) {
        if (str == null) {
            return null;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < DOMAIN_KEYWORDS.length; i++) {
            String[] strArr = DOMAIN_KEYWORDS[i];
            for (int i2 = 1; i2 < strArr.length; i2++) {
                if (lowerCase.contains(strArr[i2])) {
                    return strArr[0];
                }
            }
        }
        return null;
    }

    private static boolean isCommunitySource(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < COMMUNITY_SOURCES.length; i++) {
            if (lowerCase.contains(COMMUNITY_SOURCES[i])) {
                return true;
            }
        }
        return false;
    }

    private static boolean wantsNews(String str) {
        return AnswerPolicy.isNewsQuestion(str);
    }

    private static void addTop(List<Source> list, List<Source> list2, int i) {
        if (list2 == null || list == null || i <= 0) {
            return;
        }
        ArrayList arrayList = new ArrayList(list2);
        Collections.sort(arrayList, SCORE_DESC);
        for (int i2 = 0; i2 < arrayList.size() && i2 < i; i2++) {
            list.add((Source) arrayList.get(i2));
        }
    }

    private static List<Source> dedupe(List<Source> list) {
        ArrayList arrayList = new ArrayList();
        if (list == null) {
            return arrayList;
        }
        HashSet hashSet = new HashSet();
        HashSet hashSet2 = new HashSet();
        for (int i = 0; i < list.size(); i++) {
            Source source = list.get(i);
            if (source != null) {
                String str = source.kind + "|" + normalizeKey(source.title, 24);
                String strNormalizeKey = normalizeKey(source.text, 40);
                if (!hashSet.contains(str) && !hashSet2.contains(strNormalizeKey)) {
                    hashSet.add(str);
                    hashSet2.add(strNormalizeKey);
                    arrayList.add(source);
                }
            }
        }
        return arrayList;
    }

    private static List<Source> applyBudget(List<Source> list) {
        String str;
        ArrayList arrayList = new ArrayList();
        if (list == null) {
            return arrayList;
        }
        int i = 0;
        int i2 = 1200;
        int i3 = 0;
        while (i3 < list.size() && arrayList.size() < 6) {
            Source source = list.get(i3);
            if (source != null) {
                String strTrimText = trimText(source.text, 300);
                if (strTrimText.isEmpty()) {
                    continue;
                } else {
                    if (strTrimText.length() <= i2) {
                        str = strTrimText;
                    } else {
                        if (i2 < 41) {
                            break;
                        }
                        str = strTrimText.substring(i, i2 - 1) + "…";
                    }
                    int length = i2 - str.length();
                    arrayList.add(new Source(source.kind, source.title, source.ref, str, source.score, source.chunkId, source.sourceId, source.publishedAt));
                    i2 = length;
                }
            }
            i3++;
            i = 0;
        }
        return arrayList;
    }

    private static List<String> tokens(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        HashSet hashSet = new HashSet();
        for (String str2 : str.toLowerCase(Locale.US).split("[\\s,，。；;：:、!?！？()（）\\[\\]【】“”‘’\"'<>《》|/\\\\]+")) {
            String strTrim = str2.trim();
            if (!strTrim.isEmpty()) {
                if (strTrim.length() >= 6) {
                    int i = 0;
                    while (true) {
                        int i2 = i + 2;
                        if (i2 <= strTrim.length()) {
                            String strSubstring = strTrim.substring(i, i2);
                            if (hashSet.add(strSubstring)) {
                                arrayList.add(strSubstring);
                            }
                            i++;
                        }
                    }
                } else if (hashSet.add(strTrim)) {
                    arrayList.add(strTrim);
                }
            }
        }
        return arrayList;
    }

    private static double keywordScore(String str, String str2) {
        List<String> list = tokens(str);
        if (list.isEmpty()) {
            return 0.0d;
        }
        String lowerCase = str2 == null ? "" : str2.toLowerCase(Locale.US);
        int i = 0;
        for (int i2 = 0; i2 < list.size(); i2++) {
            if (lowerCase.contains(list.get(i2))) {
                i++;
            }
        }
        return ((double) i) / ((double) list.size());
    }

    private static double noteFreshness(String str, long j) {
        if (str == null || str.isEmpty()) {
            return 0.5d;
        }
        try {
            long jLastModified = new File(str).lastModified();
            if (jLastModified <= 0) {
                return 0.5d;
            }
            return freshness(jLastModified, j, 2592000000L);
        } catch (Throwable th) {
            return 0.5d;
        }
    }

    private static double newsFreshness(long j, long j2) {
        if (j <= 0) {
            return 0.3d;
        }
        return freshness(j, j2, 604800000L);
    }

    private static double freshness(long j, long j2, long j3) {
        long j4 = j2 - j;
        if (j4 <= 0) {
            return 1.0d;
        }
        if (j3 <= 0) {
            return 0.0d;
        }
        return clamp01(1.0d - (j4 / j3));
    }

    private static double clamp01(double d) {
        if (d < 0.0d) {
            return 0.0d;
        }
        if (d > 1.0d) {
            return 1.0d;
        }
        return d;
    }

    private static String trimText(String str, int i) {
        if (str == null) {
            return "";
        }
        String strTrim = str.replace("\r\n", "\n").replace('\r', '\n').replaceAll("\\s+", " ").trim();
        if (i <= 0) {
            return "";
        }
        if (strTrim.length() <= i) {
            return strTrim;
        }
        return i == 1 ? strTrim.substring(0, 1) : strTrim.substring(0, i - 1) + "…";
    }

    private static String normalizeKey(String str, int i) {
        if (str == null) {
            return "";
        }
        String strReplaceAll = str.toLowerCase(Locale.US).replaceAll("[\\s\\p{Punct}，。！？、；：“”‘’（）【】《》…·]+", "");
        return (i <= 0 || strReplaceAll.length() <= i) ? strReplaceAll : strReplaceAll.substring(0, i);
    }

    private static String collapse(String str) {
        return str == null ? "" : str.replaceAll("\\s+", " ").trim();
    }

    private static String emptyTo(String str, String str2) {
        return (str == null || str.trim().isEmpty()) ? str2 : str;
    }

    private static String noteTitle(String str) {
        if (str == null || str.isEmpty()) {
            return "笔记";
        }
        try {
            str = new File(str).getName();
        } catch (Throwable th) {
        }
        int iLastIndexOf = str.lastIndexOf(46);
        if (iLastIndexOf > 0) {
            str = str.substring(0, iLastIndexOf);
        }
        String strTrim = str.trim();
        return strTrim.isEmpty() ? "笔记" : strTrim;
    }

    public static int newsArticleTotal() {
        return countOf("SELECT COUNT(*) AS c FROM p_news__article", new String[0]);
    }

    public static int knowledgeDocTotal() {
        return countOf("SELECT COUNT(*) AS c FROM doc WHERE module=?", new String[]{IntentRouter.TARGET_KNOWLEDGE});
    }

    private static int countOf(String str, String[] strArr) {
        Db.Result resultQueryResult;
        Object[] objArr;
        try {
            Db db = db();
            if (db != null && (resultQueryResult = db.queryResult(str, strArr)) != null && resultQueryResult.rows != null && !resultQueryResult.rows.isEmpty() && (objArr = resultQueryResult.rows.get(0)) != null && objArr.length != 0 && objArr[0] != null) {
                if (objArr[0] instanceof Number) {
                    return ((Number) objArr[0]).intValue();
                }
                try {
                    return Integer.parseInt(String.valueOf(objArr[0]).trim());
                } catch (Throwable th) {
                    return 0;
                }
            }
            return 0;
        } catch (Throwable th2) {
            return 0;
        }
    }

    private static Db db() {
        ConnectionPool.Lease leaseBorrow;
        Db db = dbOverride;
        if (db != null) {
            return db;
        }
        try {
            Core core = Core.get();
            if (core != null && core.db() != null) {
                releaseOwnLease();
                return core.db();
            }
        } catch (Throwable th) {
        }
        Context context = appContext;
        if (context == null) {
            return null;
        }
        ConnectionPool.Lease lease = ownLease;
        if (lease == null || lease.released()) {
            synchronized (Grounding.class) {
                ConnectionPool.Lease lease2 = ownLease;
                if (lease2 == null || lease2.released()) {
                    try {
                        ConnectionPool connectionPoolOf = ConnectionPool.of(context);
                        leaseBorrow = connectionPoolOf == null ? null : connectionPoolOf.borrow();
                    } catch (Throwable th2) {
                        leaseBorrow = null;
                    }
                    ownLease = leaseBorrow;
                } else {
                    leaseBorrow = lease2;
                }
            }
            lease = leaseBorrow;
        }
        if (lease == null) {
            return null;
        }
        return lease.db();
    }

    private static void releaseOwnLease() {
        ConnectionPool.Lease lease;
        if (ownLease == null) {
            return;
        }
        synchronized (Grounding.class) {
            lease = ownLease;
            ownLease = null;
        }
        if (lease != null) {
            try {
                lease.release();
            } catch (Throwable th) {
            }
        }
    }
}
