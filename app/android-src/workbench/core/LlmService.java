package com.local.workbench.core;

import android.util.Log;
import com.local.workbench.ModelManager;
import com.local.workbench.NativeLlama;
import com.local.workbench.kernel.PluginHost;
import com.local.workbench.pipeline.CloudPayload;
import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class LlmService {
    public static final int CHAT_CTX = 4096;
    public static final int CHAT_QUEUE_MAX = 8;
    public static final long DEFAULT_IDLE_RELEASE_MS = 0;
    public static final int DEFAULT_MAX_TOKENS = 512;
    public static final String DEFAULT_SYSTEM = "你是一个运行在用户手机上的私人助手。回答简洁、准确、中文作答；不确定就直说不知道。";
    public static final double DEFAULT_TEMPERATURE = 0.7d;
    public static final int DEFAULT_TIMEOUT_SECONDS = 60;
    private static final long IDLE_CHECK_INTERVAL_MS = 30000;
    private static final String IM_END = "<|im_end|>";
    private static final String IM_START = "<|im_start|>";
    public static final int MAX_CONCURRENT_CHAT = 2;
    public static final int MAX_GENERATION_FAILURES = 3;
    public static final int MAX_TIMEOUT_SECONDS = 120;
    public static final int MIN_TIMEOUT_SECONDS = 5;
    public static final long QUEUE_WAIT_MS = 2000;
    public static final long SLOT_WAIT_MS = 1000;
    private static final String TAG = "LlmService";
    public static final int TIMEOUT_SECONDS = 120;
    public static final int TOKENS_PER_SECOND_ESTIMATE = 8;
    public static final boolean USE_CHATML_TEMPLATE = true;
    private NativeLlama llama;
    private final Object lock = new Object();
    private final AtomicInteger pending = new AtomicInteger(0);
    private final Set<Job> jobs = Collections.newSetFromMap(new ConcurrentHashMap());
    private final AtomicBoolean abandonedInFlight = new AtomicBoolean(false);
    private int generationFailures = 0;
    private boolean modelReady = false;
    private boolean loadFailed = false;
    private String loadError = null;
    private volatile long idleReleaseMs = 0;
    private volatile long lastUseAt = 0;
    private final ExecutorService worker = Executors.newSingleThreadExecutor(new ThreadFactory() { // from class: com.local.workbench.core.LlmService.1
        @Override // java.util.concurrent.ThreadFactory
        public Thread newThread(Runnable runnable) {
            Thread thread = new Thread(runnable, "core-chat");
            thread.setDaemon(true);
            return thread;
        }
    });
    private final Semaphore slots = new Semaphore(2, true);

    public LlmService() {
        startIdleWatcher();
    }

    public void setIdleReleaseMs(long j) {
        if (j < 0) {
            j = 0;
        }
        this.idleReleaseMs = j;
        if (this.idleReleaseMs > 0) {
            this.lastUseAt = System.currentTimeMillis();
        }
    }

    public long idleReleaseMs() {
        return this.idleReleaseMs;
    }

    private void startIdleWatcher() {
        try {
            Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.core.LlmService.2
                @Override // java.lang.Runnable
                public void run() {
                    while (true) {
                        try {
                            Thread.sleep(30000L);
                            LlmService.this.releaseIfIdle();
                        } catch (InterruptedException e) {
                            return;
                        }
                    }
                }
            }, "core-chat-idle");
            thread.setDaemon(true);
            thread.start();
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void releaseIfIdle() {
        long j = this.idleReleaseMs;
        if (j <= 0) {
            return;
        }
        long j2 = this.lastUseAt;
        if (j2 > 0 && System.currentTimeMillis() - j2 >= j && this.jobs.isEmpty()) {
            synchronized (this.lock) {
                if (!this.modelReady || this.llama == null) {
                    return;
                }
                try {
                    this.llama.free();
                } catch (Throwable th) {
                }
                this.llama = null;
                this.modelReady = false;
            }
        }
    }

    public boolean fileReady() {
        try {
            return NativeLlama.available() && ModelManager.ready();
        } catch (Throwable th) {
            return false;
        }
    }

    public String status() {
        synchronized (this.lock) {
            if (this.modelReady) {
                return "ok";
            }
            if (this.loadFailed) {
                return "error: 模型加载失败";
            }
            if (!NativeLlama.available()) {
                return "unavailable: 原生库未加载";
            }
            try {
                return !ModelManager.ready() ? "unavailable: 模型文件缺失" : "not loaded";
            } catch (Throwable th) {
                return "unavailable: 模型路径不可用";
            }
        }
    }

    public JSONObject chatStream(JSONArray jSONArray, JSONObject jSONObject, final NativeLlama.TokenCallback tokenCallback) {
        Prepared preparedPrepare = prepare(jSONArray, jSONObject);
        if (preparedPrepare == null) {
            return failure("E_INVALID", "消息格式错误");
        }
        final String str = preparedPrepare.prompt;
        final int i = preparedPrepare.maxTokens;
        final double d = preparedPrepare.temperature;
        int i2 = preparedPrepare.timeoutSeconds;
        try {
            if (!tryAcquireSlot(1000L)) {
                return failure("E_UNAVAILABLE", "对话并发已达上限（2），请稍后再试");
            }
            if (this.abandonedInFlight.get()) {
                releaseSlot();
                return failure("E_UNAVAILABLE", "本地模型正忙（上一次生成尚未收尾），请稍后再试");
            }
            final Job job = new Job();
            this.jobs.add(job);
            try {
                if (this.pending.incrementAndGet() > 8) {
                    JSONObject jSONObjectFailure = failure("E_UNAVAILABLE", "对话队列已满，请稍后再试");
                    this.pending.decrementAndGet();
                    this.jobs.remove(job);
                    releaseSlot();
                    return jSONObjectFailure;
                }
                try {
                    try {
                        Future futureSubmit = this.worker.submit(new Callable<JSONObject>() { // from class: com.local.workbench.core.LlmService.3
                            @Override // java.util.concurrent.Callable
                            public JSONObject call() {
                                job.markStarted();
                                return LlmService.this.generate(str, i, d, job, tokenCallback);
                            }
                        });
                        try {
                            long jNanoTime = System.nanoTime();
                            long j = (((long) i2) * 1000000000) + jNanoTime;
                            do {
                                try {
                                    JSONObject jSONObject2 = (JSONObject) futureSubmit.get(200L, TimeUnit.MILLISECONDS);
                                    this.pending.decrementAndGet();
                                    this.jobs.remove(job);
                                    releaseSlot();
                                    return jSONObject2;
                                } catch (TimeoutException e) {
                                    if (job.isAborted()) {
                                        try {
                                            futureSubmit.cancel(true);
                                        } catch (Throwable th) {
                                        }
                                        JSONObject jSONObjectFailure2 = failure(PluginHost.CODE_TIMEOUT, "生成已取消");
                                        this.pending.decrementAndGet();
                                        this.jobs.remove(job);
                                        releaseSlot();
                                        return jSONObjectFailure2;
                                    }
                                    if (!job.started() && System.nanoTime() - jNanoTime > 2000000000) {
                                        job.abort();
                                        try {
                                            futureSubmit.cancel(true);
                                        } catch (Throwable th2) {
                                        }
                                        JSONObject jSONObjectFailure3 = failure("E_UNAVAILABLE", "本地模型正忙（排队超时），请稍后再试");
                                        this.pending.decrementAndGet();
                                        this.jobs.remove(job);
                                        releaseSlot();
                                        return jSONObjectFailure3;
                                    }
                                }
                            } while (System.nanoTime() < j);
                            job.abort();
                            if (job.started()) {
                                this.abandonedInFlight.set(true);
                            }
                            try {
                                futureSubmit.cancel(true);
                            } catch (Throwable th3) {
                            }
                            JSONObject jSONObjectFailure4 = failure(PluginHost.CODE_TIMEOUT, "生成超时（" + i2 + " 秒）");
                            this.pending.decrementAndGet();
                            this.jobs.remove(job);
                            releaseSlot();
                            return jSONObjectFailure4;
                        } catch (InterruptedException e2) {
                            Thread.currentThread().interrupt();
                            JSONObject jSONObjectFailure5 = failure("E_INTERNAL", "对话被中断");
                            this.pending.decrementAndGet();
                            this.jobs.remove(job);
                            releaseSlot();
                            return jSONObjectFailure5;
                        } catch (ExecutionException e3) {
                            JSONObject jSONObjectFailure6 = failure("E_INTERNAL", "生成失败：" + String.valueOf(e3.getCause() == null ? e3 : e3.getCause()));
                            this.pending.decrementAndGet();
                            this.jobs.remove(job);
                            releaseSlot();
                            return jSONObjectFailure6;
                        }
                    } catch (Throwable th4) {
                        th = th4;
                        Log.e(TAG, "对话任务提交失败", th);
                        JSONObject jSONObjectFailure7 = failure("E_UNAVAILABLE", "对话任务提交失败");
                        this.pending.decrementAndGet();
                        this.jobs.remove(job);
                        releaseSlot();
                        return jSONObjectFailure7;
                    }
                } catch (Throwable th5) {
                    th = th5;
                }
            } catch (Throwable th6) {
                this.pending.decrementAndGet();
                this.jobs.remove(job);
                releaseSlot();
                throw th6;
            }
        } catch (InterruptedException e4) {
            Thread.currentThread().interrupt();
            return failure("E_INTERNAL", "对话被中断");
        }
    }

    private Prepared prepare(JSONArray jSONArray, JSONObject jSONObject) {
        double d;
        int i;
        if (jSONArray == null || jSONArray.length() == 0) {
            return null;
        }
        this.lastUseAt = System.currentTimeMillis();
        int i2 = DEFAULT_MAX_TOKENS;
        String str = DEFAULT_SYSTEM;
        if (jSONObject == null) {
            d = 0.7d;
            i = 60;
        } else {
            int iOptInt = jSONObject.optInt("maxTokens", jSONObject.optInt("max_tokens", DEFAULT_MAX_TOKENS));
            if (iOptInt > 0) {
                i2 = iOptInt;
            }
            if (i2 > 4096) {
                i2 = 4096;
            }
            double dOptDouble = jSONObject.optDouble("temperature", 0.7d);
            if (dOptDouble < 0.0d) {
                dOptDouble = 0.0d;
            }
            if (dOptDouble > 2.0d) {
                dOptDouble = 2.0d;
            }
            String strOptString = jSONObject.optString("system", "");
            if (strOptString != null && strOptString.trim().length() > 0) {
                str = strOptString;
            }
            int iOptInt2 = jSONObject.optInt("timeoutSeconds", jSONObject.optInt("timeout_seconds", 60));
            int i3 = iOptInt2 > 0 ? iOptInt2 : 60;
            if (i3 > 120) {
                i3 = 120;
            }
            if (i3 < 5) {
                i = 5;
                d = dOptDouble;
            } else {
                d = dOptDouble;
                i = i3;
            }
        }
        int i4 = i * 8;
        try {
            String strFitPrompt = fitPrompt(jSONArray, str, Math.min(i2, i4));
            int iEstimateTokens = (4096 - estimateTokens(strFitPrompt)) - 16;
            if (iEstimateTokens < 16) {
                iEstimateTokens = 16;
            }
            if (iEstimateTokens <= i2) {
                i2 = iEstimateTokens;
            }
            if (i2 <= i4) {
                i4 = i2;
            }
            return new Prepared(strFitPrompt, i4 < 16 ? 16 : i4, d, i);
        } catch (Throwable th) {
            return null;
        }
    }

    private static final class Prepared {
        final int maxTokens;
        final String prompt;
        final double temperature;
        final int timeoutSeconds;

        Prepared(String str, int i, double d, int i2) {
            this.prompt = str;
            this.maxTokens = i;
            this.temperature = d;
            this.timeoutSeconds = i2;
        }
    }

    public JSONObject chat(JSONArray jSONArray, JSONObject jSONObject) throws Throwable {
        Job job;
        Prepared preparedPrepare = prepare(jSONArray, jSONObject);
        if (preparedPrepare == null) {
            return failure("E_INVALID", "消息格式错误");
        }
        final String str = preparedPrepare.prompt;
        final int i = preparedPrepare.maxTokens;
        final double d = preparedPrepare.temperature;
        int i2 = preparedPrepare.timeoutSeconds;
        try {
            if (!tryAcquireSlot(1000L)) {
                return failure("E_UNAVAILABLE", "对话并发已达上限（2），请稍后再试");
            }
            if (this.abandonedInFlight.get()) {
                releaseSlot();
                return failure("E_UNAVAILABLE", "本地模型正忙（上一次生成尚未收尾），请稍后再试");
            }
            final Job job2 = new Job();
            this.jobs.add(job2);
            try {
                try {
                    if (this.pending.incrementAndGet() > 8) {
                        JSONObject jSONObjectFailure = failure("E_UNAVAILABLE", "对话队列已满，请稍后再试");
                        this.pending.decrementAndGet();
                        this.jobs.remove(job2);
                        releaseSlot();
                        return jSONObjectFailure;
                    }
                    try {
                        Job job3 = job2;
                        try {
                            Future futureSubmit = this.worker.submit(new Callable<JSONObject>() { // from class: com.local.workbench.core.LlmService.4
                                @Override // java.util.concurrent.Callable
                                public JSONObject call() {
                                    job2.markStarted();
                                    return LlmService.this.generate(str, i, d, job2);
                                }
                            });
                            try {
                                long jNanoTime = System.nanoTime();
                                long j = (((long) i2) * 1000000000) + jNanoTime;
                                while (true) {
                                    try {
                                        try {
                                            JSONObject jSONObjectFailure2 = (JSONObject) futureSubmit.get(200L, TimeUnit.MILLISECONDS);
                                            if (jSONObjectFailure2 == null) {
                                                jSONObjectFailure2 = failure("E_INTERNAL", "生成失败");
                                            }
                                            this.pending.decrementAndGet();
                                            this.jobs.remove(job3);
                                            releaseSlot();
                                            return jSONObjectFailure2;
                                        } catch (TimeoutException e) {
                                            try {
                                                if (job3.isAborted()) {
                                                    try {
                                                        futureSubmit.cancel(true);
                                                    } catch (Throwable th) {
                                                    }
                                                    JSONObject jSONObjectFailure3 = failure(PluginHost.CODE_TIMEOUT, "生成已取消");
                                                    this.pending.decrementAndGet();
                                                    this.jobs.remove(job3);
                                                    releaseSlot();
                                                    return jSONObjectFailure3;
                                                }
                                                if (!job3.started() && System.nanoTime() - jNanoTime > 2000000000) {
                                                    job3.abort();
                                                    try {
                                                        futureSubmit.cancel(true);
                                                    } catch (Throwable th2) {
                                                    }
                                                    JSONObject jSONObjectFailure4 = failure("E_UNAVAILABLE", "本地模型正忙（排队超时），请稍后再试");
                                                    this.pending.decrementAndGet();
                                                    this.jobs.remove(job3);
                                                    releaseSlot();
                                                    return jSONObjectFailure4;
                                                }
                                                if (System.nanoTime() >= j) {
                                                    job3.abort();
                                                    if (job3.started()) {
                                                        this.abandonedInFlight.set(true);
                                                    }
                                                    try {
                                                        futureSubmit.cancel(true);
                                                    } catch (Throwable th3) {
                                                    }
                                                    JSONObject jSONObjectFailure5 = failure(PluginHost.CODE_TIMEOUT, "生成超时（" + i2 + " 秒）");
                                                    this.pending.decrementAndGet();
                                                    this.jobs.remove(job3);
                                                    releaseSlot();
                                                    return jSONObjectFailure5;
                                                }
                                                job3 = job3;
                                                jNanoTime = jNanoTime;
                                            } catch (InterruptedException e2) {
                                                job3.abort();
                                                try {
                                                    futureSubmit.cancel(true);
                                                } catch (Throwable th4) {
                                                }
                                                Thread.currentThread().interrupt();
                                                JSONObject jSONObjectFailure6 = failure("E_INTERNAL", "对话被中断");
                                                this.pending.decrementAndGet();
                                                this.jobs.remove(job3);
                                                releaseSlot();
                                                return jSONObjectFailure6;
                                            } catch (Throwable th5) {
                                                th = th5;
                                                Throwable th6 = th;
                                                job3.abort();
                                                try {
                                                    futureSubmit.cancel(true);
                                                } catch (Throwable th7) {
                                                }
                                                Log.e(TAG, "生成失败", th6);
                                                JSONObject jSONObjectFailure7 = failure("E_INTERNAL", "生成失败");
                                                this.pending.decrementAndGet();
                                                this.jobs.remove(job3);
                                                releaseSlot();
                                                return jSONObjectFailure7;
                                            }
                                        }
                                    } catch (TimeoutException e3) {
                                    }
                                    job3 = job3;
                                    jNanoTime = jNanoTime;
                                }
                            } catch (InterruptedException e4) {
                                job3 = job3;
                            } catch (Throwable th8) {
                                th = th8;
                                job3 = job3;
                            }
                        } catch (Throwable th9) {
                            th = th9;
                            job = job3;
                            Log.e(TAG, "对话任务提交失败", th);
                            JSONObject jSONObjectFailure8 = failure("E_UNAVAILABLE", "对话任务提交失败");
                            this.pending.decrementAndGet();
                            this.jobs.remove(job);
                            releaseSlot();
                            return jSONObjectFailure8;
                        }
                    } catch (Throwable th10) {
                        th = th10;
                        job = job2;
                    }
                } catch (Throwable th11) {
                    th = th11;
                }
            } catch (Throwable th12) {
                th = th12;
            }
            this.pending.decrementAndGet();
            this.jobs.remove(job2);
            releaseSlot();
            throw th;
        } catch (InterruptedException e5) {
            Thread.currentThread().interrupt();
            return failure("E_INTERNAL", "对话被中断");
        }
    }

    public boolean cancel() {
        boolean z = false;
        for (Job job : this.jobs) {
            job.abort();
            if (job.started()) {
                this.abandonedInFlight.set(true);
            }
            z = true;
        }
        return z;
    }

    public boolean busy() {
        return !this.jobs.isEmpty();
    }

    public int runningCount() {
        return 2 - this.slots.availablePermits();
    }

    public boolean tryAcquireSlot(long j) throws InterruptedException {
        return j <= 0 ? this.slots.tryAcquire() : this.slots.tryAcquire(j, TimeUnit.MILLISECONDS);
    }

    public void releaseSlot() {
        try {
            this.slots.release();
        } catch (Throwable th) {
        }
    }

    public void release() {
        synchronized (this.lock) {
            if (this.llama != null) {
                try {
                    this.llama.free();
                } catch (Throwable th) {
                }
                this.llama = null;
            }
            this.modelReady = false;
        }
        Iterator<Job> it = this.jobs.iterator();
        while (it.hasNext()) {
            it.next().abort();
        }
        try {
            this.worker.shutdownNow();
        } catch (Throwable th2) {
        }
    }

    private static final class Job {
        private final AtomicBoolean aborted;
        private volatile boolean started;

        private Job() {
            this.aborted = new AtomicBoolean(false);
            this.started = false;
        }

        void abort() {
            this.aborted.set(true);
        }

        boolean isAborted() {
            return this.aborted.get();
        }

        void markStarted() {
            this.started = true;
        }

        boolean started() {
            return this.started;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public JSONObject generate(String str, int i, double d, Job job) {
        return generate(str, i, d, job, null);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public JSONObject generate(String str, int i, double d, final Job job, final NativeLlama.TokenCallback tokenCallback) {
        int iGenerate;
        try {
            if (!ensureModel()) {
                JSONObject jSONObjectFailure = failure("E_UNAVAILABLE", "模型未就绪");
                this.abandonedInFlight.set(false);
                Thread.interrupted();
                return jSONObjectFailure;
            }
            final StringBuilder sb = new StringBuilder();
            try {
                synchronized (this.lock) {
                    iGenerate = this.llama.generate(str, i, (float) d, new NativeLlama.TokenCallback() { // from class: com.local.workbench.core.LlmService.5
                        @Override // com.local.workbench.NativeLlama.TokenCallback
                        public void onToken(String str2) {
                            if ((job == null || !job.isAborted()) && str2 != null) {
                                sb.append(str2);
                                if (tokenCallback != null) {
                                    try {
                                        tokenCallback.onToken(str2);
                                    } catch (Throwable th) {
                                    }
                                }
                            }
                        }
                    });
                }
                if (iGenerate < 0) {
                    Log.e(TAG, "native 生成失败，返回码=" + iGenerate);
                    if (iGenerate == -3) {
                        JSONObject jSONObjectFailure2 = failure("E_LIMIT", "提示词超出模型上下文，已裁剪后仍失败");
                        this.abandonedInFlight.set(false);
                        Thread.interrupted();
                        return jSONObjectFailure2;
                    }
                    if (iGenerate == -2) {
                        JSONObject jSONObjectFailure3 = failure("E_INVALID", "提示词为空或无法分词");
                        this.abandonedInFlight.set(false);
                        Thread.interrupted();
                        return jSONObjectFailure3;
                    }
                    JSONObject jSONObjectFailure4 = failure("E_INTERNAL", "模型生成失败");
                    this.abandonedInFlight.set(false);
                    Thread.interrupted();
                    return jSONObjectFailure4;
                }
                if (job != null && job.isAborted()) {
                    Thread.interrupted();
                    JSONObject jSONObjectFailure5 = failure(PluginHost.CODE_TIMEOUT, "生成已取消");
                    this.abandonedInFlight.set(false);
                    Thread.interrupted();
                    return jSONObjectFailure5;
                }
                Thread.interrupted();
                synchronized (this.lock) {
                    this.generationFailures = 0;
                }
                JSONObject jSONObject = new JSONObject();
                try {
                    jSONObject.put("ok", true);
                    jSONObject.put("text", sb.toString().trim());
                } catch (Throwable th) {
                }
                this.abandonedInFlight.set(false);
                Thread.interrupted();
                return jSONObject;
            } catch (Throwable th2) {
                Log.e(TAG, "生成失败", th2);
                noteGenerationFailure(th2);
                JSONObject jSONObjectFailure6 = failure("E_INTERNAL", "生成失败");
                this.abandonedInFlight.set(false);
                Thread.interrupted();
                return jSONObjectFailure6;
            }
        } catch (Throwable th3) {
            this.abandonedInFlight.set(false);
            Thread.interrupted();
            throw th3;
        }
    }

    private void noteGenerationFailure(Throwable th) {
        synchronized (this.lock) {
            this.generationFailures++;
            if (this.generationFailures >= 3) {
                this.loadFailed = true;
                this.loadError = safeMsg(th);
            }
        }
    }

    private boolean ensureModel() {
        boolean zLoad;
        synchronized (this.lock) {
            if (this.modelReady && this.llama != null) {
                return true;
            }
            if (this.loadFailed) {
                if (this.loadError == null) {
                    this.loadError = "模型加载失败";
                }
                return false;
            }
            if (!NativeLlama.available()) {
                this.loadError = "原生库未加载";
                return false;
            }
            try {
                File fileModelFile = ModelManager.modelFile();
                if (fileModelFile != null && fileModelFile.exists() && fileModelFile.length() > 0) {
                    NativeLlama nativeLlama = new NativeLlama();
                    try {
                        zLoad = nativeLlama.load(fileModelFile.getAbsolutePath(), defaultThreads(), 4096, false);
                    } catch (Throwable th) {
                        this.loadError = safeMsg(th);
                        zLoad = false;
                    }
                    if (!zLoad) {
                        try {
                            nativeLlama.free();
                        } catch (Throwable th2) {
                        }
                        this.loadFailed = true;
                        if (this.loadError == null) {
                            this.loadError = "模型加载失败";
                        }
                        this.modelReady = false;
                        return false;
                    }
                    this.llama = nativeLlama;
                    this.modelReady = true;
                    this.loadError = null;
                    return true;
                }
                this.loadError = "模型文件缺失";
                return false;
            } catch (Throwable th3) {
                this.loadError = "模型路径不可用";
                return false;
            }
        }
    }

    public static String buildPrompt(JSONArray jSONArray, String str) {
        ArrayList arrayList = new ArrayList();
        if (jSONArray != null) {
            for (int i = 0; i < jSONArray.length(); i++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    String strOptString = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                    String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                    if ("system".equals(strOptString)) {
                        str = strOptString2;
                    } else if (!strOptString2.isEmpty()) {
                        arrayList.add(new String[]{strOptString, strOptString2});
                    }
                }
            }
        }
        StringBuilder sb = new StringBuilder();
        sb.append(IM_START).append("system\n").append(str != null ? str : "").append(IM_END).append("\n");
        for (int i2 = 0; i2 < arrayList.size(); i2++) {
            String[] strArr = (String[]) arrayList.get(i2);
            sb.append(IM_START).append(strArr[0]).append("\n").append(strArr[1]).append(IM_END).append("\n");
        }
        sb.append(IM_START).append("assistant\n<think>\n\n</think>\n\n");
        return sb.toString();
    }

    public static int estimateTokens(String str) {
        if (str == null || str.length() == 0) {
            return 0;
        }
        int i = 0;
        int i2 = 0;
        for (int i3 = 0; i3 < str.length(); i3++) {
            if (str.charAt(i3) >= 19968) {
                i++;
            } else {
                i2++;
            }
        }
        return i + ((i2 + 3) / 4);
    }

    public static int promptBudget(int i, int i2) {
        int i3 = (i - i2) - 32;
        if (i3 < 64) {
            return 64;
        }
        return i3;
    }

    public static String fitPrompt(JSONArray jSONArray, String str, int i) {
        int iPromptBudget = promptBudget(4096, i);
        ArrayList arrayList = new ArrayList();
        if (jSONArray != null) {
            for (int i2 = 0; i2 < jSONArray.length(); i2++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i2);
                if (jSONObjectOptJSONObject != null) {
                    String strOptString = jSONObjectOptJSONObject.optString("role", CloudPayload.ROLE_USER);
                    String strOptString2 = jSONObjectOptJSONObject.optString("content", "");
                    if ("system".equals(strOptString)) {
                        str = strOptString2;
                    } else if (!strOptString2.isEmpty()) {
                        arrayList.add(new String[]{strOptString, strOptString2});
                    }
                }
            }
        }
        String strRender = render(str, arrayList);
        int i3 = 0;
        while (estimateTokens(strRender) > iPromptBudget && arrayList.size() > 1) {
            int i4 = i3 + 1;
            if (i3 >= 128) {
                break;
            }
            arrayList.remove(0);
            strRender = render(str, arrayList);
            i3 = i4;
        }
        if (estimateTokens(strRender) > iPromptBudget && arrayList.size() > 0) {
            String[] strArr = (String[]) arrayList.get(arrayList.size() - 1);
            int iEstimateTokens = (iPromptBudget - estimateTokens(render(str, new ArrayList()))) - 16;
            int i5 = iEstimateTokens >= 16 ? iEstimateTokens : 16;
            String strSubstring = strArr[1];
            if (strSubstring.length() > i5) {
                strSubstring = strSubstring.substring(0, i5);
            }
            arrayList.set(arrayList.size() - 1, new String[]{strArr[0], strSubstring});
            return render(str, arrayList);
        }
        return strRender;
    }

    private static String render(String str, List<String[]> list) {
        StringBuilder sb = new StringBuilder();
        StringBuilder sbAppend = sb.append(IM_START).append("system\n");
        if (str == null) {
            str = "";
        }
        sbAppend.append(str).append(IM_END).append("\n");
        for (int i = 0; i < list.size(); i++) {
            String[] strArr = list.get(i);
            sb.append(IM_START).append(strArr[0]).append("\n").append(strArr[1]).append(IM_END).append("\n");
        }
        sb.append(IM_START).append("assistant\n<think>\n\n</think>\n\n");
        return sb.toString();
    }

    private static int defaultThreads() {
        return Math.max(2, Math.min(6, Runtime.getRuntime().availableProcessors()));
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

    private static JSONObject failure(String str, String str2) {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ok", false);
            jSONObject.put("errorCode", str);
            jSONObject.put("errorMessage", str2);
        } catch (Throwable th) {
        }
        return jSONObject;
    }
}
