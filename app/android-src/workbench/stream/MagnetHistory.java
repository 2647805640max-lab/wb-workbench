package com.local.workbench.stream;

import android.content.Context;
import android.util.Log;
import com.local.workbench.MagnetPlayerActivity;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Iterator;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class MagnetHistory {
    private static final Object LOCK = new Object();
    private static final int MAX_ENTRIES = 30;
    private static final String TAG = "WB-Magnet";

    public static final class Entry {
        public String hash = "";
        public String magnet = "";
        public String name = "";
        public int fileIndex = 0;
        public String filePath = "";
        public long positionMs = 0;
        public long durationMs = 0;
        public long updatedAt = 0;
        public long totalSize = 0;
    }

    private MagnetHistory() {
    }

    private static File file(Context context) {
        return new File(context.getFilesDir(), "magnet-history.json");
    }

    public static void record(Context context, String str, String str2, String str3, int i, String str4, long j, long j2, long j3) {
        Entry entry;
        if (context == null || str == null || str.length() == 0) {
            return;
        }
        synchronized (LOCK) {
            List<Entry> listLoad = load(context);
            Iterator<Entry> it = listLoad.iterator();
            while (true) {
                if (!it.hasNext()) {
                    entry = null;
                    break;
                }
                entry = it.next();
                if (str.equals(entry.hash) && entry.fileIndex == i) {
                    break;
                }
            }
            if (entry == null) {
                entry = new Entry();
                entry.hash = str;
            } else {
                listLoad.remove(entry);
            }
            entry.magnet = str2 == null ? entry.magnet : str2;
            entry.name = (str3 == null || str3.length() == 0) ? entry.name : str3;
            entry.fileIndex = i;
            entry.filePath = str4 == null ? entry.filePath : str4;
            entry.positionMs = Math.max(0L, j);
            entry.durationMs = Math.max(0L, j2);
            entry.totalSize = j3;
            entry.updatedAt = System.currentTimeMillis();
            listLoad.add(0, entry);
            while (listLoad.size() > 30) {
                listLoad.remove(listLoad.size() - 1);
            }
            save(context, listLoad);
        }
    }

    public static void saveProgress(Context context, String str, int i, long j, long j2) {
        if (context == null || str == null || str.length() == 0) {
            return;
        }
        synchronized (LOCK) {
            List<Entry> listLoad = load(context);
            for (Entry entry : listLoad) {
                if (str.equals(entry.hash) && entry.fileIndex == i) {
                    entry.positionMs = Math.max(0L, j);
                    if (j2 > 0) {
                        entry.durationMs = j2;
                    }
                    entry.updatedAt = System.currentTimeMillis();
                    listLoad.remove(entry);
                    listLoad.add(0, entry);
                    save(context, listLoad);
                    return;
                }
            }
        }
    }

    public static long positionOf(Context context, String str, int i) {
        if (context == null || str == null) {
            return 0L;
        }
        synchronized (LOCK) {
            for (Entry entry : load(context)) {
                if (str.equals(entry.hash) && entry.fileIndex == i) {
                    return entry.positionMs;
                }
            }
            return 0L;
        }
    }

    public static boolean remove(Context context, String str) {
        boolean z = false;
        if (context == null || str == null) {
            return false;
        }
        synchronized (LOCK) {
            List<Entry> listLoad = load(context);
            for (int size = listLoad.size() - 1; size >= 0; size--) {
                if (str.equals(listLoad.get(size).hash)) {
                    listLoad.remove(size);
                    z = true;
                }
            }
            if (z) {
                save(context, listLoad);
            }
        }
        return z;
    }

    public static String toJson(Context context) {
        JSONArray jSONArray = new JSONArray();
        synchronized (LOCK) {
            for (Entry entry : load(context)) {
                JSONObject jSONObject = new JSONObject();
                jSONObject.put(MagnetPlayerActivity.EXTRA_HASH, entry.hash);
                jSONObject.put(MagnetPlayerActivity.EXTRA_MAGNET, entry.magnet);
                jSONObject.put("name", entry.name);
                jSONObject.put(MagnetPlayerActivity.EXTRA_FILE_INDEX, entry.fileIndex);
                jSONObject.put("filePath", entry.filePath);
                jSONObject.put("positionMs", entry.positionMs);
                jSONObject.put("durationMs", entry.durationMs);
                jSONObject.put("updatedAt", entry.updatedAt);
                jSONObject.put("totalSize", entry.totalSize);
                jSONArray.put(jSONObject);
            }
        }
        return jSONArray.toString();
    }

    private static List<Entry> load(Context context) {
        ArrayList arrayList = new ArrayList();
        File file = file(context);
        if (!file.exists()) {
            return arrayList;
        }
        FileInputStream fileInputStream = null;
        try {
            try {
                FileInputStream fileInputStream2 = new FileInputStream(file);
                try {
                    byte[] bArr = new byte[(int) Math.min(file.length(), 262144L)];
                    int i = fileInputStream2.read(bArr);
                    if (i <= 0) {
                        try {
                            fileInputStream2.close();
                        } catch (Throwable th) {
                        }
                        return arrayList;
                    }
                    JSONArray jSONArray = new JSONArray(new String(bArr, 0, i, "UTF-8"));
                    for (int i2 = 0; i2 < jSONArray.length(); i2++) {
                        JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i2);
                        if (jSONObjectOptJSONObject != null) {
                            Entry entry = new Entry();
                            entry.hash = jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_HASH, "");
                            entry.magnet = jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_MAGNET, "");
                            entry.name = jSONObjectOptJSONObject.optString("name", "");
                            entry.fileIndex = jSONObjectOptJSONObject.optInt(MagnetPlayerActivity.EXTRA_FILE_INDEX, 0);
                            entry.filePath = jSONObjectOptJSONObject.optString("filePath", "");
                            entry.positionMs = jSONObjectOptJSONObject.optLong("positionMs", 0L);
                            entry.durationMs = jSONObjectOptJSONObject.optLong("durationMs", 0L);
                            entry.updatedAt = jSONObjectOptJSONObject.optLong("updatedAt", 0L);
                            entry.totalSize = jSONObjectOptJSONObject.optLong("totalSize", 0L);
                            if (entry.hash.length() > 0) {
                                arrayList.add(entry);
                            } else {
                                continue;
                            }
                        }
                    }
                    fileInputStream2.close();
                } catch (Throwable th2) {
                    th = th2;
                    fileInputStream = fileInputStream2;
                    try {
                        Log.w(TAG, "读播放历史失败（忽略）：" + th.getMessage());
                        if (fileInputStream != null) {
                            fileInputStream.close();
                        }
                        Collections.sort(arrayList, new Comparator<Entry>() { // from class: com.local.workbench.stream.MagnetHistory.1
                            @Override // java.util.Comparator
                            public int compare(Entry entry2, Entry entry3) {
                                return Long.compare(entry3.updatedAt, entry2.updatedAt);
                            }
                        });
                        return arrayList;
                    } catch (Throwable th3) {
                        if (fileInputStream != null) {
                            try {
                                fileInputStream.close();
                            } catch (Throwable th4) {
                            }
                        }
                        throw th3;
                    }
                }
            } catch (Throwable th5) {
                th = th5;
            }
        } catch (Throwable th6) {
        }
        Collections.sort(arrayList, new Comparator<Entry>() { // from class: com.local.workbench.stream.MagnetHistory.1
            @Override // java.util.Comparator
            public int compare(Entry entry2, Entry entry3) {
                return Long.compare(entry3.updatedAt, entry2.updatedAt);
            }
        });
        return arrayList;
    }

    private static void save(Context context, List<Entry> list) {
        File file = file(context);
        FileOutputStream fileOutputStream = null;
        JSONArray jSONArray = new JSONArray();
        for (Entry entry : list) {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put(MagnetPlayerActivity.EXTRA_HASH, entry.hash);
            jSONObject.put(MagnetPlayerActivity.EXTRA_MAGNET, entry.magnet);
            jSONObject.put("name", entry.name);
            jSONObject.put(MagnetPlayerActivity.EXTRA_FILE_INDEX, entry.fileIndex);
            jSONObject.put("filePath", entry.filePath);
            jSONObject.put("positionMs", entry.positionMs);
            jSONObject.put("durationMs", entry.durationMs);
            jSONObject.put("updatedAt", entry.updatedAt);
            jSONObject.put("totalSize", entry.totalSize);
            jSONArray.put(jSONObject);
        }
        File file2 = new File(file.getAbsolutePath() + ".tmp");
        FileOutputStream fileOutputStream2 = new FileOutputStream(file2);
        try {
            fileOutputStream2.write(jSONArray.toString().getBytes("UTF-8"));
            fileOutputStream2.close();
            if (file.exists()) {
                file.delete();
            }
            file2.renameTo(file);
        } catch (Throwable th) {
            th = th;
            fileOutputStream = fileOutputStream2;
            try {
                Log.w(TAG, "写播放历史失败：" + th.getMessage());
            } finally {
                if (fileOutputStream != null) {
                    try {
                        fileOutputStream.close();
                    } catch (Throwable th2) {
                    }
                }
            }
        }
    }
}
