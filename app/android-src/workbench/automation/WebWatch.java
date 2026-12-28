package com.local.workbench.automation;

import com.local.workbench.core.VectorStore;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class WebWatch {
    private WebWatch() {
    }

    public static String htmlToText(String str) {
        if (str == null) {
            return "";
        }
        String strReplace = str.replaceAll("(?is)<script[^>]*>.*?</script>", " ").replaceAll("(?is)<style[^>]*>.*?</style>", " ").replaceAll("(?is)<noscript[^>]*>.*?</noscript>", " ").replaceAll("(?s)<!--.*?-->", " ").replaceAll("(?i)</?(p|div|section|article|li|tr|h[1-6]|br|hr|table|ul|ol|dd|dt|blockquote|pre)[^>]*>", "\n").replaceAll("<[^>]+>", " ").replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'").replace('\r', '\n');
        StringBuilder sb = new StringBuilder();
        for (String str2 : strReplace.split("\n")) {
            String strTrim = str2.replaceAll("[ \\t\\u00a0]+", " ").trim();
            if (strTrim.length() != 0) {
                sb.append(strTrim).append('\n');
            }
        }
        return sb.toString().trim();
    }

    public static List<String> lines(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        for (String str2 : str.split("\n")) {
            String strTrim = str2.trim();
            if (strTrim.length() >= 4) {
                if (strTrim.length() > 400) {
                    strTrim = strTrim.substring(0, VectorStore.CHUNK_TARGET);
                }
                arrayList.add(strTrim);
            }
        }
        return arrayList;
    }

    public static List<String> addedLines(List<String> list, List<String> list2) {
        ArrayList arrayList = new ArrayList();
        if (list2 == null) {
            return arrayList;
        }
        HashSet hashSet = new HashSet();
        if (list != null) {
            hashSet.addAll(list);
        }
        for (String str : list2) {
            if (!hashSet.contains(str)) {
                arrayList.add(str);
            }
        }
        return arrayList;
    }

    public static List<String> filter(List<String> list, String str, String str2) {
        if (list == null) {
            return new ArrayList();
        }
        String strTrim = str == null ? "" : str.trim();
        String strTrim2 = str2 != null ? str2.trim() : "";
        if (strTrim.length() == 0 && strTrim2.length() == 0) {
            return list;
        }
        ArrayList arrayList = new ArrayList();
        for (String str3 : list) {
            if (strTrim.length() <= 0 || str3.indexOf(strTrim) >= 0) {
                if (strTrim2.length() <= 0 || str3.indexOf(strTrim2) < 0) {
                    arrayList.add(str3);
                }
            }
        }
        return arrayList;
    }

    public static String summarize(List<String> list, int i, int i2) {
        if (list == null || list.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        int iMin = Math.min(list.size(), Math.max(1, i));
        for (int i3 = 0; i3 < iMin; i3++) {
            if (i3 > 0) {
                sb.append(" ｜ ");
            }
            sb.append(list.get(i3));
        }
        String string = sb.toString();
        if (string.length() > i2) {
            string = string.substring(0, i2) + "…";
        }
        int size = list.size() - iMin;
        return size > 0 ? string + "（另有 " + size + " 行变化）" : string;
    }

    public static String fingerprint(String str) {
        try {
            byte[] bArrDigest = MessageDigest.getInstance("MD5").digest((str == null ? "" : str).getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder();
            for (byte b : bArrDigest) {
                sb.append(String.format("%02x", Byte.valueOf(b)));
            }
            return sb.toString();
        } catch (Throwable th) {
            return String.valueOf(str != null ? str.hashCode() : 0);
        }
    }
}
