package com.local.workbench.inbox;

import android.content.Context;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ShareStore {
    public static final String VAULT_DIR = "/sdcard/Documents/DSH-Notes/收件箱";

    private ShareStore() {
    }

    public static Inbox.Item save(Context context, String str, String str2, String str3) {
        if (context == null) {
            return null;
        }
        long jCurrentTimeMillis = System.currentTimeMillis();
        Inbox.Item itemAddShare = Inbox.forFiles(context.getFilesDir()).addShare(str, str2, str3, jCurrentTimeMillis);
        try {
            writeVaultNote(context, str, str2, str3, jCurrentTimeMillis);
        } catch (Throwable th) {
        }
        return itemAddShare;
    }

    private static void writeVaultNote(Context context, String str, String str2, String str3, long j) {
        File file = new File(VAULT_DIR);
        if (!file.isDirectory() && !file.mkdirs()) {
            File filesDir = context.getFilesDir();
            if (filesDir == null) {
                return;
            }
            file = new File(filesDir, "收件箱");
            file.mkdirs();
        }
        if (file.isDirectory()) {
            String str4 = new SimpleDateFormat("yyyy-MM-dd-HHmmss", Locale.US).format(new Date(j));
            String strTrim = str == null ? "" : str.trim();
            if (strTrim.length() == 0) {
                strTrim = firstLine(str2, 40);
            }
            if (strTrim.length() == 0) {
                strTrim = "分享 " + str4;
            }
            String str5 = str4 + "-" + slug(strTrim) + ".md";
            StringBuilder sb = new StringBuilder();
            sb.append("---\n");
            sb.append("title: \"").append(strTrim.replace("\"", "'")).append("\"\n");
            sb.append("tags: [收件箱, 分享]\n");
            sb.append("topic: 收件箱\n");
            sb.append("created: \"").append(new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date(j))).append("\"\n");
            sb.append("source: \"").append(str3 == null ? "" : str3.replace("\"", "'")).append("\"\n");
            sb.append("type: inbox\n");
            sb.append("---\n\n");
            sb.append("# ").append(strTrim).append("\n\n");
            String strTrim2 = str2 != null ? str2.trim() : "";
            if (strTrim2.length() == 0) {
                strTrim2 = "（没有正文）";
            }
            sb.append(strTrim2).append("\n");
            File file2 = new File(file, str5);
            OutputStreamWriter outputStreamWriter = null;
            try {
                try {
                    OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(file2, false), "UTF-8");
                    try {
                        outputStreamWriter2.write(sb.toString());
                        outputStreamWriter2.flush();
                        outputStreamWriter2.close();
                    } catch (Throwable th) {
                        outputStreamWriter = outputStreamWriter2;
                        if (outputStreamWriter == null) {
                        } else {
                            outputStreamWriter.close();
                        }
                    }
                } catch (Throwable th2) {
                }
            } catch (Throwable th3) {
            }
        }
    }

    private static String firstLine(String str, int i) {
        String strReplace = str == null ? "" : str.replace("\r", "\n");
        int iIndexOf = strReplace.indexOf(10);
        if (iIndexOf >= 0) {
            strReplace = strReplace.substring(0, iIndexOf);
        }
        String strTrim = strReplace.trim();
        if (strTrim.length() > i) {
            return strTrim.substring(0, i);
        }
        return strTrim;
    }

    private static String slug(String str) {
        String strReplaceAll = str.replaceAll("[\\\\/:*?\"<>|\\n\\r\\t]", " ").trim().replaceAll("\\s+", "-");
        if (strReplaceAll.length() > 32) {
            strReplaceAll = strReplaceAll.substring(0, 32);
        }
        return strReplaceAll.length() == 0 ? Inbox.KIND_SHARE : strReplaceAll;
    }
}
