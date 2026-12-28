package com.local.workbench;

/**
 * App 内离线语音识别（2026-12-18）：不再依赖手机上的 DSH 本机引擎 / 127.0.0.1:8792。
 * 用 sherpa-onnx（v2.0.4，JNI 库打进 APK 的 lib/arm64-v8a；Kotlin 运行时打进 classes3.dex），
 * 模型文件放 App 外部私有目录：
 *   /sdcard/Android/data/com.local.workbench/files/asr-sensevoice/{model.int8.onnx, tokens.txt}
 * （SenseVoiceSmall int8，GitHub k2-fsa/sherpa-onnx asr-models 发布包）。
 * 入口：MainActivity.access$1500 改为直接调 transcribe(act, wav)；结果仍走 MainActivity.evalVoiceResult(...)。
 * 注意：evalVoiceResult 在 dex 里是 private，MainActivity 里所有调用都是 invoke-direct；不能把它改 public
 * （会 IncompatibleClassChangeError，2026-12-18 22:33 踩过）。这里用反射调用同一个类里的私有方法。
 */
import android.util.Log;

import com.k2fsa.sherpa.onnx.OfflineModelConfig;
import com.k2fsa.sherpa.onnx.OfflineRecognizer;
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig;
import com.k2fsa.sherpa.onnx.OfflineRecognizerResult;
import com.k2fsa.sherpa.onnx.OfflineSenseVoiceModelConfig;
import com.k2fsa.sherpa.onnx.OfflineStream;

import java.io.File;
import java.lang.reflect.Method;

public final class PcVoiceAsr {
    private static final String TAG = "WB-VoiceAsr";
    /* 模型文件直接放 App 外部私有目录 files/ 根下：adb shell 不能在其下新建子目录（FUSE 归属 shell，App 看不见），
       文件放 App 自己拥有的 files/ 里可读。路径：/sdcard/Android/data/com.local.workbench/files/asr-model.int8.onnx
       + asr-tokens.txt（2026-12-18 22:36 实测坑）。 */
    private static final String MODEL_NAME = "asr-model.int8.onnx";
    private static final String TOKENS_NAME = "asr-tokens.txt";
    private static final Object LOCK = new Object();
    private static OfflineRecognizer rec;
    private static volatile Method evalMethod;
    private static volatile java.lang.reflect.Field fTranscribing;

    /* 2026-12-18 23:05 用户报「一直在识别」根因：原 HTTP transcribeWav 每次结束会置
       MainActivity.voiceTranscribing=false（jadx 498/510/521…）；我们改走 PcVoiceAsr 后忘了复位，
       导致第一次成功后再按语音，startVoiceInput() 看到 voiceTranscribing==true 直接 return（不启动录音），
       UI 停在「正在听/正在识别」直到 watchdog。这里每次回调前必须复位。 */
    private static void clearTranscribing(MainActivity act) {
        try {
            java.lang.reflect.Field f = fTranscribing;
            if (f == null) {
                f = MainActivity.class.getDeclaredField("voiceTranscribing");
                f.setAccessible(true);
                fTranscribing = f;
            }
            if (f.getBoolean(act)) f.setBoolean(act, false);
        } catch (Throwable t) {
            Log.e(TAG, "clear voiceTranscribing failed", t);
        }
    }

    private static void report(MainActivity act, String status, String text, String msg) {
        clearTranscribing(act);
        emit(act, status, text, msg);
    }

    private PcVoiceAsr() {
    }

    /* 2026-12-19 Sprint1：LocalServer.apiPcSessionLast 转发 PC 会话时保留消息 ts（历史消息时间戳）。
       PC sessions 消息 {role,content,ts}；旧壳只搬 role/content，手机画不出历史时间。 */
    public static void copyTs(org.json.JSONObject src, org.json.JSONObject dst) {
        if (src == null || dst == null) return;
        try {
            double d = src.optDouble("ts", Double.NaN);
            if (!Double.isNaN(d) && d > 0) dst.put("ts", d);
        } catch (Throwable t) {
            // 忽略：单个消息没 ts 不影响其它字段
        }
    }

