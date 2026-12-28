package com.local.workbench;

import com.local.workbench.kb.KbExtractor;
import com.local.workbench.pipeline.CloudPayload;
import java.security.MessageDigest;
import java.util.LinkedHashMap;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PcTasks {
    private static final Map<String, JSONObject> CACHE = new LinkedHashMap<String, JSONObject>(16, 0.75f, true) { // from class: com.local.workbench.PcTasks.1
        @Override // java.util.LinkedHashMap
        protected boolean removeEldestEntry(Map.Entry<String, JSONObject> entry) {
            return size() > 64;
        }
    };
    private static final int CACHE_MAX = 64;
    public static final int MAX_INPUT_CHARS = 2600;
    public static final int MAX_OUTPUT_TOKENS = 700;

    private PcTasks() {
    }

    public static boolean available() {
        try {
            return PcPrefs.allowPc() && PcChat.load() != null;
        } catch (Throwable th) {
            return false;
        }
    }

    public static JSONObject extract(String str, String str2, String str3) {
        if (str == null || str.trim().length() == 0 || !available()) {
            return null;
        }
        if (str.length() > 2600) {
            str = str.substring(0, 2600);
        }
        String strSha1 = sha1(str + "|" + nz(str2) + "|" + nz(str3));
        synchronized (CACHE) {
            JSONObject jSONObject = CACHE.get(strSha1);
            if (jSONObject != null) {
                return jSONObject;
            }
            StringBuilder sb = new StringBuilder();
            if (nz(str2).length() > 0) {
                sb.append("书名：").append(str2).append("\n");
            }
            if (nz(str3).length() > 0) {
                sb.append("章节：").append(str3).append("\n");
            }
            sb.append("正文：\n").append(str);
            long jCurrentTimeMillis = System.currentTimeMillis();
            JSONArray jSONArray = new JSONArray();
            try {
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("role", CloudPayload.ROLE_USER);
                jSONObject2.put("content", sb.toString());
                jSONArray.put(jSONObject2);
                PcChat.Result resultComplete = PcChat.complete(jSONArray, KbExtractor.SYSTEM, MAX_OUTPUT_TOKENS);
                if (!resultComplete.ok) {
                    return null;
                }
                JSONObject extraction = parseExtraction(resultComplete.text, System.currentTimeMillis() - jCurrentTimeMillis);
                if (extraction != null) {
                    synchronized (CACHE) {
                        CACHE.put(strSha1, extraction);
                    }
                }
                return extraction;
            } catch (Throwable th) {
                return null;
            }
        }
    }

    static JSONObject parseExtraction(String str, long j) {
        JSONObject jSONObject;
        JSONArray jSONArrayOptJSONArray;
        String str2 = "summary";
        try {
            String strExtractJsonObject = KbExtractor.extractJsonObject(str);
            if (strExtractJsonObject != null && strExtractJsonObject.length() != 0 && (jSONArrayOptJSONArray = (jSONObject = new JSONObject(strExtractJsonObject)).optJSONArray("points")) != null && jSONArrayOptJSONArray.length() != 0) {
                JSONArray jSONArray = new JSONArray();
                int iMin = Math.min(jSONArrayOptJSONArray.length(), 12);
                int i = 0;
                while (i < iMin) {
                    JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject == null) {
                        str2 = str2;
                    } else {
                        JSONObject jSONObject2 = new JSONObject();
                        jSONObject2.put(MagnetPlayerActivity.EXTRA_TITLE, clip(jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, ""), 40));
                        jSONObject2.put(str2, clip(jSONObjectOptJSONObject.optString(str2, ""), 300));
                        JSONArray jSONArray2 = new JSONArray();
                        JSONArray jSONArrayOptJSONArray2 = jSONObjectOptJSONObject.optJSONArray("bullets");
                        int iMin2 = jSONArrayOptJSONArray2 == null ? 0 : Math.min(jSONArrayOptJSONArray2.length(), 6);
                        int i2 = 0;
                        while (i2 < iMin2) {
                            int i3 = iMin2;
                            String strOptString = jSONArrayOptJSONArray2.optString(i2, "");
                            if (strOptString.length() > 0) {
                                jSONArray2.put(strOptString);
                            }
                            i2++;
                            iMin2 = i3;
                        }
                        jSONObject2.put("bullets", jSONArray2);
                        jSONArray.put(jSONObject2);
                    }
                    i++;
                    str2 = str2;
                }
                if (jSONArray.length() == 0) {
                    return null;
                }
                JSONArray jSONArray3 = new JSONArray();
                JSONArray jSONArrayOptJSONArray3 = jSONObject.optJSONArray("misconceptions");
                for (int i4 = 0; jSONArrayOptJSONArray3 != null && i4 < Math.min(jSONArrayOptJSONArray3.length(), 6); i4++) {
                    String strOptString2 = jSONArrayOptJSONArray3.optString(i4, "");
                    if (strOptString2.length() > 0) {
                        jSONArray3.put(strOptString2);
                    }
                }
                JSONArray jSONArray4 = new JSONArray();
                JSONArray jSONArrayOptJSONArray4 = jSONObject.optJSONArray("terms");
                for (int i5 = 0; jSONArrayOptJSONArray4 != null && i5 < Math.min(jSONArrayOptJSONArray4.length(), 12); i5++) {
                    String strOptString3 = jSONArrayOptJSONArray4.optString(i5, "");
                    if (strOptString3.length() > 0) {
                        jSONArray4.put(strOptString3);
                    }
                }
                JSONObject jSONObject3 = new JSONObject();
                jSONObject3.put("ok", true);
                jSONObject3.put("degraded", false);
                jSONObject3.put("points", jSONArray);
                jSONObject3.put("misconceptions", jSONArray3);
                jSONObject3.put("terms", jSONArray4);
                jSONObject3.put("rawText", str == null ? "" : str);
                jSONObject3.put("elapsedMs", j);
                jSONObject3.put("attempts", 1);
                jSONObject3.put("failReason", "");
                jSONObject3.put("by", "pc");
                return jSONObject3;
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    private static String clip(String str, int i) {
        String strTrim = str == null ? "" : str.trim();
        return strTrim.length() > i ? strTrim.substring(0, i) : strTrim;
    }

    private static String nz(String str) {
        return str == null ? "" : str;
    }

    private static String sha1(String str) {
        try {
            byte[] bArrDigest = MessageDigest.getInstance("SHA-1").digest(str.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder();
            for (byte b : bArrDigest) {
                sb.append(String.format("%02x", Byte.valueOf(b)));
            }
            return sb.toString();
        } catch (Throwable th) {
            return Integer.toHexString(str.hashCode());
        }
    }
}
