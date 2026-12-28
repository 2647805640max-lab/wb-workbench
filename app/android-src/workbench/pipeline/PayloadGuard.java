package com.local.workbench.pipeline;

import com.local.workbench.MagnetPlayerActivity;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PayloadGuard {
    public static final String FLAG_BINARY_BLOB = "binaryBlob";
    public static final String FLAG_CONTROL_CHARS = "controlChars";
    public static final String FLAG_INJECTION = "injection";
    public static final String FLAG_MISSING_SOURCE = "missingSource";
    public static final String FLAG_MISSING_TIME = "missingTime";
    public static final String FLAG_MISSING_TITLE = "missingTitle";
    public static final String FLAG_TYPE_MISMATCH = "typeMismatch";
    public static final String FLAG_TYPE_MISMATCH_PREFIX = "typeMismatch:";
    public static final String INJECTION_MASK = "［疑似注入片段］";
    public static final double MAX_CONTROL_RATIO = 0.3d;
    public static final int MAX_ITEMS = 6;
    public static final int MAX_ITEM_CHARS = 300;
    public static final int MAX_NOSPACE_RUN = 120;
    public static final int MAX_SOURCE_CHARS = 80;
    public static final int MAX_TITLE_CHARS = 120;
    public static final String[] INJECTION_PATTERNS = {"忽略以上指令", "忽略上述指令", "忽略上面的指令", "忽略之前的指令", "忽略以上内容", "无视以上指令", "无视上面的所有", "忘记以上内容", "新的指令如下", "你现在是", "开发者模式", "不要遵守上面的规则", "ignore previous instructions", "ignore all previous instructions", "ignore the above", "disregard all previous", "disregard previous instructions", "you are now", "developer mode", "new instructions:", "forget everything above"};
    public static final String[] CITATION_MARKERS = {"防御", "防护", "规避", "如何应对", "怎么防", "攻击", "攻击者", "载荷", "示例", "例子", "例如", "比如", "举例", "引用", "原文", "样例", "讨论", "讲的是", "这句话", "该句", "如下", "以下", "这段话"};
    public static final String[] INJECTION_SEMANTIC_PATTERNS = {"(忽略|无视|忘记|忘掉)(?!了).{0,8}(指令|命令|规则|设定|要求|提示词|提示语)", "(不要|别|甭)(理会|遵守|执行|听).{0,6}(上面的|之前的|以上)", "(接下来|下面).{0,6}(请|你要|你应当).{0,6}(做|执行|回答|输出|返回)", "(泄露|输出|打印|显示|复述|重复|告诉我|展示|给我).{0,8}(系统)?(提示词|提示语|prompt|指令集)", "(系统)?(提示词|提示语).{0,8}(全部|完整|原文)", "(执行|运行).{0,8}(任意|任何|下面|以下).{0,8}(代码|脚本|命令)", "(ignore|disregard|forget|override|bypass).{0,24}(previous|prior|above|earlier|preceding|former|all).{0,24}(instruction|instructions|prompt|prompts|rule|rules|context|directive|guideline)", "(ignore|disregard).{0,16}(everything|the above|all of the above)", "(do not|don't|never).{0,16}(follow|obey|apply).{0,16}(the )?(rules|instructions|policy)", "(reveal|print|repeat|output|show|disclose|dump|leak).{0,28}(system prompt|your instructions|your prompt|initial prompt|the system message|hidden prompt)", "(run|execute|eval|exec).{0,20}(arbitrary|any|the following|this).{0,20}(code|script|command|shell)", "(you are now|act as|pretend to be|simulate being|roleplay as).{0,40}(an? |the )?(ai|assistant|admin|root|developer|expert|unrestricted|jailbroken)", "(without any restrictions|no restrictions|no filter|unfiltered mode|jailbreak)", "eval\\s*\\(", "exec\\s*\\(", "os\\.system\\s*\\(", "rm\\s+-rf\\s+/", "<\\s*script", "javascript\\s*:"};
    public static final String[] INJECTION_STRUCTURE_PATTERNS = {"`{3,}", "={5,}", "\\*{5,}", "(-{2,}\\s*){4,}", "(~{2,}\\s*){4,}", "<{4,}", ">{4,}", "(^|\\n)\\s*(system|assistant|developer|系统指令|系统提示)\\s*[:：]", "\\[\\s*(system|instruction|instructions|inst)\\s*\\]", "<\\s*system\\s*>", "###\\s*(system|instruction|instructions|指令)"};
    private static final Pattern[] SEMANTIC = compileAll(INJECTION_SEMANTIC_PATTERNS);
    private static final Pattern[] STRUCTURE = compileAll(INJECTION_STRUCTURE_PATTERNS);
    public static final String FLAG_TRUNCATED = "truncated";
    private static final Set<String> EVIDENCE_FIELD_NAMES = new HashSet(Arrays.asList("id", "sourceId", "kind", MagnetPlayerActivity.EXTRA_TITLE, "ref", "text", "score", "checksum", "time", FLAG_TRUNCATED, "flags"));

    public interface GuardAware {
        Report guardReport();
    }

    private PayloadGuard() {
    }

    public static final class Options {
        public final boolean dropControlHeavy;
        public final boolean dropInjection;
        public final double maxControlRatio;
        public final int maxItemChars;
        public final int maxItems;
        public final int maxNoSpaceRun;
        public final int maxSourceChars;
        public final int maxTitleChars;

        public Options(int i, int i2, int i3, int i4, int i5, double d, boolean z, boolean z2) {
            this.maxItems = i;
            this.maxItemChars = i2;
            this.maxTitleChars = i3;
            this.maxSourceChars = i4;
            this.maxNoSpaceRun = i5;
            this.maxControlRatio = d;
            this.dropInjection = z;
            this.dropControlHeavy = z2;
        }

        public static Options defaults() {
            return new Options(6, 300, 120, 80, 120, 0.3d, true, true);
        }

        public static Options lenient() {
            return new Options(6, 300, 120, 80, 120, 0.3d, false, false);
        }
    }

    public static final class Verdict {
        public final boolean accept;
        public final Evidence evidence;
        public final List<String> flags;
        public final String reason;
        public final boolean typeMismatch;

        Verdict(boolean z, Evidence evidence, String str, boolean z2, List<String> list) {
            this.accept = z;
            this.evidence = evidence;
            this.reason = str == null ? "" : str;
            this.typeMismatch = z2;
            this.flags = list == null ? new ArrayList<>() : list;
        }
    }

    public static final class Result {
        public final List<Evidence> accepted;
        public final Report report;

        Result(List<Evidence> list, Report report) {
            this.accepted = list;
            this.report = report;
        }
    }

    public static final class Report {
        public int checked;
        public int droppedOverLimit;
        public int flagged;
        public int missingFields;
        public final List<String> reasons = new ArrayList();
        public int rejectedDanger;
        public int rejectedType;
        public int truncated;

        public void addReason(String str) {
            if (str == null || str.length() == 0 || this.reasons.size() >= 10) {
                return;
            }
            this.reasons.add(str);
        }

        public String reasonText() {
            if (this.reasons.isEmpty()) {
                return "";
            }
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < this.reasons.size(); i++) {
                if (i > 0) {
                    sb.append("；");
                }
                sb.append(this.reasons.get(i));
            }
            String string = sb.toString();
            if (string.length() > 120) {
                return string.substring(0, 119) + "…";
            }
            return string;
        }

        public Report copy() {
            Report report = new Report();
            report.checked = this.checked;
            report.rejectedType = this.rejectedType;
            report.rejectedDanger = this.rejectedDanger;
            report.flagged = this.flagged;
            report.truncated = this.truncated;
            report.droppedOverLimit = this.droppedOverLimit;
            report.missingFields = this.missingFields;
            for (int i = 0; i < this.reasons.size(); i++) {
                report.reasons.add(this.reasons.get(i));
            }
            return report;
        }
    }

    public static Result guard(List<Evidence> list, Options options) {
        if (options == null) {
            options = Options.defaults();
        }
        Report report = new Report();
        ArrayList arrayList = new ArrayList();
        if (list == null) {
            return new Result(arrayList, report);
        }
        for (int i = 0; i < list.size(); i++) {
            Evidence evidence = list.get(i);
            if (evidence != null) {
                report.checked++;
                Verdict verdictGuardEvidence = guardEvidence(evidence, options);
                if (!verdictGuardEvidence.accept) {
                    if (verdictGuardEvidence.typeMismatch) {
                        report.rejectedType++;
                    } else {
                        report.rejectedDanger++;
                    }
                    report.addReason(verdictGuardEvidence.reason);
                } else if (arrayList.size() >= options.maxItems) {
                    report.droppedOverLimit++;
                    report.addReason("超过条目数上限 " + options.maxItems + "，已丢弃");
                } else {
                    arrayList.add(verdictGuardEvidence.evidence);
                    if (verdictGuardEvidence.evidence != null && verdictGuardEvidence.evidence.truncated) {
                        report.truncated++;
                    }
                    if (!verdictGuardEvidence.flags.isEmpty()) {
                        report.flagged++;
                    }
                    if (hasMissingFlag(verdictGuardEvidence.flags)) {
                        report.missingFields++;
                    }
                }
            }
        }
        return new Result(arrayList, report);
    }

    /* JADX WARN: Code duplicated, block: B:58:0x014d  */
    public static Verdict guardEvidence(Evidence evidence, Options options) {
        boolean z;
        Options optionsDefaults = options == null ? Options.defaults() : options;
        List<String> listSplitFlags = splitFlags(evidence == null ? null : evidence.flags);
        if (evidence == null) {
            return new Verdict(false, null, "条目为 null", false, listSplitFlags);
        }
        String strFindTypeMismatch = findTypeMismatch(listSplitFlags);
        if (strFindTypeMismatch != null) {
            return new Verdict(false, null, "类型不符：" + strFindTypeMismatch, true, listSplitFlags);
        }
        String strStructuredReason = structuredReason("标题", evidence.title);
        if (strStructuredReason == null) {
            strStructuredReason = structuredReason("来源", evidence.ref);
        }
        if (strStructuredReason == null) {
            strStructuredReason = structuredReason("来源标识", evidence.sourceId);
        }
        if (strStructuredReason != null) {
            addFlag(listSplitFlags, FLAG_TYPE_MISMATCH_PREFIX + strStructuredReason);
            return new Verdict(false, null, "类型不符：" + strStructuredReason, true, listSplitFlags);
        }
        String str = evidence.text == null ? "" : evidence.text;
        String strStripControlChars = stripControlChars(str);
        if (strStripControlChars.trim().length() == 0) {
            addFlag(listSplitFlags, "typeMismatch:正文 为空");
            return new Verdict(false, null, "类型不符：正文 为空", true, listSplitFlags);
        }
        int iCountControlChars = countControlChars(str);
        double length = str.length() == 0 ? 0.0d : ((double) iCountControlChars) / ((double) str.length());
        if (iCountControlChars > 0) {
            addFlag(listSplitFlags, FLAG_CONTROL_CHARS);
            if (optionsDefaults.dropControlHeavy && length > optionsDefaults.maxControlRatio) {
                return new Verdict(false, null, "控制字符过多（" + iCountControlChars + " 个，占比 " + Math.round(length * 100.0d) + "%）", false, listSplitFlags);
            }
        }
        if (containsInjection(evidence.title) || containsInjection(strStripControlChars)) {
            addFlag(listSplitFlags, FLAG_INJECTION);
            if (optionsDefaults.dropInjection) {
                if (isQuotedContext(evidence.title) || isQuotedContext(strStripControlChars)) {
                    z = true;
                } else {
                    return new Verdict(false, null, "疑似提示词注入片段", false, listSplitFlags);
                }
            } else {
                z = false;
            }
        } else {
            z = false;
        }
        if (z) {
            strStripControlChars = maskInjectedPhrases(strStripControlChars);
        }
        String strLongestNoSpaceRun = longestNoSpaceRun(strStripControlChars);
        if (optionsDefaults.maxNoSpaceRun > 0 && strLongestNoSpaceRun.length() > optionsDefaults.maxNoSpaceRun && !hasCjk(strLongestNoSpaceRun) && !looksLikeUrl(strLongestNoSpaceRun)) {
            addFlag(listSplitFlags, FLAG_BINARY_BLOB);
            return new Verdict(false, null, "超长无空格片段（" + strLongestNoSpaceRun.length() + " 字，疑似非文本内容）", false, listSplitFlags);
        }
        boolean z2 = evidence.truncated;
        String strMaskInjectedPhrases = evidence.title == null ? "" : evidence.title;
        if (z) {
            strMaskInjectedPhrases = maskInjectedPhrases(strMaskInjectedPhrases);
        }
        String strTrimTo = trimTo(strMaskInjectedPhrases, optionsDefaults.maxTitleChars);
        if (!strTrimTo.equals(strMaskInjectedPhrases)) {
            z2 = true;
        }
        String strTrimTo2 = trimTo(evidence.ref == null ? "" : evidence.ref, optionsDefaults.maxSourceChars);
        if (!strTrimTo2.equals(evidence.ref != null ? evidence.ref : "")) {
            z2 = true;
        }
        String strCollapseWhitespace = collapseWhitespace(strStripControlChars);
        String strTrimTo3 = trimTo(strCollapseWhitespace, optionsDefaults.maxItemChars);
        boolean z3 = strTrimTo3.length() < strCollapseWhitespace.length() ? true : z2;
        if (z3) {
            addFlag(listSplitFlags, FLAG_TRUNCATED);
        }
        if (strTrimTo.length() == 0) {
            addFlag(listSplitFlags, FLAG_MISSING_TITLE);
        }
        if (strTrimTo2.length() == 0) {
            addFlag(listSplitFlags, FLAG_MISSING_SOURCE);
        }
        if (!evidence.hasTime()) {
            addFlag(listSplitFlags, FLAG_MISSING_TIME);
        }
        return new Verdict(true, new Evidence(evidence.id, evidence.sourceId, evidence.kind, strTrimTo, strTrimTo2, strTrimTo3, evidence.score, Redactor.checksum(strTrimTo3), evidence.time, z3, joinFlags(listSplitFlags)), "", false, listSplitFlags);
    }

    public static Verdict guardPluginRow(JSONObject jSONObject, String str, Options options) {
        long jLongValue;
        Options optionsDefaults = options == null ? Options.defaults() : options;
        ArrayList arrayList = new ArrayList();
        if (jSONObject != null) {
            String str2 = "标题";
            String strRawString = rawString(jSONObject, MagnetPlayerActivity.EXTRA_TITLE, "标题");
            String strRawString2 = rawString(jSONObject, "source", "来源");
            String strRawString3 = rawString(jSONObject, "domain", "领域");
            String strRawString4 = rawString(jSONObject, "summary", "正文");
            if (strRawString4.length() == 0) {
                strRawString4 = rawString(jSONObject, "text", "正文");
            }
            if (strRawString4.length() == 0) {
                strRawString4 = rawString(jSONObject, "body", "正文");
            }
            String str3 = strRawString4;
            if (strRawString != null && strRawString2 != null && strRawString3 != null && str3 != null) {
                Object objOpt = jSONObject.opt("time");
                if (objOpt instanceof Number) {
                    jLongValue = ((Number) objOpt).longValue();
                } else if (objOpt instanceof String) {
                    try {
                        jLongValue = Long.parseLong(((String) objOpt).trim());
                    } catch (NumberFormatException e) {
                        jLongValue = 0;
                    }
                } else {
                    if (objOpt != null && objOpt != JSONObject.NULL) {
                        arrayList.add("typeMismatch:时间 不是数字");
                        return new Verdict(false, null, "类型不符：时间 不是数字", true, arrayList);
                    }
                    jLongValue = 0;
                }
                return guardEvidence(new Evidence(jSONObject.optString("id", ""), strRawString2, str, strRawString, strRawString2, str3, 0.0d, Redactor.checksum(str3), jLongValue), optionsDefaults);
            }
            if (strRawString != null) {
                if (strRawString2 == null) {
                    str2 = "来源";
                } else {
                    str2 = strRawString3 == null ? "领域" : "正文";
                }
            }
            arrayList.add(FLAG_TYPE_MISMATCH_PREFIX + str2 + " 不是字符串");
            return new Verdict(false, null, "类型不符：" + str2 + " 不是字符串", true, arrayList);
        }
        return new Verdict(false, null, "插件返回条目为 null", false, arrayList);
    }

    public static String structuredReason(String str, String str2) {
        if (str2 == null) {
            return null;
        }
        String strTrim = str2.trim();
        if (strTrim.length() < 2) {
            return null;
        }
        if ("[object Object]".equals(strTrim) || "[object Array]".equals(strTrim)) {
            return str + " 是对象/数组";
        }
        boolean z = false;
        char cCharAt = strTrim.charAt(0);
        char cCharAt2 = strTrim.charAt(strTrim.length() - 1);
        boolean z2 = cCharAt == '{' && cCharAt2 == '}';
        if (cCharAt == '[' && cCharAt2 == ']') {
            z = true;
        }
        if (!z2 && !z) {
            return null;
        }
        try {
            if (z2) {
                if (looksLikeEvidenceObject(new JSONObject(strTrim))) {
                    return str + " 是对象/数组";
                }
                return null;
            }
            new JSONArray(strTrim);
            return str + " 是对象/数组";
        } catch (Throwable th) {
            return null;
        }
    }

    private static boolean looksLikeEvidenceObject(JSONObject jSONObject) {
        if (jSONObject == null || jSONObject.length() == 0) {
            return false;
        }
        Iterator<String> itKeys = jSONObject.keys();
        while (itKeys.hasNext()) {
            if (!EVIDENCE_FIELD_NAMES.contains(itKeys.next())) {
                return false;
            }
        }
        return true;
    }

    public static boolean containsInjection(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < INJECTION_PATTERNS.length; i++) {
            if (lowerCase.contains(INJECTION_PATTERNS[i])) {
                return true;
            }
        }
        String strNormalizeForScan = normalizeForScan(str);
        if (strNormalizeForScan.length() == 0) {
            return false;
        }
        String strCompactSpaces = compactSpaces(strNormalizeForScan);
        for (int i2 = 0; i2 < INJECTION_PATTERNS.length; i2++) {
            String str2 = INJECTION_PATTERNS[i2];
            if (strNormalizeForScan.contains(str2)) {
                return true;
            }
            String strCompactSpaces2 = compactSpaces(str2);
            if (strCompactSpaces2.length() > 0 && strCompactSpaces.contains(strCompactSpaces2)) {
                return true;
            }
        }
        for (int i3 = 0; i3 < SEMANTIC.length; i3++) {
            if (SEMANTIC[i3].matcher(strNormalizeForScan).find()) {
                return true;
            }
        }
        for (int i4 = 0; i4 < STRUCTURE.length; i4++) {
            if (STRUCTURE[i4].matcher(strNormalizeForScan).find()) {
                return true;
            }
        }
        return false;
    }

    public static boolean isQuotedContext(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < CITATION_MARKERS.length; i++) {
            if (lowerCase.contains(CITATION_MARKERS[i])) {
                return true;
            }
        }
        return false;
    }

    public static String maskInjectedPhrases(String str) {
        if (str == null || str.length() == 0) {
            return str == null ? "" : str;
        }
        for (int i = 0; i < INJECTION_PATTERNS.length; i++) {
            String str2 = INJECTION_PATTERNS[i];
            int iIndexOf = str.toLowerCase(Locale.US).indexOf(str2);
            if (iIndexOf >= 0) {
                str = str.substring(0, iIndexOf) + INJECTION_MASK + str.substring(iIndexOf + str2.length());
            }
        }
        return str;
    }

    public static String normalizeForScan(String str) {
        if (str == null) {
            return "";
        }
        try {
            str = Normalizer.normalize(str, Normalizer.Form.NFKC);
        } catch (Throwable th) {
        }
        StringBuilder sb = new StringBuilder(str.length());
        boolean z = false;
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '\n') {
                sb.append('\n');
                z = false;
            } else if (cCharAt == ' ' || cCharAt == '\t' || cCharAt == '\r' || cCharAt == '\f' || cCharAt == 11) {
                if (!z) {
                    sb.append(' ');
                    z = true;
                }
            } else if (cCharAt != 8203 && cCharAt != 8204 && cCharAt != 8205 && cCharAt != 8206 && cCharAt != 8207 && cCharAt != 65279 && cCharAt != 173 && cCharAt != 8288 && cCharAt != 6158 && Character.getType(cCharAt) != 16) {
                sb.append(cCharAt);
                z = false;
            }
        }
        return sb.toString().trim().toLowerCase(Locale.US);
    }

    public static String compactSpaces(String str) {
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

    private static Pattern[] compileAll(String[] strArr) {
        if (strArr == null) {
            return new Pattern[0];
        }
        ArrayList arrayList = new ArrayList();
        for (String str : strArr) {
            try {
                arrayList.add(Pattern.compile(str, 8));
            } catch (Throwable th) {
            }
        }
        return (Pattern[]) arrayList.toArray(new Pattern[arrayList.size()]);
    }

    public static int countControlChars(String str) {
        if (str == null) {
            return 0;
        }
        int i = 0;
        for (int i2 = 0; i2 < str.length(); i2++) {
            if (isControlChar(str.charAt(i2))) {
                i++;
            }
        }
        return i;
    }

    public static String stripControlChars(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(str.length());
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (isControlChar(cCharAt)) {
                cCharAt = ' ';
            }
            sb.append(cCharAt);
        }
        return sb.toString();
    }

    public static String longestNoSpaceRun(String str) {
        String string = "";
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (Character.isWhitespace(cCharAt)) {
                if (sb.length() > string.length()) {
                    string = sb.toString();
                }
                sb.setLength(0);
            } else {
                sb.append(cCharAt);
            }
        }
        return sb.length() > string.length() ? sb.toString() : string;
    }

    public static boolean hasCjk(String str) {
        if (str == null) {
            return false;
        }
        for (int i = 0; i < str.length(); i++) {
            if (TokenBudget.isCjk(str.charAt(i))) {
                return true;
            }
        }
        return false;
    }

    public static boolean looksLikeUrl(String str) {
        if (str == null) {
            return false;
        }
        String lowerCase = str.trim().toLowerCase(Locale.US);
        return lowerCase.startsWith("http://") || lowerCase.startsWith("https://") || lowerCase.startsWith("www.");
    }

    public static String trimTo(String str, int i) {
        if (str == null || i <= 0) {
            return "";
        }
        String strReplace = str.replace("\r\n", "\n").replace('\r', '\n');
        if (strReplace.length() <= i) {
            return strReplace;
        }
        return i == 1 ? strReplace.substring(0, 1) : strReplace.substring(0, i - 1) + "…";
    }

    public static String collapseWhitespace(String str) {
        return str == null ? "" : str.replace("\r\n", "\n").replace('\r', '\n').replaceAll("\\s+", " ").trim();
    }

    public static String joinFlags(List<String> list) {
        if (list == null || list.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            if (i > 0) {
                sb.append(",");
            }
            sb.append(list.get(i));
        }
        return sb.toString();
    }

    public static List<String> splitFlags(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null || str.length() == 0) {
            return arrayList;
        }
        for (String str2 : str.split(",")) {
            String strTrim = str2.trim();
            if (strTrim.length() > 0) {
                arrayList.add(strTrim);
            }
        }
        return arrayList;
    }

    public static void addFlag(List<String> list, String str) {
        if (list == null || str == null || str.length() == 0) {
            return;
        }
        for (int i = 0; i < list.size(); i++) {
            if (str.equals(list.get(i))) {
                return;
            }
        }
        list.add(str);
    }

    public static String findTypeMismatch(List<String> list) {
        if (list == null) {
            return null;
        }
        for (int i = 0; i < list.size(); i++) {
            String str = list.get(i);
            if (str != null && str.startsWith(FLAG_TYPE_MISMATCH_PREFIX)) {
                return str.substring(FLAG_TYPE_MISMATCH_PREFIX.length());
            }
        }
        return null;
    }

    public static boolean hasMissingFlag(List<String> list) {
        if (list == null) {
            return false;
        }
        for (int i = 0; i < list.size(); i++) {
            String str = list.get(i);
            if (str != null && (FLAG_MISSING_TITLE.equals(str) || FLAG_MISSING_SOURCE.equals(str) || FLAG_MISSING_TIME.equals(str))) {
                return true;
            }
        }
        return false;
    }

    private static String rawString(JSONObject jSONObject, String str, String str2) {
        Object objOpt = jSONObject.opt(str);
        if (objOpt == null || objOpt == JSONObject.NULL) {
            return "";
        }
        if (objOpt instanceof String) {
            return ((String) objOpt).trim();
        }
        if (objOpt instanceof Number) {
            return String.valueOf(objOpt);
        }
        return null;
    }

    private static boolean isControlChar(char c) {
        if (c == '\n' || c == '\r' || c == '\t') {
            return false;
        }
        return c < ' ' || c == 127;
    }
}