    private static void emit(MainActivity act, String status, String text, String message) {
        try {
            Method m = evalMethod;
            if (m == null) {
                m = MainActivity.class.getDeclaredMethod("evalVoiceResult", String.class, String.class, String.class);
                m.setAccessible(true);
                evalMethod = m;
            }
            m.invoke(act, status, text, message);
        } catch (Throwable t) {
            Log.e(TAG, "emit evalVoiceResult failed", t);
        }
    }

    private static boolean hasModel(File dir) {
        return dir != null && new File(dir, MODEL_NAME).isFile() && new File(dir, TOKENS_NAME).isFile();
    }

    private static File modelDir(MainActivity act) {
        /* 主位置：App 内部私有目录 /data/user/0/com.local.workbench/files/asr-voice/（adb run-as 一次性灌入；
           FUSE 的 Android/data 外部目录 App 看不到 adb shell 放进去的文件 —— 22:38 实测坑）。 */
        File internal = new File(act.getFilesDir(), "asr-voice");
        if (hasModel(internal)) return internal;
        File ext = null;
        try {
            ext = act.getExternalFilesDir(null);
        } catch (Throwable t) {
        }
        if (ext != null) {
            File e1 = new File(ext, "asr-voice");
            if (hasModel(e1)) return e1;
            if (hasModel(ext)) return ext;
        }
        return internal;
    }

    /** 与壳体原 transcribeWav(byte[]) 的调用时机相同（录音线程已停、wav 已就绪）。 */
    public static void transcribe(MainActivity act, byte[] wav) {
        if (act == null) return;
        long t0 = System.currentTimeMillis();
        try {
            File dir = modelDir(act);
            File model = new File(dir, MODEL_NAME);
            File tokens = new File(dir, TOKENS_NAME);
            if (!model.isFile() || !tokens.isFile()) {
                report(act, "unavailable", "", "本机离线语音模型未就绪：缺少 " + model.getAbsolutePath() + "（放好模型后重试）");
                return;
            }
            float[] samples = wavToFloat(wav);
            if (samples.length < 1600) {
                report(act, "error", "", "录音太短，再说一句试试");
                return;
            }
            OfflineRecognizer recognizer = getRecognizer(act, model, tokens);
            long t1 = System.currentTimeMillis();
            OfflineStream stream = recognizer.createStream();
            String text;
            String lang = "";
            try {
                stream.acceptWaveform(samples, 16000);
                recognizer.decode(stream);
                OfflineRecognizerResult r = recognizer.getResult(stream);
                text = (r == null || r.getText() == null) ? "" : r.getText().trim();
                if (r != null && r.getLang() != null) lang = r.getLang();
            } finally {
                try {
                    stream.release();
                } catch (Throwable t) {
                }
            }
            long t2 = System.currentTimeMillis();
            Log.i(TAG, "in-app ASR done lang=" + lang + " chars=" + text.length()
                    + " audio_s=" + (samples.length / 16000.0) + " init_ms=" + (t1 - t0)
                    + " decode_ms=" + (t2 - t1) + " text=" + text);
            report(act, "ok", text, "");
        } catch (Throwable t) {
            Log.e(TAG, "in-app ASR failed", t);
            String m = t.getMessage();
            report(act, "error", "", "本机离线语音识别失败：" + ((m == null || m.length() == 0) ? t.toString() : m));
        }
    }

