package com.local.workbench;

import android.content.Context;
import android.util.Log;
import com.mobiinfer.demo.LlamaEngine;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStreamWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class LocalMobi {
    public static final int CONTEXT_SIZE = 4096;
    public static final String EXPERTS_DIR = "/sdcard/DSH-Go/models/mobiinfer/qwen4-35b-a3b-q2k/experts-htp-tiled";
    private static final String LOG_FILE = "/sdcard/DSH-Go/mobi-engine.log";
    public static final int MEMORY_BUDGET_MB = 10200;
    public static final String MODEL_DIR = "/sdcard/DSH-Go/models/mobiinfer/qwen4-35b-a3b-q2k";
    public static final String MODEL_FILE = "/sdcard/DSH-Go/models/mobiinfer/qwen4-35b-a3b-q2k/models/qwen4-les-hexagon.gguf";
    public static final int PORT = 8080;
    public static final String ROOT = "/sdcard/DSH-Go/models/mobiinfer";
    private static final String TAG = "WB-LocalMobi";
    private static LlamaEngine engine;
    private static final Object LOCK = new Object();
    private static volatile String state = "idle";
    private static volatile String detail = "";
    private static volatile int apiPort = 0;
    private static volatile boolean started = false;

    private LocalMobi() {
    }

    public static String status() {
        return state + "|" + detail + "|" + apiPort;
    }

    public static boolean isReady() {
        return "ready".equals(state) && apiPort > 0;
    }

    static void log(String str) {
        try {
            String str2 = new SimpleDateFormat("MM-dd HH:mm:ss", Locale.US).format(new Date()) + " " + str + "\n";
            Log.i(TAG, str);
            File file = new File(LOG_FILE);
            File parentFile = file.getParentFile();
            if (parentFile != null && !parentFile.exists()) {
                parentFile.mkdirs();
            }
            OutputStreamWriter outputStreamWriter = new OutputStreamWriter(new FileOutputStream(file, true), "UTF-8");
            outputStreamWriter.write(str2);
            outputStreamWriter.close();
        } catch (Throwable th) {
        }
    }

    public static void startAsync(final Context context) {
        synchronized (LOCK) {
            if (started) {
                return;
            }
            started = true;
            Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.LocalMobi.1
                @Override // java.lang.Runnable
                public void run() {
                    try {
                        LocalMobi.startNow(context.getApplicationContext());
                    } catch (Throwable th) {
                        String unused = LocalMobi.state = "error";
                        String unused2 = LocalMobi.detail = "uncaught: " + th;
                        LocalMobi.log("FATAL " + th);
                    }
                }
            }, "wb-mobi-engine");
            thread.setDaemon(true);
            thread.start();
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static void startNow(Context context) {
        state = "loading";
        detail = "preparing";
        log("start: libs=" + context.getApplicationInfo().nativeLibraryDir + " model=" + MODEL_FILE);
        if (!new File(MODEL_FILE).isFile()) {
            state = "nostart";
            detail = "找不到模型: /sdcard/DSH-Go/models/mobiinfer/qwen4-35b-a3b-q2k/models/qwen4-les-hexagon.gguf";
            log(detail);
            return;
        }
        try {
            if (LlamaEngine.LOAD_ERROR != null) {
                state = "error";
                detail = "loadLibrary: " + LlamaEngine.LOAD_ERROR;
                log("ERROR " + detail);
                return;
            }
            engine = new LlamaEngine();
            try {
                engine.init(context.getApplicationInfo().nativeLibraryDir, true);
                log("init ok backend=" + engine.nativeGetActiveBackend() + " desc=" + engine.nativeGetBackendDescription());
                try {
                    engine.nativeSetCacheDir(context.getCacheDir().getAbsolutePath());
                } catch (Throwable th) {
                }
                try {
                    engine.setElasticResizeEnabledNative(false);
                } catch (Throwable th2) {
                }
                try {
                    engine.setDmaPaceModeNative(0);
                } catch (Throwable th3) {
                }
                detail = "loading model";
                long jCurrentTimeMillis = System.currentTimeMillis();
                int iLoad = engine.load(MODEL_FILE, EXPERTS_DIR, MEMORY_BUDGET_MB, 4096);
                if (iLoad != 0) {
                    state = "error";
                    detail = "load rc=" + iLoad + " " + safe(engine.lastErrorNative());
                    log("ERROR " + detail);
                    return;
                }
                log("load ok in " + (System.currentTimeMillis() - jCurrentTimeMillis) + " ms");
                detail = "prepare";
                int iPrepare = engine.prepare();
                if (iPrepare != 0) {
                    state = "error";
                    detail = "prepare rc=" + iPrepare + " " + safe(engine.lastErrorNative());
                    log("ERROR " + detail);
                    return;
                }
                log("prepare ok, starting local api on 8080");
                int iStartLocalApiNative = engine.startLocalApiNative(PORT, "");
                if (iStartLocalApiNative <= 0) {
                    state = "error";
                    detail = "startLocalApi=" + iStartLocalApiNative + " " + safe(engine.lastErrorNative());
                    log("ERROR " + detail);
                } else {
                    apiPort = iStartLocalApiNative;
                    state = "ready";
                    detail = "backend=" + engine.nativeGetActiveBackend() + " " + engine.nativeGetBackendDescription();
                    log("READY port=" + iStartLocalApiNative + " " + detail);
                }
            } catch (Throwable th4) {
                state = "error";
                detail = "engine: " + th4;
                log("ERROR " + detail + "\n" + Log.getStackTraceString(th4));
            }
        } catch (Throwable th5) {
            state = "error";
            detail = "new engine: " + th5;
            log("ERROR " + detail);
        }
    }

    private static String safe(String str) {
        return str == null ? "" : str;
    }

    public static void stop() {
        try {
            if (engine != null) {
                engine.stopLocalApiNative();
                engine.unload();
                engine.shutdown();
            }
        } catch (Throwable th) {
        }
        apiPort = 0;
        state = "idle";
        synchronized (LOCK) {
            started = false;
        }
    }
}
