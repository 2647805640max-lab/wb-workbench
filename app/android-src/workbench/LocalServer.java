package com.local.workbench;

import android.content.Context;
import android.content.Intent;
import android.content.res.AssetManager;
import android.media.MediaScannerConnection;
import android.os.Build;
import android.os.Environment;
import android.util.Base64;
import android.util.Log;
import com.local.workbench.core.Core;
import com.local.workbench.core.CoreApi;
import com.local.workbench.core.DeviceStatus;
import com.local.workbench.core.Diagnostics;
import com.local.workbench.core.ModuleRegistry;
import com.local.workbench.core.ResourceLedger;
import com.local.workbench.core.VectorStore;
import com.local.workbench.imagegen.ImageGenClient;
import com.local.workbench.imagegen.ImageGenConfig;
import com.local.workbench.imagegen.ImageGenDiscover;
import com.local.workbench.imagegen.ImageStore;
import com.local.workbench.imagegen.SdEngine;
import com.local.workbench.kb.KbExtractor;
import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.kernel.PluginHost;
import com.local.workbench.pipeline.AnswerCache;
import com.local.workbench.pipeline.AnswerConsistency;
import com.local.workbench.pipeline.AnswerPolicy;
import com.local.workbench.pipeline.CacheStats;
import com.local.workbench.pipeline.CloudPayload;
import com.local.workbench.pipeline.Evidence;
import com.local.workbench.pipeline.EvidenceExtractor;
import com.local.workbench.pipeline.EvidencePack;
import com.local.workbench.pipeline.GroundingAudit;
import com.local.workbench.pipeline.IntentRouter;
import com.local.workbench.pipeline.JevClassifier;
import com.local.workbench.pipeline.PromptBuilder;
import com.local.workbench.pipeline.RequestLog;
import com.local.workbench.pipeline.RetrievalService;
import com.local.workbench.pipeline.SystemState;
import com.local.workbench.pipeline.TokenBudget;
import com.local.workbench.stream.MagnetEngine;
import com.local.workbench.stream.MagnetHistory;
import com.local.workbench.stream.StreamRange;
import java.io.BufferedInputStream;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Socket;
import java.net.URL;
import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class LocalServer {
    private static final AnswerCache ANSWER_CACHE;
    private static final KbExtractor KB_EXTRACTOR;
    private static final long KB_EXTRACTOR_IDLE_MS = 300000;
    private static final String MAGNET_ERR_FMT = "{\"ok\":false,\"error\":{\"code\":\"%s\",\"message\":\"%s\"}}";
    private static final int MAX_BODY_BYTES = 1048576;
    private static final int MAX_HEADER_LINE = 8192;
    private static final int MAX_IMAGE_BODY_BYTES = 25165824;
    private static final int MAX_PC_CHAT_BODY_BYTES = 25165824;
    private static final int MAX_UPLOAD_BODY_BYTES = 8388608;
    private static final String PC_SYSTEM_PROMPT = "你是私人工作台里的私人助理，模型运行在用户自己的电脑上。回答简洁准确，用中文；不确定就直说，不要编造，也不要假装能联网。\n注意：对话历史里如果出现「我是 Qwen3.5-0.8B / 本地小模型」这类自我介绍，那是手机上旧版小模型说的，不是你；不要沿用或复述那个身份，被问到就按你当前的真实身份回答。";
    public static final int PORT = 8790;
    private static final int SOCKET_TIMEOUT_MS = 5000;
    private static final String SYSTEM_PROMPT = "该助手为DeepSeek，由深度求索公司创造。回答简洁准确，中文作答。";
    private static final String TAG = "WB-LocalServer";
    private static boolean degradedJev;
    private static JevClassifier jevCache;
    private static boolean jevTried;
    private static long kbExtractorLastUse;
    private final Context appContext;
    private final AssetManager assets;
    private volatile String coreToken;
    private volatile String legacyToken;
    private volatile NewsSnapshot newsSnapshot;
    private static final ExecutorService WORKERS = Executors.newFixedThreadPool(16, new ThreadFactory() { // from class: com.local.workbench.LocalServer.1
        @Override // java.util.concurrent.ThreadFactory
        public Thread newThread(Runnable runnable) {
            Thread thread = new Thread(runnable, "local-http");
            thread.setDaemon(true);
            return thread;
        }
    });
    private static final Map<String, String> MIME = new HashMap();
    private final CountDownLatch bound = new CountDownLatch(1);
    private volatile String idxStatus = "";
    private volatile String newsStatus = "";
    private final RetrievalService retrieval = new RetrievalService(new GroundingEvidenceProvider());

    static {
        MIME.put(".html", "text/html; charset=utf-8");
        MIME.put(".css", "text/css; charset=utf-8");
        MIME.put(".js", "text/javascript; charset=utf-8");
        MIME.put(".svg", "image/svg+xml");
        MIME.put(".png", "image/png");
        MIME.put(".json", "application/json; charset=utf-8");
        KB_EXTRACTOR = new KbExtractor();
        kbExtractorLastUse = 0L;
        degradedJev = false;
        ANSWER_CACHE = new AnswerCache();
    }

    public LocalServer(Context context) {
        this.coreToken = "";
        this.legacyToken = "";
        this.appContext = context.getApplicationContext();
        this.assets = context.getAssets();
        PcPrefs.init(this.appContext);
        scanExistingImages();
        restorePcbridgeIfBroken();
        try {
            KeyStore.init(this.appContext);
            EmbeddingIndex.init(this.appContext);
            try {
                new Thread(new Runnable() { // from class: com.local.workbench.LocalServer.2
                    @Override // java.lang.Runnable
                    public void run() {
                        int iBackfillPublishedAt;
                        try {
                            Core core = Core.get();
                            if (core == null || core.db() == null || (iBackfillPublishedAt = VectorStore.backfillPublishedAt(core.db(), 5000)) <= 0) {
                                return;
                            }
                            Log.i(LocalServer.TAG, "已回填 " + iBackfillPublishedAt + " 条 chunk 的发布时间");
                        } catch (Throwable th) {
                        }
                    }
                }, "wb-backfill-published-at").start();
            } catch (Throwable th) {
            }
            try {
                Grounding.init(this.appContext);
                Grounding.setNoteSearcher(new Grounding.NoteSearcher() { // from class: com.local.workbench.LocalServer.3
                    @Override // com.local.workbench.Grounding.NoteSearcher
                    public List<JSONObject> search(String str, int i) {
                        return EmbeddingIndex.search(str, i);
                    }
                });
            } catch (Throwable th2) {
            }
            NewsFetcher.init(this.appContext);
            try {
                this.newsSnapshot = new NewsSnapshot(this.appContext);
            } catch (Throwable th3) {
            }
            Core.init(this.appContext);
            RequestLog.init(this.appContext);
            try {
                ModuleRegistry.setKnownIcons(new HashSet(Arrays.asList("book", "list", "note", "chart", "folder", "tag", "star", "gear", "calendar", "clock", "mail", "image", "code", "database", "home", CloudPayload.ROLE_USER, "bell", "check", "link", "box", "spark")));
                if (Core.get() != null) {
                    Core.get().modules().reload();
                }
            } catch (Throwable th4) {
            }
            try {
                this.coreToken = CoreApi.issueToken();
            } catch (Throwable th5) {
            }
            if (this.coreToken == null || this.coreToken.length() == 0) {
                this.coreToken = UUID.randomUUID().toString();
            }
            this.legacyToken = UUID.randomUUID().toString();
            if (ModelManager.embedReady()) {
                EmbeddingIndex.setEmbeddingModelPath(ModelManager.embedFile().getAbsolutePath());
            }
            startStatusPump();
            try {
                CacheStats.registerAnswerCache(ANSWER_CACHE);
                CacheStats.registerRetrievalCache(this.retrieval.cache());
            } catch (Throwable th6) {
            }
        } catch (Throwable th7) {
        }
    }

    public void start() {
        new Thread(new Runnable() { // from class: com.local.workbench.LocalServer.4
            /* JADX WARN: Bottom block not found for handler: all -> 0x0030 */
            @Override // java.lang.Runnable
            /*
                Code decompiled incorrectly, please refer to instructions dump.
                To view partially-correct add '--show-bad-code' argument
            */
            public void run() {
                /*
                    r4 = this;
                    java.net.ServerSocket r0 = new java.net.ServerSocket     // Catch: java.lang.Throwable -> L30
                    java.lang.String r1 = "127.0.0.1"
                    java.net.InetAddress r1 = java.net.InetAddress.getByName(r1)     // Catch: java.lang.Throwable -> L30
                    r2 = 8790(0x2256, float:1.2317E-41)
                    r3 = 20
                    r0.<init>(r2, r3, r1)     // Catch: java.lang.Throwable -> L30
                    com.local.workbench.LocalServer r1 = com.local.workbench.LocalServer.this     // Catch: java.lang.Throwable -> L30
                    java.util.concurrent.CountDownLatch r1 = com.local.workbench.LocalServer.access$000(r1)     // Catch: java.lang.Throwable -> L30
                    r1.countDown()     // Catch: java.lang.Throwable -> L30
                L18:
                    java.net.Socket r1 = r0.accept()     // Catch: java.lang.Throwable -> L30
                    r2 = 5000(0x1388, float:7.006E-42)
                    r1.setSoTimeout(r2)     // Catch: java.lang.Throwable -> L22
                    goto L23
                L22:
                    r2 = move-exception
                L23:
                    java.util.concurrent.ExecutorService r2 = com.local.workbench.LocalServer.access$200()     // Catch: java.lang.Throwable -> L30
                    com.local.workbench.LocalServer$4$1 r3 = new com.local.workbench.LocalServer$4$1     // Catch: java.lang.Throwable -> L30
                    r3.<init>()     // Catch: java.lang.Throwable -> L30
                    r2.execute(r3)     // Catch: java.lang.Throwable -> L30
                    goto L18
                L30:
                    r0 = move-exception
                    com.local.workbench.LocalServer r0 = com.local.workbench.LocalServer.this
                    java.util.concurrent.CountDownLatch r0 = com.local.workbench.LocalServer.access$000(r0)
                    r0.countDown()
                    return
                */
                throw new UnsupportedOperationException("Method not decompiled: com.local.workbench.LocalServer.AnonymousClass4.run():void");
            }
        }, "server").start();
    }

    public boolean waitBound(long j) {
        try {
            return this.bound.await(j, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            return false;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    /* JADX WARN: Code duplicated, block: B:265:0x05ad A[Catch: all -> 0x05ab, TRY_LEAVE, TryCatch #7 {all -> 0x05ab, blocks: (B:260:0x059d, B:262:0x05a3, B:265:0x05ad), top: B:632:0x059d, outer: #3 }] */
    public void handle(Socket socket) {
        String strSubstring;
        String strSubstring2;
        int i;
        int i2;
        int iMin;
        int i3;
        String strDecode;
        boolean zOptBoolean;
        try {
            BufferedInputStream bufferedInputStream = new BufferedInputStream(socket.getInputStream());
            int i4 = 8192;
            String line = readLine(bufferedInputStream, 8192);
            if (line == null) {
                socket.close();
                return;
            }
            String[] strArrSplit = line.split(" ");
            String str = strArrSplit[0];
            String str2 = strArrSplit.length > 1 ? strArrSplit[1] : "/";
            int i5 = 0;
            String str3 = null;
            String str4 = null;
            String str5 = null;
            String str6 = null;
            String str7 = null;
            String str8 = null;
            while (true) {
                String line2 = readLine(bufferedInputStream, i4);
                if (line2 == null || line2.isEmpty()) {
                    break;
                }
                int iIndexOf = line2.indexOf(58);
                if (iIndexOf > 0) {
                    String strTrim = line2.substring(0, iIndexOf).trim();
                    String strTrim2 = line2.substring(iIndexOf + 1).trim();
                    if (strTrim.equalsIgnoreCase("content-length")) {
                        try {
                            i5 = Integer.parseInt(strTrim2);
                        } catch (Throwable th) {
                            i5 = -1;
                        }
                    } else if (strTrim.equalsIgnoreCase("content-type")) {
                        str8 = strTrim2;
                    } else if (strTrim.equalsIgnoreCase("x-wb-module")) {
                        str4 = strTrim2;
                    } else if (strTrim.equalsIgnoreCase("x-wb-token")) {
                        str5 = strTrim2;
                    } else if (strTrim.equalsIgnoreCase("cookie")) {
                        str3 = strTrim2;
                    } else if (strTrim.equalsIgnoreCase("range")) {
                        str6 = strTrim2;
                    } else if (strTrim.equalsIgnoreCase("user-agent")) {
                        str7 = strTrim2;
                    }
                }
                i4 = 8192;
            }
            boolean zStartsWith = str2.startsWith("/api/pc/save-image");
            int i6 = ImageGenClient.MAX_IMAGE_BYTES;
            if (!zStartsWith && !str2.startsWith("/api/pc/chat")) {
                i6 = str2.startsWith("/api/pc/upload/") ? MAX_UPLOAD_BODY_BYTES : 1048576;
            }
            if (i5 >= 0 && i5 <= i6) {
                byte[] bArr = new byte[i5];
                int i7 = 0;
                while (i7 < i5) {
                    int i8 = bufferedInputStream.read(bArr, i7, i5 - i7);
                    if (i8 < 0) {
                        break;
                    } else {
                        i7 += i8;
                    }
                }
                int iIndexOf2 = str2.indexOf(63);
                if (iIndexOf2 >= 0) {
                    strSubstring2 = str2.substring(iIndexOf2 + 1);
                    strSubstring = str2.substring(0, iIndexOf2);
                } else {
                    strSubstring = str2;
                    strSubstring2 = null;
                }
                String str9 = str3;
                boolean z = true;
                CoreApi.HttpResult httpResultHandleRequest = CoreApi.handleRequest(str, strSubstring2 == null ? strSubstring : strSubstring + "?" + strSubstring2, new String(bArr, "UTF-8"), str4, str5, str8);
                if (httpResultHandleRequest != null) {
                    apiJson(socket, httpResultHandleRequest.status, CoreApi.reasonPhrase(httpResultHandleRequest.status), httpResultHandleRequest.body);
                    return;
                }
                if (!strSubstring.startsWith("/api/magnet/")) {
                    if (strSubstring.startsWith("/api/") && !legacyAuthorized(str9)) {
                        apiJson(socket, 403, "{\"ok\":false,\"error\":{\"code\":\"E_PERMISSION\",\"message\":\"缺少会话凭据\"}}");
                        return;
                    }
                    String strSubstring3 = "";
                    if (strSubstring.equals("/api/notify") && str.equals("POST")) {
                        String strSubstring4 = "PC 任务完成";
                        try {
                            JSONObject jSONObject = new JSONObject(new String(bArr, "UTF-8"));
                            strSubstring4 = jSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "PC 任务完成");
                            strSubstring3 = jSONObject.optString("body", "");
                            zOptBoolean = jSONObject.optBoolean("high", true);
                        } catch (Throwable th2) {
                            zOptBoolean = true;
                        }
                        if (strSubstring4.length() > 80) {
                            strSubstring4 = strSubstring4.substring(0, 80);
                        }
                        if (strSubstring3.length() > 300) {
                            strSubstring3 = strSubstring3.substring(0, 300);
                        }
                        int iPost = Notifier.post(this.appContext, strSubstring4, strSubstring3, zOptBoolean);
                        StringBuilder sbAppend = new StringBuilder().append("{\"ok\":");
                        if (iPost < 0) {
                            z = false;
                        }
                        apiJson(socket, 200, sbAppend.append(z).append(",\"id\":").append(iPost).append(",\"granted\":").append(Notifier.granted(this.appContext)).append("}").toString());
                        return;
                    }
                    if (strSubstring.equals("/api/notify/status")) {
                        apiJson(socket, 200, "{\"ok\":true,\"granted\":" + Notifier.granted(this.appContext) + "}");
                        return;
                    }
                    if (strSubstring.equals("/api/mobi/status")) {
                        String[] strArrSplit2 = LocalMobi.status().split("\\|", 3);
                        apiJson(socket, 200, "{\"ok\":true,\"state\":\"" + jsonEscape(strArrSplit2.length > 0 ? strArrSplit2[0] : "idle") + "\",\"detail\":\"" + jsonEscape(strArrSplit2.length > 1 ? strArrSplit2[1] : "") + "\",\"port\":" + (strArrSplit2.length > 2 ? strArrSplit2[2] : "0") + "}");
                        return;
                    }
                    if (strSubstring.equals("/api/mobi/start") && str.equals("POST")) {
                        LocalMobi.startAsync(this.appContext);
                        apiJson(socket, 200, "{\"ok\":true}");
                        return;
                    }
                    if (strSubstring.equals("/api/key") && str.equals("POST")) {
                        KeyStore.setKey(new JSONObject(new String(bArr, "UTF-8")).optString("key", ""));
                        apiJson(socket, 200, "{\"ok\":true}");
                        return;
                    }
                    if (strSubstring.equals("/api/engine") && str.equals("POST")) {
                        String strNormalize = PcPrefs.normalize(new JSONObject(new String(bArr, "UTF-8")).optString("engine", PcPrefs.AUTO));
                        PcPrefs.setEngine(strNormalize);
                        apiJson(socket, 200, "{\"ok\":true,\"engine\":\"" + strNormalize + "\"}");
                        return;
                    }
                    if (strSubstring.equals("/api/state")) {
                        Startup.stage(str + " " + strSubstring);
                        apiState(socket);
                        return;
                    }
                    if (strSubstring.equals("/api/embed/download") && str.equals("POST")) {
                        ModelManager.ensureEmbedFromAssets();
                        apiJson(socket, 200, "{\"started\":true}");
                        return;
                    }
                    if (strSubstring.equals("/api/index") && str.equals("POST")) {
                        final File file = new File(this.appContext.getExternalFilesDir(null), "notes");
                        new Thread(new Runnable() { // from class: com.local.workbench.LocalServer.5
                            @Override // java.lang.Runnable
                            public void run() {
                                if (!ModelManager.embedReady()) {
                                    ModelManager.ensureEmbedFromAssets();
                                    for (int i9 = 0; i9 < 600 && !ModelManager.embedReady(); i9++) {
                                        try {
                                            Thread.sleep(500L);
                                        } catch (InterruptedException e) {
                                        }
                                    }
                                }
                                if (ModelManager.embedReady()) {
                                    EmbeddingIndex.setEmbeddingModelPath(ModelManager.embedFile().getAbsolutePath());
                                }
                                EmbeddingIndex.buildIndex(file);
                            }
                        }, "index").start();
                        apiJson(socket, 200, "{\"started\":true}");
                        return;
                    }
                    long j = 0;
                    if (strSubstring.equals("/api/diag")) {
                        JSONObject jSONObject2 = new JSONObject();
                        try {
                            jSONObject2.put("sdk", Build.VERSION.SDK_INT);
                            jSONObject2.put("abi", Build.SUPPORTED_ABIS[0]);
                            jSONObject2.put("native", NativeLlama.available());
                            jSONObject2.put("nativeError", NativeLlama.loadError() == null ? JSONObject.NULL : NativeLlama.loadError());
                            jSONObject2.put("modelFile", ModelManager.modelFile().getAbsolutePath());
                            jSONObject2.put("modelSize", ModelManager.modelFile().exists() ? ModelManager.modelFile().length() : 0L);
                            jSONObject2.put("embedFile", ModelManager.embedFile().getAbsolutePath());
                            jSONObject2.put("embedSize", ModelManager.embedFile().exists() ? ModelManager.embedFile().length() : 0L);
                            jSONObject2.put("modelError", ModelManager.error() == null ? JSONObject.NULL : ModelManager.error());
                            jSONObject2.put("embedError", ModelManager.embedError() == null ? JSONObject.NULL : ModelManager.embedError());
                            jSONObject2.put("indexStatus", EmbeddingIndex.status());
                            jSONObject2.put("newsStatus", this.newsStatus);
                            jSONObject2.put("startup", Startup.dump());
                        } catch (Throwable th3) {
                            try {
                                jSONObject2.put("error", String.valueOf(th3));
                            } catch (Throwable th4) {
                            }
                        }
                        apiJson(socket, 200, jSONObject2.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/tree")) {
                        JSONObject jSONObject3 = new JSONObject();
                        try {
                            jSONObject3.put("notes", listNotes());
                        } catch (Throwable th5) {
                            jSONObject3.put("notes", new JSONArray());
                        }
                        apiJson(socket, 200, jSONObject3.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/note")) {
                        if (strSubstring2 == null) {
                            strDecode = null;
                        } else {
                            String[] strArrSplit3 = strSubstring2.split("&");
                            strDecode = null;
                            for (String str10 : strArrSplit3) {
                                if (str10.startsWith("path=")) {
                                    strDecode = URLDecoder.decode(str10.substring(5), "UTF-8");
                                }
                            }
                        }
                        JSONObject jSONObject4 = new JSONObject();
                        try {
                            File fileResolveNote = resolveNote(strDecode);
                            if (fileResolveNote == null || !fileResolveNote.isFile()) {
                                jSONObject4.put("error", "note not found");
                            } else {
                                jSONObject4.put("path", fileResolveNote.getAbsolutePath());
                                jSONObject4.put("body", readText(fileResolveNote));
                            }
                        } catch (Throwable th6) {
                            jSONObject4.put("error", String.valueOf(th6));
                        }
                        apiJson(socket, 200, jSONObject4.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/search") && str.equals("POST")) {
                        JSONObject jSONObject5 = new JSONObject(new String(bArr, "UTF-8"));
                        String strOptString = jSONObject5.optString("q", "");
                        int iMin2 = Math.min(Math.max(jSONObject5.optInt("top", 6), 1), 20);
                        JSONArray jSONArray = new JSONArray();
                        try {
                            List<JSONObject> listSearch = EmbeddingIndex.search(strOptString, iMin2);
                            if (listSearch != null) {
                                Iterator<JSONObject> it = listSearch.iterator();
                                while (it.hasNext()) {
                                    jSONArray.put(it.next());
                                }
                            }
                        } catch (Throwable th7) {
                        }
                        JSONObject jSONObject6 = new JSONObject();
                        jSONObject6.put("results", jSONArray);
                        apiJson(socket, 200, jSONObject6.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/news")) {
                        JSONObject jSONObject7 = new JSONObject();
                        String strQueryParam = queryParam(strSubstring2, "domain");
                        try {
                            String strQueryParam2 = queryParam(strSubstring2, "limit");
                            iMin = (strQueryParam2 == null || strQueryParam2.isEmpty() || (i3 = Integer.parseInt(strQueryParam2)) <= 0) ? 60 : Math.min(i3, 200);
                        } catch (Throwable th8) {
                            iMin = 60;
                        }
                        if (strQueryParam != null) {
                            try {
                                if (!strQueryParam.isEmpty()) {
                                    jSONObject7.put("items", NewsFetcher.fetchByDomain(strQueryParam, iMin));
                                } else {
                                    jSONObject7.put("items", NewsFetcher.fetch(iMin));
                                }
                            } catch (Throwable th9) {
                                jSONObject7.put("items", new JSONArray());
                            }
                        } else {
                            jSONObject7.put("items", NewsFetcher.fetch(iMin));
                        }
                        jSONObject7.put("status", NewsFetcher.status());
                        try {
                            jSONObject7.put("domains", NewsFetcher.domainCounts());
                        } catch (Throwable th10) {
                            jSONObject7.put("domains", new JSONArray());
                        }
                        apiJson(socket, 200, jSONObject7.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/news/snapshots")) {
                        JSONObject jSONObject8 = new JSONObject();
                        jSONObject8.put("aliases", NewsSnapshot.builtinAliases());
                        try {
                            jSONObject8.put("configFile", "news-snapshot.json");
                        } catch (Throwable th11) {
                        }
                        apiJson(socket, 200, jSONObject8.toString());
                        return;
                    }
                    if (strSubstring.equals("/api/news/snapshot")) {
                        NewsSnapshot newsSnapshot = this.newsSnapshot;
                        if (newsSnapshot == null) {
                            apiJson(socket, 200, "{\"ok\":false,\"code\":\"E_SNAPSHOT_UNAVAILABLE\",\"error\":\"快照代理未初始化\"}");
                            return;
                        }
                        String strQueryParam3 = queryParam(strSubstring2, "alias");
                        String strQueryParam4 = queryParam(strSubstring2, MagnetPlayerActivity.EXTRA_URL);
                        try {
                            j = Long.parseLong(String.valueOf(queryParam(strSubstring2, "since")));
                        } catch (Throwable th12) {
                        }
                        long j2 = j;
                        try {
                            i2 = Integer.parseInt(String.valueOf(queryParam(strSubstring2, "limit")));
                        } catch (Throwable th13) {
                            i2 = 0;
                        }
                        apiJson(socket, 200, newsSnapshot.fetch(strQueryParam3, strQueryParam4, j2, i2).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/download")) {
                        ModelManager.ensureFromAssets();
                        apiJson(socket, 200, "{\"started\":true}");
                        return;
                    }
                    if (strSubstring.equals("/api/pc/session") && str.equals("POST")) {
                        apiPcSessionCreate(socket);
                        return;
                    }
                    if (strSubstring.equals("/api/pc/session/last") && str.equals("GET")) {
                        apiPcSessionLast(socket);
                        return;
                    }
                    if (strSubstring.equals("/api/pc/status") && str.equals("GET")) {
                        Startup.stage(str + " " + strSubstring);
                        try {
                            if ("1".equals(String.valueOf(queryParam(strSubstring2, "refresh")))) {
                                PcChat.invalidateStatus();
                            }
                        } catch (Throwable th14) {
                        }
                        apiJson(socket, 200, PcChat.status().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/handshake") && str.equals("GET")) {
                        Startup.stage(str + " " + strSubstring);
                        apiJson(socket, 200, PcShell.handshake("1".equals(queryParam(strSubstring2, "refresh"))).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/config") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.configGet().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/config") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.configPost(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/chat") && str.equals("POST")) {
                        apiPcChat(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/pc/cancel") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.cancel(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/mode") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.modeGet().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/mode") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.modePost(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/image") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.imageSubmit(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/job/image") && str.equals("GET")) {
                        apiPcJobImage(socket, strSubstring2);
                        return;
                    }
                    if (strSubstring.equals("/api/pc/job") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.jobGet(queryParam(strSubstring2, "id")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/images") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.images(queryParam(strSubstring2, "limit")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/job/like") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.like(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/favorites") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.favorites(queryParam(strSubstring2, "limit")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/prompt/assist") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.promptAssist(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/golden") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.golden(queryParam(strSubstring2, "limit")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/tasks") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.tasks(queryParam(strSubstring2, "limit")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/task/delete") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.taskDelete(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/task") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.taskGet(queryParam(strSubstring2, "id")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/agent/pending") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.agentPending().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/agent/approve") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.agentApprove(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/agent/job") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.agentJob(queryParam(strSubstring2, "session_id")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/agent/unread") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.agentUnread().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/tasks/abort") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.taskAbort(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/resource") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.resourceGet().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/models") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.modelsGet().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/models/switch") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.modelsSwitch(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/upload/init") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.uploadInit(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/upload/chunk") && str.equals("PUT")) {
                        apiJson(socket, 200, PcShell.uploadChunk(bArr, queryParam(strSubstring2, "id"), queryParam(strSubstring2, "index")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/upload/complete") && str.equals("POST")) {
                        apiJson(socket, 200, PcShell.uploadComplete(new String(bArr, "UTF-8")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/upload/status") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.uploadStatus(queryParam(strSubstring2, "id")).toString());
                        return;
                    }
                    if (strSubstring.equals("/api/pc/upload/list") && str.equals("GET")) {
                        apiJson(socket, 200, PcShell.uploadList().toString());
                        return;
                    }
                    if (strSubstring.equals("/api/keepalive") && str.equals("POST")) {
                        apiKeepalive(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/pc/save-image") && str.equals("POST")) {
                        apiPcSaveImage(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/chat") && str.equals("POST")) {
                        apiChat(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/extract") && str.equals("POST")) {
                        apiExtract(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/imagegen/config") && str.equals("GET")) {
                        apiImageGenConfig(socket);
                        return;
                    }
                    if (strSubstring.equals("/api/imagegen/config") && str.equals("POST")) {
                        apiImageGenSaveConfig(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/imagegen/generate") && str.equals("POST")) {
                        apiImageGenGenerate(socket, new String(bArr, "UTF-8"));
                        return;
                    }
                    if (strSubstring.equals("/api/imagegen/preload") && str.equals("POST")) {
                        try {
                            SdEngine.preloadAsync(4);
                            apiJson(socket, 200, "{\"ok\":true,\"started\":true}");
                            return;
                        } catch (Throwable th15) {
                            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"预加载失败：" + String.valueOf(th15).replace('\"', '\'') + "\"}");
                            return;
                        }
                    }
                    if (strSubstring.equals("/api/imagegen/discover")) {
                        try {
                            String strQueryParam5 = queryParam(strSubstring2, "port");
                            if (strQueryParam5 != null) {
                                try {
                                    i = Integer.parseInt(strQueryParam5);
                                } catch (Throwable th16) {
                                    i = 0;
                                }
                            } else {
                                i = 0;
                            }
                            JSONArray jSONArrayDiscover = ImageGenDiscover.discover(i > 0 ? new int[]{i} : null, VectorStore.CHUNK_TARGET);
                            JSONObject jSONObject9 = new JSONObject();
                            jSONObject9.put("ok", true);
                            jSONObject9.put("count", jSONArrayDiscover.length());
                            jSONObject9.put("services", jSONArrayDiscover);
                            jSONObject9.put("myIps", new JSONArray((Collection) ImageGenDiscover.localPrivateIps()));
                            apiJson(socket, 200, jSONObject9.toString());
                            return;
                        } catch (Throwable th17) {
                            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"扫描失败\"}");
                            return;
                        }
                    }
                    if (strSubstring.equals("/api/imagegen/test")) {
                        try {
                            apiJson(socket, 200, ImageGenDiscover.test(queryParam(strSubstring2, "endpoint")).toString());
                            return;
                        } catch (Throwable th18) {
                            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"message\":\"测试失败\"}");
                            return;
                        }
                    } else {
                        if (strSubstring.equals("/api/imagegen/engine")) {
                            apiImageGenEngine(socket);
                            return;
                        }
                        if (strSubstring.equals("/api/imagegen/list")) {
                            apiImageGenList(socket, strSubstring2);
                            return;
                        } else if (strSubstring.equals("/api/imagegen/file")) {
                            serveImageFile(socket, strSubstring2);
                            return;
                        } else {
                            serveAsset(socket, strSubstring);
                            return;
                        }
                    }
                    try {
                        socket.close();
                    } catch (Throwable th19) {
                        return;
                    }
                }
                handleMagnet(socket, str, strSubstring, strSubstring2, bArr, str9, str6, str7);
                return;
            }
            apiJson(socket, i5 > i6 ? 413 : VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":{\"code\":\"E_LIMIT\",\"message\":\"请求体过大\"}}");
        } catch (Throwable th20) {
            socket.close();
        }
    }

    private static String queryParam(String str, String str2) {
        if (str == null || str.isEmpty() || str2 == null) {
            return null;
        }
        for (String str3 : str.split("&")) {
            int iIndexOf = str3.indexOf(61);
            if (iIndexOf >= 0 && str2.equals(str3.substring(0, iIndexOf))) {
                String strSubstring = str3.substring(iIndexOf + 1);
                try {
                    return URLDecoder.decode(strSubstring, "UTF-8");
                } catch (Throwable th) {
                    return strSubstring;
                }
            }
        }
        return null;
    }

    private List<File> noteDirs() {
        ArrayList arrayList = new ArrayList();
        File file = new File(this.appContext.getExternalFilesDir(null), "notes");
        if (file.isDirectory()) {
            arrayList.add(file);
        }
        File file2 = new File(RetrievalService.DEFAULT_ROOT);
        if (file2.isDirectory()) {
            arrayList.add(file2);
        }
        return arrayList;
    }

    private void collectNotes(File file, List<File> list, int i) {
        File[] fileArrListFiles;
        if (i > 6 || list.size() > 3000 || (fileArrListFiles = file.listFiles()) == null) {
            return;
        }
        for (File file2 : fileArrListFiles) {
            if (file2.isDirectory()) {
                collectNotes(file2, list, i + 1);
            } else if (file2.getName().matches("(?i).+\\.(md|markdown|txt)$")) {
                list.add(file2);
            }
        }
    }

    private JSONArray listNotes() throws Exception {
        int i;
        String str;
        int iIndexOf;
        ArrayList arrayList = new ArrayList();
        Iterator<File> it = noteDirs().iterator();
        while (true) {
            i = 0;
            if (!it.hasNext()) {
                break;
            }
            collectNotes(it.next(), arrayList, 0);
        }
        JSONArray jSONArray = new JSONArray();
        for (File file : arrayList) {
            JSONObject jSONObject = new JSONObject();
            String text = readText(file);
            String str2 = null;
            if (text != null && text.startsWith("---") && (iIndexOf = text.indexOf("\n---", 3)) > 0) {
                String[] strArrSplit = text.substring(3, iIndexOf).split("\n");
                int length = strArrSplit.length;
                int i2 = i;
                str = null;
                while (i2 < length) {
                    String str3 = strArrSplit[i2];
                    int iIndexOf2 = str3.indexOf(58);
                    if (iIndexOf2 >= 0) {
                        String strTrim = str3.substring(i, iIndexOf2).trim();
                        String strReplaceAll = str3.substring(iIndexOf2 + 1).trim().replaceAll("^[\"']|[\"']$", "");
                        if (MagnetPlayerActivity.EXTRA_TITLE.equals(strTrim)) {
                            str2 = strReplaceAll;
                        }
                        if ("topic".equals(strTrim)) {
                            str = strReplaceAll;
                        }
                    }
                    i2++;
                    i = 0;
                }
            } else {
                str = null;
            }
            String strReplaceAll2 = file.getName().replaceAll("(?i)\\.(md|markdown|txt)$", "");
            jSONObject.put("path", file.getAbsolutePath());
            if (str2 == null || str2.isEmpty()) {
                str2 = strReplaceAll2;
            }
            jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, str2);
            if (str == null || str.isEmpty()) {
                str = "未分类";
            }
            jSONObject.put("topic", str);
            jSONArray.put(jSONObject);
            i = 0;
        }
        return jSONArray;
    }

    private File resolveNote(String str) {
        if (str == null || str.isEmpty()) {
            return null;
        }
        File file = new File(str);
        if (!file.isAbsolute() || !file.getName().matches("(?i).+\\.(md|markdown|txt)$")) {
            return null;
        }
        try {
            String canonicalPath = file.getCanonicalPath();
            Iterator<File> it = noteDirs().iterator();
            while (it.hasNext()) {
                String canonicalPath2 = it.next().getCanonicalPath();
                if (canonicalPath.equals(canonicalPath2) || canonicalPath.startsWith(canonicalPath2 + File.separator)) {
                    return file;
                }
            }
        } catch (Throwable th) {
        }
        return null;
    }

    private static String readText(File file) {
        try {
            BufferedReader bufferedReader = new BufferedReader(new InputStreamReader(new FileInputStream(file), "UTF-8"));
            StringBuilder sb = new StringBuilder();
            char[] cArr = new char[8192];
            while (true) {
                int i = bufferedReader.read(cArr);
                if (i <= 0) {
                    bufferedReader.close();
                    return sb.toString();
                }
                sb.append(cArr, 0, i);
            }
        } catch (Throwable th) {
            return null;
        }
    }

    private void startStatusPump() {
        new Thread(new Runnable() { // from class: com.local.workbench.LocalServer.6
            @Override // java.lang.Runnable
            public void run() {
                while (true) {
                    try {
                        LocalServer.this.idxStatus = EmbeddingIndex.status();
                    } catch (Throwable th) {
                        LocalServer.this.idxStatus = "status-error: " + th;
                    }
                    try {
                        LocalServer.this.newsStatus = NewsFetcher.status();
                    } catch (Throwable th2) {
                        LocalServer.this.newsStatus = "";
                    }
                    try {
                        Thread.sleep(1200L);
                    } catch (InterruptedException e) {
                        return;
                    }
                }
            }
        }, "status-pump").start();
    }

    private void apiState(Socket socket) throws IOException {
        boolean zIsExternalStorageManager;
        JSONObject jSONObject = new JSONObject();
        try {
            boolean z = true;
            jSONObject.put("ready", ModelManager.ready() && llmFileReady());
            jSONObject.put("modelFile", ModelManager.ready());
            jSONObject.put("downloading", ModelManager.downloading());
            jSONObject.put("progress", ModelManager.progress());
            jSONObject.put("total", ModelManager.totalBytes());
            jSONObject.put("error", ModelManager.error() == null ? JSONObject.NULL : ModelManager.error());
            jSONObject.put("hasKey", CloudChat.hasKey());
            try {
                if (Build.VERSION.SDK_INT >= 30) {
                    zIsExternalStorageManager = Environment.isExternalStorageManager();
                } else {
                    zIsExternalStorageManager = this.appContext.checkSelfPermission("android.permission.READ_EXTERNAL_STORAGE") == 0;
                }
            } catch (Throwable th) {
                zIsExternalStorageManager = false;
            }
            jSONObject.put("storage", zIsExternalStorageManager);
            jSONObject.put("modelError", ModelManager.error() == null ? JSONObject.NULL : ModelManager.error());
            jSONObject.put("modelReady", ModelManager.ready());
            jSONObject.put("modelProgress", ModelManager.progress());
            jSONObject.put("modelTotal", ModelManager.totalBytes());
            jSONObject.put("embedding", (this.idxStatus == null || this.idxStatus.contains("unavailable") || this.idxStatus.contains("error")) ? false : true);
            jSONObject.put("indexStatus", this.idxStatus);
            if (this.idxStatus == null || !this.idxStatus.contains("building")) {
                z = false;
            }
            jSONObject.put("indexBuilding", z);
            jSONObject.put("indexProgress", EmbeddingIndex.progress);
            jSONObject.put("embedReady", ModelManager.embedReady());
            jSONObject.put("embedDownloading", ModelManager.embedDownloading());
            jSONObject.put("embedProgress", ModelManager.embedProgress());
            jSONObject.put("newsStatus", this.newsStatus);
            jSONObject.put("native", NativeLlama.available());
            jSONObject.put("nativeError", NativeLlama.loadError() == null ? JSONObject.NULL : NativeLlama.loadError());
            try {
                Core core = Core.get();
                if (core != null) {
                    jSONObject.put("resources", ResourceLedger.snapshot(core).toJson());
                }
            } catch (Throwable th2) {
            }
            try {
                JSONObject jSONObjectAll = CacheStats.all();
                if (jSONObjectAll != null) {
                    jSONObject.put("caches", jSONObjectAll);
                }
            } catch (Throwable th3) {
            }
        } catch (Throwable th4) {
        }
        apiJson(socket, 200, jSONObject.toString());
    }

    private synchronized boolean ensureModel(Socket socket) throws IOException {
        if (!NativeLlama.available()) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"error\":\"原生库加载失败：" + String.valueOf(NativeLlama.loadError()).replace("\"", "'") + "\"}");
            return false;
        }
        if (ModelManager.ready()) {
            return true;
        }
        apiJson(socket, 409, "{\"error\":\"model_missing\"}");
        return false;
    }

    /* JADX WARN: Code duplicated, block: B:38:0x009a  */
    private void apiChat(Socket socket, String str) throws IOException {
        boolean zOptBoolean;
        boolean zOptBoolean2;
        boolean zOptBoolean3;
        JSONObject jSONObject;
        boolean z;
        JSONObject jSONObject2;
        String str2;
        RequestLog.Entry entry;
        String str3;
        JSONArray jSONArrayOptJSONArray;
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\nCache-Control: no-cache\r\nConnection: keep-alive\r\n\r\n".getBytes("UTF-8"));
        outputStream.flush();
        String strOptString = "";
        try {
            jSONObject = new JSONObject(str);
            try {
                zOptBoolean = jSONObject.optBoolean("think", false);
                try {
                    zOptBoolean2 = jSONObject.optBoolean("sendLocalEvidence", false);
                    try {
                        zOptBoolean3 = jSONObject.optBoolean("cloudFallback", true);
                        try {
                            strOptString = jSONObject.optString("session_id", "");
                            try {
                                strOptString = lastUserText(jSONObject);
                            } catch (Throwable th) {
                            }
                        } catch (Throwable th2) {
                            strOptString = "";
                        }
                    } catch (Throwable th3) {
                        zOptBoolean3 = true;
                    }
                } catch (Throwable th4) {
                    zOptBoolean2 = false;
                }
            } catch (Throwable th5) {
                zOptBoolean = false;
                zOptBoolean2 = false;
            }
        } catch (Throwable th6) {
            strOptString = "";
            zOptBoolean = false;
            zOptBoolean2 = false;
            zOptBoolean3 = true;
            jSONObject = null;
        }
        RequestLog.Entry entryBegin = RequestLog.begin();
        String strEngine = PcPrefs.engine();
        if (jSONObject != null) {
            try {
                if (jSONObject.has("engine")) {
                    strEngine = PcPrefs.normalize(jSONObject.optString("engine", PcPrefs.AUTO));
                    PcPrefs.setEngine(strEngine);
                }
            } catch (Throwable th7) {
            }
        }
        String str4 = strEngine;
        if (jSONObject != null) {
            try {
                if (jSONObject.has("mode")) {
                    z = !"rag".equals(jSONObject.optString("mode", "simple"));
                } else {
                    z = true;
                }
            } catch (Throwable th8) {
                z = true;
            }
        } else {
            z = true;
        }
        if (z) {
            try {
                serveSimple(outputStream, socket, jSONObject, strOptString, zOptBoolean, entryBegin, str4, zOptBoolean2, strOptString);
                return;
            } finally {
                socket.close();
            }
        }
        IntentRouter.Routing routingRoute = IntentRouter.route(strOptString, zOptBoolean, jevClassifier());
        JSONObject jSONObject3 = jSONObject;
        boolean z2 = zOptBoolean3;
        entryBegin.route(routingRoute.intent, routingRoute.level, routingRoute.confidence, routingRoute.reason, routingRoute.trace, routingRoute.target);
        writeStageEvent(outputStream, "route", routingRoute.reason == null ? "正在理解你的问题…" : routingRoute.reason, 0);
        if (degradedJev) {
            writeNoticeEvent(outputStream, "设备发热或电量偏低，已跳过嵌入判别（省电降温），路由退回规则层");
        }
        if (!"local".equals(str4) && !zOptBoolean && !routingRoute.needsStateService()) {
            writeStageEvent(outputStream, "pc", "正在问 PC 上的模型…", 0);
            String strBuildSystemPrompt = SYSTEM_PROMPT;
            if (zOptBoolean2) {
                try {
                    EvidencePack evidencePackRetrieve = this.retrieval.retrieve(strOptString, true);
                    if (evidencePackRetrieve != null && evidencePackRetrieve.hasEvidence()) {
                        strBuildSystemPrompt = PromptBuilder.buildSystemPrompt(evidencePackRetrieve);
                        writeSourcesEvent(outputStream, evidencePackRetrieve);
                    }
                } catch (Throwable th9) {
                }
            }
            if (jSONObject3 == null) {
                jSONObject2 = jSONObject3;
                jSONArrayOptJSONArray = null;
            } else {
                jSONObject2 = jSONObject3;
                jSONArrayOptJSONArray = jSONObject2.optJSONArray("messages");
            }
            PcChat.Result resultChat = PcChat.chat(jSONArrayOptJSONArray, strBuildSystemPrompt, 1024, outputStream, strOptString);
            if ("cancelled".equals(resultChat.kind)) {
                entryBegin.put("path", "pc_cancelled");
                entryBegin.flush();
                socket.close();
                return;
            }
            entry = entryBegin;
            if (resultChat.ok) {
                try {
                    outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                    outputStream.flush();
                } catch (Throwable th10) {
                }
                entry.put("path", "pc");
                entry.put("pc_ms", Long.valueOf(resultChat.elapsedMs));
                entry.flush();
                socket.close();
                return;
            }
            str2 = "UTF-8";
            if ("pc".equals(str4)) {
                writeErrEvent(outputStream, "PC 模型没答上来：" + resultChat.error + "（可在 设置 → 对话引擎 选「自动」，连不上就先用本机答）");
                entry.degradation("PC_FAILED_NO_FALLBACK", resultChat.error);
                try {
                    outputStream.write("data: {\"done\":true}\n\n".getBytes(str2));
                    outputStream.flush();
                } catch (Throwable th11) {
                }
                entry.flush();
                socket.close();
                return;
            }
            writeReplaceClear(outputStream);
            writeNoticeEvent(outputStream, "PC 没答上来（" + resultChat.error + "），已回退本机模型作答");
            entry.degradation("PC_FALLBACK", resultChat.error);
        } else {
            jSONObject2 = jSONObject3;
            str2 = "UTF-8";
            entry = entryBegin;
        }
        if (zOptBoolean) {
            if (CloudChat.hasKey()) {
                writeStageEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "正在连接云端模型…", 0);
                String strServeCloud = serveCloud(outputStream, jSONObject2, strOptString, zOptBoolean2);
                if (strServeCloud == null) {
                    entry.put("path", AnswerCache.Mode.ENGINE_CLOUD);
                    entry.flush();
                    socket.close();
                    return;
                } else {
                    if (!z2) {
                        writeErrEvent(outputStream, "云端请求失败（" + strServeCloud + "）");
                        entry.degradation("CLOUD_FAILED_NO_FALLBACK", strServeCloud);
                        entry.flush();
                        socket.close();
                        return;
                    }
                    writeReplaceClear(outputStream);
                    writeNoticeEvent(outputStream, "云端没答上来，已回退本地模型作答");
                    entry.degradation("CLOUD_FALLBACK", strServeCloud);
                }
            } else {
                writeErrEvent(outputStream, "no_api_key：请先在设置里填 DeepSeek API Key");
                entry.degradation("NO_API_KEY", "深度思考需要云端 API Key");
                entry.flush();
                socket.close();
                return;
            }
        }
        if (routingRoute.requiresCloud) {
            writeStageEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "这类问题需要实时信息…", 0);
            try {
                EvidencePack evidencePackEmpty = EvidencePack.empty(strOptString, new EvidencePack.Stats());
                evidencePackEmpty.stats.routeLevel = routingRoute.level;
                evidencePackEmpty.stats.routeIntent = routingRoute.intent;
                evidencePackEmpty.stats.routeConfidence = routingRoute.confidence;
                evidencePackEmpty.stats.routeReason = routingRoute.reason;
                evidencePackEmpty.stats.routeTrace = routingRoute.trace;
                writeSourcesEvent(outputStream, evidencePackEmpty);
                if (CloudChat.hasKey()) {
                    str3 = "这个问题需要实时或联网的信息，本机资料里没有。本机模型不联网，不拿训练记忆给你编。\n想让它交给云端模型回答，请在设置里打开「深度思考」再问一次。";
                } else {
                    str3 = "这个问题需要实时或联网的信息，本机资料里没有，而且还没有配置云端 API Key。\n本机模型不联网、不编造，所以先如实告诉你。";
                }
                JSONObject jSONObject4 = new JSONObject();
                jSONObject4.put("t", str3);
                outputStream.write(("data: " + jSONObject4.toString() + "\n\n").getBytes(str2));
                outputStream.write("data: {\"done\":true}\n\n".getBytes(str2));
                outputStream.flush();
            } catch (Throwable th12) {
            }
            entry.degradation("CLOUD_REQUIRED_NO_CLOUD", routingRoute.intent);
            entry.flush();
            socket.close();
            return;
        }
        if (routingRoute.needsStateService() && routingRoute.target != null) {
            writeStageEvent(outputStream, EffectJournal.KIND_STATE, "正在读取本机状态…", 0);
            if (serveState(outputStream, strOptString, routingRoute)) {
                entry.put("path", EffectJournal.KIND_STATE);
                entry.flush();
                socket.close();
                return;
            }
        }
        serveLocal(outputStream, socket, jSONObject2, strOptString, routingRoute, entry);
        socket.close();
    }

    private void apiExtract(Socket socket, String str) throws IOException {
        int i;
        RequestLog.Entry entryBegin = RequestLog.begin();
        try {
            JSONObject jSONObject = new JSONObject(str == null ? "{}" : str);
            String strOptString = jSONObject.optString("text", "");
            String strOptString2 = jSONObject.optString("bookTitle", "");
            String strOptString3 = jSONObject.optString("sectionTitle", "");
            int iOptInt = jSONObject.optInt("timeoutMs", 25000);
            String str2 = "ok";
            if (PcTasks.available()) {
                long jCurrentTimeMillis = System.currentTimeMillis();
                JSONObject jSONObjectExtract = PcTasks.extract(strOptString, strOptString2, strOptString3);
                if (jSONObjectExtract != null) {
                    entryBegin.put("path", "extract_pc");
                    entryBegin.put("extract_ms", Long.valueOf(System.currentTimeMillis() - jCurrentTimeMillis));
                    entryBegin.put("extract_status", "ok");
                    apiJson(socket, 200, jSONObjectExtract.toString());
                    entryBegin.flush();
                    return;
                }
            }
            try {
                if (!ensureKbExtractor()) {
                    apiJson(socket, 200, "{\"ok\":false,\"failReason\":\"端侧抽取模型不可用（没装或加载失败）\"}");
                    entryBegin.degradation("EXTRACT_MODEL_UNAVAILABLE", kbExtractorLastError());
                    entryBegin.flush();
                    return;
                }
                long jCurrentTimeMillis2 = System.currentTimeMillis();
                i = 200;
                try {
                    KbExtractor.ExtractionResult extractionResultExtract = KB_EXTRACTOR.extract(strOptString2, strOptString3, strOptString, iOptInt, 3);
                    entryBegin.put("extract_ms", Long.valueOf(System.currentTimeMillis() - jCurrentTimeMillis2));
                    entryBegin.put("extract_attempts", Integer.valueOf(extractionResultExtract.attempts));
                    if (!extractionResultExtract.ok) {
                        str2 = "failed";
                    }
                    entryBegin.put("extract_status", str2);
                    if (extractionResultExtract.ok) {
                        apiJson(socket, 200, extractionResultExtract.toJson().toString());
                        entryBegin.flush();
                        return;
                    }
                    entryBegin.degradation("EXTRACT_FAILED", extractionResultExtract.failReason);
                    JSONObject json = extractionResultExtract.toJson();
                    try {
                        json.put("fallbackSummary", KbExtractor.localFallbackSummary(strOptString));
                    } catch (Throwable th) {
                    }
                    apiJson(socket, 200, json.toString());
                    entryBegin.flush();
                } catch (Throwable th2) {
                    th = th2;
                    apiJson(socket, i, "{\"ok\":false,\"failReason\":\"" + String.valueOf(th) + "\"}");
                    entryBegin.degradation("EXTRACT_EXCEPTION", String.valueOf(th));
                    entryBegin.flush();
                }
            } catch (Throwable th3) {
                th = th3;
                i = 200;
            }
        } catch (Throwable th4) {
            apiJson(socket, VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":\"请求体不是合法 JSON\"}");
            entryBegin.degradation("EXTRACT_BAD_REQUEST", String.valueOf(th4));
            entryBegin.flush();
        }
    }

    private boolean ensureKbExtractor() {
        try {
            long jCurrentTimeMillis = System.currentTimeMillis();
            if (KB_EXTRACTOR.isLoaded() && kbExtractorLastUse > 0 && jCurrentTimeMillis - kbExtractorLastUse > KB_EXTRACTOR_IDLE_MS) {
                KB_EXTRACTOR.unload();
            }
            if (!KB_EXTRACTOR.isLoaded()) {
                try {
                    File externalFilesDir = null;
                    if (this.appContext != null) {
                        externalFilesDir = this.appContext.getExternalFilesDir(null);
                    }
                    KbExtractor.setPrivateModelDir(externalFilesDir);
                } catch (Throwable th) {
                }
                if (!KB_EXTRACTOR.loadDefault(4, 4096)) {
                    return false;
                }
            }
            kbExtractorLastUse = jCurrentTimeMillis;
            return true;
        } catch (Throwable th2) {
            return false;
        }
    }

    private boolean serveExtraction(OutputStream outputStream, String str, EvidencePack evidencePack, RequestLog.Entry entry) {
        String str2;
        String strExtractiveFallback;
        if (evidencePack == null || !evidencePack.hasEvidence()) {
            return false;
        }
        try {
            DeviceStatus.Snapshot snapshot = DeviceStatus.snapshot(this.appContext);
            if (snapshot != null && snapshot.degraded) {
                entry.degradation("EXTRACT_SKIPPED_DEVICE_DEGRADED", snapshot.reason);
                return false;
            }
        } catch (Throwable th) {
        }
        if (!PcTasks.available()) {
            str2 = "data: {\"done\":true}\n\n";
        } else {
            Evidence evidence = evidencePack.sources.get(0);
            long jCurrentTimeMillis = System.currentTimeMillis();
            JSONObject jSONObjectExtract = PcTasks.extract(evidence.text == null ? "" : evidence.text, evidence.title == null ? "" : evidence.title, evidence.ref == null ? "" : evidence.ref);
            if (jSONObjectExtract != null) {
                writeStageEvent(outputStream, "extract", "正在整理要点…", 0);
                writeSourcesEvent(outputStream, evidencePack);
                entry.put("path", "extract_pc");
                entry.put("extract_ms", Long.valueOf(System.currentTimeMillis() - jCurrentTimeMillis));
                entry.put("extract_status", "ok");
                String strRenderExtractionJson = renderExtractionJson(jSONObjectExtract);
                try {
                    JSONObject jSONObject = new JSONObject();
                    jSONObject.put("t", strRenderExtractionJson);
                    outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
                    outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                    outputStream.flush();
                    return true;
                } catch (Throwable th2) {
                    return true;
                }
            }
            str2 = "data: {\"done\":true}\n\n";
        }
        if (!ensureKbExtractor()) {
            entry.degradation("EXTRACT_MODEL_UNAVAILABLE", kbExtractorLastError());
            return false;
        }
        Evidence evidence2 = evidencePack.sources.get(0);
        String str3 = evidence2.title == null ? "" : evidence2.title;
        String str4 = evidence2.ref == null ? "" : evidence2.ref;
        String str5 = evidence2.text == null ? "" : evidence2.text;
        writeStageEvent(outputStream, "extract", "正在用端侧抽取模型整理要点…", 0);
        long jCurrentTimeMillis2 = System.currentTimeMillis();
        KbExtractor.ExtractionResult extractionResultExtract = KB_EXTRACTOR.extract(str3, str4, str5, KbExtractor.DEFAULT_TIMEOUT_MS, 3);
        entry.put("extract_ms", Long.valueOf(System.currentTimeMillis() - jCurrentTimeMillis2));
        entry.put("extract_attempts", Integer.valueOf(extractionResultExtract.attempts));
        entry.put("extract_status", extractionResultExtract.ok ? "ok" : "failed");
        writeSourcesEvent(outputStream, evidencePack);
        if (extractionResultExtract.ok) {
            strExtractiveFallback = renderExtraction(extractionResultExtract);
        } else {
            entry.degradation("EXTRACT_FAILED", extractionResultExtract.failReason);
            strExtractiveFallback = GroundingAudit.extractiveFallback(evidencePack);
            writeNoticeEvent(outputStream, "端侧抽取没成功（" + extractionResultExtract.failReason + "），下面直接摘录本机资料原文");
        }
        try {
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("t", strExtractiveFallback);
            outputStream.write(("data: " + jSONObject2.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.write(str2.getBytes("UTF-8"));
            outputStream.flush();
            return true;
        } catch (Throwable th3) {
            return true;
        }
    }

    private static String renderExtractionJson(JSONObject jSONObject) {
        StringBuilder sb = new StringBuilder();
        sb.append("【要点】\n");
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("points");
        for (int i = 0; jSONArrayOptJSONArray != null && i < jSONArrayOptJSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                sb.append(i + 1).append(". ").append(jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "")).append("\n");
                String strOptString = jSONObjectOptJSONObject.optString("summary", "");
                if (strOptString.length() > 0) {
                    sb.append("   ").append(strOptString).append("\n");
                }
                JSONArray jSONArrayOptJSONArray2 = jSONObjectOptJSONObject.optJSONArray("bullets");
                for (int i2 = 0; jSONArrayOptJSONArray2 != null && i2 < jSONArrayOptJSONArray2.length(); i2++) {
                    String strOptString2 = jSONArrayOptJSONArray2.optString(i2, "");
                    if (strOptString2.length() > 0) {
                        sb.append("   - ").append(strOptString2).append("\n");
                    }
                }
            }
        }
        JSONArray jSONArrayOptJSONArray3 = jSONObject.optJSONArray("misconceptions");
        if (jSONArrayOptJSONArray3 != null && jSONArrayOptJSONArray3.length() > 0) {
            sb.append("\n【常见误区】\n");
            for (int i3 = 0; i3 < jSONArrayOptJSONArray3.length(); i3++) {
                String strOptString3 = jSONArrayOptJSONArray3.optString(i3, "");
                if (strOptString3.length() > 0) {
                    sb.append("- ").append(strOptString3).append("\n");
                }
            }
        }
        JSONArray jSONArrayOptJSONArray4 = jSONObject.optJSONArray("terms");
        if (jSONArrayOptJSONArray4 != null && jSONArrayOptJSONArray4.length() > 0) {
            sb.append("\n【术语】\n");
            for (int i4 = 0; i4 < jSONArrayOptJSONArray4.length(); i4++) {
                if (i4 > 0) {
                    sb.append("、");
                }
                sb.append(jSONArrayOptJSONArray4.optString(i4, ""));
            }
            sb.append("\n");
        }
        sb.append("\n（以上由 PC 上的模型从本机资料里整理，资料只发到你的 PC。）");
        return sb.toString();
    }

    private static String renderExtraction(KbExtractor.ExtractionResult extractionResult) {
        StringBuilder sb = new StringBuilder();
        sb.append("【要点】\n");
        int i = 0;
        while (i < extractionResult.points.size()) {
            KbExtractor.Point point = extractionResult.points.get(i);
            i++;
            sb.append(i).append(". ").append(point.title).append("\n");
            if (point.summary != null && point.summary.length() > 0) {
                sb.append("   ").append(point.summary).append("\n");
            }
            for (int i2 = 0; i2 < point.bullets.size(); i2++) {
                sb.append("   - ").append(point.bullets.get(i2)).append("\n");
            }
        }
        if (!extractionResult.misconceptions.isEmpty()) {
            sb.append("\n【常见误区】\n");
            for (int i3 = 0; i3 < extractionResult.misconceptions.size(); i3++) {
                sb.append("- ").append(extractionResult.misconceptions.get(i3)).append("\n");
            }
        }
        if (!extractionResult.terms.isEmpty()) {
            sb.append("\n【术语】\n");
            for (int i4 = 0; i4 < extractionResult.terms.size(); i4++) {
                if (i4 > 0) {
                    sb.append("、");
                }
                sb.append(extractionResult.terms.get(i4));
            }
            sb.append("\n");
        }
        sb.append("\n（以上由本机抽取模型从本机资料里整理，未联网。）");
        return sb.toString();
    }

    private String serveCloud(OutputStream outputStream, JSONObject jSONObject, String str, boolean z) {
        EvidencePack evidencePackRetrieve;
        if (!z) {
            evidencePackRetrieve = null;
        } else {
            try {
                evidencePackRetrieve = this.retrieval.retrieve(str, true);
            } catch (Throwable th) {
                evidencePackRetrieve = null;
            }
        }
        try {
            JSONObject jSONObject2 = new JSONObject();
            if (jSONObject != null) {
                try {
                    jSONObject2 = new JSONObject(jSONObject.toString());
                } catch (Throwable th2) {
                }
            }
            JSONObject jSONObject3 = new JSONObject();
            jSONObject3.put("type", "enabled");
            jSONObject2.put("thinking", jSONObject3);
            CloudPayload.Result resultBuildWithMask = CloudPayload.buildWithMask(jSONObject2, evidencePackRetrieve, CloudPayload.Options.defaults().withLocalEvidence(z).withSystem(SYSTEM_PROMPT));
            if (resultBuildWithMask.mask != null && !resultBuildWithMask.mask.placeholders.isEmpty()) {
                try {
                    JSONObject jSONObject4 = new JSONObject();
                    jSONObject4.put("localMask", resultBuildWithMask.mask.placeholders);
                    outputStream.write(("data: " + jSONObject4.toString() + "\n\n").getBytes("UTF-8"));
                    outputStream.flush();
                } catch (Throwable th3) {
                }
            }
            CloudChat.stream(resultBuildWithMask.body.toString(), new SseRelay(outputStream));
            outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
            outputStream.flush();
            return null;
        } catch (Throwable th4) {
            return CloudChat.errorCodeOf(th4);
        }
    }

    private static boolean isNewsIntent(IntentRouter.Routing routing) {
        return routing != null && IntentRouter.INTENT_NEWS.equals(routing.intent);
    }

    private EvidencePack deterministicNewsPack(String str, IntentRouter.Routing routing) {
        String str2;
        try {
            Core core = Core.get();
            if (core != null && core.plugins() != null) {
                JSONObject jSONObject = new JSONObject();
                jSONObject.put("domain", newsDomainOf(str));
                jSONObject.put("limit", 24);
                long jNewsWindowFrom = newsWindowFrom(routing, str, System.currentTimeMillis());
                long j = 0;
                if (jNewsWindowFrom > 0) {
                    jSONObject.put("since", Long.valueOf(jNewsWindowFrom));
                }
                jSONObject.put("q", str);
                Object objInvokeService = core.plugins().invokeService("news", IntentRouter.SERVICE_NEWS_LIST, "list", jSONObject);
                if (!(objInvokeService instanceof JSONArray)) {
                    return null;
                }
                JSONArray jSONArray = (JSONArray) objInvokeService;
                if (jSONArray.length() == 0) {
                    return null;
                }
                ArrayList arrayList = new ArrayList();
                int i = 0;
                while (true) {
                    str2 = "";
                    if (i >= jSONArray.length() || arrayList.size() >= 8) {
                        break;
                    }
                    JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject != null) {
                        long jOptLong = jSONObjectOptJSONObject.optLong("time", j);
                        if (jNewsWindowFrom <= 0 || jOptLong <= j || jOptLong >= jNewsWindowFrom) {
                            String strOptString = jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "");
                            if (strOptString.length() != 0) {
                                String strOptString2 = jSONObjectOptJSONObject.optString("summary", "");
                                String strOptString3 = jSONObjectOptJSONObject.optString("source", "");
                                String strOptString4 = jSONObjectOptJSONObject.optString("why", "");
                                arrayList.add(new Evidence("news:" + jSONObjectOptJSONObject.optString("id", String.valueOf(i)), strOptString3.length() == 0 ? "news" : strOptString3, "news", strOptString, strOptString3, strOptString2.length() == 0 ? strOptString : strOptString2, 0.9d, "", jOptLong, false, strOptString4.length() != 0 ? "why:" + strOptString4.replace((char) 65307, ',').replace(';', ',') : ""));
                            }
                        }
                    }
                    i++;
                    j = 0;
                }
                if (arrayList.isEmpty()) {
                    return null;
                }
                EvidencePack evidencePack = new EvidencePack(str, arrayList, new EvidencePack.Stats(), "grounded");
                evidencePack.stats.routeLevel = routing.level;
                evidencePack.stats.routeIntent = routing.intent;
                evidencePack.stats.routeConfidence = routing.confidence;
                evidencePack.stats.routeReason = routing.reason;
                evidencePack.stats.routeTrace = routing.trace;
                EvidencePack.Stats stats = evidencePack.stats;
                if (routing.timeScope != null) {
                    str2 = routing.timeScope;
                }
                stats.timeScope = str2;
                return evidencePack;
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    private static String newsDomainOf(String str) {
        if (str == null) {
            str = "";
        }
        if (str.indexOf("科技") >= 0 || str.indexOf("技术") >= 0 || str.indexOf("数码") >= 0) {
            return "tech";
        }
        if (str.indexOf("财经") >= 0 || str.indexOf("股市") >= 0 || str.indexOf("股票") >= 0 || str.indexOf("基金") >= 0 || str.indexOf("经济") >= 0) {
            return "finance";
        }
        if (str.indexOf("国际") >= 0 || str.indexOf("全球") >= 0 || str.indexOf("海外") >= 0) {
            return "world";
        }
        if (str.indexOf("体育") >= 0 || str.indexOf("足球") >= 0 || str.indexOf("篮球") >= 0) {
            return "sport";
        }
        if (str.indexOf("娱乐") >= 0 || str.indexOf("影视") >= 0 || str.indexOf("明星") >= 0) {
            return "entertainment";
        }
        if (str.indexOf("生活") >= 0 || str.indexOf("健康") >= 0 || str.indexOf("美食") >= 0) {
            return "life";
        }
        return "all";
    }

    private static long newsWindowFrom(IntentRouter.Routing routing, String str, long j) {
        long j2;
        String str2 = (routing == null || routing.timeScope == null) ? "" : routing.timeScope;
        if (IntentRouter.SCOPE_TODAY.equals(str2)) {
            j2 = j - 129600000;
        } else if (IntentRouter.SCOPE_TOMORROW.equals(str2)) {
            j2 = j - VectorStore.DAY_MS;
        } else {
            j2 = (IntentRouter.SCOPE_LATEST.equals(str2) || IntentRouter.SCOPE_RECENT.equals(str2)) ? j - 345600000 : 0L;
        }
        try {
            VectorStore.TimeWindow timeWindowTimeWindowFor = Grounding.timeWindowFor(str);
            if (timeWindowTimeWindowFor == null || !timeWindowTimeWindowFor.isConstrained() || timeWindowTimeWindowFor.from <= 0) {
                return j2;
            }
            return (j2 <= 0 || timeWindowTimeWindowFor.from < j2) ? timeWindowTimeWindowFor.from : j2;
        } catch (Throwable th) {
            return j2;
        }
    }

    private String retryStrict(String str, JSONArray jSONArray, String str2, EvidencePack evidencePack, int i, float f, boolean z) {
        String strOptString;
        try {
            Core core = Core.get();
            if (core != null && core.llm() != null) {
                JSONObject jSONObject = new JSONObject();
                jSONObject.put("maxTokens", i);
                jSONObject.put("temperature", f);
                String strStrictSystemPrompt = PromptBuilder.strictSystemPrompt(evidencePack);
                if (z) {
                    int iIndexOf = strStrictSystemPrompt.indexOf(PromptBuilder.EVIDENCE_MARKER);
                    strStrictSystemPrompt = iIndexOf >= 0 ? strStrictSystemPrompt.substring(0, iIndexOf) + "\n9. 【最重要】只许**逐字引用**【本机资料】里的原句，不要改写、不要补充资料里没有的词、数字、人名；宁可只写一句资料里有的原句，也不要写资料里没有的话。\n" + strStrictSystemPrompt.substring(iIndexOf) : strStrictSystemPrompt + "\n9. 【最重要】只许**逐字引用**【本机资料】里的原句，不要改写、不要补充资料里没有的词、数字、人名；宁可只写一句资料里有的原句，也不要写资料里没有的话。\n";
                }
                jSONObject.put("system", strStrictSystemPrompt);
                JSONObject jSONObjectChat = core.llm().chat(jSONArray, jSONObject);
                if (jSONObjectChat != null && (strOptString = jSONObjectChat.optString("text", "")) != null) {
                    return strOptString.trim();
                }
                return "";
            }
            return "";
        } catch (Throwable th) {
            Log.w(TAG, "严格重试失败", th);
            return "";
        }
    }

    private boolean serveState(OutputStream outputStream, String str, IntentRouter.Routing routing) {
        SystemState systemStateKnowledgeState = null;
        try {
            if ("news".equals(routing.target)) {
                systemStateKnowledgeState = newsState();
            } else if (IntentRouter.TARGET_KNOWLEDGE.equals(routing.target)) {
                systemStateKnowledgeState = knowledgeState();
            }
        } catch (Throwable th) {
        }
        if (systemStateKnowledgeState == null || systemStateKnowledgeState.total == null) {
            return false;
        }
        try {
            EvidencePack evidencePack = new EvidencePack(str, new ArrayList(), new EvidencePack.Stats(), EffectJournal.KIND_STATE);
            evidencePack.stats.localTotal = systemStateKnowledgeState.total.intValue();
            evidencePack.stats.routeLevel = routing.level;
            evidencePack.stats.routeIntent = routing.intent;
            evidencePack.stats.routeConfidence = routing.confidence;
            evidencePack.stats.routeReason = routing.reason;
            evidencePack.stats.routeTrace = routing.trace;
            writeSourcesEvent(outputStream, evidencePack);
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("t", systemStateKnowledgeState.asText());
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
            outputStream.flush();
            return true;
        } catch (Throwable th2) {
            return false;
        }
    }

    private SystemState newsState() {
        int iNewsArticleTotal = Grounding.newsArticleTotal();
        ArrayList arrayList = new ArrayList();
        try {
            Core core = Core.get();
            if (core != null && core.plugins() != null) {
                Object objInvokeService = core.plugins().invokeService("news", IntentRouter.SERVICE_NEWS_LIST, "stats", new JSONObject());
                if (objInvokeService instanceof JSONObject) {
                    JSONObject jSONObject = (JSONObject) objInvokeService;
                    int iOptInt = jSONObject.optInt("complete", 0);
                    int iOptInt2 = jSONObject.optInt("rate", 0);
                    if (iOptInt > 0) {
                        arrayList.add(new SystemState.Item("三要素完整", String.valueOf(iOptInt), "条"));
                    }
                    if (iOptInt2 > 0) {
                        arrayList.add(new SystemState.Item("完整率", String.valueOf(iOptInt2), "%"));
                    }
                }
            }
        } catch (Throwable th) {
        }
        return new SystemState(SystemState.KIND_NEWS_STATS, "news", "新闻", "条", arrayList, Double.valueOf(iNewsArticleTotal));
    }

    private SystemState knowledgeState() {
        return new SystemState("knowledge.stats", IntentRouter.TARGET_KNOWLEDGE, "笔记", "条", new ArrayList(), Double.valueOf(Grounding.knowledgeDocTotal()));
    }

    private synchronized IntentRouter.Classifier jevClassifier() {
        if (jevTried) {
            return jevCache;
        }
        jevTried = true;
        DeviceStatus.Snapshot snapshot = DeviceStatus.snapshot(this.appContext);
        if (snapshot != null && snapshot.degraded) {
            degradedJev = true;
            return null;
        }
        try {
            if (!EmbeddingIndex.embeddingLoaded()) {
                return null;
            }
            Core core = Core.get();
            if (core != null && core.vectors() != null) {
                final VectorStore vectorStoreVectors = core.vectors();
                jevCache = new JevClassifier(new JevClassifier.Embedder() { // from class: com.local.workbench.LocalServer.7
                    @Override // com.local.workbench.pipeline.JevClassifier.Embedder
                    public float[] embed(String str) {
                        try {
                            return vectorStoreVectors.embed(str);
                        } catch (Throwable th) {
                            return null;
                        }
                    }
                });
            }
            return null;
        } catch (Throwable th) {
            jevCache = null;
        }
        return jevCache;
    }

    private static void writeErrEvent(OutputStream outputStream, String str) {
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("error", str);
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private static String evidenceSignature(EvidencePack evidencePack) {
        if (evidencePack == null || evidencePack.sources == null || evidencePack.sources.isEmpty()) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < evidencePack.sources.size(); i++) {
            Evidence evidence = evidencePack.sources.get(i);
            if (evidence != null) {
                sb.append(evidence.id == null ? "" : evidence.id).append('|');
            }
        }
        return Integer.toHexString(sb.toString().hashCode());
    }

    private static String historyFingerprint(JSONArray jSONArray) {
        if (jSONArray == null || jSONArray.length() == 0) {
            return "h0";
        }
        return "h" + Integer.toHexString(jSONArray.toString().hashCode()) + "_" + jSONArray.length();
    }

    private void writeStageEvent(OutputStream outputStream, String str, String str2, int i) {
        if (outputStream == null || str == null) {
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("stage", str);
            if (str2 != null) {
                jSONObject.put("label", str2);
            }
            if (i > 0) {
                jSONObject.put("hits", i);
            }
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private static void writeNoticeEvent(OutputStream outputStream, String str) {
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("notice", str);
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private static void writeReplaceClear(OutputStream outputStream) {
        if (outputStream == null) {
            return;
        }
        try {
            outputStream.write("data: {\"replace\":\"\"}\n\n".getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private void apiPcChat(Socket socket, String str) throws IOException {
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n".getBytes("UTF-8"));
        outputStream.flush();
        try {
            try {
                PcShell.chat(outputStream, str);
                socket.close();
            } catch (Throwable th) {
                socket.close();
            }
        } catch (Throwable th2) {
        }
    }

    private void apiPcJobImage(Socket socket, String str) throws IOException {
        PcShell.Binary binaryImageBytes = PcShell.imageBytes(queryParam(str, "id"), queryParam(str, "fmt"), queryParam(str, "w"));
        if (!binaryImageBytes.ok) {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("ok", false);
                jSONObject.put("error", binaryImageBytes.error == null ? "读取图片失败" : binaryImageBytes.error);
                jSONObject.put("kind", (binaryImageBytes.kind == null || binaryImageBytes.kind.length() == 0) ? "other" : binaryImageBytes.kind);
            } catch (Throwable th) {
            }
            apiJson(socket, 200, jSONObject.toString());
            return;
        }
        String strReplace = (binaryImageBytes.contentType == null ? "application/octet-stream" : binaryImageBytes.contentType).replace("\r", "").replace("\n", "");
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write(("HTTP/1.1 200 OK\r\nContent-Type: " + strReplace + "\r\nContent-Length: " + binaryImageBytes.bytes.length + "\r\nCache-Control: private, max-age=300\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
        outputStream.write(binaryImageBytes.bytes);
        outputStream.flush();
        socket.close();
    }

    private void apiKeepalive(Socket socket, String str) throws IOException {
        JSONObject jSONObject = new JSONObject();
        try {
            if (str == null) {
                str = "{}";
            }
            int iHold = new JSONObject(str).optBoolean("on", false) ? WorkbenchService.hold(this.appContext) : WorkbenchService.release(this.appContext);
            jSONObject.put("ok", true);
            jSONObject.put("held", iHold);
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("error", "保活请求失败：" + (th.getMessage() == null ? String.valueOf(th) : th.getMessage()));
                jSONObject.put("held", WorkbenchService.holdCount());
            } catch (Throwable th2) {
            }
        }
        apiJson(socket, 200, jSONObject.toString());
    }

    private void apiPcSaveImage(Socket socket, String str) throws IOException {
        try {
            if (str == null) {
                str = "{}";
            }
            JSONObject jSONObject = new JSONObject(str);
            String strOptString = jSONObject.optString("dataUrl", jSONObject.optString("base64", ""));
            int iIndexOf = strOptString.indexOf(44);
            if (strOptString.startsWith("data:") && iIndexOf > 0) {
                strOptString = strOptString.substring(iIndexOf + 1);
            }
            String strReplaceAll = strOptString.replaceAll("\\s", "");
            if (strReplaceAll.length() == 0) {
                apiJson(socket, VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":\"没有图片数据\"}");
                return;
            }
            if (strReplaceAll.length() > 25165824) {
                apiJson(socket, 413, "{\"ok\":false,\"error\":\"图片太大\"}");
                return;
            }
            boolean z = false;
            try {
                byte[] bArrDecode = Base64.decode(strReplaceAll, 0);
                if (bArrDecode != null && bArrDecode.length >= 8) {
                    if ((bArrDecode[0] & 255) == 137 && bArrDecode[1] == 80 && bArrDecode[2] == 78 && bArrDecode[3] == 71) {
                        z = true;
                    }
                    if (!z) {
                        apiJson(socket, 415, "{\"ok\":false,\"error\":\"只接受 PNG（当前 PC 返回的不是 PNG）\"}");
                        return;
                    }
                    ImageStore imageStore = imageStore();
                    String strSave = imageStore.save(bArrDecode, System.currentTimeMillis());
                    if (strSave == null) {
                        apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"写入相册失败（存储/权限）\"}");
                        return;
                    }
                    String str2 = imageStore.dirPath() + "/" + strSave;
                    scanMedia(str2);
                    JSONObject jSONObject2 = new JSONObject();
                    jSONObject2.put("ok", true);
                    jSONObject2.put("name", strSave);
                    jSONObject2.put("path", str2);
                    jSONObject2.put("bytes", bArrDecode.length);
                    apiJson(socket, 200, jSONObject2.toString());
                    return;
                }
                apiJson(socket, VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":\"图片数据为空\"}");
            } catch (Throwable th) {
                apiJson(socket, VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":\"base64 解码失败\"}");
            }
        } catch (Throwable th2) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"保存失败\"}");
        }
    }

    private void apiPcSessionCreate(Socket socket) throws IOException {
        JSONObject jSONObject = new JSONObject();
        try {
            JSONObject jSONObjectCreateSession = PcChat.createSession();
            String strOptString = jSONObjectCreateSession != null ? jSONObjectCreateSession.optString("id", "") : "";
            if (strOptString.length() == 0) {
                jSONObject.put("ok", false);
                jSONObject.put("error", "PC 不可用或没有返回会话 id");
            } else {
                jSONObject.put("ok", true);
                jSONObject.put("id", strOptString);
            }
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("error", "PC 不可用：" + String.valueOf(th));
            } catch (Throwable th2) {
            }
        }
        apiJson(socket, 200, jSONObject.toString());
    }

    private void apiPcSessionLast(Socket socket) throws IOException {
        JSONObject jSONObject = new JSONObject();
        try {
            JSONObject jSONObjectLastSession = PcChat.lastSession();
            if (jSONObjectLastSession == null) {
                jSONObject.put("ok", false);
                jSONObject.put("error", "PC 不可用或没有历史会话");
            } else {
                JSONArray jSONArrayOptJSONArray = jSONObjectLastSession.optJSONArray("messages");
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; jSONArrayOptJSONArray != null && i < jSONArrayOptJSONArray.length(); i++) {
                    JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject != null) {
                        String strOptString = jSONObjectOptJSONObject.optString("role", "");
                        if (CloudPayload.ROLE_USER.equals(strOptString) || CloudPayload.ROLE_ASSISTANT.equals(strOptString)) {
                            Object objOpt = jSONObjectOptJSONObject.opt("content");
                            JSONObject jSONObject2 = new JSONObject();
                            jSONObject2.put("role", strOptString);
                            if (objOpt instanceof JSONArray) {
                                if (((JSONArray) objOpt).length() != 0) {
                                    jSONObject2.put("content", objOpt);
                                    jSONArray.put(jSONObject2);
                                }
                            } else {
                                String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                                if (strOptString2.length() != 0) {
                                    jSONObject2.put("content", strOptString2);
                                    jSONArray.put(jSONObject2);
                                }
                            }
                        }
                    }
                }
                jSONObject.put("ok", true);
                jSONObject.put("id", jSONObjectLastSession.optString("id", ""));
                jSONObject.put("messages", jSONArray);
            }
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("error", "PC 不可用：" + String.valueOf(th));
            } catch (Throwable th2) {
            }
        }
        apiJson(socket, 200, jSONObject.toString());
    }

    private void serveSimple(OutputStream outputStream, Socket socket, JSONObject jSONObject, String str, boolean z, RequestLog.Entry entry, String str2, boolean z2, String str3) throws IOException {
        JSONArray jSONArrayOptJSONArray = jSONObject == null ? null : jSONObject.optJSONArray("messages");
        if (z && CloudChat.hasKey()) {
            writeEngineEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "DeepSeek 云端");
            writeStageEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "正在连接云端模型…", 0);
            String strServeCloud = serveCloud(outputStream, jSONObject, str, z2);
            if (strServeCloud == null) {
                entry.put("path", "simple_cloud");
                entry.flush();
                return;
            } else {
                writeReplaceClear(outputStream);
                writeNoticeEvent(outputStream, "云端没答上来（" + strServeCloud + "），换下一个引擎");
                entry.degradation("SIMPLE_CLOUD_FAILED", strServeCloud);
            }
        }
        if (!"local".equals(str2) && PcChat.load() != null) {
            writeReplaceClear(outputStream);
            writeEngineEvent(outputStream, "pc", "Qwen（PC）");
            writeStageEvent(outputStream, "pc", "正在问 PC 上的 Qwen…", 0);
            PcChat.Result resultChat = PcChat.chat(jSONArrayOptJSONArray, PC_SYSTEM_PROMPT, CloudPayload.DEFAULT_MAX_TOKENS, outputStream, str3);
            if ("cancelled".equals(resultChat.kind)) {
                entry.put("path", "simple_cancelled");
                entry.flush();
                return;
            } else {
                if (resultChat.ok) {
                    try {
                        outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                        outputStream.flush();
                    } catch (Throwable th) {
                    }
                    entry.put("path", "simple_pc");
                    entry.put("pc_ms", Long.valueOf(resultChat.elapsedMs));
                    entry.flush();
                    return;
                }
                writeReplaceClear(outputStream);
                writeNoticeEvent(outputStream, "PC 没答上来（" + resultChat.error + "），改用云端");
                entry.degradation("SIMPLE_PC_FALLBACK", resultChat.error);
            }
        }
        if (CloudChat.hasKey()) {
            writeReplaceClear(outputStream);
            writeEngineEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "DeepSeek 云端");
            writeStageEvent(outputStream, AnswerCache.Mode.ENGINE_CLOUD, "正在连接云端模型…", 0);
            String strServeCloud2 = serveCloud(outputStream, jSONObject, str, z2);
            if (strServeCloud2 == null) {
                entry.put("path", "simple_cloud");
                entry.flush();
                return;
            } else {
                writeReplaceClear(outputStream);
                writeNoticeEvent(outputStream, "云端也没答上来（" + strServeCloud2 + "），改用本机小模型");
                entry.degradation("SIMPLE_CLOUD_FALLBACK", strServeCloud2);
            }
        }
        writeReplaceClear(outputStream);
        writeEngineEvent(outputStream, "local", "本机 0.8B");
        writeStageEvent(outputStream, "generate", "正在用本机小模型回答…", 0);
        serveLocal(outputStream, socket, jSONObject, str, new IntentRouter.Routing(IntentRouter.INTENT_CHITCHAT, null, null, false, 1.0d, "纯模型对话"), entry);
    }

    private static void writeEngineEvent(OutputStream outputStream, String str, String str2) {
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("engine", str);
            if (str2 != null && str2.length() > 0) {
                jSONObject.put("model", str2);
            }
            outputStream.write(("data: " + jSONObject.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    /* JADX WARN: Code duplicated, block: B:210:0x0577 A[Catch: all -> 0x063c, TRY_ENTER, TRY_LEAVE, TryCatch #19 {all -> 0x063c, blocks: (B:216:0x05e7, B:223:0x0603, B:200:0x0549, B:210:0x0577), top: B:300:0x0549 }] */
    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r0v43, types: [com.local.workbench.core.LlmService] */
    /* JADX WARN: Type inference failed for: r14v10 */
    /* JADX WARN: Type inference failed for: r14v11 */
    /* JADX WARN: Type inference failed for: r14v12, types: [com.local.workbench.pipeline.RequestLog$Entry] */
    /* JADX WARN: Type inference failed for: r14v13 */
    /* JADX WARN: Type inference failed for: r14v18 */
    /* JADX WARN: Type inference failed for: r14v19, types: [com.local.workbench.pipeline.RequestLog$Entry] */
    /* JADX WARN: Type inference failed for: r14v20 */
    /* JADX WARN: Type inference failed for: r14v21, types: [com.local.workbench.pipeline.RequestLog$Entry] */
    /* JADX WARN: Type inference failed for: r14v22 */
    /* JADX WARN: Type inference failed for: r14v25 */
    /* JADX WARN: Type inference failed for: r14v26 */
    /* JADX WARN: Type inference failed for: r14v27 */
    /* JADX WARN: Type inference failed for: r14v28 */
    /* JADX WARN: Type inference failed for: r14v29 */
    /* JADX WARN: Type inference failed for: r14v8 */
    /* JADX WARN: Type inference failed for: r14v9, types: [int] */
    /* JADX WARN: Type inference failed for: r22v2 */
    /* JADX WARN: Type inference failed for: r27v0, types: [com.local.workbench.LocalServer] */
    /* JADX WARN: Type inference failed for: r3v6, types: [org.json.JSONObject] */
    /* JADX WARN: Type inference failed for: r5v11 */
    /* JADX WARN: Type inference failed for: r5v15 */
    /* JADX WARN: Type inference failed for: r5v30 */
    /* JADX WARN: Type inference failed for: r5v4, types: [org.json.JSONArray] */
    /* JADX WARN: Type inference failed for: r5v5 */
    /* JADX WARN: Type inference failed for: r5v6, types: [java.lang.String] */
    /* JADX WARN: Type inference failed for: r5v7 */
    private void serveLocal(final OutputStream outputStream, Socket socket, JSONObject jSONObject, String str, IntentRouter.Routing routing, RequestLog.Entry entry) throws IOException {
        EvidencePack evidencePack;
        EvidencePack evidencePackEmpty;
        RequestLog.Entry entry2;
        String strBuildSystemPrompt;
        String str2;
        int iPromptTokens;
        ?? r14;
        DeviceStatus.Snapshot snapshot;
        AnswerCache.Mode mode;
        boolean z;
        ?? r15;
        ?? r5;
        Object obj;
        Core core;
        EvidencePack evidencePack2;
        boolean z2;
        String str3;
        String str4;
        String str5;
        int size;
        EvidencePack evidencePackDeterministicNewsPack;
        boolean z3 = IntentRouter.INTENT_CHITCHAT.equals(routing.intent) || Grounding.isChitchat(str);
        if (!z3) {
            try {
                writeStageEvent(outputStream, "retrieve", "正在查阅本机资料…", 0);
            } catch (Throwable th) {
                writeErrEvent(outputStream, "请求解析失败");
                entry.degradation("RETRIEVAL_FAILED", String.valueOf(th));
                entry.flush();
                return;
            }
        }
        if (z3) {
            evidencePack = new EvidencePack(str, new ArrayList(), new EvidencePack.Stats(), "chat");
        } else {
            evidencePack = null;
        }
        if (!z3 && isNewsIntent(routing) && (evidencePackDeterministicNewsPack = deterministicNewsPack(str, routing)) != null) {
            evidencePack = evidencePackDeterministicNewsPack;
        }
        if (evidencePack != null) {
            evidencePackEmpty = evidencePack;
        } else {
            evidencePackEmpty = this.retrieval.retrieve(str, true);
        }
        if (!z3) {
            if (evidencePackEmpty != null) {
                try {
                    size = evidencePackEmpty.sources == null ? 0 : evidencePackEmpty.sources.size();
                } catch (Throwable th2) {
                    size = 0;
                }
            }
            writeStageEvent(outputStream, "retrieved", size > 0 ? "找到 " + size + " 条相关资料，正在思考…" : "本机资料里没找到相关依据…", size);
        }
        if (evidencePackEmpty == null) {
            evidencePackEmpty = EvidencePack.empty(str, new EvidencePack.Stats());
        }
        EvidencePack evidencePack3 = evidencePackEmpty;
        try {
            entry.retrieval(evidencePack3.sources == null ? 0 : evidencePack3.sources.size(), evidencePack3.mode);
        } catch (Throwable th3) {
        }
        evidencePack3.stats.routeLevel = routing.level;
        evidencePack3.stats.routeIntent = routing.intent;
        evidencePack3.stats.routeConfidence = routing.confidence;
        evidencePack3.stats.routeReason = routing.reason;
        evidencePack3.stats.routeTrace = routing.trace;
        try {
            evidencePack3.stats.timeScope = routing.timeScope == null ? "" : routing.timeScope;
        } catch (Throwable th4) {
        }
        try {
            evidencePack3.stats.localTotal = localTotalOf(evidencePack3);
        } catch (Throwable th5) {
        }
        if (!z3 && !evidencePack3.hasEvidence()) {
            evidencePack3.stats.answerTokenBudget = 0;
            evidencePack3.stats.promptChars = 0;
            evidencePack3.stats.estPromptTokens = 0;
            writeSourcesEvent(outputStream, evidencePack3);
            try {
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("t", AnswerPolicy.noEvidenceReply(str));
                outputStream.write(("data: " + jSONObject2.toString() + "\n\n").getBytes("UTF-8"));
                outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                outputStream.flush();
            } catch (Throwable th6) {
            }
            entry.degradation("NO_EVIDENCE", "检索到 0 条依据，按策略拒答（不加载模型）");
            entry.flush();
            return;
        }
        if (z3 || !KbExtractor.wantsExtraction(str) || !serveExtraction(outputStream, str, evidencePack3, entry)) {
            writeStageEvent(outputStream, "generate", "正在组织回答…", 0);
            new JSONArray();
            try {
                if (z3) {
                    strBuildSystemPrompt = PromptBuilder.buildChatSystemPrompt();
                } else {
                    strBuildSystemPrompt = PromptBuilder.buildSystemPrompt(evidencePack3);
                }
                String strTrimQuestion = trimQuestion(str);
                JSONArray jSONArrayDropCurrentQuestion = dropCurrentQuestion(PromptBuilder.trimHistory(jSONObject == null ? null : jSONObject.optJSONArray("messages")), strTrimQuestion);
                String strHistoryFingerprint = historyFingerprint(jSONArrayDropCurrentQuestion);
                try {
                    JSONArray jSONArrayWithQuestion = withQuestion(jSONArrayDropCurrentQuestion, strTrimQuestion);
                    int iAnswerTokenBudget = AnswerPolicy.answerTokenBudget(evidencePack3.evidenceChars(), strTrimQuestion.length());
                    float fTemperature = (float) AnswerPolicy.temperature(evidencePack3.mode);
                    int i = 3840 - iAnswerTokenBudget;
                    int iPromptTokens2 = PromptBuilder.promptTokens(strBuildSystemPrompt, jSONArrayDropCurrentQuestion, strTrimQuestion);
                    if (iPromptTokens2 > i) {
                        int iPromptTokens3 = i - PromptBuilder.promptTokens("", jSONArrayDropCurrentQuestion, strTrimQuestion);
                        if (iPromptTokens3 < 32) {
                            iPromptTokens3 = 32;
                        }
                        String strFitSystemPrompt = PromptBuilder.fitSystemPrompt(strBuildSystemPrompt, iPromptTokens3);
                        str2 = strFitSystemPrompt;
                        iPromptTokens = PromptBuilder.promptTokens(strFitSystemPrompt, jSONArrayDropCurrentQuestion, strTrimQuestion);
                    } else {
                        str2 = strBuildSystemPrompt;
                        iPromptTokens = iPromptTokens2;
                    }
                    if (iPromptTokens > i) {
                        jSONArrayDropCurrentQuestion = PromptBuilder.trimHistory(jSONArrayDropCurrentQuestion, 1);
                        iPromptTokens = PromptBuilder.promptTokens(str2, jSONArrayDropCurrentQuestion, strTrimQuestion);
                    }
                    if (iPromptTokens > i) {
                        jSONArrayDropCurrentQuestion = new JSONArray();
                        iPromptTokens = PromptBuilder.promptTokens(str2, jSONArrayDropCurrentQuestion, strTrimQuestion);
                    }
                    if (iPromptTokens <= i) {
                        r14 = iAnswerTokenBudget;
                    } else {
                        int i2 = 3840 - iPromptTokens;
                        r14 = i2 < 96 ? 96 : i2;
                    }
                    evidencePack3.stats.promptChars = str2.length() + historyChars(jSONArrayDropCurrentQuestion) + strTrimQuestion.length();
                    evidencePack3.stats.estPromptTokens = iPromptTokens;
                    evidencePack3.stats.answerTokenBudget = r14;
                    JSONObject jSONObject3 = new JSONObject();
                    jSONObject3.put("messages", jSONArrayWithQuestion);
                    buildPromptWithSystem(jSONObject3, str2);
                    writeSourcesEvent(outputStream, evidencePack3);
                    AnswerCache.Mode modeWithVariant = AnswerCache.Mode.local(false, false).withVariant(evidenceSignature(evidencePack3) + "|" + strHistoryFingerprint);
                    AnswerCache.Entry entry3 = ANSWER_CACHE.get(str, modeWithVariant);
                    if (entry3 != null) {
                        writeNoticeEvent(outputStream, "复用 " + Math.max(0L, (System.currentTimeMillis() - entry3.createdAt) / PluginHost.DEFAULT_FUSE_RESET_MS) + " 分钟前的回答（本机资料没变，未重新生成）");
                        try {
                            JSONObject jSONObject4 = new JSONObject();
                            jSONObject4.put("t", entry3.answer);
                            outputStream.write(("data: " + jSONObject4.toString() + "\n\n").getBytes("UTF-8"));
                            outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                            outputStream.flush();
                        } catch (Throwable th7) {
                        }
                        entry.put("cache_hit", Boolean.TRUE);
                        entry.flush();
                        return;
                    }
                    ?? r6 = jSONArrayWithQuestion;
                    if (!llmFileReady() && !ModelManager.ready()) {
                        writeErrEvent(outputStream, "model_missing");
                        entry.degradation("MODEL_MISSING", "本机模型文件不在");
                        entry.flush();
                        return;
                    }
                    try {
                        snapshot = DeviceStatus.snapshot(this.appContext);
                    } catch (Throwable th8) {
                        snapshot = null;
                    }
                    try {
                        try {
                            if (snapshot != null) {
                                mode = modeWithVariant;
                                z = snapshot.degraded;
                                if (!z && !llmFileReady() && !ModelManager.ready()) {
                                    String str6 = (snapshot.reason == null || snapshot.reason.indexOf("thermal") < 0) ? "手机电量偏低" : "手机正在发热";
                                    writeNoticeEvent(outputStream, str6 + "，本轮先不加载本地模型");
                                    try {
                                        JSONObject jSONObject5 = new JSONObject();
                                        jSONObject5.put("t", "现在" + str6 + "，这一轮我先不加载本地模型（省电降温，也免得越用越卡）。等凉一点或接上电源再问，我会立刻回答；如果设置了云端 Key，你也可以自己打开「深度思考」交给云端。");
                                        outputStream.write(("data: " + jSONObject5.toString() + "\n\n").getBytes("UTF-8"));
                                        outputStream.write("data: {\"done\":true}\n\n".getBytes("UTF-8"));
                                        outputStream.flush();
                                    } catch (Throwable th9) {
                                    }
                                    entry.degradation("DEVICE_DEGRADED", str6);
                                    entry.flush();
                                    return;
                                }
                                final StringBuilder sb = new StringBuilder();
                                long jCurrentTimeMillis = System.currentTimeMillis();
                                core = Core.get();
                                if (core != null || core.llm() == null) {
                                    writeErrEvent(outputStream, "模型还没准备好");
                                    entry.degradation("LLM_NOT_READY", "核心模型服务还没起来");
                                    entry.flush();
                                    return;
                                }
                                ?? jSONObject6 = new JSONObject();
                                jSONObject6.put("maxTokens", r14);
                                ?? r22 = r14;
                                jSONObject6.put("temperature", fTemperature);
                                jSONObject6.put("system", str2);
                                JSONObject jSONObjectChatStream = core.llm().chatStream(r6, jSONObject6, new NativeLlama.TokenCallback() { // from class: com.local.workbench.LocalServer.8
                                    @Override // com.local.workbench.NativeLlama.TokenCallback
                                    public void onToken(String str7) {
                                        if (str7 == null) {
                                            return;
                                        }
                                        sb.append(str7);
                                        try {
                                            JSONObject jSONObject7 = new JSONObject();
                                            jSONObject7.put("t", str7);
                                            outputStream.write(("data: " + jSONObject7.toString() + "\n\n").getBytes("UTF-8"));
                                            outputStream.flush();
                                        } catch (Throwable th10) {
                                        }
                                    }
                                });
                                entry.generation(System.currentTimeMillis() - jCurrentTimeMillis);
                                String strOptString = jSONObjectChatStream == null ? "E_INTERNAL" : jSONObjectChatStream.optString("code", "");
                                if (strOptString.length() > 0) {
                                    String strOptString2 = jSONObjectChatStream.optString("message", "生成失败");
                                    try {
                                        JSONObject jSONObject7 = new JSONObject();
                                        jSONObject7.put("error", strOptString2);
                                        outputStream.write(("data: " + jSONObject7.toString() + "\n\n").getBytes("UTF-8"));
                                        outputStream.flush();
                                    } catch (Throwable th10) {
                                    }
                                    entry.degradation("GENERATION_FAILED", strOptString + " " + strOptString2);
                                    entry.flush();
                                    return;
                                }
                                if (sb.toString().trim().length() != 0) {
                                    evidencePack2 = evidencePack3;
                                } else {
                                    try {
                                        JSONObject jSONObject8 = new JSONObject();
                                        evidencePack2 = evidencePack3;
                                        try {
                                            jSONObject8.put("t", AnswerPolicy.emptyOutputReply(str, evidencePack2.mode));
                                            outputStream.write(("data: " + jSONObject8.toString() + "\n\n").getBytes("UTF-8"));
                                            outputStream.flush();
                                        } catch (Throwable th11) {
                                        }
                                    } catch (Throwable th12) {
                                        evidencePack2 = evidencePack3;
                                    }
                                    entry.degradation("EMPTY_OUTPUT", "模型一个 token 都没吐出来");
                                }
                                String string = sb.toString();
                                AnswerConsistency.Verdict verdictCheck = AnswerConsistency.check(string, evidencePack2);
                                GroundingAudit.Verdict verdictVerify = GroundingAudit.verify(string, evidencePack2);
                                if (verdictCheck.ok && verdictVerify.ok) {
                                    str4 = "data: {\"done\":true}\n\n";
                                    r14 = entry;
                                    str3 = "UTF-8";
                                    z2 = false;
                                } else {
                                    try {
                                        Log.w(TAG, "答案校验不通过：" + verdictCheck.code + " " + verdictCheck.reason + " / " + verdictVerify.code + " " + verdictVerify.reason);
                                        r14 = entry;
                                        z2 = false;
                                        str3 = "UTF-8";
                                        str4 = "data: {\"done\":true}\n\n";
                                        try {
                                            String strRetryStrict = retryStrict(str, r6, str2, evidencePack2, r22 == true ? 1 : 0, fTemperature, true);
                                            verdictCheck = AnswerConsistency.check(strRetryStrict, evidencePack2);
                                            verdictVerify = GroundingAudit.verify(strRetryStrict, evidencePack2);
                                            if (strRetryStrict == null) {
                                                String strExtractiveFallback = GroundingAudit.extractiveFallback(evidencePack2);
                                                writeNoticeEvent(outputStream, "本机模型的回答里有本机资料里没有的词，下面直接摘录资料原文");
                                                r14.degradation("HALLUCINATION_EXTRACTIVE", verdictCheck.code + "+" + verdictVerify.code + " → " + verdictVerify.code);
                                                str5 = strExtractiveFallback;
                                                verdictCheck = verdictCheck;
                                                verdictVerify = verdictVerify;
                                                z2 = true;
                                            } else {
                                                try {
                                                    if (strRetryStrict.trim().length() > 0 && verdictCheck.ok && verdictVerify.ok) {
                                                        r14.put("consistency_retry", Boolean.TRUE);
                                                        str5 = strRetryStrict;
                                                    } else {
                                                        String strExtractiveFallback2 = GroundingAudit.extractiveFallback(evidencePack2);
                                                        writeNoticeEvent(outputStream, "本机模型的回答里有本机资料里没有的词，下面直接摘录资料原文");
                                                        r14.degradation("HALLUCINATION_EXTRACTIVE", verdictCheck.code + "+" + verdictVerify.code + " → " + verdictVerify.code);
                                                        str5 = strExtractiveFallback2;
                                                        verdictCheck = verdictCheck;
                                                        verdictVerify = verdictVerify;
                                                        z2 = true;
                                                    }
                                                } catch (Throwable th13) {
                                                    obj = th13;
                                                    r5 = str3;
                                                    r15 = r14;
                                                    try {
                                                        outputStream.write("data: {\"error\":\"生成失败\"}\n\n".getBytes((String) r5));
                                                        outputStream.flush();
                                                    } catch (Throwable th14) {
                                                    }
                                                    r15.degradation("GENERATION_EXCEPTION", String.valueOf(obj));
                                                    entry.flush();
                                                    return;
                                                }
                                            }
                                            try {
                                                JSONObject jSONObject9 = new JSONObject();
                                                jSONObject9.put("replace", str5);
                                                outputStream.write(("data: " + jSONObject9.toString() + "\n\n").getBytes(str3));
                                                outputStream.flush();
                                            } catch (Throwable th15) {
                                            }
                                            string = str5;
                                            r14 = r14;
                                        } catch (Throwable th16) {
                                            th = th16;
                                            r6 = str3;
                                            obj = th;
                                            r5 = r6;
                                            r15 = r14;
                                            outputStream.write("data: {\"error\":\"生成失败\"}\n\n".getBytes((String) r5));
                                            outputStream.flush();
                                            r15.degradation("GENERATION_EXCEPTION", String.valueOf(obj));
                                            entry.flush();
                                            return;
                                        }
                                    } catch (Throwable th17) {
                                        th = th17;
                                        r14 = entry;
                                        r6 = "UTF-8";
                                        obj = th;
                                        r5 = r6;
                                        r15 = r14;
                                        outputStream.write("data: {\"error\":\"生成失败\"}\n\n".getBytes((String) r5));
                                        outputStream.flush();
                                        r15.degradation("GENERATION_EXCEPTION", String.valueOf(obj));
                                        entry.flush();
                                        return;
                                    }
                                }
                                r14.consistency(verdictCheck.code, verdictCheck.ok);
                                r14.put("grounding_audit_code", verdictVerify.code);
                                r14.put("answer_mode", z2 ? "extractive" : "model");
                                outputStream.write(str4.getBytes(str3));
                                outputStream.flush();
                                try {
                                    if (string.trim().length() > 0 && AnswerConsistency.check(string, evidencePack2).ok) {
                                        try {
                                            ANSWER_CACHE.putEvidence(str, mode, string, evidencePack2.sources);
                                        } catch (Throwable th18) {
                                        }
                                    }
                                } catch (Throwable th19) {
                                }
                                entry.flush();
                                return;
                            }
                            mode = modeWithVariant;
                            if (core != null) {
                            }
                            writeErrEvent(outputStream, "模型还没准备好");
                            entry.degradation("LLM_NOT_READY", "核心模型服务还没起来");
                            entry.flush();
                            return;
                        } catch (Throwable th20) {
                            th = th20;
                        }
                        core = Core.get();
                    } catch (Throwable th21) {
                        th = th21;
                        r14 = entry;
                    }
                    if (!z) {
                    }
                    final StringBuilder sb2 = new StringBuilder();
                    long jCurrentTimeMillis2 = System.currentTimeMillis();
                } catch (Throwable th22) {
                    th = th22;
                    entry2 = entry;
                    writeErrEvent(outputStream, "请求解析失败");
                    entry2.degradation("PROMPT_BUILD_FAILED", String.valueOf(th));
                    entry.flush();
                }
            } catch (Throwable th23) {
                th = th23;
                entry2 = entry;
            }
        } else {
            entry.put("path", "extract");
            entry.flush();
        }
    }

    private static int localTotalOf(EvidencePack evidencePack) {
        if (evidencePack == null || !evidencePack.hasEvidence()) {
            return 0;
        }
        boolean z = false;
        boolean z2 = false;
        for (int i = 0; i < evidencePack.sources.size(); i++) {
            Evidence evidence = evidencePack.sources.get(i);
            if (evidence != null) {
                if ("news".equals(evidence.kind)) {
                    z = true;
                } else if ("note".equals(evidence.kind)) {
                    z2 = true;
                }
            }
        }
        if (z) {
            return Grounding.newsArticleTotal();
        }
        if (z2) {
            return Grounding.knowledgeDocTotal();
        }
        return 0;
    }

    private static void writeSourcesEvent(OutputStream outputStream, EvidencePack evidencePack) {
        JSONObject eventJson;
        try {
            if (evidencePack == null) {
                eventJson = new EvidencePack("", new ArrayList(), new EvidencePack.Stats(), "grounded").toEventJson();
            } else {
                JSONObject eventJson2 = evidencePack.toEventJson();
                if ("chat".equals(evidencePack.mode)) {
                    eventJson2.remove("noEvidence");
                }
                eventJson = eventJson2;
            }
            outputStream.write(("data: " + eventJson.toString() + "\n\n").getBytes("UTF-8"));
            outputStream.flush();
        } catch (Throwable th) {
        }
    }

    private static String trimQuestion(String str) {
        if (str == null) {
            return "";
        }
        String strTrim = str.replaceAll("\\s+", " ").trim();
        if (strTrim.length() > 300) {
            return strTrim.substring(0, 299) + "…";
        }
        return strTrim;
    }

    private static JSONArray dropCurrentQuestion(JSONArray jSONArray, String str) {
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray == null) {
            return jSONArray2;
        }
        for (int i = 0; i < jSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null) {
                String strOptString = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                if (!CloudPayload.ROLE_USER.equals(strOptString) || str.length() <= 0 || !str.equals(strOptString2)) {
                    jSONArray2.put(jSONObjectOptJSONObject);
                }
            }
        }
        return jSONArray2;
    }

    private static JSONArray withQuestion(JSONArray jSONArray, String str) {
        JSONArray jSONArray2 = new JSONArray();
        if (jSONArray != null) {
            for (int i = 0; i < jSONArray.length(); i++) {
                jSONArray2.put(jSONArray.optJSONObject(i));
            }
        }
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("role", CloudPayload.ROLE_USER);
            if (str == null) {
                str = "";
            }
            jSONObject.put("content", str);
            jSONArray2.put(jSONObject);
        } catch (Throwable th) {
        }
        return jSONArray2;
    }

    private static int historyChars(JSONArray jSONArray) {
        String strOptString;
        if (jSONArray == null) {
            return 0;
        }
        int length = 0;
        for (int i = 0; i < jSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject != null && (strOptString = jSONObjectOptJSONObject.optString("content", "")) != null) {
                length += strOptString.length();
            }
        }
        return length;
    }

    private String buildCloudBody(String str) throws Exception {
        JSONArray jSONArrayOptJSONArray = new JSONObject(str).optJSONArray("messages");
        JSONArray jSONArray = new JSONArray();
        if (jSONArrayOptJSONArray != null) {
            for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                JSONObject jSONObject = jSONArrayOptJSONArray.getJSONObject(i);
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("role", jSONObject.optString("role", CloudPayload.ROLE_USER));
                jSONObject2.put("content", jSONObject.optString("content", ""));
                jSONArray.put(jSONObject2);
            }
        }
        JSONObject jSONObject3 = new JSONObject();
        jSONObject3.put("model", CloudPayload.DEFAULT_MODEL);
        jSONObject3.put("max_tokens", CloudPayload.DEFAULT_MAX_TOKENS);
        jSONObject3.put("stream", true);
        jSONObject3.put("system", SYSTEM_PROMPT);
        jSONObject3.put("messages", jSONArray);
        JSONObject jSONObject4 = new JSONObject();
        jSONObject4.put("type", "enabled");
        jSONObject3.put("thinking", jSONObject4);
        return jSONObject3.toString();
    }

    private static final class SseRelay extends OutputStream {
        private final StringBuilder buf = new StringBuilder();
        private final OutputStream client;

        SseRelay(OutputStream outputStream) {
            this.client = outputStream;
        }

        @Override // java.io.OutputStream
        public void write(int i) throws IOException {
            write(new byte[]{(byte) i}, 0, 1);
        }

        @Override // java.io.OutputStream
        public void write(byte[] bArr, int i, int i2) throws IOException {
            this.buf.append(new String(bArr, i, i2, "UTF-8"));
            while (true) {
                int iIndexOf = this.buf.indexOf("\n\n");
                if (iIndexOf >= 0) {
                    String strSubstring = this.buf.substring(0, iIndexOf);
                    this.buf.delete(0, iIndexOf + 2);
                    handle(strSubstring);
                } else {
                    return;
                }
            }
        }

        private void handle(String str) throws IOException {
            JSONObject jSONObjectOptJSONObject;
            for (String str2 : str.split("\n")) {
                if (str2.startsWith("data:")) {
                    String strTrim = str2.substring(5).trim();
                    if (!strTrim.isEmpty() && !strTrim.equals("[DONE]")) {
                        try {
                            JSONObject jSONObject = new JSONObject(strTrim);
                            if ("content_block_delta".equals(jSONObject.optString("type", "")) && (jSONObjectOptJSONObject = jSONObject.optJSONObject("delta")) != null && "text_delta".equals(jSONObjectOptJSONObject.optString("type"))) {
                                JSONObject jSONObject2 = new JSONObject();
                                jSONObject2.put("t", jSONObjectOptJSONObject.optString("text", ""));
                                this.client.write(("data: " + jSONObject2.toString() + "\n\n").getBytes("UTF-8"));
                                this.client.flush();
                            }
                        } catch (Throwable th) {
                        }
                    }
                }
            }
        }
    }

    private boolean llmFileReady() {
        try {
            Core core = Core.get();
            return (core == null || core.llm() == null || !core.llm().fileReady()) ? false : true;
        } catch (Throwable th) {
            return false;
        }
    }

    private String genOnce(String str, String str2, int i, float f) {
        String strOptString;
        try {
            Core core = Core.get();
            if (core != null && core.llm() != null) {
                JSONArray jSONArray = new JSONArray();
                JSONObject jSONObject = new JSONObject();
                jSONObject.put("role", CloudPayload.ROLE_USER);
                jSONObject.put("content", str);
                jSONArray.put(jSONObject);
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("maxTokens", i);
                jSONObject2.put("temperature", f);
                jSONObject2.put("system", str2);
                JSONObject jSONObjectChat = core.llm().chat(jSONArray, jSONObject2);
                if (jSONObjectChat != null && (strOptString = jSONObjectChat.optString("text", "")) != null) {
                    return strOptString.trim();
                }
                return "";
            }
            return "";
        } catch (Throwable th) {
            return "";
        }
    }

    private String rewriteQuery(String str) {
        if (str == null || str.trim().isEmpty()) {
            return "";
        }
        String strGenOnce = genOnce(str, "把用户的问题改写成适合中文语义检索的关键词，只输出一行关键词，用空格分隔，不要解释、不要标点。", 48, 0.2f);
        int iIndexOf = strGenOnce.indexOf(10);
        if (iIndexOf >= 0) {
            strGenOnce = strGenOnce.substring(0, iIndexOf);
        }
        String strTrim = strGenOnce.replaceAll("[。！？!?,，：:；;、\"「」（）()]", " ").trim();
        if (strTrim.length() > 60) {
            return strTrim.substring(0, 60);
        }
        return strTrim;
    }

    private static String lastUserText(JSONObject jSONObject) {
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("messages");
        if (jSONArrayOptJSONArray == null) {
            return "";
        }
        for (int length = jSONArrayOptJSONArray.length() - 1; length >= 0; length--) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(length);
            if (jSONObjectOptJSONObject != null && CloudPayload.ROLE_USER.equals(jSONObjectOptJSONObject.optString("role"))) {
                return jSONObjectOptJSONObject.optString("content", "");
            }
        }
        return "";
    }

    private String buildPromptWithSystem(JSONObject jSONObject, String str) throws Exception {
        StringBuilder sb = new StringBuilder();
        sb.append("<|im_start|>system\n").append(str).append("<|im_end|>\n");
        JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("messages");
        if (jSONArrayOptJSONArray != null) {
            for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                JSONObject jSONObject2 = jSONArrayOptJSONArray.getJSONObject(i);
                String strOptString = jSONObject2.optString("role", CloudPayload.ROLE_USER);
                String strOptString2 = jSONObject2.optString("content", "");
                if (!strOptString2.isEmpty()) {
                    if (CloudPayload.ROLE_ASSISTANT.equals(strOptString)) {
                        sb.append("<|im_start|>assistant\n").append(strOptString2).append("<|im_end|>\n");
                    } else {
                        sb.append("<|im_start|>user\n").append(strOptString2).append("<|im_end|>\n");
                    }
                }
            }
        }
        sb.append("<|im_start|>assistant\n<think>\n\n</think>\n\n");
        return sb.toString();
    }

    private void serveAsset(Socket socket, String str) throws IOException {
        StringBuilder sb;
        StringBuilder sbAppend;
        String str2;
        if (str.equals("/")) {
            str = "/index.html";
        }
        boolean zStartsWith = str.startsWith("/modules/");
        if (zStartsWith) {
            sb = new StringBuilder();
            sbAppend = sb.append(ModuleRegistry.ASSETS_DIR).append(str.substring("/modules".length()));
        } else {
            sb = new StringBuilder();
            sbAppend = sb.append("ui").append(str);
        }
        String string = sbAppend.toString();
        byte[] asset = null;
        byte[] devModuleFile = (zStartsWith && isDevModule(str)) ? readDevModuleFile(str) : null;
        if (devModuleFile == null) {
            try {
                asset = readAsset(string);
            } catch (IOException e) {
            }
        } else {
            asset = devModuleFile;
        }
        if (asset == null && zStartsWith) {
            asset = readDevModuleFile(str);
        }
        if (asset == null) {
            if (!zStartsWith && !str.equals("/index.html")) {
                serveAsset(socket, "/index.html");
                return;
            } else {
                apiJson(socket, 404, "{\"error\":\"not found\"}");
                return;
            }
        }
        String str3 = MIME.containsKey(ext(str)) ? MIME.get(ext(str)) : "application/octet-stream";
        if (!str3.startsWith("text/html")) {
            str2 = "";
        } else {
            str2 = "Set-Cookie: wb_legacy=" + this.legacyToken + "; Path=/; HttpOnly; SameSite=Strict\r\n";
        }
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write(("HTTP/1.1 200 OK\r\nContent-Type: " + str3 + "\r\nContent-Length: " + asset.length + "\r\nCache-Control: no-cache\r\n" + str2 + "\r\n").getBytes("UTF-8"));
        outputStream.write(asset);
        outputStream.flush();
        socket.close();
    }

    private byte[] readAsset(String str) throws IOException {
        InputStream inputStreamOpen = this.assets.open(str);
        try {
            ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
            byte[] bArr = new byte[8192];
            while (true) {
                int i = inputStreamOpen.read(bArr);
                if (i <= 0) {
                    break;
                }
                byteArrayOutputStream.write(bArr, 0, i);
            }
            return byteArrayOutputStream.toByteArray();
        } finally {
            try {
                inputStreamOpen.close();
            } catch (Throwable th) {
            }
        }
    }

    private boolean isDevModule(String str) {
        ModuleRegistry.Manifest manifest;
        try {
            String strSubstring = str.substring("/modules/".length());
            int iIndexOf = strSubstring.indexOf(47);
            if (iIndexOf > 0) {
                strSubstring = strSubstring.substring(0, iIndexOf);
            }
            Core core = Core.get();
            return (core == null || core.modules() == null || (manifest = core.modules().get(strSubstring)) == null || !ModuleRegistry.SOURCE_DEV.equals(manifest.source)) ? false : true;
        } catch (Throwable th) {
            return false;
        }
    }

    private byte[] readDevModuleFile(String str) {
        File fileFindSourceFile;
        try {
            String strSubstring = str.substring("/modules/".length());
            int iIndexOf = strSubstring.indexOf(47);
            if (iIndexOf > 0 && iIndexOf < strSubstring.length() - 1) {
                String strSubstring2 = strSubstring.substring(0, iIndexOf);
                String strSubstring3 = strSubstring.substring(iIndexOf + 1);
                Core core = Core.get();
                if (core != null && core.modules() != null && (fileFindSourceFile = core.modules().findSourceFile(strSubstring2, strSubstring3)) != null && fileFindSourceFile.isFile()) {
                    FileInputStream fileInputStream = new FileInputStream(fileFindSourceFile);
                    try {
                        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                        byte[] bArr = new byte[8192];
                        while (true) {
                            int i = fileInputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr, 0, i);
                        }
                        return byteArrayOutputStream.toByteArray();
                    } finally {
                        try {
                            fileInputStream.close();
                        } catch (Throwable th) {
                        }
                    }
                }
                return null;
            }
            return null;
        } catch (Throwable th2) {
            return null;
        }
    }

    private static String ext(String str) {
        int iLastIndexOf = str.lastIndexOf(46);
        return iLastIndexOf >= 0 ? str.substring(iLastIndexOf).toLowerCase() : "";
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void scanMedia(String str) {
        if (str == null || str.length() == 0) {
            return;
        }
        try {
            MediaScannerConnection.scanFile(this.appContext, new String[]{str}, new String[]{str.toLowerCase().endsWith(".png") ? "image/png" : "image/jpeg"}, null);
        } catch (Throwable th) {
        }
    }

    private void scanExistingImages() {
        try {
            new Thread(new Runnable() { // from class: com.local.workbench.LocalServer.9
                @Override // java.lang.Runnable
                public void run() {
                    String[] list;
                    try {
                        String strDirPath = LocalServer.this.imageStore().dirPath();
                        if (strDirPath == null || strDirPath.length() == 0 || (list = new File(strDirPath).list()) == null) {
                            return;
                        }
                        int i = 0;
                        for (int i2 = 0; i2 < list.length && i < 200; i2++) {
                            if (list[i2].toLowerCase().endsWith(".png")) {
                                LocalServer.this.scanMedia(strDirPath + "/" + list[i2]);
                                i++;
                            }
                        }
                    } catch (Throwable th) {
                    }
                }
            }, "wb-media-scan").start();
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public ImageStore imageStore() {
        return ImageStore.open(this.appContext.getFilesDir());
    }

    private void apiImageGenConfig(Socket socket) throws IOException {
        try {
            JSONObject safeJson = ImageGenConfig.load(this.appContext.getFilesDir()).toSafeJson();
            safeJson.put("ok", true);
            safeJson.put("store", imageStore().stats());
            apiJson(socket, 200, safeJson.toString());
        } catch (Throwable th) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"读取生图配置失败\"}");
        }
    }

    private void apiImageGenSaveConfig(Socket socket, String str) throws IOException {
        try {
            if (str == null) {
                str = "{}";
            }
            JSONObject jSONObject = new JSONObject(str);
            ImageGenConfig imageGenConfigLoad = ImageGenConfig.load(this.appContext.getFilesDir());
            String strTrim = "";
            if (jSONObject.has("endpoint")) {
                imageGenConfigLoad.endpoint = jSONObject.optString("endpoint", "").trim();
            }
            if (jSONObject.has("apiKey")) {
                imageGenConfigLoad.apiKey = jSONObject.optString("apiKey", "");
            }
            if (jSONObject.has("model")) {
                imageGenConfigLoad.model = jSONObject.optString("model", imageGenConfigLoad.model);
            }
            if (jSONObject.has("width")) {
                imageGenConfigLoad.width = jSONObject.optInt("width", imageGenConfigLoad.width);
            }
            if (jSONObject.has("height")) {
                imageGenConfigLoad.height = jSONObject.optInt("height", imageGenConfigLoad.height);
            }
            if (jSONObject.has("steps")) {
                imageGenConfigLoad.steps = jSONObject.optInt("steps", imageGenConfigLoad.steps);
            }
            if (jSONObject.has("mode")) {
                String strOptString = jSONObject.optString("mode", PcPrefs.AUTO);
                if ("local".equals(strOptString) || "remote".equals(strOptString) || PcPrefs.AUTO.equals(strOptString)) {
                    imageGenConfigLoad.mode = strOptString;
                }
            }
            if (imageGenConfigLoad.endpoint != null) {
                strTrim = imageGenConfigLoad.endpoint.trim();
            }
            if (strTrim.length() > 0 && !strTrim.startsWith("http://") && !strTrim.startsWith("https://")) {
                apiJson(socket, VectorStore.CHUNK_TARGET, "{\"ok\":false,\"error\":\"服务地址必须以 http:// 或 https:// 开头\"}");
                return;
            }
            if (imageGenConfigLoad.width < 64 || imageGenConfigLoad.width > 2048) {
                imageGenConfigLoad.width = 1024;
            }
            if (imageGenConfigLoad.height < 64 || imageGenConfigLoad.height > 2048) {
                imageGenConfigLoad.height = 1024;
            }
            if (imageGenConfigLoad.steps < 1 || imageGenConfigLoad.steps > 100) {
                imageGenConfigLoad.steps = 50;
            }
            boolean zSave = imageGenConfigLoad.save(this.appContext.getFilesDir());
            JSONObject safeJson = imageGenConfigLoad.toSafeJson();
            safeJson.put("ok", zSave);
            apiJson(socket, zSave ? 200 : 500, safeJson.toString());
        } catch (Throwable th) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"保存生图配置失败\"}");
        }
    }

    private void apiImageGenGenerate(Socket socket, String str) throws IOException {
        ImageGenClient.Result resultGenerate;
        String str2 = "local";
        try {
            if (str == null) {
                str = "{}";
            }
            JSONObject jSONObject = new JSONObject(str);
            String strOptString = jSONObject.optString("prompt", "");
            ImageGenConfig imageGenConfigLoad = ImageGenConfig.load(this.appContext.getFilesDir());
            int iOptInt = jSONObject.optInt("width", imageGenConfigLoad.width);
            int iOptInt2 = jSONObject.optInt("height", imageGenConfigLoad.height);
            int iOptInt3 = jSONObject.optInt("steps", imageGenConfigLoad.steps);
            String strOptString2 = jSONObject.optString("mode", imageGenConfigLoad.mode);
            if (strOptString2 == null || strOptString2.length() == 0) {
                strOptString2 = PcPrefs.AUTO;
            }
            if ("local".equals(strOptString2) || (PcPrefs.AUTO.equals(strOptString2) && SdEngine.ready())) {
                SdEngine.Result resultGenerate2 = SdEngine.generate(strOptString, iOptInt, iOptInt2, iOptInt3, 3.0f, 0L);
                resultGenerate = new ImageGenClient.Result();
                resultGenerate.ok = resultGenerate2.ok;
                resultGenerate.png = resultGenerate2.png;
                resultGenerate.message = resultGenerate2.message;
                resultGenerate.elapsedMs = resultGenerate2.elapsedMs;
            } else {
                str2 = "remote";
                resultGenerate = ImageGenClient.generate(imageGenConfigLoad, strOptString, iOptInt, iOptInt2, iOptInt3);
            }
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", resultGenerate.ok);
            jSONObject2.put("elapsedMs", resultGenerate.elapsedMs);
            if (resultGenerate.ok) {
                ImageStore imageStore = imageStore();
                String strSave = imageStore.save(resultGenerate.png, System.currentTimeMillis());
                if (strSave != null) {
                    scanMedia(imageStore.dirPath() + "/" + strSave);
                }
                imageStore.prune();
                if (strSave == null) {
                    jSONObject2.put("ok", false);
                    jSONObject2.put("error", "图片存不下来（相册目录不可写）");
                } else {
                    jSONObject2.put("name", strSave);
                    jSONObject2.put("via", str2);
                    jSONObject2.put(MagnetPlayerActivity.EXTRA_URL, "/api/imagegen/file?name=" + strSave);
                    jSONObject2.put("bytes", resultGenerate.png.length);
                }
            } else {
                jSONObject2.put("error", resultGenerate.message);
            }
            apiJson(socket, 200, jSONObject2.toString());
        } catch (Throwable th) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"生成失败：" + String.valueOf(th).replace("\"", "'") + "\"}");
        }
    }

    private void apiImageGenList(Socket socket, String str) throws IOException {
        int i;
        try {
            String strQueryParam = queryParam(str, "limit");
            if (strQueryParam != null) {
                try {
                    i = Integer.parseInt(strQueryParam);
                } catch (Throwable th) {
                    i = 24;
                }
            } else {
                i = 24;
            }
            ImageStore imageStore = imageStore();
            List<JSONObject> listRecent = imageStore.recent(i);
            JSONArray jSONArray = new JSONArray();
            for (JSONObject jSONObject : listRecent) {
                jSONObject.put(MagnetPlayerActivity.EXTRA_URL, "/api/imagegen/file?name=" + jSONObject.optString("name", ""));
                jSONArray.put(jSONObject);
            }
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("ok", true);
            jSONObject2.put("count", jSONArray.length());
            jSONObject2.put("items", jSONArray);
            jSONObject2.put("store", imageStore.stats());
            apiJson(socket, 200, jSONObject2.toString());
        } catch (Throwable th2) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"读取图片列表失败\"}");
        }
    }

    private void apiImageGenEngine(Socket socket) throws IOException {
        try {
            JSONObject jSONObjectStatus = SdEngine.status();
            jSONObjectStatus.put("ok", true);
            apiJson(socket, 200, jSONObjectStatus.toString());
        } catch (Throwable th) {
            apiJson(socket, Diagnostics.MAX_LIMIT, "{\"ok\":false,\"error\":\"读取本机引擎状态失败\"}");
        }
    }

    private void serveImageFile(Socket socket, String str) throws IOException {
        byte[] bArr = imageStore().read(queryParam(str, "name"));
        if (bArr == null) {
            apiJson(socket, 404, "{\"ok\":false,\"error\":\"没有这张图\"}");
            return;
        }
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write(("HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: " + bArr.length + "\r\nCache-Control: max-age=3600\r\n\r\n").getBytes("UTF-8"));
        outputStream.write(bArr);
        outputStream.flush();
        socket.close();
    }

    private void apiJson(Socket socket, int i, String str) throws IOException {
        apiJson(socket, i, reason(i), str);
    }

    private void apiJson(Socket socket, int i, String str, String str2) throws IOException {
        byte[] bytes = str2.getBytes("UTF-8");
        if (str == null || str.length() == 0) {
            str = reason(i);
        }
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write(("HTTP/1.1 " + i + " " + str + "\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: " + bytes.length + "\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
        outputStream.write(bytes);
        outputStream.flush();
        socket.close();
    }

    private static String reason(int i) {
        switch (i) {
            case 200:
                return "OK";
            case 201:
                return "Created";
            case 204:
                return "No Content";
            case VectorStore.CHUNK_TARGET /* 400 */:
                return "Bad Request";
            case 403:
                return "Forbidden";
            case 404:
                return "Not Found";
            case 409:
                return "Conflict";
            case 413:
                return "Payload Too Large";
            case 429:
                return "Too Many Requests";
            case Diagnostics.MAX_LIMIT /* 500 */:
                return "Internal Server Error";
            case 503:
                return "Service Unavailable";
            default:
                if (i < 400) {
                    return "OK";
                }
                return "Error";
        }
    }

    private static String readLine(InputStream inputStream, int i) throws IOException {
        int i2;
        StringBuilder sb = new StringBuilder();
        while (true) {
            i2 = inputStream.read();
            if (i2 == -1 || i2 == 10) {
                break;
            }
            if (i2 != 13) {
                if (sb.length() >= i) {
                    throw new IOException("header line too long");
                }
                sb.append((char) i2);
            }
        }
        if (i2 == -1 && sb.length() == 0) {
            return null;
        }
        return sb.toString();
    }

    private void magnetError(Socket socket, int i, String str, String str2) throws IOException {
        apiJson(socket, i, String.format(MAGNET_ERR_FMT, str, jsonEscape(str2)));
    }

    private static String jsonEscape(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(str.length() + 8);
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            switch (cCharAt) {
                case '\t':
                    sb.append("\\t");
                    break;
                case EvidenceExtractor.IDEAL_MIN_CHARS /* 10 */:
                    sb.append("\\n");
                    break;
                case '\r':
                    sb.append("\\r");
                    break;
                case '\"':
                    sb.append("\\\"");
                    break;
                case '\\':
                    sb.append("\\\\");
                    break;
                default:
                    if (cCharAt < ' ') {
                        sb.append(String.format("\\u%04x", Integer.valueOf(cCharAt)));
                    } else {
                        sb.append(cCharAt);
                    }
                    break;
            }
        }
        return sb.toString();
    }

    private static JSONObject magnetTaskJson(MagnetEngine.Task task) throws JSONException {
        JSONObject jSONObject = new JSONObject();
        jSONObject.put("id", task.id);
        jSONObject.put("name", task.name == null ? "" : task.name);
        jSONObject.put("status", task.state);
        if (task.error != null) {
            jSONObject.put("error", task.error);
        }
        if ("meta".equals(task.state)) {
            jSONObject.put("metaElapsedSec", task.metaElapsedSec());
        }
        jSONObject.put("totalSize", task.totalSize);
        jSONObject.put("progress", task.progress);
        jSONObject.put("rate", task.rate);
        jSONObject.put("peers", task.peers);
        JSONArray jSONArray = new JSONArray();
        for (int i = 0; i < task.files.size(); i++) {
            MagnetEngine.FileEntry fileEntry = task.files.get(i);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("index", fileEntry.index);
            jSONObject2.put("path", fileEntry.path);
            jSONObject2.put("size", fileEntry.size);
            jSONObject2.put("isVideo", fileEntry.playable());
            jSONArray.put(jSONObject2);
        }
        jSONObject.put("files", jSONArray);
        return jSONObject;
    }

    /* JADX WARN: Code duplicated, block: B:103:0x02af  */
    /* JADX WARN: Code duplicated, block: B:107:0x02bb  */
    /* JADX WARN: Code duplicated, block: B:110:0x02cb A[Catch: IOException -> 0x00b5, all -> 0x04ba, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:112:0x02d5 A[Catch: IOException -> 0x00b5, all -> 0x04ba, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:114:0x0309  */
    /* JADX WARN: Code duplicated, block: B:119:0x0333 A[ADDED_TO_REGION] */
    /* JADX WARN: Code duplicated, block: B:146:0x03dc A[ADDED_TO_REGION, REMOVE] */
    /* JADX WARN: Code duplicated, block: B:152:0x03ed  */
    /* JADX WARN: Code duplicated, block: B:155:0x03fb A[Catch: IOException -> 0x042c, all -> 0x04ba, TRY_ENTER, TryCatch #7 {IOException -> 0x042c, blocks: (B:147:0x03de, B:138:0x0395, B:142:0x03bc, B:144:0x03c9, B:155:0x03fb, B:156:0x040d, B:158:0x0413, B:159:0x041d, B:165:0x0436, B:169:0x0460, B:171:0x0466), top: B:209:0x031a }] */
    /* JADX WARN: Code duplicated, block: B:158:0x0413 A[Catch: IOException -> 0x042c, all -> 0x04ba, LOOP:1: B:156:0x040d->B:158:0x0413, LOOP_END, TryCatch #7 {IOException -> 0x042c, blocks: (B:147:0x03de, B:138:0x0395, B:142:0x03bc, B:144:0x03c9, B:155:0x03fb, B:156:0x040d, B:158:0x0413, B:159:0x041d, B:165:0x0436, B:169:0x0460, B:171:0x0466), top: B:209:0x031a }] */
    /* JADX WARN: Code duplicated, block: B:163:0x042e A[Catch: IOException -> 0x04b5, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #1 {IOException -> 0x04b5, blocks: (B:153:0x03f3, B:163:0x042e, B:167:0x0458, B:174:0x0490), top: B:198:0x03f3 }] */
    /* JADX WARN: Code duplicated, block: B:165:0x0436 A[Catch: IOException -> 0x042c, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #7 {IOException -> 0x042c, blocks: (B:147:0x03de, B:138:0x0395, B:142:0x03bc, B:144:0x03c9, B:155:0x03fb, B:156:0x040d, B:158:0x0413, B:159:0x041d, B:165:0x0436, B:169:0x0460, B:171:0x0466), top: B:209:0x031a }] */
    /* JADX WARN: Code duplicated, block: B:167:0x0458 A[Catch: IOException -> 0x04b5, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #1 {IOException -> 0x04b5, blocks: (B:153:0x03f3, B:163:0x042e, B:167:0x0458, B:174:0x0490), top: B:198:0x03f3 }] */
    /* JADX WARN: Code duplicated, block: B:169:0x0460 A[Catch: IOException -> 0x042c, all -> 0x04ba, TRY_ENTER, TryCatch #7 {IOException -> 0x042c, blocks: (B:147:0x03de, B:138:0x0395, B:142:0x03bc, B:144:0x03c9, B:155:0x03fb, B:156:0x040d, B:158:0x0413, B:159:0x041d, B:165:0x0436, B:169:0x0460, B:171:0x0466), top: B:209:0x031a }] */
    /* JADX WARN: Code duplicated, block: B:176:0x0496  */
    /* JADX WARN: Code duplicated, block: B:181:0x04aa A[Catch: IOException -> 0x04a8, all -> 0x04ba, TRY_LEAVE, TryCatch #8 {IOException -> 0x04a8, blocks: (B:177:0x04a4, B:181:0x04aa), top: B:210:0x0494 }] */
    /* JADX WARN: Code duplicated, block: B:203:0x017d A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:213:0x031c A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:32:0x00c3 A[Catch: IOException -> 0x00b5, all -> 0x04ba, TRY_ENTER, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:35:0x00d3 A[Catch: IOException -> 0x00b5, all -> 0x04ba, LOOP:0: B:33:0x00cd->B:35:0x00d3, LOOP_END, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:38:0x00f9 A[Catch: IOException -> 0x04b8, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #0 {IOException -> 0x04b8, blocks: (B:30:0x00bb, B:38:0x00f9, B:47:0x0131, B:58:0x0171, B:104:0x02b3, B:115:0x0316), top: B:196:0x00bb }] */
    /* JADX WARN: Code duplicated, block: B:41:0x0109 A[Catch: IOException -> 0x00b5, all -> 0x04ba, TRY_ENTER, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:43:0x0113 A[Catch: IOException -> 0x00b5, all -> 0x04ba, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:45:0x0117 A[Catch: IOException -> 0x00b5, all -> 0x04ba, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:47:0x0131 A[Catch: IOException -> 0x04b8, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #0 {IOException -> 0x04b8, blocks: (B:30:0x00bb, B:38:0x00f9, B:47:0x0131, B:58:0x0171, B:104:0x02b3, B:115:0x0316), top: B:196:0x00bb }] */
    /* JADX WARN: Code duplicated, block: B:63:0x0183 A[Catch: IOException -> 0x00b5, all -> 0x02aa, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:65:0x019c  */
    /* JADX WARN: Code duplicated, block: B:68:0x01a2 A[Catch: IOException -> 0x00b5, all -> 0x02aa, TRY_ENTER, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:70:0x01ac A[Catch: IOException -> 0x00b5, all -> 0x04ba, TRY_ENTER, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:72:0x01b6 A[Catch: IOException -> 0x00b5, all -> 0x02aa, TRY_ENTER, TRY_LEAVE, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Code duplicated, block: B:74:0x01bc  */
    /* JADX WARN: Code duplicated, block: B:83:0x01d4  */
    /* JADX WARN: Code duplicated, block: B:96:0x0278 A[Catch: IOException -> 0x00b5, all -> 0x02aa, TryCatch #2 {IOException -> 0x00b5, blocks: (B:20:0x0064, B:22:0x006a, B:24:0x0084, B:26:0x0097, B:25:0x008d, B:32:0x00c3, B:33:0x00cd, B:35:0x00d3, B:36:0x00e3, B:41:0x0109, B:43:0x0113, B:45:0x0117, B:49:0x0139, B:51:0x013f, B:55:0x0164, B:61:0x017d, B:63:0x0183, B:66:0x019e, B:68:0x01a2, B:70:0x01ac, B:72:0x01b6, B:94:0x0212, B:96:0x0278, B:97:0x028b, B:108:0x02bd, B:110:0x02cb, B:112:0x02d5), top: B:200:0x0064 }] */
    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r11v1 */
    /* JADX WARN: Type inference failed for: r11v17 */
    /* JADX WARN: Type inference failed for: r11v2, types: [int] */
    /* JADX WARN: Type inference failed for: r11v21 */
    /* JADX WARN: Type inference failed for: r11v24 */
    /* JADX WARN: Type inference failed for: r11v3 */
    /* JADX WARN: Type inference failed for: r11v31 */
    /* JADX WARN: Type inference failed for: r11v32 */
    /* JADX WARN: Type inference failed for: r11v5 */
    /* JADX WARN: Type inference failed for: r39v0, types: [com.local.workbench.LocalServer] */
    /* JADX WARN: Type inference failed for: r7v6, types: [boolean] */
    /* JADX WARN: Type inference failed for: r7v7 */
    /* JADX WARN: Type inference failed for: r7v8 */
    /* JADX WARN: Unreachable blocks removed: 2, instructions: 4 */
    private void handleMagnet(Socket socket, String str, String str2, String str3, byte[] bArr, String str4, String str5, String str6) throws IOException {
        String str7;
        ?? r11;
        ?? r12;
        IOException iOException;
        String str8;
        String strOptString;
        int iOptInt;
        MagnetEngine.Task task;
        ?? Equals;
        final MagnetEngine.Task taskFindForStream;
        String str9;
        List<String> listDiagLines;
        JSONArray jSONArray;
        int i;
        MagnetEngine.Task taskFindForStream2;
        MagnetEngine.Task task2;
        List<MagnetEngine.Task> list;
        JSONArray jSONArray2;
        int i2;
        String str10 = str2;
        MagnetEngine magnetEngine = MagnetEngine.get(this.appContext);
        if (!(str10.equals("/api/magnet/stream") || str10.equals("/api/magnet/play") || str10.equals("/api/magnet/stat")) && !legacyAuthorized(str4)) {
            magnetError(socket, 403, "E_PERMISSION", "缺少会话凭据");
            return;
        }
        try {
            try {
                str7 = "E_INVALID";
                if (str10.equals("/api/magnet/add")) {
                    try {
                        if (str.equals("POST")) {
                            JSONObject jSONObject = new JSONObject(new String(bArr, "UTF-8"));
                            String strTrim = jSONObject.optString(MagnetPlayerActivity.EXTRA_URL, "").trim();
                            MagnetEngine.Task taskAddTorrentBytes = strTrim.length() > 0 ? magnetEngine.addTorrentBytes(fetchTorrentBytes(strTrim)) : magnetEngine.add(jSONObject.optString(MagnetPlayerActivity.EXTRA_MAGNET, ""));
                            JSONObject jSONObject2 = new JSONObject();
                            jSONObject2.put("ok", true);
                            JSONObject jSONObject3 = new JSONObject();
                            jSONObject3.put("id", taskAddTorrentBytes.id);
                            jSONObject2.put("task", jSONObject3);
                            apiJson(socket, 200, jSONObject2.toString());
                            return;
                        }
                        try {
                            if (str10.equals("/api/magnet/tasks")) {
                                list = magnetEngine.list();
                                jSONArray2 = new JSONArray();
                                for (i2 = 0; i2 < list.size(); i2++) {
                                    jSONArray2.put(magnetTaskJson(list.get(i2)));
                                }
                                JSONObject jSONObject4 = new JSONObject();
                                jSONObject4.put("ok", true);
                                jSONObject4.put("tasks", jSONArray2);
                                apiJson(socket, 200, jSONObject4.toString());
                                return;
                            }
                            if (str10.equals("/api/magnet/task")) {
                                task2 = magnetEngine.get(queryParam(str3, "id"));
                                if (task2 == null) {
                                    magnetError(socket, 404, "E_NOT_FOUND", "任务不存在");
                                    return;
                                }
                                JSONObject jSONObject5 = new JSONObject();
                                jSONObject5.put("ok", true);
                                jSONObject5.put("task", magnetTaskJson(task2));
                                apiJson(socket, 200, jSONObject5.toString());
                                return;
                            }
                            if (!str10.equals("/api/magnet/remove") && str.equals("POST")) {
                                boolean zRemove = magnetEngine.remove(new JSONObject(new String(bArr, "UTF-8")).optString("id", ""));
                                JSONObject jSONObject6 = new JSONObject();
                                jSONObject6.put("ok", zRemove);
                                apiJson(socket, zRemove ? 200 : 404, jSONObject6.toString());
                                return;
                            }
                            str8 = "";
                            long j = 0;
                            if (str10.equals("/api/magnet/select")) {
                                if (str2.equals("/api/magnet/stat")) {
                                    taskFindForStream2 = magnetEngine.findForStream(queryParam(str3, "id"), queryParam(str3, "t"));
                                    if (taskFindForStream2 == null) {
                                        magnetError(socket, 403, "E_PERMISSION", "任务令牌无效");
                                        return;
                                    }
                                    MagnetEngine.Stats stats = magnetEngine.stats(taskFindForStream2);
                                    JSONObject jSONObject7 = new JSONObject();
                                    jSONObject7.put("ok", true);
                                    jSONObject7.put(EffectJournal.KIND_STATE, stats.state);
                                    jSONObject7.put("progress", stats.progress);
                                    jSONObject7.put("rate", stats.rate);
                                    jSONObject7.put("peers", stats.peers);
                                    apiJson(socket, 200, jSONObject7.toString());
                                    return;
                                }
                                Equals = str2.equals("/api/magnet/play");
                                if (Equals != 0) {
                                    String strQueryParam = queryParam(str3, "id");
                                    String strQueryParam2 = queryParam(str3, "t");
                                    final int intOr = parseIntOr(queryParam(str3, "index"), -1);
                                    taskFindForStream = magnetEngine.findForStream(strQueryParam, strQueryParam2);
                                    if (taskFindForStream != null) {
                                    }
                                    magnetError(socket, 403, "E_PERMISSION", "任务令牌无效或文件不存在");
                                    return;
                                }
                                str9 = "ok";
                                if (str2.equals("/api/magnet/diag")) {
                                    listDiagLines = MagnetEngine.diagLines();
                                    JSONObject jSONObject8 = new JSONObject();
                                    jSONObject8.put(str9, true);
                                    jSONArray = new JSONArray();
                                    for (i = 0; i < listDiagLines.size(); i++) {
                                        jSONArray.put(listDiagLines.get(i));
                                    }
                                    jSONObject8.put("events", jSONArray);
                                    apiJson(socket, 200, jSONObject8.toString());
                                    return;
                                }
                                if (str2.equals("/api/magnet/history")) {
                                    JSONObject jSONObject9 = new JSONObject();
                                    jSONObject9.put(str9, true);
                                    jSONObject9.put("items", new JSONArray(MagnetHistory.toJson(this.appContext)));
                                    apiJson(socket, 200, jSONObject9.toString());
                                    return;
                                }
                                if (!str2.equals("/api/magnet/history/remove")) {
                                }
                                if (str2.equals("/api/magnet/stream")) {
                                    magnetServeStream(socket, magnetEngine, str3, str5, str, str6);
                                    return;
                                } else {
                                    magnetError(socket, 404, "E_NOT_FOUND", "未知接口");
                                    return;
                                }
                            }
                            try {
                                if (str.equals("POST")) {
                                    JSONObject jSONObject10 = new JSONObject(new String(bArr, "UTF-8"));
                                    strOptString = jSONObject10.optString("id", str8);
                                    iOptInt = jSONObject10.optInt("index", -1);
                                    task = magnetEngine.get(strOptString);
                                    if (task == null) {
                                        magnetError(socket, 404, "E_NOT_FOUND", "任务不存在");
                                        return;
                                    }
                                    if (!"ready".equals(task.state)) {
                                        magnetError(socket, 409, "E_CONFLICT", "元数据还没解析完");
                                        return;
                                    }
                                    if (magnetEngine.select(strOptString, iOptInt)) {
                                        try {
                                            MagnetEngine.FileEntry fileEntry = task.files.get(iOptInt);
                                            long jPositionOf = MagnetHistory.positionOf(this.appContext, task.hash, iOptInt);
                                            try {
                                                try {
                                                    MagnetHistory.record(this.appContext, task.hash, task.magnet, task.name, iOptInt, fileEntry.path, jPositionOf, 0L, task.totalSize);
                                                } catch (Throwable th) {
                                                }
                                            } catch (Throwable th2) {
                                            }
                                            JSONObject jSONObject11 = new JSONObject();
                                            jSONObject11.put("ok", true);
                                            jSONObject11.put("streamUrl", "/api/magnet/stream?id=" + task.id + "&index=" + iOptInt + "&t=" + task.token);
                                            jSONObject11.put("playUrl", "/api/magnet/play?id=" + task.id + "&index=" + iOptInt + "&t=" + task.token + (jPositionOf > 0 ? "&pos=" + jPositionOf : ""));
                                            jSONObject11.put("resumeMs", jPositionOf);
                                            apiJson(socket, 200, jSONObject11.toString());
                                            return;
                                        } catch (IOException e) {
                                            e = e;
                                            str7 = str7;
                                            iOException = e;
                                            r12 = 400;
                                            magnetError(socket, r12, str7, iOException.getMessage());
                                        }
                                    }
                                    try {
                                        magnetError(socket, VectorStore.CHUNK_TARGET, str7, "文件序号不合法");
                                        return;
                                    } catch (IOException e2) {
                                        iOException = e2;
                                        str7 = str7;
                                        r12 = 400;
                                    }
                                } else {
                                    if (str2.equals("/api/magnet/stat")) {
                                        taskFindForStream2 = magnetEngine.findForStream(queryParam(str3, "id"), queryParam(str3, "t"));
                                        if (taskFindForStream2 == null) {
                                            magnetError(socket, 403, "E_PERMISSION", "任务令牌无效");
                                            return;
                                        }
                                        MagnetEngine.Stats stats2 = magnetEngine.stats(taskFindForStream2);
                                        JSONObject jSONObject12 = new JSONObject();
                                        jSONObject12.put("ok", true);
                                        jSONObject12.put(EffectJournal.KIND_STATE, stats2.state);
                                        jSONObject12.put("progress", stats2.progress);
                                        jSONObject12.put("rate", stats2.rate);
                                        jSONObject12.put("peers", stats2.peers);
                                        apiJson(socket, 200, jSONObject12.toString());
                                        return;
                                    }
                                    Equals = str2.equals("/api/magnet/play");
                                    try {
                                        if (Equals != 0) {
                                            try {
                                                String strQueryParam3 = queryParam(str3, "id");
                                                String strQueryParam4 = queryParam(str3, "t");
                                                final int intOr2 = parseIntOr(queryParam(str3, "index"), -1);
                                                taskFindForStream = magnetEngine.findForStream(strQueryParam3, strQueryParam4);
                                                if (taskFindForStream != null || intOr2 < 0 || intOr2 >= taskFindForStream.files.size()) {
                                                    magnetError(socket, 403, "E_PERMISSION", "任务令牌无效或文件不存在");
                                                    return;
                                                }
                                                try {
                                                    magnetEngine.select(taskFindForStream.id, intOr2);
                                                } catch (Throwable th3) {
                                                }
                                                try {
                                                    String strQueryParam5 = queryParam(str3, MagnetPlayerActivity.EXTRA_POS);
                                                    j = strQueryParam5 != null ? Long.parseLong(strQueryParam5.trim()) : 0L;
                                                } catch (Throwable th4) {
                                                }
                                                final long j2 = j;
                                                if (magnetEngine.startBufferReady(taskFindForStream, intOr2)) {
                                                    launchMagnetPlayer(taskFindForStream, intOr2, j2);
                                                    apiRaw(socket, 200, "text/html; charset=utf-8", "<!doctype html><meta charset=\"utf-8\"><body style=\"background:#111;color:#aaa;font:14px sans-serif;padding:24px\">正在打开播放器…</body>".getBytes("UTF-8"));
                                                    return;
                                                }
                                                MagnetEngine.note("play queued " + taskFindForStream.id + " file=" + intOr2);
                                                boolean zRequestPlay = magnetEngine.requestPlay(taskFindForStream, intOr2, AnswerCache.TTL_MS, new Runnable() { // from class: com.local.workbench.LocalServer.10
                                                    @Override // java.lang.Runnable
                                                    public void run() {
                                                        LocalServer.this.launchMagnetPlayer(taskFindForStream, intOr2, j2);
                                                    }
                                                });
                                                JSONObject jSONObject13 = new JSONObject();
                                                jSONObject13.put("ok", true);
                                                jSONObject13.put("queued", true);
                                                jSONObject13.put("started", zRequestPlay);
                                                jSONObject13.put("message", zRequestPlay ? "正在缓冲开头 1 MB，就绪后自动打开播放器；超过 120 秒还没开就是源太慢" : "这个文件已经在准备播放了，稍等；进度看任务卡片");
                                                apiJson(socket, 200, jSONObject13.toString());
                                                return;
                                            } catch (IOException e3) {
                                                e = e3;
                                                Equals = 400;
                                                iOException = e;
                                                r12 = Equals;
                                                magnetError(socket, r12, str7, iOException.getMessage());
                                            }
                                        }
                                        str9 = "ok";
                                        try {
                                            if (str2.equals("/api/magnet/diag")) {
                                                listDiagLines = MagnetEngine.diagLines();
                                                JSONObject jSONObject14 = new JSONObject();
                                                jSONObject14.put(str9, true);
                                                jSONArray = new JSONArray();
                                                while (i < listDiagLines.size()) {
                                                    jSONArray.put(listDiagLines.get(i));
                                                }
                                                jSONObject14.put("events", jSONArray);
                                                apiJson(socket, 200, jSONObject14.toString());
                                                return;
                                            }
                                            if (str2.equals("/api/magnet/history")) {
                                                JSONObject jSONObject15 = new JSONObject();
                                                jSONObject15.put(str9, true);
                                                jSONObject15.put("items", new JSONArray(MagnetHistory.toJson(this.appContext)));
                                                apiJson(socket, 200, jSONObject15.toString());
                                                return;
                                            }
                                            if (!str2.equals("/api/magnet/history/remove") && str.equals("POST")) {
                                                boolean zRemove2 = MagnetHistory.remove(this.appContext, new JSONObject(new String(bArr, "UTF-8")).optString(MagnetPlayerActivity.EXTRA_HASH, str8));
                                                JSONObject jSONObject16 = new JSONObject();
                                                jSONObject16.put(str9, zRemove2);
                                                apiJson(socket, 200, jSONObject16.toString());
                                                return;
                                            }
                                            try {
                                                if (str2.equals("/api/magnet/stream")) {
                                                    magnetServeStream(socket, magnetEngine, str3, str5, str, str6);
                                                    return;
                                                } else {
                                                    magnetError(socket, 404, "E_NOT_FOUND", "未知接口");
                                                    return;
                                                }
                                            } catch (IOException e4) {
                                                e = e4;
                                                r11 = str9;
                                            }
                                        } catch (IOException e5) {
                                            e = e5;
                                            r11 = 400;
                                        }
                                    } catch (IOException e6) {
                                        e = e6;
                                    }
                                }
                            } catch (Throwable th5) {
                                th = th5;
                                str10 = str2;
                                Log.e(TAG, "磁力接口失败：" + str10, th);
                                magnetError(socket, Diagnostics.MAX_LIMIT, "E_INTERNAL", "磁力服务内部错误");
                                return;
                            }
                        } catch (IOException e7) {
                            e = e7;
                            r11 = 400;
                        }
                    } catch (IOException e8) {
                        e = e8;
                        iOException = e;
                        r12 = 400;
                        magnetError(socket, r12, str7, iOException.getMessage());
                    }
                    iOException = e;
                    r12 = r11;
                } else {
                    if (str10.equals("/api/magnet/tasks")) {
                        list = magnetEngine.list();
                        jSONArray2 = new JSONArray();
                        while (i2 < list.size()) {
                            jSONArray2.put(magnetTaskJson(list.get(i2)));
                        }
                        JSONObject jSONObject17 = new JSONObject();
                        jSONObject17.put("ok", true);
                        jSONObject17.put("tasks", jSONArray2);
                        apiJson(socket, 200, jSONObject17.toString());
                        return;
                    }
                    if (str10.equals("/api/magnet/task")) {
                        task2 = magnetEngine.get(queryParam(str3, "id"));
                        if (task2 == null) {
                            magnetError(socket, 404, "E_NOT_FOUND", "任务不存在");
                            return;
                        }
                        JSONObject jSONObject18 = new JSONObject();
                        jSONObject18.put("ok", true);
                        jSONObject18.put("task", magnetTaskJson(task2));
                        apiJson(socket, 200, jSONObject18.toString());
                        return;
                    }
                    if (!str10.equals("/api/magnet/remove")) {
                    }
                    str8 = "";
                    long j3 = 0;
                    if (str10.equals("/api/magnet/select")) {
                        if (str2.equals("/api/magnet/stat")) {
                            taskFindForStream2 = magnetEngine.findForStream(queryParam(str3, "id"), queryParam(str3, "t"));
                            if (taskFindForStream2 == null) {
                                magnetError(socket, 403, "E_PERMISSION", "任务令牌无效");
                                return;
                            }
                            MagnetEngine.Stats stats3 = magnetEngine.stats(taskFindForStream2);
                            JSONObject jSONObject19 = new JSONObject();
                            jSONObject19.put("ok", true);
                            jSONObject19.put(EffectJournal.KIND_STATE, stats3.state);
                            jSONObject19.put("progress", stats3.progress);
                            jSONObject19.put("rate", stats3.rate);
                            jSONObject19.put("peers", stats3.peers);
                            apiJson(socket, 200, jSONObject19.toString());
                            return;
                        }
                        Equals = str2.equals("/api/magnet/play");
                        if (Equals != 0) {
                            String strQueryParam6 = queryParam(str3, "id");
                            String strQueryParam7 = queryParam(str3, "t");
                            final int intOr3 = parseIntOr(queryParam(str3, "index"), -1);
                            taskFindForStream = magnetEngine.findForStream(strQueryParam6, strQueryParam7);
                            if (taskFindForStream != null) {
                            }
                            magnetError(socket, 403, "E_PERMISSION", "任务令牌无效或文件不存在");
                            return;
                        }
                        str9 = "ok";
                        if (str2.equals("/api/magnet/diag")) {
                            listDiagLines = MagnetEngine.diagLines();
                            JSONObject jSONObject110 = new JSONObject();
                            jSONObject110.put(str9, true);
                            jSONArray = new JSONArray();
                            while (i < listDiagLines.size()) {
                                jSONArray.put(listDiagLines.get(i));
                            }
                            jSONObject110.put("events", jSONArray);
                            apiJson(socket, 200, jSONObject110.toString());
                            return;
                        }
                        if (str2.equals("/api/magnet/history")) {
                            JSONObject jSONObject111 = new JSONObject();
                            jSONObject111.put(str9, true);
                            jSONObject111.put("items", new JSONArray(MagnetHistory.toJson(this.appContext)));
                            apiJson(socket, 200, jSONObject111.toString());
                            return;
                        }
                        if (!str2.equals("/api/magnet/history/remove")) {
                        }
                        if (str2.equals("/api/magnet/stream")) {
                            magnetServeStream(socket, magnetEngine, str3, str5, str, str6);
                            return;
                        } else {
                            magnetError(socket, 404, "E_NOT_FOUND", "未知接口");
                            return;
                        }
                    }
                    if (str.equals("POST")) {
                        JSONObject jSONObject112 = new JSONObject(new String(bArr, "UTF-8"));
                        strOptString = jSONObject112.optString("id", str8);
                        iOptInt = jSONObject112.optInt("index", -1);
                        task = magnetEngine.get(strOptString);
                        if (task == null) {
                            magnetError(socket, 404, "E_NOT_FOUND", "任务不存在");
                            return;
                        }
                        if (!"ready".equals(task.state)) {
                            magnetError(socket, 409, "E_CONFLICT", "元数据还没解析完");
                            return;
                        }
                        if (magnetEngine.select(strOptString, iOptInt)) {
                            magnetError(socket, VectorStore.CHUNK_TARGET, str7, "文件序号不合法");
                            return;
                        }
                        MagnetEngine.FileEntry fileEntry2 = task.files.get(iOptInt);
                        long jPositionOf2 = MagnetHistory.positionOf(this.appContext, task.hash, iOptInt);
                        MagnetHistory.record(this.appContext, task.hash, task.magnet, task.name, iOptInt, fileEntry2.path, jPositionOf2, 0L, task.totalSize);
                        JSONObject jSONObject113 = new JSONObject();
                        jSONObject113.put("ok", true);
                        jSONObject113.put("streamUrl", "/api/magnet/stream?id=" + task.id + "&index=" + iOptInt + "&t=" + task.token);
                        jSONObject113.put("playUrl", "/api/magnet/play?id=" + task.id + "&index=" + iOptInt + "&t=" + task.token + (jPositionOf2 > 0 ? "&pos=" + jPositionOf2 : ""));
                        jSONObject113.put("resumeMs", jPositionOf2);
                        apiJson(socket, 200, jSONObject113.toString());
                        return;
                    }
                    if (str2.equals("/api/magnet/stat")) {
                        taskFindForStream2 = magnetEngine.findForStream(queryParam(str3, "id"), queryParam(str3, "t"));
                        if (taskFindForStream2 == null) {
                            magnetError(socket, 403, "E_PERMISSION", "任务令牌无效");
                            return;
                        }
                        MagnetEngine.Stats stats4 = magnetEngine.stats(taskFindForStream2);
                        JSONObject jSONObject114 = new JSONObject();
                        jSONObject114.put("ok", true);
                        jSONObject114.put(EffectJournal.KIND_STATE, stats4.state);
                        jSONObject114.put("progress", stats4.progress);
                        jSONObject114.put("rate", stats4.rate);
                        jSONObject114.put("peers", stats4.peers);
                        apiJson(socket, 200, jSONObject114.toString());
                        return;
                    }
                    Equals = str2.equals("/api/magnet/play");
                    if (Equals != 0) {
                        String strQueryParam8 = queryParam(str3, "id");
                        String strQueryParam9 = queryParam(str3, "t");
                        final int intOr4 = parseIntOr(queryParam(str3, "index"), -1);
                        taskFindForStream = magnetEngine.findForStream(strQueryParam8, strQueryParam9);
                        if (taskFindForStream != null) {
                        }
                        magnetError(socket, 403, "E_PERMISSION", "任务令牌无效或文件不存在");
                        return;
                    }
                    str9 = "ok";
                    if (str2.equals("/api/magnet/diag")) {
                        listDiagLines = MagnetEngine.diagLines();
                        JSONObject jSONObject115 = new JSONObject();
                        jSONObject115.put(str9, true);
                        jSONArray = new JSONArray();
                        while (i < listDiagLines.size()) {
                            jSONArray.put(listDiagLines.get(i));
                        }
                        jSONObject115.put("events", jSONArray);
                        apiJson(socket, 200, jSONObject115.toString());
                        return;
                    }
                    if (str2.equals("/api/magnet/history")) {
                        JSONObject jSONObject116 = new JSONObject();
                        jSONObject116.put(str9, true);
                        jSONObject116.put("items", new JSONArray(MagnetHistory.toJson(this.appContext)));
                        apiJson(socket, 200, jSONObject116.toString());
                        return;
                    }
                    if (!str2.equals("/api/magnet/history/remove")) {
                    }
                    if (str2.equals("/api/magnet/stream")) {
                        magnetServeStream(socket, magnetEngine, str3, str5, str, str6);
                        return;
                    } else {
                        magnetError(socket, 404, "E_NOT_FOUND", "未知接口");
                        return;
                    }
                    iOException = e;
                    r12 = r11;
                }
            } catch (Throwable th6) {
                th = th6;
            }
        } catch (IOException e9) {
            e = e9;
            str7 = "E_INVALID";
        }
        magnetError(socket, r12, str7, iOException.getMessage());
    }

    private void apiRaw(Socket socket, int i, String str, byte[] bArr) throws IOException {
        OutputStream outputStream = socket.getOutputStream();
        outputStream.write(("HTTP/1.1 " + i + " " + reason(i) + "\r\nContent-Type: " + str + "\r\nContent-Length: " + bArr.length + "\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
        outputStream.write(bArr);
        outputStream.flush();
        socket.close();
    }

    private void magnetServeStream(Socket socket, MagnetEngine magnetEngine, String str, String str2, String str3, String str4) throws IOException {
        String strQueryParam = queryParam(str, "id");
        String strQueryParam2 = queryParam(str, "t");
        int intOr = parseIntOr(queryParam(str, "index"), -1);
        MagnetEngine.Task taskFindForStream = magnetEngine.findForStream(strQueryParam, strQueryParam2);
        if (taskFindForStream == null || intOr < 0 || intOr >= taskFindForStream.files.size()) {
            MagnetEngine.note("stream 403 id=" + strQueryParam + " idx=" + intOr + " ua=" + (str4 != null ? str4 : "-"));
            magnetError(socket, 403, "E_PERMISSION", "任务令牌无效或文件不存在");
            return;
        }
        magnetEngine.prepareStream(taskFindForStream, intOr);
        MagnetEngine.FileEntry fileEntry = taskFindForStream.files.get(intOr);
        if (fileEntry.size <= 0) {
            magnetError(socket, 409, "E_CONFLICT", "文件为空");
            return;
        }
        MagnetEngine.note("http " + str3 + " " + fileEntry.path + " range=" + (str2 == null ? "-" : str2) + " ua=" + (str4 != null ? str4 : "-"));
        StreamRange.Result result = StreamRange.parse(str2, fileEntry.size);
        if (result == null) {
            OutputStream outputStream = socket.getOutputStream();
            outputStream.write(("HTTP/1.1 416 Range Not Satisfiable\r\nContent-Range: bytes */" + fileEntry.size + "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").getBytes("UTF-8"));
            outputStream.flush();
            socket.close();
            return;
        }
        OutputStream outputStream2 = socket.getOutputStream();
        StringBuilder sb = new StringBuilder(TokenBudget.SAFETY_TOKENS);
        sb.append(result.partial ? "HTTP/1.1 206 Partial Content" : "HTTP/1.1 200 OK").append("\r\n");
        sb.append("Content-Type: ").append(StreamRange.mimeOf(fileEntry.path)).append("\r\n");
        sb.append("Accept-Ranges: bytes\r\n");
        sb.append("Content-Length: ").append(result.length()).append("\r\n");
        if (result.partial) {
            sb.append("Content-Range: bytes ").append(result.start).append('-').append(result.end).append('/').append(fileEntry.size).append("\r\n");
        }
        sb.append("Connection: close\r\n\r\n");
        outputStream2.write(sb.toString().getBytes("UTF-8"));
        outputStream2.flush();
        if ("HEAD".equalsIgnoreCase(str3)) {
            socket.close();
            return;
        }
        try {
            try {
                magnetEngine.copyRange(taskFindForStream, intOr, result.start, result.length(), outputStream2);
                socket.close();
            } catch (Throwable th) {
                try {
                    String simpleName = th.getMessage() == null ? th.getClass().getSimpleName() : th.getMessage();
                    String lowerCase = simpleName.toLowerCase();
                    if (lowerCase.contains("broken pipe") || lowerCase.contains("connection reset") || lowerCase.contains("socket closed") || lowerCase.contains("client-cancelled") || lowerCase.contains("读取被中断")) {
                        Log.d(TAG, "磁力流被播放器关闭：" + simpleName);
                    } else {
                        MagnetEngine.note("stream error: " + simpleName);
                        Log.w(TAG, "磁力流读取中断：" + simpleName);
                    }
                    socket.close();
                } catch (Throwable th2) {
                    try {
                        socket.close();
                        throw th2;
                    } catch (Throwable th3) {
                        throw th2;
                    }
                }
            }
        } catch (Throwable th4) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void launchMagnetPlayer(MagnetEngine.Task task, int i, long j) {
        String str;
        String str2;
        if (task == null || i < 0 || i >= task.files.size()) {
            return;
        }
        MagnetEngine.FileEntry fileEntry = task.files.get(i);
        String str3 = "http://127.0.0.1:8790/api/magnet/stream?id=";
        String str4 = "http://127.0.0.1:8790/api/magnet/stream?id=" + task.id + "&index=" + i + "&t=" + task.token;
        try {
            Intent intent = new Intent(this.appContext, (Class<?>) MagnetPlayerActivity.class);
            intent.addFlags(268435456);
            intent.putExtra(MagnetPlayerActivity.EXTRA_URL, str4);
            intent.putExtra(MagnetPlayerActivity.EXTRA_STAT_URL, "http://127.0.0.1:8790/api/magnet/stat?id=" + task.id + "&t=" + task.token);
            intent.putExtra(MagnetPlayerActivity.EXTRA_TITLE, StreamRange.baseName(fileEntry.path));
            intent.putExtra(MagnetPlayerActivity.EXTRA_TASK_ID, task.id);
            intent.putExtra(MagnetPlayerActivity.EXTRA_FILE_INDEX, i);
            intent.putExtra(MagnetPlayerActivity.EXTRA_HASH, task.hash);
            intent.putExtra(MagnetPlayerActivity.EXTRA_MAGNET, task.magnet);
            intent.putExtra(MagnetPlayerActivity.EXTRA_POS, j);
            JSONArray jSONArray = new JSONArray();
            int i2 = 0;
            while (i2 < task.files.size()) {
                MagnetEngine.FileEntry fileEntry2 = task.files.get(i2);
                if (fileEntry2.playable()) {
                    JSONObject jSONObject = new JSONObject();
                    jSONObject.put("index", fileEntry2.index);
                    jSONObject.put("path", fileEntry2.path);
                    jSONObject.put("size", fileEntry2.size);
                    jSONArray.put(jSONObject);
                }
                i2++;
                str3 = str3;
            }
            String str5 = str3;
            intent.putExtra(MagnetPlayerActivity.EXTRA_PLAYLIST, jSONArray.toString());
            JSONArray jSONArray2 = new JSONArray();
            int i3 = 0;
            while (i3 < task.files.size()) {
                MagnetEngine.FileEntry fileEntry3 = task.files.get(i3);
                String lowerCase = fileEntry3.path.toLowerCase(Locale.ROOT);
                if (lowerCase.endsWith(".srt")) {
                    str = "application/x-subrip";
                } else if (lowerCase.endsWith(".ass") || lowerCase.endsWith(".ssa")) {
                    str = "text/x-ssa";
                } else {
                    str = lowerCase.endsWith(".vtt") ? "text/vtt" : "";
                }
                if (str.length() == 0) {
                    str2 = str5;
                } else {
                    JSONObject jSONObject2 = new JSONObject();
                    jSONObject2.put("index", fileEntry3.index);
                    jSONObject2.put("path", fileEntry3.path);
                    jSONObject2.put("mime", str);
                    str2 = str5;
                    jSONObject2.put(MagnetPlayerActivity.EXTRA_URL, str2 + task.id + "&index=" + fileEntry3.index + "&t=" + task.token);
                    jSONArray2.put(jSONObject2);
                }
                i3++;
                str5 = str2;
            }
            intent.putExtra(MagnetPlayerActivity.EXTRA_SUBS, jSONArray2.toString());
            this.appContext.startActivity(intent);
            MagnetEngine.note("play open " + task.id + " file=" + i);
        } catch (Throwable th) {
            MagnetEngine.note("play startActivity failed: " + th);
        }
    }

    /* JADX WARN: Multi-variable type inference failed */
    private static byte[] fetchTorrentBytes(String str) throws IOException {
        Throwable th;
        if (!str.startsWith("http://") && !str.startsWith("https://")) {
            throw new IOException("只支持 http(s) 的 .torrent 链接");
        }
        try {
            try {
                HttpURLConnection httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
                try {
                    httpURLConnection.setConnectTimeout(8000);
                    httpURLConnection.setReadTimeout(10000);
                    httpURLConnection.setRequestProperty("User-Agent", "workbench-magnet/1.0");
                    httpURLConnection.setInstanceFollowRedirects(true);
                    if (httpURLConnection.getResponseCode() != 200) {
                        throw new IOException("下载 .torrent 失败：HTTP " + httpURLConnection.getResponseCode());
                    }
                    InputStream inputStream = httpURLConnection.getInputStream();
                    ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                    try {
                        byte[] bArr = new byte[8192];
                        do {
                            int i = inputStream.read(bArr);
                            if (i > 0) {
                                byteArrayOutputStream.write(bArr, 0, i);
                            } else {
                                try {
                                    inputStream.close();
                                } catch (Throwable th2) {
                                }
                                byte[] byteArray = byteArrayOutputStream.toByteArray();
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                                return byteArray;
                            }
                        } while (byteArrayOutputStream.size() <= 2097152);
                        throw new IOException(".torrent 超过 2 MB");
                    } catch (Throwable th3) {
                        try {
                            inputStream.close();
                        } catch (Throwable th4) {
                        }
                        throw th3;
                    }
                } catch (IOException e) {
                    throw e;
                } catch (Throwable th5) {
                    th = th5;
                    throw new IOException("下载 .torrent 失败：" + th.getMessage());
                }
            } catch (Throwable th6) {
                if (str != 0) {
                    str.disconnect();
                }
                throw th6;
            }
        } catch (IOException e2) {
            throw e2;
        } catch (Throwable th7) {
            th = th7;
        }
    }

    private static int parseIntOr(String str, int i) {
        if (str == null || str.length() == 0) {
            return i;
        }
        try {
            return Integer.parseInt(str.trim());
        } catch (Throwable th) {
            return i;
        }
    }

    /* JADX WARN: Code duplicated, block: B:60:0x00c9 A[Catch: all -> 0x00a8, TRY_ENTER, TRY_LEAVE, TryCatch #6 {all -> 0x00a8, blocks: (B:49:0x00a4, B:60:0x00c9), top: B:80:0x002c }] */
    /* JADX WARN: Code duplicated, block: B:95:? A[RETURN, SYNTHETIC] */
    private void restorePcbridgeIfBroken() {
        File file = new File("/sdcard/Documents/DSH-Plugins/pcbridge/app");
        File file2 = new File(file, "bridge.html");
        if (!file2.isFile()) {
            return;
        }
        try {
            String textFile = readTextFile(file2, 262144);
            if (textFile != null && textFile.contains("probeSaveChannel")) {
                return;
            }
        } catch (Throwable th) {
        }
        FileOutputStream fileOutputStream = null;
        try {
            try {
                byte[] assetBytes = readAssetBytes("pcbridge/bridge.html");
                if (assetBytes != null && assetBytes.length >= 1024) {
                    try {
                        if (!file.exists() && !file.mkdirs()) {
                            return;
                        }
                        try {
                            File file3 = new File(file, "bridge.html.bak-autorestore-" + System.currentTimeMillis());
                            FileInputStream fileInputStream = new FileInputStream(file2);
                            FileOutputStream fileOutputStream2 = new FileOutputStream(file3);
                            try {
                                byte[] bArr = new byte[8192];
                                while (true) {
                                    int i = fileInputStream.read(bArr);
                                    if (i > 0) {
                                        fileOutputStream2.write(bArr, 0, i);
                                    } else {
                                        try {
                                            break;
                                        } catch (Throwable th2) {
                                        }
                                    }
                                }
                                fileInputStream.close();
                                try {
                                    fileOutputStream2.close();
                                } catch (Throwable th3) {
                                }
                                FileOutputStream fileOutputStream3 = new FileOutputStream(file2);
                                try {
                                    fileOutputStream3.write(assetBytes);
                                    Log.i(TAG, "已从 APK 内置副本恢复 pcbridge/bridge.html（原文件被覆盖）");
                                    fileOutputStream3.close();
                                } catch (Throwable th4) {
                                    fileOutputStream = fileOutputStream3;
                                    th = th4;
                                    Log.w(TAG, "恢复 pcbridge/bridge.html 失败：" + th);
                                    if (fileOutputStream == null) {
                                    } else {
                                        fileOutputStream.close();
                                    }
                                }
                            } catch (Throwable th5) {
                                try {
                                    fileInputStream.close();
                                } catch (Throwable th6) {
                                }
                                try {
                                    fileOutputStream2.close();
                                    throw th5;
                                } catch (Throwable th7) {
                                    throw th5;
                                }
                            }
                        } catch (Throwable th8) {
                        }
                        Log.w(TAG, "恢复 pcbridge/bridge.html 失败：" + th);
                        if (fileOutputStream == null) {
                            fileOutputStream.close();
                        }
                    } catch (Throwable th9) {
                        if (fileOutputStream != null) {
                            try {
                                fileOutputStream.close();
                            } catch (Throwable th10) {
                            }
                        }
                        throw th9;
                    }
                }
            } catch (Throwable th11) {
                th = th11;
            }
        } catch (Throwable th12) {
        }
    }

    private static String readTextFile(File file, int i) throws IOException {
        FileInputStream fileInputStream = new FileInputStream(file);
        try {
            byte[] bArr = new byte[(int) Math.min(file.length(), i)];
            int i2 = fileInputStream.read(bArr);
            String str = i2 <= 0 ? "" : new String(bArr, 0, i2, "UTF-8");
            try {
                fileInputStream.close();
            } catch (Throwable th) {
            }
            return str;
        } catch (Throwable th2) {
            try {
                fileInputStream.close();
            } catch (Throwable th3) {
            }
            throw th2;
        }
    }

    private byte[] readAssetBytes(String str) {
        InputStream inputStreamOpen;
        try {
            inputStreamOpen = this.assets.open(str);
            try {
                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                byte[] bArr = new byte[8192];
                while (true) {
                    int i = inputStreamOpen.read(bArr);
                    if (i <= 0) {
                        break;
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
                byte[] byteArray = byteArrayOutputStream.toByteArray();
                if (inputStreamOpen != null) {
                    try {
                        inputStreamOpen.close();
                    } catch (Throwable th) {
                    }
                }
                return byteArray;
            } catch (Throwable th2) {
                if (inputStreamOpen != null) {
                    try {
                        inputStreamOpen.close();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            }
        } catch (Throwable th4) {
            inputStreamOpen = null;
        }
    }

    private boolean legacyAuthorized(String str) {
        String strTrim;
        if (str == null || this.legacyToken == null || this.legacyToken.length() == 0) {
            return false;
        }
        String[] strArrSplit = str.split(";");
        int length = strArrSplit.length;
        int i = 0;
        while (true) {
            if (i >= length) {
                strTrim = null;
                break;
            }
            String strTrim2 = strArrSplit[i].trim();
            if (!strTrim2.startsWith("wb_legacy=")) {
                i++;
            } else {
                strTrim = strTrim2.substring("wb_legacy=".length()).trim();
                break;
            }
        }
        if (strTrim == null || strTrim.length() == 0) {
            return false;
        }
        String str2 = this.legacyToken;
        int length2 = strTrim.length() ^ str2.length();
        int iMin = Math.min(strTrim.length(), str2.length());
        for (int i2 = 0; i2 < iMin; i2++) {
            length2 |= strTrim.charAt(i2) ^ str2.charAt(i2);
        }
        return length2 == 0;
    }

    public String token() {
        return this.coreToken;
    }

    private static String kbExtractorLastError() {
        String strLastError;
        KbExtractor kbExtractor = KB_EXTRACTOR;
        return (kbExtractor == null || (strLastError = kbExtractor.lastError()) == null) ? "" : strLastError;
    }
}
