package com.local.workbench.core;

import android.content.Context;
import android.util.Base64;
import android.util.Log;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashSet;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class LegacyMigration {
    public static final String ERROR_KEY = "migration-error";
    private static final int EXPECT_DIM = 1024;
    public static final String FLAG_KEY = "shell:migrated:kb-index";
    public static final String LEGACY_COLLECTION = "legacy:kb";
    private static final String LEGACY_MODEL_ID = "qwen3-embedding-0.6b-q8_0";
    public static final String LEGACY_MODULE = "legacy-kb";
    private static final String TAG = "WB-LegacyMigration";

    private LegacyMigration() {
    }

    public static void run(final Db db, Context context) {
        if (db == null || context == null) {
            return;
        }
        try {
            String setting = getSetting(db, FLAG_KEY);
            if (setting == null || setting.length() <= 0) {
                File file = new File(context.getExternalFilesDir(null), "kb-index.json");
                if (file.exists() && file.length() > 0) {
                    JSONObject jSONObject = new JSONObject(readAll(file));
                    final JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("files");
                    final JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("chunks");
                    final long jCurrentTimeMillis = System.currentTimeMillis();
                    db.runInTransaction(new Runnable() { // from class: com.local.workbench.core.LegacyMigration.1
                        @Override // java.lang.Runnable
                        public void run() {
                            int i;
                            int iIntValue;
                            HashMap map = new HashMap();
                            HashMap map2 = new HashMap();
                            ArrayList arrayList = new ArrayList();
                            if (jSONArrayOptJSONArray != null) {
                                for (int i2 = 0; i2 < jSONArrayOptJSONArray.length(); i2++) {
                                    JSONObject jSONObjectOptJSONObject2 = jSONArrayOptJSONArray.optJSONObject(i2);
                                    if (jSONObjectOptJSONObject2 != null) {
                                        String strOptString = jSONObjectOptJSONObject2.optString("file", "");
                                        String strOptString2 = jSONObjectOptJSONObject2.optString("text", "");
                                        if (strOptString.length() != 0 && strOptString2.length() != 0) {
                                            String strDocIdOf = LegacyMigration.docIdOf(strOptString);
                                            Integer num = (Integer) map2.get(strOptString);
                                            int iIntValue2 = num == null ? 0 : num.intValue();
                                            map2.put(strOptString, Integer.valueOf(iIntValue2 + 1));
                                            StringBuilder sb = (StringBuilder) map.get(strOptString);
                                            if (sb == null) {
                                                sb = new StringBuilder();
                                                map.put(strOptString, sb);
                                            }
                                            int length = sb.length();
                                            sb.append(strOptString2);
                                            int length2 = sb.length();
                                            if (sb.length() > 0) {
                                                sb.append("\n\n");
                                            }
                                            arrayList.add(new Object[]{strOptString, strDocIdOf, Integer.valueOf(iIntValue2), strOptString2, Integer.valueOf(length), Integer.valueOf(length2), jSONObjectOptJSONObject2.optString("vec", "")});
                                        }
                                    }
                                }
                            }
                            LinkedHashSet<String> linkedHashSet = new LinkedHashSet();
                            if (jSONObjectOptJSONObject != null) {
                                Iterator<String> itKeys = jSONObjectOptJSONObject.keys();
                                while (itKeys.hasNext()) {
                                    linkedHashSet.add(itKeys.next());
                                }
                            }
                            linkedHashSet.addAll(map.keySet());
                            for (String str : linkedHashSet) {
                                String strDocIdOf2 = LegacyMigration.docIdOf(str);
                                JSONObject jSONObject2 = new JSONObject();
                                try {
                                    jSONObject2.put("source_uri", str);
                                } catch (Throwable th) {
                                }
                                String strTitleOf = LegacyMigration.titleOf(str);
                                StringBuilder sb2 = (StringBuilder) map.get(str);
                                db.exec("INSERT OR REPLACE INTO doc(id, module, collection, title, source_uri, content, meta, hash, created_at, updated_at, deleted_at) VALUES(?,?,?,?,?,?,?,?,?,?,NULL)", new Object[]{strDocIdOf2, LegacyMigration.LEGACY_MODULE, LegacyMigration.LEGACY_COLLECTION, strTitleOf, str, sb2 == null ? null : sb2.toString(), jSONObject2.toString(), VectorStore.sha1(str), Long.valueOf(jCurrentTimeMillis), Long.valueOf(jCurrentTimeMillis)});
                            }
                            for (int i3 = 0; i3 < arrayList.size(); i3++) {
                                Object[] objArr = (Object[]) arrayList.get(i3);
                                String str2 = (String) objArr[1];
                                int iIntValue3 = ((Integer) objArr[2]).intValue();
                                String str3 = (String) objArr[3];
                                String str4 = str2 + "#" + iIntValue3;
                                db.exec("INSERT OR REPLACE INTO chunk(id, module, doc_id, collection, ordinal, text, char_start, char_end, hash, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", new Object[]{str4, LegacyMigration.LEGACY_MODULE, str2, LegacyMigration.LEGACY_COLLECTION, Integer.valueOf(iIntValue3), str3, Integer.valueOf(((Integer) objArr[4]).intValue()), Integer.valueOf(((Integer) objArr[5]).intValue()), VectorStore.sha1(str3), Long.valueOf(jCurrentTimeMillis)});
                                byte[] bArrDecodeVector = LegacyMigration.decodeVector((String) objArr[6]);
                                if (bArrDecodeVector != null && bArrDecodeVector.length / 4 == LegacyMigration.EXPECT_DIM) {
                                    db.exec("INSERT OR REPLACE INTO vec(module, chunk_id, collection, model_id, dim, vec, updated_at) VALUES(?,?,?,?,?,?,?)", new Object[]{LegacyMigration.LEGACY_MODULE, str4, LegacyMigration.LEGACY_COLLECTION, "qwen3-embedding-0.6b-q8_0", Integer.valueOf(LegacyMigration.EXPECT_DIM), bArrDecodeVector, Long.valueOf(jCurrentTimeMillis)});
                                }
                            }
                            Db.Result resultQueryResult = db.queryResult("SELECT COUNT(*) AS c FROM chunk WHERE module=? AND collection=?", new Object[]{LegacyMigration.LEGACY_MODULE, LegacyMigration.LEGACY_COLLECTION});
                            if (resultQueryResult.rows.isEmpty()) {
                                i = 0;
                            } else {
                                i = 0;
                                if (resultQueryResult.rows.get(0)[0] instanceof Number) {
                                    iIntValue = ((Number) resultQueryResult.rows.get(0)[0]).intValue();
                                }
                                db.exec("INSERT OR REPLACE INTO vec_collection(module, collection, model_id, dim, chunk_count, updated_at) VALUES(?,?,?,?,?,?)", new Object[]{LegacyMigration.LEGACY_MODULE, LegacyMigration.LEGACY_COLLECTION, "qwen3-embedding-0.6b-q8_0", Integer.valueOf(LegacyMigration.EXPECT_DIM), Integer.valueOf(iIntValue), Long.valueOf(jCurrentTimeMillis)});
                            }
                            iIntValue = i;
                            db.exec("INSERT OR REPLACE INTO vec_collection(module, collection, model_id, dim, chunk_count, updated_at) VALUES(?,?,?,?,?,?)", new Object[]{LegacyMigration.LEGACY_MODULE, LegacyMigration.LEGACY_COLLECTION, "qwen3-embedding-0.6b-q8_0", Integer.valueOf(LegacyMigration.EXPECT_DIM), Integer.valueOf(iIntValue), Long.valueOf(jCurrentTimeMillis)});
                        }
                    });
                    setSetting(db, FLAG_KEY, "1");
                    return;
                }
                setSetting(db, FLAG_KEY, "1");
            }
        } catch (Throwable th) {
            Log.w(TAG, "旧知识库迁移失败（不影响启动，但历史笔记可能没有进新底座）：" + th, th);
            recordMigrationError(db, th);
        }
    }

    private static void recordMigrationError(Db db, Throwable th) {
        String strValueOf;
        if (db == null) {
            return;
        }
        if (th == null) {
            strValueOf = "未知错误";
        } else {
            try {
                strValueOf = String.valueOf(th.getMessage());
            } catch (Throwable th2) {
                Log.w(TAG, "迁移失败状态也写不进去（module_state 不可用）：" + th2);
                return;
            }
        }
        if (strValueOf.length() > 500) {
            strValueOf = strValueOf.substring(0, Diagnostics.MAX_LIMIT);
        }
        db.exec("INSERT OR REPLACE INTO module_state(module, key, value, updated_at) VALUES(?,?,?,?)", new Object[]{LEGACY_MODULE, ERROR_KEY, strValueOf, Long.valueOf(System.currentTimeMillis())});
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String docIdOf(String str) {
        String strSha1 = VectorStore.sha1(str);
        return strSha1.length() > 16 ? strSha1.substring(0, 16) : strSha1;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String titleOf(String str) {
        try {
            String name = new File(str).getName();
            int iLastIndexOf = name.lastIndexOf(46);
            return iLastIndexOf > 0 ? name.substring(0, iLastIndexOf) : name;
        } catch (Throwable th) {
            return str;
        }
    }

    static byte[] decodeVector(String str) {
        if (str == null || str.length() == 0) {
            return null;
        }
        try {
            byte[] bArrDecode = Base64.decode(str, 2);
            if (bArrDecode.length < 4 || bArrDecode.length % 4 != 0) {
                return null;
            }
            return bArrDecode;
        } catch (Throwable th) {
            return null;
        }
    }

    private static String getSetting(Db db, String str) {
        Object obj;
        try {
            Db.Result resultQueryResult = db.queryResult("SELECT value FROM setting WHERE key=?", new Object[]{str});
            if (!resultQueryResult.rows.isEmpty() && (obj = resultQueryResult.rows.get(0)[0]) != null) {
                return String.valueOf(obj);
            }
            return null;
        } catch (Throwable th) {
            Log.w(TAG, "读迁移标记失败（" + str + "）：" + th);
            return null;
        }
    }

    private static void setSetting(Db db, String str, String str2) {
        try {
            db.exec("INSERT OR REPLACE INTO setting(key, value, updated_at) VALUES(?,?,?)", new Object[]{str, str2, Long.valueOf(System.currentTimeMillis())});
        } catch (Throwable th) {
            Log.w(TAG, "写迁移标记失败（" + str + "）→ 下次启动会重跑整份迁移：" + th);
        }
    }

    private static String readAll(File file) {
        FileInputStream fileInputStream;
        Throwable th;
        try {
            fileInputStream = new FileInputStream(file);
            try {
                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
                while (true) {
                    int i = fileInputStream.read(bArr);
                    if (i <= 0) {
                        break;
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
                String str = new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                try {
                    fileInputStream.close();
                } catch (Throwable th2) {
                }
                return str;
            } catch (Throwable th3) {
                th = th3;
                try {
                    throw new RuntimeException("读取旧索引失败：" + file.getAbsolutePath() + "：" + th.getMessage(), th);
                } catch (Throwable th4) {
                    if (fileInputStream != null) {
                        try {
                            fileInputStream.close();
                        } catch (Throwable th5) {
                        }
                    }
                    throw th4;
                }
            }
        } catch (Throwable th6) {
            fileInputStream = null;
            th = th6;
        }
    }
}
