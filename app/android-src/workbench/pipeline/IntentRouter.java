package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class IntentRouter {
    public static final double CONFIDENCE_ACTION = 0.85d;
    public static final double CONFIDENCE_CHITCHAT = 0.8d;
    public static final double CONFIDENCE_CLOUD = 0.9d;
    public static final double CONFIDENCE_EMPTY = 0.3d;
    public static final double CONFIDENCE_NEWS = 0.9d;
    public static final double CONFIDENCE_RAG = 0.5d;
    public static final double CONFIDENCE_STATS = 0.9d;
    public static final double L2_SIMILARITY_THRESHOLD = 0.6d;
    public static final String LEVEL_EXPLICIT = "EXPLICIT";
    public static final String LEVEL_FALLBACK = "FALLBACK";
    public static final String LEVEL_JEV = "JEV";
    public static final String LEVEL_REGEX = "REGEX";
    public static final String LEVEL_RULE = "RULE";
    public static final String SCOPE_LATEST = "latest";
    public static final String SCOPE_RECENT = "recent";
    public static final String SCOPE_TODAY = "today";
    public static final String SCOPE_TOMORROW = "tomorrow";
    public static final String SERVICE_NEWS_LIST = "news.list";
    public static final String TARGET_NEWS = "news";
    public static final String TOOL_KNOWLEDGE_STATS = "knowledge.stats";
    public static final String TOOL_NEWS_DIGEST = "news.digest";
    public static final String TOOL_NEWS_STATS = "news.list.stats";
    public static final String INTENT_CHITCHAT = "CHITCHAT";
    public static final String INTENT_RAG_SEARCH = "RAG_SEARCH";
    public static final String INTENT_STATS_QUERY = "STATS_QUERY";
    public static final String INTENT_ACTION = "ACTION";
    public static final String INTENT_CLOUD = "CLOUD";
    public static final String INTENT_NEWS = "NEWS";
    public static final String[] INTENTS = {INTENT_CHITCHAT, INTENT_RAG_SEARCH, INTENT_STATS_QUERY, INTENT_ACTION, INTENT_CLOUD, INTENT_NEWS};
    public static final String[] STATS_SIGNALS = {"多少条", "几条", "有几个", "数量", "总数", "一共", "还剩", "统计"};
    public static final String[] CLOUD_SIGNALS = {"今天天气", "最新", "刚刚", "国际局势", "实时", "翻译"};
    public static final String[] ACTION_SIGNALS = {"打开", "设置", "插件", "安装", "卸载"};
    public static final String[] TEMPORAL_WORDS = {"今天", "今日", "明天", "后天", "今晚", "现在", "当前", "最新", "实时", "刚刚"};
    public static final String[] EXTERNAL_TOPIC_WORDS = {"天气", "行情", "股价", "汇率", "国际", "局势", "战事", "政策", "比特币", "价格", "多少钱", "油价", "金价", "美元兑人民币", "人民币兑美元", "几点", "几点了", "消息", "新闻", "资讯", "发生", "公交", "航班", "疫情", "股市", "黄金"};
    public static final String[] PRICE_WORDS = {"比特币", "美元兑人民币", "人民币兑美元", "汇率", "股价", "油价", "金价", "黄金", "美股", "期货", "多少钱", "什么价"};
    public static final String[] LOCAL_CONTEXT_WORDS = {"笔记", "文档", "日记", "记录", "知识库", "收藏", "摘录", "聊天记录", "本机", "本地", "配置", "设置", "插件", "代码", "文件", "日程", "待办", "会议纪要"};
    public static final String[] TRANSLATE_WORDS = {"翻译", "译成", "翻成", "translator"};
    public static final String[] NEWS_TOPIC_WORDS = {"新闻", "资讯", "头条", "报道", "快讯", "简讯", "新闻联播"};
    public static final String[] NEWS_WEAK_TOPIC_WORDS = {"消息"};
    public static final String[] NEWS_EXCLUDE_WORDS = {"新闻稿", "新闻业", "新闻学", "新闻系", "新闻部", "怎么写", "如何写", "写作"};
    public static final String[] TIME_TODAY_WORDS = {"今天", "今日", "今儿", "本日"};
    public static final String[] TIME_TOMORROW_WORDS = {"明天", "后天", "明早", "明晚"};
    public static final String[] TIME_LATEST_WORDS = {"最新", "刚刚", "刚才", "刚出", "刚发"};
    public static final String[] TIME_RECENT_WORDS = {"最近", "本周", "这周", "近期", "这几天"};
    public static final String[] CHITCHAT_GREETINGS = {"你好", "您好", "嗨", "hi", "hello", "hey", "在吗", "在不在", "早上好", "上午好", "中午好", "下午好", "晚上好", "早安", "晚安", "谢谢", "多谢", "感谢", "辛苦了", "再见", "拜拜", "好的", "ok"};
    public static final String[] CHITCHAT_META = {"你是谁", "你叫什么", "你是什么", "介绍一下你", "你能做什么", "你会什么", "能做什么", "有什么功能", "能帮我做什么", "你能帮我", "你支持什么", "有什么能力", "你是哪个模型", "你是谁呀"};
    public static final String[] CHITCHAT_USAGE_META = {"怎么用", "如何使用", "怎么使用"};
    public static final String[] SELF_REFERENCE_WORDS = {"助手", "这个应用", "本应用", "本助手", "app", "你"};
    public static final String[] CHITCHAT_EXCLUDE = {"笔记", "文档", "文件", "新闻", "资讯", "记录", "日记", "日程", "待办", "总结", "查找", "搜索", "列出", "哪些", "多少", "几号", "什么时候", "时间", "数据", "知识库", "我的", "上次", "之前", "这篇", "内容", "摘要", "链接", "天气", "股票", "汇率", "翻译", "代码", "报错", "地址", "价格"};
    public static final String[] TARGET_NEWS_WORDS = {"新闻", "news", "资讯"};
    public static final String TARGET_KNOWLEDGE = "knowledge";
    public static final String[] TARGET_KNOWLEDGE_WORDS = {"笔记", "知识库", TARGET_KNOWLEDGE, "知识"};
    public static final RegexRule[] REGEX_RULES = {new RegexRule("^(打开|进入|切换到|跳转到)", INTENT_ACTION, 0.9d, "句首是「打开/进入/切换」类动词"), new RegexRule("^去(设置|新闻|插件|笔记|主页|首页|管理|待办|日程)", INTENT_ACTION, 0.9d, "「去 + 明确宾语」（单字「去」不算）"), new RegexRule("(安装|装|卸载|删除|移除)\\s*(一个|这个|那个|新|旧|所有|全部|个|些|下)?\\s*(插件|模块|扩展)", INTENT_ACTION, 0.92d, "命中插件操作动词"), new RegexRule("(插件|模块)\\s*(列表|管理|商店)", INTENT_ACTION, 0.85d, "提到插件/模块的管理界面"), new RegexRule("(打开|进入|切换到|跳转到)\\s*(设置|新闻|插件|笔记|主页|首页|管理|待办|日程|文件|浏览器|收藏)", INTENT_ACTION, 0.9d, "动作动词 + 明确宾语"), new RegexRule("(多少|几|若干)\\s*(条|个|篇|家|次|行|页|字|份|项|种|张|本|只|封)(?![^。？！?]{0,6}(讲|写|说|聊|啥|意思|内容|总结|概括|描述|介绍))", INTENT_STATS_QUERY, 0.93d, "命中「多少/几 + 量词」的数量问法"), new RegexRule("(总共|一共|合计|总数)\\s*(?:有|是|共|计|了)?[^。？！?]{0,4}(?:多少|几|\\d+|[条个篇家次行页字份项种张本只封])", INTENT_STATS_QUERY, 0.92d, "命中「总共/一共/合计/总数」类计数问法"), new RegexRule("(还有|剩下|剩余)\\s*\\d+\\s*(条|个|篇)", INTENT_STATS_QUERY, 0.9d, "命中「还剩 N 条」类计数问法"), new RegexRule("(能|可以)?(看到|读到)\\s*(多少|几条|几个)", INTENT_STATS_QUERY, 0.9d, "命中「能看到多少」类能力边界问法"), new RegexRule("数量(?!级)|统计(?!学)(?=一下|下|结果|情况|信息|数据)", INTENT_STATS_QUERY, 0.92d, "命中「数量 / 统计」类计数问法")};
    public static final RegexRule[] REGEX_RAG_RULES = {new RegexRule("(总结|概括|梳理|提炼|归纳|复述)[^。？！?]{0,12}(笔记|文章|新闻|资料|文档|知识库|对话)", INTENT_RAG_SEARCH, 0.9d, "命中「总结/概括 + 资料对象」"), new RegexRule("(我的|本地|知识库)[^。？！?]{0,8}(笔记|资料|文档)[^。？！?]{0,8}(讲了什么|说什么|摘要|要点|核心)", INTENT_RAG_SEARCH, 0.9d, "命中「我的笔记讲了什么」类检索问法")};

    public interface Classifier {
        String[] labels();

        double similarity(String str, String str2);
    }

    public static final class RegexRule {
        public final double confidence;
        public final String intent;
        public String matched;
        public final Pattern pattern;
        public final String reason;

        RegexRule(String str, String str2, double d, String str3) {
            this.pattern = Pattern.compile(str);
            this.intent = str2;
            this.confidence = d;
            this.reason = str3;
        }
    }

    private static Routing routeByRegex(String str) {
        if (str == null) {
            return null;
        }
        for (int i = 0; i < REGEX_RULES.length; i++) {
            RegexRule regexRule = REGEX_RULES[i];
            Matcher matcher = regexRule.pattern.matcher(str);
            if (matcher.find()) {
                regexRule.matched = matcher.group();
                String strGuessActionTarget = INTENT_ACTION.equals(regexRule.intent) ? guessActionTarget(str) : guessTarget(regexRule.intent, str);
                return new Routing(regexRule.intent, strGuessActionTarget, INTENT_ACTION.equals(regexRule.intent) ? guessActionTool(str) : guessTool(regexRule.intent, str, strGuessActionTarget), INTENT_CLOUD.equals(regexRule.intent), regexRule.confidence, regexRule.reason + "（正则：" + trimMatched(regexRule.matched) + "）", LEVEL_REGEX, "");
            }
        }
        if (newsMatch(str)) {
            return new Routing(INTENT_NEWS, "news", TOOL_NEWS_DIGEST, SERVICE_NEWS_LIST, false, 0.9d, "命中新闻话题词，走新闻确定性列表（命中不了再落回向量）", LEVEL_REGEX, "", true, true, timeScopeOf(str));
        }
        if (cloudMatch(str)) {
            return new Routing(INTENT_CLOUD, null, null, true, 0.9d, "命中时效 / 外部话题信号，本机没有这类实时信息", LEVEL_REGEX, "");
        }
        for (int i2 = 0; i2 < REGEX_RAG_RULES.length; i2++) {
            RegexRule regexRule2 = REGEX_RAG_RULES[i2];
            Matcher matcher2 = regexRule2.pattern.matcher(str);
            if (matcher2.find()) {
                regexRule2.matched = matcher2.group();
                String strGuessTarget = guessTarget(regexRule2.intent, str);
                return new Routing(regexRule2.intent, strGuessTarget, guessTool(regexRule2.intent, str, strGuessTarget), false, regexRule2.confidence, regexRule2.reason + "（正则：" + trimMatched(regexRule2.matched) + "）", LEVEL_REGEX, "");
            }
        }
        return null;
    }

    private static String trimMatched(String str) {
        if (str == null) {
            return "";
        }
        String strTrim = str.trim();
        return strTrim.length() <= 12 ? strTrim : strTrim.substring(0, 12) + "…";
    }

    public interface DecidingClassifier extends Classifier {
        DecisionInfo decideResult(String str);

        public static final class DecisionInfo {
            public final boolean confident;
            public final String intent;
            public final double margin;
            public final double score;

            public DecisionInfo(String str, double d, double d2, boolean z) {
                this.intent = str;
                this.score = d;
                this.margin = d2;
                this.confident = z;
            }
        }
    }

    private IntentRouter() {
    }

    public static Routing route(String str, boolean z) {
        return route(str, z, null, false);
    }

    public static Routing route(String str, boolean z, Classifier classifier) {
        return route(str, z, classifier, false);
    }

    /* JADX WARN: Code duplicated, block: B:49:0x01a3  */
    /* JADX WARN: Type inference failed for: r0v1, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v9, types: [java.lang.Throwable] */
    public static Routing route(String str, boolean z, Classifier classifier, boolean z2) {
        double d;
        String str2;
        String strNormalize = normalize(str);
        StringBuilder sb = new StringBuilder();
        String strTimeScopeOf = timeScopeOf(strNormalize);
        if (z) {
            return new Routing(INTENT_CLOUD, null, null, true, 0.99d, "用户显式请求云端（深度思考）", LEVEL_EXPLICIT, "EXPLICIT:cloud");
        }
        Routing routingRouteByRegex = routeByRegex(strNormalize);
        if (routingRouteByRegex != null) {
            return routingRouteByRegex.withScope(strTimeScopeOf).withLevel(LEVEL_REGEX, "REGEX:" + routingRouteByRegex.intent + " | RULE:skipped | JEV:skipped");
        }
        sb.append("REGEX:miss");
        Routing routingRouteByRules = routeByRules(strNormalize, z2);
        boolean z3 = !INTENT_RAG_SEARCH.equals(routingRouteByRules.intent);
        sb.append(" | RULE:").append(routingRouteByRules.intent);
        if (!z3) {
            if (classifier == null) {
                return routingRouteByRules.withScope(strTimeScopeOf).withLevel(LEVEL_FALLBACK, sb.toString() + " | JEV:absent");
            }
            String str3 = null;
            DecidingClassifier.DecisionInfo decisionInfoDecideResult = null;
            String str4 = null;
            if (classifier instanceof DecidingClassifier) {
                try {
                    decisionInfoDecideResult = ((DecidingClassifier) classifier).decideResult(strNormalize);
                } catch (Throwable th) {
                }
                if (decisionInfoDecideResult == null || !decisionInfoDecideResult.confident || decisionInfoDecideResult.intent == null) {
                    sb.append(" | JEV:not-confident");
                    return routingRouteByRules.withScope(strTimeScopeOf).withLevel(LEVEL_FALLBACK, sb.toString());
                }
                String strGuessTarget = guessTarget(decisionInfoDecideResult.intent, strNormalize);
                String strGuessTool = guessTool(decisionInfoDecideResult.intent, strNormalize, strGuessTarget);
                sb.append(" | JEV:").append(decisionInfoDecideResult.intent).append("(").append(decisionInfoDecideResult.score).append(")");
                return new Routing(decisionInfoDecideResult.intent, strGuessTarget, strGuessTool, serviceOf(decisionInfoDecideResult.intent), INTENT_CLOUD.equals(decisionInfoDecideResult.intent), decisionInfoDecideResult.score, "JEV 判别为 " + decisionInfoDecideResult.intent + "（相似度 " + decisionInfoDecideResult.score + "，领先 " + decisionInfoDecideResult.margin + "）", LEVEL_JEV, sb.toString(), defaultPreferDeterministic(decisionInfoDecideResult.intent), defaultFallbackToVector(decisionInfoDecideResult.intent), strTimeScopeOf);
            }
            try {
                String[] strArrLabels = classifier.labels();
                double d2 = -1.0d;
                if (strArrLabels == null) {
                    d = -1.0d;
                } else {
                    int i = 0;
                    while (true) {
                        str2 = str4;
                        if (i >= strArrLabels.length) {
                            break;
                        }
                        str4 = strArrLabels[i];
                        if (str4 == null || str4.length() == 0) {
                            str4 = str2;
                        } else {
                            double dSimilarity = classifier.similarity(strNormalize, str4);
                            if (dSimilarity <= d2) {
                                str4 = str2;
                            } else {
                                d2 = dSimilarity;
                            }
                        }
                        i++;
                    }
                    str3 = str2;
                    d = d2;
                }
                if (str3 == null || d < 0.6d) {
                    return routingRouteByRules.withScope(strTimeScopeOf).withLevel(LEVEL_FALLBACK, sb.toString() + " | JEV:low(" + d + ")");
                }
                String strGuessTarget2 = guessTarget(str3, strNormalize);
                String strGuessTool2 = guessTool(str3, strNormalize, strGuessTarget2);
                sb.append(" | JEV:").append(str3).append("(").append(d).append(")");
                return new Routing(str3, strGuessTarget2, strGuessTool2, serviceOf(str3), INTENT_CLOUD.equals(str3), d, "JEV 判别为 " + str3 + "（相似度 " + d + "）", LEVEL_JEV, sb.toString(), defaultPreferDeterministic(str3), defaultFallbackToVector(str3), strTimeScopeOf);
            } catch (Throwable th2) {
                return routingRouteByRules.withScope(strTimeScopeOf).withLevel(LEVEL_FALLBACK, sb.toString() + " | JEV:error");
            }
        }
        return routingRouteByRules.withScope(strTimeScopeOf).withLevel(LEVEL_RULE, sb.toString() + " | JEV:skipped");
    }

    private static String serviceOf(String str) {
        if (INTENT_NEWS.equals(str)) {
            return SERVICE_NEWS_LIST;
        }
        return null;
    }

    private static boolean defaultPreferDeterministic(String str) {
        return INTENT_NEWS.equals(str);
    }

    private static boolean defaultFallbackToVector(String str) {
        return INTENT_NEWS.equals(str);
    }

    private static Routing routeByRules(String str, boolean z) {
        if (str.isEmpty()) {
            return new Routing(INTENT_RAG_SEARCH, null, null, false, 0.3d, "问题为空，按兜底处理");
        }
        if (actionMatch(str)) {
            return new Routing(INTENT_ACTION, guessActionTarget(str), guessActionTool(str), false, 0.85d, "命中动作信号（祈使动作 + 明确宾语）");
        }
        if (statsMatch(str)) {
            String strGuessTarget = guessTarget(INTENT_STATS_QUERY, str);
            return new Routing(INTENT_STATS_QUERY, strGuessTarget, guessTool(INTENT_STATS_QUERY, str, strGuessTarget), false, 0.9d, "命中统计信号，走确定性服务而非向量召回");
        }
        if (newsMatch(str)) {
            return new Routing(INTENT_NEWS, "news", TOOL_NEWS_DIGEST, SERVICE_NEWS_LIST, false, 0.9d, "命中新闻话题词，走新闻确定性列表（命中不了再落回向量）", LEVEL_RULE, "", true, true, timeScopeOf(str));
        }
        if (cloudMatch(str)) {
            return new Routing(INTENT_CLOUD, null, null, true, 0.9d, "命中外部时效信号，本机无此信息");
        }
        if (z || isChitchat(str)) {
            return new Routing(INTENT_CHITCHAT, null, null, false, 0.8d, "命中寒暄 / 元问题规则");
        }
        return new Routing(INTENT_RAG_SEARCH, null, null, false, 0.5d, "未命中其它规则，默认查本机资料");
    }

    private static boolean actionMatch(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        for (int i = 0; i < REGEX_RULES.length; i++) {
            if (INTENT_ACTION.equals(REGEX_RULES[i].intent) && REGEX_RULES[i].pattern.matcher(str).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean statsMatch(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        for (int i = 0; i < REGEX_RULES.length; i++) {
            if (INTENT_STATS_QUERY.equals(REGEX_RULES[i].intent) && REGEX_RULES[i].pattern.matcher(str).find()) {
                return true;
            }
        }
        return false;
    }

    private static boolean cloudMatch(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        if (containsAny(lowerCase, TRANSLATE_WORDS)) {
            return true;
        }
        for (int i = 0; i < REGEX_RAG_RULES.length; i++) {
            if (REGEX_RAG_RULES[i].pattern.matcher(str).find()) {
                return false;
            }
        }
        if (containsAny(lowerCase, LOCAL_CONTEXT_WORDS)) {
            return false;
        }
        return (containsAny(lowerCase, TEMPORAL_WORDS) && containsAny(lowerCase, EXTERNAL_TOPIC_WORDS)) || containsAny(lowerCase, PRICE_WORDS);
    }

    private static boolean newsMatch(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        if (containsAny(lowerCase, LOCAL_CONTEXT_WORDS) || containsAny(lowerCase, NEWS_EXCLUDE_WORDS)) {
            return false;
        }
        for (int i = 0; i < REGEX_RAG_RULES.length; i++) {
            if (REGEX_RAG_RULES[i].pattern.matcher(str).find()) {
                return false;
            }
        }
        if (containsAny(lowerCase, NEWS_TOPIC_WORDS)) {
            return true;
        }
        return containsAny(lowerCase, NEWS_WEAK_TOPIC_WORDS) && containsAny(lowerCase, TEMPORAL_WORDS);
    }

    public static String timeScopeOf(String str) {
        if (str == null || str.length() == 0) {
            return "";
        }
        String lowerCase = str.toLowerCase(Locale.US);
        if (containsAny(lowerCase, TIME_TODAY_WORDS)) {
            return SCOPE_TODAY;
        }
        if (containsAny(lowerCase, TIME_TOMORROW_WORDS)) {
            return SCOPE_TOMORROW;
        }
        if (containsAny(lowerCase, TIME_LATEST_WORDS)) {
            return SCOPE_LATEST;
        }
        return containsAny(lowerCase, TIME_RECENT_WORDS) ? SCOPE_RECENT : "";
    }

    public static boolean isChitchat(String str) {
        String strNormalize = normalize(str);
        if (strNormalize.isEmpty()) {
            return false;
        }
        String strReplaceAll = strNormalize.toLowerCase(Locale.US).replaceAll("^[\\s，。！？!?、,.…~～:：;；]+", "").replaceAll("[\\s，。！？!?、,.…~～:：;；]+$", "");
        if (strReplaceAll.isEmpty() || strReplaceAll.length() > 40) {
            return false;
        }
        for (int i = 0; i < CHITCHAT_EXCLUDE.length; i++) {
            if (strReplaceAll.contains(CHITCHAT_EXCLUDE[i])) {
                return false;
            }
        }
        for (int i2 = 0; i2 < CHITCHAT_META.length; i2++) {
            if (strReplaceAll.contains(CHITCHAT_META[i2])) {
                return true;
            }
        }
        if (!containsAny(strReplaceAll, LOCAL_CONTEXT_WORDS) && containsAny(strReplaceAll, SELF_REFERENCE_WORDS)) {
            for (int i3 = 0; i3 < CHITCHAT_USAGE_META.length; i3++) {
                if (strReplaceAll.contains(CHITCHAT_USAGE_META[i3])) {
                    return true;
                }
            }
        }
        for (int i4 = 0; i4 < CHITCHAT_GREETINGS.length; i4++) {
            String str2 = CHITCHAT_GREETINGS[i4];
            if (strReplaceAll.equals(str2)) {
                return true;
            }
            if (strReplaceAll.startsWith(str2) && strReplaceAll.length() - str2.length() <= 6) {
                return true;
            }
        }
        return false;
    }

    private static String guessTarget(String str, String str2) {
        if (INTENT_NEWS.equals(str)) {
            return "news";
        }
        if (!INTENT_STATS_QUERY.equals(str)) {
            return null;
        }
        if (containsAny(str2, TARGET_NEWS_WORDS)) {
            return "news";
        }
        if (containsAny(str2, TARGET_KNOWLEDGE_WORDS)) {
            return TARGET_KNOWLEDGE;
        }
        return null;
    }

    private static String guessTool(String str, String str2, String str3) {
        if (INTENT_NEWS.equals(str)) {
            return TOOL_NEWS_DIGEST;
        }
        if (INTENT_STATS_QUERY.equals(str)) {
            if ("news".equals(str3)) {
                return TOOL_NEWS_STATS;
            }
            if (TARGET_KNOWLEDGE.equals(str3)) {
                return "knowledge.stats";
            }
            return null;
        }
        if (INTENT_ACTION.equals(str)) {
            return guessActionTool(str2);
        }
        return null;
    }

    private static String guessActionTarget(String str) {
        if (containsAny(str, new String[]{"插件"})) {
            return "plugins";
        }
        if (containsAny(str, new String[]{"设置"})) {
            return "settings";
        }
        return null;
    }

    private static String guessActionTool(String str) {
        if (str.contains("安装")) {
            return "shell.plugin.install";
        }
        if (str.contains("卸载")) {
            return "shell.plugin.uninstall";
        }
        if (str.contains("插件")) {
            return "shell.plugins.list";
        }
        if (str.contains("设置")) {
            return "shell.settings.open";
        }
        if (str.contains("打开")) {
            return "shell.open";
        }
        return null;
    }

    private static String normalize(String str) {
        return str == null ? "" : str.replace("\r\n", "\n").replace('\r', '\n').replaceAll("\\s+", " ").trim();
    }

    private static String hit(String str, String[] strArr) {
        if (str == null) {
            return null;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (String str2 : strArr) {
            if (str2 != null && str2.length() != 0 && lowerCase.contains(str2.toLowerCase(Locale.US))) {
                return str2;
            }
        }
        return null;
    }

    private static boolean containsAny(String str, String[] strArr) {
        return hit(str, strArr) != null;
    }

    public static final class Routing {
        public final double confidence;
        public final boolean fallbackToVector;
        public final String intent;
        public final String level;
        public final boolean preferDeterministic;
        public final String reason;
        public final boolean requiresCloud;
        public final String service;
        public final String target;
        public final String timeScope;
        public final String tool;
        public final String trace;

        public Routing(String str, String str2, String str3, boolean z, double d, String str4) {
            this(str, str2, str3, z, d, str4, IntentRouter.LEVEL_RULE, "");
        }

        public Routing(String str, String str2, String str3, boolean z, double d, String str4, String str5, String str6) {
            this(str, str2, str3, null, z, d, str4, str5, str6, defaultPreferDeterministic(str), defaultFallbackToVector(str), "");
        }

        public Routing(String str, String str2, String str3, String str4, boolean z, double d, String str5, String str6, String str7, boolean z2, boolean z3, String str8) {
            this.intent = str == null ? IntentRouter.INTENT_RAG_SEARCH : str;
            this.target = str2;
            this.tool = str3;
            this.service = str4;
            this.requiresCloud = z;
            this.confidence = d;
            this.reason = str5 == null ? "" : str5;
            this.level = str6 == null ? IntentRouter.LEVEL_RULE : str6;
            this.trace = str7 == null ? "" : str7;
            this.preferDeterministic = z2;
            this.fallbackToVector = z3;
            this.timeScope = str8 == null ? "" : str8;
        }

        private static boolean defaultPreferDeterministic(String str) {
            return IntentRouter.INTENT_STATS_QUERY.equals(str) || IntentRouter.INTENT_ACTION.equals(str);
        }

        private static boolean defaultFallbackToVector(String str) {
            return IntentRouter.INTENT_STATS_QUERY.equals(str);
        }

        public Routing withLevel(String str, String str2) {
            return new Routing(this.intent, this.target, this.tool, this.service, this.requiresCloud, this.confidence, this.reason, str, str2, this.preferDeterministic, this.fallbackToVector, this.timeScope);
        }

        public Routing withScope(String str) {
            if (str == null || str.length() == 0) {
                return this;
            }
            return new Routing(this.intent, this.target, this.tool, this.service, this.requiresCloud, this.confidence, this.reason, this.level, this.trace, this.preferDeterministic, this.fallbackToVector, str);
        }

        public boolean needsRetrieval() {
            return IntentRouter.INTENT_RAG_SEARCH.equals(this.intent);
        }

        public boolean needsStateService() {
            return IntentRouter.INTENT_STATS_QUERY.equals(this.intent);
        }

        public boolean needsNewsService() {
            return IntentRouter.INTENT_NEWS.equals(this.intent);
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("intent", this.intent);
                if (this.target != null) {
                    jSONObject.put("target", this.target);
                }
                if (this.tool != null) {
                    jSONObject.put("tool", this.tool);
                }
                if (this.service != null) {
                    jSONObject.put("service", this.service);
                }
                jSONObject.put("requires_cloud", this.requiresCloud);
                jSONObject.put("prefer_deterministic", Boolean.valueOf(this.preferDeterministic));
                jSONObject.put("fallback_to_vector", Boolean.valueOf(this.fallbackToVector));
                if (this.timeScope != null && this.timeScope.length() > 0) {
                    jSONObject.put("time_scope", this.timeScope);
                }
                jSONObject.put("confidence", this.confidence);
                jSONObject.put("reason", this.reason);
                jSONObject.put("level", this.level);
                if (this.trace != null && this.trace.length() > 0) {
                    jSONObject.put("trace", this.trace);
                }
            } catch (Throwable th) {
            }
            return jSONObject;
        }

        public String toString() {
            return this.intent + (this.target == null ? "" : "/" + this.target) + (this.tool != null ? "/" + this.tool : "") + " @" + this.confidence;
        }
    }

    public static List<String> knownIntents() {
        ArrayList arrayList = new ArrayList();
        for (int i = 0; i < INTENTS.length; i++) {
            arrayList.add(INTENTS[i]);
        }
        return arrayList;
    }
}
