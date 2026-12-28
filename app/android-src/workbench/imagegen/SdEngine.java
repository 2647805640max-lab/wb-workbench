package com.local.workbench.imagegen;

import android.util.Log;
import com.local.workbench.kernel.EffectJournal;
import java.io.File;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class SdEngine {
    public static final String FILE_DIT = "moss_image_sft_q3_k.gguf";
    public static final String FILE_LLM = "Qwen3.5-9B-Q3_K_M.gguf";
    public static final String FILE_TOK = "tokenizer.json";
    public static final String FILE_VAE = "flux2_ae.safetensors";
    public static final String MODEL_DIR = "/sdcard/Documents/DSH-Plugins/models/moss";
    private static volatile boolean libOk;
    private static volatile boolean libTried;
    private static volatile boolean loading;
    private static volatile int state = -1;
    private static volatile String lastError = "";

    public static final class Result {
        public long elapsedMs;
        public String message = "";
        public boolean ok;
        public byte[] png;
    }

    private static native void nativeCancel();

    private static native void nativeFree();

    private static native byte[] nativeGenerate(String str, String str2, int i, int i2, int i3, float f, long j);

    private static native String nativeInit(String str, String str2, String str3, String str4, int i, int i2);

    private static native int[] nativeProgress();

    private static native boolean nativeReady();

    private static native String nativeVersion();

    private SdEngine() {
    }

    private static synchronized boolean lib() {
        if (libTried) {
            return libOk;
        }
        libTried = true;
        try {
            System.loadLibrary("sdjni");
            libOk = true;
        } catch (Throwable th) {
            libOk = false;
            lastError = "没有本机生图引擎（libsdjni.so 未随包安装）：" + th.getMessage();
        }
        return libOk;
    }

    public static String version() {
        if (!lib()) {
            return "";
        }
        try {
            return nativeVersion();
        } catch (Throwable th) {
            return "";
        }
    }

    public static JSONObject status() {
        JSONObject jSONObject = new JSONObject();
        try {
            boolean zLib = lib();
            List<String> listMissingFiles = missingFiles();
            boolean z = zLib && listMissingFiles.isEmpty();
            jSONObject.put("libPresent", zLib);
            jSONObject.put("ready", ready());
            jSONObject.put("loadable", z);
            jSONObject.put("loading", loading);
            jSONObject.put(EffectJournal.KIND_STATE, state);
            if (lastError != null && lastError.length() > 0) {
                jSONObject.put("error", lastError);
            }
            File file = new File(MODEL_DIR);
            jSONObject.put("modelDir", MODEL_DIR);
            jSONObject.put("modelDirExists", file.isDirectory());
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put(FILE_DIT, sizeOf(new File(file, FILE_DIT)));
            jSONObject2.put(FILE_LLM, sizeOf(new File(file, FILE_LLM)));
            jSONObject2.put(FILE_VAE, sizeOf(new File(file, FILE_VAE)));
            jSONObject2.put(FILE_TOK, sizeOf(new File(file, FILE_TOK)));
            jSONObject.put("files", jSONObject2);
            jSONObject.put("missing", listMissingFiles.toString());
            if (lib()) {
                jSONObject.put("version", version());
                int[] iArrProgress = progress();
                jSONObject.put("progressStep", iArrProgress[0]);
                jSONObject.put("progressTotal", iArrProgress[1]);
            }
        } catch (Throwable th) {
            try {
                jSONObject.put("error", String.valueOf(th));
            } catch (Throwable th2) {
            }
        }
        return jSONObject;
    }

    private static long sizeOf(File file) {
        if (file != null) {
            try {
                if (file.isFile()) {
                    return file.length();
                }
                return 0L;
            } catch (Throwable th) {
                return 0L;
            }
        }
        return 0L;
    }

    private static List<String> missingFiles() {
        ArrayList arrayList = new ArrayList();
        File file = new File(MODEL_DIR);
        String[] strArr = {FILE_DIT, FILE_LLM, FILE_VAE, FILE_TOK};
        for (int i = 0; i < 4; i++) {
            String str = strArr[i];
            File file2 = new File(file, str);
            if (!file2.isFile() || file2.length() < 1024) {
                arrayList.add(str);
            }
        }
        return arrayList;
    }

    public static boolean libPresent() {
        return lib();
    }

    public static boolean ready() {
        return state == 0;
    }

    public static boolean isLoading() {
        return loading;
    }

    public static synchronized void preloadAsync(final int i) {
        if (state != 0 && !loading) {
            loading = true;
            Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.imagegen.SdEngine.1
                @Override // java.lang.Runnable
                public void run() {
                    try {
                        SdEngine.load(i > 0 ? i : 4);
                    } finally {
                        boolean unused = SdEngine.loading = false;
                    }
                }
            }, "sd-preload");
            thread.setDaemon(true);
            thread.start();
        }
    }

    public static String lastError() {
        return lastError == null ? "" : lastError;
    }

    public static synchronized boolean load(int i) {
        if (state == 0) {
            return true;
        }
        loading = true;
        if (!lib()) {
            state = 1;
            return false;
        }
        List<String> listMissingFiles = missingFiles();
        if (!listMissingFiles.isEmpty()) {
            state = 2;
            lastError = "缺少模型文件：" + listMissingFiles.toString() + "（放到 " + MODEL_DIR + "）";
            return false;
        }
        File file = new File(MODEL_DIR);
        long jCurrentTimeMillis = System.currentTimeMillis();
        String absolutePath = new File(file, FILE_DIT).getAbsolutePath();
        String absolutePath2 = new File(file, FILE_LLM).getAbsolutePath();
        String absolutePath3 = new File(file, FILE_VAE).getAbsolutePath();
        String absolutePath4 = new File(file, FILE_TOK).getAbsolutePath();
        if (i <= 0) {
            i = 4;
        }
        String strNativeInit = nativeInit(absolutePath, absolutePath2, absolutePath3, absolutePath4, i, 0);
        if (strNativeInit != null && strNativeInit.length() != 0) {
            state = 3;
            lastError = strNativeInit;
            loading = false;
            return false;
        }
        state = 0;
        lastError = "";
        Log.i("sdengine", "模型加载完成，耗时 " + (System.currentTimeMillis() - jCurrentTimeMillis) + " ms");
        loading = false;
        return true;
    }

    public static synchronized void unload() {
        if (lib()) {
            try {
                nativeFree();
            } catch (Throwable th) {
            }
            state = -1;
        }
    }

    public static Result generate(String str, int i, int i2, int i3, float f, long j) {
        Result result = new Result();
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (!load(4)) {
            result.message = lastError;
            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
            return result;
        }
        try {
            byte[] bArrNativeGenerate = nativeGenerate(str, "", i, i2, i3, f, j);
            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
            if (bArrNativeGenerate != null && bArrNativeGenerate.length != 0) {
                result.ok = true;
                result.png = bArrNativeGenerate;
                return result;
            }
            result.message = "本机生成失败（内存不足或模型与参数不匹配，可看 logcat: sdjni）";
            return result;
        } catch (Throwable th) {
            result.message = "本机生成异常：" + th;
            result.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
            return result;
        }
    }

    public static void cancel() {
        if (lib()) {
            try {
                nativeCancel();
            } catch (Throwable th) {
            }
        }
    }

    public static int[] progress() {
        if (!lib()) {
            return new int[]{0, 0};
        }
        try {
            int[] iArrNativeProgress = nativeProgress();
            return (iArrNativeProgress == null || iArrNativeProgress.length < 2) ? new int[]{0, 0} : iArrNativeProgress;
        } catch (Throwable th) {
            return new int[]{0, 0};
        }
    }
}
