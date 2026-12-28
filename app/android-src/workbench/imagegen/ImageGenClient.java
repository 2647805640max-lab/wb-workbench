package com.local.workbench.imagegen;

import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.core.CoreApi;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ImageGenClient {
    public static final int CONNECT_TIMEOUT_MS = 15000;
    public static final int MAX_IMAGE_BYTES = 25165824;
    public static final int READ_TIMEOUT_MS = 300000;

    public static final class Result {
        public long elapsedMs;
        public String message = "";
        public boolean ok;
        public byte[] png;
    }

    private ImageGenClient() {
    }

    public static Result generate(ImageGenConfig imageGenConfig, String str, int i, int i2, int i3) {
        Result result = new Result();
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (imageGenConfig != null) {
            try {
                if (imageGenConfig.configured()) {
                    String string = "";
                    String strTrim = str == null ? "" : str.trim();
                    if (strTrim.length() == 0) {
                        result.message = "提示词为空";
                        return result;
                    }
                    if (strTrim.length() > 4000) {
                        strTrim = strTrim.substring(0, 4000);
                    }
                    JSONObject jSONObject = new JSONObject();
                    jSONObject.put("model", imageGenConfig.model);
                    jSONObject.put("prompt", strTrim);
                    jSONObject.put("n", 1);
                    jSONObject.put("size", Math.max(64, i) + "x" + Math.max(64, i2));
                    jSONObject.put("steps", Math.max(1, i3));
                    jSONObject.put("response_format", "b64_json");
                    JSONObject jSONObjectPostJson = postJson(imageGenConfig.generateUrl(), imageGenConfig.apiKey, jSONObject.toString());
                    byte[] bArrExtractImage = extractImage(jSONObjectPostJson, imageGenConfig.apiKey);
                    if (bArrExtractImage != null && bArrExtractImage.length != 0) {
                        result.ok = true;
                        result.png = bArrExtractImage;
                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                        return result;
                    }
                    StringBuilder sbAppend = new StringBuilder().append("服务返回里没有图片数据：");
                    if (jSONObjectPostJson != null) {
                        string = jSONObjectPostJson.toString();
                    }
                    result.message = sbAppend.append(clip(string, 200)).toString();
                    return result;
                }
            } catch (Throwable th) {
                result.message = "生成失败：" + (th.getMessage() == null ? String.valueOf(th) : th.getMessage());
                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                return result;
            }
        }
        result.message = "还没有配置生图服务地址（在生图页填 PC 服务或平台接口）";
        return result;
    }

    private static byte[] extractImage(JSONObject jSONObject, String str) throws Exception {
        if (jSONObject == null) {
            return null;
        }
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("data");
        JSONObject jSONObjectOptJSONObject = (jSONArrayOptJSONArray == null || jSONArrayOptJSONArray.length() <= 0) ? null : jSONArrayOptJSONArray.optJSONObject(0);
        if (jSONObjectOptJSONObject == null) {
            jSONObjectOptJSONObject = jSONObject.optJSONObject("data");
        }
        if (jSONObjectOptJSONObject != null) {
            jSONObject = jSONObjectOptJSONObject;
        }
        String strOptString = jSONObject.optString("b64_json", "");
        if (strOptString.length() > 0) {
            return Base64.getDecoder().decode(strOptString.replaceAll("\\s", ""));
        }
        String strOptString2 = jSONObject.optString(MagnetPlayerActivity.EXTRA_URL, "");
        if (strOptString2.length() > 0) {
            return download(strOptString2, str);
        }
        return null;
    }

    private static JSONObject postJson(String str, String str2, String str3) throws Exception {
        JSONObject jSONObject;
        HttpURLConnection httpURLConnection = null;
        try {
            HttpURLConnection httpURLConnection2 = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection2.setConnectTimeout(15000);
                httpURLConnection2.setReadTimeout(READ_TIMEOUT_MS);
                httpURLConnection2.setRequestMethod("POST");
                httpURLConnection2.setDoOutput(true);
                httpURLConnection2.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                if (str2 != null && str2.trim().length() > 0) {
                    httpURLConnection2.setRequestProperty("Authorization", "Bearer " + str2.trim());
                }
                OutputStream outputStream = httpURLConnection2.getOutputStream();
                try {
                    outputStream.write(str3.getBytes("UTF-8"));
                    outputStream.flush();
                    outputStream.close();
                    int responseCode = httpURLConnection2.getResponseCode();
                    String all = readAll((responseCode < 200 || responseCode >= 300) ? httpURLConnection2.getErrorStream() : httpURLConnection2.getInputStream());
                    try {
                        jSONObject = new JSONObject(all);
                    } catch (Throwable th) {
                        jSONObject = new JSONObject();
                        jSONObject.put("error", all);
                    }
                    if (responseCode < 200 || responseCode >= 300) {
                        jSONObject.put("httpStatus", responseCode);
                    }
                    if (httpURLConnection2 != null) {
                        try {
                            httpURLConnection2.disconnect();
                        } catch (Throwable th2) {
                        }
                    }
                    return jSONObject;
                } catch (Throwable th3) {
                    outputStream.close();
                    throw th3;
                }
            } catch (Throwable th4) {
                th = th4;
                httpURLConnection = httpURLConnection2;
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th5) {
                    }
                }
                throw th;
            }
        } catch (Throwable th6) {
            th = th6;
        }
    }

    private static byte[] download(String str, String str2) throws Exception {
        HttpURLConnection httpURLConnection = null;
        try {
            HttpURLConnection httpURLConnection2 = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection2.setConnectTimeout(15000);
                httpURLConnection2.setReadTimeout(READ_TIMEOUT_MS);
                httpURLConnection2.setRequestProperty("User-Agent", "WorkbenchImageGen/1.0");
                if (str2 != null && str2.trim().length() > 0) {
                    httpURLConnection2.setRequestProperty("Authorization", "Bearer " + str2.trim());
                }
                int responseCode = httpURLConnection2.getResponseCode();
                if (responseCode >= 200 && responseCode < 300) {
                    InputStream inputStream = httpURLConnection2.getInputStream();
                    try {
                        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                        byte[] bArr = new byte[CoreApi.MAX_META_BYTES];
                        do {
                            int i = inputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr, 0, i);
                        } while (byteArrayOutputStream.size() <= 25165824);
                        byte[] byteArray = byteArrayOutputStream.toByteArray();
                        inputStream.close();
                        if (httpURLConnection2 != null) {
                            try {
                                httpURLConnection2.disconnect();
                            } catch (Throwable th) {
                            }
                        }
                        return byteArray;
                    } catch (Throwable th2) {
                        inputStream.close();
                        throw th2;
                    }
                }
                if (httpURLConnection2 != null) {
                    try {
                        httpURLConnection2.disconnect();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            } catch (Throwable th4) {
                th = th4;
                httpURLConnection = httpURLConnection2;
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th5) {
                    }
                }
                throw th;
            }
        } catch (Throwable th6) {
            th = th6;
        }
    }

    private static String readAll(InputStream inputStream) throws Exception {
        if (inputStream == null) {
            return "";
        }
        try {
            ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
            byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
            while (true) {
                int i = inputStream.read(bArr);
                if (i <= 0) {
                    return new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                }
                byteArrayOutputStream.write(bArr, 0, i);
            }
        } finally {
            inputStream.close();
        }
    }

    private static String clip(String str, int i) {
        if (str == null) {
            return "";
        }
        return str.length() <= i ? str : str.substring(0, i) + "…";
    }
}
