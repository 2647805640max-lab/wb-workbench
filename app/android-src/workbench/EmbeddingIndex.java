package com.local.workbench;

import android.content.Context;
import android.util.Base64;
import com.local.workbench.pipeline.AnswerCache;
import com.local.workbench.pipeline.RetrievalService;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.locks.ReentrantLock;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class EmbeddingIndex {
    private static final int CHUNK_MIN = 24;
    private static final int CHUNK_OVERLAP = 80;
    private static final int CHUNK_STEP = 320;
    private static final int CHUNK_TARGET = 400;
    public static final String DEFAULT_EMBEDDING_MODEL = "Qwen3-Embedding-0.6B-Q8_0.gguf";
    private static final int EMBED_CTX = 1024;
    private static final int MAX_FILE_BYTES = 2097152;
    private static final int MAX_SCAN_DEPTH = 8;
    private static final int MAX_SCAN_FILES = 5000;
    private static Context appContext;
    private static NativeLlama embedder;
    private static volatile File embeddingModelFile;
    private static File indexFile;
    private static final String[] NOTE_EXTENSIONS = {".md", ".markdown", ".txt"};
    private static final String[] FALLBACK_NOTE_DIRS = {RetrievalService.DEFAULT_ROOT};
    public static volatile int progress = 0;
    private static final ReentrantLock INDEX_LOCK = new ReentrantLock();
    private static final Object EMBED_LOCK = new Object();
    private static volatile boolean embedderReady = false;
    private static volatile boolean embeddingAvailable = false;
    private static volatile boolean embeddingFailed = false;
    private static volatile boolean forcedOff = false;
    private static volatile boolean building = false;
    private static Map<String, FileMeta> files = new HashMap();
    private static Map<String, List<Chunk>> chunksByFile = new HashMap();
    private static boolean indexLoaded = false;
    private static volatile String indexError = null;

    private EmbeddingIndex() {
    }

    public static void init(Context context) {
        if (context == null) {
            return;
        }
        Context applicationContext = context.getApplicationContext();
        if (applicationContext != null) {
            context = applicationContext;
        }
        appContext = context;
        File externalFilesDir = appContext.getExternalFilesDir(null);
        indexFile = new File(externalFilesDir, "kb-index.json");
        if (embeddingModelFile == null) {
            embeddingModelFile = new File(new File(externalFilesDir, "models"), "Qwen3-Embedding-0.6B-Q8_0.gguf");
        }
        releaseEmbedder();
        embeddingFailed = false;
        forcedOff = false;
        try {
            embeddingAvailable = modelFilePresent() && NativeLlama.available();
        } catch (Throwable th) {
            embeddingAvailable = false;
        }
    }

    public static void setEmbeddingAvailable(boolean z) {
        boolean z2 = true;
        if (!z) {
            forcedOff = true;
            embeddingAvailable = false;
            return;
        }
        forcedOff = false;
        embeddingFailed = false;
        try {
            if (!modelFilePresent() || !NativeLlama.available()) {
                z2 = false;
            }
            embeddingAvailable = z2;
        } catch (Throwable th) {
            embeddingAvailable = false;
        }
    }

    public static boolean embeddingAvailable() {
        return embeddingAvailable;
    }

    public static boolean embeddingLoaded() {
        try {
            return (embedder == null || embeddingFailed) ? false : true;
        } catch (Throwable th) {
            return false;
        }
    }

    public static void resetEmbedder() {
        synchronized (EMBED_LOCK) {
            if (embedder != null) {
                try {
                    embedder.free();
                } catch (Throwable th) {
                }
                embedder = null;
            }
            embedderReady = false;
            embeddingFailed = false;
            embeddingAvailable = false;
        }
    }

    /* JADX WARN: Code duplicated, block: B:16:0x0035 A[Catch: all -> 0x0067, DONT_GENERATE, TryCatch #0 {, blocks: (B:5:0x0005, B:8:0x0010, B:10:0x001f, B:12:0x0023, B:13:0x002e, B:19:0x004e, B:21:0x005c, B:24:0x0063, B:25:0x0065, B:14:0x0031, B:16:0x0035, B:18:0x0037), top: B:30:0x0005 }] */
    /* JADX WARN: Code duplicated, block: B:18:0x0037 A[Catch: all -> 0x0067, TryCatch #0 {, blocks: (B:5:0x0005, B:8:0x0010, B:10:0x001f, B:12:0x0023, B:13:0x002e, B:19:0x004e, B:21:0x005c, B:24:0x0063, B:25:0x0065, B:14:0x0031, B:16:0x0035, B:18:0x0037), top: B:30:0x0005 }] */
    public static void setEmbeddingModelPath(String str) {
        synchronized (EMBED_LOCK) {
            if (str != null) {
                if (str.trim().isEmpty()) {
                    if (appContext == null) {
                        return;
                    } else {
                        embeddingModelFile = new File(new File(appContext.getExternalFilesDir(null), "models"), "Qwen3-Embedding-0.6B-Q8_0.gguf");
                    }
                } else {
                    String strTrim = str.trim();
                    File file = new File(strTrim);
                    if (!file.isAbsolute() && appContext != null) {
                        file = new File(appContext.getFilesDir(), strTrim);
                    }
                    embeddingModelFile = file;
                }
            } else if (appContext == null) {
                return;
            } else {
                embeddingModelFile = new File(new File(appContext.getExternalFilesDir(null), "models"), "Qwen3-Embedding-0.6B-Q8_0.gguf");
            }
            releaseEmbedderLocked();
            boolean z = false;
            embeddingFailed = false;
            forcedOff = false;
            if (modelFilePresent() && NativeLlama.available()) {
                z = true;
            }
            embeddingAvailable = z;
        }
    }

    public static File embeddingModelFile() {
        return embeddingModelFile;
    }

    public static File indexFile() {
        return indexFile;
    }

    public static boolean isBuilding() {
        return building;
    }

    /* JADX WARN: Code duplicated, block: B:75:0x0187  */
    /* JADX WARN: Code duplicated, block: B:80:0x019c A[Catch: all -> 0x01ff, TryCatch #3 {all -> 0x01ff, blocks: (B:7:0x0016, B:9:0x0020, B:11:0x0028, B:15:0x0033, B:21:0x006f, B:22:0x0083, B:24:0x0089, B:26:0x00a8, B:28:0x00b1, B:31:0x00ba, B:35:0x00ce, B:43:0x00eb, B:44:0x00f3, B:46:0x00f9, B:52:0x010e, B:57:0x011c, B:61:0x0125, B:62:0x0140, B:64:0x0146, B:67:0x016d, B:69:0x0177, B:76:0x0189, B:78:0x018f, B:79:0x0193, B:86:0x01b5, B:90:0x01cc, B:89:0x01bd, B:80:0x019c, B:82:0x01a4, B:85:0x01af, B:91:0x01d3, B:93:0x01e6, B:95:0x01f2, B:96:0x01f7, B:98:0x01f9, B:99:0x01fe, B:92:0x01d9, B:16:0x0038, B:17:0x004e, B:19:0x0054), top: B:113:0x0016, inners: #0, #1 }] */
    /* JADX WARN: Code duplicated, block: B:82:0x01a4 A[Catch: all -> 0x01ff, TryCatch #3 {all -> 0x01ff, blocks: (B:7:0x0016, B:9:0x0020, B:11:0x0028, B:15:0x0033, B:21:0x006f, B:22:0x0083, B:24:0x0089, B:26:0x00a8, B:28:0x00b1, B:31:0x00ba, B:35:0x00ce, B:43:0x00eb, B:44:0x00f3, B:46:0x00f9, B:52:0x010e, B:57:0x011c, B:61:0x0125, B:62:0x0140, B:64:0x0146, B:67:0x016d, B:69:0x0177, B:76:0x0189, B:78:0x018f, B:79:0x0193, B:86:0x01b5, B:90:0x01cc, B:89:0x01bd, B:80:0x019c, B:82:0x01a4, B:85:0x01af, B:91:0x01d3, B:93:0x01e6, B:95:0x01f2, B:96:0x01f7, B:98:0x01f9, B:99:0x01fe, B:92:0x01d9, B:16:0x0038, B:17:0x004e, B:19:0x0054), top: B:113:0x0016, inners: #0, #1 }] */
    /* JADX WARN: Code duplicated, block: B:83:0x01ab  */
    /* JADX WARN: Code duplicated, block: B:88:0x01b9  */
    /* JADX WARN: Code duplicated, block: B:89:0x01bd A[Catch: all -> 0x01ff, TryCatch #3 {all -> 0x01ff, blocks: (B:7:0x0016, B:9:0x0020, B:11:0x0028, B:15:0x0033, B:21:0x006f, B:22:0x0083, B:24:0x0089, B:26:0x00a8, B:28:0x00b1, B:31:0x00ba, B:35:0x00ce, B:43:0x00eb, B:44:0x00f3, B:46:0x00f9, B:52:0x010e, B:57:0x011c, B:61:0x0125, B:62:0x0140, B:64:0x0146, B:67:0x016d, B:69:0x0177, B:76:0x0189, B:78:0x018f, B:79:0x0193, B:86:0x01b5, B:90:0x01cc, B:89:0x01bd, B:80:0x019c, B:82:0x01a4, B:85:0x01af, B:91:0x01d3, B:93:0x01e6, B:95:0x01f2, B:96:0x01f7, B:98:0x01f9, B:99:0x01fe, B:92:0x01d9, B:16:0x0038, B:17:0x004e, B:19:0x0054), top: B:113:0x0016, inners: #0, #1 }] */
    public static void buildIndex(File file) {
        HashMap map;
        boolean z;
        HashMap map2;
        List<Chunk> listBuildChunksForFile;
        char c;
        int iMin;
        HashMap map3;
        if (appContext == null) {
            indexError = "not initialized";
            return;
        }
        List<File> listResolveDirs = resolveDirs(file);
        ensureLoaded();
        building = true;
        progress = 0;
        try {
            ScanResult scanResultScanDirs = scanDirs(listResolveDirs);
            if (!scanResultScanDirs.anyReadable && scanResultScanDirs.files.isEmpty()) {
                indexError = "notes dir unreadable";
                progress = 100;
                building = false;
                return;
            }
            INDEX_LOCK.lock();
            try {
                HashMap map4 = new HashMap(files);
                HashMap map5 = new HashMap();
                for (Map.Entry<String, List<Chunk>> entry : chunksByFile.entrySet()) {
                    map5.put(entry.getKey(), new ArrayList(entry.getValue()));
                }
                INDEX_LOCK.unlock();
                boolean zCanAttemptEmbedding = canAttemptEmbedding();
                boolean z2 = false;
                boolean z3 = false;
                for (File file2 : scanResultScanDirs.files) {
                    String absolutePath = file2.getAbsolutePath();
                    FileMeta fileMeta = new FileMeta(file2.lastModified(), file2.length());
                    FileMeta fileMeta2 = (FileMeta) map4.get(absolutePath);
                    if (fileMeta2 != null) {
                        map3 = map5;
                        if (fileMeta2.mtime == fileMeta.mtime && fileMeta2.size == fileMeta.size) {
                            List list = (List) map3.get(absolutePath);
                            if (list == null) {
                                map5 = map3;
                                z2 = true;
                                z3 = true;
                            } else {
                                if (zCanAttemptEmbedding && needsEmbedding(list)) {
                                    z2 = true;
                                    z3 = true;
                                }
                                map5 = map3;
                            }
                        }
                    } else {
                        map3 = map5;
                    }
                    map5 = map3;
                    z2 = true;
                    z3 = true;
                }
                HashMap map6 = map5;
                if (!z2) {
                    Iterator it = map4.keySet().iterator();
                    while (it.hasNext()) {
                        if (!scanResultScanDirs.paths.contains((String) it.next())) {
                            z2 = true;
                            break;
                        }
                    }
                }
                if (!z2) {
                    progress = 100;
                    indexError = null;
                    building = false;
                    return;
                }
                boolean z4 = z3 && zCanAttemptEmbedding && ensureEmbedder();
                progress = 2;
                HashMap map7 = new HashMap();
                HashMap map8 = new HashMap();
                int size = scanResultScanDirs.files.size();
                int i = 0;
                for (File file3 : scanResultScanDirs.files) {
                    String absolutePath2 = file3.getAbsolutePath();
                    FileMeta fileMeta3 = new FileMeta(file3.lastModified(), file3.length());
                    FileMeta fileMeta4 = (FileMeta) map4.get(absolutePath2);
                    List<Chunk> listReembedChunks = (List) map6.get(absolutePath2);
                    if (fileMeta4 == null || listReembedChunks == null) {
                        map = map7;
                    } else {
                        map = map7;
                        if (fileMeta4.mtime == fileMeta3.mtime && fileMeta4.size == fileMeta3.size) {
                            z = true;
                        }
                        if (z) {
                            if (z4 && needsEmbedding(listReembedChunks)) {
                                listReembedChunks = reembedChunks(listReembedChunks);
                            }
                            map2 = map;
                            map2.put(absolutePath2, fileMeta4);
                            map8.put(absolutePath2, listReembedChunks);
                        } else {
                            map2 = map;
                            listBuildChunksForFile = buildChunksForFile(file3, z4);
                            if (listBuildChunksForFile != null) {
                                map2.put(absolutePath2, fileMeta3);
                                map8.put(absolutePath2, listBuildChunksForFile);
                            } else if (fileMeta4 != null && listReembedChunks != null) {
                                map2.put(absolutePath2, fileMeta4);
                                map8.put(absolutePath2, listReembedChunks);
                            }
                        }
                        i++;
                        if (size <= 0) {
                            iMin = 100;
                            c = 2;
                        } else {
                            c = 2;
                            iMin = Math.min(99, ((int) ((((long) i) * 97) / ((long) size))) + 2);
                        }
                        progress = iMin;
                        map7 = map2;
                    }
                    z = false;
                    if (z) {
                        if (z4) {
                            listReembedChunks = reembedChunks(listReembedChunks);
                        }
                        map2 = map;
                        map2.put(absolutePath2, fileMeta4);
                        map8.put(absolutePath2, listReembedChunks);
                    } else {
                        map2 = map;
                        listBuildChunksForFile = buildChunksForFile(file3, z4);
                        if (listBuildChunksForFile != null) {
                            map2.put(absolutePath2, fileMeta3);
                            map8.put(absolutePath2, listBuildChunksForFile);
                        } else if (fileMeta4 != null) {
                            map2.put(absolutePath2, fileMeta4);
                            map8.put(absolutePath2, listReembedChunks);
                        }
                    }
                    i++;
                    if (size <= 0) {
                        iMin = 100;
                        c = 2;
                    } else {
                        c = 2;
                        iMin = Math.min(99, ((int) ((((long) i) * 97) / ((long) size))) + 2);
                    }
                    progress = iMin;
                    map7 = map2;
                }
                HashMap map9 = map7;
                INDEX_LOCK.lock();
                try {
                    files = map9;
                    chunksByFile = map8;
                    indexLoaded = true;
                    writeIndexLocked();
                    indexError = null;
                    INDEX_LOCK.unlock();
                    progress = 100;
                } catch (Throwable th) {
                    INDEX_LOCK.unlock();
                    throw th;
                }
            } catch (Throwable th2) {
                INDEX_LOCK.unlock();
                throw th2;
            }
        } catch (Throwable th3) {
            try {
                indexError = String.valueOf(th3.getMessage());
            } finally {
                building = false;
            }
        }
    }

    public static List<JSONObject> search(String str, int i) {
        float[] fArrEmbedText;
        List<JSONObject> arrayList = new ArrayList<>();
        if (str == null || i <= 0) {
            return arrayList;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return arrayList;
        }
        ensureLoaded();
        List<Chunk> listSnapshotChunks = snapshotChunks();
        if (listSnapshotChunks.isEmpty()) {
            return arrayList;
        }
        if (!forcedOff && NativeLlama.available() && modelFilePresent()) {
            fArrEmbedText = embedText(strTrim);
        } else {
            fArrEmbedText = null;
        }
        if (fArrEmbedText != null && fArrEmbedText.length > 0) {
            arrayList = rankByVector(listSnapshotChunks, fArrEmbedText, i);
        }
        if (!arrayList.isEmpty()) {
            return arrayList;
        }
        if (embeddingFailed || (fArrEmbedText != null && hasMissingVectors(listSnapshotChunks))) {
            return rankByKeyword(listSnapshotChunks, strTrim, i);
        }
        return arrayList;
    }

    public static String status() {
        ensureLoaded();
        INDEX_LOCK.lock();
        try {
            int size = files.size();
            int iCountChunksLocked = countChunksLocked();
            boolean z = building;
            int i = progress;
            INDEX_LOCK.unlock();
            StringBuilder sb = new StringBuilder();
            sb.append(size).append(" files / ").append(iCountChunksLocked).append(" chunks");
            if (z) {
                sb.append(" · building ").append(i).append('%');
            }
            if (embeddingFailed) {
                sb.append(" · degraded (keyword)");
            } else if (forcedOff || !modelFilePresent() || !NativeLlama.available()) {
                sb.append(" · unavailable");
            }
            if (indexError != null && indexError.length() > 0) {
                sb.append(" · error");
            }
            return sb.toString();
        } catch (Throwable th) {
            INDEX_LOCK.unlock();
            throw th;
        }
    }

    private static boolean modelFilePresent() {
        File file = embeddingModelFile;
        return file != null && file.exists() && file.length() > 0;
    }

    private static boolean canAttemptEmbedding() {
        if (forcedOff || embeddingFailed || !NativeLlama.available()) {
            return false;
        }
        return embedderReady || modelFilePresent();
    }

    private static boolean ensureEmbedder() {
        boolean zLoad;
        if (embedderReady) {
            return true;
        }
        if (forcedOff || !NativeLlama.available()) {
            embeddingAvailable = false;
            return false;
        }
        synchronized (EMBED_LOCK) {
            if (embedderReady) {
                return true;
            }
            if (embeddingFailed) {
                return false;
            }
            File file = embeddingModelFile;
            if (file != null && file.exists() && file.length() > 0) {
                String absolutePath = file.getAbsolutePath();
                int iDefaultThreads = defaultThreads();
                NativeLlama nativeLlama = new NativeLlama();
                try {
                    zLoad = nativeLlama.load(absolutePath, iDefaultThreads, EMBED_CTX, true);
                } catch (Throwable th) {
                    zLoad = false;
                }
                if (!zLoad && iDefaultThreads > 2) {
                    try {
                        zLoad = nativeLlama.load(absolutePath, 2, EMBED_CTX, true);
                    } catch (Throwable th2) {
                        zLoad = false;
                    }
                }
                if (!zLoad) {
                    try {
                        nativeLlama.free();
                    } catch (Throwable th3) {
                    }
                    embeddingFailed = true;
                    embeddingAvailable = false;
                    return false;
                }
                embedder = nativeLlama;
                embedderReady = true;
                embeddingAvailable = true;
                return true;
            }
            embeddingAvailable = false;
            return false;
        }
    }

    private static float[] embedText(String str) {
        if (str == null || str.length() == 0 || !ensureEmbedder()) {
            return null;
        }
        synchronized (EMBED_LOCK) {
            if (embedder == null) {
                return null;
            }
            try {
                float[] fArrEmbed = embedder.embed(str);
                if (fArrEmbed != null && fArrEmbed.length != 0) {
                    return fArrEmbed;
                }
                embeddingFailed = true;
                embeddingAvailable = false;
                return null;
            } catch (Throwable th) {
                embeddingFailed = true;
                embeddingAvailable = false;
                return null;
            }
        }
    }

    private static int defaultThreads() {
        return Math.max(2, Math.min(4, Runtime.getRuntime().availableProcessors()));
    }

    private static void releaseEmbedder() {
        synchronized (EMBED_LOCK) {
            releaseEmbedderLocked();
        }
    }

    private static void releaseEmbedderLocked() {
        if (embedder != null) {
            try {
                embedder.free();
            } catch (Throwable th) {
            }
            embedder = null;
        }
        embedderReady = false;
        embeddingAvailable = false;
    }

    private static List<File> resolveDirs(File file) {
        ArrayList arrayList = new ArrayList();
        if (file != null) {
            arrayList.add(file);
        }
        Context context = appContext;
        if (context != null) {
            try {
                File externalFilesDir = context.getExternalFilesDir("notes");
                if (externalFilesDir != null) {
                    arrayList.add(externalFilesDir);
                }
            } catch (Throwable th) {
            }
        }
        for (String str : FALLBACK_NOTE_DIRS) {
            arrayList.add(new File(str));
        }
        return arrayList;
    }

    private static ScanResult scanDirs(List<File> list) {
        File[] fileArrListFiles;
        ScanResult scanResult = new ScanResult();
        HashSet hashSet = new HashSet();
        for (File file : list) {
            if (file != null && hashSet.add(canonicalPath(file))) {
                try {
                    fileArrListFiles = file.listFiles();
                } catch (Throwable th) {
                    fileArrListFiles = null;
                }
                if (fileArrListFiles != null) {
                    scanResult.anyReadable = true;
                    collectFiles(file, scanResult, 0);
                }
            }
        }
        Collections.sort(scanResult.files, new Comparator<File>() { // from class: com.local.workbench.EmbeddingIndex.1
            @Override // java.util.Comparator
            public int compare(File file2, File file3) {
                return file2.getAbsolutePath().compareTo(file3.getAbsolutePath());
            }
        });
        return scanResult;
    }

    private static void collectFiles(File file, ScanResult scanResult, int i) {
        boolean zIsDirectory;
        if (i > 8 || scanResult.files.size() >= 5000) {
            return;
        }
        try {
            File[] fileArrListFiles = file.listFiles();
            if (fileArrListFiles == null) {
                return;
            }
            for (File file2 : fileArrListFiles) {
                String name = file2.getName();
                if (!name.startsWith(".")) {
                    try {
                        zIsDirectory = file2.isDirectory();
                    } catch (Throwable th) {
                        zIsDirectory = false;
                    }
                    if (zIsDirectory) {
                        collectFiles(file2, scanResult, i + 1);
                    } else if (isNoteFile(name)) {
                        if (scanResult.paths.add(file2.getAbsolutePath())) {
                            scanResult.files.add(file2);
                        }
                        if (scanResult.files.size() >= 5000) {
                            return;
                        }
                    } else {
                        continue;
                    }
                }
            }
        } catch (Throwable th2) {
        }
    }

    private static boolean isNoteFile(String str) {
        String lowerCase = str.toLowerCase(Locale.US);
        for (String str2 : NOTE_EXTENSIONS) {
            if (lowerCase.endsWith(str2)) {
                return true;
            }
        }
        return false;
    }

    private static List<Chunk> buildChunksForFile(File file, boolean z) {
        if (file.length() <= 0) {
            return new ArrayList();
        }
        String allText = readAllText(file, 2097152L);
        if (allText == null) {
            return null;
        }
        List<String> listChunkText = chunkText(stripFrontmatter(allText));
        ArrayList arrayList = new ArrayList(listChunkText.size());
        String absolutePath = file.getAbsolutePath();
        for (String str : listChunkText) {
            arrayList.add(new Chunk(absolutePath, str, z ? embedText(str) : null));
        }
        return arrayList;
    }

    private static List<Chunk> reembedChunks(List<Chunk> list) {
        ArrayList arrayList = new ArrayList(list.size());
        for (Chunk chunk : list) {
            if (chunk.vec != null) {
                arrayList.add(chunk);
            } else {
                arrayList.add(new Chunk(chunk.file, chunk.text, embedText(chunk.text)));
            }
        }
        return arrayList;
    }

    private static boolean needsEmbedding(List<Chunk> list) {
        for (Chunk chunk : list) {
            if (chunk.vec == null && chunk.text.length() >= 24) {
                return true;
            }
        }
        return false;
    }

    private static boolean hasMissingVectors(List<Chunk> list) {
        Iterator<Chunk> it = list.iterator();
        while (it.hasNext()) {
            if (it.next().vec == null) {
                return true;
            }
        }
        return false;
    }

    private static String stripFrontmatter(String str) {
        int iIndexOf;
        if (str == null) {
            return "";
        }
        if (str.startsWith("\ufeff")) {
            str = str.substring(1);
        }
        if (!str.startsWith("---") || (iIndexOf = str.indexOf(10)) < 0 || !str.substring(0, iIndexOf).trim().equals("---")) {
            return str;
        }
        int i = iIndexOf + 1;
        while (i <= str.length()) {
            int iIndexOf2 = str.indexOf(10, i);
            String strTrim = (iIndexOf2 < 0 ? str.substring(i) : str.substring(i, iIndexOf2)).trim();
            if (strTrim.equals("---") || strTrim.equals("...")) {
                return iIndexOf2 < 0 ? "" : str.substring(iIndexOf2 + 1);
            }
            if (iIndexOf2 < 0) {
                break;
            }
            i = iIndexOf2 + 1;
        }
        return str;
    }

    private static List<String> chunkText(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        String strReplace = str.replace("\r\n", "\n").replace('\r', '\n');
        ArrayList<String> arrayList2 = new ArrayList();
        for (String str2 : strReplace.split("\n\\s*\n+")) {
            String strTrim = str2.trim();
            if (!strTrim.isEmpty()) {
                if (strTrim.length() > 400) {
                    splitLongParagraph(strTrim, arrayList2);
                } else {
                    arrayList2.add(strTrim);
                }
            }
        }
        StringBuilder sb = new StringBuilder();
        int length = 0;
        for (String str3 : arrayList2) {
            if (sb.length() > length && sb.length() + 1 + str3.length() > 400) {
                String strTrim2 = sb.toString().trim();
                flushChunk(strTrim2, arrayList);
                sb.setLength(0);
                if (strTrim2.length() > 0) {
                    if (strTrim2.length() > 80) {
                        strTrim2 = strTrim2.substring(strTrim2.length() - 80);
                    }
                    sb.append(strTrim2).append('\n');
                    length = sb.length();
                } else {
                    length = 0;
                }
            }
            if (sb.length() > 0) {
                sb.append('\n');
            }
            sb.append(str3);
        }
        if (sb.length() > length && (sb.length() - length >= 24 || arrayList.isEmpty())) {
            flushChunk(sb.toString(), arrayList);
        }
        return arrayList;
    }

    private static void flushChunk(String str, List<String> list) {
        if (str == null) {
            return;
        }
        String strTrim = str.trim();
        if (strTrim.length() < 24) {
            return;
        }
        if (list.isEmpty() || !list.get(list.size() - 1).equals(strTrim)) {
            list.add(strTrim);
        }
    }

    private static void splitLongParagraph(String str, List<String> list) {
        int i;
        int length = str.length();
        int iMax = 0;
        while (iMax < length) {
            int iMin = Math.min(length, iMax + 400);
            if (iMin < length) {
                int iMin2 = Math.min(length, iMax + 320);
                int i2 = iMin - 1;
                while (true) {
                    if (i2 < iMin2) {
                        i = -1;
                        break;
                    }
                    char cCharAt = str.charAt(i2);
                    if (cCharAt != 12290 && cCharAt != 65281 && cCharAt != 65311 && cCharAt != 65307 && cCharAt != '.' && cCharAt != '!' && cCharAt != '?' && cCharAt != ';' && cCharAt != '\n') {
                        i2--;
                    } else {
                        i = i2 + 1;
                        break;
                    }
                }
                if (i > iMax + 24) {
                    iMin = i;
                }
            }
            String strTrim = str.substring(iMax, iMin).trim();
            if (strTrim.length() >= 24) {
                list.add(strTrim);
            } else if (!list.isEmpty() && strTrim.length() > 0) {
                list.add(list.remove(list.size() - 1) + strTrim);
            }
            if (iMin < length) {
                iMax = Math.max(iMin - 80, iMax + 1);
            } else {
                return;
            }
        }
    }

    private static List<JSONObject> rankByVector(List<Chunk> list, float[] fArr, int i) {
        ArrayList arrayList = new ArrayList();
        for (Chunk chunk : list) {
            if (chunk.vec != null) {
                double dCosine = cosine(fArr, chunk.vec);
                if (dCosine > 0.01d) {
                    arrayList.add(new Scored(chunk, dCosine));
                }
            }
        }
        sortScored(arrayList);
        return dedupeByFile(arrayList, i);
    }

    private static List<JSONObject> rankByKeyword(List<Chunk> list, String str, int i) {
        List<String> listQueryTokens = queryTokens(str);
        if (listQueryTokens.isEmpty()) {
            return new ArrayList();
        }
        String lowerCase = str.toLowerCase(Locale.US);
        ArrayList arrayList = new ArrayList();
        for (Chunk chunk : list) {
            String lowerCase2 = chunk.text.toLowerCase(Locale.US);
            Iterator<String> it = listQueryTokens.iterator();
            int i2 = 0;
            while (it.hasNext()) {
                if (lowerCase2.contains(it.next())) {
                    i2++;
                }
            }
            if (i2 > 0) {
                double size = ((double) i2) / ((double) listQueryTokens.size());
                if (lowerCase2.contains(lowerCase)) {
                    size = Math.max(size, 0.95d);
                }
                arrayList.add(new Scored(chunk, size));
            }
        }
        sortScored(arrayList);
        return dedupeByFile(arrayList, i);
    }

    private static List<String> queryTokens(String str) {
        ArrayList arrayList = new ArrayList();
        HashSet hashSet = new HashSet();
        for (String str2 : str.toLowerCase(Locale.US).split("[\\s,，。；;：:、!?！？()（）\\[\\]【】\"'“”‘’<>《》|/\\\\]+")) {
            String strTrim = str2.trim();
            if (!strTrim.isEmpty()) {
                if (strTrim.length() >= 6) {
                    int i = 0;
                    while (true) {
                        int i2 = i + 2;
                        if (i2 <= strTrim.length()) {
                            String strSubstring = strTrim.substring(i, i2);
                            if (hashSet.add(strSubstring)) {
                                arrayList.add(strSubstring);
                            }
                            i++;
                        }
                    }
                } else if (hashSet.add(strTrim)) {
                    arrayList.add(strTrim);
                }
            }
        }
        return arrayList;
    }

    private static void sortScored(List<Scored> list) {
        Collections.sort(list, new Comparator<Scored>() { // from class: com.local.workbench.EmbeddingIndex.2
            @Override // java.util.Comparator
            public int compare(Scored scored, Scored scored2) {
                if (scored2.score > scored.score) {
                    return 1;
                }
                if (scored2.score < scored.score) {
                    return -1;
                }
                return scored.chunk.file.compareTo(scored2.chunk.file);
            }
        });
    }

    private static List<JSONObject> dedupeByFile(List<Scored> list, int i) {
        JSONObject result;
        ArrayList arrayList = new ArrayList();
        HashSet hashSet = new HashSet();
        for (Scored scored : list) {
            if (arrayList.size() >= i) {
                break;
            }
            String str = scored.chunk.file;
            if (str != null && !hashSet.contains(str) && (result = toResult(scored.chunk, scored.score)) != null) {
                hashSet.add(str);
                arrayList.add(result);
            }
        }
        return arrayList;
    }

    private static JSONObject toResult(Chunk chunk, double d) {
        try {
            JSONObject jSONObject = new JSONObject();
            jSONObject.put("file", chunk.file);
            jSONObject.put("text", chunk.text);
            jSONObject.put("chunkId", chunkId(chunk.file, chunk.text));
            jSONObject.put("score", Math.round(d * 10000.0d) / 10000.0d);
            return jSONObject;
        } catch (Throwable th) {
            return null;
        }
    }

    static String chunkId(String str, String str2) {
        try {
            StringBuilder sb = new StringBuilder();
            if (str == null) {
                str = "";
            }
            StringBuilder sbAppend = sb.append(str).append("\u0000");
            if (str2 == null) {
                str2 = "";
            }
            byte[] bArrDigest = MessageDigest.getInstance("SHA-256").digest(sbAppend.append(str2).toString().getBytes("UTF-8"));
            StringBuilder sb2 = new StringBuilder(16);
            for (int i = 0; i < 8 && i < bArrDigest.length; i++) {
                int i2 = bArrDigest[i] & 255;
                if (i2 < 16) {
                    sb2.append('0');
                }
                sb2.append(Integer.toHexString(i2));
            }
            return sb2.toString();
        } catch (Throwable th) {
            return "";
        }
    }

    private static double cosine(float[] fArr, float[] fArr2) {
        int iMin = Math.min(fArr.length, fArr2.length);
        double d = 0.0d;
        double d2 = 0.0d;
        double d3 = 0.0d;
        for (int i = 0; i < iMin; i++) {
            double d4 = fArr[i];
            double d5 = fArr2[i];
            d2 += d4 * d5;
            d += d4 * d4;
            d3 += d5 * d5;
        }
        if (d <= 0.0d || d3 <= 0.0d) {
            return 0.0d;
        }
        return d2 / Math.sqrt(d * d3);
    }

    private static List<Chunk> snapshotChunks() {
        ArrayList arrayList = new ArrayList();
        INDEX_LOCK.lock();
        try {
            Iterator<List<Chunk>> it = chunksByFile.values().iterator();
            while (it.hasNext()) {
                arrayList.addAll(it.next());
            }
            INDEX_LOCK.unlock();
            return arrayList;
        } catch (Throwable th) {
            INDEX_LOCK.unlock();
            throw th;
        }
    }

    private static void ensureLoaded() {
        INDEX_LOCK.lock();
        try {
            ensureLoadedLocked();
        } finally {
            INDEX_LOCK.unlock();
        }
    }

    private static void ensureLoadedLocked() {
        if (indexLoaded) {
            return;
        }
        indexLoaded = true;
        files = new HashMap();
        chunksByFile = new HashMap();
        File file = indexFile;
        if (file == null || !file.exists() || file.length() == 0) {
            return;
        }
        String allText = readAllText(file, -1L);
        if (allText == null) {
            indexError = "index read failed";
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject(allText);
            HashMap map = new HashMap();
            JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("files");
            if (jSONObjectOptJSONObject != null) {
                Iterator<String> itKeys = jSONObjectOptJSONObject.keys();
                while (itKeys.hasNext()) {
                    String next = itKeys.next();
                    JSONObject jSONObjectOptJSONObject2 = jSONObjectOptJSONObject.optJSONObject(next);
                    if (jSONObjectOptJSONObject2 != null) {
                        map.put(next, new FileMeta(jSONObjectOptJSONObject2.optLong("mtime", 0L), jSONObjectOptJSONObject2.optLong("size", 0L)));
                    }
                }
            }
            HashMap map2 = new HashMap();
            JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("chunks");
            if (jSONArrayOptJSONArray != null) {
                int length = -1;
                for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                    JSONObject jSONObjectOptJSONObject3 = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject3 != null) {
                        String strOptString = jSONObjectOptJSONObject3.optString("file", null);
                        String strOptString2 = jSONObjectOptJSONObject3.optString("text", null);
                        if (strOptString != null && strOptString2 != null && strOptString2.length() != 0) {
                            float[] fArrDecodeVector = decodeVector(jSONObjectOptJSONObject3.optString("vec", ""));
                            if (fArrDecodeVector != null) {
                                if (length < 0) {
                                    length = fArrDecodeVector.length;
                                } else if (length != fArrDecodeVector.length) {
                                    fArrDecodeVector = null;
                                }
                            }
                            List arrayList = (List) map2.get(strOptString);
                            if (arrayList == null) {
                                arrayList = new ArrayList();
                                map2.put(strOptString, arrayList);
                            }
                            arrayList.add(new Chunk(strOptString, strOptString2, fArrDecodeVector));
                        }
                    }
                }
            }
            for (String str : map2.keySet()) {
                if (!map.containsKey(str)) {
                    map.put(str, new FileMeta(0L, 0L));
                }
            }
            files = map;
            chunksByFile = map2;
            indexError = null;
        } catch (Throwable th) {
            files = new HashMap();
            chunksByFile = new HashMap();
            indexError = "index corrupt: " + th.getMessage();
        }
    }

    private static void writeIndexLocked() {
        File file = indexFile;
        if (file == null) {
            return;
        }
        File parentFile = file.getParentFile();
        if (parentFile != null && !parentFile.exists()) {
            parentFile.mkdirs();
        }
        File file2 = new File(file.getPath() + ".tmp");
        try {
            JSONObject jSONObject = new JSONObject();
            JSONObject jSONObject2 = new JSONObject();
            for (Map.Entry<String, FileMeta> entry : files.entrySet()) {
                JSONObject jSONObject3 = new JSONObject();
                jSONObject3.put("mtime", entry.getValue().mtime);
                jSONObject3.put("size", entry.getValue().size);
                jSONObject2.put(entry.getKey(), jSONObject3);
            }
            jSONObject.put("files", jSONObject2);
            JSONArray jSONArray = new JSONArray();
            for (Map.Entry<String, List<Chunk>> entry2 : chunksByFile.entrySet()) {
                for (Chunk chunk : entry2.getValue()) {
                    JSONObject jSONObject4 = new JSONObject();
                    jSONObject4.put("file", entry2.getKey());
                    jSONObject4.put("text", chunk.text);
                    jSONObject4.put("vec", chunk.vec == null ? "" : encodeVector(chunk.vec));
                    jSONArray.put(jSONObject4);
                }
            }
            jSONObject.put("chunks", jSONArray);
            String string = jSONObject.toString();
            OutputStreamWriter outputStreamWriter = new OutputStreamWriter(new FileOutputStream(file2), "UTF-8");
            try {
                outputStreamWriter.write(string);
                outputStreamWriter.flush();
                outputStreamWriter.close();
                if (!file2.renameTo(file)) {
                    file.delete();
                    if (!file2.renameTo(file)) {
                        writeDirect(file, string);
                        file2.delete();
                    }
                }
            } catch (Throwable th) {
                outputStreamWriter.close();
                throw th;
            }
        } catch (Throwable th2) {
            indexError = "index write: " + th2.getMessage();
            try {
                file2.delete();
            } catch (Throwable th3) {
            }
        }
    }

    private static void writeDirect(File file, String str) throws IOException {
        OutputStreamWriter outputStreamWriter = new OutputStreamWriter(new FileOutputStream(file), "UTF-8");
        try {
            outputStreamWriter.write(str);
            outputStreamWriter.flush();
        } finally {
            outputStreamWriter.close();
        }
    }

    private static String encodeVector(float[] fArr) {
        ByteBuffer byteBufferOrder = ByteBuffer.allocate(fArr.length * 4).order(ByteOrder.LITTLE_ENDIAN);
        byteBufferOrder.asFloatBuffer().put(fArr);
        return Base64.encodeToString(byteBufferOrder.array(), 2);
    }

    private static float[] decodeVector(String str) {
        if (str == null || str.length() == 0) {
            return null;
        }
        try {
            byte[] bArrDecode = Base64.decode(str, 2);
            if (bArrDecode.length >= 4 && bArrDecode.length % 4 == 0) {
                ByteBuffer byteBufferOrder = ByteBuffer.wrap(bArrDecode).order(ByteOrder.LITTLE_ENDIAN);
                float[] fArr = new float[bArrDecode.length / 4];
                byteBufferOrder.asFloatBuffer().get(fArr);
                return fArr;
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    private static String readAllText(File file, long j) {
        FileInputStream fileInputStream;
        try {
            fileInputStream = new FileInputStream(file);
            try {
                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
                long j2 = 0;
                while (true) {
                    int i = fileInputStream.read(bArr);
                    if (i > 0) {
                        if (j > 0 && ((long) i) + j2 > j) {
                            int i2 = (int) (j - j2);
                            if (i2 <= 0) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr, 0, i2);
                            break;
                        }
                        byteArrayOutputStream.write(bArr, 0, i);
                        j2 += (long) i;
                    } else {
                        break;
                    }
                }
                String str = new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                try {
                    fileInputStream.close();
                } catch (Throwable th) {
                }
                return str;
            } catch (Throwable th2) {
                if (fileInputStream != null) {
                    try {
                        fileInputStream.close();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            }
        } catch (Throwable th4) {
            fileInputStream = null;
        }
    }

    private static String canonicalPath(File file) {
        try {
            return file.getCanonicalPath();
        } catch (Throwable th) {
            return file.getAbsolutePath();
        }
    }

    private static int countChunksLocked() {
        Iterator<List<Chunk>> it = chunksByFile.values().iterator();
        int size = 0;
        while (it.hasNext()) {
            size += it.next().size();
        }
        return size;
    }

    private static final class FileMeta {
        final long mtime;
        final long size;

        FileMeta(long j, long j2) {
            this.mtime = j;
            this.size = j2;
        }
    }

    private static final class Chunk {
        final String file;
        final String text;
        final float[] vec;

        Chunk(String str, String str2, float[] fArr) {
            this.file = str;
            this.text = str2;
            this.vec = fArr;
        }
    }

    private static final class Scored {
        final Chunk chunk;
        final double score;

        Scored(Chunk chunk, double d) {
            this.chunk = chunk;
            this.score = d;
        }
    }

    private static final class ScanResult {
        boolean anyReadable;
        final List<File> files;
        final Set<String> paths;

        private ScanResult() {
            this.files = new ArrayList();
            this.paths = new HashSet();
            this.anyReadable = false;
        }
    }
}
