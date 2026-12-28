package com.local.workbench.pipeline;

import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AnswerConsistency {
    public static final String CODE_CITES_WITHOUT_EVIDENCE = "E_ANSWER_CITES_WITHOUT_EVIDENCE";
    public static final String CODE_CONTRADICTS_EVIDENCE = "E_ANSWER_CONTRADICTS_EVIDENCE";
    public static final String CODE_NO_CITATION = "E_ANSWER_NO_CITATION";
    public static final String CODE_OK = "OK";

    public static final class Verdict {
        public final String code;
        public final boolean ok;
        public final String reason;

        Verdict(boolean z, String str, String str2) {
            this.ok = z;
            this.code = str;
            this.reason = str2;
        }
    }

    private AnswerConsistency() {
    }

    public static Verdict check(String str, EvidencePack evidencePack) {
        String strTrim = str == null ? "" : str.trim();
        boolean z = evidencePack != null && evidencePack.hasEvidence();
        int size = (evidencePack == null || evidencePack.sources == null) ? 0 : evidencePack.sources.size();
        boolean zMentionsNoContent = mentionsNoContent(strTrim);
        boolean zHasCitation = hasCitation(strTrim);
        if (z && zMentionsNoContent) {
            return new Verdict(false, CODE_CONTRADICTS_EVIDENCE, "答案说「没有找到相关内容」，但本次召回了 " + size + " 条资料");
        }
        if (!z && zHasCitation) {
            return new Verdict(false, CODE_CITES_WITHOUT_EVIDENCE, "答案里出现了引用编号，但本次没有任何资料");
        }
        if (z && !zHasCitation) {
            return new Verdict(true, CODE_NO_CITATION, "有 " + size + " 条资料，但答案没有引用编号（弱一致）");
        }
        return new Verdict(true, "OK", "");
    }

    public static boolean mentionsNoContent(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        if (strTrim.contains(PromptBuilder.NO_EVIDENCE_TEXT)) {
            return true;
        }
        if (strTrim.length() > 160) {
            return false;
        }
        return strTrim.contains("未提及") || strTrim.contains("未涉及") || strTrim.contains("没有找到相关") || strTrim.contains("无法依据") || strTrim.contains("资料里没有");
    }

    public static boolean hasCitation(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        for (int i = 0; i + 2 < strTrim.length(); i++) {
            if (strTrim.charAt(i) == '[') {
                int i2 = i + 1;
                int i3 = i2;
                while (i3 < strTrim.length() && strTrim.charAt(i3) >= '0' && strTrim.charAt(i3) <= '9') {
                    i3++;
                }
                if (i3 > i2 && i3 < strTrim.length() && strTrim.charAt(i3) == ']') {
                    return true;
                }
            }
        }
        return false;
    }

    public static String evidenceListText(EvidencePack evidencePack) {
        if (evidencePack == null || evidencePack.sources == null || evidencePack.sources.isEmpty()) {
            return "本机资料里没有相关记录。";
        }
        List<Evidence> list = evidencePack.sources;
        StringBuilder sb = new StringBuilder();
        sb.append("本机资料里有 ").append(list.size()).append(" 条相关记录，先直接列给你：\n");
        for (int i = 0; i < list.size(); i++) {
            Evidence evidence = list.get(i);
            if (evidence != null) {
                sb.append(i + 1).append(". 《").append((evidence.title == null || evidence.title.length() == 0) ? "标题未知" : evidence.title).append("》");
                if (evidence.ref != null && evidence.ref.length() > 0) {
                    sb.append(" · ").append(evidence.ref);
                }
                if (evidence.hasTime()) {
                    sb.append(" · ").append(PromptBuilder.timeLabelOf(evidence));
                }
                sb.append("\n");
            }
        }
        sb.append("（本机模型这次没能给出与资料一致的总结，所以直接把资料列出来。）");
        return sb.toString();
    }
}
