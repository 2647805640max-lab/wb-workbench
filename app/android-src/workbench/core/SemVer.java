package com.local.workbench.core;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class SemVer {
    private SemVer() {
    }

    public static boolean isValid(String str) {
        if (str == null) {
            return false;
        }
        String[] strArrSplit = str.split("\\.");
        if (strArrSplit.length != 3) {
            return false;
        }
        for (int i = 0; i < 3; i++) {
            if (strArrSplit[i].length() == 0 || strArrSplit[i].length() > 9) {
                return false;
            }
            if (strArrSplit[i].length() > 1 && strArrSplit[i].charAt(0) == '0') {
                return false;
            }
            for (int i2 = 0; i2 < strArrSplit[i].length(); i2++) {
                if (!Character.isDigit(strArrSplit[i].charAt(i2))) {
                    return false;
                }
            }
        }
        return true;
    }

    public static int compare(String str, String str2) {
        if (str == null || str2 == null) {
            return 0;
        }
        String[] strArrSplit = str.split("\\.");
        String[] strArrSplit2 = str2.split("\\.");
        int i = 0;
        while (i < 3) {
            long j = i < strArrSplit.length ? parse(strArrSplit[i]) : 0L;
            long j2 = i < strArrSplit2.length ? parse(strArrSplit2[i]) : 0L;
            if (j != j2) {
                return j < j2 ? -1 : 1;
            }
            i++;
        }
        return 0;
    }

    private static long parse(String str) {
        try {
            return Long.parseLong(str);
        } catch (Throwable th) {
            return 0L;
        }
    }

    public static boolean isValidConstraint(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        if ("*".equals(strTrim)) {
            return true;
        }
        if (strTrim.startsWith(">=")) {
            if (isValid(strTrim.substring(2).trim())) {
                return true;
            }
            String[] strArrSplit = strTrim.split("\\s+");
            return strArrSplit.length == 2 && strArrSplit[0].startsWith(">=") && strArrSplit[1].startsWith("<") && isValid(strArrSplit[0].substring(2).trim()) && isValid(strArrSplit[1].substring(1).trim());
        }
        if (!strTrim.startsWith("^") && !strTrim.startsWith("~")) {
            if (strTrim.startsWith("<") || strTrim.startsWith(">")) {
                return false;
            }
            return isValid(strTrim);
        }
        return isValid(strTrim.substring(1).trim());
    }

    public static boolean satisfies(String str, String str2) {
        String str3;
        if (!isValid(str) || str2 == null) {
            return false;
        }
        String strTrim = str2.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        if ("*".equals(strTrim)) {
            return true;
        }
        if (strTrim.startsWith(">=")) {
            String strTrim2 = strTrim.substring(2).trim();
            if (isValid(strTrim2)) {
                String[] strArrSplit = strTrim.split("\\s+");
                if (strArrSplit.length != 2 || !strArrSplit[1].startsWith("<")) {
                    return compare(str, strTrim2) >= 0;
                }
                String strTrim3 = strArrSplit[1].substring(1).trim();
                return isValid(strTrim3) && compare(str, strTrim2) >= 0 && compare(str, strTrim3) < 0;
            }
            String[] strArrSplit2 = strTrim.split("\\s+");
            if (strArrSplit2.length != 2 || !strArrSplit2[0].startsWith(">=") || !strArrSplit2[1].startsWith("<")) {
                return false;
            }
            String strTrim4 = strArrSplit2[0].substring(2).trim();
            String strTrim5 = strArrSplit2[1].substring(1).trim();
            return isValid(strTrim4) && isValid(strTrim5) && compare(str, strTrim4) >= 0 && compare(str, strTrim5) < 0;
        }
        if (strTrim.startsWith("^")) {
            String strTrim6 = strTrim.substring(1).trim();
            if (!isValid(strTrim6)) {
                return false;
            }
            String[] strArrSplit3 = strTrim6.split("\\.");
            long j = parse(strArrSplit3[0]);
            long j2 = parse(strArrSplit3[1]);
            long j3 = parse(strArrSplit3[2]);
            if (j > 0) {
                str3 = (j + 1) + ".0.0";
            } else if (j2 > 0) {
                str3 = "0." + (j2 + 1) + ".0";
            } else {
                str3 = "0.0." + (j3 + 1);
            }
            return compare(str, strTrim6) >= 0 && compare(str, str3) < 0;
        }
        if (!strTrim.startsWith("~")) {
            return isValid(strTrim) && compare(str, strTrim) == 0;
        }
        String strTrim7 = strTrim.substring(1).trim();
        if (!isValid(strTrim7)) {
            return false;
        }
        String[] strArrSplit4 = strTrim7.split("\\.");
        return compare(str, strTrim7) >= 0 && compare(str, new StringBuilder().append(strArrSplit4[0]).append(".").append(parse(strArrSplit4[1]) + 1).append(".0").toString()) < 0;
    }
}
