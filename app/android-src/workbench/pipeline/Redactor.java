package com.local.workbench.pipeline;

import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Redactor {
    public static final String MASK = "［已脱敏］";
    public static final String PH_EMAIL = "[Email]";
    public static final String PH_IDCARD = "[IdCard]";
    public static final String PH_MONEY = "[Money]";
    public static final String PH_NAME = "[Name]";
    public static final String PH_PHONE = "[Phone]";
    private static final Rule[] RULES = {new Rule("\\bsk-[A-Za-z0-9_\\-]{8,}", 0, 0), new Rule("(?i)\\bbearer\\s+[A-Za-z0-9._\\-]{12,}", 0, 0), new Rule("(?i)([\"']?(?:\\b(?:api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|auth[_-]?token|session[_-]?key|client[_-]?secret|secret|password|passwd|pwd|passphrase|token)|密码|口令|密钥|令牌)[\"']?\\s*[:=：]\\s*)([\"']?)([^\\s\"',;，；]+)\\2", 1, 2), new Rule("(?i)((?:\\b(?:account|acct|account[_-]?no|accountnumber)\\b|账号|帐号|账户|卡号)\\s*[:：=]?\\s*)(\\d{6,})", 1, 0), new Rule("\\b\\d{16,}\\b", 0, 0)};
    public static final String[] OUTBOUND_RULES = {"email → [Email]", "身份证（18 位，末位可为 X）→ [IdCard]", "手机号（11 位，1 开头且第二位 3–9）→ [Phone]", "金额（数字 + 元 / ¥ / ￥ / $）→ [Money]", "中文姓名（跟在「姓名/名字是/我叫/我是/叫做」之后的 2–3 个汉字）→ [Name]", "密钥 / Bearer / api_key=值 / 16 位以上数字 → ［已脱敏］（复用 redact）", "上下文感知的凭据（键=值 / 键：值，值再短也脱敏）→ ［已脱敏］（复用 redact）", "上下文感知的账号（账号 / account / 卡号 + 6 位以上数字）→ ［已脱敏］（复用 redact）"};
    private static final Pattern P_EMAIL = Pattern.compile("[A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,}");
    private static final Pattern P_IDCARD = Pattern.compile("(?<![0-9])[0-9]{17}[0-9Xx](?![0-9])");
    private static final Pattern P_PHONE = Pattern.compile("(?<![0-9])1[3-9][0-9]{9}(?![0-9])");
    private static final Pattern P_MONEY = Pattern.compile("(?:[¥￥$]\\s*[0-9]+(?:\\.[0-9]+)?|[0-9]+(?:\\.[0-9]+)?\\s*(?:元|块钱))");
    private static final String[] NAME_KEYWORDS = {"姓名", "名字是", "我叫", "我是", "叫做", "名字叫"};
    private static final Set<String> NAME_STOPWORDS = new HashSet(Arrays.asList("学生", "老师", "医生", "律师", "工程师", "程序员", "一个人", "中国人", "你好", "您好", "本地", "本机", "用户", "客服", "同事", "朋友", "家人"));

    private static final class Rule {
        final int keepGroup;
        final Pattern pattern;
        final int quoteGroup;

        Rule(String str, int i, int i2) {
            this.pattern = Pattern.compile(str);
            this.keepGroup = i;
            this.quoteGroup = i2;
        }
    }

    private Redactor() {
    }

    public static String redact(String str) {
        if (str == null || str.length() == 0) {
            return str == null ? "" : str;
        }
        for (int i = 0; i < RULES.length; i++) {
            Rule rule = RULES[i];
            Matcher matcher = rule.pattern.matcher(str);
            StringBuffer stringBuffer = new StringBuffer();
            boolean z = false;
            while (matcher.find()) {
                matcher.appendReplacement(stringBuffer, Matcher.quoteReplacement(replacementOf(rule, matcher)));
                z = true;
            }
            if (z) {
                matcher.appendTail(stringBuffer);
                str = stringBuffer.toString();
            }
        }
        return str;
    }

    private static String replacementOf(Rule rule, Matcher matcher) {
        String strGroup;
        if (rule.keepGroup <= 0 || matcher.groupCount() < rule.keepGroup) {
            return MASK;
        }
        String strGroup2 = matcher.group(rule.keepGroup);
        StringBuilder sb = new StringBuilder();
        String str = "";
        if (strGroup2 == null) {
            strGroup2 = "";
        }
        sb.append(strGroup2);
        if (rule.quoteGroup > 0 && matcher.groupCount() >= rule.quoteGroup && (strGroup = matcher.group(rule.quoteGroup)) != null && strGroup.length() > 0) {
            str = strGroup;
        }
        sb.append(str).append(MASK).append(str);
        return sb.toString();
    }

    public static final class Mask {
        public final Map<String, String> placeholders;
        public final String text;

        Mask(String str, Map<String, String> map) {
            Map<String, String> mapUnmodifiableMap;
            this.text = str == null ? "" : str;
            if (map == null) {
                mapUnmodifiableMap = Collections.emptyMap();
            } else {
                mapUnmodifiableMap = Collections.unmodifiableMap(map);
            }
            this.placeholders = mapUnmodifiableMap;
        }

        public boolean isEmpty() {
            return this.placeholders.isEmpty();
        }

        public int size() {
            return this.placeholders.size();
        }

        public static Mask merge(Mask mask, Mask mask2) {
            if (mask == null) {
                return mask2 == null ? new Mask("", null) : mask2;
            }
            if (mask2 == null) {
                return mask;
            }
            LinkedHashMap linkedHashMap = new LinkedHashMap();
            linkedHashMap.putAll(mask.placeholders);
            linkedHashMap.putAll(mask2.placeholders);
            return new Mask(mask.text, linkedHashMap);
        }
    }

    public static Mask maskOutbound(String str) {
        if (str == null || str.length() == 0) {
            if (str == null) {
                str = "";
            }
            return new Mask(str, null);
        }
        LinkedHashMap linkedHashMap = new LinkedHashMap();
        return new Mask(redact(maskNames(replaceAll(replaceAll(replaceAll(replaceAll(str, P_EMAIL, PH_EMAIL, linkedHashMap), P_IDCARD, PH_IDCARD, linkedHashMap), P_PHONE, PH_PHONE, linkedHashMap), P_MONEY, PH_MONEY, linkedHashMap), linkedHashMap)), linkedHashMap);
    }

    public static String restore(String str, Mask mask) {
        if (str == null) {
            return "";
        }
        if (mask == null || mask.placeholders.isEmpty()) {
            return str;
        }
        ArrayList arrayList = new ArrayList(mask.placeholders.keySet());
        Collections.sort(arrayList, new Comparator<String>() { // from class: com.local.workbench.pipeline.Redactor.1
            @Override // java.util.Comparator
            public int compare(String str2, String str3) {
                return str3.length() - str2.length();
            }
        });
        for (int i = 0; i < arrayList.size(); i++) {
            String str2 = (String) arrayList.get(i);
            String str3 = mask.placeholders.get(str2);
            if (str2 != null && str3 != null) {
                str = str.replace(str2, str3);
            }
        }
        return str;
    }

    private static String replaceAll(String str, Pattern pattern, String str2, Map<String, String> map) {
        Matcher matcher = pattern.matcher(str);
        StringBuffer stringBuffer = new StringBuffer();
        boolean z = false;
        while (matcher.find()) {
            matcher.appendReplacement(stringBuffer, Matcher.quoteReplacement(placeholder(map, str2, matcher.group())));
            z = true;
        }
        if (z) {
            matcher.appendTail(stringBuffer);
            return stringBuffer.toString();
        }
        return str;
    }

    private static String placeholder(Map<String, String> map, String str, String str2) {
        for (Map.Entry<String, String> entry : map.entrySet()) {
            if (entry.getValue() != null && entry.getValue().equals(str2)) {
                return entry.getKey();
            }
        }
        int i = 2;
        String str3 = str;
        while (map.containsKey(str3)) {
            str3 = str.substring(0, str.length() - 1) + i + "]";
            i++;
        }
        map.put(str3, str2);
        return str3;
    }

    private static String maskNames(String str, Map<String, String> map) {
        StringBuilder sb = new StringBuilder(str.length());
        int length = str.length();
        int length2 = 0;
        while (length2 < length) {
            int i = -1;
            String str2 = null;
            for (int i2 = 0; i2 < NAME_KEYWORDS.length; i2++) {
                String str3 = NAME_KEYWORDS[i2];
                int iIndexOf = str.indexOf(str3, length2);
                if (iIndexOf >= 0 && (i < 0 || iIndexOf < i || (iIndexOf == i && str3.length() > str2.length()))) {
                    str2 = str3;
                    i = iIndexOf;
                }
            }
            if (i < 0) {
                sb.append(str.substring(length2));
                break;
            }
            sb.append(str.substring(length2, i));
            sb.append(str2);
            length2 = i + str2.length();
            while (length2 < length && (str.charAt(length2) == ' ' || str.charAt(length2) == ':' || str.charAt(length2) == 65306 || str.charAt(length2) == '\t')) {
                sb.append(str.charAt(length2));
                length2++;
            }
            int i3 = 0;
            while (true) {
                int i4 = length2 + i3;
                if (i4 >= length || i3 >= 4 || !isHan(str.charAt(i4))) {
                    break;
                }
                i3++;
            }
            if (i3 >= 2) {
                if (i3 >= 3) {
                    i3 = 3;
                }
                int i5 = i3 + length2;
                String strSubstring = str.substring(length2, i5);
                if (NAME_STOPWORDS.contains(strSubstring)) {
                    sb.append(strSubstring);
                    length2 = i5;
                } else {
                    sb.append(placeholder(map, PH_NAME, strSubstring));
                    length2 = i5;
                }
            }
        }
        return sb.toString();
    }

    private static boolean isHan(char c) {
        return c >= 19968 && c <= 40959;
    }

    public static String checksum(String str) {
        if (str == null || str.length() == 0) {
            return "";
        }
        try {
            byte[] bArrDigest = MessageDigest.getInstance("SHA-256").digest(str.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder(16);
            for (int i = 0; i < 8 && i < bArrDigest.length; i++) {
                int i2 = bArrDigest[i] & 255;
                if (i2 < 16) {
                    sb.append('0');
                }
                sb.append(Integer.toHexString(i2));
            }
            return sb.toString();
        } catch (Throwable th) {
            return "";
        }
    }
}
