package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class EvidenceExtractor {
    public static final double DEDUP_JACCARD = 0.8d;
    public static final int DEFAULT_MAX_SENTENCES = 4;
    public static final int IDEAL_MAX_CHARS = 90;
    public static final int IDEAL_MIN_CHARS = 10;
    public static final int MAX_SENTENCES = 5;
    public static final double MIN_SCORE = 0.12d;
    public static final int MIN_SENTENCES = 3;
    public static final int MIN_SENTENCE_CHARS = 6;
    private static final double POS_DECAY = 0.5d;
    public static final double W_CHUNK = 0.2d;
    public static final double W_KEYWORD = 0.45d;
    public static final double W_OVERLAP = 0.25d;
    public static final double W_POSITION = 0.1d;
    private static final Set<String> STOP_WORDS = new HashSet(Arrays.asList("的", "了", "吗", "呢", "吧", "啊", "呀", "哦", "嗯", "是", "在", "有", "和", "与", "及", "也", "就", "都", "还", "很", "更", "我", "你", "他", "她", "它", "这", "那", "之", "其", "于", "以", "为", "对", "从", "到", "并", "且", "但", "或", "等", "个", "些", "样", "把", "被", "让", "给", "请", "帮", "告诉", "介绍", "一下", "什么", "怎么", "哪些", "哪个", "有没有", "是否", "可以", "应该", "需要", "因为", "所以", "如果", "但是", "而且", "对于", "关于", "一个", "总结", "概括", "归纳", "综上", "总之", "首先", "其次", "最后", "根据", "按照", "通过", "进行", "已经", "还有", "这些", "那些", "我们", "你们", "他们", "下面", "如下", "以下", "原文", "摘录", "直接", "本机", "资料", "相关", "内容", "整理", "要点", "列出", "来自", "依据", "引用", "本条", "这条", "该", "其", "并", "及", "简要", "详细", "回答", "答案", "如下", "所示", "说明", "介绍", "信息", "核心", "关键", "要点", "问题", "三个", "两点", "几点", "如下", "所示", "综上", "如下", "首先", "其次", "最后", "上所", "所述", "一句", "以此", "据此", "由此", "其中", "因此", "所以", "如果", "可以", "能够", "the", "a", "an", "of", "to", "and", "or", "in", "on", "for", "is", "are", "was", "were", "what", "which", "who", "how", "why", "do", "does", "did", "can", "could", "with", "about", "please", "tell", "summarize", "summary", "introduce"));
    private static final Set<String> FUNCTION_CHARS = new HashSet(Arrays.asList("的", "了", "吗", "呢", "吧", "啊", "呀", "是", "在", "和", "与", "及", "也", "就", "都", "还", "很", "更", "我", "你", "他", "她", "它", "这", "那", "之", "其", "于", "以", "为", "对", "从", "到", "并", "且", "但", "或", "等", "个", "些", "样", "把", "被", "让", "给", "请", "帮", "把", "被", "要", "会", "能", "可", "上", "下", "中", "个", "有", "无"));

    private EvidenceExtractor() {
    }

    public static final class Sentence {
        public final String chunkId;
        public final int citation;
        public final int orderInSource;
        public final double score;
        public final String sourceId;
        public final int sourceOrder;
        public final String text;
        public final String title;

        Sentence(String str, int i, String str2, String str3, String str4, double d, int i2, int i3) {
            this.text = str;
            this.citation = i;
            this.chunkId = str2;
            this.sourceId = str3;
            this.title = str4;
            this.score = d;
            this.sourceOrder = i2;
            this.orderInSource = i3;
        }

        public String toString() {
            return "[" + this.citation + "] " + this.text;
        }
    }

    public static final class Result {
        private final String question;
        private final List<Sentence> sentences;

        Result(List<Sentence> list, String str) {
            this.sentences = Collections.unmodifiableList(list == null ? new ArrayList() : new ArrayList(list));
            this.question = str == null ? "" : str;
        }

        public List<Sentence> sentences() {
            return this.sentences;
        }

        public boolean isEmpty() {
            return this.sentences.isEmpty();
        }

        public int size() {
            return this.sentences.size();
        }

        public String toText() {
            if (this.sentences.isEmpty()) {
                return "本机资料里没有找到可以直接引用的原句。";
            }
            StringBuilder sb = new StringBuilder();
            sb.append("根据本机资料，下面直接摘录原文：\n\n");
            int i = 0;
            while (i < this.sentences.size()) {
                Sentence sentence = this.sentences.get(i);
                i++;
                sb.append(i).append(". ").append(sentence.text).append(" [").append(sentence.citation).append("]\n");
            }
            sb.append("\n（以上均为本机资料中的原句，未做改写。）");
            return sb.toString();
        }
    }

    public static Result extract(EvidencePack evidencePack, int i) {
        boolean z;
        int i2;
        EvidencePack evidencePack2 = evidencePack;
        if (evidencePack2 == null || evidencePack2.sources == null || evidencePack2.sources.isEmpty()) {
            return new Result(new ArrayList(), "");
        }
        int i3 = i <= 0 ? 4 : i;
        if (i3 > 5) {
            i3 = 5;
        }
        String str = evidencePack2.question == null ? "" : evidencePack2.question;
        Set<String> setContentTokens = contentTokens(str);
        ArrayList arrayList = new ArrayList();
        int i4 = 0;
        while (i4 < evidencePack2.sources.size()) {
            Evidence evidence = evidencePack2.sources.get(i4);
            if (evidence != null) {
                String str2 = evidence.text == null ? "" : evidence.text;
                if (str2.trim().length() != 0) {
                    int i5 = 0;
                    for (List<String> listSplitSentences = splitSentences(str2); i5 < listSplitSentences.size(); listSplitSentences = listSplitSentences) {
                        String str3 = listSplitSentences.get(i5);
                        Set<String> setContentTokens2 = contentTokens(str3);
                        Iterator<String> it = setContentTokens.iterator();
                        int i6 = 0;
                        while (it.hasNext()) {
                            if (setContentTokens2.contains(it.next())) {
                                i6++;
                            }
                        }
                        if (i6 == 0) {
                            i2 = i5;
                        } else {
                            double dScore = score(setContentTokens, setContentTokens2, i5, evidence.score);
                            if (dScore < 0.12d) {
                                i2 = i5;
                            } else {
                                i2 = i5;
                                arrayList.add(new Sentence(str3, i4 + 1, evidence.id, evidence.sourceId, evidence.title, dScore, i4, i2));
                            }
                        }
                        i5 = i2 + 1;
                        evidence = evidence;
                        i4 = i4;
                    }
                }
            }
            i4++;
            evidencePack2 = evidencePack;
        }
        if (arrayList.isEmpty()) {
            return new Result(new ArrayList(), str);
        }
        Collections.sort(arrayList, new Comparator<Sentence>() { // from class: com.local.workbench.pipeline.EvidenceExtractor.1
            @Override // java.util.Comparator
            public int compare(Sentence sentence, Sentence sentence2) {
                if (sentence.score > sentence2.score) {
                    return -1;
                }
                if (sentence.score < sentence2.score) {
                    return 1;
                }
                return sentence.sourceOrder != sentence2.sourceOrder ? sentence.sourceOrder - sentence2.sourceOrder : sentence.orderInSource - sentence2.orderInSource;
            }
        });
        ArrayList arrayList2 = new ArrayList();
        ArrayList arrayList3 = new ArrayList();
        for (int i7 = 0; i7 < arrayList.size() && arrayList2.size() < i3; i7++) {
            Sentence sentence = (Sentence) arrayList.get(i7);
            Set<String> setContentTokens3 = contentTokens(sentence.text);
            int i8 = 0;
            while (true) {
                if (i8 >= arrayList3.size()) {
                    z = false;
                    break;
                }
                if (jaccard(setContentTokens3, (Set) arrayList3.get(i8)) >= 0.8d) {
                    z = true;
                    break;
                }
                i8++;
            }
            if (!z) {
                arrayList2.add(sentence);
                arrayList3.add(setContentTokens3);
            }
        }
        Collections.sort(arrayList2, new Comparator<Sentence>() { // from class: com.local.workbench.pipeline.EvidenceExtractor.2
            @Override // java.util.Comparator
            public int compare(Sentence sentence2, Sentence sentence3) {
                return sentence2.sourceOrder != sentence3.sourceOrder ? sentence2.sourceOrder - sentence3.sourceOrder : sentence2.orderInSource - sentence3.orderInSource;
            }
        });
        return new Result(arrayList2, str);
    }

    public static Result extract(EvidencePack evidencePack) {
        return extract(evidencePack, 4);
    }

    static double score(Set<String> set, Set<String> set2, int i, double d) {
        double size;
        if (set.isEmpty()) {
            size = 0.0d;
        } else {
            Iterator<String> it = set.iterator();
            int i2 = 0;
            while (it.hasNext()) {
                if (set2.contains(it.next())) {
                    i2++;
                }
            }
            size = ((double) i2) / ((double) set.size());
        }
        double dJaccard = jaccard(set, set2);
        double d2 = 1.0d / ((((double) i) * 0.5d) + 1.0d);
        if (d < 0.0d) {
            d = 0.0d;
        }
        return ((size * 0.45d) + (dJaccard * 0.25d) + (d2 * 0.1d) + ((d <= 1.0d ? d : 1.0d) * 0.2d)) * lengthFactor(set2);
    }

    static double lengthFactor(Set<String> set) {
        Iterator<String> it = set.iterator();
        int length = 0;
        while (it.hasNext()) {
            length += it.next().length();
        }
        if (length <= 0) {
            return 0.2d;
        }
        if (length < 10) {
            return Math.max(0.3d, ((double) length) / 10.0d);
        }
        if (length > 90) {
            return Math.max(0.4d, 90.0d / ((double) length));
        }
        return 1.0d;
    }

    static double jaccard(Set<String> set, Set<String> set2) {
        if (set == null || set2 == null || set.isEmpty() || set2.isEmpty()) {
            return 0.0d;
        }
        Iterator<String> it = set.iterator();
        int i = 0;
        while (it.hasNext()) {
            if (set2.contains(it.next())) {
                i++;
            }
        }
        int size = (set.size() + set2.size()) - i;
        if (size <= 0) {
            return 0.0d;
        }
        return ((double) i) / ((double) size);
    }

    public static List<String> splitSentences(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '\n' || cCharAt == '\r') {
                flush(sb, arrayList);
            } else {
                sb.append(cCharAt);
                if (cCharAt == 12290 || cCharAt == 65281 || cCharAt == 65311 || cCharAt == '!' || cCharAt == '?' || cCharAt == 65307 || cCharAt == ';' || cCharAt == 8230 || cCharAt == 8230) {
                    flush(sb, arrayList);
                }
            }
        }
        flush(sb, arrayList);
        return arrayList;
    }

    private static void flush(StringBuilder sb, List<String> list) {
        if (sb.length() == 0) {
            return;
        }
        String strTrim = sb.toString().trim();
        sb.setLength(0);
        if (strTrim.length() < 6) {
            return;
        }
        list.add(strTrim);
    }

    public static Set<String> tokens(String str) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        if (str == null) {
            return linkedHashSet;
        }
        String lowerCase = str.toLowerCase();
        int i = 0;
        while (i < lowerCase.length()) {
            char cCharAt = lowerCase.charAt(i);
            if (isCjk(cCharAt)) {
                int i2 = i;
                while (i2 < lowerCase.length() && isCjk(lowerCase.charAt(i2))) {
                    i2++;
                }
                if (i2 - i != 1) {
                    while (true) {
                        int i3 = i + 1;
                        if (i3 >= i2) {
                            break;
                        }
                        linkedHashSet.add(lowerCase.substring(i, i + 2));
                        i = i3;
                    }
                } else {
                    linkedHashSet.add(String.valueOf(cCharAt));
                }
                i = i2;
            } else if (isWordChar(cCharAt)) {
                int i4 = i;
                while (i4 < lowerCase.length() && isWordChar(lowerCase.charAt(i4))) {
                    i4++;
                }
                linkedHashSet.add(lowerCase.substring(i, i4));
                i = i4;
            } else {
                i++;
            }
        }
        return linkedHashSet;
    }

    public static Set<String> contentTokens(String str) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        for (String str2 : tokens(str)) {
            if (str2 != null && str2.length() != 0 && !STOP_WORDS.contains(str2)) {
                if (str2.length() == 1) {
                    if (!FUNCTION_CHARS.contains(str2)) {
                        linkedHashSet.add(str2);
                    }
                } else if (!isCjk(str2.charAt(0)) || str2.length() != 2 || !FUNCTION_CHARS.contains(str2.substring(0, 1)) || !FUNCTION_CHARS.contains(str2.substring(1, 2))) {
                    linkedHashSet.add(str2);
                }
            }
        }
        return linkedHashSet;
    }

    private static boolean isCjk(char c) {
        return (c >= 19968 && c <= 40869) || (c >= 13312 && c <= 19903);
    }

    private static boolean isWordChar(char c) {
        return (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
    }

    public static Set<String> looseTokens(String str) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        if (str == null) {
            return linkedHashSet;
        }
        String lowerCase = str.toLowerCase();
        int i = 0;
        int i2 = 0;
        while (i2 < lowerCase.length()) {
            if (isWordChar(lowerCase.charAt(i2))) {
                int i3 = i2;
                while (i3 < lowerCase.length() && isWordChar(lowerCase.charAt(i3))) {
                    i3++;
                }
                linkedHashSet.add(lowerCase.substring(i2, i3));
                i2 = i3;
            } else {
                i2++;
            }
        }
        StringBuilder sb = new StringBuilder();
        for (int i4 = 0; i4 < lowerCase.length(); i4++) {
            char cCharAt = lowerCase.charAt(i4);
            if (isCjk(cCharAt)) {
                sb.append(cCharAt);
            }
        }
        String string = sb.toString();
        for (int i5 = 0; i5 < string.length(); i5++) {
            linkedHashSet.add(String.valueOf(string.charAt(i5)));
        }
        while (true) {
            int i6 = i + 1;
            if (i6 < string.length()) {
                linkedHashSet.add(string.substring(i, i + 2));
                i = i6;
            } else {
                return linkedHashSet;
            }
        }
    }
}
