package com.local.workbench.kb;

import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.NativeLlama;
import java.io.File;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class KbExtractor {
    public static final String CORRECTION = "上一次输出不符合要求。请直接输出 JSON 对象：第一个字符是 {，最后一个字符是 }，不要解释、不要代码块。points 3-6 条，bullets/misconceptions/terms 为数组。";
    public static final int DEFAULT_CTX = 4096;
    public static final String DEFAULT_MODEL_DIR = "/sdcard/Documents/DSH-Plugins/models";
    public static final int DEFAULT_THREADS = 4;
    public static final long DEFAULT_TIMEOUT_MS = 25000;
    public static final int MAX_ATTEMPTS = 3;
    public static final int MAX_INPUT_CHARS = 2600;
    public static final int MAX_TOKENS = 768;
    public static final String MODEL_FILE_NAME = "Qwen3.5-0.8B-Q4_K_M-kb-extract.gguf";
    public static final int POINTS_MAX = 12;
    public static final int SHORT_INPUT_CHARS = 1200;
    public static final int SUMMARY_MAX_CHARS = 300;
    public static final String SYSTEM = "你是知识库抽取器。读一段正文，输出严格 JSON，不要解释、不要代码块。\n输出格式：{\"points\":[{\"title\":\"≤40字\",\"summary\":\"1-2句\",\"bullets\":[\"子要点\"]}],\"misconceptions\":[\"原文提到的误区\"],\"terms\":[\"术语\"]}\n规则：只抽取原文出现过的内容，禁止编造；points 3-6 条；bullets 没有就空数组；misconceptions 原文没写就空数组；terms 有就写、没有就空数组；不要输出思考过程。";
    public static final float TEMPERATURE = 0.0f;
    public static final int TITLE_MAX_CHARS = 40;
    private static volatile File privateModelDir;
    private volatile String lastError = "";
    private NativeLlama llm;
    private volatile boolean loaded;
    private ExecutorService worker;

    public static final class Point {
        public final List<String> bullets;
        public final String summary;
        public final String title;

        Point(String str, String str2, List<String> list) {
            this.title = str == null ? "" : str;
            this.summary = str2 == null ? "" : str2;
            this.bullets = list == null ? new ArrayList() : new ArrayList(list);
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, this.title);
                jSONObject.put("summary", this.summary);
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; i < this.bullets.size(); i++) {
                    jSONArray.put(this.bullets.get(i));
                }
                jSONObject.put("bullets", jSONArray);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class ExtractionResult {
        public int attempts;
        public final boolean degraded;
        public long elapsedMs;
        public String failReason;
        public final List<String> misconceptions;
        public final boolean ok;
        public final List<Point> points;
        public final String rawText;
        public final List<String> terms;

        ExtractionResult(boolean z, boolean z2, List<Point> list, List<String> list2, List<String> list3, String str, long j) {
            this.ok = z;
            this.degraded = z2;
            this.points = list == null ? new ArrayList() : new ArrayList(list);
            this.misconceptions = list2 == null ? new ArrayList() : new ArrayList(list2);
            this.terms = list3 == null ? new ArrayList() : new ArrayList(list3);
            this.rawText = str == null ? "" : str;
            this.elapsedMs = j;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("ok", this.ok);
                jSONObject.put("degraded", this.degraded);
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; i < this.points.size(); i++) {
                    jSONArray.put(this.points.get(i).toJson());
                }
                jSONObject.put("points", jSONArray);
                JSONArray jSONArray2 = new JSONArray();
                for (int i2 = 0; i2 < this.misconceptions.size(); i2++) {
                    jSONArray2.put(this.misconceptions.get(i2));
                }
                jSONObject.put("misconceptions", jSONArray2);
                JSONArray jSONArray3 = new JSONArray();
                for (int i3 = 0; i3 < this.terms.size(); i3++) {
                    jSONArray3.put(this.terms.get(i3));
                }
                jSONObject.put("terms", jSONArray3);
                jSONObject.put("rawText", this.rawText);
                jSONObject.put("elapsedMs", this.elapsedMs);
                jSONObject.put("attempts", this.attempts);
                jSONObject.put("failReason", this.failReason == null ? "" : this.failReason);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static void setPrivateModelDir(File file) {
        privateModelDir = file;
    }

    public static String defaultModelPath() {
        try {
            File file = privateModelDir;
            if (file != null) {
                File file2 = new File(file, MODEL_FILE_NAME);
                if (file2.isFile()) {
                    return file2.getAbsolutePath();
                }
                File file3 = new File(new File(file, "models"), MODEL_FILE_NAME);
                if (file3.isFile()) {
                    return file3.getAbsolutePath();
                }
            }
        } catch (Throwable th) {
        }
        return new File(DEFAULT_MODEL_DIR, MODEL_FILE_NAME).getAbsolutePath();
    }

    public static boolean modelInstalled() {
        try {
            File file = new File(defaultModelPath());
            return file.isFile() && file.length() > 0;
        } catch (Throwable th) {
            return false;
        }
    }

    public boolean isLoaded() {
        return this.loaded;
    }

    public String lastError() {
        return this.lastError == null ? "" : this.lastError;
    }

    public synchronized boolean load(String str, int i, int i2) {
        unload();
        if (str != null) {
            try {
                if (str.trim().length() != 0) {
                    File file = new File(str.trim());
                    if (file.isFile() && file.length() > 0) {
                        if (!NativeLlama.available()) {
                            this.lastError = "原生推理库不可用（" + NativeLlama.loadError() + "）";
                            return false;
                        }
                        if (this.llm == null) {
                            this.llm = new NativeLlama();
                        }
                        NativeLlama nativeLlama = this.llm;
                        String absolutePath = file.getAbsolutePath();
                        if (i <= 0) {
                            i = 4;
                        }
                        if (i2 <= 0) {
                            i2 = 4096;
                        }
                        if (!nativeLlama.load(absolutePath, i, i2, false)) {
                            this.lastError = "模型加载失败：" + file.getName();
                            return false;
                        }
                        this.loaded = true;
                        this.lastError = "";
                        return true;
                    }
                    this.lastError = "模型文件不存在：" + str;
                    return false;
                }
            } catch (Throwable th) {
                this.lastError = "模型加载异常：" + th;
                this.loaded = false;
                return false;
            }
        }
        this.lastError = "没有给模型路径";
        return false;
    }

    public boolean loadDefault(int i, int i2) {
        return load(defaultModelPath(), i, i2);
    }

    public synchronized void unload() {
        try {
            if (this.llm != null) {
                this.llm.free();
            }
        } catch (Throwable th) {
        }
        this.loaded = false;
        ExecutorService executorService = this.worker;
        this.worker = null;
        if (executorService != null) {
            try {
                executorService.shutdownNow();
            } catch (Throwable th2) {
            }
        }
    }

    public ExtractionResult extract(String str, String str2, String str3, long j, int i) {
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (!this.loaded) {
            return fail("模型未加载", "", 0, jCurrentTimeMillis);
        }
        String str4 = "";
        String strTrim = str3 == null ? "" : str3.trim();
        if (strTrim.length() == 0) {
            return fail("输入正文为空", "", 0, jCurrentTimeMillis);
        }
        int iMin = i <= 0 ? 3 : Math.min(i, 3);
        long j2 = j <= 0 ? DEFAULT_TIMEOUT_MS : j;
        String str5 = "未知原因";
        int i2 = 1;
        while (i2 <= iMin) {
            String strGenerateOnce = generateOnce(buildPrompt(str, str2, truncate(strTrim, i2 >= 3 ? 1200 : 2600), i2 >= 2), j2);
            if (strGenerateOnce == null) {
                str5 = "第 " + i2 + " 次生成失败或超时";
            } else {
                ExtractionResult extractionResult = parse(strGenerateOnce);
                if (extractionResult == null || !extractionResult.ok) {
                    str5 = "第 " + i2 + " 次输出不是合法 JSON";
                    str4 = strGenerateOnce;
                } else {
                    extractionResult.attempts = i2;
                    extractionResult.elapsedMs = System.currentTimeMillis() - jCurrentTimeMillis;
                    return extractionResult;
                }
            }
            i2++;
        }
        return fail(str5, str4, iMin, jCurrentTimeMillis);
    }

    public ExtractionResult extract(String str, String str2, String str3) {
        return extract(str, str2, str3, DEFAULT_TIMEOUT_MS, 3);
    }

    private String generateOnce(final String str, long j) {
        ExecutorService executorServiceWorker = worker();
        if (executorServiceWorker == null) {
            return null;
        }
        final StringBuilder sb = new StringBuilder();
        final int[] iArr = {-99};
        try {
            Future futureSubmit = executorServiceWorker.submit(new Callable<String>() { // from class: com.local.workbench.kb.KbExtractor.1
                @Override // java.util.concurrent.Callable
                public String call() {
                    try {
                        iArr[0] = KbExtractor.this.llm.generate(str, KbExtractor.MAX_TOKENS, KbExtractor.TEMPERATURE, new NativeLlama.TokenCallback() { // from class: com.local.workbench.kb.KbExtractor.1.1
                            @Override // com.local.workbench.NativeLlama.TokenCallback
                            public void onToken(String str2) {
                                if (str2 != null) {
                                    sb.append(str2);
                                }
                            }
                        });
                    } catch (Throwable th) {
                        iArr[0] = -99;
                    }
                    return sb.toString();
                }
            });
            try {
                String str2 = (String) futureSubmit.get(j, TimeUnit.MILLISECONDS);
                if (iArr[0] < 0) {
                    this.lastError = "generate 返回错误码 " + iArr[0];
                    return null;
                }
                if (str2 != null && str2.trim().length() != 0) {
                    return str2;
                }
                this.lastError = "模型没有吐出内容";
                return null;
            } catch (TimeoutException e) {
                try {
                    futureSubmit.cancel(true);
                } catch (Throwable th) {
                }
                this.lastError = "生成超时（" + j + "ms）";
                return null;
            } catch (Throwable th2) {
                try {
                    futureSubmit.cancel(true);
                } catch (Throwable th3) {
                }
                this.lastError = "生成异常：" + th2;
                return null;
            }
        } catch (Throwable th4) {
            return null;
        }
    }

    private synchronized ExecutorService worker() {
        if (this.worker == null || this.worker.isShutdown()) {
            this.worker = Executors.newSingleThreadExecutor(new ThreadFactory() { // from class: com.local.workbench.kb.KbExtractor.2
                @Override // java.util.concurrent.ThreadFactory
                public Thread newThread(Runnable runnable) {
                    Thread thread = new Thread(runnable, "kb-extract");
                    thread.setDaemon(true);
                    return thread;
                }
            });
        }
        return this.worker;
    }

    public static String buildPrompt(String str, String str2, String str3, boolean z) {
        StringBuilder sb = new StringBuilder();
        sb.append("system\n").append(SYSTEM).append("\n");
        sb.append("user\n").append(userPrompt(str, str2, str3));
        if (z) {
            sb.append("\n").append(CORRECTION);
        }
        sb.append("\n");
        sb.append("assistant\n");
        return sb.toString();
    }

    public static String userPrompt(String str, String str2, String str3) {
        if (str == null) {
            str = "";
        }
        if (str2 == null || str2.trim().length() == 0) {
            str2 = "（无）";
        }
        StringBuilder sbAppend = new StringBuilder().append("书名：").append(str).append("\n片段标题：").append(str2).append("\n原文：\n");
        if (str3 == null) {
            str3 = "";
        }
        return sbAppend.append(str3).toString();
    }

    private static String truncate(String str, int i) {
        if (str == null) {
            return "";
        }
        return str.length() <= i ? str : str.substring(0, i);
    }

    public static ExtractionResult parse(String str) {
        String strExtractJsonObject = extractJsonObject(str);
        if (strExtractJsonObject == null) {
            return null;
        }
        try {
            JSONObject jSONObject = new JSONObject(strExtractJsonObject);
            ArrayList arrayList = new ArrayList();
            JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("points");
            if (jSONArrayOptJSONArray != null) {
                for (int i = 0; i < jSONArrayOptJSONArray.length() && arrayList.size() < 12; i++) {
                    JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject != null) {
                        String strTrim = trim(jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, ""));
                        String strTrim2 = trim(jSONObjectOptJSONObject.optString("summary", ""));
                        if (strTrim.length() != 0 && strTrim2.length() != 0) {
                            ArrayList arrayList2 = new ArrayList();
                            JSONArray jSONArrayOptJSONArray2 = jSONObjectOptJSONObject.optJSONArray("bullets");
                            if (jSONArrayOptJSONArray2 != null) {
                                for (int i2 = 0; i2 < jSONArrayOptJSONArray2.length(); i2++) {
                                    String strTrim3 = trim(jSONArrayOptJSONArray2.optString(i2, ""));
                                    if (strTrim3.length() > 0) {
                                        arrayList2.add(strTrim3);
                                    }
                                }
                            }
                            arrayList.add(new Point(cut(strTrim, 40), cut(strTrim2, 300), arrayList2));
                        }
                    }
                }
            }
            if (arrayList.isEmpty()) {
                return null;
            }
            return new ExtractionResult(true, false, arrayList, stringList(jSONObject.optJSONArray("misconceptions")), stringList(jSONObject.optJSONArray("terms")), str, 0L);
        } catch (Throwable th) {
            return null;
        }
    }

    public static boolean isValidJson(String str) {
        return parse(str) != null;
    }

    public static String extractJsonObject(String str) {
        if (str == null) {
            return null;
        }
        int iIndexOf = str.indexOf("```");
        if (iIndexOf >= 0) {
            int i = iIndexOf + 3;
            int iIndexOf2 = str.indexOf("```", i);
            str = iIndexOf2 > iIndexOf ? str.substring(i, iIndexOf2) : str.substring(i);
        }
        int iIndexOf3 = str.indexOf(123);
        if (iIndexOf3 < 0) {
            return null;
        }
        boolean z = false;
        boolean z2 = false;
        int i2 = 0;
        for (int i3 = iIndexOf3; i3 < str.length(); i3++) {
            char cCharAt = str.charAt(i3);
            if (z) {
                if (z2) {
                    z2 = false;
                } else if (cCharAt == '\\') {
                    z2 = true;
                } else if (cCharAt == '\"') {
                    z = false;
                }
            } else if (cCharAt == '\"') {
                z = true;
            } else if (cCharAt == '{') {
                i2++;
            } else if (cCharAt == '}' && (i2 = i2 - 1) == 0) {
                return str.substring(iIndexOf3, i3 + 1);
            }
        }
        return null;
    }

    private static List<String> stringList(JSONArray jSONArray) {
        ArrayList arrayList = new ArrayList();
        if (jSONArray == null) {
            return arrayList;
        }
        for (int i = 0; i < jSONArray.length(); i++) {
            String strTrim = trim(jSONArray.optString(i, ""));
            if (strTrim.length() > 0) {
                arrayList.add(strTrim);
            }
        }
        return arrayList;
    }

    private static String trim(String str) {
        return str == null ? "" : str.trim();
    }

    private static String cut(String str, int i) {
        if (str == null) {
            return "";
        }
        return str.length() <= i ? str : str.substring(0, i);
    }

    public static String localFallbackSummary(String str) {
        if (str == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        String[] strArrSplit = str.split("(?<=[。！？!?\\n])");
        int i = 0;
        for (int i2 = 0; i2 < strArrSplit.length && i < 5; i2++) {
            String strTrim = strArrSplit[i2] == null ? "" : strArrSplit[i2].trim();
            if (strTrim.length() >= 10) {
                sb.append(strTrim).append("\n");
                i++;
            }
        }
        return sb.toString().trim();
    }

    public static boolean wantsExtraction(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        String[] strArr = {"抽取", "提取要点", "提取出", "结构化", "整理成笔记", "生成笔记", "做成笔记", "转成 json", "转成json", "输出 json", "输出json", "要点提纲", "整理成提纲", "拆成要点", "拆解成要点"};
        for (int i = 0; i < 15; i++) {
            if (strTrim.toLowerCase().contains(strArr[i])) {
                return true;
            }
        }
        return false;
    }

    private ExtractionResult fail(String str, String str2, int i, long j) {
        ExtractionResult extractionResult = new ExtractionResult(false, false, null, null, null, str2, System.currentTimeMillis() - j);
        extractionResult.attempts = i;
        extractionResult.failReason = str;
        this.lastError = str;
        return extractionResult;
    }
}
