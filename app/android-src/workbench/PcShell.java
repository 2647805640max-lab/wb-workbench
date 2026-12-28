package com.local.workbench;

import com.local.workbench.core.Core;
import com.local.workbench.kernel.PluginHost;
import com.local.workbench.pipeline.AnswerCache;
import com.local.workbench.pipeline.CloudPayload;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PcShell {
    private static final int AGENT_APPROVE_READ_MS = 15000;
    private static final int AGENT_JOB_READ_MS = 12000;
    private static final int AGENT_PENDING_READ_MS = 10000;
    private static final int AGENT_UNREAD_READ_MS = 10000;
    private static final int ASSIST_READ_MS = 150000;
    private static final int CANCEL_READ_MS = 15000;
    private static final int CONNECT_MS = 8000;
    private static final int FAVORITES_READ_MS = 20000;
    private static final int GOLDEN_READ_MS = 15000;
    private static final int HANDSHAKE_CONNECT_MS = 4000;
    private static final int HANDSHAKE_READ_MS = 8000;
    private static final long HANDSHAKE_TTL_MS = 10000;
    private static final int IMAGES_READ_MS = 20000;
    private static final int IMAGE_BYTES_READ_MS = 30000;
    private static final int JOB_READ_MS = 15000;
    private static final int LIKE_READ_MS = 30000;
    private static final int MAX_IMAGE_BYTES = 33554432;
    private static final int MAX_JSON_BYTES = 8388608;
    private static final int MODELS_READ_MS = 15000;
    private static final int MODELS_SWITCH_READ_MS = 30000;
    private static final int MODE_READ_MS = 20000;
    private static final int RESOURCE_READ_MS = 10000;
    private static final String SHELL_SYSTEM_PROMPT = "你是私人工作台里的私人助理，模型运行在用户自己的电脑上。回答简洁准确，用中文；不确定就直说，不要编造，也不要假装能联网。\n注意：对话历史里如果出现「我是 Qwen3.5-0.8B / 本地小模型」这类自我介绍，那是手机上旧版小模型说的，不是你；不要沿用或复述那个身份，被问到就按你当前的真实身份回答。";
    private static final int SUBMIT_READ_MS = 900000;
    private static final int TASKS_READ_MS = 20000;
    private static final int TASK_READ_MS = 15000;
    private static final int UPLOAD_CHUNK_READ_MS = 30000;
    private static final int UPLOAD_COMPLETE_READ_MS = 60000;
    private static final int UPLOAD_INIT_READ_MS = 20000;
    private static final int UPLOAD_READ_MS = 15000;
    private static volatile JSONObject sHandshake;
    private static volatile long sHandshakeAt;
    private static final Pattern UPLOAD_ID = Pattern.compile("[A-Za-z0-9_]{1,80}");
    private static final Pattern JOB_ID = Pattern.compile("[A-Za-z0-9_-]{1,80}");

    public static final class Binary {
        public byte[] bytes;
        public boolean ok;
        public String error = "";
        public String kind = "other";
        public String contentType = "";
    }

    private PcShell() {
    }

    private static final class HttpResp {
        byte[] body;
        String contentType;
        String error;
        String kind;
        long ms;
        int status;

        private HttpResp() {
            this.contentType = "";
            this.body = new byte[0];
            this.error = "";
            this.kind = "other";
        }
    }

    public static synchronized JSONObject handshake(boolean z) {
        long jCurrentTimeMillis = System.currentTimeMillis();
        JSONObject jSONObject = sHandshake;
        if (!z && jSONObject != null && jCurrentTimeMillis - sHandshakeAt < HANDSHAKE_TTL_MS) {
            return jSONObject;
        }
        if (z) {
            try {
                PcChat.resetCaches();
            } catch (Throwable th) {
            }
        }
        JSONObject jSONObjectDoHandshake = doHandshake();
        sHandshake = jSONObjectDoHandshake;
        sHandshakeAt = System.currentTimeMillis();
        return jSONObjectDoHandshake;
    }

    private static void clearHandshakeCache() {
        sHandshake = null;
        sHandshakeAt = 0L;
    }

    private static JSONObject doHandshake() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("未配置电脑地址与令牌", "noconfig", "");
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", "");
            }
            HttpResp httpRespHttp = http("GET", strBaseOf, cfgLoad, "/api/caps?lite=1", null, HANDSHAKE_CONNECT_MS, 8000, MAX_JSON_BYTES);
            if (httpRespHttp.status != 401 && httpRespHttp.status != 403) {
                if (httpRespHttp.status == 200) {
                    JSONObject jSONObject = parse(httpRespHttp.body);
                    return jSONObject == null ? fail("PC 握手返回的不是合法 JSON", "other", strBaseOf) : fromCaps(cfgLoad, strBaseOf, jSONObject, httpRespHttp.ms, str(jSONObject, "protocol"));
                }
                if (httpRespHttp.status != 404) {
                    return httpRespHttp.status == 0 ? fail(httpRespHttp.error, httpRespHttp.kind, strBaseOf) : fail("PC 握手失败（HTTP " + httpRespHttp.status + "）", "other", strBaseOf);
                }
                HttpResp httpRespHttp2 = http("GET", strBaseOf, cfgLoad, "/api/status", null, HANDSHAKE_CONNECT_MS, 8000, MAX_JSON_BYTES);
                if (httpRespHttp2.status != 401 && httpRespHttp2.status != 403) {
                    if (httpRespHttp2.status == 0) {
                        return fail(httpRespHttp2.error, httpRespHttp2.kind, strBaseOf);
                    }
                    if (httpRespHttp2.status != 200) {
                        return fail("PC 握手失败（HTTP " + httpRespHttp2.status + "）", "other", strBaseOf);
                    }
                    JSONObject jSONObject2 = parse(httpRespHttp2.body);
                    return jSONObject2 == null ? fail("PC 握手返回的不是合法 JSON", "other", strBaseOf) : fromStatus(cfgLoad, strBaseOf, jSONObject2, httpRespHttp2.ms);
                }
                return fail("PC 拒绝了令牌（HTTP " + httpRespHttp2.status + "）", "auth", strBaseOf);
            }
            return fail("PC 拒绝了令牌（HTTP " + httpRespHttp.status + "）", "auth", strBaseOf);
        } catch (Throwable th) {
            return fail("PC 握手失败：" + msg(th), "other", "");
        }
    }

    private static JSONObject fromCaps(PcChat.Cfg cfg, String str, JSONObject jSONObject, long j, String str2) {
        int iOptInt;
        int iOptInt2;
        JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("now");
        if (jSONObjectOptJSONObject != null || !jSONObject.has("mode")) {
            jSONObject = jSONObjectOptJSONObject;
        }
        if (jSONObject == null) {
            jSONObject = new JSONObject();
        }
        JSONObject jSONObject2 = new JSONObject();
        put(jSONObject2, "ok", true);
        put(jSONObject2, "base", str);
        String strNz = nz(cfg == null ? "" : cfg.model);
        if (strNz.length() == 0) {
            strNz = str(jSONObject, "model");
        }
        if (strNz.length() == 0) {
            strNz = str(jSONObject, "alias");
        }
        String str3 = str(jSONObject, "model_name");
        put(jSONObject2, "model", strNz);
        put(jSONObject2, "modelName", str3);
        if (str2 == null) {
            str2 = "";
        }
        put(jSONObject2, "protocol", str2);
        put(jSONObject2, "mode", str(jSONObject, "mode"));
        put(jSONObject2, "switching", Boolean.valueOf(jSONObject.optBoolean("switching", false)));
        put(jSONObject2, "target", str(jSONObject, "target"));
        put(jSONObject2, "phase", str(jSONObject, "phase"));
        put(jSONObject2, "progress", Integer.valueOf(jSONObject.optInt("progress", 0)));
        JSONObject jSONObjectOptJSONObject2 = jSONObject.optJSONObject("gpu");
        put(jSONObject2, "ctxWindow", Integer.valueOf(jSONObject.optInt("ctx_window", 0)));
        put(jSONObject2, "ctxUsed", Integer.valueOf(jSONObject.optInt("ctx_used", 0)));
        if (jSONObject.has("gpu_used_mb")) {
            iOptInt = jSONObject.optInt("gpu_used_mb", 0);
        } else {
            iOptInt = jSONObjectOptJSONObject2 == null ? 0 : jSONObjectOptJSONObject2.optInt("used_mb", 0);
        }
        put(jSONObject2, "gpuUsedMb", Integer.valueOf(iOptInt));
        if (jSONObject.has("gpu_total_mb")) {
            iOptInt2 = jSONObject.optInt("gpu_total_mb", 0);
        } else {
            iOptInt2 = jSONObjectOptJSONObject2 == null ? 0 : jSONObjectOptJSONObject2.optInt("total_mb", 0);
        }
        put(jSONObject2, "gpuTotalMb", Integer.valueOf(iOptInt2));
        put(jSONObject2, "queueWaiting", Integer.valueOf(jSONObject.optInt("queue_waiting", 0)));
        put(jSONObject2, "queueRunning", Integer.valueOf(jSONObject.optInt("queue_running", 0)));
        put(jSONObject2, "rttMs", Integer.valueOf((int) Math.max(0L, j)));
        put(jSONObject2, "at", Long.valueOf(System.currentTimeMillis() / 1000));
        return jSONObject2;
    }

    private static JSONObject fromStatus(PcChat.Cfg cfg, String str, JSONObject jSONObject, long j) {
        JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("runtime");
        JSONObject jSONObjectOptJSONObject2 = jSONObject.optJSONObject("gpu");
        JSONObject jSONObjectOptJSONObject3 = jSONObject.optJSONObject("llm");
        JSONObject jSONObjectOptJSONObject4 = jSONObject.optJSONObject("jobs");
        JSONObject jSONObject2 = new JSONObject();
        put(jSONObject2, "ok", true);
        put(jSONObject2, "base", str);
        String str2 = str(jSONObjectOptJSONObject, "alias");
        if (str2.length() == 0) {
            str2 = str(jSONObjectOptJSONObject3, "model");
        }
        String str3 = str(jSONObjectOptJSONObject, "model_name");
        String strNz = nz(cfg == null ? "" : cfg.model);
        if (strNz.length() != 0) {
            str2 = strNz;
        }
        put(jSONObject2, "model", str2);
        put(jSONObject2, "modelName", str3);
        put(jSONObject2, "protocol", str(jSONObject, "protocol"));
        put(jSONObject2, "mode", "");
        put(jSONObject2, "switching", false);
        put(jSONObject2, "target", "");
        put(jSONObject2, "phase", "");
        put(jSONObject2, "progress", 0);
        put(jSONObject2, "ctxWindow", Integer.valueOf(jSONObjectOptJSONObject == null ? 0 : jSONObjectOptJSONObject.optInt("n_ctx", 0)));
        put(jSONObject2, "ctxUsed", 0);
        put(jSONObject2, "gpuUsedMb", Integer.valueOf(jSONObjectOptJSONObject2 == null ? 0 : jSONObjectOptJSONObject2.optInt("used_mb", 0)));
        put(jSONObject2, "gpuTotalMb", Integer.valueOf(jSONObjectOptJSONObject2 == null ? 0 : jSONObjectOptJSONObject2.optInt("total_mb", 0)));
        put(jSONObject2, "queueWaiting", 0);
        put(jSONObject2, "queueRunning", Integer.valueOf(jSONObjectOptJSONObject4 != null ? jSONObjectOptJSONObject4.optInt("running", 0) : 0));
        put(jSONObject2, "rttMs", Integer.valueOf((int) Math.max(0L, j)));
        put(jSONObject2, "at", Long.valueOf(System.currentTimeMillis() / 1000));
        return jSONObject2;
    }

    public static JSONObject configGet() {
        JSONObject jSONObject = new JSONObject();
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            boolean z = true;
            put(jSONObject, "ok", true);
            String strNz = "";
            put(jSONObject, "base", cfgLoad == null ? "" : nz(cfgLoad.base));
            if (cfgLoad != null) {
                strNz = nz(cfgLoad.model);
            }
            put(jSONObject, "model", strNz);
            put(jSONObject, "hasToken", Boolean.valueOf(cfgLoad != null && nz(cfgLoad.token).length() > 0));
            if (cfgLoad == null) {
                z = false;
            }
            put(jSONObject, "hasConfig", Boolean.valueOf(z));
            return jSONObject;
        } catch (Throwable th) {
            return fail("读取配置失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject configPost(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            String strNz = cfgLoad == null ? "" : nz(cfgLoad.base);
            String strNz2 = cfgLoad == null ? "" : nz(cfgLoad.token);
            String strNz3 = cfgLoad == null ? "" : nz(cfgLoad.model);
            if (jSONObject.has("base")) {
                strNz = (jSONObject.isNull("base") ? "" : jSONObject.optString("base", "")).trim();
                if (!strNz.startsWith("http://") && !strNz.startsWith("https://")) {
                    return fail("地址不合法：必须以 http:// 或 https:// 开头", "config", null);
                }
                if (!PcChat.isSafeBase(strNz)) {
                    return fail("地址不合法：只允许 https，或本机/内网/Tailscale(CGNAT) 的 http 地址", "config", null);
                }
            }
            if (jSONObject.has("token")) {
                String strTrim = (jSONObject.isNull("token") ? "" : jSONObject.optString("token", "")).trim();
                if (strTrim.length() > 0) {
                    strNz2 = strTrim;
                }
            }
            if (jSONObject.has("model")) {
                strNz3 = (jSONObject.isNull("model") ? "" : jSONObject.optString("model", "")).trim();
            }
            String strRenderConfig = renderConfig(strNz, strNz2, strNz3);
            try {
                Core core = Core.get();
                if (core != null && core.vault() != null) {
                    core.vault().write(PcChat.CFG_FILE, strRenderConfig);
                    clearHandshakeCache();
                    try {
                        PcChat.resetCaches();
                    } catch (Throwable th) {
                    }
                    JSONObject jSONObject2 = new JSONObject();
                    boolean z = true;
                    put(jSONObject2, "ok", true);
                    put(jSONObject2, "base", strNz);
                    put(jSONObject2, "model", strNz3);
                    if (strNz2.length() <= 0) {
                        z = false;
                    }
                    put(jSONObject2, "hasToken", Boolean.valueOf(z));
                    return jSONObject2;
                }
                return fail("写入配置失败：笔记库未就绪", "other", null);
            } catch (Throwable th2) {
                return fail("写入配置失败：" + msg(th2), "other", null);
            }
        } catch (Throwable th3) {
            return fail("保存配置失败：" + msg(th3), "other", null);
        }
    }

    private static String renderConfig(String str, String str2, String str3) {
        String str4;
        boolean z;
        boolean z2;
        String str5 = "";
        try {
            Core core = Core.get();
            str4 = (core == null || core.vault() == null) ? "" : core.vault().read(PcChat.CFG_FILE);
        } catch (Throwable th) {
            str4 = "";
        }
        if (str4 == null) {
            str4 = "";
        }
        StringBuilder sb = new StringBuilder();
        int i = 0;
        if (str4.trim().length() == 0) {
            sb.append("# PC 算力桥接配置（地址由自动发现回写，令牌只在本机）\n");
            z = false;
            z2 = false;
        } else {
            String[] strArrSplit = str4.split("\r?\n", -1);
            int i2 = 0;
            z = false;
            z2 = false;
            while (i < strArrSplit.length) {
                String str6 = strArrSplit[i] == null ? str5 : strArrSplit[i];
                String strKeyOfLine = keyOfLine(str6);
                String str7 = str5;
                if ("base".equals(strKeyOfLine)) {
                    sb.append("base: ").append(str).append("\n");
                    i2 = 1;
                } else if ("token".equals(strKeyOfLine)) {
                    sb.append("token: ").append(str2).append("\n");
                    z = true;
                } else if ("model".equals(strKeyOfLine)) {
                    sb.append("model: ").append(str3).append("\n");
                    z2 = true;
                } else if (i < strArrSplit.length - 1 || str6.length() > 0) {
                    sb.append(str6).append("\n");
                }
                i++;
                str5 = str7;
            }
            i = i2;
        }
        if (i == 0) {
            sb.append("base: ").append(str).append("\n");
        }
        if (!z) {
            sb.append("token: ").append(str2).append("\n");
        }
        if (!z2) {
            sb.append("model: ").append(str3).append("\n");
        }
        return sb.toString();
    }

    private static String keyOfLine(String str) {
        int iIndexOf;
        if (str == null) {
            return "";
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0 || strTrim.charAt(0) == '#' || (iIndexOf = strTrim.indexOf(58)) <= 0) {
            return "";
        }
        String lowerCase = strTrim.substring(0, iIndexOf).trim().toLowerCase(Locale.US);
        if (!"base".equals(lowerCase) && !"token".equals(lowerCase) && !"model".equals(lowerCase)) {
            return "";
        }
        return lowerCase;
    }

    public static void chat(OutputStream outputStream, String str) {
        JSONObject jSONObject;
        if (str == null) {
            str = "";
        }
        try {
            jSONObject = parse(str);
        } catch (Throwable th) {
            jSONObject = null;
        }
        if (jSONObject == null) {
            writeError(outputStream, "请求体不是合法 JSON", "E_BAD_REQUEST");
            writeDone(outputStream);
            return;
        }
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("messages");
        if (jSONArrayOptJSONArray == null || jSONArrayOptJSONArray.length() == 0) {
            writeError(outputStream, "缺少 messages", "E_BAD_REQUEST");
            writeDone(outputStream);
            return;
        }
        String str2 = str(jSONObject, "session_id");
        int iOptInt = jSONObject.optInt("max_tokens", CloudPayload.DEFAULT_MAX_TOKENS);
        int i = iOptInt < 64 ? 64 : iOptInt;
        boolean z = false;
        JSONObject jSONObjectHandshake = handshake(false);
        if (jSONObjectHandshake != null && jSONObjectHandshake.optBoolean("ok", false)) {
            z = true;
        }
        boolean z2 = z;
        String str3 = z2 ? str(jSONObjectHandshake, "modelName") : "";
        if (str3.length() == 0 && z2) {
            str3 = str(jSONObjectHandshake, "model");
        }
        writeEngine(outputStream, "pc", str3);
        if (hasNonTextContent(jSONArrayOptJSONArray)) {
            chatWithImages(outputStream, jSONArrayOptJSONArray, str2, i, jSONObjectHandshake, z2);
        } else {
            chatAgent(outputStream, jSONArrayOptJSONArray, str2, i);
        }
    }

    private static void chatAgent(OutputStream outputStream, JSONArray jSONArray, String str, int i) {
        writeStage(outputStream, "pc", "正在问 PC 上的模型…");
        try {
            if (str.length() == 0) {
                str = null;
            }
            PcChat.Result resultChat = PcChat.chat(jSONArray, SHELL_SYSTEM_PROMPT, i, outputStream, str);
            if (resultChat == null) {
                writeError(outputStream, "PC 调用失败", "E_OTHER");
                writeDone(outputStream);
                return;
            }
            if ("cancelled".equals(resultChat.kind)) {
                return;
            }
            if (resultChat.ok) {
                writeDone(outputStream);
                return;
            }
            String strCodeForKind = codeForKind(resultChat.kind);
            if (resultChat.error != null) {
                if (resultChat.error.indexOf("空回答") >= 0) {
                    strCodeForKind = "E_EMPTY";
                } else if (resultChat.error.indexOf("还没配置") >= 0) {
                    strCodeForKind = "E_NOCONFIG";
                } else if (resultChat.error.indexOf("探不通") >= 0) {
                    strCodeForKind = "E_OFFLINE";
                } else if (resultChat.error.indexOf("冷却") >= 0) {
                    strCodeForKind = "E_BUSY";
                }
            }
            writeError(outputStream, (resultChat.error == null || resultChat.error.length() == 0) ? "PC 没答上来" : resultChat.error, strCodeForKind);
            writeDone(outputStream);
        } catch (Throwable th) {
            writeError(outputStream, "PC 调用失败：" + msg(th), "E_OTHER");
            writeDone(outputStream);
        }
    }

    /* JADX WARN: Code duplicated, block: B:199:0x0174 A[SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:79:0x016e A[Catch: all -> 0x0222, IOException -> 0x0246, UnknownHostException -> 0x026a, SocketTimeoutException -> 0x0279, TryCatch #12 {UnknownHostException -> 0x026a, all -> 0x0222, blocks: (B:19:0x004e, B:29:0x00a2, B:31:0x00aa, B:33:0x00b6, B:35:0x00cd, B:37:0x00d4, B:105:0x01ae, B:111:0x01c0, B:42:0x00df, B:43:0x00f0, B:45:0x00f6, B:48:0x0103, B:51:0x0113, B:54:0x011d, B:57:0x0124, B:60:0x012e, B:63:0x0135, B:66:0x013c, B:68:0x0144, B:71:0x014b, B:73:0x0158, B:77:0x0161, B:79:0x016e, B:84:0x0179, B:86:0x0183, B:88:0x0189, B:89:0x018d, B:91:0x0193, B:115:0x01ca, B:121:0x01f9), top: B:174:0x004e, outer: #6 }] */
    /* JADX WARN: Code duplicated, block: B:82:0x0176  */
    private static void chatWithImages(OutputStream outputStream, JSONArray jSONArray, String str, int i, JSONObject jSONObject, boolean z) {
        JSONObject jSONObjectOptJSONObject;
        String str2;
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            writeError(outputStream, "未配置电脑地址与令牌", "E_NOCONFIG");
            writeDone(outputStream);
            return;
        }
        if (!z || jSONObject == null) {
            String str3 = jSONObject == null ? "PC 握手失败" : str(jSONObject, "error");
            writeError(outputStream, str3.length() != 0 ? str3 : "PC 握手失败", jSONObject != null ? codeForHandshakeKind(str(jSONObject, "kind")) : "E_OTHER");
            writeDone(outputStream);
            return;
        }
        String str4 = str(jSONObject, "base");
        if (str4.length() == 0) {
            writeError(outputStream, "PC 离线：没有可用地址", "E_OFFLINE");
            writeDone(outputStream);
            return;
        }
        JSONObject jSONObjectBuildImageChatBody = buildImageChatBody(jSONArray, str, i);
        if (jSONObjectBuildImageChatBody == null) {
            writeError(outputStream, "请求构造失败", "E_OTHER");
            writeDone(outputStream);
            return;
        }
        writeStage(outputStream, "pc", "正在问 PC 上的模型…");
        HttpURLConnection httpURLConnection = null;
        try {
            try {
                try {
                    try {
                        HttpURLConnection httpURLConnectionOpenPost = openPost(trimBase(str4) + "/api/chat/stream", cfgLoad, 8000, PcChat.READ_TIMEOUT_MS);
                        httpURLConnectionOpenPost.setRequestProperty("Accept", "text/event-stream");
                        byte[] bytes = jSONObjectBuildImageChatBody.toString().getBytes(StandardCharsets.UTF_8);
                        OutputStream outputStream2 = httpURLConnectionOpenPost.getOutputStream();
                        outputStream2.write(bytes);
                        outputStream2.flush();
                        outputStream2.close();
                        int responseCode = httpURLConnectionOpenPost.getResponseCode();
                        if (responseCode != 401 && responseCode != 403) {
                            if (responseCode >= 200 && responseCode < 300) {
                                String contentType = httpURLConnectionOpenPost.getContentType();
                                boolean z2 = false;
                                boolean z3 = true;
                                if (contentType == null || contentType.toLowerCase(Locale.US).indexOf("text/event-stream") >= 0) {
                                    BufferedReader bufferedReader = new BufferedReader(new InputStreamReader(httpURLConnectionOpenPost.getInputStream(), StandardCharsets.UTF_8));
                                    boolean z4 = false;
                                    while (true) {
                                        String line = bufferedReader.readLine();
                                        if (line != null) {
                                            String strTrim = line.trim();
                                            if (strTrim.startsWith("data:")) {
                                                String strTrim2 = strTrim.substring(5).trim();
                                                if (strTrim2.length() != 0) {
                                                    if (!"[DONE]".equals(strTrim2)) {
                                                        JSONObject jSONObject2 = parse(strTrim2);
                                                        if (jSONObject2 != null) {
                                                            JSONArray jSONArrayOptJSONArray = jSONObject2.optJSONArray("choices");
                                                            if (jSONArrayOptJSONArray == null || jSONArrayOptJSONArray.length() == 0) {
                                                                String str5 = str(jSONObject2, "error");
                                                                if (str5.length() == 0 && (jSONObjectOptJSONObject = jSONObject2.optJSONObject("error")) != null) {
                                                                    str5 = str(jSONObjectOptJSONObject, "message");
                                                                }
                                                                if (str5.length() > 0) {
                                                                    writeError(outputStream, str5, "E_OTHER");
                                                                    writeDone(outputStream);
                                                                    if (httpURLConnectionOpenPost != null) {
                                                                        try {
                                                                            httpURLConnectionOpenPost.disconnect();
                                                                            return;
                                                                        } catch (Throwable th) {
                                                                            return;
                                                                        }
                                                                    }
                                                                    return;
                                                                }
                                                            } else {
                                                                JSONObject jSONObjectOptJSONObject2 = jSONArrayOptJSONArray.optJSONObject(0);
                                                                if (jSONObjectOptJSONObject2 != null) {
                                                                    JSONObject jSONObjectOptJSONObject3 = jSONObjectOptJSONObject2.optJSONObject("delta");
                                                                    if (jSONObjectOptJSONObject3 == null) {
                                                                        jSONObjectOptJSONObject3 = jSONObjectOptJSONObject2.optJSONObject("message");
                                                                    }
                                                                    if (jSONObjectOptJSONObject3 != null) {
                                                                        String str6 = str(jSONObjectOptJSONObject3, "content");
                                                                        if (str6.length() <= 0) {
                                                                            str2 = str(jSONObjectOptJSONObject3, "reasoning_content");
                                                                            if (str2.length() > 0) {
                                                                                if (!writeThink(outputStream, str2)) {
                                                                                    z2 = true;
                                                                                    break;
                                                                                }
                                                                                z4 = true;
                                                                            }
                                                                        } else {
                                                                            if (!writeT(outputStream, str6)) {
                                                                                z2 = true;
                                                                                break;
                                                                            }
                                                                            z4 = true;
                                                                            str2 = str(jSONObjectOptJSONObject3, "reasoning_content");
                                                                            if (str2.length() > 0) {
                                                                                if (!writeThink(outputStream, str2)) {
                                                                                    z2 = true;
                                                                                    break;
                                                                                }
                                                                                z4 = true;
                                                                            }
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                        z3 = z4;
                                        break;
                                    }
                                } else {
                                    String strExtractChatText = extractChatText(new String(readAll(httpURLConnectionOpenPost.getInputStream(), MAX_JSON_BYTES), StandardCharsets.UTF_8));
                                    if (strExtractChatText == null || strExtractChatText.length() <= 0) {
                                        z3 = false;
                                    } else if (!writeT(outputStream, strExtractChatText)) {
                                        z2 = true;
                                    }
                                }
                                if (z2) {
                                    if (httpURLConnectionOpenPost != null) {
                                        try {
                                            httpURLConnectionOpenPost.disconnect();
                                            return;
                                        } catch (Throwable th2) {
                                            return;
                                        }
                                    }
                                    return;
                                }
                                if (z3) {
                                    writeDone(outputStream);
                                    if (httpURLConnectionOpenPost != null) {
                                        httpURLConnectionOpenPost.disconnect();
                                        return;
                                    }
                                    return;
                                }
                                writeError(outputStream, "PC 返回了空回答", "E_EMPTY");
                                writeDone(outputStream);
                                if (httpURLConnectionOpenPost != null) {
                                    try {
                                        httpURLConnectionOpenPost.disconnect();
                                        return;
                                    } catch (Throwable th3) {
                                        return;
                                    }
                                }
                                return;
                            }
                            writeError(outputStream, "PC 返回 HTTP " + responseCode + errSuffix(readError(httpURLConnectionOpenPost)), "E_HTTP");
                            writeDone(outputStream);
                            if (httpURLConnectionOpenPost != null) {
                                try {
                                    httpURLConnectionOpenPost.disconnect();
                                    return;
                                } catch (Throwable th4) {
                                    return;
                                }
                            }
                            return;
                        }
                        writeError(outputStream, "PC 拒绝了令牌（HTTP " + responseCode + "）", "E_AUTH");
                        writeDone(outputStream);
                        if (httpURLConnectionOpenPost != null) {
                            try {
                                httpURLConnectionOpenPost.disconnect();
                            } catch (Throwable th5) {
                            }
                        }
                    } catch (Throwable th6) {
                    }
                } catch (UnknownHostException e) {
                    writeError(outputStream, "PC 地址解析失败（域名可能已过期）", "E_OFFLINE");
                    writeDone(outputStream);
                    if (0 != 0) {
                        httpURLConnection.disconnect();
                    }
                } catch (Throwable th7) {
                    writeError(outputStream, "PC 调用失败：" + msg(th7), "E_OTHER");
                    writeDone(outputStream);
                    if (0 != 0) {
                        httpURLConnection.disconnect();
                    }
                }
            } catch (SocketTimeoutException e2) {
                writeError(outputStream, "PC 连接超时", PluginHost.CODE_TIMEOUT);
                writeDone(outputStream);
                if (0 != 0) {
                    httpURLConnection.disconnect();
                }
            } catch (IOException e3) {
                writeError(outputStream, "连不上 PC：" + msg(e3), "E_OFFLINE");
                writeDone(outputStream);
                if (0 != 0) {
                    httpURLConnection.disconnect();
                }
            }
        } catch (Throwable th8) {
            if (0 != 0) {
                try {
                    httpURLConnection.disconnect();
                } catch (Throwable th9) {
                }
            }
            throw th8;
        }
    }

    /* JADX WARN: Code duplicated, block: B:29:0x0070 A[Catch: all -> 0x00a4, TryCatch #0 {all -> 0x00a4, blocks: (B:3:0x0004, B:4:0x0027, B:6:0x002d, B:30:0x007e, B:9:0x0034, B:11:0x0040, B:14:0x0049, B:16:0x004f, B:19:0x0054, B:21:0x0058, B:29:0x0070, B:24:0x0062, B:26:0x0066, B:31:0x0081, B:33:0x0098, B:35:0x009e), top: B:40:0x0004 }] */
    private static JSONObject buildImageChatBody(JSONArray jSONArray, String str, int i) {
        Object objOpt;
        try {
            JSONArray jSONArray2 = new JSONArray();
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("role", "system");
            jSONObject.put("content", SHELL_SYSTEM_PROMPT);
            jSONArray2.put(jSONObject);
            for (int iMax = Math.max(0, jSONArray.length() - 24); iMax < jSONArray.length(); iMax++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(iMax);
                if (jSONObjectOptJSONObject != null) {
                    String str2 = str(jSONObjectOptJSONObject, "role");
                    if ((CloudPayload.ROLE_USER.equals(str2) || CloudPayload.ROLE_ASSISTANT.equals(str2)) && (objOpt = jSONObjectOptJSONObject.opt("content")) != null && objOpt != JSONObject.NULL) {
                        if (objOpt instanceof String) {
                            if (((String) objOpt).length() != 0) {
                                JSONObject jSONObject2 = new JSONObject();
                                jSONObject2.put("role", str2);
                                jSONObject2.put("content", objOpt);
                                jSONArray2.put(jSONObject2);
                            }
                        } else if ((objOpt instanceof JSONArray) && ((JSONArray) objOpt).length() != 0) {
                            JSONObject jSONObject3 = new JSONObject();
                            jSONObject3.put("role", str2);
                            jSONObject3.put("content", objOpt);
                            jSONArray2.put(jSONObject3);
                        }
                    }
                }
            }
            JSONObject jSONObject4 = new JSONObject();
            jSONObject4.put("messages", jSONArray2);
            jSONObject4.put("max_tokens", Math.max(64, i));
            if (str != null && str.length() > 0) {
                jSONObject4.put("session_id", str);
            }
            return jSONObject4;
        } catch (Throwable th) {
            return null;
        }
    }

    private static boolean hasNonTextContent(JSONArray jSONArray) {
        if (jSONArray == null) {
            return false;
        }
        for (int i = 0; i < jSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                Object objOpt = jSONObjectOptJSONObject.opt("content");
                if (objOpt instanceof JSONArray) {
                    return true;
                }
                if (objOpt != null && objOpt != JSONObject.NULL && !(objOpt instanceof String)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static String extractChatText(String str) {
        JSONObject jSONObjectOptJSONObject;
        JSONObject jSONObject = parse(str);
        if (jSONObject == null) {
            return null;
        }
        if (jSONObject.has("text")) {
            return str(jSONObject, "text");
        }
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("choices");
        if (jSONArrayOptJSONArray != null && jSONArrayOptJSONArray.length() > 0 && (jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(0)) != null) {
            JSONObject jSONObjectOptJSONObject2 = jSONObjectOptJSONObject.optJSONObject("message");
            if (jSONObjectOptJSONObject2 != null) {
                return str(jSONObjectOptJSONObject2, "content");
            }
            if (jSONObjectOptJSONObject.has("text")) {
                return str(jSONObjectOptJSONObject, "text");
            }
        }
        return null;
    }

    public static JSONObject cancel(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            String str2 = str(jSONObject, "session_id");
            if (str2.length() == 0) {
                return fail("缺少 session_id", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            JSONObject jSONObject2 = new JSONObject();
            put(jSONObject2, "session_id", str2);
            return proxyJson("POST", strBaseOf, cfgLoad, "/api/agent/cancel", jSONObject2.toString(), 15000);
        } catch (Throwable th) {
            return fail("取消失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject agentUnread() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/agent/unread", null, 10000);
        } catch (Throwable th) {
            return fail("读取未读提醒失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject agentPending() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/agent/pending", null, 10000);
        } catch (Throwable th) {
            return fail("读取待审批失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject agentApprove(String str) {
        String strTrim;
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("提交审批失败：" + msg(th), "other", null);
            }
        }
        if (strTrim.length() == 0) {
            strTrim = "{}";
        }
        String str2 = strTrim;
        if (parse(str2) == null) {
            return fail("请求体不是合法 JSON", "bad_request", null);
        }
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            return fail("还没配置 PC 地址", "noconfig", null);
        }
        String strBaseOf = baseOf(cfgLoad);
        if (strBaseOf == null) {
            return fail("PC 离线：候选地址都探不通", "offline", null);
        }
        return proxyJsonAllowError("POST", strBaseOf, cfgLoad, "/api/agent/approve", str2, 15000);
    }

    public static JSONObject agentJob(String str) {
        String strTrim;
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("读取续跑状态失败：" + msg(th), "other", null);
            }
        }
        if (!validId(strTrim)) {
            return fail("session_id 不合法", "bad_request", null);
        }
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            return fail("还没配置 PC 地址", "noconfig", null);
        }
        String strBaseOf = baseOf(cfgLoad);
        if (strBaseOf == null) {
            return fail("PC 离线：候选地址都探不通", "offline", null);
        }
        return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/agent/job?session_id=" + URLEncoder.encode(strTrim, "UTF-8"), null, AGENT_JOB_READ_MS);
    }

    public static JSONObject modeGet() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJson("GET", strBaseOf, cfgLoad, "/api/mode", null, PcChat.TASK_READ_TIMEOUT_MS);
        } catch (Throwable th) {
            return fail("读取模式失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject modePost(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            String strTrim = str(jSONObject, "mode").trim();
            if (!"text".equals(strTrim) && !"image".equals(strTrim)) {
                return fail("mode 只能是 text 或 image", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            JSONObject jSONObject2 = new JSONObject();
            put(jSONObject2, "mode", strTrim);
            return proxyJson("POST", strBaseOf, cfgLoad, "/api/mode", jSONObject2.toString(), PcChat.TASK_READ_TIMEOUT_MS);
        } catch (Throwable th) {
            return fail("切换模式失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject resourceGet() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/resource", null, 10000);
        } catch (Throwable th) {
            return fail("读取资源状态失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject modelsGet() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/models", null, 15000);
        } catch (Throwable th) {
            return fail("读取模型清单失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject modelsSwitch(String str) {
        String strTrim;
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("切换模型失败：" + msg(th), "other", null);
            }
        }
        if (strTrim.length() == 0) {
            strTrim = "{}";
        }
        String str2 = strTrim;
        if (parse(str2) == null) {
            return fail("请求体不是合法 JSON", "bad_request", null);
        }
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            return fail("还没配置 PC 地址", "noconfig", null);
        }
        String strBaseOf = baseOf(cfgLoad);
        if (strBaseOf == null) {
            return fail("PC 离线：候选地址都探不通", "offline", null);
        }
        return proxyJsonAllowError("POST", strBaseOf, cfgLoad, "/api/models/switch", str2, 30000);
    }

    public static JSONObject uploadInit(String str) {
        String strTrim;
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("上传初始化失败：" + msg(th), "other", null);
            }
        }
        String str2 = strTrim;
        if (str2.length() != 0 && parse(str2) != null) {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonAllowError("POST", strBaseOf, cfgLoad, "/api/upload/init", str2, PcChat.TASK_READ_TIMEOUT_MS);
        }
        return fail("请求体不是合法 JSON", "bad_request", null);
    }

    public static JSONObject uploadChunk(byte[] bArr, String str, String str2) {
        String strTrim;
        String strTrim2 = "";
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("上传分片失败：" + msg(th), "other", null);
            }
        }
        if (!validUploadId(strTrim)) {
            return fail("upload_id 不合法", "bad_request", null);
        }
        if (str2 != null) {
            try {
                strTrim2 = str2.trim();
            } catch (Throwable th2) {
                return fail("index 不合法", "bad_request", null);
            }
        }
        int i = Integer.parseInt(strTrim2);
        if (i < 0 || i > 9999) {
            return fail("index 不合法（0–9999）", "bad_request", null);
        }
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            return fail("还没配置 PC 地址", "noconfig", null);
        }
        String strBaseOf = baseOf(cfgLoad);
        if (strBaseOf == null) {
            return fail("PC 离线：候选地址都探不通", "offline", null);
        }
        String str3 = "/api/upload/chunk?id=" + URLEncoder.encode(strTrim, "UTF-8") + "&index=" + i;
        if (bArr == null) {
            bArr = new byte[0];
        }
        return softResult(http("PUT", strBaseOf, cfgLoad, str3, bArr, 8000, 30000, MAX_JSON_BYTES, "application/octet-stream"));
    }

    public static JSONObject uploadComplete(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            if (!validUploadId(str(jSONObject, "id"))) {
                return fail("upload_id 不合法", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonAllowError("POST", strBaseOf, cfgLoad, "/api/upload/complete", jSONObject.toString(), UPLOAD_COMPLETE_READ_MS);
        } catch (Throwable th) {
            return fail("完成上传失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject uploadStatus(String str) {
        String strTrim;
        if (str == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str.trim();
            } catch (Throwable th) {
                return fail("读取上传状态失败：" + msg(th), "other", null);
            }
        }
        if (!validUploadId(strTrim)) {
            return fail("upload_id 不合法", "bad_request", null);
        }
        PcChat.Cfg cfgLoad = PcChat.load();
        if (cfgLoad == null) {
            return fail("还没配置 PC 地址", "noconfig", null);
        }
        String strBaseOf = baseOf(cfgLoad);
        if (strBaseOf == null) {
            return fail("PC 离线：候选地址都探不通", "offline", null);
        }
        return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/upload/status?id=" + URLEncoder.encode(strTrim, "UTF-8"), null, 15000);
    }

    public static JSONObject uploadList() {
        try {
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/upload/list", null, 15000);
        } catch (Throwable th) {
            return fail("读取上传列表失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject imageSubmit(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJson("POST", strBaseOf, cfgLoad, "/api/image", jSONObject.toString(), SUBMIT_READ_MS);
        } catch (Throwable th) {
            return fail("提交生图失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject jobGet(String str) {
        try {
            if (!validId(str)) {
                return fail("任务 id 不合法", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJson("GET", strBaseOf, cfgLoad, "/api/job/" + str, null, 15000);
        } catch (Throwable th) {
            return fail("读取任务失败：" + msg(th), "other", null);
        }
    }

    public static Binary imageBytes(String str, String str2, String str3) {
        String str4;
        Binary binary = new Binary();
        try {
            if (!validId(str)) {
                binary.error = "任务 id 不合法";
                binary.kind = "bad_request";
                return binary;
            }
            String str5 = "";
            if (str2 == null || str2.trim().length() <= 0) {
                str4 = "";
            } else {
                String lowerCase = str2.trim().toLowerCase(Locale.US);
                if ("webp".equals(lowerCase) || "png".equals(lowerCase) || "jpg".equals(lowerCase) || "jpeg".equals(lowerCase)) {
                    str4 = "fmt=" + lowerCase;
                } else {
                    binary.error = "fmt 不合法（只支持 webp/png/jpg/jpeg）";
                    binary.kind = "bad_request";
                    return binary;
                }
            }
            if (str3 != null && str3.trim().length() > 0) {
                try {
                    int i = Integer.parseInt(str3.trim());
                    if (i < 1 || i > 8192) {
                        binary.error = "w 不合法（1–8192）";
                        binary.kind = "bad_request";
                        return binary;
                    }
                    str4 = str4 + (str4.length() > 0 ? "&" : "") + "w=" + i;
                } catch (Throwable th) {
                    binary.error = "w 不合法";
                    binary.kind = "bad_request";
                    return binary;
                }
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                binary.error = "还没配置 PC 地址";
                binary.kind = "noconfig";
                return binary;
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                binary.error = "PC 离线：候选地址都探不通";
                binary.kind = "offline";
                return binary;
            }
            HttpResp httpRespHttp = http("GET", strBaseOf, cfgLoad, "/api/job/" + str + "/image" + (str4.length() > 0 ? "?" + str4 : ""), null, 8000, 30000, MAX_IMAGE_BYTES);
            if (httpRespHttp.status == 0) {
                binary.error = httpRespHttp.error;
                binary.kind = httpRespHttp.kind;
                return binary;
            }
            if (httpRespHttp.status != 401 && httpRespHttp.status != 403) {
                if (httpRespHttp.status != 200) {
                    binary.error = "PC 返回 HTTP " + httpRespHttp.status + errSuffix(pcMessage(httpRespHttp.body));
                    binary.kind = "other";
                    return binary;
                }
                if (httpRespHttp.contentType != null) {
                    str5 = httpRespHttp.contentType;
                }
                if (!str5.toLowerCase(Locale.US).startsWith("image/")) {
                    binary.error = "PC 没有返回图片" + errSuffix(pcMessage(httpRespHttp.body));
                    binary.kind = "other";
                    return binary;
                }
                binary.ok = true;
                binary.bytes = httpRespHttp.body;
                binary.contentType = str5;
                return binary;
            }
            binary.error = "PC 拒绝了令牌（HTTP " + httpRespHttp.status + "）";
            binary.kind = "auth";
            return binary;
        } catch (Throwable th2) {
            binary.ok = false;
            binary.error = "读取图片失败：" + msg(th2);
            binary.kind = "other";
            return binary;
        }
    }

    public static JSONObject images(String str) {
        try {
            int iClampLimit = clampLimit(str, 30, 100);
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            return strBaseOf == null ? fail("PC 离线：候选地址都探不通", "offline", null) : proxyJson("GET", strBaseOf, cfgLoad, "/api/images?limit=" + iClampLimit, null, PcChat.TASK_READ_TIMEOUT_MS);
        } catch (Throwable th) {
            return fail("读取画廊失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject favorites(String str) {
        try {
            int iClampLimit = clampLimit(str, 30, 100);
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            return strBaseOf == null ? fail("PC 离线：候选地址都探不通", "offline", null) : proxyJson("GET", strBaseOf, cfgLoad, "/api/favorites?limit=" + iClampLimit, null, PcChat.TASK_READ_TIMEOUT_MS);
        } catch (Throwable th) {
            return fail("读取收藏失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject golden(String str) {
        try {
            int iClampLimit = clampLimit(str, 30, 100);
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            return strBaseOf == null ? fail("PC 离线：候选地址都探不通", "offline", null) : proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/golden?limit=" + iClampLimit, null, 15000);
        } catch (Throwable th) {
            return fail("读取收藏失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject tasks(String str) {
        try {
            int iClampLimit = clampLimit(str, 50, 150);
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            return strBaseOf == null ? fail("PC 离线：候选地址都探不通", "offline", null) : proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/tasks?limit=" + iClampLimit, null, PcChat.TASK_READ_TIMEOUT_MS);
        } catch (Throwable th) {
            return fail("读取任务队列失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject taskGet(String str) {
        try {
            if (!validId(str)) {
                return fail("任务 id 不合法", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("GET", strBaseOf, cfgLoad, "/api/tasks/" + str, null, 15000);
        } catch (Throwable th) {
            return fail("读取任务详情失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject taskDelete(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            String str2 = str(jSONObject, "id");
            if (!validId(str2)) {
                return fail("任务 id 不合法", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("DELETE", strBaseOf, cfgLoad, "/api/tasks/" + str2, null, 15000);
        } catch (Throwable th) {
            return fail("删除任务失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject taskAbort(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            String str2 = str(jSONObject, "id");
            if (!validId(str2)) {
                return fail("任务 id 不合法", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonSoftError("POST", strBaseOf, cfgLoad, "/api/tasks/" + str2 + "/abort", "{}", 15000);
        } catch (Throwable th) {
            return fail("中止任务失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject promptAssist(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            PcChat.Cfg cfgLoad = PcChat.load();
            if (cfgLoad == null) {
                return fail("还没配置 PC 地址", "noconfig", null);
            }
            String strBaseOf = baseOf(cfgLoad);
            if (strBaseOf == null) {
                return fail("PC 离线：候选地址都探不通", "offline", null);
            }
            return proxyJsonAllowError("POST", strBaseOf, cfgLoad, "/api/prompt/assist", jSONObject.toString(), ASSIST_READ_MS);
        } catch (Throwable th) {
            return fail("提示词助手失败：" + msg(th), "other", null);
        }
    }

    public static JSONObject like(String str) {
        if (str == null) {
            str = "";
        }
        try {
            JSONObject jSONObject = parse(str);
            if (jSONObject == null) {
                return fail("请求体不是合法 JSON", "bad_request", null);
            }
            String str2 = str(jSONObject, "id");
            if (validId(str2)) {
                boolean zOptBoolean = jSONObject.optBoolean("on", false);
                PcChat.Cfg cfgLoad = PcChat.load();
                if (cfgLoad == null) {
                    return fail("还没配置 PC 地址", "noconfig", null);
                }
                String strBaseOf = baseOf(cfgLoad);
                if (strBaseOf == null) {
                    return fail("PC 离线：候选地址都探不通", "offline", null);
                }
                JSONObject jSONObject2 = new JSONObject();
                put(jSONObject2, "on", Boolean.valueOf(zOptBoolean));
                return proxyJson("POST", strBaseOf, cfgLoad, "/api/job/" + str2 + "/like", jSONObject2.toString(), 30000);
            }
            return fail("任务 id 不合法", "bad_request", null);
        } catch (Throwable th) {
            return fail("收藏操作失败：" + msg(th), "other", null);
        }
    }

    private static boolean validId(String str) {
        return str != null && JOB_ID.matcher(str).matches();
    }

    private static boolean validUploadId(String str) {
        return str != null && UPLOAD_ID.matcher(str).matches();
    }

    private static int clampLimit(String str, int i, int i2) {
        int i3;
        if (str != null && str.trim().length() > 0) {
            try {
                i3 = Integer.parseInt(str.trim());
            } catch (Throwable th) {
                i3 = i;
            }
        } else {
            i3 = i;
        }
        if (i3 > 0) {
            i = i3;
        }
        return i > i2 ? i2 : i;
    }

    private static String baseOf(PcChat.Cfg cfg) {
        if (cfg == null) {
            return null;
        }
        try {
            return PcChat.chooseBase(cfg);
        } catch (Throwable th) {
            return null;
        }
    }

    private static JSONObject proxyJson(String str, String str2, PcChat.Cfg cfg, String str3, String str4, int i) {
        HttpResp httpRespHttp = http(str, str2, cfg, str3, str4 == null ? null : str4.getBytes(StandardCharsets.UTF_8), 8000, i, MAX_JSON_BYTES);
        if (httpRespHttp.status == 0) {
            return fail(httpRespHttp.error, httpRespHttp.kind, null);
        }
        if (httpRespHttp.status == 401 || httpRespHttp.status == 403) {
            return fail("PC 拒绝了令牌（HTTP " + httpRespHttp.status + "）", "auth", null);
        }
        if (httpRespHttp.status < 200 || httpRespHttp.status >= 300) {
            return fail("PC 返回 HTTP " + httpRespHttp.status + errSuffix(pcMessage(httpRespHttp.body)), "other", null);
        }
        JSONObject jSONObject = parse(httpRespHttp.body);
        if (jSONObject == null) {
            return fail("PC 返回的不是合法 JSON", "other", null);
        }
        return jSONObject;
    }

    private static JSONObject proxyJsonAllowError(String str, String str2, PcChat.Cfg cfg, String str3, String str4, int i) {
        return allowErrorResult(http(str, str2, cfg, str3, str4 == null ? null : str4.getBytes(StandardCharsets.UTF_8), 8000, i, MAX_JSON_BYTES));
    }

    private static JSONObject proxyJsonSoftError(String str, String str2, PcChat.Cfg cfg, String str3, String str4, int i) {
        return softResult(http(str, str2, cfg, str3, str4 == null ? null : str4.getBytes(StandardCharsets.UTF_8), 8000, i, MAX_JSON_BYTES));
    }

    private static JSONObject allowErrorResult(HttpResp httpResp) {
        if (httpResp.status == 0) {
            return fail(httpResp.error, httpResp.kind, null);
        }
        JSONObject jSONObject = parse(httpResp.body);
        if (httpResp.status >= 200 && httpResp.status < 300) {
            return jSONObject == null ? fail("PC 返回的不是合法 JSON", "other", null) : jSONObject;
        }
        if (jSONObject != null) {
            return jSONObject;
        }
        if (httpResp.status == 401 || httpResp.status == 403) {
            return fail("PC 拒绝了令牌（HTTP " + httpResp.status + "）", "auth", null);
        }
        return fail("PC 返回 HTTP " + httpResp.status + errSuffix(pcMessage(httpResp.body)), "other", null);
    }

    private static JSONObject softResult(HttpResp httpResp) {
        if (httpResp.status == 0) {
            return fail(httpResp.error, httpResp.kind, null);
        }
        if (httpResp.status == 401 || httpResp.status == 403) {
            return fail("PC 拒绝了令牌（HTTP " + httpResp.status + "）", "auth", null);
        }
        JSONObject jSONObject = parse(httpResp.body);
        if (httpResp.status < 200 || httpResp.status >= 300) {
            return jSONObject != null ? jSONObject : fail("PC 返回 HTTP " + httpResp.status + errSuffix(pcMessage(httpResp.body)), "other", null);
        }
        return jSONObject == null ? fail("PC 返回的不是合法 JSON", "other", null) : jSONObject;
    }

    private static HttpResp http(String str, String str2, PcChat.Cfg cfg, String str3, byte[] bArr, int i, int i2, int i3) {
        return http(str, str2, cfg, str3, bArr, i, i2, i3, null);
    }

    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r0v13, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v20, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v24, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v29, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v35, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v38, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v45, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r0v6, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r5v0, types: [com.local.workbench.PcShell$1, java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r5v1, types: [java.net.HttpURLConnection] */
    /* JADX WARN: Type inference failed for: r5v5 */
    private static HttpResp http(String str, String str2, PcChat.Cfg cfg, String str3, byte[] bArr, int i, int i2, int i3, String str4) {
        ?? r5 = 0;
        InputStream errorStream = null;
        HttpURLConnection httpURLConnection = null;
        HttpURLConnection httpURLConnection2 = null;
        HttpURLConnection httpURLConnection3 = null;
        HttpResp httpResp = new HttpResp();
        long jCurrentTimeMillis = System.currentTimeMillis();
        try {
            try {
                HttpURLConnection httpURLConnection4 = (HttpURLConnection) new URL(trimBase(str2) + str3).openConnection();
                try {
                    httpURLConnection4.setRequestMethod(str);
                    httpURLConnection4.setConnectTimeout(i);
                    httpURLConnection4.setReadTimeout(i2);
                    httpURLConnection4.setInstanceFollowRedirects(false);
                    httpURLConnection4.setRequestProperty("User-Agent", "workbench-pcchat");
                    if (cfg != null && cfg.token != null && cfg.token.length() > 0) {
                        httpURLConnection4.setRequestProperty("X-WB-Token", cfg.token);
                    }
                    boolean z = true;
                    if (bArr != null) {
                        httpURLConnection4.setDoOutput(true);
                        httpURLConnection4.setRequestProperty("Content-Type", str4 != null ? str4 : "application/json; charset=utf-8");
                        OutputStream outputStream = httpURLConnection4.getOutputStream();
                        outputStream.write(bArr);
                        outputStream.flush();
                        outputStream.close();
                    }
                    int responseCode = httpURLConnection4.getResponseCode();
                    httpResp.status = responseCode;
                    String contentType = httpURLConnection4.getContentType();
                    if (contentType == null) {
                        contentType = "";
                    }
                    httpResp.contentType = contentType;
                    try {
                        errorStream = responseCode >= 400 ? httpURLConnection4.getErrorStream() : httpURLConnection4.getInputStream();
                    } catch (Throwable th) {
                    }
                    if (errorStream != null) {
                        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                        byte[] bArr2 = new byte[AnswerCache.MAX_ANSWER_CHARS];
                        while (true) {
                            int i4 = errorStream.read(bArr2);
                            if (i4 <= 0) {
                                z = false;
                                break;
                            }
                            if (byteArrayOutputStream.size() + i4 > i3) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr2, 0, i4);
                        }
                        if (z) {
                            httpResp.status = 0;
                            httpResp.kind = "other";
                            httpResp.error = "PC 返回内容过大";
                            httpResp.body = new byte[0];
                            httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                            if (httpURLConnection4 != null) {
                                try {
                                    httpURLConnection4.disconnect();
                                } catch (Throwable th2) {
                                }
                            }
                            return httpResp;
                        }
                        httpResp.body = byteArrayOutputStream.toByteArray();
                    }
                    httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (httpURLConnection4 != null) {
                        try {
                            httpURLConnection4.disconnect();
                        } catch (Throwable th3) {
                        }
                    }
                    return httpResp;
                } catch (SocketTimeoutException e) {
                    httpURLConnection = httpURLConnection4;
                    httpResp.status = 0;
                    httpResp.kind = "timeout";
                    httpResp.error = "PC 连接超时";
                    httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th4) {
                        }
                    }
                    return httpResp;
                } catch (UnknownHostException e2) {
                    httpURLConnection2 = httpURLConnection4;
                    httpResp.status = 0;
                    httpResp.kind = "offline";
                    httpResp.error = "PC 地址解析失败（域名可能已过期）";
                    httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (httpURLConnection2 != null) {
                        try {
                            httpURLConnection2.disconnect();
                        } catch (Throwable th5) {
                        }
                    }
                    return httpResp;
                } catch (IOException e3) {
                    e = e3;
                    httpURLConnection3 = httpURLConnection4;
                    httpResp.status = 0;
                    httpResp.kind = "offline";
                    httpResp.error = "连不上 PC：" + msg(e);
                    httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (httpURLConnection3 != null) {
                        try {
                            httpURLConnection3.disconnect();
                        } catch (Throwable th6) {
                        }
                    }
                    return httpResp;
                } catch (Throwable th7) {
                    th = th7;
                    r5 = httpURLConnection4;
                    httpResp.status = 0;
                    httpResp.kind = "other";
                    httpResp.error = "PC 调用失败：" + msg(th);
                    httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                    if (r5 != 0) {
                        try {
                            r5.disconnect();
                        } catch (Throwable th8) {
                        }
                    }
                    return httpResp;
                }
            } catch (Throwable th9) {
                httpResp.ms = System.currentTimeMillis() - jCurrentTimeMillis;
                if (0 == 0) {
                    throw th9;
                }
                try {
                    r5.disconnect();
                    throw th9;
                } catch (Throwable th10) {
                    throw th9;
                }
            }
        } catch (SocketTimeoutException e4) {
        } catch (UnknownHostException e5) {
        } catch (IOException e6) {
            e = e6;
        } catch (Throwable th11) {
            th = th11;
        }
    }

    private static HttpURLConnection openPost(String str, PcChat.Cfg cfg, int i, int i2) throws IOException {
        HttpURLConnection httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
        httpURLConnection.setRequestMethod("POST");
        httpURLConnection.setConnectTimeout(i);
        httpURLConnection.setReadTimeout(i2);
        httpURLConnection.setDoOutput(true);
        httpURLConnection.setInstanceFollowRedirects(false);
        httpURLConnection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        httpURLConnection.setRequestProperty("User-Agent", "workbench-pcchat");
        if (cfg != null && cfg.token != null && cfg.token.length() > 0) {
            httpURLConnection.setRequestProperty("X-WB-Token", cfg.token);
        }
        return httpURLConnection;
    }

    private static String trimBase(String str) {
        String strTrim = str == null ? "" : str.trim();
        while (strTrim.endsWith("/")) {
            strTrim = strTrim.substring(0, strTrim.length() - 1);
        }
        return strTrim;
    }

    private static JSONObject fail(String str, String str2, String str3) {
        JSONObject jSONObject = new JSONObject();
        put(jSONObject, "ok", false);
        if (str == null) {
            str = "";
        }
        put(jSONObject, "error", str);
        if (str2 == null || str2.length() == 0) {
            str2 = "other";
        }
        put(jSONObject, "kind", str2);
        if (str3 != null) {
            put(jSONObject, "base", str3);
        }
        return jSONObject;
    }

    private static void put(JSONObject jSONObject, String str, Object obj) {
        try {
            jSONObject.put(str, obj);
        } catch (Throwable th) {
        }
    }

    private static String str(JSONObject jSONObject, String str) {
        Object objOpt;
        if (jSONObject == null || str == null) {
            return "";
        }
        try {
            if (!jSONObject.isNull(str) && (objOpt = jSONObject.opt(str)) != null && objOpt != JSONObject.NULL) {
                String strValueOf = String.valueOf(objOpt);
                return "null".equals(strValueOf) ? "" : strValueOf;
            }
            return "";
        } catch (Throwable th) {
            return "";
        }
    }

    private static String nz(String str) {
        return str == null ? "" : str;
    }

    private static String msg(Throwable th) {
        if (th == null) {
            return "";
        }
        return th.getMessage() == null ? String.valueOf(th) : th.getMessage();
    }

    private static String errSuffix(String str) {
        return (str == null || str.length() == 0) ? "" : "：" + str;
    }

    private static JSONObject parse(byte[] bArr) {
        if (bArr == null || bArr.length == 0) {
            return null;
        }
        return parse(new String(bArr, StandardCharsets.UTF_8));
    }

    private static JSONObject parse(String str) {
        if (str == null || str.trim().length() == 0) {
            return null;
        }
        try {
            return new JSONObject(str);
        } catch (Throwable th) {
            return null;
        }
    }

    private static String pcMessage(byte[] bArr) {
        JSONObject jSONObjectOptJSONObject;
        JSONObject jSONObject = parse(bArr);
        if (jSONObject == null) {
            return "";
        }
        String str = str(jSONObject, "message");
        if (str.length() == 0) {
            str = str(jSONObject, "error");
        }
        if (str.length() == 0) {
            str = str(jSONObject, "detail");
        }
        if (str.length() == 0 && (jSONObjectOptJSONObject = jSONObject.optJSONObject("error")) != null) {
            str = str(jSONObjectOptJSONObject, "message");
        }
        return str.length() > 200 ? str.substring(0, 200) + "…" : str;
    }

    private static byte[] readAll(InputStream inputStream, int i) throws IOException {
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        byte[] bArr = new byte[4096];
        while (true) {
            int i2 = inputStream.read(bArr);
            if (i2 <= 0 || byteArrayOutputStream.size() + i2 > i) {
                break;
            }
            byteArrayOutputStream.write(bArr, 0, i2);
        }
        return byteArrayOutputStream.toByteArray();
    }

    private static String readError(HttpURLConnection httpURLConnection) {
        try {
            InputStream errorStream = httpURLConnection.getErrorStream();
            if (errorStream == null) {
                return "";
            }
            return pcMessage(readAll(errorStream, 65536));
        } catch (Throwable th) {
            return "";
        }
    }

    private static String codeForKind(String str) {
        if ("auth".equals(str)) {
            return "E_AUTH";
        }
        if ("timeout".equals(str)) {
            return PluginHost.CODE_TIMEOUT;
        }
        if ("dns".equals(str) || "offline".equals(str)) {
            return "E_OFFLINE";
        }
        if ("cooldown".equals(str)) {
            return "E_BUSY";
        }
        if ("http".equals(str)) {
            return "E_HTTP";
        }
        return "cancelled".equals(str) ? "E_CANCELLED" : "E_OTHER";
    }

    private static String codeForHandshakeKind(String str) {
        if ("noconfig".equals(str)) {
            return "E_NOCONFIG";
        }
        if ("offline".equals(str)) {
            return "E_OFFLINE";
        }
        if ("auth".equals(str)) {
            return "E_AUTH";
        }
        return "timeout".equals(str) ? PluginHost.CODE_TIMEOUT : "E_OTHER";
    }

    private static boolean writeEvent(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return true;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            if (str2 == null) {
                str2 = "";
            }
            jSONObject.put(str, str2);
            return writeRaw(outputStream, jSONObject);
        } catch (Throwable th) {
            return true;
        }
    }

    private static boolean writeT(OutputStream outputStream, String str) {
        return writeEvent(outputStream, "t", str);
    }

    private static boolean writeThink(OutputStream outputStream, String str) {
        return writeEvent(outputStream, "think", str);
    }

    private static void writeStage(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("stage", str);
            if (str2 != null) {
                jSONObject.put("label", str2);
            }
            writeRaw(outputStream, jSONObject);
        } catch (Throwable th) {
        }
    }

    private static void writeEngine(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("engine", str);
            if (str2 != null && str2.length() > 0) {
                jSONObject.put("model", str2);
            }
            writeRaw(outputStream, jSONObject);
        } catch (Throwable th) {
        }
    }

    private static void writeError(OutputStream outputStream, String str, String str2) {
        if (outputStream == null) {
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            if (str == null) {
                str = "";
            }
            jSONObject.put("error", str);
            if (str2 == null) {
                str2 = "E_OTHER";
            }
            jSONObject.put("code", str2);
            writeRaw(outputStream, jSONObject);
        } catch (Throwable th) {
        }
    }

    private static void writeDone(OutputStream outputStream) {
        if (outputStream == null) {
            return;
        }
        try {
            outputStream.write("data: {\"done\":true}\n\n".getBytes(StandardCharsets.UTF_8));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private static boolean writeRaw(OutputStream outputStream, JSONObject jSONObject) {
        if (outputStream == null) {
            return true;
        }
        try {
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes(StandardCharsets.UTF_8));
            outputStream.flush();
            return true;
        } catch (Throwable th) {
            return false;
        }
    }
}