    private static OfflineRecognizer getRecognizer(MainActivity act, File model, File tokens) throws Exception {
        synchronized (LOCK) {
            if (rec != null) return rec;
            OfflineRecognizerConfig cfg = new OfflineRecognizerConfig();
            try {
                cfg.getFeatConfig().setSampleRate(16000);
                cfg.getFeatConfig().setFeatureDim(80);
            } catch (Throwable t) {
            }
            OfflineModelConfig mc = cfg.getModelConfig();
            mc.setTokens(tokens.getAbsolutePath());
            mc.setNumThreads(2);
            mc.setProvider("cpu");
            mc.setDebug(false);
            OfflineSenseVoiceModelConfig sv = new OfflineSenseVoiceModelConfig();
            sv.setModel(model.getAbsolutePath());
            sv.setLanguage("zh");
            sv.setUseInverseTextNormalization(true);
            mc.setSenseVoice(sv);
            cfg.setModelConfig(mc);
            try {
                cfg.setDecodingMethod("greedy_search");
            } catch (Throwable t) {
            }
            long t0 = System.currentTimeMillis();
            OfflineRecognizer r = createRecognizerFromFile(cfg);
            Log.i(TAG, "sherpa recognizer loaded ms=" + (System.currentTimeMillis() - t0) + " model=" + model.getAbsolutePath());
            rec = r;
            return rec;
        }
    }

    /* sherpa-onnx 2.0.4 的 Java 公开构造只有 OfflineRecognizer(AssetManager, cfg) → JNI newFromAsset，
       它用 AssetManager 校验路径，文件系统绝对路径会报 "tokens ... does not exist"（22:43/22:46 实测）。
       JNI 里另有 newFromFile(cfg)（按文件系统校验），但 Java 侧是 private native。
       办法：sun.misc.Unsafe.allocateInstance 绕过构造，反射调 private newFromFile(cfg) 拿指针，写回 ptr 字段。 */
    private static OfflineRecognizer createRecognizerFromFile(OfflineRecognizerConfig cfg) throws Exception {
        Class<?> cls = OfflineRecognizer.class;
        Class<?> unsafeCls = Class.forName("sun.misc.Unsafe");
        java.lang.reflect.Field uf = unsafeCls.getDeclaredField("theUnsafe");
        uf.setAccessible(true);
        Object unsafe = uf.get(null);
        java.lang.reflect.Method alloc = unsafeCls.getMethod("allocateInstance", Class.class);
        OfflineRecognizer r = (OfflineRecognizer) alloc.invoke(unsafe, cls);
        java.lang.reflect.Method nf = cls.getDeclaredMethod("newFromFile", OfflineRecognizerConfig.class);
        nf.setAccessible(true);
        Object ptrObj = nf.invoke(r, cfg);
        long ptr = ptrObj instanceof Long ? ((Long) ptrObj).longValue() : 0L;
        if (ptr == 0L) throw new IllegalStateException("sherpa newFromFile 返回 0（配置/模型无效）");
        java.lang.reflect.Field pf = cls.getDeclaredField("ptr");
        pf.setAccessible(true);
        pf.setLong(r, ptr);
        try {
            java.lang.reflect.Field cf = cls.getDeclaredField("config");
            cf.setAccessible(true);
            cf.set(r, cfg);
        } catch (Throwable t) {
        }
        return r;
    }

    private static float[] wavToFloat(byte[] wav) {
        if (wav == null) return new float[0];
        int off = 0;
        int end = wav.length;
        if (wav.length > 44 && wav[0] == 'R' && wav[1] == 'I' && wav[2] == 'F' && wav[3] == 'F') {
            off = 44;
            int p = 12;
            while (p + 8 <= wav.length) {
                int sz = (wav[p + 4] & 0xff) | ((wav[p + 5] & 0xff) << 8) | ((wav[p + 6] & 0xff) << 16) | ((wav[p + 7] & 0xff) << 24);
                if (wav[p] == 'd' && wav[p + 1] == 'a' && wav[p + 2] == 't' && wav[p + 3] == 'a') {
                    off = p + 8;
                    if (sz > 0 && off + sz <= wav.length) end = off + sz;
                    break;
                }
                if (sz < 0) break;
                p += 8 + sz + (sz & 1);
            }
        }
        if (off >= end) return new float[0];
        int n = (end - off) / 2;
        float[] out = new float[n];
        for (int i = 0; i < n; i++) {
            int lo = wav[off + 2 * i] & 0xff;
            int hi = wav[off + 2 * i + 1];
            short v = (short) ((hi << 8) | lo);
            out[i] = v / 32768.0f;
        }
        return out;
    }
}
