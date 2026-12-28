package com.local.workbench.core;

import android.content.Context;
import com.local.workbench.pipeline.AnswerCache;
import com.local.workbench.pipeline.RequestLog;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Diagnostics {
    public static final int DEFAULT_LIMIT = 50;
    public static final int MAX_LIMIT = 500;
    public static final String PACKAGE_DIR = "diagnostics";
    private static final long SUMMARY_CACHE_MS = 30000;
    private static volatile long summaryAt = 0;
    private static volatile JSONObject summaryCache;

    private Diagnostics() {
    }

    public static JSONObject timeline(Context context, int i) {
        JSONObject jSONObject = new JSONObject();
        if (context != null) {
            try {
                RequestLog.init(context);
            } catch (Throwable th) {
                try {
                    jSONObject.put("ok", Boolean.FALSE);
                    jSONObject.put("error", "读取请求日志失败");
                } catch (Throwable th2) {
                }
            }
        }
        int iMin = i <= 0 ? 50 : Math.min(i, MAX_LIMIT);
        jSONObject.put("ok", Boolean.TRUE);
        jSONObject.put("requests", RequestLog.recent(iMin));
        jSONObject.put("stats", RequestLog.stats());
        jSONObject.put("summary", summary(context));
        return jSONObject;
    }

    public static JSONObject export(Context context) {
        File[] fileArrListFiles;
        JSONObject jSONObject = new JSONObject();
        try {
            if (context == null) {
                jSONObject.put("ok", Boolean.FALSE);
                jSONObject.put("error", "没有应用上下文");
                return jSONObject;
            }
            RequestLog.init(context);
            File externalFilesDir = context.getExternalFilesDir(null);
            if (externalFilesDir == null) {
                externalFilesDir = context.getFilesDir();
            }
            if (externalFilesDir == null) {
                jSONObject.put("ok", Boolean.FALSE);
                jSONObject.put("error", "拿不到可写的目录");
                return jSONObject;
            }
            File file = new File(externalFilesDir, PACKAGE_DIR);
            if (!file.exists() && !file.mkdirs()) {
                jSONObject.put("ok", Boolean.FALSE);
                jSONObject.put("error", "建不了诊断包目录");
                return jSONObject;
            }
            File file2 = new File(file, "diagnostics-" + Long.toHexString(System.currentTimeMillis()) + ".zip");
            JSONArray jSONArray = new JSONArray();
            ZipOutputStream zipOutputStream = new ZipOutputStream(new FileOutputStream(file2));
            try {
                File fileDir = RequestLog.dir();
                if (fileDir != null && fileDir.isDirectory() && (fileArrListFiles = fileDir.listFiles()) != null) {
                    for (File file3 : fileArrListFiles) {
                        if (file3 != null && file3.isFile()) {
                            String name = file3.getName();
                            if (name.endsWith(".jsonl")) {
                                writeZipEntry(zipOutputStream, "logs/" + name, file3);
                                jSONArray.put(entryOf(name, file3.length()));
                            }
                        }
                    }
                }
                JSONObject jSONObjectSummary = summary(context);
                writeZipEntry(zipOutputStream, "summary.json", jSONObjectSummary.toString().getBytes("UTF-8"));
                jSONArray.put(entryOf("summary.json", jSONObjectSummary.toString().getBytes("UTF-8").length));
                try {
                    zipOutputStream.close();
                } catch (Throwable th) {
                }
                jSONObject.put("ok", Boolean.TRUE);
                jSONObject.put("path", file2.getAbsolutePath());
                jSONObject.put("bytes", Long.valueOf(file2.length()));
                jSONObject.put("files", jSONArray);
            } catch (Throwable th2) {
                try {
                    zipOutputStream.close();
                } catch (Throwable th3) {
                }
                throw th2;
            }
        } catch (Throwable th4) {
            try {
                jSONObject.put("ok", Boolean.FALSE);
                jSONObject.put("error", "导出诊断包失败");
            } catch (Throwable th5) {
            }
        }
        return jSONObject;
    }

    private static void writeZipEntry(ZipOutputStream zipOutputStream, String str, File file) {
        FileInputStream fileInputStream = null;
        try {
            try {
                zipOutputStream.putNextEntry(new ZipEntry(str));
                FileInputStream fileInputStream2 = new FileInputStream(file);
                try {
                    copy(fileInputStream2, zipOutputStream);
                    zipOutputStream.closeEntry();
                    fileInputStream2.close();
                } catch (Throwable th) {
                    fileInputStream = fileInputStream2;
                    if (fileInputStream == null) {
                    } else {
                        fileInputStream.close();
                    }
                }
            } catch (Throwable th2) {
            }
        } catch (Throwable th3) {
        }
    }

    private static void writeZipEntry(ZipOutputStream zipOutputStream, String str, byte[] bArr) {
        try {
            zipOutputStream.putNextEntry(new ZipEntry(str));
            if (bArr != null) {
                zipOutputStream.write(bArr);
            }
            zipOutputStream.closeEntry();
        } catch (Throwable th) {
        }
    }

    private static void copy(InputStream inputStream, OutputStream outputStream) {
        byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
        while (true) {
            try {
                int i = inputStream.read(bArr);
                if (i <= 0) {
                    return;
                } else {
                    outputStream.write(bArr, 0, i);
                }
            } catch (Throwable th) {
                return;
            }
        }
    }

    private static JSONObject entryOf(String str, long j) {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("name", str);
            jSONObject.put("bytes", Long.valueOf(j));
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public static JSONObject summary(Context context) {
        JSONObject jSONObject = summaryCache;
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (jSONObject != null && jCurrentTimeMillis - summaryAt < 30000) {
            return jSONObject;
        }
        JSONObject jSONObject2 = new JSONObject();
        try {
            jSONObject2.put("generated_at", Long.valueOf(System.currentTimeMillis()));
        } catch (Throwable th) {
        }
        try {
            jSONObject2.put(RequestLog.DIR_NAME, RequestLog.stats());
        } catch (Throwable th2) {
        }
        try {
            Core core = Core.get();
            if (core != null) {
                jSONObject2.put("db", dbSummary(core));
                jSONObject2.put("models", modelsSummary(core));
            }
        } catch (Throwable th3) {
        }
        if (context != null) {
            try {
                jSONObject2.put("device", DeviceStatus.snapshot(context).toJson());
            } catch (Throwable th4) {
            }
        }
        summaryCache = jSONObject2;
        summaryAt = jCurrentTimeMillis;
        return jSONObject2;
    }

    /* JADX WARN: Code duplicated, block: B:32:0x0096  */
    private static JSONObject dbSummary(Core core) {
        long jLongValue;
        JSONObject jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        long length = 0;
        try {
            Db.Result resultQueryResult = core.db().queryResult("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name", new Object[0]);
            if (resultQueryResult != null && resultQueryResult.rows != null) {
                for (int i = 0; i < resultQueryResult.rows.size(); i++) {
                    Object[] objArr = resultQueryResult.rows.get(i);
                    if (objArr != null && objArr.length != 0) {
                        String strValueOf = objArr[0] == null ? "" : String.valueOf(objArr[0]);
                        if (strValueOf.length() != 0) {
                            JSONObject jSONObject2 = new JSONObject();
                            try {
                                jSONObject2.put("name", strValueOf);
                                Db.Result resultQueryResult2 = core.db().queryResult("SELECT COUNT(*) FROM " + strValueOf, new Object[0]);
                                if (resultQueryResult2 != null && resultQueryResult2.rows != null && !resultQueryResult2.rows.isEmpty()) {
                                    Object obj = resultQueryResult2.rows.get(0)[0];
                                    if (obj instanceof Number) {
                                        jLongValue = ((Number) obj).longValue();
                                    } else {
                                        jLongValue = 0;
                                    }
                                } else {
                                    jLongValue = 0;
                                }
                                jSONObject2.put("rows", Long.valueOf(jLongValue));
                            } catch (Throwable th) {
                            }
                            jSONArray.put(jSONObject2);
                        }
                    }
                }
            }
        } catch (Throwable th2) {
        }
        try {
            jSONObject.put("tables", jSONArray);
        } catch (Throwable th3) {
        }
        try {
            File fileDatabaseFile = core.db().databaseFile();
            if (fileDatabaseFile != null) {
                length = fileDatabaseFile.length();
            }
            jSONObject.put("bytes", Long.valueOf(length));
        } catch (Throwable th4) {
        }
        return jSONObject;
    }

    private static JSONArray modelsSummary(Core core) {
        JSONArray jSONArray = new JSONArray();
        try {
            JSONArray list = ModelRegistry.list();
            for (int i = 0; i < list.length(); i++) {
                JSONObject jSONObjectOptJSONObject = list.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    JSONObject jSONObject = new JSONObject();
                    try {
                        jSONObject.put("id", jSONObjectOptJSONObject.optString("id", ""));
                        jSONObject.put("kind", jSONObjectOptJSONObject.optString("kind", ""));
                        jSONObject.put("ready", Boolean.valueOf(jSONObjectOptJSONObject.optBoolean("ready", false)));
                        jSONObject.put("sizeMB", Double.valueOf(jSONObjectOptJSONObject.optDouble("sizeMB", 0.0d)));
                    } catch (Throwable th) {
                    }
                    jSONArray.put(jSONObject);
                }
            }
        } catch (Throwable th2) {
        }
        return jSONArray;
    }
}
