package com.local.workbench.pipeline;

import android.content.Context;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class RequestLog {
    public static final String CURRENT_FILE = "requests.jsonl";
    public static final String DIR_NAME = "logs";
    public static final int MAX_FILES = 5;
    public static final int MAX_FILE_BYTES = 1048576;
    private static File dir;

    private RequestLog() {
    }

    public static synchronized void init(Context context) {
        if (dir != null) {
            return;
        }
        if (context == null) {
            return;
        }
        try {
            File filesDir = context.getFilesDir();
            if (filesDir == null) {
                return;
            }
            File file = new File(filesDir, DIR_NAME);
            if (!file.exists()) {
                file.mkdirs();
            }
            dir = file;
        } catch (Throwable th) {
            dir = null;
        }
    }

    public static synchronized File dir() {
        return dir;
    }

    public static synchronized boolean ready() {
        return dir != null;
    }

    public static String newRequestId() {
        return "req-" + Long.toHexString(System.currentTimeMillis()) + "-" + Integer.toHexString((int) (System.nanoTime() & 16777215));
    }

    public static final class Entry {
        private final JSONObject data = new JSONObject();
        private boolean flushed;
        public final String requestId;
        public final long startedAt;

        Entry(String str) {
            this.requestId = str == null ? "" : str;
            this.startedAt = System.currentTimeMillis();
            put("event", "request");
            put("request_id", this.requestId);
            put("ts", Long.valueOf(this.startedAt));
        }

        public Entry put(String str, Object obj) {
            try {
                this.data.put(str, obj);
            } catch (Throwable th) {
            }
            return this;
        }

        public Entry route(String str, String str2, double d, String str3, String str4, String str5) {
            put("route_intent", str);
            put("route_level", str2);
            put("route_confidence", Double.valueOf(d));
            put("route_reason", str3);
            put("route_trace", str4);
            put("route_target", str5);
            return this;
        }

        public Entry retrieval(int i, String str) {
            put("retrieval_count", Integer.valueOf(i));
            put("retrieval_mode", str);
            return this;
        }

        public Entry generation(long j) {
            put("generation_ms", Long.valueOf(j));
            return this;
        }

        public Entry degradation(String str, String str2) {
            put("degraded", Boolean.TRUE);
            put("degrade_reason", str);
            put("degrade_detail", str2);
            return this;
        }

        public Entry consistency(String str, boolean z) {
            put("consistency_code", str);
            put("consistency_ok", Boolean.valueOf(z));
            return this;
        }

        public Entry duration() {
            put("duration_ms", Long.valueOf(System.currentTimeMillis() - this.startedAt));
            return this;
        }

        public JSONObject toJson() {
            return this.data;
        }

        public synchronized void flush() {
            if (this.flushed) {
                return;
            }
            this.flushed = true;
            duration();
            RequestLog.append(this.data);
        }
    }

    public static Entry begin() {
        return new Entry(newRequestId());
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static synchronized void append(JSONObject jSONObject) {
        File file = dir;
        if (file == null) {
            return;
        }
        try {
            if (!file.exists()) {
                file.mkdirs();
            }
            File file2 = new File(file, CURRENT_FILE);
            byte[] bytes = (jSONObject.toString() + "\n").getBytes("UTF-8");
            FileOutputStream fileOutputStream = new FileOutputStream(file2, true);
            try {
                fileOutputStream.write(bytes);
                fileOutputStream.flush();
                try {
                    fileOutputStream.close();
                } catch (Throwable th) {
                }
                if (file2.length() > 1048576) {
                    rotate(file);
                }
            } catch (Throwable th2) {
                try {
                    fileOutputStream.close();
                } catch (Throwable th3) {
                }
                throw th2;
            }
        } catch (Throwable th4) {
        }
    }

    private static void rotate(File file) {
        try {
            File file2 = new File(file, "requests.4.jsonl");
            if (file2.exists()) {
                file2.delete();
            }
            for (int i = 3; i >= 1; i--) {
                File file3 = new File(file, "requests." + i + ".jsonl");
                if (file3.exists()) {
                    File file4 = new File(file, "requests." + (i + 1) + ".jsonl");
                    if (file4.exists()) {
                        file4.delete();
                    }
                    file3.renameTo(file4);
                }
            }
            File file5 = new File(file, CURRENT_FILE);
            if (file5.exists()) {
                File file6 = new File(file, "requests.1.jsonl");
                if (file6.exists()) {
                    file6.delete();
                }
                file5.renameTo(file6);
            }
        } catch (Throwable th) {
        }
    }

    private static List<File> filesNewestFirst() {
        ArrayList arrayList = new ArrayList();
        File file = dir;
        if (file == null) {
            return arrayList;
        }
        File file2 = new File(file, CURRENT_FILE);
        if (file2.exists()) {
            arrayList.add(file2);
        }
        for (int i = 1; i < 5; i++) {
            File file3 = new File(file, "requests." + i + ".jsonl");
            if (file3.exists()) {
                arrayList.add(file3);
            }
        }
        return arrayList;
    }

    public static JSONArray recent(int i) {
        if (i <= 0) {
            i = 50;
        }
        JSONArray jSONArray = new JSONArray();
        List<File> listFilesNewestFirst = filesNewestFirst();
        for (int i2 = 0; i2 < listFilesNewestFirst.size(); i2++) {
            List<String> lines = readLines(listFilesNewestFirst.get(i2));
            for (int size = lines.size() - 1; size >= 0; size--) {
                String str = lines.get(size);
                if (str != null) {
                    String strTrim = str.trim();
                    if (strTrim.length() == 0) {
                        continue;
                    } else {
                        try {
                            jSONArray.put(new JSONObject(strTrim));
                        } catch (Throwable th) {
                        }
                        if (jSONArray.length() >= i) {
                            return jSONArray;
                        }
                    }
                }
            }
        }
        return jSONArray;
    }

    private static List<String> readLines(File file) {
        FileInputStream fileInputStream;
        ArrayList arrayList = new ArrayList();
        BufferedReader bufferedReader = null;
        try {
            try {
                fileInputStream = new FileInputStream(file);
                try {
                    BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(fileInputStream, "UTF-8"));
                    while (true) {
                        try {
                            String line = bufferedReader2.readLine();
                            if (line == null) {
                                try {
                                    break;
                                } catch (Throwable th) {
                                }
                            } else if (line.trim().length() != 0) {
                                arrayList.add(line);
                            }
                        } catch (Throwable th2) {
                            bufferedReader = bufferedReader2;
                            if (bufferedReader != null) {
                                try {
                                    bufferedReader.close();
                                } catch (Throwable th3) {
                                }
                            }
                            if (fileInputStream != null) {
                                fileInputStream.close();
                            }
                            return arrayList;
                        }
                    }
                    bufferedReader2.close();
                    fileInputStream.close();
                } catch (Throwable th4) {
                }
            } catch (Throwable th5) {
            }
        } catch (Throwable th6) {
            fileInputStream = null;
        }
        return arrayList;
    }

    public static JSONObject stats() {
        JSONObject jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        List<File> listFilesNewestFirst = filesNewestFirst();
        long j = 0;
        int size = 0;
        for (int i = 0; i < listFilesNewestFirst.size(); i++) {
            File file = listFilesNewestFirst.get(i);
            JSONObject jSONObject2 = new JSONObject();
            try {
                long length = file.length();
                j += length;
                jSONObject2.put("name", file.getName());
                jSONObject2.put("bytes", Long.valueOf(length));
                size += readLines(file).size();
            } catch (Throwable th) {
            }
            jSONArray.put(jSONObject2);
        }
        try {
            jSONObject.put("files", jSONArray);
            jSONObject.put("total_bytes", Long.valueOf(j));
            jSONObject.put("count", Integer.valueOf(size));
            jSONObject.put("max_file_bytes", (Object) 1048576);
            jSONObject.put("max_files", (Object) 5);
        } catch (Throwable th2) {
        }
        return jSONObject;
    }

    public static synchronized int clear() {
        int size;
        int i = 0;
        if (dir == null) {
            return 0;
        }
        try {
            List<File> listFilesNewestFirst = filesNewestFirst();
            size = 0;
            while (i < listFilesNewestFirst.size()) {
                try {
                    File file = listFilesNewestFirst.get(i);
                    size += readLines(file).size();
                    file.delete();
                    i++;
                } catch (Throwable th) {
                    i = size;
                    size = i;
                }
            }
        } catch (Throwable th2) {
        }
        return size;
    }

    public static JSONArray fileList() {
        JSONArray jSONArray = new JSONArray();
        List<File> listFilesNewestFirst = filesNewestFirst();
        for (int i = 0; i < listFilesNewestFirst.size(); i++) {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("name", listFilesNewestFirst.get(i).getName());
                jSONObject.put("bytes", Long.valueOf(listFilesNewestFirst.get(i).length()));
            } catch (Throwable th) {
            }
            jSONArray.put(jSONObject);
        }
        return jSONArray;
    }

    static void writeRaw(String str) {
        File file = dir;
        if (file == null) {
            return;
        }
        OutputStreamWriter outputStreamWriter = null;
        try {
            try {
                OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(new File(file, CURRENT_FILE), true), "UTF-8");
                try {
                    outputStreamWriter2.write(str);
                    outputStreamWriter2.write("\n");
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
