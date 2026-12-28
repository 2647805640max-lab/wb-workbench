package com.local.workbench.pipeline;

import com.local.workbench.core.CoreApi;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class AnswerPolicy {
    public static final int MAX_ANSWER_TOKENS = 320;
    public static final int MIN_ANSWER_TOKENS = 96;
    public static final String NO_EVIDENCE_TEXT = "本机资料里没有找到相关内容，所以不猜。\n你可以试试：\n1. 先去「知识库」导入笔记或重建索引，再问一次；\n2. 想看新闻，打开「新闻」页点「刷新」抓取一轮；\n3. 需要通用回答，打开「深度思考」把问题交给云端模型。";
    public static final String NO_NEWS_TEXT = "本机没有抓到可用于回答的新闻条目，所以不编。\n你可以试试：\n1. 打开「新闻」页点一次「刷新」，等抓完再问；\n2. 确认「插件」里的 news 插件已安装并运行（新闻存在它的自建表里）；\n3. 需要通用回答，打开「深度思考」把问题交给云端模型。";
    public static final double TEMP_CHAT = 0.5d;
    public static final double TEMP_GROUNDED = 0.2d;
    private static final String[] NEWS_INTENT_WORDS = {"新闻", "资讯", "头条", "热点", "快讯", "简报", "要闻", "时事", "动态", "最新消息", "最近发生", "今天发生", "今日发生"};
    private static final String[] SUMMARY_INTENT_WORDS = {"总结", "概括", "梳理", "汇总", "提炼", "归纳", "简述", "摘要"};

    private AnswerPolicy() {
    }

    public static int answerTokenBudget(int i, int i2) {
        int i3 = (i / 8) + CoreApi.MAX_DOC_ID;
        if (i2 > 40) {
            i3 += 32;
        }
        if (i3 < 96) {
            i3 = 96;
        }
        if (i3 > 320) {
            return MAX_ANSWER_TOKENS;
        }
        return i3;
    }

    public static double temperature(String str) {
        return "chat".equals(str) ? 0.5d : 0.2d;
    }

    public static String noEvidenceReply(String str) {
        return isNewsQuestion(str) ? NO_NEWS_TEXT : "本机资料里没有找到相关内容，所以不猜。\n你可以试试：\n1. 先去「知识库」导入笔记或重建索引，再问一次；\n2. 想看新闻，打开「新闻」页点「刷新」抓取一轮；\n3. 需要通用回答，打开「深度思考」把问题交给云端模型。";
    }

    public static String emptyOutputReply(String str, String str2) {
        StringBuilder sb = new StringBuilder();
        if ("chat".equals(str2)) {
            sb.append("本机模型这次没有给出内容（不是你的问题，是本机模型没开口）。\n");
        } else if (isNewsQuestion(str)) {
            sb.append("本机模型这次没有给出内容：新闻条目已经在本机，但没有总结出来。\n");
        } else {
            sb.append("本机模型这次没有给出内容（本机资料已在，但没有总结出来）。\n");
        }
        sb.append("你可以试试：\n");
        sb.append("1. 点「重新生成」重试一次；\n");
        sb.append("2. 把问题写短一点（例如只问「今天的新闻」）；\n");
        sb.append("3. 需要稳定的长回答，打开「深度思考」把问题交给云端模型。");
        return sb.toString();
    }

    public static boolean isNewsQuestion(String str) {
        if (str == null) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < NEWS_INTENT_WORDS.length; i++) {
            if (lowerCase.contains(NEWS_INTENT_WORDS[i])) {
                return true;
            }
        }
        return false;
    }

    public static boolean isSummaryQuestion(String str) {
        if (str == null) {
            return false;
        }
        String lowerCase = str.toLowerCase(Locale.US);
        for (int i = 0; i < SUMMARY_INTENT_WORDS.length; i++) {
            if (lowerCase.contains(SUMMARY_INTENT_WORDS[i])) {
                return true;
            }
        }
        return false;
    }
}
