package com.local.workbench;

import android.content.Context;
import android.content.res.AssetManager;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ModelManager {
    public static final String EMBED_NAME = "Qwen3-Embedding-0.6B-Q8_0.gguf";
    private static final String EMBED_URL = "https://modelscope.cn/api/v1/models/Qwen/Qwen3-Embedding-0.6B-GGUF/repo?Revision=master&FilePath=";
    public static final String MODEL_NAME = "Qwen3.5-0.8B-Q4_K_M.gguf";
    private static final String URL_BASE = "https://modelscope.cn/api/v1/models/unsloth/Qwen3.5-0.8B-GGUF/repo?Revision=master&FilePath=";
    private static Context appContext;
    private static volatile boolean downloading = false;
    private static volatile boolean downloadingEmbed = false;
    private static volatile long embedProgress = 0;
    private static volatile long embedTotal = 0;
    private static volatile String embedError = null;
    private static volatile long progress = 0;
    private static volatile long totalBytes = 0;
    private static volatile String error = null;

    public static void init(Context context) {
        appContext = context.getApplicationContext();
    }

    public static File modelFile() {
        File file = new File(appContext.getExternalFilesDir(null), "models");
        file.mkdirs();
        return new File(file, MODEL_NAME);
    }

    public static boolean looksLikeGguf(File file) {
        boolean z = false;
        if (file == null) {
            return false;
        }
        FileInputStream fileInputStream = null;
        try {
            if (file.isFile() && file.length() >= 4) {
                FileInputStream fileInputStream2 = new FileInputStream(file);
                try {
                    byte[] bArr = new byte[4];
                    if (fileInputStream2.read(bArr) < 4) {
                        try {
                            fileInputStream2.close();
                        } catch (Throwable th) {
                        }
                        return false;
                    }
                    if (bArr[0] == 71 && bArr[1] == 71 && bArr[2] == 85 && bArr[3] == 70) {
                        z = true;
                    }
                    try {
                        fileInputStream2.close();
                    } catch (Throwable th2) {
                    }
                    return z;
                } catch (Throwable th3) {
                    fileInputStream = fileInputStream2;
                    if (fileInputStream != null) {
                        try {
                            fileInputStream.close();
                        } catch (Throwable th4) {
                        }
                    }
                    return false;
                }
            }
            return false;
        } catch (Throwable th5) {
        }
    }

    public static boolean isValidModelFile(File file, long j) {
        if (file == null) {
            return false;
        }
        try {
            if (!file.exists() || file.length() < j) {
                return false;
            }
            return looksLikeGguf(file);
        } catch (Throwable th) {
            return false;
        }
    }

    public static boolean ready() {
        return isValidModelFile(modelFile(), 104857600L);
    }

    public static boolean downloading() {
        return downloading;
    }

    public static long progress() {
        return progress;
    }

    public static long totalBytes() {
        return totalBytes;
    }

    public static String error() {
        return error;
    }

    public static File embedFile() {
        File file = new File(appContext.getExternalFilesDir(null), "models");
        file.mkdirs();
        return new File(file, "Qwen3-Embedding-0.6B-Q8_0.gguf");
    }

    public static boolean embedReady() {
        return isValidModelFile(embedFile(), 524288000L);
    }

    public static boolean embedDownloading() {
        return downloadingEmbed;
    }

    public static long embedProgress() {
        return embedProgress;
    }

    public static long embedTotal() {
        return embedTotal;
    }

    public static String embedError() {
        return embedError;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static void promote(File file, File file2, String str) {
        if (!looksLikeGguf(file)) {
            throw new IllegalStateException(str + "文件损坏（不是 GGUF）");
        }
        if (!file.renameTo(file2)) {
            throw new IllegalStateException("保存" + str + "失败");
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static void checkLength(long j, long j2, String str) {
        if (j > 0 && j2 != j) {
            throw new IllegalStateException(str + "下载不完整（应为 " + j + " 字节，实际 " + j2 + " 字节）");
        }
    }

    public static synchronized void ensureEmbedFromAssets() {
        if (!embedReady() && !downloadingEmbed) {
            downloadingEmbed = true;
            embedError = null;
            embedProgress = 0L;
            new Thread(new Runnable() { // from class: com.local.workbench.ModelManager.1
                @Override // java.lang.Runnable
                public void run() {
                    File fileEmbedFile = ModelManager.embedFile();
                    File file = new File(fileEmbedFile.getPath() + ".part");
                    try {
                        InputStream inputStreamOpen = ModelManager.appContext.getAssets().open("models/Qwen3-Embedding-0.6B-Q8_0.gguf");
                        FileOutputStream fileOutputStream = new FileOutputStream(file);
                        byte[] bArr = new byte[262144];
                        long j = 0;
                        while (true) {
                            int i = inputStreamOpen.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            fileOutputStream.write(bArr, 0, i);
                            j += (long) i;
                            long unused = ModelManager.embedProgress = j;
                        }
                        fileOutputStream.close();
                        inputStreamOpen.close();
                        ModelManager.promote(file, fileEmbedFile, "向量模型");
                    } catch (Throwable th) {
                        try {
                            String unused2 = ModelManager.embedError = String.valueOf(th.getMessage());
                            try {
                                file.delete();
                            } catch (Throwable th2) {
                            }
                        } finally {
                            boolean unused3 = ModelManager.downloadingEmbed = false;
                        }
                    }
                }
            }, "embed-unpack").start();
        }
    }

    public static synchronized void startEmbedDownload() {
        if (!downloadingEmbed && !embedReady()) {
            downloadingEmbed = true;
            embedError = null;
            embedProgress = 0L;
            new Thread(new Runnable() { // from class: com.local.workbench.ModelManager.2
                @Override // java.lang.Runnable
                public void run() {
                    File fileEmbedFile = ModelManager.embedFile();
                    File file = new File(fileEmbedFile.getPath() + ".part");
                    try {
                        HttpURLConnection httpURLConnection = (HttpURLConnection) new URL("https://modelscope.cn/api/v1/models/Qwen/Qwen3-Embedding-0.6B-GGUF/repo?Revision=master&FilePath=Qwen3-Embedding-0.6B-Q8_0.gguf").openConnection();
                        httpURLConnection.setConnectTimeout(PcChat.TASK_READ_TIMEOUT_MS);
                        httpURLConnection.setReadTimeout(30000);
                        httpURLConnection.setInstanceFollowRedirects(true);
                        long contentLengthLong = httpURLConnection.getContentLengthLong();
                        long unused = ModelManager.embedTotal = contentLengthLong;
                        InputStream inputStream = httpURLConnection.getInputStream();
                        FileOutputStream fileOutputStream = new FileOutputStream(file);
                        byte[] bArr = new byte[262144];
                        long j = 0;
                        while (true) {
                            int i = inputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            fileOutputStream.write(bArr, 0, i);
                            j += (long) i;
                            long unused2 = ModelManager.embedProgress = j;
                        }
                        fileOutputStream.close();
                        inputStream.close();
                        ModelManager.checkLength(contentLengthLong, j, "向量模型");
                        ModelManager.promote(file, fileEmbedFile, "向量模型");
                    } catch (Throwable th) {
                        try {
                            String unused3 = ModelManager.embedError = String.valueOf(th.getMessage());
                            try {
                                file.delete();
                            } catch (Throwable th2) {
                            }
                        } finally {
                            boolean unused4 = ModelManager.downloadingEmbed = false;
                        }
                    }
                }
            }, "embed-download").start();
        }
    }

    public static synchronized boolean ensureFromAssets() {
        if (!ready() && !downloading) {
            downloading = true;
            error = null;
            progress = 0L;
            new Thread(new Runnable() { // from class: com.local.workbench.ModelManager.3
                @Override // java.lang.Runnable
                public void run() {
                    InputStream inputStreamOpen;
                    FileOutputStream fileOutputStream;
                    byte[] bArr;
                    long j;
                    File fileModelFile = ModelManager.modelFile();
                    File file = new File(fileModelFile.getPath() + ".part");
                    try {
                        AssetManager assets = ModelManager.appContext.getAssets();
                        long jAvailable = -1;
                        try {
                            InputStream inputStreamOpen2 = assets.open("models/Qwen3.5-0.8B-Q4_K_M.gguf");
                            jAvailable = inputStreamOpen2.available();
                            inputStreamOpen2.close();
                            while (true) {
                                int i = inputStreamOpen.read(bArr);
                                if (i <= 0) {
                                    break;
                                }
                                fileOutputStream.write(bArr, 0, i);
                                j += (long) i;
                                long unused = ModelManager.progress = j;
                            }
                        } catch (Throwable th) {
                        }
                        long unused2 = ModelManager.totalBytes = jAvailable;
                        inputStreamOpen = assets.open("models/Qwen3.5-0.8B-Q4_K_M.gguf");
                        fileOutputStream = new FileOutputStream(file);
                        bArr = new byte[262144];
                        j = 0;
                        fileOutputStream.close();
                        inputStreamOpen.close();
                        ModelManager.promote(file, fileModelFile, "模型");
                    } catch (Throwable th2) {
                        try {
                            String unused3 = ModelManager.error = String.valueOf(th2.getMessage());
                            try {
                                file.delete();
                            } catch (Throwable th3) {
                            }
                        } finally {
                            boolean unused4 = ModelManager.downloading = false;
                        }
                    }
                }
            }, "model-unpack").start();
            return true;
        }
        return true;
    }

    public static synchronized void startDownload() {
        if (!downloading && !ready()) {
            downloading = true;
            error = null;
            progress = 0L;
            new Thread(new Runnable() { // from class: com.local.workbench.ModelManager.4
                @Override // java.lang.Runnable
                public void run() {
                    File fileModelFile = ModelManager.modelFile();
                    File file = new File(fileModelFile.getPath() + ".part");
                    try {
                        HttpURLConnection httpURLConnection = (HttpURLConnection) new URL("https://modelscope.cn/api/v1/models/unsloth/Qwen3.5-0.8B-GGUF/repo?Revision=master&FilePath=Qwen3.5-0.8B-Q4_K_M.gguf").openConnection();
                        httpURLConnection.setConnectTimeout(PcChat.TASK_READ_TIMEOUT_MS);
                        httpURLConnection.setReadTimeout(30000);
                        httpURLConnection.setInstanceFollowRedirects(true);
                        long contentLengthLong = httpURLConnection.getContentLengthLong();
                        long unused = ModelManager.totalBytes = contentLengthLong;
                        InputStream inputStream = httpURLConnection.getInputStream();
                        FileOutputStream fileOutputStream = new FileOutputStream(file);
                        byte[] bArr = new byte[262144];
                        long j = 0;
                        while (true) {
                            int i = inputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            fileOutputStream.write(bArr, 0, i);
                            j += (long) i;
                            long unused2 = ModelManager.progress = j;
                        }
                        fileOutputStream.close();
                        inputStream.close();
                        ModelManager.checkLength(contentLengthLong, j, "模型");
                        ModelManager.promote(file, fileModelFile, "模型");
                    } catch (Throwable th) {
                        try {
                            String unused3 = ModelManager.error = String.valueOf(th.getMessage());
                            try {
                                file.delete();
                            } catch (Throwable th2) {
                            }
                        } finally {
                            boolean unused4 = ModelManager.downloading = false;
                        }
                    }
                }
            }, "model-download").start();
        }
    }
}
