package com.local.workbench.inbox;

import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.PcChat;
import com.local.workbench.kernel.PluginHost;
import com.local.workbench.kernel.PluginState;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Date;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Inbox {
    public static final String KIND_NOTIF = "notif";
    public static final String KIND_SHARE = "share";
    public static final long MAX_BYTES = 524288;
    public static final int MAX_FILES = 4;
    private final File dir;
    private final Set<String> recentNotifKeys = new LinkedHashSet();

    public Inbox(File file) {
        this.dir = file;
        if (this.dir == null || this.dir.isDirectory()) {
            return;
        }
        this.dir.mkdirs();
    }

    public static Inbox forFiles(File file) {
        return file == null ? new Inbox(null) : new Inbox(new File(file, "inbox"));
    }

    public File dir() {
        return this.dir;
    }

    public Item addShare(String str, String str2, String str3, long j) {
        String strClean = clean(str, 200);
        String strClean2 = clean(str2, PcChat.TASK_READ_TIMEOUT_MS);
        if (strClean.length() == 0) {
            strClean = firstLine(strClean2, 60);
        }
        String str4 = strClean;
        String string = UUID.randomUUID().toString();
        if (str3 == null) {
            str3 = "";
        }
        String str5 = str3;
        if (j <= 0) {
            j = System.currentTimeMillis();
        }
        return append(KIND_SHARE, new Item(string, KIND_SHARE, str4, strClean2, str5, "", j));
    }

    public Item addNotification(String str, String str2, String str3, String str4, long j) {
        return addNotification(str, str2, str3, str4, j, false);
    }

    public Item addNotification(String str, String str2, String str3, String str4, long j, boolean z) {
        long jCurrentTimeMillis = j > 0 ? j : System.currentTimeMillis();
        String str5 = (str == null ? "" : str) + "|" + clean(str3, 120) + "|" + (jCurrentTimeMillis / PluginHost.DEFAULT_FUSE_RESET_MS);
        if (this.recentNotifKeys.contains(str5)) {
            return null;
        }
        this.recentNotifKeys.add(str5);
        if (this.recentNotifKeys.size() > 400) {
            Iterator<String> it = this.recentNotifKeys.iterator();
            if (it.hasNext()) {
                it.next();
                it.remove();
            }
        }
        Item item = new Item(UUID.randomUUID().toString(), KIND_NOTIF, clean(str3, 200), clean(str4, 4000), str == null ? "" : str, str2 == null ? "" : str2, jCurrentTimeMillis);
        item.blocked = z;
        return append(KIND_NOTIF, item);
    }

    private Item append(String str, Item item) {
        OutputStreamWriter outputStreamWriter;
        if (this.dir == null) {
            return null;
        }
        File file = new File(this.dir, fileName(str));
        rotateIfNeeded(file);
        try {
            outputStreamWriter = new OutputStreamWriter(new FileOutputStream(file, true), "UTF-8");
            try {
                outputStreamWriter.write(item.toJson().toString());
                outputStreamWriter.write("\n");
                outputStreamWriter.flush();
                try {
                    outputStreamWriter.close();
                } catch (Throwable th) {
                }
                return item;
            } catch (Throwable th2) {
                if (outputStreamWriter != null) {
                    try {
                        outputStreamWriter.close();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            }
        } catch (Throwable th4) {
            outputStreamWriter = null;
        }
    }

    private void rotateIfNeeded(File file) {
        try {
            if (file.isFile() && file.length() >= MAX_BYTES) {
                for (int i = 2; i >= 1; i--) {
                    File file2 = new File(file.getParentFile(), file.getName() + "." + i);
                    File file3 = new File(file.getParentFile(), file.getName() + "." + (i + 1));
                    if (file2.isFile()) {
                        if (file3.isFile()) {
                            file3.delete();
                        }
                        file2.renameTo(file3);
                    }
                }
                File file4 = new File(file.getParentFile(), file.getName() + ".1");
                if (file4.isFile()) {
                    file4.delete();
                }
                file.renameTo(file4);
            }
        } catch (Throwable th) {
        }
    }

    private String fileName(String str) {
        return KIND_SHARE.equals(str) ? "share.jsonl" : "notif.jsonl";
    }

    private File currentFile(String str) {
        if (this.dir == null) {
            return null;
        }
        return new File(this.dir, fileName(str));
    }

    public List<Item> recent(String str, int i) {
        ArrayList arrayList = new ArrayList();
        if (this.dir == null) {
            return arrayList;
        }
        if (i <= 0) {
            i = 50;
        }
        ArrayList arrayList2 = new ArrayList();
        File fileCurrentFile = currentFile(str);
        if (fileCurrentFile != null && fileCurrentFile.isFile()) {
            arrayList2.add(fileCurrentFile);
        }
        for (int i2 = 1; i2 < 4; i2++) {
            File file = new File(this.dir, fileName(str) + "." + i2);
            if (file.isFile()) {
                arrayList2.add(file);
            }
        }
        Iterator it = arrayList2.iterator();
        while (it.hasNext()) {
            List<Item> file2 = readFile((File) it.next(), str);
            Collections.reverse(file2);
            arrayList.addAll(file2);
            if (arrayList.size() >= i) {
                break;
            }
        }
        return arrayList.size() > i ? new ArrayList(arrayList.subList(0, i)) : arrayList;
    }

    private List<Item> readFile(File file, String str) {
        ArrayList arrayList = new ArrayList();
        BufferedReader bufferedReader = null;
        try {
            try {
                BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"));
                while (true) {
                    try {
                        String line = bufferedReader2.readLine();
                        if (line == null) {
                            break;
                        }
                        if (line.trim().length() != 0) {
                            arrayList.add(Item.fromJson(new JSONObject(line), str));
                        }
                    } catch (Throwable th) {
                        bufferedReader = bufferedReader2;
                        if (bufferedReader != null) {
                            bufferedReader.close();
                        }
                        return arrayList;
                    }
                }
                bufferedReader2.close();
            } catch (Throwable th2) {
            }
        } catch (Throwable th3) {
        }
        return arrayList;
    }

    public Stats stats() {
        Stats stats = new Stats();
        if (this.dir == null) {
            return stats;
        }
        stats.shareCount = countLines(currentFile(KIND_SHARE));
        stats.notifCount = countLines(currentFile(KIND_NOTIF));
        stats.shareBytes = sizeOf(currentFile(KIND_SHARE));
        stats.notifBytes = sizeOf(currentFile(KIND_NOTIF));
        stats.lastShareTs = lastTs(currentFile(KIND_SHARE));
        stats.lastNotifTs = lastTs(currentFile(KIND_NOTIF));
        stats.blockedCount = countBlocked(currentFile(KIND_NOTIF));
        stats.notifWhitelist = notifWhitelist();
        return stats;
    }

    private long countBlocked(File file) {
        long j = 0;
        if (file == null || !file.isFile()) {
            return 0L;
        }
        Iterator<Item> it = readFile(file, KIND_NOTIF).iterator();
        while (it.hasNext()) {
            if (it.next().blocked) {
                j++;
            }
        }
        return j;
    }

    private long countLines(File file) {
        long j = 0;
        if (file == null || !file.isFile()) {
            return 0L;
        }
        BufferedReader bufferedReader = null;
        try {
            try {
                BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"));
                while (bufferedReader2.readLine() != null) {
                    try {
                        j++;
                    } catch (Throwable th) {
                        bufferedReader = bufferedReader2;
                        if (bufferedReader != null) {
                            bufferedReader.close();
                        }
                        return j;
                    }
                }
                bufferedReader2.close();
            } catch (Throwable th2) {
            }
        } catch (Throwable th3) {
        }
        return j;
    }

    private long sizeOf(File file) {
        if (file == null || !file.isFile()) {
            return 0L;
        }
        return file.length();
    }

    private long lastTs(File file) {
        if (file == null || !file.isFile()) {
            return 0L;
        }
        List<Item> file2 = readFile(file, "");
        if (file2.isEmpty()) {
            return 0L;
        }
        return file2.get(file2.size() - 1).ts;
    }

    public Set<String> notifWhitelist() {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        BufferedReader bufferedReader = null;
        File file = this.dir == null ? null : new File(this.dir, "notif_whitelist.json");
        if (file != null) {
            try {
                if (file.isFile()) {
                    try {
                        BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"));
                        try {
                            StringBuilder sb = new StringBuilder();
                            while (true) {
                                String line = bufferedReader2.readLine();
                                if (line == null) {
                                    break;
                                }
                                sb.append(line);
                            }
                            JSONArray jSONArray = new JSONArray(sb.toString());
                            for (int i = 0; i < jSONArray.length(); i++) {
                                String strTrim = jSONArray.optString(i, "").trim();
                                if (strTrim.length() > 0) {
                                    linkedHashSet.add(strTrim);
                                }
                            }
                            bufferedReader2.close();
                        } catch (Throwable th) {
                            bufferedReader = bufferedReader2;
                            if (bufferedReader != null) {
                                bufferedReader.close();
                            }
                            return linkedHashSet;
                        }
                    } catch (Throwable th2) {
                    }
                    return linkedHashSet;
                }
            } catch (Throwable th3) {
            }
        }
        return linkedHashSet;
    }

    public boolean setNotifWhitelist(Collection<String> collection) {
        boolean z = false;
        if (this.dir == null) {
            return false;
        }
        JSONArray jSONArray = new JSONArray();
        if (collection != null) {
            try {
                for (String str : collection) {
                    if (str != null) {
                        String strTrim = str.trim();
                        if (strTrim.length() > 0 && jSONArray.length() < 200) {
                            jSONArray.put(strTrim);
                        }
                    }
                }
            } catch (Throwable th) {
            }
        }
        File file = new File(this.dir, "notif_whitelist.json.tmp");
        File file2 = new File(this.dir, "notif_whitelist.json");
        OutputStreamWriter outputStreamWriter = null;
        try {
            OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(file), "UTF-8");
            try {
                outputStreamWriter2.write(jSONArray.toString());
                outputStreamWriter2.flush();
                outputStreamWriter2.close();
                if (file.renameTo(file2) || (file2.delete() && file.renameTo(file2))) {
                    z = true;
                }
                if (file.isFile()) {
                    file.delete();
                }
                return z;
            } catch (Throwable th2) {
                outputStreamWriter = outputStreamWriter2;
                if (outputStreamWriter != null) {
                    try {
                        outputStreamWriter.close();
                    } catch (Throwable th3) {
                    }
                }
                if (file.isFile()) {
                    file.delete();
                }
                return false;
            }
        } catch (Throwable th4) {
        }
    }

    public boolean notifAllowed(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        Set<String> setNotifWhitelist = notifWhitelist();
        if (setNotifWhitelist.isEmpty()) {
            return false;
        }
        return setNotifWhitelist.contains(str);
    }

    private static String clean(String str, int i) {
        if (str == null) {
            return "";
        }
        String strTrim = str.replace("\r\n", "\n").replace('\r', '\n').trim();
        return strTrim.length() > i ? strTrim.substring(0, i) : strTrim;
    }

    private static String firstLine(String str, int i) {
        if (str == null) {
            str = "";
        }
        int iIndexOf = str.indexOf(10);
        if (iIndexOf >= 0) {
            str = str.substring(0, iIndexOf);
        }
        String strTrim = str.trim();
        if (strTrim.length() > i) {
            return strTrim.substring(0, i);
        }
        return strTrim;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String fmtTime(long j) {
        try {
            return new SimpleDateFormat("MM-dd HH:mm", Locale.US).format(new Date(j));
        } catch (Throwable th) {
            return String.valueOf(j);
        }
    }

    public static final class Item {
        public final String app;
        public boolean blocked;
        public final String id;
        public final String kind;
        public final String source;
        public final String text;
        public final String title;
        public final long ts;

        public Item(String str, String str2, String str3, String str4, String str5, String str6, long j) {
            this.id = str;
            this.kind = str2;
            this.title = str3;
            this.text = str4;
            this.source = str5;
            this.app = str6;
            this.ts = j;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("kind", this.kind);
                jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, this.title);
                jSONObject.put("text", this.text);
                jSONObject.put("source", this.source);
                jSONObject.put("app", this.app);
                jSONObject.put("ts", this.ts);
                jSONObject.put("time", Inbox.fmtTime(this.ts));
                jSONObject.put(PluginState.BLOCKED, this.blocked);
            } catch (Throwable th) {
            }
            return jSONObject;
        }

        static Item fromJson(JSONObject jSONObject, String str) {
            Item item = new Item(jSONObject.optString("id", ""), jSONObject.optString("kind", str), jSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, ""), jSONObject.optString("text", ""), jSONObject.optString("source", ""), jSONObject.optString("app", ""), jSONObject.optLong("ts", 0L));
            item.blocked = jSONObject.optBoolean(PluginState.BLOCKED, false);
            return item;
        }
    }

    public static final class Stats {
        public long blockedCount;
        public long lastNotifTs;
        public long lastShareTs;
        public long notifBytes;
        public long notifCount;
        public Set<String> notifWhitelist = new LinkedHashSet();
        public long shareBytes;
        public long shareCount;

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("shareCount", this.shareCount);
                jSONObject.put("notifCount", this.notifCount);
                jSONObject.put("shareBytes", this.shareBytes);
                jSONObject.put("notifBytes", this.notifBytes);
                jSONObject.put("lastShareTs", this.lastShareTs);
                jSONObject.put("lastNotifTs", this.lastNotifTs);
                jSONObject.put("blockedCount", this.blockedCount);
                JSONArray jSONArray = new JSONArray();
                Iterator<String> it = this.notifWhitelist.iterator();
                while (it.hasNext()) {
                    jSONArray.put(it.next());
                }
                jSONObject.put("notifWhitelist", jSONArray);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }
}
