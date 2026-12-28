package com.local.workbench.pipeline;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PromptBuilder {
    public static final String EVIDENCE_MARKER = "【本机资料】";
    public static final int HISTORY_COMPRESS_MIN_CHARS = 800;
    public static final int HISTORY_COMPRESS_MIN_TURNS = 6;
    public static final int HISTORY_KEEP_RECENT_TURNS = 2;
    public static final int HISTORY_SUMMARY_ITEM_MAX_CHARS = 20;
    public static final int HISTORY_SUMMARY_MAX_CHARS = 200;
    public static final int HISTORY_SUMMARY_MAX_ITEMS = 6;
    public static final String HISTORY_SUMMARY_PREFIX = "（此前你问过：";
    public static final String MUST_ANSWER_RULE = "5. 【本机资料】里已经有内容时必须据此作答：哪怕资料标着「时间未知」，它也是本机最近抓到的内容，要按它来总结；绝不可以回答「本机资料里没有找到相关内容」，也不要空着不回答。问「今天 / 最近」而资料日期不是今天时，要写清「最近的是 X 日的内容」并据此作答，不要因为不是今天就说没找到。";
    public static final String NARROW_SKELETON_RULE = "7. 输出骨架（必须照做）：先用 1 句总起（不超过 30 字），然后**逐条**概括【本机资料】里的每一条，每条 1 句、句末标 [n] 编号，概括完就结束，不要再补充别的内容，也不要写「没有找到」「未提及」这类话。";
    public static final String NO_EVIDENCE_RULE = "只有当【本机资料】整段是「（无）」时，才原样回答「本机资料里没有找到相关内容」；只要下面有编号条目（[1] [2] …），就必须据这些条目作答，哪怕条目是旧内容、不是今天发生的，也要说清它的日期再作答，不要输出那句拒答，也不要猜、不要编。";
    public static final String NO_EVIDENCE_TEXT = "本机资料里没有找到相关内容";
    public static final String OUTPUT_SHAPE_RULE = "6. 输出形状：先用 1–2 句给结论，再给依据（每句句末标 [n] 编号），不要整段复述原文，也不要输出空回答。";

    private PromptBuilder() {
    }

    public static String strictSystemPrompt(EvidencePack evidencePack) {
        String strBuildSystemPrompt = buildSystemPrompt(evidencePack);
        int iIndexOf = strBuildSystemPrompt.indexOf(EVIDENCE_MARKER);
        return iIndexOf < 0 ? strBuildSystemPrompt + "\n8. 【重要】上一版的回答与【本机资料】矛盾（说了「没有找到」），这次必须**逐条**用 [n] 概括每一条资料；绝对不要输出「本机资料里没有找到相关内容」这类句子。\n" : strBuildSystemPrompt.substring(0, iIndexOf) + "\n8. 【重要】上一版的回答与【本机资料】矛盾（说了「没有找到」），这次必须**逐条**用 [n] 概括每一条资料；绝对不要输出「本机资料里没有找到相关内容」这类句子。\n" + strBuildSystemPrompt.substring(iIndexOf);
    }

    public static String buildSystemPrompt(EvidencePack evidencePack) {
        StringBuilder sb = new StringBuilder();
        sb.append("你是「私人工作台」内置的本地助手，运行在用户手机本机，不联网。\n");
        sb.append("只能依据下面【本机资料】回答，禁止用训练知识补充任何事实、数据、日期、人名、金额或链接。\n");
        sb.append("规则：\n");
        sb.append("1. ").append(NO_EVIDENCE_RULE).append("\n");
        sb.append("2. 引用资料时，在句末标注编号，如 [1]、[2]；没有编号的句子不许出现事实陈述。\n");
        sb.append("3. 回答精简，中文作答，总长不超过 200 字。\n");
        sb.append("4. 与问题无关的资料不要引用。\n");
        sb.append(MUST_ANSWER_RULE).append("\n");
        sb.append(OUTPUT_SHAPE_RULE).append("\n");
        if (evidencePack != null && AnswerPolicy.isSummaryQuestion(evidencePack.question)) {
            sb.append("7. 用户要的是总结/概括：把资料里的要点压缩成几句中文短句，每句带 [n] 引用，不要逐条罗列原始标题，也不要写「没有找到」。\n");
        }
        if (evidencePack != null && evidencePack.hasEvidence()) {
            sb.append(NARROW_SKELETON_RULE).append("\n");
        }
        sb.append("\n");
        sb.append(EVIDENCE_MARKER).append("\n");
        sb.append(evidenceSection(evidencePack));
        return sb.toString();
    }

    private static String evidenceSection(EvidencePack evidencePack) {
        StringBuilder sb = new StringBuilder();
        if (evidencePack == null || evidencePack.sources == null || evidencePack.sources.isEmpty()) {
            sb.append("（无）\n");
            return sb.toString();
        }
        for (int i = 0; i < evidencePack.sources.size(); i++) {
            Evidence evidence = evidencePack.sources.get(i);
            if (evidence != null) {
                sb.append("[").append(i + 1).append("] ");
                if (evidence.isNews()) {
                    sb.append("新闻 · 《").append(emptyTo(evidence.title, "标题未知")).append("》").append(" · 来源：").append(emptyTo(evidence.ref, "来源未知")).append(" · 时间：").append(timeLabel(evidence)).append(" · id:").append(shortId(evidence.id));
                } else {
                    sb.append("笔记 · 《").append(emptyTo(evidence.title, "标题未知")).append("》").append(" · 来源：").append(emptyTo(evidence.ref, "来源未知")).append(" · 时间：").append(timeLabel(evidence)).append(" · id:").append(shortId(evidence.id));
                }
                String strTrim = evidence.text == null ? "" : evidence.text.trim();
                if (strTrim.length() == 0) {
                    strTrim = evidence.title != null ? evidence.title.trim() : "";
                }
                StringBuilder sbAppend = sb.append("\n内容：");
                if (strTrim.length() == 0) {
                    strTrim = "（无标题也无正文）";
                }
                sbAppend.append(strTrim).append("\n\n");
            }
        }
        return sb.toString();
    }

    public static String timeLabelOf(Evidence evidence) {
        return timeLabel(evidence);
    }

    private static String timeLabel(Evidence evidence) {
        if (evidence == null || !evidence.hasTime()) {
            return "时间未知";
        }
        try {
            return new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).format(new Date(evidence.time));
        } catch (Throwable th) {
            return "时间未知";
        }
    }

    private static String shortId(String str) {
        if (str == null || str.length() == 0) {
            return "unknown";
        }
        return str.length() <= 8 ? str : str.substring(0, 8);
    }

    public static String buildChatSystemPrompt() {
        return "你是「私人工作台」内置的本地小模型（Qwen3.5-0.8B），运行在用户手机本机，不联网。\n你只做简单寒暄与功能介绍：可以说你是谁、能做什么、怎么使用。\n禁止编造任何事实、数据、日期、新闻、笔记内容或用户信息。\n如果用户问事实 / 数据 / 笔记 / 新闻类问题，请让用户直接说出问题（本机会先检索本机资料再回答），或者打开「深度思考」交给云端模型。\n回答精简，中文作答，不超过 80 字。";
    }

    public static JSONArray trimHistory(JSONArray jSONArray) {
        return trimHistory(jSONArray, 3);
    }

    public static JSONArray dropRefusalTurns(JSONArray jSONArray) {
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray == null) {
            return jSONArray2;
        }
        for (int i = 0; i < jSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                String strOptString = jSONObjectOptJSONObject.optString("role", "");
                String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                if (!CloudPayload.ROLE_ASSISTANT.equals(strOptString) && !"DeepSeek".equals(strOptString)) {
                    jSONArray2.put(jSONObjectOptJSONObject);
                } else if (!isRefusalText(strOptString2)) {
                    jSONArray2.put(jSONObjectOptJSONObject);
                }
            }
        }
        return jSONArray2;
    }

    public static boolean isRefusalText(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        if (strTrim.contains(NO_EVIDENCE_TEXT)) {
            return true;
        }
        return strTrim.length() <= 120 && (strTrim.contains("未提及") || strTrim.contains("未涉及") || strTrim.contains("没有找到相关") || strTrim.contains("无法依据"));
    }

    public static JSONArray trimHistory(JSONArray jSONArray, int i) {
        String strOptString;
        int i2;
        JSONObject jSONObjectOptJSONObject;
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray == null) {
            return jSONArray2;
        }
        int iMin = 3;
        if (i > 0) {
            iMin = Math.min(i, 3);
        }
        int i3 = iMin * 2;
        JSONArray jSONArrayCompressHistory = compressHistory(dropRefusalTurns(jSONArray));
        if (jSONArrayCompressHistory.length() > 0 && (jSONObjectOptJSONObject = jSONArrayCompressHistory.optJSONObject(0)) != null && (strOptString = jSONObjectOptJSONObject.optString("content", "")) != null && strOptString.startsWith(HISTORY_SUMMARY_PREFIX)) {
            i2 = 1;
        } else {
            strOptString = "";
            i2 = 0;
        }
        int length = 600 - strOptString.length();
        if (length < 0) {
            length = 0;
        }
        ArrayList arrayList = new ArrayList();
        for (int length2 = jSONArrayCompressHistory.length() - 1; length2 >= i2 && arrayList.size() < i3; length2--) {
            JSONObject jSONObjectOptJSONObject2 = jSONArrayCompressHistory.optJSONObject(length2);
            if (jSONObjectOptJSONObject2 != null) {
                String strOptString2 = jSONObjectOptJSONObject2.optString("role", CloudPayload.ROLE_USER);
                if (CloudPayload.ROLE_USER.equals(strOptString2) || CloudPayload.ROLE_ASSISTANT.equals(strOptString2)) {
                    String strTrimText = trimText(jSONObjectOptJSONObject2.optString("content", ""), 300);
                    if (strTrimText.isEmpty()) {
                        continue;
                    } else {
                        if (strTrimText.length() > length) {
                            if (length < 5) {
                                break;
                            }
                            strTrimText = strTrimText.substring(0, length - 1) + "…";
                        }
                        length -= strTrimText.length();
                        try {
                            JSONObject jSONObject = new JSONObject();
                            jSONObject.put("role", strOptString2);
                            jSONObject.put("content", strTrimText);
                            arrayList.add(0, jSONObject);
                        } catch (Throwable th) {
                        }
                    }
                }
            }
        }
        if (strOptString.length() > 0) {
            try {
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("role", CloudPayload.ROLE_USER);
                jSONObject2.put("content", strOptString);
                jSONArray2.put(jSONObject2);
            } catch (Throwable th2) {
            }
        }
        for (int i4 = 0; i4 < arrayList.size(); i4++) {
            jSONArray2.put(arrayList.get(i4));
        }
        return jSONArray2;
    }

    public static JSONArray compressHistory(JSONArray jSONArray) {
        String strOptString;
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray == null) {
            return jSONArray2;
        }
        ArrayList arrayList = new ArrayList();
        int i = 0;
        int length = 0;
        for (int i2 = 0; i2 < jSONArray.length(); i2++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i2);
            if (jSONObjectOptJSONObject != null) {
                String strOptString2 = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                if ((CloudPayload.ROLE_USER.equals(strOptString2) || CloudPayload.ROLE_ASSISTANT.equals(strOptString2)) && (strOptString = jSONObjectOptJSONObject.optString("content", "")) != null) {
                    length += strOptString.length();
                    if (CloudPayload.ROLE_USER.equals(strOptString2)) {
                        i++;
                        arrayList.add(Integer.valueOf(i2));
                    }
                }
            }
        }
        if (!(i > 6 || length > 800) || i <= 2) {
            for (int i3 = 0; i3 < jSONArray.length(); i3++) {
                JSONObject jSONObjectOptJSONObject2 = jSONArray.optJSONObject(i3);
                if (jSONObjectOptJSONObject2 != null) {
                    jSONArray2.put(jSONObjectOptJSONObject2);
                }
            }
            return jSONArray2;
        }
        int iIntValue = ((Integer) arrayList.get(arrayList.size() - 2)).intValue();
        String strBuildSummary = buildSummary(jSONArray, iIntValue);
        if (strBuildSummary.length() > 0) {
            try {
                JSONObject jSONObject = new JSONObject();
                jSONObject.put("role", CloudPayload.ROLE_USER);
                jSONObject.put("content", strBuildSummary);
                jSONArray2.put(jSONObject);
            } catch (Throwable th) {
            }
        }
        while (iIntValue < jSONArray.length()) {
            JSONObject jSONObjectOptJSONObject3 = jSONArray.optJSONObject(iIntValue);
            if (jSONObjectOptJSONObject3 != null) {
                jSONArray2.put(jSONObjectOptJSONObject3);
            }
            iIntValue++;
        }
        return jSONArray2;
    }

    private static String buildSummary(JSONArray jSONArray, int i) {
        StringBuilder sb = new StringBuilder(HISTORY_SUMMARY_PREFIX);
        int i2 = 0;
        for (int i3 = 0; i3 < jSONArray.length() && i3 < i; i3++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i3);
            if (jSONObjectOptJSONObject != null && CloudPayload.ROLE_USER.equals(jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER))) {
                String strTrimText = trimText(jSONObjectOptJSONObject.optString("content", ""), 20);
                if (!strTrimText.isEmpty()) {
                    if (i2 > 0) {
                        sb.append("、");
                    }
                    sb.append(strTrimText);
                    i2++;
                    if (i2 >= 6) {
                        break;
                    }
                } else {
                    continue;
                }
            }
        }
        if (i2 == 0) {
            return "";
        }
        sb.append("）");
        String string = sb.toString();
        if (string.length() > 200) {
            return string.substring(0, 199) + "…";
        }
        return string;
    }

    public static int promptTokens(String str, JSONArray jSONArray, String str2) {
        int iEstimateTokens = TokenBudget.estimateTokens(str) + 0;
        if (jSONArray != null) {
            for (int i = 0; i < jSONArray.length(); i++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    String strOptString = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                    String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                    if (strOptString2 != null && strOptString2.length() != 0) {
                        iEstimateTokens += TokenBudget.estimateTokens(strOptString + "\n" + strOptString2);
                    }
                }
            }
        }
        return iEstimateTokens + TokenBudget.estimateTokens(str2);
    }

    public static String fitSystemPrompt(String str, int i) {
        if (str == null || str.length() == 0 || i <= 0) {
            return "";
        }
        int iIndexOf = str.indexOf(EVIDENCE_MARKER);
        if (iIndexOf < 0) {
            return TokenBudget.fitTokens(str, i);
        }
        String strSubstring = str.substring(0, EVIDENCE_MARKER.length() + iIndexOf);
        String strSubstring2 = str.substring(iIndexOf + EVIDENCE_MARKER.length());
        if (TokenBudget.estimateTokens(strSubstring + strSubstring2) <= i) {
            return str;
        }
        List<String> listSplitBlocks = splitBlocks(strSubstring2);
        ArrayList arrayList = new ArrayList();
        for (int i2 = 0; i2 < listSplitBlocks.size() && TokenBudget.estimateTokens(strSubstring + joinBlocks(arrayList) + listSplitBlocks.get(i2)) <= i; i2++) {
            arrayList.add(listSplitBlocks.get(i2));
        }
        if (TokenBudget.estimateTokens(strSubstring + joinBlocks(arrayList)) > i && arrayList.size() > 0) {
            int size = arrayList.size() - 1;
            arrayList.set(size, truncateBlock((String) arrayList.get(size), i - TokenBudget.estimateTokens(strSubstring + joinBlocks(arrayList.subList(0, size)))));
        }
        return strSubstring + joinBlocks(arrayList);
    }

    /* JADX WARN: Code duplicated, block: B:15:0x0038  */
    private static List<String> splitBlocks(String str) {
        boolean z;
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        StringBuilder sb = null;
        for (String str2 : str.split("\n", -1)) {
            if (str2.startsWith("[") && str2.indexOf(93) > 0) {
                z = isNumbered(str2.substring(1, str2.indexOf(93)));
            }
            if (z) {
                if (sb != null) {
                    arrayList.add(sb.toString());
                }
                sb = new StringBuilder(str2);
            } else if (sb != null) {
                sb.append("\n").append(str2);
            } else {
                sb = new StringBuilder(str2);
            }
        }
        if (sb != null) {
            arrayList.add(sb.toString());
        }
        return arrayList;
    }

    private static boolean isNumbered(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (cCharAt < '0' || cCharAt > '9') {
                return false;
            }
        }
        return true;
    }

    private static String joinBlocks(List<String> list) {
        if (list == null || list.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            if (i > 0) {
                sb.append("\n");
            }
            sb.append(list.get(i));
        }
        return sb.toString();
    }

    private static String truncateBlock(String str, int i) {
        if (str == null) {
            return "";
        }
        int iIndexOf = str.indexOf(10);
        if (iIndexOf < 0) {
            return TokenBudget.fitTokens(str, i);
        }
        String strSubstring = str.substring(0, iIndexOf);
        String strSubstring2 = str.substring(iIndexOf + 1);
        int iEstimateTokens = i - TokenBudget.estimateTokens(strSubstring);
        if (iEstimateTokens < 16) {
            iEstimateTokens = 16;
        }
        return strSubstring + "\n" + TokenBudget.fitTokens(strSubstring2, iEstimateTokens);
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

    private static String emptyTo(String str, String str2) {
        return (str == null || str.trim().length() == 0) ? str2 : str.trim();
    }
}
