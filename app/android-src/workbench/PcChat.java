package com.local.workbench;

import android.util.Base64;
import com.local.workbench.core.Core;
import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.pipeline.CloudPayload;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PcChat {
    static final long BASE_FAIL_TTL_MS = 15000;
    static final long BASE_TTL_MS = 180000;
    public static final String CFG_FILE = ".pc-bridge.md";
    public static final int CONNECT_TIMEOUT_MS = 8000;
    static final long COOLDOWN_MS = 15000;
    private static final String DEF_BASE = "https://203.0.113.10.example.com:8443";
    private static final String DEF_MODEL = "qwen36";
    private static final String DEF_TOKEN = "<WB_TOKEN>";
    static final String DISCOVER_URL = "https://api.github.com/repos/your-github-user/wb-bridge/contents/endpoint.json";
    public static final int READ_TIMEOUT_MS = 180000;
    public static final int SESSION_TIMEOUT_MS = 8000;
    private static final long STATUS_FAIL_TTL_MS = 3000;
    private static final long STATUS_TTL_MS = 8000;
    public static final int TASK_CONNECT_TIMEOUT_MS = 8000;
    public static final int TASK_READ_TIMEOUT_MS = 20000;
    private static volatile long sBaseAt;
    private static volatile List<String> sCandidates;
    private static volatile String sChosenBase;
    private static volatile String sChosenName;
    private static volatile long sCooldownUntil;
    private static volatile JSONObject sStatus;
    private static volatile long sStatusAt;

    public static final class Cfg {
        public String base = "";
        public String token = "";
        public String model = "";
    }

    public static final class Result {
        public long elapsedMs;
        public boolean ok;
        public int rounds;
        public String error = "";
        public String kind = "other";
        public String text = "";
    }

    private PcChat() {
    }

    private static String readConfigText() {
        try {
            Core core = Core.get();
            if (core != null) {
                try {
                    String str = core.vault().read(CFG_FILE);
                    if (str != null && str.trim().length() > 0) {
                        return str;
                    }
                } catch (Throwable th) {
                }
            }
        } catch (Throwable th2) {
        }
        String[] strArr = {"/sdcard/Documents/DSH-Notes/.pc-bridge.md", "/storage/emulated/0/Documents/DSH-Notes/.pc-bridge.md"};
        for (int i = 0; i < 2; i++) {
            try {
                File file = new File(strArr[i]);
                if (file.isFile() && file.length() > 0 && file.length() <= 262144) {
                    ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                    FileInputStream fileInputStream = new FileInputStream(file);
                    try {
                        byte[] bArr = new byte[4096];
                        while (true) {
                            int i2 = fileInputStream.read(bArr);
                            if (i2 > 0) {
                                byteArrayOutputStream.write(bArr, 0, i2);
                            } else {
                                try {
                                    break;
                                } catch (Throwable th3) {
                                }
                            }
                        }
                        fileInputStream.close();
                        String str2 = new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                        if (str2.trim().length() > 0) {
                            return str2;
                        }
                    } catch (Throwable th4) {
                        try {
                            fileInputStream.close();
                        } catch (Throwable th5) {
                        }
                        throw th4;
                    }
                }
            } catch (Throwable th6) {
            }
        }
        return null;
    }

    public static Cfg load() {
        int iIndexOf;
        try {
            String configText = readConfigText();
            if (configText != null && configText.trim().length() != 0) {
                Cfg cfg = new Cfg();
                String[] strArrSplit = configText.split("\r?\n");
                int length = strArrSplit.length;
                for (int i = 0; i < length; i++) {
                    String str = strArrSplit[i];
                    String strTrim = str == null ? "" : str.trim();
                    if (strTrim.length() != 0 && strTrim.charAt(0) != '#' && (iIndexOf = strTrim.indexOf(58)) > 0) {
                        String lowerCase = strTrim.substring(0, iIndexOf).trim().toLowerCase();
                        String strTrim2 = strTrim.substring(iIndexOf + 1).trim();
                        if ("base".equals(lowerCase)) {
                            cfg.base = strTrim2;
                        } else if ("token".equals(lowerCase)) {
                            cfg.token = strTrim2;
                        } else if ("model".equals(lowerCase)) {
                            cfg.model = strTrim2;
                        }
                    }
                }
                return cfg;
            }
            Cfg cfg2 = new Cfg();
            cfg2.base = DEF_BASE;
            cfg2.token = DEF_TOKEN;
            cfg2.model = DEF_MODEL;
            return cfg2;
        } catch (Throwable th) {
            return null;
        }
    }

    static List<String> candidates(Cfg cfg) {
        List<String> listFetchCandidates;
        ArrayList arrayList = new ArrayList();
        long jCurrentTimeMillis = System.currentTimeMillis();
        List<String> list = sCandidates;
        if ((list == null || jCurrentTimeMillis - sBaseAt > BASE_TTL_MS) && (listFetchCandidates = fetchCandidates()) != null && !listFetchCandidates.isEmpty()) {
            sCandidates = listFetchCandidates;
            list = listFetchCandidates;
        }
        if (list != null) {
            arrayList.addAll(list);
        }
        if (cfg != null && cfg.base != null && cfg.base.startsWith("http") && !arrayList.contains(cfg.base)) {
            arrayList.add(cfg.base);
        }
        return arrayList;
    }

    private static List<String> fetchCandidates() {
        HttpURLConnection httpURLConnection;
        try {
            httpURLConnection = (HttpURLConnection) new URL("https://api.github.com/repos/your-github-user/wb-bridge/contents/endpoint.json?_=" + System.currentTimeMillis()).openConnection();
            try {
                httpURLConnection.setConnectTimeout(4000);
                httpURLConnection.setReadTimeout(4000);
                httpURLConnection.setRequestProperty("Accept", "application/vnd.github+json");
                httpURLConnection.setRequestProperty("User-Agent", "workbench-pcchat");
                if (httpURLConnection.getResponseCode() >= 200 && httpURLConnection.getResponseCode() < 300) {
                    String strReplaceAll = new JSONObject(readAll(httpURLConnection.getInputStream())).optString("content", "").replaceAll("\\s", "");
                    if (strReplaceAll.length() == 0) {
                        if (httpURLConnection != null) {
                            try {
                                httpURLConnection.disconnect();
                            } catch (Throwable th) {
                            }
                        }
                        return null;
                    }
                    JSONObject jSONObject = new JSONObject(new String(Base64.decode(strReplaceAll, 0), StandardCharsets.UTF_8));
                    ArrayList arrayList = new ArrayList();
                    JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("candidates");
                    if (jSONArrayOptJSONArray != null) {
                        for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                            String strOptString = jSONObjectOptJSONObject == null ? "" : jSONObjectOptJSONObject.optString("base", "");
                            if (strOptString.startsWith("http") && !arrayList.contains(strOptString)) {
                                arrayList.add(strOptString);
                            }
                        }
                    }
                    if (arrayList.isEmpty()) {
                        String strOptString2 = jSONObject.optString("base", "");
                        if (strOptString2.startsWith("http")) {
                            arrayList.add(strOptString2);
                        }
                    }
                    ArrayList arrayList2 = arrayList.isEmpty() ? null : arrayList;
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th2) {
                        }
                    }
                    return arrayList2;
                }
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            } catch (Throwable th4) {
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th5) {
                    }
                }
                return null;
            }
        } catch (Throwable th6) {
            httpURLConnection = null;
        }
    }

    static String chooseBase(Cfg cfg) {
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (sChosenBase != null && jCurrentTimeMillis - sBaseAt < BASE_TTL_MS) {
            return sChosenBase;
        }
        if (sChosenBase == null && jCurrentTimeMillis - sBaseAt < 15000) {
            return null;
        }
        String strTrimBase = cfg == null ? "" : trimBase(cfg.base);
        if (strTrimBase.length() > 0 && isSafeBase(strTrimBase) && probeHealth(strTrimBase, cfg)) {
            sChosenBase = strTrimBase;
            sBaseAt = jCurrentTimeMillis;
            PcPrefs.setLastBase(strTrimBase);
            return strTrimBase;
        }
        List<String> listCandidates = candidates(cfg);
        String strLastBase = PcPrefs.lastBase();
        if (strLastBase != null && strLastBase.startsWith("http") && !listCandidates.contains(strLastBase)) {
            listCandidates.add(strLastBase);
        }
        for (String str : listCandidates) {
            if (probeHealth(str, cfg)) {
                sChosenBase = str;
                sBaseAt = jCurrentTimeMillis;
                PcPrefs.setLastBase(str);
                return str;
            }
        }
        sChosenBase = null;
        sBaseAt = jCurrentTimeMillis;
        return null;
    }

    private static boolean probeHealth(String str, Cfg cfg) {
        if (!isSafeBase(str)) {
            return false;
        }
        HttpURLConnection httpURLConnection = null;
        try {
            HttpURLConnection httpURLConnection2 = (HttpURLConnection) new URL(trimBase(str) + "/api/health").openConnection();
            try {
                httpURLConnection2.setConnectTimeout(4000);
                httpURLConnection2.setReadTimeout(4000);
                httpURLConnection2.setRequestProperty("User-Agent", "workbench-pcchat");
                if (cfg != null && cfg.token != null && cfg.token.length() > 0) {
                    httpURLConnection2.setRequestProperty("X-WB-Token", cfg.token);
                }
                boolean z = httpURLConnection2.getResponseCode() == 200;
                if (httpURLConnection2 != null) {
                    try {
                        httpURLConnection2.disconnect();
                    } catch (Throwable th) {
                    }
                }
                return z;
            } catch (Throwable th2) {
                httpURLConnection = httpURLConnection2;
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th3) {
                    }
                }
                return false;
            }
        } catch (Throwable th4) {
        }
    }

    static boolean isSafeBase(String str) {
        String host;
        int iIndexOf;
        int i;
        if (str == null) {
            return false;
        }
        try {
            URL url = new URL(str.trim());
            String lowerCase = url.getProtocol() == null ? "" : url.getProtocol().toLowerCase();
            if ("https".equals(lowerCase)) {
                return true;
            }
            if ("http".equals(lowerCase) && (host = url.getHost()) != null && host.length() != 0) {
                if ("localhost".equalsIgnoreCase(host) || "127.0.0.1".equals(host) || host.startsWith("10.") || host.startsWith("192.168.") || host.startsWith("100.")) {
                    return true;
                }
                return host.startsWith("172.") && (iIndexOf = host.indexOf(46, 4)) > 4 && (i = Integer.parseInt(host.substring(4, iIndexOf))) >= 16 && i <= 31;
            }
            return false;
        } catch (Throwable th) {
            return false;
        }
    }

    private static String trimBase(String str) {
        String strTrim = str == null ? "" : str.trim();
        while (strTrim.endsWith("/")) {
            strTrim = strTrim.substring(0, strTrim.length() - 1);
        }
        return strTrim;
    }

    private static void invalidateBase() {
        sChosenBase = null;
        sBaseAt = 0L;
        sCandidates = null;
    }

    public static Result chat(JSONArray jSONArray, String str, int i, OutputStream outputStream) {
        return chat(jSONArray, str, i, outputStream, null);
    }

    public static Result chat(JSONArray jSONArray, String str, int i, OutputStream outputStream, String str2) {
        Cfg cfgLoad = load();
        if (cfgLoad == null) {
            Result result = new Result();
            result.error = "还没配置 PC 地址（在「PC 算力 → 连接配置」里填好并保存）";
            return result;
        }
        if (System.currentTimeMillis() < sCooldownUntil) {
            Result result2 = new Result();
            result2.error = "PC 刚刚没连上，先冷却一会儿再试";
            result2.kind = "cooldown";
            return result2;
        }
        String strChooseBase = chooseBase(cfgLoad);
        if (strChooseBase == null) {
            Result result3 = new Result();
            result3.error = "候选地址都探不通（Tailscale / 隧道都没响应，PC 上的服务可能没起）";
            result3.kind = "dns";
            sCooldownUntil = System.currentTimeMillis() + 15000;
            return result3;
        }
        Result resultStreamAgent = streamAgent(cfgLoad, strChooseBase, jSONArray, str, i, outputStream, str2);
        if (!resultStreamAgent.ok && "http".equals(resultStreamAgent.kind) && resultStreamAgent.error.indexOf("404") >= 0) {
            Result resultSyncChat = syncChat(cfgLoad, strChooseBase, jSONArray, str, i, outputStream, str2, 8000, READ_TIMEOUT_MS);
            if (resultSyncChat.ok) {
                resultStreamAgent = resultSyncChat;
            }
        }
        if (resultStreamAgent.ok) {
            sCooldownUntil = 0L;
            persistBase(strChooseBase, cfgLoad);
        } else if (!"cancelled".equals(resultStreamAgent.kind)) {
            sCooldownUntil = System.currentTimeMillis() + 15000;
            invalidateBase();
        }
        return resultStreamAgent;
    }

    public static Result complete(JSONArray jSONArray, String str, int i) {
        return complete(jSONArray, str, i, 8000, TASK_READ_TIMEOUT_MS);
    }

    public static Result complete(JSONArray jSONArray, String str, int i, int i2, int i3) {
        Cfg cfgLoad = load();
        if (cfgLoad == null) {
            Result result = new Result();
            result.error = "还没配置 PC 地址";
            return result;
        }
        if (System.currentTimeMillis() < sCooldownUntil) {
            Result result2 = new Result();
            result2.error = "PC 刚刚没连上，先冷却一会儿再试";
            result2.kind = "cooldown";
            return result2;
        }
        String strChooseBase = chooseBase(cfgLoad);
        if (strChooseBase == null) {
            Result result3 = new Result();
            result3.error = "候选地址都探不通";
            result3.kind = "dns";
            return result3;
        }
        Result resultSyncChat = syncChat(cfgLoad, strChooseBase, jSONArray, str, i, null, null, i2, i3);
        if (resultSyncChat.ok) {
            sCooldownUntil = 0L;
        } else if (!"cancelled".equals(resultSyncChat.kind)) {
            sCooldownUntil = System.currentTimeMillis() + 15000;
        }
        return resultSyncChat;
    }

    public static JSONObject createSession() {
        return sessionRequest("POST", "/api/sessions", "{}");
    }

    public static JSONObject lastSession() {
        return sessionRequest("GET", "/api/sessions/last", null);
    }

    public static JSONObject status() {
        long jCurrentTimeMillis = System.currentTimeMillis();
        JSONObject jSONObject = sStatus;
        if (jSONObject != null) {
            if (jCurrentTimeMillis - sStatusAt < (jSONObject.optBoolean("ok", false) ? STATUS_TTL_MS : STATUS_FAIL_TTL_MS)) {
                return jSONObject;
            }
        }
        JSONObject jSONObjectFetchStatus = fetchStatus();
        sStatus = jSONObjectFetchStatus;
        sStatusAt = jCurrentTimeMillis;
        return jSONObjectFetchStatus;
    }

    /* JADX WARN: Code duplicated, block: B:100:0x01c0 A[Catch: all -> 0x0200, TRY_LEAVE, TryCatch #0 {all -> 0x0200, blocks: (B:53:0x0144, B:54:0x014a, B:60:0x015c, B:65:0x0169, B:75:0x017f, B:86:0x019b, B:94:0x01ae, B:98:0x01bb, B:100:0x01c0, B:97:0x01b6, B:85:0x0197, B:79:0x0188, B:64:0x0165, B:59:0x0156), top: B:144:0x0144 }] */
    /* JADX WARN: Code duplicated, block: B:103:0x01e1  */
    /* JADX WARN: Code duplicated, block: B:106:0x01e6 A[Catch: all -> 0x01fe, TryCatch #12 {all -> 0x01fe, blocks: (B:102:0x01c8, B:106:0x01e6, B:110:0x01f2), top: B:166:0x01c8 }] */
    /* JADX WARN: Code duplicated, block: B:109:0x01f1  */
    /* JADX WARN: Code duplicated, block: B:144:0x0144 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:151:0x00c5 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:160:0x0218 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:162:0x01f8 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:25:0x009e A[Catch: all -> 0x008d, TRY_ENTER, TRY_LEAVE, TryCatch #5 {all -> 0x008d, blocks: (B:16:0x007d, B:18:0x0085, B:25:0x009e, B:40:0x011d), top: B:153:0x007d }] */
    /* JADX WARN: Code duplicated, block: B:31:0x00cb A[Catch: all -> 0x0205, TRY_ENTER, TRY_LEAVE, TryCatch #3 {all -> 0x0205, blocks: (B:14:0x0065, B:22:0x0096, B:31:0x00cb, B:36:0x0111, B:43:0x0124, B:47:0x012f, B:35:0x010b), top: B:149:0x0065 }] */
    /* JADX WARN: Code duplicated, block: B:34:0x0109  */
    /* JADX WARN: Code duplicated, block: B:35:0x010b A[Catch: all -> 0x0205, TRY_ENTER, TryCatch #3 {all -> 0x0205, blocks: (B:14:0x0065, B:22:0x0096, B:31:0x00cb, B:36:0x0111, B:43:0x0124, B:47:0x012f, B:35:0x010b), top: B:149:0x0065 }] */
    /* JADX WARN: Code duplicated, block: B:42:0x0122  */
    /* JADX WARN: Code duplicated, block: B:46:0x012b  */
    /* JADX WARN: Code duplicated, block: B:47:0x012f A[Catch: all -> 0x0205, TRY_ENTER, TRY_LEAVE, TryCatch #3 {all -> 0x0205, blocks: (B:14:0x0065, B:22:0x0096, B:31:0x00cb, B:36:0x0111, B:43:0x0124, B:47:0x012f, B:35:0x010b), top: B:149:0x0065 }] */
    /* JADX WARN: Code duplicated, block: B:57:0x0151  */
    /* JADX WARN: Code duplicated, block: B:58:0x0154  */
    /* JADX WARN: Code duplicated, block: B:63:0x0163  */
    /* JADX WARN: Code duplicated, block: B:64:0x0165 A[Catch: all -> 0x0200, TRY_ENTER, TryCatch #0 {all -> 0x0200, blocks: (B:53:0x0144, B:54:0x014a, B:60:0x015c, B:65:0x0169, B:75:0x017f, B:86:0x019b, B:94:0x01ae, B:98:0x01bb, B:100:0x01c0, B:97:0x01b6, B:85:0x0197, B:79:0x0188, B:64:0x0165, B:59:0x0156), top: B:144:0x0144 }] */
    /* JADX WARN: Code duplicated, block: B:68:0x0170  */
    /* JADX WARN: Code duplicated, block: B:71:0x0177  */
    /* JADX WARN: Code duplicated, block: B:74:0x017e  */
    /* JADX WARN: Code duplicated, block: B:78:0x0186  */
    /* JADX WARN: Code duplicated, block: B:79:0x0188 A[Catch: all -> 0x0200, TRY_ENTER, TRY_LEAVE, TryCatch #0 {all -> 0x0200, blocks: (B:53:0x0144, B:54:0x014a, B:60:0x015c, B:65:0x0169, B:75:0x017f, B:86:0x019b, B:94:0x01ae, B:98:0x01bb, B:100:0x01c0, B:97:0x01b6, B:85:0x0197, B:79:0x0188, B:64:0x0165, B:59:0x0156), top: B:144:0x0144 }] */
    /* JADX WARN: Code duplicated, block: B:81:0x018e A[Catch: all -> 0x0179, TRY_ENTER, TRY_LEAVE, TryCatch #7 {all -> 0x0179, blocks: (B:69:0x0171, B:81:0x018e, B:90:0x01a5), top: B:156:0x0171 }] */
    /* JADX WARN: Code duplicated, block: B:84:0x0195  */
    /* JADX WARN: Code duplicated, block: B:85:0x0197 A[Catch: all -> 0x0200, TRY_ENTER, TryCatch #0 {all -> 0x0200, blocks: (B:53:0x0144, B:54:0x014a, B:60:0x015c, B:65:0x0169, B:75:0x017f, B:86:0x019b, B:94:0x01ae, B:98:0x01bb, B:100:0x01c0, B:97:0x01b6, B:85:0x0197, B:79:0x0188, B:64:0x0165, B:59:0x0156), top: B:144:0x0144 }] */
    /* JADX WARN: Code duplicated, block: B:89:0x01a4  */
    /* JADX WARN: Code duplicated, block: B:93:0x01ad  */
    /* JADX WARN: Code duplicated, block: B:97:0x01b6 A[Catch: all -> 0x0200, TryCatch #0 {all -> 0x0200, blocks: (B:53:0x0144, B:54:0x014a, B:60:0x015c, B:65:0x0169, B:75:0x017f, B:86:0x019b, B:94:0x01ae, B:98:0x01bb, B:100:0x01c0, B:97:0x01b6, B:85:0x0197, B:79:0x0188, B:64:0x0165, B:59:0x0156), top: B:144:0x0144 }] */
    private static JSONObject fetchStatus() {
        String str;
        JSONObject jSONObject;
        HttpURLConnection httpURLConnection;
        Throwable th;
        JSONObject jSONObjectOptJSONObject;
        JSONObject jSONObjectOptJSONObject2;
        JSONObject jSONObjectOptJSONObject3;
        JSONObject jSONObjectOptJSONObject4;
        JSONObject jSONObject2;
        String strOptString;
        String str2;
        String strOptString2;
        String strOptString3;
        long jOptLong;
        String strOptString4;
        boolean z;
        JSONArray jSONArrayOptJSONArray;
        String strOptString5;
        boolean z2;
        boolean z3;
        String str3 = "at";
        JSONObject jSONObject3 = new JSONObject();
        try {
            Cfg cfgLoad = load();
            if (cfgLoad == null) {
                jSONObject3.put("ok", false);
                jSONObject3.put("error", "no_config");
                jSONObject3.put("at", System.currentTimeMillis());
                return jSONObject3;
            }
            String strChooseBase = chooseBase(cfgLoad);
            if (strChooseBase == null) {
                jSONObject3.put("ok", false);
                jSONObject3.put("error", "offline");
                jSONObject3.put("at", System.currentTimeMillis());
                return jSONObject3;
            }
            try {
                HttpURLConnection httpURLConnection2 = (HttpURLConnection) new URL(trimBase(strChooseBase) + "/api/status").openConnection();
                try {
                    httpURLConnection2.setConnectTimeout(4000);
                    httpURLConnection2.setReadTimeout(4000);
                    httpURLConnection2.setRequestProperty("User-Agent", "workbench-pcchat");
                    httpURLConnection2.setRequestProperty("Accept", "application/json");
                    if (cfgLoad.token == null) {
                        if (httpURLConnection2.getResponseCode() != 200) {
                            jSONObject3.put("ok", false);
                            jSONObject3.put("error", "http_" + httpURLConnection2.getResponseCode());
                            jSONObject3.put("at", System.currentTimeMillis());
                            if (httpURLConnection2 != null) {
                                httpURLConnection2.disconnect();
                            }
                            return jSONObject3;
                        }
                        JSONObject jSONObject4 = new JSONObject(readAll(httpURLConnection2.getInputStream()));
                        jSONObjectOptJSONObject = jSONObject4.optJSONObject("runtime");
                        jSONObjectOptJSONObject2 = jSONObject4.optJSONObject("gpu");
                        jSONObjectOptJSONObject3 = jSONObject4.optJSONObject("llm");
                        jSONObjectOptJSONObject4 = jSONObject4.optJSONObject("comfy");
                        jSONObject2 = new JSONObject();
                        jSONObject2.put("ok", true);
                        jSONObject2.put("at", System.currentTimeMillis());
                        jSONObject2.put("base", strChooseBase);
                        if (jSONObjectOptJSONObject == null) {
                            strOptString = "";
                        } else {
                            strOptString = jSONObjectOptJSONObject.optString("model_name", "");
                        }
                        str2 = strOptString;
                        if (strOptString.length() == 0) {
                            strOptString2 = str2;
                        } else {
                            strOptString2 = str2;
                        }
                        jSONObject2.put("model", strOptString2);
                        if (jSONObjectOptJSONObject == null) {
                            strOptString3 = "";
                        } else {
                            strOptString3 = jSONObjectOptJSONObject.optString("alias", "");
                        }
                        jSONObject2.put("alias", strOptString3);
                        jSONObject = jSONObject3;
                        jSONObject2.put("n_ctx", jSONObjectOptJSONObject != null ? jSONObjectOptJSONObject.optLong("n_ctx", 0L) : 0L);
                        if (jSONObjectOptJSONObject == null) {
                            jOptLong = 0;
                        } else {
                            jOptLong = jSONObjectOptJSONObject.optLong("n_params", 0L);
                        }
                        jSONObject2.put("n_params", jOptLong);
                        if (jSONObjectOptJSONObject == null) {
                            strOptString4 = "";
                        } else {
                            strOptString4 = jSONObjectOptJSONObject.optString("quant", "");
                        }
                        jSONObject2.put("quant", strOptString4);
                        if (jSONObjectOptJSONObject != null) {
                            z = false;
                            jSONObject2.put("vision", z);
                            if (jSONObjectOptJSONObject == null) {
                                jSONArrayOptJSONArray = null;
                            } else {
                                jSONArrayOptJSONArray = jSONObjectOptJSONObject.optJSONArray("modalities");
                            }
                            if (jSONArrayOptJSONArray != null) {
                                jSONObject2.put("modalities", jSONArrayOptJSONArray);
                            }
                            if (jSONObjectOptJSONObject == null) {
                                strOptString5 = "";
                            } else {
                                strOptString5 = jSONObjectOptJSONObject.optString("reasoning_budget", "");
                            }
                            jSONObject2.put("reasoning_budget", strOptString5);
                            if (jSONObjectOptJSONObject3 == null) {
                                z2 = false;
                            } else {
                                z2 = false;
                            }
                            jSONObject2.put("llm_up", z2);
                            jSONObject2.put("llm_model", jSONObjectOptJSONObject3 != null ? jSONObjectOptJSONObject3.optString("model", "") : "");
                            if (jSONObjectOptJSONObject2 != null) {
                                JSONObject jSONObject5 = new JSONObject();
                                str = "ok";
                                jSONObject5.put("used_mb", jSONObjectOptJSONObject2.optLong("used_mb", 0L));
                                jSONObject5.put("total_mb", jSONObjectOptJSONObject2.optLong("total_mb", 0L));
                                jSONObject5.put("free_mb", jSONObjectOptJSONObject2.optLong("free_mb", 0L));
                                jSONObject2.put("gpu", jSONObject5);
                            } else {
                                str = "ok";
                            }
                            if (jSONObjectOptJSONObject4 == null) {
                                z3 = false;
                            } else {
                                z3 = false;
                            }
                            jSONObject2.put("comfy_up", z3);
                            if (httpURLConnection2 != null) {
                                httpURLConnection2.disconnect();
                            }
                            return jSONObject2;
                        }
                        if (jSONObjectOptJSONObject.optBoolean("vision", false)) {
                            z = true;
                        } else {
                            z = false;
                        }
                        jSONObject2.put("vision", z);
                        if (jSONObjectOptJSONObject == null) {
                            jSONArrayOptJSONArray = null;
                        } else {
                            jSONArrayOptJSONArray = jSONObjectOptJSONObject.optJSONArray("modalities");
                        }
                        if (jSONArrayOptJSONArray != null) {
                            jSONObject2.put("modalities", jSONArrayOptJSONArray);
                        }
                        if (jSONObjectOptJSONObject == null) {
                            strOptString5 = "";
                        } else {
                            strOptString5 = jSONObjectOptJSONObject.optString("reasoning_budget", "");
                        }
                        jSONObject2.put("reasoning_budget", strOptString5);
                        if (jSONObjectOptJSONObject3 == null) {
                            z2 = false;
                        } else {
                            z2 = false;
                        }
                        jSONObject2.put("llm_up", z2);
                        jSONObject2.put("llm_model", jSONObjectOptJSONObject3 != null ? jSONObjectOptJSONObject3.optString("model", "") : "");
                        if (jSONObjectOptJSONObject2 != null) {
                            JSONObject jSONObject6 = new JSONObject();
                            str = "ok";
                            jSONObject6.put("used_mb", jSONObjectOptJSONObject2.optLong("used_mb", 0L));
                            jSONObject6.put("total_mb", jSONObjectOptJSONObject2.optLong("total_mb", 0L));
                            jSONObject6.put("free_mb", jSONObjectOptJSONObject2.optLong("free_mb", 0L));
                            jSONObject2.put("gpu", jSONObject6);
                        } else {
                            str = "ok";
                        }
                        if (jSONObjectOptJSONObject4 == null) {
                            z3 = false;
                        } else {
                            z3 = false;
                        }
                        jSONObject2.put("comfy_up", z3);
                        if (httpURLConnection2 != null) {
                            httpURLConnection2.disconnect();
                        }
                        return jSONObject2;
                        str = "ok";
                        jSONObject = jSONObject3;
                        th = th;
                        httpURLConnection = httpURLConnection2;
                        if (httpURLConnection != null) {
                            httpURLConnection.disconnect();
                        }
                        throw th;
                    }
                    try {
                        if (cfgLoad.token.length() > 0) {
                            httpURLConnection2.setRequestProperty("X-WB-Token", cfgLoad.token);
                        }
                        if (httpURLConnection2.getResponseCode() != 200) {
                            jSONObject3.put("ok", false);
                            jSONObject3.put("error", "http_" + httpURLConnection2.getResponseCode());
                            jSONObject3.put("at", System.currentTimeMillis());
                            if (httpURLConnection2 != null) {
                                try {
                                    httpURLConnection2.disconnect();
                                } catch (Throwable th2) {
                                }
                            }
                            return jSONObject3;
                        }
                        JSONObject jSONObject7 = new JSONObject(readAll(httpURLConnection2.getInputStream()));
                        jSONObjectOptJSONObject = jSONObject7.optJSONObject("runtime");
                        jSONObjectOptJSONObject2 = jSONObject7.optJSONObject("gpu");
                        jSONObjectOptJSONObject3 = jSONObject7.optJSONObject("llm");
                        jSONObjectOptJSONObject4 = jSONObject7.optJSONObject("comfy");
                        jSONObject2 = new JSONObject();
                        jSONObject2.put("ok", true);
                        jSONObject2.put("at", System.currentTimeMillis());
                        jSONObject2.put("base", strChooseBase);
                        if (jSONObjectOptJSONObject == null) {
                            strOptString = "";
                        } else {
                            strOptString = jSONObjectOptJSONObject.optString("model_name", "");
                        }
                        str2 = strOptString;
                        if (strOptString.length() == 0 || jSONObjectOptJSONObject3 == null) {
                            strOptString2 = str2;
                        } else {
                            strOptString2 = jSONObjectOptJSONObject3.optString("model", "");
                        }
                        jSONObject2.put("model", strOptString2);
                        if (jSONObjectOptJSONObject == null) {
                            strOptString3 = "";
                        } else {
                            strOptString3 = jSONObjectOptJSONObject.optString("alias", "");
                        }
                        try {
                            jSONObject2.put("alias", strOptString3);
                            jSONObject = jSONObject3;
                            if (jSONObjectOptJSONObject != null) {
                                try {
                                } catch (Throwable th3) {
                                    th = th3;
                                    str = "ok";
                                }
                            }
                            jSONObject2.put("n_ctx", jSONObjectOptJSONObject != null ? jSONObjectOptJSONObject.optLong("n_ctx", 0L) : 0L);
                            if (jSONObjectOptJSONObject == null) {
                                jOptLong = 0;
                            } else {
                                jOptLong = jSONObjectOptJSONObject.optLong("n_params", 0L);
                            }
                            jSONObject2.put("n_params", jOptLong);
                            if (jSONObjectOptJSONObject == null) {
                                strOptString4 = "";
                            } else {
                                strOptString4 = jSONObjectOptJSONObject.optString("quant", "");
                            }
                            jSONObject2.put("quant", strOptString4);
                            if (jSONObjectOptJSONObject != null) {
                                z = false;
                                jSONObject2.put("vision", z);
                                if (jSONObjectOptJSONObject == null) {
                                    jSONArrayOptJSONArray = null;
                                } else {
                                    jSONArrayOptJSONArray = jSONObjectOptJSONObject.optJSONArray("modalities");
                                }
                                if (jSONArrayOptJSONArray != null) {
                                    jSONObject2.put("modalities", jSONArrayOptJSONArray);
                                }
                                if (jSONObjectOptJSONObject == null) {
                                    strOptString5 = "";
                                } else {
                                    strOptString5 = jSONObjectOptJSONObject.optString("reasoning_budget", "");
                                }
                                jSONObject2.put("reasoning_budget", strOptString5);
                                if (jSONObjectOptJSONObject3 == null) {
                                    z2 = false;
                                } else {
                                    z2 = false;
                                }
                                jSONObject2.put("llm_up", z2);
                                jSONObject2.put("llm_model", jSONObjectOptJSONObject3 != null ? jSONObjectOptJSONObject3.optString("model", "") : "");
                                if (jSONObjectOptJSONObject2 != null) {
                                    JSONObject jSONObject8 = new JSONObject();
                                    str = "ok";
                                    jSONObject8.put("used_mb", jSONObjectOptJSONObject2.optLong("used_mb", 0L));
                                    jSONObject8.put("total_mb", jSONObjectOptJSONObject2.optLong("total_mb", 0L));
                                    jSONObject8.put("free_mb", jSONObjectOptJSONObject2.optLong("free_mb", 0L));
                                    jSONObject2.put("gpu", jSONObject8);
                                } else {
                                    str = "ok";
                                }
                                if (jSONObjectOptJSONObject4 == null) {
                                    z3 = false;
                                } else {
                                    z3 = false;
                                }
                                jSONObject2.put("comfy_up", z3);
                                if (httpURLConnection2 != null) {
                                    httpURLConnection2.disconnect();
                                }
                                return jSONObject2;
                            }
                            try {
                                if (jSONObjectOptJSONObject.optBoolean("vision", false)) {
                                    z = true;
                                } else {
                                    z = false;
                                }
                                jSONObject2.put("vision", z);
                                if (jSONObjectOptJSONObject == null) {
                                    jSONArrayOptJSONArray = null;
                                } else {
                                    jSONArrayOptJSONArray = jSONObjectOptJSONObject.optJSONArray("modalities");
                                }
                                if (jSONArrayOptJSONArray != null) {
                                    jSONObject2.put("modalities", jSONArrayOptJSONArray);
                                }
                                if (jSONObjectOptJSONObject == null) {
                                    strOptString5 = "";
                                } else {
                                    strOptString5 = jSONObjectOptJSONObject.optString("reasoning_budget", "");
                                }
                                jSONObject2.put("reasoning_budget", strOptString5);
                                if (jSONObjectOptJSONObject3 == null && jSONObjectOptJSONObject3.optBoolean("up", false)) {
                                    z2 = true;
                                } else {
                                    z2 = false;
                                }
                                jSONObject2.put("llm_up", z2);
                                jSONObject2.put("llm_model", jSONObjectOptJSONObject3 != null ? jSONObjectOptJSONObject3.optString("model", "") : "");
                                if (jSONObjectOptJSONObject2 != null) {
                                    JSONObject jSONObject9 = new JSONObject();
                                    str = "ok";
                                    try {
                                        jSONObject9.put("used_mb", jSONObjectOptJSONObject2.optLong("used_mb", 0L));
                                        jSONObject9.put("total_mb", jSONObjectOptJSONObject2.optLong("total_mb", 0L));
                                        jSONObject9.put("free_mb", jSONObjectOptJSONObject2.optLong("free_mb", 0L));
                                        jSONObject2.put("gpu", jSONObject9);
                                    } catch (Throwable th4) {
                                        th = th4;
                                    }
                                } else {
                                    str = "ok";
                                }
                                if (jSONObjectOptJSONObject4 == null && jSONObjectOptJSONObject4.optBoolean("up", false)) {
                                    z3 = true;
                                } else {
                                    z3 = false;
                                }
                                jSONObject2.put("comfy_up", z3);
                                if (httpURLConnection2 != null) {
                                    try {
                                        httpURLConnection2.disconnect();
                                    } catch (Throwable th5) {
                                    }
                                }
                                return jSONObject2;
                            } catch (Throwable th6) {
                                th = th6;
                                str = "ok";
                            }
                        } catch (Throwable th7) {
                            th = th7;
                            str = "ok";
                            jSONObject = jSONObject3;
                        }
                    } catch (Throwable th8) {
                        th = th8;
                        str3 = "at";
                        str = "ok";
                        jSONObject = jSONObject3;
                    }
                    str = "ok";
                    jSONObject = jSONObject3;
                    th = th;
                    httpURLConnection = httpURLConnection2;
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th9) {
                        }
                    }
                    try {
                        throw th;
                    } catch (Throwable th10) {
                    }
                } catch (Throwable th11) {
                    th = th11;
                    str3 = "at";
                }
            } catch (Throwable th12) {
                str3 = "at";
                str = "ok";
                jSONObject = jSONObject3;
                httpURLConnection = null;
                th = th12;
            }
            JSONObject jSONObject10 = jSONObject;
            try {
                jSONObject10.put(str, false);
                jSONObject10.put("error", "other");
                jSONObject10.put(str3, System.currentTimeMillis());
            } catch (Throwable th13) {
            }
            return jSONObject10;
        } catch (Throwable th14) {
            str3 = "at";
            str = "ok";
            jSONObject = jSONObject3;
        }
    }

    public static void invalidateStatus() {
        sStatus = null;
        sStatusAt = 0L;
    }

    private static JSONObject sessionRequest(String str, String str2, String str3) {
        String strChooseBase;
        HttpURLConnection httpURLConnection;
        Cfg cfgLoad = load();
        if (cfgLoad == null || (strChooseBase = chooseBase(cfgLoad)) == null) {
            return null;
        }
        try {
            httpURLConnection = (HttpURLConnection) new URL(trimBase(strChooseBase) + str2).openConnection();
            try {
                httpURLConnection.setRequestMethod(str);
                httpURLConnection.setConnectTimeout(8000);
                httpURLConnection.setReadTimeout(8000);
                httpURLConnection.setRequestProperty("User-Agent", "workbench-pcchat");
                httpURLConnection.setRequestProperty("Accept", "application/json");
                if (cfgLoad.token != null && cfgLoad.token.length() > 0) {
                    httpURLConnection.setRequestProperty("X-WB-Token", cfgLoad.token);
                }
                if (str3 != null && "POST".equals(str)) {
                    httpURLConnection.setDoOutput(true);
                    httpURLConnection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                    OutputStream outputStream = httpURLConnection.getOutputStream();
                    outputStream.write(str3.getBytes(StandardCharsets.UTF_8));
                    outputStream.flush();
                    outputStream.close();
                }
                int responseCode = httpURLConnection.getResponseCode();
                if (responseCode >= 200 && responseCode < 300) {
                    JSONObject jSONObject = new JSONObject(readAll(httpURLConnection.getInputStream()));
                    JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("session");
                    if (jSONObjectOptJSONObject != null) {
                        if (httpURLConnection != null) {
                            try {
                                httpURLConnection.disconnect();
                            } catch (Throwable th) {
                            }
                        }
                        return jSONObjectOptJSONObject;
                    }
                    if (jSONObject.has("id") || jSONObject.has("messages")) {
                        if (httpURLConnection != null) {
                            try {
                                httpURLConnection.disconnect();
                            } catch (Throwable th2) {
                            }
                        }
                        return jSONObject;
                    }
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th3) {
                        }
                    }
                    return null;
                }
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th4) {
                    }
                }
                return null;
            } catch (Throwable th5) {
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th6) {
                    }
                }
                return null;
            }
        } catch (Throwable th7) {
            httpURLConnection = null;
        }
    }

    private static JSONObject buildBody(JSONArray jSONArray, String str, int i, boolean z, String str2) {
        try {
            JSONArray jSONArray2 = new JSONArray();
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("role", "system");
            if (str == null) {
                str = "";
            }
            jSONObject.put("content", str);
            jSONArray2.put(jSONObject);
            if (jSONArray != null) {
                for (int iMax = Math.max(0, jSONArray.length() - 24); iMax < jSONArray.length(); iMax++) {
                    JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(iMax);
                    if (jSONObjectOptJSONObject != null) {
                        String strOptString = jSONObjectOptJSONObject.optString("role", "");
                        String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                        if (strOptString2.length() != 0 && (CloudPayload.ROLE_USER.equals(strOptString) || CloudPayload.ROLE_ASSISTANT.equals(strOptString))) {
                            JSONObject jSONObject2 = new JSONObject();
                            jSONObject2.put("role", strOptString);
                            jSONObject2.put("content", strOptString2);
                            jSONArray2.put(jSONObject2);
                        }
                    }
                }
            }
            JSONObject jSONObject3 = new JSONObject();
            jSONObject3.put("messages", jSONArray2);
            jSONObject3.put("max_tokens", Math.max(64, i));
            if (!z) {
                jSONObject3.put("stream", false);
            } else {
                jSONObject3.put("temperature", 0.7d);
                jSONObject3.put("max_rounds", 4);
            }
            if (str2 != null) {
                String strTrim = str2.trim();
                if (strTrim.length() > 0) {
                    jSONObject3.put("session_id", strTrim);
                }
            }
            return jSONObject3;
        } catch (Throwable th) {
            return null;
        }
    }

    private static HttpURLConnection open(String str, Cfg cfg, int i, int i2) throws IOException {
        HttpURLConnection httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
        httpURLConnection.setRequestMethod("POST");
        httpURLConnection.setConnectTimeout(i);
        httpURLConnection.setReadTimeout(i2);
        httpURLConnection.setDoOutput(true);
        httpURLConnection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        if (cfg.token != null && cfg.token.length() > 0) {
            httpURLConnection.setRequestProperty("X-WB-Token", cfg.token);
        }
        httpURLConnection.setInstanceFollowRedirects(false);
        return httpURLConnection;
    }

    /* JADX WARN: Code duplicated, block: B:260:0x045c A[Catch: all -> 0x04e7, TryCatch #6 {all -> 0x04e7, blocks: (B:258:0x044b, B:260:0x045c, B:262:0x0465, B:261:0x0461, B:271:0x0483, B:275:0x0499, B:274:0x0495, B:283:0x04b6, B:291:0x04cf), top: B:316:0x0020 }] */
    /* JADX WARN: Code duplicated, block: B:261:0x0461 A[Catch: all -> 0x04e7, TryCatch #6 {all -> 0x04e7, blocks: (B:258:0x044b, B:260:0x045c, B:262:0x0465, B:261:0x0461, B:271:0x0483, B:275:0x0499, B:274:0x0495, B:283:0x04b6, B:291:0x04cf), top: B:316:0x0020 }] */
    /* JADX WARN: Code duplicated, block: B:273:0x0494  */
    /* JADX WARN: Code duplicated, block: B:274:0x0495 A[Catch: all -> 0x04e7, TryCatch #6 {all -> 0x04e7, blocks: (B:258:0x044b, B:260:0x045c, B:262:0x0465, B:261:0x0461, B:271:0x0483, B:275:0x0499, B:274:0x0495, B:283:0x04b6, B:291:0x04cf), top: B:316:0x0020 }] */
    /* JADX WARN: Code duplicated, block: B:312:0x04e1 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:326:0x04af A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:339:0x047a A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:348:0x04c8 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r13v0, types: [java.lang.String] */
    /* JADX WARN: Type inference failed for: r13v1 */
    /* JADX WARN: Type inference failed for: r13v10 */
    /* JADX WARN: Type inference failed for: r13v15 */
    /* JADX WARN: Type inference failed for: r13v16, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r13v19 */
    /* JADX WARN: Type inference failed for: r13v2 */
    /* JADX WARN: Type inference failed for: r13v21 */
    /* JADX WARN: Type inference failed for: r13v24 */
    /* JADX WARN: Type inference failed for: r13v3 */
    /* JADX WARN: Type inference failed for: r13v35 */
    /* JADX WARN: Type inference failed for: r13v36 */
    /* JADX WARN: Type inference failed for: r13v4 */
    /* JADX WARN: Type inference failed for: r13v5 */
    /* JADX WARN: Type inference failed for: r13v6 */
    /* JADX WARN: Type inference failed for: r13v7 */
    /* JADX WARN: Type inference failed for: r13v8 */
    /* JADX WARN: Type inference failed for: r13v9 */
    /* JADX WARN: Type inference failed for: r19v0, types: [java.lang.String] */
    /* JADX WARN: Type inference failed for: r19v1 */
    /* JADX WARN: Type inference failed for: r19v10 */
    /* JADX WARN: Type inference failed for: r19v11 */
    /* JADX WARN: Type inference failed for: r19v12 */
    /* JADX WARN: Type inference failed for: r19v13 */
    /* JADX WARN: Type inference failed for: r19v14 */
    /* JADX WARN: Type inference failed for: r19v15 */
    /* JADX WARN: Type inference failed for: r19v16 */
    /* JADX WARN: Type inference failed for: r19v17 */
    /* JADX WARN: Type inference failed for: r19v18 */
    /* JADX WARN: Type inference failed for: r19v2 */
    /* JADX WARN: Type inference failed for: r19v3 */
    /* JADX WARN: Type inference failed for: r19v4 */
    /* JADX WARN: Type inference failed for: r19v5 */
    /* JADX WARN: Type inference failed for: r19v6 */
    /* JADX WARN: Type inference failed for: r19v7 */
    /* JADX WARN: Type inference failed for: r19v8 */
    /* JADX WARN: Type inference failed for: r19v9 */
    /* JADX WARN: Type inference failed for: r1v0, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r1v1, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r1v10 */
    /* JADX WARN: Type inference failed for: r1v11 */
    /* JADX WARN: Type inference failed for: r1v2, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r1v3, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r1v4, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r1v45 */
    /* JADX WARN: Type inference failed for: r1v46 */
    /* JADX WARN: Type inference failed for: r1v47 */
    /* JADX WARN: Type inference failed for: r1v8 */
    /* JADX WARN: Type inference failed for: r1v87 */
    /* JADX WARN: Type inference failed for: r1v88 */
    /* JADX WARN: Type inference failed for: r1v89 */
    /* JADX WARN: Type inference failed for: r1v9 */
    /* JADX WARN: Type inference failed for: r1v91 */
    /* JADX WARN: Type inference failed for: r1v92 */
    /* JADX WARN: Type inference failed for: r2v2 */
    /* JADX WARN: Type inference failed for: r2v20, types: [java.lang.String] */
    /* JADX WARN: Type inference failed for: r2v25 */
    /* JADX WARN: Type inference failed for: r2v26 */
    /* JADX WARN: Type inference failed for: r2v28 */
    /* JADX WARN: Type inference failed for: r2v31 */
    /* JADX WARN: Type inference failed for: r2v40 */
    /* JADX WARN: Type inference failed for: r2v42 */
    /* JADX WARN: Type inference failed for: r2v80 */
    private static Result streamAgent(Cfg cfg, String str, JSONArray jSONArray, String str2, int i, OutputStream outputStream, String str3) {
        Throwable th;
        ?? r2;
        IOException iOException;
        String message;
        ?? r13;
        ?? r3;
        ?? r19;
        HttpURLConnection httpURLConnection;
        ?? r110;
        HttpURLConnection httpURLConnection2;
        StringBuilder sb;
        BufferedReader bufferedReader;
        String str4;
        ?? r111;
        boolean z;
        String str5 = "notice";
        ?? r14 = "http";
        String message2 = "";
        Result result = new Result();
        long jCurrentTimeMillis = System.currentTimeMillis();
        boolean z2 = true;
        ?? r1 = 0;
        HttpURLConnection httpURLConnection3 = null;
        ?? r4 = 0;
        ?? r5 = 0;
        ?? r6 = 0;
        try {
            try {
                try {
                    JSONObject jSONObjectBuildBody = buildBody(jSONArray, str2, i, true, str3);
                    if (jSONObjectBuildBody != null) {
                        HttpURLConnection httpURLConnectionOpen = open(trimBase(str) + "/api/agent/stream", cfg, 8000, READ_TIMEOUT_MS);
                        try {
                            try {
                                httpURLConnectionOpen.setRequestProperty("Accept", "text/event-stream");
                                OutputStream outputStream2 = httpURLConnectionOpen.getOutputStream();
                                outputStream2.write(jSONObjectBuildBody.toString().getBytes(StandardCharsets.UTF_8));
                                outputStream2.flush();
                                outputStream2.close();
                                int responseCode = httpURLConnectionOpen.getResponseCode();
                                r3 = 401;
                                try {
                                    try {
                                        if (responseCode == 401 || responseCode == 403) {
                                            result.error = "PC 拒绝了令牌（HTTP " + responseCode + "）";
                                            result.kind = "auth";
                                            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                            if (httpURLConnectionOpen != 0) {
                                                try {
                                                    httpURLConnectionOpen.disconnect();
                                                } catch (Throwable th2) {
                                                }
                                            }
                                            return result;
                                        }
                                        if (responseCode < 200 || responseCode >= 300) {
                                            result.error = "PC 返回 HTTP " + responseCode;
                                            result.kind = "http";
                                            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                            if (httpURLConnectionOpen != 0) {
                                                try {
                                                    httpURLConnectionOpen.disconnect();
                                                } catch (Throwable th3) {
                                                }
                                            }
                                            return result;
                                        }
                                        BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(httpURLConnectionOpen.getInputStream(), StandardCharsets.UTF_8));
                                        StringBuilder sb2 = new StringBuilder();
                                        while (true) {
                                            String line = bufferedReader2.readLine();
                                            if (line != null) {
                                                try {
                                                    String strTrim = line.trim();
                                                    if (strTrim.startsWith("data:")) {
                                                        String strTrim2 = strTrim.substring(5).trim();
                                                        if (strTrim2.length() == 0) {
                                                            continue;
                                                        } else {
                                                            try {
                                                                JSONObject jSONObject = new JSONObject(strTrim2);
                                                                String strOptString = jSONObject.optString("type", "");
                                                                if ("delta".equals(strOptString)) {
                                                                    try {
                                                                        try {
                                                                            String strOptString2 = jSONObject.optString("text", "");
                                                                            if (strOptString2.length() > 0) {
                                                                                sb2.append(strOptString2);
                                                                                if (!writeEvent(outputStream, "t", strOptString2)) {
                                                                                    Result resultCancelled = cancelled(result, httpURLConnectionOpen);
                                                                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                    if (httpURLConnectionOpen != null) {
                                                                                        try {
                                                                                            httpURLConnectionOpen.disconnect();
                                                                                        } catch (Throwable th4) {
                                                                                        }
                                                                                    }
                                                                                    return resultCancelled;
                                                                                }
                                                                            }
                                                                            sb = sb2;
                                                                            bufferedReader = bufferedReader2;
                                                                            str4 = str5;
                                                                            r111 = r14;
                                                                            z = true;
                                                                            httpURLConnection = httpURLConnectionOpen;
                                                                        } catch (IOException e) {
                                                                            iOException = e;
                                                                            httpURLConnection3 = httpURLConnectionOpen;
                                                                            r13 = r14;
                                                                        }
                                                                    } catch (SocketTimeoutException e2) {
                                                                        r5 = httpURLConnectionOpen;
                                                                        result.error = "PC 连接超时";
                                                                        result.kind = "timeout";
                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                        if (r5 != 0) {
                                                                            try {
                                                                                r5.disconnect();
                                                                            } catch (Throwable th5) {
                                                                            }
                                                                        }
                                                                        return result;
                                                                    } catch (UnknownHostException e3) {
                                                                        r6 = httpURLConnectionOpen;
                                                                        result.error = "PC 地址解析失败（域名可能已过期）";
                                                                        result.kind = "dns";
                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                        if (r6 != 0) {
                                                                            try {
                                                                                r6.disconnect();
                                                                            } catch (Throwable th6) {
                                                                            }
                                                                        }
                                                                        return result;
                                                                    } catch (Throwable th7) {
                                                                        th = th7;
                                                                        th = th;
                                                                        r1 = httpURLConnectionOpen;
                                                                        StringBuilder sbAppend = new StringBuilder().append("PC 调用失败：");
                                                                        if (th.getMessage() == null) {
                                                                            message = String.valueOf(th);
                                                                        } else {
                                                                            message = th.getMessage();
                                                                        }
                                                                        result.error = sbAppend.append(message).toString();
                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                        if (r1 != 0) {
                                                                            try {
                                                                                r1.disconnect();
                                                                            } catch (Throwable th8) {
                                                                            }
                                                                        }
                                                                        return result;
                                                                    }
                                                                } else if (!"status".equals(strOptString)) {
                                                                    StringBuilder sb3 = sb2;
                                                                    BufferedReader bufferedReader3 = bufferedReader2;
                                                                    r19 = r14;
                                                                    if ("tool_call".equals(strOptString)) {
                                                                        try {
                                                                            String strOptString3 = jSONObject.optString("name", "工具");
                                                                            if (!writeStage(outputStream, "tool", "正在调用 " + strOptString3 + "…")) {
                                                                                Result resultCancelled2 = cancelled(result, httpURLConnectionOpen);
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (httpURLConnectionOpen != null) {
                                                                                    try {
                                                                                        httpURLConnectionOpen.disconnect();
                                                                                    } catch (Throwable th9) {
                                                                                    }
                                                                                }
                                                                                return resultCancelled2;
                                                                            }
                                                                            bufferedReader = bufferedReader3;
                                                                            HttpURLConnection httpURLConnection4 = httpURLConnectionOpen;
                                                                            String str6 = str5;
                                                                            z = true;
                                                                            try {
                                                                                if (!writeTool(outputStream, strOptString3, jSONObject.optInt("round", 0), "", true, 0, compactArgs(jSONObject.opt("args")), "")) {
                                                                                    Result resultCancelled3 = cancelled(result, httpURLConnection4);
                                                                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                    if (httpURLConnection4 != null) {
                                                                                        try {
                                                                                            httpURLConnection4.disconnect();
                                                                                        } catch (Throwable th10) {
                                                                                        }
                                                                                    }
                                                                                    return resultCancelled3;
                                                                                }
                                                                                httpURLConnection = httpURLConnection4;
                                                                                str4 = str6;
                                                                                sb = sb3;
                                                                                r111 = r19;
                                                                            } catch (SocketTimeoutException e4) {
                                                                                httpURLConnectionOpen = httpURLConnection4;
                                                                                r5 = httpURLConnectionOpen;
                                                                                result.error = "PC 连接超时";
                                                                                result.kind = "timeout";
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (r5 != 0) {
                                                                                    r5.disconnect();
                                                                                }
                                                                                return result;
                                                                            } catch (UnknownHostException e5) {
                                                                                httpURLConnectionOpen = httpURLConnection4;
                                                                                r6 = httpURLConnectionOpen;
                                                                                result.error = "PC 地址解析失败（域名可能已过期）";
                                                                                result.kind = "dns";
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (r6 != 0) {
                                                                                    r6.disconnect();
                                                                                }
                                                                                return result;
                                                                            } catch (IOException e6) {
                                                                                e = e6;
                                                                                httpURLConnectionOpen = httpURLConnection4;
                                                                                iOException = e;
                                                                                httpURLConnection2 = httpURLConnectionOpen;
                                                                                r110 = r19;
                                                                                r2 = r110;
                                                                                r4 = httpURLConnection2;
                                                                                StringBuilder sbAppend2 = new StringBuilder().append("连不上 PC：");
                                                                                if (iOException.getMessage() == null) {
                                                                                    message2 = iOException.getMessage();
                                                                                }
                                                                                result.error = sbAppend2.append(message2).toString();
                                                                                result.kind = r2;
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (r4 != 0) {
                                                                                    try {
                                                                                        r4.disconnect();
                                                                                    } catch (Throwable th11) {
                                                                                    }
                                                                                }
                                                                                return result;
                                                                            } catch (Throwable th12) {
                                                                                th = th12;
                                                                                httpURLConnectionOpen = httpURLConnection4;
                                                                                th = th;
                                                                                r1 = httpURLConnectionOpen;
                                                                                StringBuilder sbAppend3 = new StringBuilder().append("PC 调用失败：");
                                                                                if (th.getMessage() == null) {
                                                                                    message = String.valueOf(th);
                                                                                } else {
                                                                                    message = th.getMessage();
                                                                                }
                                                                                result.error = sbAppend3.append(message).toString();
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (r1 != 0) {
                                                                                    r1.disconnect();
                                                                                }
                                                                                return result;
                                                                            }
                                                                        } catch (IOException e7) {
                                                                            e = e7;
                                                                        }
                                                                    } else {
                                                                        bufferedReader = bufferedReader3;
                                                                        String str7 = str5;
                                                                        z = true;
                                                                        try {
                                                                            if ("tool_result".equals(strOptString)) {
                                                                                String strOptString4 = jSONObject.optString("name", "工具");
                                                                                boolean zOptBoolean = jSONObject.optBoolean("ok", true);
                                                                                int iOptInt = jSONObject.optInt("ms", 0);
                                                                                if (!writeStage(outputStream, "tool", strOptString4 + (zOptBoolean ? " 完成" : " 失败"))) {
                                                                                    Result resultCancelled4 = cancelled(result, httpURLConnectionOpen);
                                                                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                    if (httpURLConnectionOpen != null) {
                                                                                        try {
                                                                                            httpURLConnectionOpen.disconnect();
                                                                                        } catch (Throwable th13) {
                                                                                        }
                                                                                    }
                                                                                    return resultCancelled4;
                                                                                }
                                                                                httpURLConnection = httpURLConnectionOpen;
                                                                                try {
                                                                                    if (!writeTool(outputStream, strOptString4, jSONObject.optInt("round", 0), zOptBoolean ? "ok" : "fail", false, iOptInt, "", compactResult(jSONObject))) {
                                                                                        Result resultCancelled5 = cancelled(result, httpURLConnection);
                                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                        if (httpURLConnection != null) {
                                                                                            try {
                                                                                                httpURLConnection.disconnect();
                                                                                            } catch (Throwable th14) {
                                                                                            }
                                                                                        }
                                                                                        return resultCancelled5;
                                                                                    }
                                                                                    str4 = str7;
                                                                                    sb = sb3;
                                                                                    r111 = r19;
                                                                                } catch (IOException e8) {
                                                                                    e = e8;
                                                                                }
                                                                                iOException = e;
                                                                                httpURLConnection2 = httpURLConnection;
                                                                                r110 = r19;
                                                                                r2 = r110;
                                                                                r4 = httpURLConnection2;
                                                                                StringBuilder sbAppend4 = new StringBuilder().append("连不上 PC：");
                                                                                if (iOException.getMessage() == null) {
                                                                                    message2 = iOException.getMessage();
                                                                                }
                                                                                result.error = sbAppend4.append(message2).toString();
                                                                                result.kind = r2;
                                                                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                if (r4 != 0) {
                                                                                    r4.disconnect();
                                                                                }
                                                                                return result;
                                                                            }
                                                                            httpURLConnection = httpURLConnectionOpen;
                                                                            if ("replace".equals(strOptString)) {
                                                                                String strOptString5 = jSONObject.optString("text", "");
                                                                                sb = sb3;
                                                                                sb.setLength(0);
                                                                                sb.append(strOptString5);
                                                                                if (!writeEvent(outputStream, "replace", strOptString5)) {
                                                                                    Result resultCancelled6 = cancelled(result, httpURLConnection);
                                                                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                    if (httpURLConnection != null) {
                                                                                        try {
                                                                                            httpURLConnection.disconnect();
                                                                                        } catch (Throwable th15) {
                                                                                        }
                                                                                    }
                                                                                    return resultCancelled6;
                                                                                }
                                                                                str4 = str7;
                                                                                r111 = r19;
                                                                            } else {
                                                                                sb = sb3;
                                                                                str4 = str7;
                                                                                if (str4.equals(strOptString)) {
                                                                                    if (!writeEvent(outputStream, str4, jSONObject.optString("text", ""))) {
                                                                                        r111 = r19;
                                                                                        Result resultCancelled7 = cancelled(result, httpURLConnection);
                                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                        if (httpURLConnection != null) {
                                                                                            try {
                                                                                                httpURLConnection.disconnect();
                                                                                            } catch (Throwable th16) {
                                                                                            }
                                                                                        }
                                                                                        return resultCancelled7;
                                                                                    }
                                                                                } else if ("recover".equals(strOptString) || "gate".equals(strOptString) || "compact".equals(strOptString)) {
                                                                                    r111 = r19;
                                                                                    if (!writeWrappedEvent(outputStream, strOptString, jSONObject)) {
                                                                                        Result resultCancelled8 = cancelled(result, httpURLConnection);
                                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                        if (httpURLConnection != null) {
                                                                                            try {
                                                                                                httpURLConnection.disconnect();
                                                                                            } catch (Throwable th17) {
                                                                                            }
                                                                                        }
                                                                                        return resultCancelled8;
                                                                                    }
                                                                                } else {
                                                                                    if ("error".equals(strOptString)) {
                                                                                        result.error = jSONObject.optString("message", jSONObject.optString("text", "PC 报错"));
                                                                                        result.kind = "other";
                                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                                        if (httpURLConnection != null) {
                                                                                            try {
                                                                                                httpURLConnection.disconnect();
                                                                                            } catch (Throwable th18) {
                                                                                            }
                                                                                        }
                                                                                        return result;
                                                                                    }
                                                                                    if ("done".equals(strOptString)) {
                                                                                        r111 = r19;
                                                                                        result.rounds = jSONObject.optInt("rounds", 0);
                                                                                        r111 = r19;
                                                                                    }
                                                                                }
                                                                            }
                                                                        } catch (IOException e9) {
                                                                            e = e9;
                                                                            httpURLConnection = httpURLConnectionOpen;
                                                                        }
                                                                    }
                                                                } else {
                                                                    if (!writeStage(outputStream, "pc", jSONObject.optString("text", "PC 正在思考…"))) {
                                                                        Result resultCancelled9 = cancelled(result, httpURLConnectionOpen);
                                                                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                                        if (httpURLConnectionOpen != null) {
                                                                            try {
                                                                                httpURLConnectionOpen.disconnect();
                                                                            } catch (Throwable th19) {
                                                                            }
                                                                        }
                                                                        return resultCancelled9;
                                                                    }
                                                                    sb = sb2;
                                                                    bufferedReader = bufferedReader2;
                                                                    str4 = str5;
                                                                    r111 = r14;
                                                                    z = true;
                                                                    httpURLConnection = httpURLConnectionOpen;
                                                                }
                                                                r111 = r19;
                                                                r111 = r19;
                                                                sb2 = sb;
                                                                z2 = z;
                                                                httpURLConnectionOpen = httpURLConnection;
                                                                r14 = r111;
                                                                bufferedReader2 = bufferedReader;
                                                                str5 = str4;
                                                            } catch (Throwable th20) {
                                                                sb2 = sb2;
                                                                z2 = z2;
                                                                httpURLConnectionOpen = httpURLConnectionOpen;
                                                                r14 = r14;
                                                                bufferedReader2 = bufferedReader2;
                                                                str5 = str5;
                                                            }
                                                        }
                                                    }
                                                } catch (IOException e10) {
                                                    e = e10;
                                                    r19 = r14;
                                                }
                                            } else {
                                                boolean z3 = z2;
                                                ?? r112 = r14;
                                                r14 = httpURLConnectionOpen;
                                                try {
                                                    result.text = sb2.toString();
                                                    result.ok = result.text.length() > 0 ? z3 : false;
                                                    if (!result.ok) {
                                                        result.error = "PC 返回了空回答";
                                                        result.kind = r112;
                                                    }
                                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                                    if (r14 != 0) {
                                                        try {
                                                            r14.disconnect();
                                                        } catch (Throwable th21) {
                                                        }
                                                    }
                                                    return result;
                                                } catch (IOException e11) {
                                                    e = e11;
                                                    r3 = r112;
                                                }
                                            }
                                            r5 = r14;
                                            result.error = "PC 连接超时";
                                            result.kind = "timeout";
                                            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                            if (r5 != 0) {
                                                r5.disconnect();
                                            }
                                            return result;
                                        }
                                    } catch (IOException e12) {
                                        e = e12;
                                    }
                                } catch (SocketTimeoutException e13) {
                                    r5 = r14;
                                } catch (UnknownHostException e14) {
                                    r6 = r14;
                                    result.error = "PC 地址解析失败（域名可能已过期）";
                                    result.kind = "dns";
                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                    if (r6 != 0) {
                                        r6.disconnect();
                                    }
                                    return result;
                                } catch (Throwable th22) {
                                    th = th22;
                                    th = th;
                                    r1 = r14;
                                    StringBuilder sbAppend5 = new StringBuilder().append("PC 调用失败：");
                                    if (th.getMessage() == null) {
                                        message = String.valueOf(th);
                                    } else {
                                        message = th.getMessage();
                                    }
                                    result.error = sbAppend5.append(message).toString();
                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                    if (r1 != 0) {
                                        r1.disconnect();
                                    }
                                    return result;
                                }
                            } catch (IOException e15) {
                                e = e15;
                                r3 = r14;
                                r14 = httpURLConnectionOpen;
                            }
                        } catch (SocketTimeoutException e16) {
                            r14 = httpURLConnectionOpen;
                        } catch (UnknownHostException e17) {
                            r14 = httpURLConnectionOpen;
                        } catch (Throwable th23) {
                            th = th23;
                            r14 = httpURLConnectionOpen;
                        }
                        iOException = e;
                        r4 = r14;
                        r2 = r3;
                        StringBuilder sbAppend6 = new StringBuilder().append("连不上 PC：");
                        if (iOException.getMessage() == null) {
                            message2 = iOException.getMessage();
                        }
                        result.error = sbAppend6.append(message2).toString();
                        result.kind = r2;
                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                        if (r4 != 0) {
                            r4.disconnect();
                        }
                        return result;
                    }
                    try {
                        result.error = "请求构造失败";
                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                        return result;
                    } catch (IOException e18) {
                        iOException = e18;
                        r13 = r14;
                    }
                    r2 = r13;
                    r4 = httpURLConnection3;
                } catch (Throwable th24) {
                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (0 == 0) {
                        throw th24;
                    }
                    try {
                        r1.disconnect();
                        throw th24;
                    } catch (Throwable th25) {
                        throw th24;
                    }
                }
            } catch (IOException e19) {
                r2 = "http";
                iOException = e19;
            }
        } catch (SocketTimeoutException e20) {
        } catch (UnknownHostException e21) {
        } catch (Throwable th26) {
            th = th26;
        }
        StringBuilder sbAppend7 = new StringBuilder().append("连不上 PC：");
        if (iOException.getMessage() == null) {
            message2 = iOException.getMessage();
        }
        result.error = sbAppend7.append(message2).toString();
        result.kind = r2;
        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
        if (r4 != 0) {
            r4.disconnect();
        }
        return result;
    }

    private static Result syncChat(Cfg cfg, String str, JSONArray jSONArray, String str2, int i, OutputStream outputStream, String str3, int i2, int i3) {
        Result result = new Result();
        long jCurrentTimeMillis = System.currentTimeMillis();
        HttpURLConnection httpURLConnection = null;
        try {
            try {
                try {
                    JSONObject jSONObjectBuildBody = buildBody(jSONArray, str2, i, false, str3);
                    if (jSONObjectBuildBody == null) {
                        result.error = "请求构造失败";
                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                        return result;
                    }
                    HttpURLConnection httpURLConnectionOpen = open(trimBase(str) + "/api/chat", cfg, i2, i3);
                    httpURLConnectionOpen.setRequestProperty("Accept", "application/json");
                    OutputStream outputStream2 = httpURLConnectionOpen.getOutputStream();
                    outputStream2.write(jSONObjectBuildBody.toString().getBytes(StandardCharsets.UTF_8));
                    outputStream2.flush();
                    outputStream2.close();
                    int responseCode = httpURLConnectionOpen.getResponseCode();
                    if (responseCode != 401 && responseCode != 403) {
                        if (responseCode >= 200 && responseCode < 300) {
                            String strExtractText = extractText(readAll(httpURLConnectionOpen.getInputStream()));
                            if (strExtractText != null && strExtractText.length() != 0) {
                                result.text = strExtractText;
                                result.ok = true;
                                if (outputStream == null || writeEvent(outputStream, "t", strExtractText)) {
                                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                    if (httpURLConnectionOpen != null) {
                                        try {
                                            httpURLConnectionOpen.disconnect();
                                        } catch (Throwable th) {
                                        }
                                    }
                                    return result;
                                }
                                Result resultCancelled = cancelled(result, httpURLConnectionOpen);
                                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                                if (httpURLConnectionOpen != null) {
                                    try {
                                        httpURLConnectionOpen.disconnect();
                                    } catch (Throwable th2) {
                                    }
                                }
                                return resultCancelled;
                            }
                            result.error = "PC 返回里没有正文";
                            result.kind = "http";
                            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                            if (httpURLConnectionOpen != null) {
                                try {
                                    httpURLConnectionOpen.disconnect();
                                } catch (Throwable th3) {
                                }
                            }
                            return result;
                        }
                        result.error = "PC 返回 HTTP " + responseCode;
                        result.kind = "http";
                        result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                        if (httpURLConnectionOpen != null) {
                            try {
                                httpURLConnectionOpen.disconnect();
                            } catch (Throwable th4) {
                            }
                        }
                        return result;
                    }
                    result.error = "PC 拒绝了令牌（HTTP " + responseCode + "）";
                    result.kind = "auth";
                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (httpURLConnectionOpen != null) {
                        try {
                            httpURLConnectionOpen.disconnect();
                        } catch (Throwable th5) {
                        }
                    }
                    return result;
                } catch (Throwable th6) {
                    result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (0 != 0) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th7) {
                        }
                    }
                    throw th6;
                }
            } catch (UnknownHostException e) {
                result.error = "PC 地址解析失败（域名可能已过期）";
                result.kind = "dns";
                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                if (0 != 0) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th8) {
                    }
                }
                return result;
            } catch (Throwable th9) {
                result.error = "PC 调用失败：" + (th9.getMessage() == null ? String.valueOf(th9) : th9.getMessage());
                result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                if (0 != 0) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th10) {
                    }
                }
                return result;
            }
        } catch (SocketTimeoutException e2) {
            result.error = "PC 连接超时";
            result.kind = "timeout";
            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
            if (0 != 0) {
                try {
                    httpURLConnection.disconnect();
                } catch (Throwable th11) {
                }
            }
            return result;
        } catch (IOException e3) {
            result.error = "连不上 PC：" + (e3.getMessage() == null ? "" : e3.getMessage());
            result.kind = "http";
            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
            if (0 != 0) {
                try {
                    httpURLConnection.disconnect();
                } catch (Throwable th12) {
                }
            }
            return result;
        }
    }

    private static void persistBase(String str, Cfg cfg) {
        String str2;
        Core core;
        if (str == null) {
            return;
        }
        if (cfg == null) {
            str2 = null;
        } else {
            try {
                str2 = cfg.base;
            } catch (Throwable th) {
                return;
            }
        }
        if (str.equals(str2) || (core = Core.get()) == null) {
            return;
        }
        StringBuilder sb = new StringBuilder();
        sb.append("# PC 算力桥接配置（地址由自动发现回写，令牌只在本机）\n");
        sb.append("base: ").append(str).append("\n");
        String str3 = "";
        sb.append("token: ").append(cfg.token == null ? "" : cfg.token).append("\n");
        StringBuilder sbAppend = sb.append("model: ");
        if (cfg.model != null) {
            str3 = cfg.model;
        }
        sbAppend.append(str3).append("\n");
        core.vault().write(CFG_FILE, sb.toString());
    }

    private static String extractText(String str) {
        JSONObject jSONObjectOptJSONObject;
        if (str == null) {
            return null;
        }
        try {
            JSONObject jSONObject = new JSONObject(str);
            if (jSONObject.has("text")) {
                return jSONObject.optString("text", "");
            }
            JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("choices");
            if (jSONArrayOptJSONArray != null && jSONArrayOptJSONArray.length() > 0 && (jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(0)) != null) {
                JSONObject jSONObjectOptJSONObject2 = jSONObjectOptJSONObject.optJSONObject("message");
                if (jSONObjectOptJSONObject2 != null) {
                    return jSONObjectOptJSONObject2.optString("content", "");
                }
                if (jSONObjectOptJSONObject.has("text")) {
                    return jSONObjectOptJSONObject.optString("text", "");
                }
            }
            if (jSONObject.has("error")) {
                return null;
            }
            return str;
        } catch (Throwable th) {
            return str;
        }
    }

    private static String readAll(InputStream inputStream) throws IOException {
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        byte[] bArr = new byte[4096];
        while (true) {
            int i = inputStream.read(bArr);
            if (i <= 0) {
                return new String(byteArrayOutputStream.toByteArray(), StandardCharsets.UTF_8);
            }
            byteArrayOutputStream.write(bArr, 0, i);
        }
    }

    private static boolean writeEvent(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return true;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put(str, str2);
            return writeRaw(outputStream, ("data: " + jSONObject.toString() + "\n\n").getBytes(StandardCharsets.UTF_8));
        } catch (Throwable th) {
            return true;
        }
    }

    private static boolean writeTool(OutputStream outputStream, String str, int i, String str2, boolean z, int i2, String str3, String str4) {
        if (outputStream == null) {
            return true;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("name", str);
            if (i > 0) {
                jSONObject.put("round", i);
            }
            if (z) {
                jSONObject.put("phase", "call");
                if (str3 != null && str3.length() > 0) {
                    jSONObject.put("args", str3);
                }
            } else {
                jSONObject.put("phase", "done");
                jSONObject.put(EffectJournal.KIND_STATE, str2);
                if (i2 > 0) {
                    jSONObject.put("ms", i2);
                }
                if (str4 != null && str4.length() > 0) {
                    jSONObject.put("preview", str4);
                }
            }
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("tool", jSONObject);
            return writeRaw(outputStream, ("data: " + jSONObject2.toString() + "\n\n").getBytes(StandardCharsets.UTF_8));
        } catch (Throwable th) {
            return true;
        }
    }

    private static boolean writeStage(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return true;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("stage", str);
            jSONObject.put("label", str2);
            return writeRaw(outputStream, ("data: " + jSONObject.toString() + "\n\n").getBytes(StandardCharsets.UTF_8));
        } catch (Throwable th) {
            return true;
        }
    }

    private static boolean writeWrappedEvent(OutputStream outputStream, String str, JSONObject jSONObject) {
        if (outputStream == null) {
            return true;
        }
        try {
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put(str, jSONObject);
            return writeRaw(outputStream, ("data: " + jSONObject2.toString() + "\n\n").getBytes(StandardCharsets.UTF_8));
        } catch (Throwable th) {
            return true;
        }
    }

    private static boolean writeRaw(OutputStream outputStream, byte[] bArr) {
        if (outputStream == null) {
            return true;
        }
        try {
            outputStream.write(bArr);
            outputStream.flush();
            return true;
        } catch (IOException e) {
            return false;
        } catch (Throwable th) {
            return false;
        }
    }

    private static Result cancelled(Result result, HttpURLConnection httpURLConnection) {
        if (httpURLConnection != null) {
            try {
                httpURLConnection.disconnect();
            } catch (Throwable th) {
            }
        }
        result.ok = false;
        result.kind = "cancelled";
        result.error = "已停止";
        return result;
    }

    private static String compactArgs(Object obj) {
        return clipText(compactJson(obj), 120);
    }

    private static String compactResult(JSONObject jSONObject) {
        if (jSONObject == null) {
            return "";
        }
        Object objOpt = jSONObject.opt("preview");
        if (objOpt == null || objOpt == JSONObject.NULL) {
            objOpt = jSONObject.opt("result");
        }
        if (objOpt == null || objOpt == JSONObject.NULL) {
            objOpt = jSONObject.opt("output");
        }
        return clipText(compactJson(objOpt), 120);
    }

    private static String compactJson(Object obj) {
        if (obj == null || obj == JSONObject.NULL) {
            return "";
        }
        try {
            if (obj instanceof JSONObject) {
                return ((JSONObject) obj).toString();
            }
            if (obj instanceof JSONArray) {
                return ((JSONArray) obj).toString();
            }
            String strTrim = String.valueOf(obj).trim();
            if (strTrim.length() == 0) {
                return "";
            }
            if (strTrim.startsWith("{") || strTrim.startsWith("[")) {
                try {
                    return strTrim.startsWith("{") ? new JSONObject(strTrim).toString() : new JSONArray(strTrim).toString();
                } catch (Throwable th) {
                }
            }
            return strTrim.replaceAll("\\s+", " ");
        } catch (Throwable th2) {
            return "";
        }
    }

    private static String clipText(String str, int i) {
        if (str == null) {
            return "";
        }
        String strTrim = str.trim();
        if (strTrim.length() <= i) {
            return strTrim;
        }
        if (i <= 0) {
            return "";
        }
        return strTrim.substring(0, i - 1) + "…";
    }

    static void resetCaches() {
        invalidateBase();
        sCooldownUntil = 0L;
        sStatus = null;
        sStatusAt = 0L;
    }
}
