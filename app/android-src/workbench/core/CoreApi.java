package com.local.workbench.core;

import android.util.Log;
import com.local.workbench.automation.AutomationBridge;
import com.local.workbench.automation.Rule;
import com.local.workbench.automation.RuleStore;
import com.local.workbench.inbox.BgBridge;
import com.local.workbench.inbox.Inbox;
import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.kernel.PermGateway;
import com.local.workbench.kernel.PluginHost;
import com.local.workbench.kernel.PluginState;
import com.local.workbench.pipeline.CacheStats;
import com.local.workbench.pipeline.CloudPayload;
import java.io.File;
import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class CoreApi {
    public static final int MAX_BODY_BYTES = 1048576;
    public static final int MAX_DOC_ID = 128;
    public static final int MAX_MESSAGES = 64;
    public static final int MAX_MESSAGE_CHARS = 32000;
    public static final int MAX_META_BYTES = 16384;
    public static final int MAX_QUERY_CHARS = 4096;
    public static final int MAX_QUERY_ROWS = 1000;
    public static final int MAX_TEXT_CHARS = 200000;
    private static final long PLUGIN_RELOAD_MIN_INTERVAL_MS = 2000;
    public static final String PREFIX = "/api/core";
    public static final String SHARED_PREFIX = "shared:";
    private static final String TAG = "CoreApi";
    private static volatile long lastReloadAt = 0;
    private static final Pattern COLLECTION_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{0,31}(:[a-z][a-z0-9-]{0,31})?$");

    public static final class HttpResult {
        public final String body;
        public final int status;

        HttpResult(int i, String str) {
            this.status = i;
            this.body = str;
        }
    }

    private CoreApi() {
    }

    public static HttpResult handleRequest(String str, String str2, String str3, String str4, String str5) {
        return dispatch(str, str2, str3, str4, str5, null, false);
    }

    public static HttpResult handleRequest(String str, String str2, String str3, String str4, String str5, String str6) {
        return dispatch(str, str2, str3, str4, str5, str6, false);
    }

    public static String handle(String str, String str2, String str3, String str4) {
        if (!isHost(str4)) {
            return error(403, "E_PERMISSION", "进程内入口只允许宿主调用").body;
        }
        HttpResult httpResultDispatch = dispatch(str, str2, str3, str4, null, null, true);
        if (httpResultDispatch == null) {
            return null;
        }
        return httpResultDispatch.body;
    }

    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r16v0 */
    /* JADX WARN: Type inference failed for: r16v1 */
    /* JADX WARN: Type inference failed for: r16v2 */
    /* JADX WARN: Type inference failed for: r16v3 */
    /* JADX WARN: Type inference failed for: r16v5, types: [boolean] */
    /* JADX WARN: Type inference failed for: r16v6 */
    /* JADX WARN: Type inference failed for: r2v6, types: [java.lang.String] */
    private static HttpResult dispatch(String str, String str2, String str3, String str4, String str5, String str6, boolean z) {
        String strSubstring;
        String strSubstring2;
        String upperCase;
        ?? IsHost;
        ?? r16;
        Throwable th;
        JSONObject jSONObject;
        if (str2 == null) {
            return null;
        }
        int iIndexOf = str2.indexOf(63);
        if (iIndexOf < 0) {
            strSubstring = str2;
            strSubstring2 = null;
        } else {
            strSubstring2 = str2.substring(iIndexOf + 1);
            strSubstring = str2.substring(0, iIndexOf);
        }
        if (!strSubstring.startsWith(PREFIX)) {
            return null;
        }
        Core core = Core.get();
        if (core != null) {
            if (str != null) {
                upperCase = str.toUpperCase(Locale.US);
            } else {
                upperCase = "GET";
            }
            try {
                try {
                    try {
                        if (strSubstring.equals("/api/core/health")) {
                            if (!"GET".equals(upperCase)) {
                                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "health 只支持 GET");
                            }
                            return ok(200, core.health().toString());
                        }
                        String strTrim = str4 == null ? "" : str4.trim();
                        if (strTrim.length() == 0) {
                            return error(403, "E_PERMISSION", "缺少 X-WB-Module 请求头");
                        }
                        IsHost = isHost(strTrim);
                        if (IsHost == 0 && core.modules().get(strTrim) == null) {
                            return error(403, "E_PERMISSION", "模块 " + strTrim + " 未注册");
                        }
                        try {
                            if (!z && core.tokenRequired()) {
                                if (str5 == null || str5.trim().length() == 0) {
                                    return error(403, "E_PERMISSION", "缺少 X-WB-Token 请求头");
                                }
                                if (!core.verifyToken(str5)) {
                                    return error(403, "E_PERMISSION", "会话令牌无效");
                                }
                                String str7 = core.tokenSubject(str5);
                                if (str7 == null) {
                                    return error(403, "E_PERMISSION", "会话令牌无效");
                                }
                                if (isHost(strTrim)) {
                                    if (!"shell".equals(str7)) {
                                        return error(403, "E_PERMISSION", "模块不能以宿主身份调用");
                                    }
                                } else if (!strTrim.equals(str7) && !"shell".equals(str7)) {
                                    return error(403, "E_PERMISSION", "令牌与调用主体不匹配");
                                }
                            }
                            HttpResult httpResultForbiddenCapability = forbiddenCapability(strSubstring, strTrim);
                            if (httpResultForbiddenCapability != null) {
                                return httpResultForbiddenCapability;
                            }
                            if (strSubstring.equals("/api/core/system/status") && !"GET".equals(upperCase)) {
                                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "system/status 只支持 GET");
                            }
                            if ("GET".equals(upperCase)) {
                                if (strSubstring.equals("/api/core/modules")) {
                                    return ok(200, core.modules().listArray().toString());
                                }
                                if (strSubstring.equals("/api/core/models")) {
                                    return modelList(core, strTrim);
                                }
                                if (strSubstring.equals("/api/core/plugins")) {
                                    return pluginList(core, strTrim, wantsRescan(strSubstring2));
                                }
                                if (strSubstring.equals("/api/core/plugins/own")) {
                                    return pluginOwn(core, strTrim);
                                }
                                if (strSubstring.equals("/api/core/fs/roots")) {
                                    return fsRoots(core, strTrim);
                                }
                                if (strSubstring.equals("/api/core/system/status")) {
                                    return systemStatus(core);
                                }
                                if (strSubstring.equals("/api/core/diagnostics/timeline")) {
                                    return diagnosticsTimeline(core, strTrim, strSubstring2);
                                }
                                if (strSubstring.equals("/api/core/inbox/stats")) {
                                    return inboxStats(core, strTrim);
                                }
                                if (strSubstring.equals("/api/core/inbox/recent")) {
                                    return inboxRecent(core, strTrim, strSubstring2);
                                }
                                if (strSubstring.equals("/api/core/inbox/status")) {
                                    return inboxStatus(core, strTrim);
                                }
                                if (strSubstring.equals("/api/core/rules")) {
                                    return rulesList(core, strTrim);
                                }
                                return strSubstring.equals("/api/core/rules/history") ? rulesHistory(core, strTrim, strSubstring2) : error(404, "E_NOT_FOUND", "未知接口：" + strSubstring);
                            }
                            if (!"POST".equals(upperCase)) {
                                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "不支持的方法：" + upperCase);
                            }
                            if (!isJsonContentType(str6)) {
                                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "Content-Type 必须是 application/json");
                            }
                            if (str3 != null && str3.length() > 1048576) {
                                return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "请求体超过 1 MB");
                            }
                            if (str3 != null) {
                                try {
                                    jSONObject = str3.trim().length() == 0 ? new JSONObject() : new JSONObject(str3);
                                } catch (Throwable th2) {
                                    return error(VectorStore.CHUNK_TARGET, "E_INVALID", "请求体不是合法 JSON");
                                }
                            }
                            if (strSubstring.equals("/api/core/fs/list")) {
                                return fsList(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/read")) {
                                return fsRead(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/stat")) {
                                return fsStat(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/write")) {
                                return fsWrite(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/delete")) {
                                return fsDelete(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/mkdir")) {
                                return fsMkdir(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/fs/rename")) {
                                return fsRename(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/db/query")) {
                                return dbQuery(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/db/exec")) {
                                return dbExec(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/vec/search")) {
                                return vecSearch(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/vec/upsert")) {
                                return vecUpsert(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/vec/delete")) {
                                return vecDelete(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/llm/chat")) {
                                return llmChat(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/diagnostics/export")) {
                                return diagnosticsExport(core, strTrim);
                            }
                            if (strSubstring.equals("/api/core/inbox/notif_whitelist")) {
                                return inboxSetWhitelist(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/inbox/notif_switch")) {
                                return inboxNotifSwitch(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/inbox/bg")) {
                                return inboxBackground(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/rules/save")) {
                                return rulesSave(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/rules/delete")) {
                                return rulesDelete(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/rules/run")) {
                                return rulesRun(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/modules/token")) {
                                return moduleToken(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/install")) {
                                return pluginInstall(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/activate")) {
                                return pluginActivate(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/deactivate")) {
                                return pluginDeactivate(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/uninstall")) {
                                return pluginUninstall(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/service")) {
                                return pluginService(core, strTrim, jSONObject);
                            }
                            if (strSubstring.equals("/api/core/plugins/event")) {
                                return pluginEvent(core, strTrim, jSONObject);
                            }
                            return strSubstring.equals("/api/core/plugins/tool") ? pluginTool(core, strTrim, jSONObject) : error(404, "E_NOT_FOUND", "未知接口：" + strSubstring);
                        } catch (Throwable th3) {
                            th = th3;
                        }
                    } catch (Throwable th4) {
                        th = th4;
                        r16 = "E_INTERNAL";
                    }
                } catch (Throwable th5) {
                    th = th5;
                    IsHost = "E_INTERNAL";
                }
            } catch (Db.LimitException e) {
                return error(VectorStore.CHUNK_TARGET, "E_LIMIT", e.getMessage());
            } catch (SqlPolicy.PolicyError e2) {
                return error(VectorStore.CHUNK_TARGET, e2.code != null ? e2.code : "E_INVALID", e2.getMessage());
            }
            th = th;
            r16 = IsHost;
            Log.e(TAG, "核心请求处理失败：" + str2, th);
            return error(Diagnostics.MAX_LIMIT, r16, "服务内部错误");
        }
        return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "核心服务尚未初始化");
    }

    public static String issueToken() {
        Core core = Core.get();
        if (core == null) {
            return null;
        }
        return core.issueToken();
    }

    private static HttpResult pluginList(Core core, String str, boolean z) {
        boolean z2;
        Object obj;
        boolean zIsHost = isHost(str);
        long jCurrentTimeMillis = System.currentTimeMillis();
        boolean z3 = true;
        if (!(jCurrentTimeMillis - lastReloadAt > 2000)) {
            z2 = false;
        } else {
            try {
                core.modules().reload();
                z2 = true;
            } catch (Throwable th) {
                z2 = false;
            }
            lastReloadAt = jCurrentTimeMillis;
        }
        JSONArray jSONArray = new JSONArray();
        List<PluginHost.PluginInfo> listPlugins = core.plugins().plugins();
        int i = 0;
        while (true) {
            obj = "";
            if (i >= listPlugins.size()) {
                break;
            }
            JSONObject json = listPlugins.get(i).toJson();
            ModuleRegistry.Manifest manifest = core.modules().get(json.optString("id", ""));
            if (manifest != null) {
                try {
                    json.put("source", manifest.source);
                    if (zIsHost) {
                        json.put("dir", manifest.dirPath);
                    }
                    json.put("mtime", manifest.mtime);
                    json.put("overridesBuiltin", manifest.overridesBuiltin);
                } catch (Throwable th2) {
                }
                if (PluginState.BLOCKED.equals(json.optString(EffectJournal.KIND_STATE, ""))) {
                    JSONArray jSONArrayBlockedBy = blockedBy(core, json.optString("id", ""));
                    if (jSONArrayBlockedBy.length() > 0) {
                        try {
                            json.put("blockedBy", jSONArrayBlockedBy);
                        } catch (Throwable th3) {
                        }
                    }
                }
                if (zIsHost) {
                    try {
                        JSONArray jSONArray2 = new JSONArray();
                        for (int i2 = 0; i2 < manifest.permissions.size(); i2++) {
                            jSONArray2.put(manifest.permissions.get(i2));
                        }
                        json.put("permissions", jSONArray2);
                    } catch (Throwable th4) {
                    }
                    try {
                        json.put("violations", PermGateway.stats(json.optString("id", "")));
                    } catch (Throwable th5) {
                    }
                }
                jSONArray.put(json);
            }
            i++;
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("plugins", jSONArray);
            if (zIsHost) {
                String strDevRootPath = core.modules().devRootPath();
                if (strDevRootPath != null) {
                    obj = strDevRootPath;
                }
                jSONObject.put("devDir", obj);
                if (strDevRootPath == null || !new File(strDevRootPath).isDirectory()) {
                    z3 = false;
                }
                jSONObject.put("devDirExists", z3);
                if (z && !z2) {
                    jSONObject.put("rescanDeferred", Boolean.TRUE);
                }
            }
        } catch (Throwable th6) {
        }
        return ok(200, jSONObject.toString());
    }

    private static HttpResult pluginOwn(Core core, String str) {
        if (isHost(str)) {
            return error(404, "E_NOT_FOUND", "宿主自身没有插件清单");
        }
        ModuleRegistry.Manifest manifest = core.modules().get(str);
        if (manifest == null) {
            return error(404, "E_NOT_FOUND", "模块没有清单：" + str);
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ok", true);
            jSONObject.put("manifest", PermGateway.ownManifest(manifest));
            jSONObject.put("violations", PermGateway.stats(str));
        } catch (Throwable th) {
        }
        return ok(200, jSONObject.toString());
    }

    private static HttpResult forbiddenCapability(String str, String str2) {
        String[] strArr = {PermGateway.KIND_NET, "http", "fetch", "socket", "clipboard", "location", "notification"};
        for (int i = 0; i < 7; i++) {
            String str3 = strArr[i];
            if (str.equals("/api/core/" + str3) || str.startsWith("/api/core/" + str3 + "/")) {
                String str4 = PermGateway.KIND_NET;
                if (!PermGateway.KIND_NET.equals(str3) && !"http".equals(str3) && !"fetch".equals(str3) && !"socket".equals(str3)) {
                    str4 = PermGateway.KIND_PERMISSION;
                }
                PermGateway.record(str2, str4);
                return error(403, "E_PERMISSION", "宿主不提供「" + str3 + "」能力（" + str3 + ".* 权限不存在，插件不能出网或碰系统能力）");
            }
        }
        return null;
    }

    private static boolean isJsonContentType(String str) {
        if (str == null) {
            return true;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return true;
        }
        int iIndexOf = strTrim.indexOf(59);
        if (iIndexOf >= 0) {
            strTrim = strTrim.substring(0, iIndexOf);
        }
        return "application/json".equals(strTrim.trim().toLowerCase(Locale.US));
    }

    private static boolean wantsRescan(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        String[] strArrSplit = str.split("&");
        for (int i = 0; i < strArrSplit.length; i++) {
            int iIndexOf = strArrSplit[i].indexOf(61);
            if (iIndexOf > 0 && "rescan".equalsIgnoreCase(strArrSplit[i].substring(0, iIndexOf).trim())) {
                String strTrim = strArrSplit[i].substring(iIndexOf + 1).trim();
                return "1".equals(strTrim) || "true".equalsIgnoreCase(strTrim);
            }
        }
        return false;
    }

    private static JSONArray blockedBy(Core core, String str) {
        String str2;
        JSONArray jSONArray = new JSONArray();
        ModuleRegistry.Manifest manifest = core.modules().get(str);
        if (manifest == null || manifest.dependencies == null) {
            return jSONArray;
        }
        for (int i = 0; i < manifest.dependencies.length(); i++) {
            JSONObject jSONObjectOptJSONObject = manifest.dependencies.optJSONObject(i);
            if (jSONObjectOptJSONObject != null && !jSONObjectOptJSONObject.optBoolean("optional", false)) {
                String strTrim = jSONObjectOptJSONObject.optString("id", "").trim();
                if (strTrim.length() != 0) {
                    ModuleRegistry.Manifest manifest2 = core.modules().get(strTrim);
                    if (manifest2 == null) {
                        str2 = "依赖不存在";
                    } else {
                        String strTrim2 = jSONObjectOptJSONObject.optString("version", "*").trim();
                        if (strTrim2.length() > 0 && !"*".equals(strTrim2) && !SemVer.satisfies(manifest2.version, strTrim2)) {
                            str2 = "版本不满足（需要 " + strTrim2 + "，实际 " + manifest2.version + "）";
                        } else if (PluginState.ACTIVE.equals(core.plugins().stateOf(strTrim))) {
                            str2 = null;
                        } else {
                            str2 = "依赖未激活";
                        }
                    }
                    if (str2 != null) {
                        JSONObject jSONObject = new JSONObject();
                        try {
                            jSONObject.put("id", strTrim);
                            jSONObject.put("reason", str2);
                        } catch (Throwable th) {
                        }
                        jSONArray.put(jSONObject);
                    }
                }
            }
        }
        return jSONArray;
    }

    private static HttpResult pluginInstall(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "只有宿主可以安装插件");
        }
        String strPluginId = pluginId(jSONObject);
        if (strPluginId == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        try {
            core.plugins().install(strPluginId);
            lastReloadAt = 0L;
            return pluginOk(core, strPluginId);
        } catch (PluginHost.PluginException e) {
            return pluginError(core, strPluginId, e);
        }
    }

    private static HttpResult pluginActivate(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "只有宿主可以激活插件");
        }
        String strPluginId = pluginId(jSONObject);
        if (strPluginId == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        try {
            core.plugins().activate(strPluginId);
            lastReloadAt = 0L;
            return pluginOk(core, strPluginId);
        } catch (PluginHost.PluginException e) {
            return pluginError(core, strPluginId, e);
        }
    }

    private static HttpResult pluginDeactivate(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "只有宿主可以停用插件");
        }
        String strPluginId = pluginId(jSONObject);
        if (strPluginId == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        try {
            core.plugins().deactivate(strPluginId);
            core.revokeTokens(strPluginId);
            lastReloadAt = 0L;
            return pluginOk(core, strPluginId);
        } catch (PluginHost.PluginException e) {
            return pluginError(core, strPluginId, e);
        }
    }

    private static HttpResult pluginUninstall(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "只有宿主可以卸载插件");
        }
        String strPluginId = pluginId(jSONObject);
        if (strPluginId == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        try {
            JSONObject jSONObjectUninstall = core.plugins().uninstall(strPluginId);
            core.revokeTokens(strPluginId);
            lastReloadAt = 0L;
            JSONObject jSONObject2 = new JSONObject();
            try {
                safePut(jSONObject2, "ok", true);
                jSONObject2.put("id", strPluginId);
                jSONObject2.put(EffectJournal.KIND_STATE, core.plugins().stateOf(strPluginId));
                if (jSONObjectUninstall == null) {
                    jSONObjectUninstall = new JSONObject();
                }
                jSONObject2.put("cleaned", jSONObjectUninstall);
            } catch (Throwable th) {
            }
            return ok(200, jSONObject2.toString());
        } catch (PluginHost.PluginException e) {
            return pluginError(core, strPluginId, e);
        }
    }

    private static HttpResult pluginService(Core core, String str, JSONObject jSONObject) {
        String strTrim = jSONObject.optString("serviceId", jSONObject.optString("id", "")).trim();
        if (strTrim.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 serviceId");
        }
        String strOwnerOf = ownerOf(strTrim, jSONObject, str);
        if (strOwnerOf == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "服务 id 不合法：" + strTrim);
        }
        try {
            Object objInvokeService = core.plugins().invokeService(strOwnerOf, strTrim, jSONObject.optString("method", "").trim(), argsOf(jSONObject));
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", true);
            if (objInvokeService == null) {
                objInvokeService = JSONObject.NULL;
            }
            safePut(jSONObject2, "result", objInvokeService);
            return ok(200, jSONObject2.toString());
        } catch (PluginHost.PluginException e) {
            String strMapServiceCode = mapServiceCode(e.code, e.getMessage());
            return error(statusOfCode(strMapServiceCode), strMapServiceCode, e.getMessage());
        }
    }

    private static HttpResult pluginEvent(Core core, String str, JSONObject jSONObject) {
        String strTrim = jSONObject.optString("eventId", jSONObject.optString("id", "")).trim();
        if (strTrim.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 eventId");
        }
        if (!isHost(str) && !strTrim.startsWith(str + ".")) {
            return error(403, "E_PERMISSION", "只能发布自己前缀的事件：" + strTrim);
        }
        String strOwnerOf = ownerOf(strTrim, jSONObject, str);
        if (strOwnerOf == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "事件 id 不合法：" + strTrim);
        }
        try {
            int iPublishEvent = core.plugins().publishEvent(strOwnerOf, strTrim, jSONObject.optJSONObject("payload"));
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", true);
            safePut(jSONObject2, "delivered", Integer.valueOf(iPublishEvent));
            return ok(200, jSONObject2.toString());
        } catch (PluginHost.PluginException e) {
            String str2 = "E_NOT_FOUND".equals(e.code) ? "E_EVENT_NOT_DECLARED" : e.code;
            return error(statusOfCode(str2), str2, e.getMessage());
        }
    }

    private static HttpResult moduleToken(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "只有宿主能签发模块令牌");
        }
        String strTrim = jSONObject.optString("id", jSONObject.optString("moduleId", "")).trim();
        if (strTrim.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少模块 id");
        }
        if (!"shell".equals(strTrim) && core.modules().get(strTrim) == null && !knownPlugin(core, strTrim)) {
            return error(404, "E_NOT_FOUND", "模块 " + strTrim + " 未注册");
        }
        JSONObject jSONObject2 = new JSONObject();
        safePut(jSONObject2, "ok", true);
        safePut(jSONObject2, "id", strTrim);
        safePut(jSONObject2, "token", core.issueToken(strTrim));
        return ok(200, jSONObject2.toString());
    }

    private static boolean knownPlugin(Core core, String str) {
        try {
            List<PluginHost.PluginInfo> listPlugins = core.plugins().plugins();
            for (int i = 0; i < listPlugins.size(); i++) {
                if (str.equals(listPlugins.get(i).id)) {
                    return true;
                }
            }
        } catch (Throwable th) {
        }
        return false;
    }

    private static HttpResult pluginTool(Core core, String str, JSONObject jSONObject) {
        String strTrim = jSONObject.optString("toolId", jSONObject.optString("id", "")).trim();
        if (strTrim.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 toolId");
        }
        if (!isHost(str)) {
            return error(403, "E_PERMISSION", "工具只能由宿主调用");
        }
        String strOwnerOf = ownerOf(strTrim, jSONObject, str);
        if (strOwnerOf == null) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "工具 id 不合法：" + strTrim);
        }
        try {
            Object objCallTool = core.plugins().callTool(strOwnerOf, strTrim, argsOf(jSONObject));
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", true);
            if (objCallTool == null) {
                objCallTool = JSONObject.NULL;
            }
            safePut(jSONObject2, "result", objCallTool);
            return ok(200, jSONObject2.toString());
        } catch (PluginHost.PluginException e) {
            String strMapToolCode = mapToolCode(e.code, e.getMessage());
            return error(statusOfCode(strMapToolCode), strMapToolCode, e.getMessage());
        }
    }

    private static String pluginId(JSONObject jSONObject) {
        String strTrim = jSONObject.optString("id", jSONObject.optString("pluginId", "")).trim();
        if (strTrim.length() == 0) {
            return null;
        }
        return strTrim;
    }

    private static String ownerOf(String str, JSONObject jSONObject, String str2) {
        String strTrim = jSONObject.optString("pluginId", "").trim();
        if (strTrim.length() > 0) {
            return strTrim;
        }
        int iIndexOf = str.indexOf(46);
        if (iIndexOf <= 0) {
            return null;
        }
        return str.substring(0, iIndexOf);
    }

    private static JSONObject argsOf(JSONObject jSONObject) {
        Object objOpt = jSONObject.opt("args");
        if (objOpt instanceof JSONObject) {
            return (JSONObject) objOpt;
        }
        if (objOpt instanceof JSONArray) {
            JSONArray jSONArray = (JSONArray) objOpt;
            JSONObject jSONObject2 = new JSONObject();
            for (int i = 0; i < jSONArray.length(); i++) {
                try {
                    jSONObject2.put(String.valueOf(i), jSONArray.opt(i));
                } catch (Throwable th) {
                }
            }
            return jSONObject2;
        }
        return new JSONObject();
    }

    private static HttpResult pluginOk(Core core, String str) {
        JSONObject jSONObject = new JSONObject();
        try {
            safePut(jSONObject, "ok", true);
            jSONObject.put("id", str);
            jSONObject.put(EffectJournal.KIND_STATE, core.plugins().stateOf(str));
            List<PluginHost.PluginInfo> listPlugins = core.plugins().plugins();
            for (int i = 0; i < listPlugins.size(); i++) {
                if (str.equals(listPlugins.get(i).id)) {
                    jSONObject.put("plugin", listPlugins.get(i).toJson());
                    break;
                }
            }
        } catch (Throwable th) {
        }
        return ok(200, jSONObject.toString());
    }

    private static HttpResult pluginError(Core core, String str, PluginHost.PluginException pluginException) {
        String str2 = pluginException.code == null ? "E_INTERNAL" : pluginException.code;
        if ("E_CONFLICT".equals(str2) && PluginState.BLOCKED.equals(core.plugins().stateOf(str))) {
            str2 = "E_BLOCKED";
        }
        HttpResult httpResultError = error(statusOfCode(str2), str2, pluginException.getMessage());
        try {
            JSONObject jSONObject = new JSONObject(httpResultError.body);
            jSONObject.put("id", str);
            jSONObject.put(EffectJournal.KIND_STATE, core.plugins().stateOf(str));
            return new HttpResult(httpResultError.status, jSONObject.toString());
        } catch (Throwable th) {
            return httpResultError;
        }
    }

    private static String mapServiceCode(String str, String str2) {
        if (str2 == null) {
            str2 = "";
        }
        if ("E_NOT_FOUND".equals(str)) {
            return "E_SERVICE_NOT_FOUND";
        }
        if ("E_CONFLICT".equals(str)) {
            return "E_UNAVAILABLE";
        }
        if ("E_UNAVAILABLE".equals(str)) {
            return str2.contains("没有实现") ? "E_METHOD_NOT_FOUND" : "E_UNAVAILABLE";
        }
        if ("E_INTERNAL".equals(str)) {
            return "E_SERVICE_FAILED";
        }
        return str == null ? "E_INTERNAL" : str;
    }

    private static String mapToolCode(String str, String str2) {
        if ("E_NOT_FOUND".equals(str)) {
            return "E_TOOL_NOT_FOUND";
        }
        if ("E_CONFLICT".equals(str)) {
            return "E_UNAVAILABLE";
        }
        if ("E_INTERNAL".equals(str)) {
            return "E_TOOL_FAILED";
        }
        return str == null ? "E_INTERNAL" : str;
    }

    private static HttpResult modelList(Core core, String str) {
        core.models();
        JSONArray list = ModelRegistry.list();
        if (isHost(str)) {
            return ok(200, list.toString());
        }
        JSONArray jSONArray = new JSONArray();
        for (int i = 0; i < list.length(); i++) {
            JSONObject jSONObjectOptJSONObject = list.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                JSONObject jSONObject = new JSONObject();
                try {
                    jSONObject.put("id", jSONObjectOptJSONObject.optString("id", ""));
                    jSONObject.put("kind", jSONObjectOptJSONObject.optString("kind", ""));
                    jSONObject.put("ready", jSONObjectOptJSONObject.optBoolean("ready", false));
                    jSONObject.put("sizeMB", jSONObjectOptJSONObject.optDouble("sizeMB", 0.0d));
                } catch (Throwable th) {
                }
                jSONArray.put(jSONObject);
            }
        }
        return ok(200, jSONArray.toString());
    }

    private static HttpResult systemStatus(Core core) {
        try {
            JSONObject json = DeviceStatus.snapshot(core.context()).toJson();
            try {
                json.put("resources", ResourceLedger.snapshot(core).toJson());
            } catch (Throwable th) {
            }
            try {
                JSONObject jSONObjectAll = CacheStats.all();
                if (jSONObjectAll != null) {
                    json.put("caches", jSONObjectAll);
                }
            } catch (Throwable th2) {
            }
            return ok(200, json.toString());
        } catch (Throwable th3) {
            Log.e(TAG, "读取设备状态失败", th3);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取设备状态失败");
        }
    }

    private static RuleStore rulesOf(Core core) {
        return RuleStore.forFiles(core.context().getFilesDir());
    }

    private static HttpResult rulesList(Core core, String str) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            List<Rule> listLoad = rulesOf(core).load();
            JSONArray jSONArray = new JSONArray();
            for (Rule rule : listLoad) {
                JSONObject json = rule.toJson();
                json.put("triggerLabel", rule.triggerLabel());
                json.put("actionLabel", rule.actionLabel());
                jSONArray.put(json);
            }
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("ok", true);
            jSONObject.put("count", jSONArray.length());
            jSONObject.put("rules", jSONArray);
            return ok(200, jSONObject.toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取规则失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取规则失败");
        }
    }

    private static HttpResult rulesHistory(Core core, String str, String str2) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            JSONArray jSONArrayRecentHistory = rulesOf(core).recentHistory(intQuery(str2, "limit", 30));
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("ok", true);
            jSONObject.put("items", jSONArrayRecentHistory);
            return ok(200, jSONObject.toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取规则历史失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取规则历史失败");
        }
    }

    private static HttpResult rulesSave(Core core, String str, JSONObject jSONObject) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("rule");
            if (jSONObjectOptJSONObject == null) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 rule");
            }
            Rule ruleFromJson = Rule.fromJson(jSONObjectOptJSONObject);
            if (Rule.ACTION_WEB_WATCH.equals(ruleFromJson.actionType)) {
                String strTrim = ruleFromJson.url == null ? "" : ruleFromJson.url.trim();
                if (!strTrim.startsWith("http://") && !strTrim.startsWith("https://")) {
                    return error(VectorStore.CHUNK_TARGET, "E_INVALID", "监控网址必须以 http:// 或 https:// 开头");
                }
            }
            boolean zUpsert = rulesOf(core).upsert(ruleFromJson);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", zUpsert);
            jSONObject2.put("id", ruleFromJson.id);
            return ok(zUpsert ? 200 : 500, jSONObject2.toString());
        } catch (Throwable th) {
            Log.e(TAG, "保存规则失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "保存规则失败");
        }
    }

    private static HttpResult rulesDelete(Core core, String str, JSONObject jSONObject) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            String strOptString = jSONObject.optString("id", "");
            if (strOptString.length() == 0) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
            }
            boolean zRemove = rulesOf(core).remove(strOptString);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", zRemove);
            return ok(zRemove ? 200 : 404, jSONObject2.toString());
        } catch (Throwable th) {
            Log.e(TAG, "删除规则失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "删除规则失败");
        }
    }

    private static HttpResult rulesRun(Core core, String str, JSONObject jSONObject) {
        Rule next;
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            String strOptString = jSONObject.optString("id", "");
            Iterator<Rule> it = rulesOf(core).load().iterator();
            do {
                if (!it.hasNext()) {
                    next = null;
                    break;
                }
                next = it.next();
            } while (!next.id.equals(strOptString));
            if (next == null) {
                return error(404, "E_NOT_FOUND", "没有这条规则");
            }
            JSONObject jSONObjectRunNow = AutomationBridge.runNow(next);
            if (jSONObjectRunNow.optBoolean("ok", false)) {
                next.lastRunTs = System.currentTimeMillis();
                next.failCount = 0;
                rulesOf(core).upsert(next);
                rulesOf(core).appendHistory(next.id, next.name, true, jSONObjectRunNow.optString("message", ""), next.lastRunTs);
            } else {
                next.failCount++;
                rulesOf(core).upsert(next);
                rulesOf(core).appendHistory(next.id, next.name, false, jSONObjectRunNow.optString("message", ""), System.currentTimeMillis());
            }
            return ok(200, jSONObjectRunNow.toString());
        } catch (Throwable th) {
            Log.e(TAG, "运行规则失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "运行规则失败");
        }
    }

    private static Inbox inboxOf(Core core) {
        return Inbox.forFiles(core.context().getFilesDir());
    }

    private static HttpResult inboxStats(Core core, String str) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            JSONObject json = inboxOf(core).stats().toJson();
            json.put("ok", true);
            return ok(200, json.toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取收件箱统计失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取收件箱统计失败");
        }
    }

    private static HttpResult inboxRecent(Core core, String str, String str2) {
        String str3 = Inbox.KIND_SHARE;
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            String strStrQuery = strQuery(str2, "kind", Inbox.KIND_SHARE);
            if (Inbox.KIND_SHARE.equals(strStrQuery) || Inbox.KIND_NOTIF.equals(strStrQuery)) {
                str3 = strStrQuery;
            }
            List<Inbox.Item> listRecent = inboxOf(core).recent(str3, intQuery(str2, "limit", 30));
            JSONArray jSONArray = new JSONArray();
            Iterator<Inbox.Item> it = listRecent.iterator();
            while (it.hasNext()) {
                jSONArray.put(it.next().toJson());
            }
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("ok", true);
            jSONObject.put("kind", str3);
            jSONObject.put("count", jSONArray.length());
            jSONObject.put("items", jSONArray);
            return ok(200, jSONObject.toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取收件箱失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取收件箱失败");
        }
    }

    private static HttpResult inboxStatus(Core core, String str) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            core.context();
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("ok", true);
            jSONObject.put("notifGranted", BgBridge.notifGranted());
            jSONObject.put("notifEnabled", BgBridge.notifEnabled());
            jSONObject.put("keepAlive", BgBridge.keepAlive());
            jSONObject.put("bootStart", BgBridge.bootStart());
            List<String[]> listInstalledApps = BgBridge.installedApps();
            JSONArray jSONArray = new JSONArray();
            for (String[] strArr : listInstalledApps) {
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("pkg", strArr[0]);
                jSONObject2.put("label", strArr[1]);
                jSONArray.put(jSONObject2);
            }
            jSONObject.put("apps", jSONArray);
            return ok(200, jSONObject.toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取后台状态失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取后台状态失败");
        }
    }

    private static HttpResult inboxSetWhitelist(Core core, String str, JSONObject jSONObject) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("pkgs");
            ArrayList arrayList = new ArrayList();
            if (jSONArrayOptJSONArray != null) {
                for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                    String strTrim = jSONArrayOptJSONArray.optString(i, "").trim();
                    if (strTrim.length() > 0) {
                        arrayList.add(strTrim);
                    }
                }
            }
            boolean notifWhitelist = inboxOf(core).setNotifWhitelist(arrayList);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", notifWhitelist);
            jSONObject2.put("count", arrayList.size());
            return ok(notifWhitelist ? 200 : 500, jSONObject2.toString());
        } catch (Throwable th) {
            Log.e(TAG, "设置通知白名单失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "设置通知白名单失败");
        }
    }

    private static HttpResult inboxNotifSwitch(Core core, String str, JSONObject jSONObject) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            boolean zOptBoolean = jSONObject.optBoolean("enabled", false);
            BgBridge.setNotifEnabled(zOptBoolean);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", true);
            jSONObject2.put("notifEnabled", zOptBoolean);
            return ok(200, jSONObject2.toString());
        } catch (Throwable th) {
            Log.e(TAG, "切换通知抓取失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "切换通知抓取失败");
        }
    }

    private static HttpResult inboxBackground(Core core, String str, JSONObject jSONObject) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            core.context();
            if (jSONObject.has("keepAlive")) {
                BgBridge.setKeepAlive(jSONObject.optBoolean("keepAlive", false));
            }
            if (jSONObject.has("bootStart")) {
                BgBridge.setBootStart(jSONObject.optBoolean("bootStart", true));
            }
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", true);
            jSONObject2.put("keepAlive", BgBridge.keepAlive());
            jSONObject2.put("bootStart", BgBridge.bootStart());
            return ok(200, jSONObject2.toString());
        } catch (Throwable th) {
            Log.e(TAG, "切换后台常驻失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "切换后台常驻失败");
        }
    }

    private static HttpResult diagnosticsTimeline(Core core, String str, String str2) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            return ok(200, Diagnostics.timeline(core.context(), intQuery(str2, "limit", 50)).toString());
        } catch (Throwable th) {
            Log.e(TAG, "读取请求时间线失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "读取请求时间线失败");
        }
    }

    private static HttpResult diagnosticsExport(Core core, String str) {
        String strDiagDenied = diagDenied(core, str);
        if (strDiagDenied != null) {
            return error(403, "E_PERMISSION", strDiagDenied);
        }
        try {
            JSONObject jSONObjectExport = Diagnostics.export(core.context());
            return ok(jSONObjectExport.optBoolean("ok", false) ? 200 : 500, jSONObjectExport.toString());
        } catch (Throwable th) {
            Log.e(TAG, "导出诊断包失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "导出诊断包失败");
        }
    }

    private static String diagDenied(Core core, String str) {
        if (isHost(str)) {
            return null;
        }
        try {
            if (core.modules().checkPermission(str, "diag.read")) {
                return null;
            }
        } catch (Throwable th) {
        }
        return "模块 " + str + " 没有 diag.read 权限（不能读请求日志）";
    }

    private static int intQuery(String str, String str2, int i) {
        if (str == null || str.length() == 0) {
            return i;
        }
        String[] strArrSplit = str.split("&");
        for (int i2 = 0; i2 < strArrSplit.length; i2++) {
            int iIndexOf = strArrSplit[i2].indexOf(61);
            if (iIndexOf > 0 && str2.equals(strArrSplit[i2].substring(0, iIndexOf).trim())) {
                try {
                    return Integer.parseInt(strArrSplit[i2].substring(iIndexOf + 1).trim());
                } catch (Throwable th) {
                    return i;
                }
            }
        }
        return i;
    }

    private static String strQuery(String str, String str2, String str3) {
        if (str == null || str.length() == 0) {
            return str3;
        }
        String[] strArrSplit = str.split("&");
        for (int i = 0; i < strArrSplit.length; i++) {
            int iIndexOf = strArrSplit[i].indexOf(61);
            if (iIndexOf > 0 && str2.equals(strArrSplit[i].substring(0, iIndexOf).trim())) {
                try {
                    return URLDecoder.decode(strArrSplit[i].substring(iIndexOf + 1).trim(), "UTF-8");
                } catch (Throwable th) {
                    return str3;
                }
            }
        }
        return str3;
    }

    private static HttpResult fsRoots(Core core, String str) {
        JSONObject jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        if ((isHost(str) || fsPermission(core, str, "fs.read") || fsPermission(core, str, "fs.write")) && pluginActiveGate(core, str)) {
            List<String> listRootPaths = core.vault().rootPaths();
            for (int i = 0; i < listRootPaths.size(); i++) {
                jSONArray.put(listRootPaths.get(i));
            }
        }
        safePut(jSONObject, "ok", Boolean.TRUE);
        safePut(jSONObject, "roots", jSONArray);
        return ok(200, jSONObject.toString());
    }

    private static HttpResult fsList(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.read");
        if (strFsDenied == null) {
            try {
                String strOptString = jSONObject.optString("path", ".");
                List<Map<String, Object>> list = core.vault().list(strOptString, jSONObject.optBoolean("recursive", false));
                JSONObject jSONObject2 = new JSONObject();
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; i < list.size(); i++) {
                    JSONObject jSONObject3 = new JSONObject();
                    for (Map.Entry<String, Object> entry : list.get(i).entrySet()) {
                        safePut(jSONObject3, entry.getKey(), entry.getValue());
                    }
                    jSONArray.put(jSONObject3);
                }
                safePut(jSONObject2, "ok", Boolean.TRUE);
                safePut(jSONObject2, "path", strOptString);
                safePut(jSONObject2, "entries", jSONArray);
                return ok(200, jSONObject2.toString());
            } catch (Vault.VaultError e) {
                return fsError(str, e);
            } catch (Throwable th) {
                Log.e(TAG, "列目录失败", th);
                return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
            }
        }
        return error(403, "E_PERMISSION", strFsDenied);
    }

    private static HttpResult fsRead(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.read");
        if (strFsDenied == null) {
            try {
                String strOptString = jSONObject.optString("path", "");
                Vault.Resolved resolvedResolve = core.vault().resolve(strOptString, false);
                String str2 = core.vault().read(strOptString);
                JSONObject jSONObject2 = new JSONObject();
                safePut(jSONObject2, "ok", Boolean.TRUE);
                safePut(jSONObject2, "path", resolvedResolve.relative);
                safePut(jSONObject2, "text", str2);
                safePut(jSONObject2, "size", Integer.valueOf(str2.getBytes("UTF-8").length));
                safePut(jSONObject2, "mtime", Long.valueOf(resolvedResolve.file.lastModified()));
                return ok(200, jSONObject2.toString());
            } catch (Vault.VaultError e) {
                return fsError(str, e);
            } catch (Throwable th) {
                Log.e(TAG, "读取失败", th);
                return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
            }
        }
        return error(403, "E_PERMISSION", strFsDenied);
    }

    private static HttpResult fsStat(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.read");
        if (strFsDenied != null) {
            return error(403, "E_PERMISSION", strFsDenied);
        }
        try {
            Map<String, Object> mapStat = core.vault().stat(jSONObject.optString("path", ""));
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", Boolean.TRUE);
            for (Map.Entry<String, Object> entry : mapStat.entrySet()) {
                safePut(jSONObject2, entry.getKey(), entry.getValue());
            }
            return ok(200, jSONObject2.toString());
        } catch (Vault.VaultError e) {
            return fsError(str, e);
        } catch (Throwable th) {
            Log.e(TAG, "取信息失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
        }
    }

    private static HttpResult fsWrite(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.write");
        if (strFsDenied != null) {
            return error(403, "E_PERMISSION", strFsDenied);
        }
        try {
            String strOptString = jSONObject.optString("path", "");
            int iWrite = core.vault().write(strOptString, jSONObject.optString("text", ""));
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", Boolean.TRUE);
            safePut(jSONObject2, "path", strOptString);
            safePut(jSONObject2, "size", Integer.valueOf(iWrite));
            return ok(200, jSONObject2.toString());
        } catch (Vault.VaultError e) {
            return fsError(str, e);
        } catch (Throwable th) {
            Log.e(TAG, "写入失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
        }
    }

    private static HttpResult fsDelete(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.write");
        if (strFsDenied == null) {
            try {
                core.vault().delete(jSONObject.optString("path", ""));
                JSONObject jSONObject2 = new JSONObject();
                safePut(jSONObject2, "ok", Boolean.TRUE);
                safePut(jSONObject2, "path", jSONObject.optString("path", ""));
                return ok(200, jSONObject2.toString());
            } catch (Vault.VaultError e) {
                return fsError(str, e);
            } catch (Throwable th) {
                Log.e(TAG, "删除失败", th);
                return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
            }
        }
        return error(403, "E_PERMISSION", strFsDenied);
    }

    private static HttpResult fsMkdir(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.write");
        if (strFsDenied == null) {
            try {
                core.vault().mkdir(jSONObject.optString("path", ""));
                JSONObject jSONObject2 = new JSONObject();
                safePut(jSONObject2, "ok", Boolean.TRUE);
                safePut(jSONObject2, "path", jSONObject.optString("path", ""));
                return ok(200, jSONObject2.toString());
            } catch (Vault.VaultError e) {
                return fsError(str, e);
            } catch (Throwable th) {
                Log.e(TAG, "建目录失败", th);
                return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
            }
        }
        return error(403, "E_PERMISSION", strFsDenied);
    }

    private static HttpResult fsRename(Core core, String str, JSONObject jSONObject) {
        String strFsDenied = fsDenied(core, str, "fs.write");
        if (strFsDenied != null) {
            return error(403, "E_PERMISSION", strFsDenied);
        }
        try {
            String strOptString = jSONObject.optString("from", "");
            String strOptString2 = jSONObject.optString("to", "");
            core.vault().rename(strOptString, strOptString2);
            JSONObject jSONObject2 = new JSONObject();
            safePut(jSONObject2, "ok", Boolean.TRUE);
            safePut(jSONObject2, "from", strOptString);
            safePut(jSONObject2, "to", strOptString2);
            return ok(200, jSONObject2.toString());
        } catch (Vault.VaultError e) {
            return fsError(str, e);
        } catch (Throwable th) {
            Log.e(TAG, "改名失败", th);
            return error(Diagnostics.MAX_LIMIT, "E_INTERNAL", "文件沙箱操作失败");
        }
    }

    private static String fsDenied(Core core, String str, String str2) {
        if (isHost(str)) {
            return null;
        }
        try {
            if (!core.modules().checkPermission(str, str2)) {
                PermGateway.record(str, PermGateway.KIND_PERMISSION);
                return "模块 " + str + " 未声明权限 " + str2;
            }
            if (pluginActiveGate(core, str)) {
                return null;
            }
            return "插件 " + str + " 未激活，不能访问文件沙箱";
        } catch (Throwable th) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return "模块 " + str + " 未声明权限 " + str2;
        }
    }

    private static boolean pluginActiveGate(Core core, String str) {
        if (isHost(str)) {
            return true;
        }
        try {
            String strStateOf = core.plugins().stateOf(str);
            if (!PluginState.INSTALLED.equals(strStateOf) && !PluginState.BLOCKED.equals(strStateOf)) {
                return true;
            }
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return false;
        } catch (Throwable th) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return false;
        }
    }

    private static boolean fsPermission(Core core, String str, String str2) {
        if (isHost(str)) {
            return true;
        }
        try {
            return core.modules().checkPermission(str, str2);
        } catch (Throwable th) {
            return false;
        }
    }

    private static HttpResult fsError(String str, Vault.VaultError vaultError) {
        if ("E_FS_FORBIDDEN".equals(vaultError.code)) {
            PermGateway.record(str, PermGateway.KIND_FS);
        }
        String strVaultCode = vaultCode(vaultError.code);
        String message = vaultError.getMessage();
        if ("E_INTERNAL".equals(strVaultCode)) {
            Log.e(TAG, "文件沙箱错误：" + vaultError.code + " / " + message, null);
            message = "文件沙箱操作失败";
        }
        return error(vaultStatus(vaultError.code), strVaultCode, message);
    }

    private static int vaultStatus(String str) {
        if ("E_FS_FORBIDDEN".equals(str)) {
            return 403;
        }
        if ("E_FS_NOT_FOUND".equals(str)) {
            return 404;
        }
        if ("E_FS_EXISTS".equals(str)) {
            return 409;
        }
        if ("E_FS_LIMIT".equals(str)) {
            return 413;
        }
        return "E_INVALID".equals(str) ? VectorStore.CHUNK_TARGET : Diagnostics.MAX_LIMIT;
    }

    private static String vaultCode(String str) {
        return ("E_FS_INVALID".equals(str) || "E_FS_IO".equals(str) || str == null) ? "E_INTERNAL" : str;
    }

    private static HttpResult dbQuery(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str) && !core.plugins().canAccessData(str)) {
            return error(403, "E_PERMISSION", "插件 " + str + " 未激活，不能访问数据");
        }
        if (!isHost(str) && !core.modules().checkPermission(str, "db.read")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 db.read");
        }
        String strOptString = jSONObject.optString(PermGateway.KIND_SQL, "");
        if (strOptString.trim().length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 sql");
        }
        try {
            SqlPolicy.Plan planQuery = SqlPolicy.query(strOptString, toParams(jSONObject.optJSONArray("params")), str);
            try {
                String strCheckRowLimit = checkRowLimit(planQuery.sql);
                if (strCheckRowLimit != null) {
                    return error(VectorStore.CHUNK_TARGET, "E_LIMIT", strCheckRowLimit);
                }
                String string = core.db().query(planQuery.sql, planQuery.params).toString();
                if (string.length() > 1048576) {
                    return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "响应超过 1 MB");
                }
                return ok(200, string);
            } catch (Db.LimitException e) {
                return error(VectorStore.CHUNK_TARGET, "E_LIMIT", e.getMessage());
            } catch (IllegalArgumentException e2) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", e2.getMessage());
            }
        } catch (SqlPolicy.PolicyError e3) {
            PermGateway.record(str, PermGateway.KIND_SQL);
            throw e3;
        }
    }

    public static String checkRowLimit(String str) {
        String strMask;
        int i;
        char cCharAt;
        String strTrim = str == null ? "" : str.trim();
        if (strTrim.length() == 0 || (i = topLevelKeyword((strMask = SqlPolicy.mask(strTrim)), "LIMIT")) < 0) {
            return null;
        }
        int i2 = i + 5;
        while (i2 < strMask.length() && Character.isWhitespace(strMask.charAt(i2))) {
            i2++;
        }
        if (i2 >= strMask.length() || (cCharAt = strMask.charAt(i2)) == '?') {
            return null;
        }
        if (cCharAt == '-') {
            return "LIMIT 超过上限 1000 行，请分页查询";
        }
        if (!Character.isDigit(cCharAt)) {
            return null;
        }
        int i3 = i2;
        while (i3 < strMask.length() && Character.isDigit(strMask.charAt(i3))) {
            i3++;
        }
        try {
            if (Long.parseLong(strMask.substring(i2, i3)) > 1000) {
                return "LIMIT 超过上限 1000 行，请分页查询";
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    private static int topLevelKeyword(String str, String str2) {
        int length = str.length();
        int length2 = str2.length();
        int i = 0;
        int i2 = 0;
        while (i < length) {
            char cCharAt = str.charAt(i);
            if (cCharAt == '(') {
                i2++;
                i++;
            } else if (cCharAt == ')') {
                i2--;
                i++;
            } else if (i2 == 0 && (Character.isLetter(cCharAt) || cCharAt == '_')) {
                int i3 = i;
                while (i3 < length) {
                    char cCharAt2 = str.charAt(i3);
                    if (!Character.isLetterOrDigit(cCharAt2) && cCharAt2 != '_') {
                        break;
                    }
                    i3++;
                }
                if (i3 - i != length2 || !str.regionMatches(true, i, str2, 0, length2)) {
                    i = i3;
                } else {
                    return i;
                }
            } else {
                i++;
            }
        }
        return -1;
    }

    private static HttpResult dbExec(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str) && !core.plugins().canAccessData(str)) {
            return error(403, "E_PERMISSION", "插件 " + str + " 未激活，不能访问数据");
        }
        if (!isHost(str) && !core.modules().checkPermission(str, "db.write")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 db.write");
        }
        String strOptString = jSONObject.optString(PermGateway.KIND_SQL, "");
        if (strOptString.trim().length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 sql");
        }
        try {
            SqlPolicy.Plan planExec = SqlPolicy.exec(strOptString, toParams(jSONObject.optJSONArray("params")), str);
            int iExec = core.db().exec(planExec.sql, planExec.params);
            JSONObject jSONObject2 = new JSONObject();
            try {
                safePut(jSONObject2, "ok", true);
                jSONObject2.put("affected", iExec);
            } catch (Throwable th) {
            }
            return ok(200, jSONObject2.toString());
        } catch (SqlPolicy.PolicyError e) {
            PermGateway.record(str, PermGateway.KIND_SQL);
            throw e;
        }
    }

    private static HttpResult vecSearch(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str) && !core.plugins().canAccessData(str)) {
            return error(403, "E_PERMISSION", "插件 " + str + " 未激活，不能访问数据");
        }
        if (!isHost(str) && !core.modules().checkPermission(str, "vec.search")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 vec.search");
        }
        String strOptString = jSONObject.optString("text", "");
        if (strOptString.trim().length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 text");
        }
        if (strOptString.length() > 4096) {
            return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "text 超过 4096 字符");
        }
        int iOptInt = jSONObject.optInt("limit", 10);
        int i = iOptInt > 0 ? iOptInt : 10;
        if (i > 50) {
            i = 50;
        }
        String strOptString2 = jSONObject.optString("collection", "");
        if (!collectionVisible(str, strOptString2)) {
            PermGateway.record(str, "collection");
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "集合不属于本模块");
        }
        List<VectorStore.Hit> listSearch = core.vectors().search(str, strOptString, i, strOptString2);
        JSONArray jSONArray = new JSONArray();
        for (int i2 = 0; i2 < listSearch.size(); i2++) {
            jSONArray.put(listSearch.get(i2).toJson());
        }
        JSONObject jSONObject2 = new JSONObject();
        try {
            jSONObject2.put("hits", jSONArray);
        } catch (Throwable th) {
        }
        return ok(200, jSONObject2.toString());
    }

    private static HttpResult vecUpsert(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str) && !core.plugins().canAccessData(str)) {
            return error(403, "E_PERMISSION", "插件 " + str + " 未激活，不能访问数据");
        }
        if (!isHost(str) && !core.modules().checkPermission(str, "vec.write")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 vec.write");
        }
        String strOptString = jSONObject.optString("id", "");
        if (strOptString.trim().length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        if (strOptString.length() > 128) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "id 超过 128 字符");
        }
        String strOptString2 = jSONObject.optString("text", "");
        if (strOptString2.length() > 200000) {
            return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "text 超过 200000 字符");
        }
        JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("meta");
        if (jSONObjectOptJSONObject != null && jSONObjectOptJSONObject.toString().length() > 16384) {
            return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "meta 超过 16 KB");
        }
        String strOptString3 = jSONObject.optString("collection", "");
        if (strOptString3.trim().length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 collection");
        }
        if (!collectionVisible(str, strOptString3)) {
            PermGateway.record(str, "collection");
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "集合不属于本模块");
        }
        core.vectors().upsert(str, strOptString, strOptString2, jSONObjectOptJSONObject, strOptString3);
        JSONObject jSONObject2 = new JSONObject();
        try {
            safePut(jSONObject2, "ok", true);
        } catch (Throwable th) {
        }
        return ok(200, jSONObject2.toString());
    }

    private static HttpResult vecDelete(Core core, String str, JSONObject jSONObject) {
        if (!isHost(str) && !core.modules().checkPermission(str, "vec.write")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 vec.write");
        }
        if (!pluginActiveGate(core, str)) {
            return error(403, "E_PERMISSION", "插件 " + str + " 未激活，不能访问数据");
        }
        String strTrim = jSONObject.optString("id", "").trim();
        if (strTrim.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 id");
        }
        if (strTrim.length() > 128) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "id 超过 128 字符");
        }
        core.vectors().delete(str, strTrim);
        JSONObject jSONObject2 = new JSONObject();
        safePut(jSONObject2, "ok", Boolean.TRUE);
        safePut(jSONObject2, "id", strTrim);
        return ok(200, jSONObject2.toString());
    }

    private static HttpResult llmChat(Core core, String str, JSONObject jSONObject) throws Throwable {
        if (!isHost(str) && !core.modules().checkPermission(str, "llm.chat")) {
            PermGateway.record(str, PermGateway.KIND_PERMISSION);
            return error(403, "E_PERMISSION", "模块 " + str + " 未声明权限 llm.chat");
        }
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("messages");
        if (jSONArrayOptJSONArray == null || jSONArrayOptJSONArray.length() == 0) {
            return error(VectorStore.CHUNK_TARGET, "E_INVALID", "缺少 messages");
        }
        if (jSONArrayOptJSONArray.length() > 64) {
            return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "messages 超过 64 条");
        }
        for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject == null) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "messages[" + i + "] 不是对象");
            }
            String strOptString = jSONObjectOptJSONObject.optString("role", "");
            if (!"system".equals(strOptString) && !CloudPayload.ROLE_USER.equals(strOptString) && !CloudPayload.ROLE_ASSISTANT.equals(strOptString)) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "messages[" + i + "].role 非法");
            }
            String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
            if (strOptString2.length() == 0) {
                return error(VectorStore.CHUNK_TARGET, "E_INVALID", "messages[" + i + "].content 为空");
            }
            if (strOptString2.length() > 32000) {
                return error(VectorStore.CHUNK_TARGET, "E_LIMIT", "messages[" + i + "].content 过长");
            }
        }
        JSONObject jSONObjectChat = core.llm().chat(jSONArrayOptJSONArray, jSONObject.optJSONObject("options"));
        if (!jSONObjectChat.optBoolean("ok", false)) {
            String str2 = "E_INTERNAL";
            String strOptString3 = jSONObjectChat.optString("errorCode", "E_INTERNAL");
            String str3 = "生成失败";
            String strOptString4 = jSONObjectChat.optString("errorMessage", "生成失败");
            if (!"E_INVALID".equals(strOptString3) && !"E_UNAVAILABLE".equals(strOptString3) && !PluginHost.CODE_TIMEOUT.equals(strOptString3)) {
                Log.e(TAG, "llm/chat 失败：" + strOptString3 + " / " + strOptString4, null);
            } else {
                str3 = strOptString4;
                str2 = strOptString3;
            }
            return error(statusOfCode(str2), str2, str3);
        }
        JSONObject jSONObject2 = new JSONObject();
        try {
            jSONObject2.put("text", jSONObjectChat.optString("text", ""));
        } catch (Throwable th) {
        }
        return ok(200, jSONObject2.toString());
    }

    public static boolean collectionVisible(String str, String str2) {
        if (str2 == null || str2.length() == 0) {
            return true;
        }
        if (!COLLECTION_PATTERN.matcher(str2).matches()) {
            return false;
        }
        if (str2.startsWith("shared:")) {
            return true;
        }
        return str2.startsWith(str + ":");
    }

    public static int statusOfCode(String str) {
        if (str == null) {
            return Diagnostics.MAX_LIMIT;
        }
        if ("E_PERMISSION".equals(str)) {
            return 403;
        }
        if ("E_INVALID".equals(str)) {
            return VectorStore.CHUNK_TARGET;
        }
        if ("E_NOT_FOUND".equals(str)) {
            return 404;
        }
        if ("E_BLOCKED".equals(str) || "E_DEPENDENCY_CYCLE".equals(str) || "E_SERVICE_VERSION".equals(str)) {
            return 409;
        }
        if ("E_SERVICE_NOT_FOUND".equals(str) || "E_METHOD_NOT_FOUND".equals(str) || "E_TOOL_NOT_FOUND".equals(str)) {
            return 404;
        }
        if ("E_SERVICE_UNDECLARED".equals(str) || "E_EVENT_NOT_DECLARED".equals(str) || "E_TOOL_UNDECLARED".equals(str) || "E_MANIFEST_NAMESPACE".equals(str) || "E_MANIFEST_EFFECT".equals(str)) {
            return VectorStore.CHUNK_TARGET;
        }
        if ("E_SERVICE_FAILED".equals(str) || "E_TOOL_FAILED".equals(str)) {
            return Diagnostics.MAX_LIMIT;
        }
        if ("E_CONFLICT".equals(str)) {
            return 409;
        }
        if ("E_LIMIT".equals(str)) {
            return VectorStore.CHUNK_TARGET;
        }
        if ("E_UNAVAILABLE".equals(str)) {
            return 503;
        }
        if (PluginHost.CODE_TIMEOUT.equals(str)) {
            return 504;
        }
        return Diagnostics.MAX_LIMIT;
    }

    public static String reasonPhrase(int i) {
        switch (i) {
            case 200:
                return "OK";
            case VectorStore.CHUNK_TARGET /* 400 */:
                return "Bad Request";
            case 403:
                return "Forbidden";
            case 404:
                return "Not Found";
            case 409:
                return "Conflict";
            case Diagnostics.MAX_LIMIT /* 500 */:
                return "Internal Server Error";
            case 503:
                return "Service Unavailable";
            case 504:
                return "Gateway Timeout";
            default:
                return "OK";
        }
    }

    private static HttpResult ok(int i, String str) {
        return new HttpResult(i, str);
    }

    public static HttpResult error(int i, String str, String str2) {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ok", false);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("code", str);
            if (str2 == null) {
                str2 = "";
            }
            jSONObject2.put("message", str2);
            jSONObject.put("error", jSONObject2);
        } catch (Throwable th) {
        }
        return new HttpResult(i, jSONObject.toString());
    }

    private static Object[] toParams(JSONArray jSONArray) {
        if (jSONArray == null || jSONArray.length() == 0) {
            return null;
        }
        Object[] objArr = new Object[jSONArray.length()];
        for (int i = 0; i < jSONArray.length(); i++) {
            Object objOpt = jSONArray.opt(i);
            if (objOpt == null || objOpt == JSONObject.NULL) {
                objArr[i] = null;
            } else if ((objOpt instanceof Boolean) || (objOpt instanceof Number)) {
                objArr[i] = objOpt;
            } else {
                objArr[i] = String.valueOf(objOpt);
            }
        }
        return objArr;
    }

    private static boolean isHost(String str) {
        return str != null && "shell".equals(str.trim());
    }

    private static void safePut(JSONObject jSONObject, String str, Object obj) {
        try {
            jSONObject.put(str, obj);
        } catch (Throwable th) {
        }
    }

    private static String safeMsg(Throwable th) {
        if (th == null) {
            return "未知错误";
        }
        String message = th.getMessage();
        if (message == null || message.length() == 0) {
            return String.valueOf(th);
        }
        return message.replace("\n", " ");
    }
}
