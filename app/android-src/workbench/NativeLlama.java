package com.local.workbench;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class NativeLlama {
    private static final boolean LOADED;
    private static final String LOAD_ERROR;
    private long handle;
    private final Object ioLock = new Object();

    public interface TokenCallback {
        void onToken(String str);
    }

    private static native float[] nativeEmbed(long j, String str);

    private static native void nativeFree(long j);

    private static native int nativeGenerate(long j, String str, int i, float f, TokenCallback tokenCallback);

    private static native long nativeInit(String str, int i, int i2, boolean z);

    public boolean load(String str, int i, int i2, boolean z) {
        boolean z2;
        synchronized (this.ioLock) {
            if (this.handle != 0) {
                try {
                    nativeFree(this.handle);
                } catch (Throwable th) {
                }
                this.handle = 0L;
            }
            this.handle = nativeInit(str, i, i2, z);
            z2 = this.handle != 0;
        }
        return z2;
    }

    public int generate(String str, int i, float f, TokenCallback tokenCallback) {
        synchronized (this.ioLock) {
            if (this.handle == 0) {
                return -1;
            }
            return nativeGenerate(this.handle, str, i, f, tokenCallback);
        }
    }

    public float[] embed(String str) {
        synchronized (this.ioLock) {
            if (this.handle == 0) {
                return null;
            }
            return nativeEmbed(this.handle, str);
        }
    }

    public void free() {
        synchronized (this.ioLock) {
            if (this.handle != 0) {
                nativeFree(this.handle);
                this.handle = 0L;
            }
        }
    }

    static {
        String strValueOf;
        boolean z;
        try {
            System.loadLibrary("llamajni");
            strValueOf = null;
            z = true;
        } catch (Throwable th) {
            strValueOf = String.valueOf(th);
            z = false;
        }
        LOADED = z;
        LOAD_ERROR = strValueOf;
    }

    public static boolean available() {
        return LOADED;
    }

    public static String loadError() {
        return LOAD_ERROR;
    }
}
