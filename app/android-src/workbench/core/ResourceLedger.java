package com.local.workbench.core;

import android.content.Context;
import com.local.workbench.ModelManager;
import java.io.File;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ResourceLedger {
    public static final long UNKNOWN = -1;

    public interface Reader {
        long dbBytes();

        long embedBytes();

        boolean embedReady();

        long heapMaxBytes();

        long heapTotalBytes();

        long heapUsedBytes();

        long memAvailableBytes();

        long memTotalBytes();

        long modelBytes();

        boolean modelReady();

        String modelStatus();

        long walBytes();
    }

    private ResourceLedger() {
    }

    public static final class Snapshot {
        public final long dbBytes;
        public final long embedBytes;
        public final boolean embedReady;
        public final long heapMaxBytes;
        public final long heapTotalBytes;
        public final long heapUsedBytes;
        public final long memAvailableBytes;
        public final long memTotalBytes;
        public final long modelBytes;
        public final boolean modelReady;
        public final String modelStatus;
        public final double walBloat;
        public final long walBytes;
        public final double walRatio;

        Snapshot(long j, long j2, double d, double d2, String str, boolean z, long j3, boolean z2, long j4, long j5, long j6, long j7, long j8, long j9) {
            this.dbBytes = j;
            this.walBytes = j2;
            this.walRatio = d;
            this.walBloat = d2;
            this.modelStatus = str == null ? "unavailable" : str;
            this.modelReady = z;
            this.modelBytes = j3;
            this.embedReady = z2;
            this.embedBytes = j4;
            this.heapUsedBytes = j5;
            this.heapTotalBytes = j6;
            this.heapMaxBytes = j7;
            this.memAvailableBytes = j8;
            this.memTotalBytes = j9;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("dbBytes", Long.valueOf(this.dbBytes));
                jSONObject.put("walBytes", Long.valueOf(this.walBytes));
                jSONObject.put("walRatio", Double.valueOf(this.walRatio));
                jSONObject.put("walBloat", Double.valueOf(this.walBloat));
                jSONObject.put("modelStatus", this.modelStatus);
                jSONObject.put("modelReady", Boolean.valueOf(this.modelReady));
                jSONObject.put("modelBytes", Long.valueOf(this.modelBytes));
                jSONObject.put("embedReady", Boolean.valueOf(this.embedReady));
                jSONObject.put("embedBytes", Long.valueOf(this.embedBytes));
                jSONObject.put("heapUsedBytes", Long.valueOf(this.heapUsedBytes));
                jSONObject.put("heapTotalBytes", Long.valueOf(this.heapTotalBytes));
                jSONObject.put("heapMaxBytes", Long.valueOf(this.heapMaxBytes));
                jSONObject.put("memAvailableBytes", Long.valueOf(this.memAvailableBytes));
                jSONObject.put("memTotalBytes", Long.valueOf(this.memTotalBytes));
            } catch (Throwable th) {
            }
            return jSONObject;
        }

        public String toString() {
            return "Snapshot{db=" + this.dbBytes + ", wal=" + this.walBytes + ", walRatio=" + this.walRatio + ", model=" + this.modelStatus + ", heapUsed=" + this.heapUsedBytes + "}";
        }
    }

    public static Snapshot snapshot(Core core) {
        return snapshot(new AndroidReader(core));
    }

    public static Snapshot snapshot(Reader reader) {
        long jDbBytes;
        long jWalBytes;
        boolean zModelReady;
        long jModelBytes;
        long jEmbedBytes;
        long jHeapUsedBytes;
        long jHeapTotalBytes;
        long jHeapMaxBytes;
        long jMemAvailableBytes;
        long jMemTotalBytes;
        String str;
        boolean z;
        boolean z2;
        String strTrim = "unavailable";
        boolean zEmbedReady = false;
        if (reader == null) {
            jDbBytes = -1;
            jWalBytes = -1;
            jModelBytes = -1;
            jEmbedBytes = -1;
            jHeapUsedBytes = -1;
            jHeapTotalBytes = -1;
            jHeapMaxBytes = -1;
            jMemAvailableBytes = -1;
            jMemTotalBytes = -1;
            str = "unavailable";
            z2 = false;
            z = false;
        } else {
            try {
                jDbBytes = reader.dbBytes();
            } catch (Throwable th) {
                jDbBytes = -1;
            }
            try {
                jWalBytes = reader.walBytes();
            } catch (Throwable th2) {
                jWalBytes = -1;
            }
            try {
                String strModelStatus = reader.modelStatus();
                if (strModelStatus != null && strModelStatus.trim().length() > 0) {
                    strTrim = strModelStatus.trim();
                }
            } catch (Throwable th3) {
            }
            try {
                zModelReady = reader.modelReady();
            } catch (Throwable th4) {
                zModelReady = false;
            }
            try {
                jModelBytes = reader.modelBytes();
            } catch (Throwable th5) {
                jModelBytes = -1;
            }
            try {
                zEmbedReady = reader.embedReady();
            } catch (Throwable th6) {
            }
            try {
                jEmbedBytes = reader.embedBytes();
            } catch (Throwable th7) {
                jEmbedBytes = -1;
            }
            try {
                jHeapUsedBytes = reader.heapUsedBytes();
            } catch (Throwable th8) {
                jHeapUsedBytes = -1;
            }
            try {
                jHeapTotalBytes = reader.heapTotalBytes();
            } catch (Throwable th9) {
                jHeapTotalBytes = -1;
            }
            try {
                jHeapMaxBytes = reader.heapMaxBytes();
            } catch (Throwable th10) {
                jHeapMaxBytes = -1;
            }
            try {
                jMemAvailableBytes = reader.memAvailableBytes();
            } catch (Throwable th11) {
                jMemAvailableBytes = -1;
            }
            try {
                jMemTotalBytes = reader.memTotalBytes();
                str = strTrim;
                z = zEmbedReady;
                z2 = zModelReady;
            } catch (Throwable th12) {
                jMemTotalBytes = -1;
                str = strTrim;
                z = zEmbedReady;
                z2 = zModelReady;
            }
        }
        if (jDbBytes < 0) {
            jDbBytes = -1;
        }
        if (jWalBytes < 0) {
            jWalBytes = -1;
        }
        return new Snapshot(jDbBytes, jWalBytes, ratio(jDbBytes, jWalBytes), bloat(jDbBytes, jWalBytes), str, z2, jModelBytes < 0 ? -1L : jModelBytes, z, jEmbedBytes < 0 ? -1L : jEmbedBytes, jHeapUsedBytes < 0 ? -1L : jHeapUsedBytes, jHeapTotalBytes < 0 ? -1L : jHeapTotalBytes, jHeapMaxBytes < 0 ? -1L : jHeapMaxBytes, jMemAvailableBytes < 0 ? -1L : jMemAvailableBytes, jMemTotalBytes < 0 ? -1L : jMemTotalBytes);
    }

    public static double ratio(long j, long j2) {
        if (j < 0 || j2 < 0) {
            return -1.0d;
        }
        long j3 = j + j2;
        if (j3 <= 0) {
            return 0.0d;
        }
        return j2 / j3;
    }

    public static double bloat(long j, long j2) {
        if (j < 0 || j2 < 0 || j <= 0) {
            return -1.0d;
        }
        return j2 / j;
    }

    public static final class AndroidReader implements Reader {
        private static final String SERVICE_ACTIVITY = "activity";
        private final Core core;

        public AndroidReader(Core core) {
            this.core = core;
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long dbBytes() {
            return ResourceLedger.sizeOf(databaseFile());
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long walBytes() {
            File fileDatabaseFile = databaseFile();
            if (fileDatabaseFile == null) {
                return -1L;
            }
            return ResourceLedger.sizeOf(new File(fileDatabaseFile.getAbsolutePath() + "-wal"));
        }

        private File databaseFile() {
            try {
                if (this.core != null && this.core.db() != null) {
                    return this.core.db().databaseFile();
                }
                return null;
            } catch (Throwable th) {
                return null;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public String modelStatus() {
            try {
                if (this.core != null && this.core.llm() != null) {
                    return this.core.llm().status();
                }
                return "unavailable";
            } catch (Throwable th) {
                return "unavailable";
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public boolean modelReady() {
            try {
                if (this.core != null && this.core.llm() != null) {
                    return this.core.llm().fileReady();
                }
                return false;
            } catch (Throwable th) {
                return false;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long modelBytes() {
            try {
                return ResourceLedger.sizeOf(ModelManager.modelFile());
            } catch (Throwable th) {
                return -1L;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public boolean embedReady() {
            try {
                return ModelManager.embedReady();
            } catch (Throwable th) {
                return false;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long embedBytes() {
            try {
                return ResourceLedger.sizeOf(ModelManager.embedFile());
            } catch (Throwable th) {
                return -1L;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long heapUsedBytes() {
            try {
                Runtime runtime = Runtime.getRuntime();
                return runtime.totalMemory() - runtime.freeMemory();
            } catch (Throwable th) {
                return -1L;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long heapTotalBytes() {
            try {
                return Runtime.getRuntime().totalMemory();
            } catch (Throwable th) {
                return -1L;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long heapMaxBytes() {
            try {
                return Runtime.getRuntime().maxMemory();
            } catch (Throwable th) {
                return -1L;
            }
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long memAvailableBytes() {
            return memoryInfo()[0];
        }

        @Override // com.local.workbench.core.ResourceLedger.Reader
        public long memTotalBytes() {
            return memoryInfo()[1];
        }

        private long[] memoryInfo() {
            long[] jArr = {-1, -1};
            Context context = null;
            try {
                if (this.core != null) {
                    context = this.core.context();
                }
            } catch (Throwable th) {
            }
            if (context == null) {
                return jArr;
            }
            try {
                Object objInvoke = context.getClass().getMethod("getSystemService", String.class).invoke(context, SERVICE_ACTIVITY);
                if (objInvoke == null) {
                    return jArr;
                }
                Class<?> cls = Class.forName("android.app.ActivityManager$MemoryInfo");
                Object objNewInstance = cls.newInstance();
                objInvoke.getClass().getMethod("getMemoryInfo", cls).invoke(objInvoke, objNewInstance);
                Object obj = cls.getField("availMem").get(objNewInstance);
                Object obj2 = cls.getField("totalMem").get(objNewInstance);
                if (obj instanceof Number) {
                    jArr[0] = ((Number) obj).longValue();
                }
                if (obj2 instanceof Number) {
                    jArr[1] = ((Number) obj2).longValue();
                }
            } catch (Throwable th2) {
            }
            return jArr;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static long sizeOf(File file) {
        if (file == null) {
            return -1L;
        }
        try {
            if (file.exists()) {
                return file.length();
            }
            return 0L;
        } catch (Throwable th) {
            return -1L;
        }
    }
}
