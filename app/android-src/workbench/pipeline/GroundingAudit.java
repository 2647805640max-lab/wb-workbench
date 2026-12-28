package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class GroundingAudit {
    public static final String CODE_EMPTY = "E_ANSWER_EMPTY";
    public static final String CODE_NO_EVIDENCE = "E_NO_EVIDENCE_TO_CHECK";
    public static final String CODE_OK = "OK";
    public static final String CODE_UNSUPPORTED = "E_ANSWER_UNSUPPORTED_WORDS";
    public static final int MAX_REPORTED_WORDS = 8;

    public static final class Verdict {
        public final String code;
        public final boolean ok;
        public final String reason;
        public final List<String> unsupported;

        Verdict(boolean z, String str, String str2, List<String> list) {
            this.ok = z;
            this.code = str;
            this.reason = str2;
            this.unsupported = Collections.unmodifiableList(list == null ? new ArrayList() : new ArrayList(list));
        }
    }

    private GroundingAudit() {
    }

    public static Verdict verify(String str, EvidencePack evidencePack) {
        String strStripCitations = stripCitations(str);
        if (strStripCitations == null || strStripCitations.trim().length() == 0) {
            return new Verdict(true, CODE_EMPTY, "答案是空的，没有可核对的内容", null);
        }
        if (evidencePack == null || !evidencePack.hasEvidence()) {
            return new Verdict(true, CODE_NO_EVIDENCE, "本轮没有证据可核对", null);
        }
        Set<String> setEvidenceVocab = evidenceVocab(evidencePack);
        Set<String> setContentTokens = EvidenceExtractor.contentTokens(strStripCitations);
        if (setContentTokens.isEmpty()) {
            return new Verdict(true, "OK", "答案里没有可核对的实词", null);
        }
        ArrayList arrayList = new ArrayList();
        for (String str2 : setContentTokens) {
            if (!setEvidenceVocab.contains(str2) && !isNumeric(str2) && !isNoiseToken(str2)) {
                arrayList.add(str2);
            }
        }
        if (arrayList.isEmpty()) {
            return new Verdict(true, "OK", "", null);
        }
        StringBuilder sb = new StringBuilder();
        sb.append("答案里有本机资料里没有的词：");
        int iMin = Math.min(arrayList.size(), 8);
        for (int i = 0; i < iMin; i++) {
            if (i > 0) {
                sb.append("、");
            }
            sb.append((String) arrayList.get(i));
        }
        if (arrayList.size() > iMin) {
            sb.append(" 等 ").append(arrayList.size()).append(" 个");
        }
        return new Verdict(false, CODE_UNSUPPORTED, sb.toString(), arrayList);
    }

    public static String extractiveFallback(EvidencePack evidencePack) {
        EvidenceExtractor.Result resultExtract = EvidenceExtractor.extract(evidencePack, 4);
        if (resultExtract != null && !resultExtract.isEmpty()) {
            return resultExtract.toText();
        }
        return AnswerConsistency.evidenceListText(evidencePack);
    }

    public static Set<String> evidenceVocab(EvidencePack evidencePack) {
        HashSet hashSet = new HashSet();
        if (evidencePack == null || evidencePack.sources == null) {
            return hashSet;
        }
        for (int i = 0; i < evidencePack.sources.size(); i++) {
            Evidence evidence = evidencePack.sources.get(i);
            if (evidence != null) {
                hashSet.addAll(EvidenceExtractor.looseTokens(evidence.text));
                hashSet.addAll(EvidenceExtractor.looseTokens(evidence.title));
            }
        }
        return hashSet;
    }

    public static String stripCitations(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        int i = 0;
        while (i < str.length()) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '[') {
                int i2 = i + 1;
                int i3 = i2;
                while (i3 < str.length() && str.charAt(i3) >= '0' && str.charAt(i3) <= '9') {
                    i3++;
                }
                if (i3 > i2 && i3 < str.length() && str.charAt(i3) == ']') {
                    i = i3 + 1;
                }
            }
            sb.append(cCharAt);
            i++;
        }
        return sb.toString();
    }

    private static boolean isNumeric(String str) {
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

    private static boolean isNoiseToken(String str) {
        if (str == null || str.length() == 0 || str.length() == 1) {
            return true;
        }
        if (str.length() < 3 && isAsciiWord(str)) {
            return true;
        }
        return false;
    }

    private static boolean isAsciiWord(String str) {
        for (int i = 0; i < str.length(); i++) {
            if (str.charAt(i) > 127) {
                return false;
            }
        }
        return true;
    }
}
