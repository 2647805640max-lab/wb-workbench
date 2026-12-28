package com.local.workbench.pipeline;

import com.local.workbench.MagnetPlayerActivity;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Date;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class CloudPayload {
    public static final Set<String> ALLOWED_FIELDS = Collections.unmodifiableSet(new LinkedHashSet(Arrays.asList("model", "max_tokens", "stream", "messages", "system", "thinking")));
    public static final int DEFAULT_MAX_TOKENS = 2048;
    public static final String DEFAULT_MODEL = "deepseek-flash";
    public static final int LEAK_MAX_WINDOWS = 2000;
    public static final int LEAK_MIN_WINDOW_CHARS = 8;
    public static final int LEAK_WINDOW_CHARS = 12;
    public static final String LOCAL_LEAD = "以下是本机资料（仅作依据，回答时请用 [n] 标注引用）：";
    public static final int MAX_ITEMS = 6;
    public static final int MAX_LOCAL_CHARS = 1200;
    public static final int MAX_MAX_TOKENS = 32768;
    public static final int MAX_MESSAGES = 64;
    public static final int MAX_MESSAGE_CHARS = 8000;
    public static final int MAX_MODEL_CHARS = 64;
    public static final int MAX_OUTBOUND_CHARS = 131072;
    public static final int MAX_SYSTEM_CHARS = 8000;
    public static final int MIN_MAX_TOKENS = 1;
    public static final String ROLE_ASSISTANT = "assistant";
    public static final String ROLE_SYSTEM = "system";
    public static final String ROLE_USER = "user";
    public static final String SOURCE_LOCAL = "Local";
    public static final String SOURCE_WEB = "Web";
    public static final String WEB_LEAD = "以下是联网检索到的资料（仅作依据，回答时请用 [n] 标注引用）：";

    private CloudPayload() {
    }

    public static final class Options {
        public final boolean includeLocalEvidence;
        public final boolean includeWebEvidence;
        public final int maxItems;
        public final int maxLocalChars;
        public final int maxTokens;
        public final String model;
        public final boolean stream;
        public final String systemPrompt;

        public Options(boolean z, boolean z2, int i, int i2, int i3, String str, boolean z3, String str2) {
            this.includeLocalEvidence = z;
            this.includeWebEvidence = z2;
            this.maxLocalChars = i;
            this.maxItems = i2;
            this.maxTokens = i3;
            this.model = (str == null || str.length() == 0) ? CloudPayload.DEFAULT_MODEL : str;
            this.stream = z3;
            this.systemPrompt = str2;
        }

        public static Options defaults() {
            return new Options(false, true, 1200, 6, CloudPayload.DEFAULT_MAX_TOKENS, CloudPayload.DEFAULT_MODEL, true, null);
        }

        public static Options withLocalEvidence() {
            Options optionsDefaults = defaults();
            return new Options(true, optionsDefaults.includeWebEvidence, optionsDefaults.maxLocalChars, optionsDefaults.maxItems, optionsDefaults.maxTokens, optionsDefaults.model, optionsDefaults.stream, optionsDefaults.systemPrompt);
        }

        public Options withLocalEvidence(boolean z) {
            return new Options(z, this.includeWebEvidence, this.maxLocalChars, this.maxItems, this.maxTokens, this.model, this.stream, this.systemPrompt);
        }

        public Options withSystem(String str) {
            return new Options(this.includeLocalEvidence, this.includeWebEvidence, this.maxLocalChars, this.maxItems, this.maxTokens, this.model, this.stream, str);
        }
    }

    public static final class Result {
        public final JSONObject body;
        public final Redactor.Mask mask;

        Result(JSONObject jSONObject, Redactor.Mask mask) {
            this.body = jSONObject;
            this.mask = mask;
        }
    }

    public static JSONObject build(JSONObject jSONObject, EvidencePack evidencePack, Options options) {
        JSONObject jSONObjectOptJSONObject;
        JSONObject jSONObjectSanitizeThinking;
        if (options == null) {
            options = Options.defaults();
        }
        try {
            JSONObject jSONObject2 = new JSONObject();
            JSONArray jSONArray = new JSONArray();
            JSONArray jSONArrayOptJSONArray = jSONObject == null ? null : jSONObject.optJSONArray("messages");
            if (jSONArrayOptJSONArray != null) {
                for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                    JSONObject jSONObjectOptJSONObject2 = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject2 != null) {
                        JSONObject jSONObject3 = new JSONObject();
                        jSONObject3.put("role", sanitizeRole(jSONObjectOptJSONObject2.optString("role", ROLE_USER)));
                        jSONObject3.put("content", clampText(jSONObjectOptJSONObject2.optString("content", ""), 8000));
                        jSONArray.put(jSONObject3);
                    }
                }
            }
            List<String> listLocalEvidenceLines = localEvidenceLines(evidencePack, options);
            if (!listLocalEvidenceLines.isEmpty()) {
                JSONObject jSONObject4 = new JSONObject();
                jSONObject4.put("role", ROLE_USER);
                jSONObject4.put("content", "以下是本机资料（仅作依据，回答时请用 [n] 标注引用）：\n" + join(listLocalEvidenceLines, "\n"));
                jSONArray.put(jSONObject4);
            }
            List<String> listWebEvidenceLines = webEvidenceLines(jSONObject, options, listLocalEvidenceLines.size());
            if (!listWebEvidenceLines.isEmpty()) {
                JSONObject jSONObject5 = new JSONObject();
                jSONObject5.put("role", ROLE_USER);
                jSONObject5.put("content", "以下是联网检索到的资料（仅作依据，回答时请用 [n] 标注引用）：\n" + join(listWebEvidenceLines, "\n"));
                jSONArray.put(jSONObject5);
            }
            jSONObject2.put("model", options.model);
            jSONObject2.put("max_tokens", options.maxTokens);
            jSONObject2.put("stream", options.stream);
            jSONObject2.put("messages", clampMessages(jSONArray));
            String str = options.systemPrompt;
            if (str != null && str.length() > 0) {
                jSONObject2.put("system", clampText(str, 8000));
            }
            if (jSONObject != null && (jSONObjectOptJSONObject = jSONObject.optJSONObject("thinking")) != null && (jSONObjectSanitizeThinking = sanitizeThinking(jSONObjectOptJSONObject)) != null) {
                jSONObject2.put("thinking", jSONObjectSanitizeThinking);
            }
            assertNoLocalLeak(jSONObject2, evidencePack, options, jSONObject);
            assertOutboundShape(jSONObject2, options);
            return jSONObject2;
        } catch (RuntimeException e) {
            throw e;
        } catch (Throwable th) {
            throw new IllegalStateException("构造云端请求体失败", th);
        }
    }

    public static Result buildWithMask(JSONObject jSONObject, EvidencePack evidencePack, Options options) {
        if (options == null) {
            options = Options.defaults();
        }
        JSONObject jSONObjectBuild = build(jSONObject, evidencePack, options);
        Redactor.Mask maskMaskOutbound = Redactor.maskOutbound(jSONObjectBuild.toString());
        try {
            JSONObject jSONObject2 = new JSONObject(maskMaskOutbound.text);
            assertOutboundShape(jSONObject2, options);
            return new Result(jSONObject2, maskMaskOutbound);
        } catch (Throwable th) {
            assertNoLocalLeak(jSONObjectBuild, evidencePack, options, jSONObject);
            assertOutboundShape(jSONObjectBuild, options);
            return new Result(jSONObjectBuild, maskMaskOutbound);
        }
    }

    public static List<String> localEvidenceLines(EvidencePack evidencePack, Options options) {
        ArrayList arrayList = new ArrayList();
        if (evidencePack == null || !options.includeLocalEvidence) {
            return arrayList;
        }
        int length = options.maxLocalChars;
        int i = 0;
        for (int i2 = 0; i2 < evidencePack.sources.size() && i < options.maxItems; i2++) {
            Evidence evidence = evidencePack.sources.get(i2);
            if (evidence != null) {
                String str = evidence.text == null ? "" : evidence.text;
                if (str.length() != 0) {
                    int length2 = str.length() <= length ? str.length() : length;
                    if (length2 <= 0) {
                        break;
                    }
                    if (length2 < str.length()) {
                        str = str.substring(0, length2) + "…";
                    }
                    length -= str.length();
                    i++;
                    arrayList.add("[Source: Local] [" + i + "] 标题：" + title(evidence.title) + " / 来源：" + source(evidence.ref, evidence.sourceId) + " / 时间：" + timeText(evidence) + " / 正文：" + str);
                } else {
                    continue;
                }
            }
        }
        return arrayList;
    }

    public static List<String> webEvidenceLines(JSONObject jSONObject, Options options, int i) {
        JSONArray jSONArrayOptJSONArray;
        ArrayList arrayList = new ArrayList();
        if (jSONObject == null || !options.includeWebEvidence || (jSONArrayOptJSONArray = jSONObject.optJSONArray("webEvidence")) == null) {
            return arrayList;
        }
        int length = options.maxLocalChars;
        int i2 = i;
        for (int i3 = 0; i3 < jSONArrayOptJSONArray.length() && i2 - i < options.maxItems; i3++) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i3);
            if (jSONObjectOptJSONObject != null) {
                String strOptString = jSONObjectOptJSONObject.optString("snippet", "");
                if (strOptString.length() == 0) {
                    strOptString = jSONObjectOptJSONObject.optString("text", "");
                }
                int length2 = strOptString.length() <= length ? strOptString.length() : length;
                if (length2 <= 0) {
                    break;
                }
                if (length2 < strOptString.length()) {
                    strOptString = strOptString.substring(0, length2) + "…";
                }
                length -= strOptString.length();
                i2++;
                arrayList.add("[Source: Web] [" + i2 + "] 标题：" + title(jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "")) + " / URL：" + jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_URL, "") + " / 片段：" + strOptString);
            }
        }
        return arrayList;
    }

    public static void assertNoLocalLeak(JSONObject jSONObject, EvidencePack evidencePack, Options options, JSONObject jSONObject2) {
        if (evidencePack == null || options.includeLocalEvidence || !evidencePack.hasEvidence()) {
            return;
        }
        String strScanTarget = scanTarget(jSONObject);
        String string = jSONObject2 == null ? "" : jSONObject2.toString();
        String strSqueeze = squeeze(strScanTarget);
        String strSqueeze2 = squeeze(string);
        for (int i = 0; i < evidencePack.sources.size(); i++) {
            Evidence evidence = evidencePack.sources.get(i);
            if (evidence != null) {
                List<String> listFingerprints = fingerprints(evidence);
                for (int i2 = 0; i2 < listFingerprints.size(); i2++) {
                    String strSqueeze3 = squeeze(listFingerprints.get(i2));
                    if (strSqueeze3.length() != 0 && strSqueeze.contains(strSqueeze3) && !strSqueeze2.contains(strSqueeze3)) {
                        throw new IllegalStateException("本机证据泄漏进云端请求体（已中止发送）：第 " + (i + 1) + " 条");
                    }
                }
                Set<String> setTextWindows = textWindows(evidence.text == null ? "" : evidence.text);
                if (!setTextWindows.isEmpty()) {
                    int i3 = 0;
                    while (true) {
                        int i4 = i3 + 12;
                        if (i4 > strSqueeze.length()) {
                            break;
                        }
                        String strSubstring = strSqueeze.substring(i3, i4);
                        if (!setTextWindows.contains(strSubstring) || strSqueeze2.contains(strSubstring)) {
                            i3++;
                        } else {
                            throw new IllegalStateException("本机证据泄漏进云端请求体（已中止发送）：第 " + (i + 1) + " 条");
                        }
                    }
                } else {
                    continue;
                }
            }
        }
    }

    private static Set<String> textWindows(String str) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        if (str == null) {
            return linkedHashSet;
        }
        if (str.length() < 12) {
            String strSqueeze = squeeze(str);
            if (strSqueeze.length() >= 8) {
                linkedHashSet.add(strSqueeze);
            }
            return linkedHashSet;
        }
        String strSqueeze2 = squeeze(str);
        if (strSqueeze2.length() < 12) {
            return linkedHashSet;
        }
        int length = (strSqueeze2.length() - 12) + 1;
        int i = length > 2000 ? 1 + (length / 2000) : 1;
        int i2 = 0;
        while (true) {
            int i3 = i2 + 12;
            if (i3 <= strSqueeze2.length()) {
                linkedHashSet.add(strSqueeze2.substring(i2, i3));
                i2 += i;
            } else {
                return linkedHashSet;
            }
        }
    }

    private static String scanTarget(JSONObject jSONObject) {
        Object objOpt;
        if (jSONObject == null) {
            return "";
        }
        try {
            JSONObject jSONObject2 = new JSONObject();
            Iterator<String> itKeys = jSONObject.keys();
            while (itKeys.hasNext()) {
                String next = itKeys.next();
                if (!"system".equals(next) && (objOpt = jSONObject.opt(next)) != null) {
                    jSONObject2.put(next, objOpt);
                }
            }
            return jSONObject2.toString();
        } catch (Throwable th) {
            return jSONObject.toString();
        }
    }

    public static List<String> fingerprints(Evidence evidence) {
        ArrayList arrayList = new ArrayList();
        if (evidence == null) {
            return arrayList;
        }
        addFingerprint(arrayList, evidence.title, 4);
        addFingerprint(arrayList, evidence.ref, 6);
        addFingerprint(arrayList, evidence.sourceId, 4);
        return arrayList;
    }

    private static void addFingerprint(List<String> list, String str, int i) {
        if (str == null) {
            return;
        }
        String strTrim = str.trim();
        if (strTrim.length() >= i && !list.contains(strTrim)) {
            list.add(strTrim);
        }
    }

    private static String squeeze(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(str.length());
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (!Character.isWhitespace(cCharAt)) {
                sb.append(cCharAt);
            }
        }
        return sb.toString();
    }

    public static void assertOutboundShape(JSONObject jSONObject, Options options) {
        if (jSONObject == null) {
            throw new IllegalStateException("出境载荷为空（已中止发送）");
        }
        Iterator<String> itKeys = jSONObject.keys();
        while (itKeys.hasNext()) {
            String next = itKeys.next();
            if (!ALLOWED_FIELDS.contains(next)) {
                throw new IllegalStateException("出境载荷出现未约定字段：" + next);
            }
        }
        String strOptString = jSONObject.optString("model", "");
        if (strOptString.length() == 0 || strOptString.length() > 64 || !strOptString.matches("[A-Za-z0-9._:/@\\-]+")) {
            throw new IllegalStateException("出境载荷的 model 字段不合法：" + strOptString);
        }
        int iOptInt = jSONObject.optInt("max_tokens", -1);
        if (iOptInt < 1 || iOptInt > 32768) {
            throw new IllegalStateException("出境载荷的 max_tokens 超出允许区间：" + iOptInt);
        }
        if (!(jSONObject.opt("stream") instanceof Boolean)) {
            throw new IllegalStateException("出境载荷的 stream 字段必须是布尔");
        }
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("messages");
        if (jSONArrayOptJSONArray == null) {
            throw new IllegalStateException("出境载荷缺少 messages 字段");
        }
        if (jSONArrayOptJSONArray.length() > 64) {
            throw new IllegalStateException("出境载荷的消息条数超过上限：" + jSONArrayOptJSONArray.length());
        }
        for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject == null) {
                throw new IllegalStateException("出境载荷的第 " + (i + 1) + " 条消息不是对象");
            }
            Iterator<String> itKeys2 = jSONObjectOptJSONObject.keys();
            while (itKeys2.hasNext()) {
                String next2 = itKeys2.next();
                if (!"role".equals(next2) && !"content".equals(next2)) {
                    throw new IllegalStateException("出境载荷的消息出现未约定字段：" + next2 + "（第 " + (i + 1) + " 条）");
                }
            }
            String strOptString2 = jSONObjectOptJSONObject.optString("role", "");
            if (!ROLE_USER.equals(strOptString2) && !ROLE_ASSISTANT.equals(strOptString2)) {
                throw new IllegalStateException("出境载荷的消息 role 不在白名单里：" + strOptString2 + "（第 " + (i + 1) + " 条）");
            }
            Object objOpt = jSONObjectOptJSONObject.opt("content");
            if (!(objOpt instanceof String)) {
                throw new IllegalStateException("出境载荷的消息 content 必须是字符串（第 " + (i + 1) + " 条）");
            }
            if (((String) objOpt).length() > 8000) {
                throw new IllegalStateException("出境载荷的消息 content 超长（第 " + (i + 1) + " 条）");
            }
        }
        if (jSONObject.has("system")) {
            Object objOpt2 = jSONObject.opt("system");
            if (!(objOpt2 instanceof String)) {
                throw new IllegalStateException("出境载荷的 system 必须是字符串");
            }
            if (((String) objOpt2).length() > 8000) {
                throw new IllegalStateException("出境载荷的 system 超长");
            }
        }
        if (jSONObject.has("thinking")) {
            Object objOpt3 = jSONObject.opt("thinking");
            if (!(objOpt3 instanceof JSONObject)) {
                throw new IllegalStateException("出境载荷的 thinking 必须是对象");
            }
            JSONObject jSONObject2 = (JSONObject) objOpt3;
            if (jSONObject2.length() > 4) {
                throw new IllegalStateException("出境载荷的 thinking 字段过多");
            }
            Iterator<String> itKeys3 = jSONObject2.keys();
            while (itKeys3.hasNext()) {
                Object objOpt4 = jSONObject2.opt(itKeys3.next());
                boolean z = objOpt4 instanceof String;
                if (z && ((String) objOpt4).length() > 32) {
                    throw new IllegalStateException("出境载荷的 thinking 取值超长");
                }
                if (!z && !(objOpt4 instanceof Number) && !(objOpt4 instanceof Boolean)) {
                    throw new IllegalStateException("出境载荷的 thinking 取值类型不合法");
                }
            }
        }
        int length = jSONObject.toString().length();
        if (length > 131072) {
            throw new IllegalStateException("出境载荷过大（" + length + " 字符），已中止发送");
        }
    }

    public static String sanitizeRole(String str) {
        String lowerCase = str == null ? "" : str.trim().toLowerCase(Locale.US);
        return (ROLE_USER.equals(lowerCase) || ROLE_ASSISTANT.equals(lowerCase)) ? lowerCase : ROLE_USER;
    }

    public static boolean hasSystemRoleMessage(JSONObject jSONObject) {
        JSONArray jSONArrayOptJSONArray;
        if (jSONObject == null || (jSONArrayOptJSONArray = jSONObject.optJSONArray("messages")) == null) {
            return false;
        }
        for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null && "system".equals(jSONObjectOptJSONObject.optString("role", "").trim().toLowerCase(Locale.US))) {
                return true;
            }
        }
        return false;
    }

    private static String clampText(String str, int i) {
        if (str == null || i <= 0) {
            return "";
        }
        if (str.length() <= i) {
            return str;
        }
        return i == 1 ? str.substring(0, 1) : str.substring(0, i - 1) + "…";
    }

    private static JSONArray clampMessages(JSONArray jSONArray) {
        if (jSONArray == null) {
            return new JSONArray();
        }
        if (jSONArray.length() <= 64) {
            return jSONArray;
        }
        JSONArray jSONArray2 = new JSONArray();
        for (int length = jSONArray.length() - 64; length < jSONArray.length(); length++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(length);
            if (jSONObjectOptJSONObject != null) {
                jSONArray2.put(jSONObjectOptJSONObject);
            }
        }
        return jSONArray2;
    }

    private static JSONObject sanitizeThinking(JSONObject jSONObject) {
        int iIntValue;
        if (jSONObject == null) {
            return null;
        }
        JSONObject jSONObject2 = new JSONObject();
        try {
            String lowerCase = jSONObject.optString("type", "").trim().toLowerCase(Locale.US);
            if ("enabled".equals(lowerCase) || "disabled".equals(lowerCase)) {
                jSONObject2.put("type", lowerCase);
            }
            Object objOpt = jSONObject.opt("budget_tokens");
            if ((objOpt instanceof Number) && (iIntValue = ((Number) objOpt).intValue()) >= 0 && iIntValue <= 1000000) {
                jSONObject2.put("budget_tokens", Integer.valueOf(iIntValue));
            }
        } catch (Throwable th) {
        }
        if (jSONObject2.length() == 0) {
            return null;
        }
        return jSONObject2;
    }

    private static String title(String str) {
        return (str == null || str.trim().length() == 0) ? "标题未知" : str.trim();
    }

    private static String source(String str, String str2) {
        if (str == null || str.trim().length() <= 0) {
            return (str2 == null || str2.trim().length() <= 0) ? "来源未知" : str2.trim();
        }
        return str.trim();
    }

    private static String timeText(Evidence evidence) {
        if (evidence == null || !evidence.hasTime()) {
            return "时间未知";
        }
        try {
            return new SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).format(new Date(evidence.time));
        } catch (Throwable th) {
            return "时间未知";
        }
    }

    private static String join(List<String> list, String str) {
        if (list == null || list.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            if (i > 0) {
                sb.append(str);
            }
            sb.append(list.get(i));
        }
        return sb.toString();
    }
}
