package com.local.workbench.pipeline;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class TokenBudget {
    public static final int CTX = 4096;
    public static final int EVIDENCE_ITEM_MAX_CHARS = 300;
    public static final int EVIDENCE_MAX_CHARS = 1200;
    public static final int HISTORY_ITEM_MAX_CHARS = 300;
    public static final int HISTORY_MAX_CHARS = 600;
    public static final int HISTORY_MAX_TURNS = 3;
    public static final int QUESTION_MAX_CHARS = 300;
    public static final int SAFETY_TOKENS = 256;

    private TokenBudget() {
    }

    public static int estimateTokens(String str) {
        if (str == null || str.length() == 0) {
            return 8;
        }
        int i = 0;
        int i2 = 0;
        for (int i3 = 0; i3 < str.length(); i3++) {
            if (isCjk(str.charAt(i3))) {
                i++;
            } else {
                i2++;
            }
        }
        int iRound = ((int) Math.round(((double) i) + (((double) i2) / 3.5d))) + 8;
        if (iRound < 1) {
            return 1;
        }
        return iRound;
    }

    public static boolean isCjk(char c) {
        return (c >= 19968 && c <= 40959) || (c >= 13312 && c <= 19903) || ((c >= 12288 && c <= 12351) || (c >= 65280 && c <= 65519));
    }

    public static String fitTokens(String str, int i) {
        int iFloor;
        if (str == null || str.length() == 0 || i <= 0) {
            return "";
        }
        double d = i - 8;
        double d2 = d * 3.5d;
        int iFloor2 = (int) Math.floor(d2);
        int i2 = 0;
        for (int i3 = 0; i3 < str.length(); i3++) {
            if (isCjk(str.charAt(i3))) {
                i2++;
            }
        }
        int length = str.length() - i2;
        if (i2 > 0) {
            iFloor = (int) Math.floor(d - (((double) length) / 3.5d));
        } else {
            iFloor = (int) Math.floor(d2);
        }
        if (iFloor <= 0) {
            return "";
        }
        if (iFloor2 <= 0 || iFloor <= iFloor2) {
            iFloor2 = iFloor;
        }
        if (str.length() <= iFloor2) {
            return str;
        }
        return iFloor2 == 1 ? str.substring(0, 1) : str.substring(0, iFloor2 - 1) + "…";
    }

    public static int remaining(int i, int i2, int i3) {
        int i4 = ((i - i2) - 256) - i3;
        if (i4 < 0) {
            return 0;
        }
        return i4;
    }
}
