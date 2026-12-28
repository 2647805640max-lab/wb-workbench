package com.local.workbench.stream;

import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class StreamRange {

    public static final class Result {
        public final long end;
        public final boolean partial;
        public final long start;

        Result(long j, long j2, boolean z) {
            this.start = j;
            this.end = j2;
            this.partial = z;
        }

        public long length() {
            return (this.end - this.start) + 1;
        }

        public String toString() {
            return (this.partial ? "206 " : "200 ") + this.start + "-" + this.end;
        }
    }

    private StreamRange() {
    }

    public static Result parse(String str, long j) {
        long j2;
        if (j <= 0) {
            return null;
        }
        if (str == null) {
            return new Result(0L, j - 1, false);
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return new Result(0L, j - 1, false);
        }
        if (!strTrim.regionMatches(true, 0, "bytes=", 0, 6)) {
            return null;
        }
        String strTrim2 = strTrim.substring(6).trim();
        if (strTrim2.indexOf(44) >= 0) {
            strTrim2 = strTrim2.substring(0, strTrim2.indexOf(44)).trim();
        }
        int iIndexOf = strTrim2.indexOf(45);
        if (iIndexOf < 0) {
            return null;
        }
        String strTrim3 = strTrim2.substring(0, iIndexOf).trim();
        String strTrim4 = strTrim2.substring(iIndexOf + 1).trim();
        try {
            if (strTrim3.length() == 0) {
                if (strTrim4.length() == 0) {
                    return null;
                }
                long j3 = Long.parseLong(strTrim4);
                if (j3 <= 0) {
                    return null;
                }
                if (j3 > j) {
                    j3 = j;
                }
                return new Result(j - j3, j - 1, true);
            }
            long j4 = Long.parseLong(strTrim3);
            if (strTrim4.length() == 0) {
                j2 = j - 1;
            } else {
                j2 = Long.parseLong(strTrim4);
            }
            if (j4 < 0 || j4 >= j || j2 < j4) {
                return null;
            }
            long j5 = j - 1;
            return new Result(j4, j2 > j5 ? j5 : j2, true);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    public static String mimeOf(String str) {
        String lowerCase = str == null ? "" : str.toLowerCase(Locale.ROOT);
        if (lowerCase.endsWith(".mp4") || lowerCase.endsWith(".m4v")) {
            return "video/mp4";
        }
        if (lowerCase.endsWith(".mkv")) {
            return "video/x-matroska";
        }
        if (lowerCase.endsWith(".webm")) {
            return "video/webm";
        }
        if (lowerCase.endsWith(".avi")) {
            return "video/x-msvideo";
        }
        if (lowerCase.endsWith(".mov")) {
            return "video/quicktime";
        }
        if (lowerCase.endsWith(".ts")) {
            return "video/mp2t";
        }
        if (lowerCase.endsWith(".flv")) {
            return "video/x-flv";
        }
        if (lowerCase.endsWith(".mp3")) {
            return "audio/mpeg";
        }
        if (lowerCase.endsWith(".m4a")) {
            return "audio/mp4";
        }
        if (lowerCase.endsWith(".flac")) {
            return "audio/flac";
        }
        if (lowerCase.endsWith(".srt") || lowerCase.endsWith(".ass") || lowerCase.endsWith(".ssa")) {
            return "text/plain; charset=utf-8";
        }
        return "application/octet-stream";
    }

    public static boolean isPlayable(String str) {
        String lowerCase = str == null ? "" : str.toLowerCase(Locale.ROOT);
        String[] strArr = {".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mov", ".ts", ".flv", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".wav"};
        for (int i = 0; i < 14; i++) {
            if (lowerCase.endsWith(strArr[i])) {
                return true;
            }
        }
        return false;
    }

    public static String baseName(String str) {
        if (str == null) {
            return "";
        }
        int iLastIndexOf = str.lastIndexOf(47);
        return iLastIndexOf >= 0 ? str.substring(iLastIndexOf + 1) : str;
    }
}
