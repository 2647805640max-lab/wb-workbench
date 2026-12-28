package com.local.workbench.stream;

import android.content.Context;
import android.util.Log;
import com.local.workbench.MagnetPlayerActivity;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class TrackerList {
    private static final long CACHE_TTL_MS = 604800000;
    private static final String TAG = "WB-Magnet";
    private static final String[] REMOTE_SOURCES = {"https://newtrackon.com/api/stable", "https://ngosang.github.io/trackerslist/trackers_best.txt"};
    private static final String[] BUILTIN = {"udp://tracker.opentrackr.org:1337/announce", "udp://open.demonii.com:1337/announce", "udp://open.stealth.si:80/announce", "udp://tracker.torrent.eu.org:451/announce", "udp://explodie.org:6969/announce", "udp://tracker.tiny-vps.com:6969/announce", "udp://tracker.dler.org:6969/announce", "udp://tracker.openbittorrent.com:6969/announce", "udp://exodus.desync.com:6969/announce", "udp://tracker.qu.ax:6969/announce", "udp://tracker.theoks.net:6969/announce", "https://tracker.tamersunion.org:443/announce", "http://tracker.opentrackr.org:1337/announce", "http://tracker.openbittorrent.com:80/announce", "http://tracker.dler.org:6969/announce", "https://tracker.gbitt.info:443/announce", "https://tracker.torrent.eu.org:451/announce", "https://tr.bangumi.moe:9696/announce"};

    private TrackerList() {
    }

    private static File cacheFile(Context context) {
        return new File(new File(context.getFilesDir(), MagnetPlayerActivity.EXTRA_MAGNET), "trackers.txt");
    }

    public static List<String> all(Context context) {
        ArrayList arrayList = new ArrayList();
        addAll(arrayList, BUILTIN);
        File fileCacheFile = cacheFile(context);
        List<String> lines = readLines(fileCacheFile);
        if (!lines.isEmpty()) {
            addAll(arrayList, (String[]) lines.toArray(new String[0]));
        }
        if (System.currentTimeMillis() - fileCacheFile.lastModified() > CACHE_TTL_MS) {
            refreshAsync(context.getApplicationContext(), fileCacheFile);
        }
        return arrayList;
    }

    private static void refreshAsync(Context context, final File file) {
        Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.stream.TrackerList.1
            /* JADX WARN: Code duplicated, block: B:12:0x0037 A[PHI: r4
  0x0037: PHI (r4v3 java.net.HttpURLConnection) = (r4v2 java.net.HttpURLConnection), (r4v6 java.net.HttpURLConnection), (r4v6 java.net.HttpURLConnection) binds: [B:50:0x011e, B:30:0x008d, B:11:0x0035] A[DONT_GENERATE, DONT_INLINE]] */
            @Override // java.lang.Runnable
            public void run() {
                HttpURLConnection httpURLConnection;
                Throwable th;
                for (int i = 0; i < TrackerList.REMOTE_SOURCES.length; i++) {
                    try {
                        httpURLConnection = (HttpURLConnection) new URL(TrackerList.REMOTE_SOURCES[i]).openConnection();
                        try {
                            httpURLConnection.setConnectTimeout(6000);
                            httpURLConnection.setReadTimeout(6000);
                            httpURLConnection.setRequestProperty("User-Agent", "workbench-magnet/1.0");
                            if (httpURLConnection.getResponseCode() == 200) {
                                String[] strArrSplit = TrackerList.readAll(httpURLConnection).split("\n");
                                StringBuilder sb = new StringBuilder();
                                int i2 = 0;
                                for (int i3 = 0; i3 < strArrSplit.length && i2 < 40; i3++) {
                                    String strTrim = strArrSplit[i3].trim();
                                    if ((strTrim.startsWith("udp://") || strTrim.startsWith("http://") || strTrim.startsWith("https://")) && strTrim.contains("/announce")) {
                                        sb.append(strTrim).append('\n');
                                        i2++;
                                    }
                                }
                                if (i2 != 0) {
                                    File parentFile = file.getParentFile();
                                    if (parentFile != null && !parentFile.exists()) {
                                        parentFile.mkdirs();
                                    }
                                    FileOutputStream fileOutputStream = new FileOutputStream(file);
                                    try {
                                        fileOutputStream.write(sb.toString().getBytes("UTF-8"));
                                        fileOutputStream.close();
                                        Log.i(TrackerList.TAG, "tracker 列表已更新（" + TrackerList.REMOTE_SOURCES[i] + "）：" + i2 + " 条");
                                        if (httpURLConnection != null) {
                                            httpURLConnection.disconnect();
                                            return;
                                        }
                                        return;
                                    } catch (Throwable th2) {
                                        fileOutputStream.close();
                                        throw th2;
                                    }
                                }
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                            } else if (httpURLConnection != null) {
                                httpURLConnection.disconnect();
                            }
                        } catch (Throwable th3) {
                            th = th3;
                            try {
                                Log.i(TrackerList.TAG, "tracker 源不可用 " + TrackerList.REMOTE_SOURCES[i] + "：" + th.getMessage());
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                            } catch (Throwable th4) {
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                                throw th4;
                            }
                        }
                    } catch (Throwable th5) {
                        httpURLConnection = null;
                        th = th5;
                    }
                }
            }
        }, "wb-magnet-trackers");
        thread.setDaemon(true);
        thread.start();
    }

    private static void addAll(List<String> list, String[] strArr) {
        for (String str : strArr) {
            String strTrim = str.trim();
            if (strTrim.length() != 0 && !list.contains(strTrim)) {
                list.add(strTrim);
            }
        }
    }

    private static List<String> readLines(File file) {
        ArrayList arrayList = new ArrayList();
        if (file == null || !file.exists()) {
            return arrayList;
        }
        FileInputStream fileInputStream = null;
        try {
            try {
                FileInputStream fileInputStream2 = new FileInputStream(file);
                try {
                    byte[] bArr = new byte[(int) Math.min(file.length(), 65536L)];
                    int i = fileInputStream2.read(bArr);
                    if (i > 0) {
                        for (String str : new String(bArr, 0, i, "UTF-8").split("\n")) {
                            String strTrim = str.trim();
                            if (strTrim.length() > 8 && strTrim.toLowerCase(Locale.ROOT).contains("/announce")) {
                                arrayList.add(strTrim);
                            }
                        }
                        fileInputStream2.close();
                    } else {
                        try {
                            fileInputStream2.close();
                        } catch (Throwable th) {
                        }
                        return arrayList;
                    }
                } catch (Throwable th2) {
                    fileInputStream = fileInputStream2;
                    if (fileInputStream != null) {
                        fileInputStream.close();
                    }
                    return arrayList;
                }
            } catch (Throwable th3) {
            }
        } catch (Throwable th4) {
        }
        return arrayList;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String readAll(HttpURLConnection httpURLConnection) throws Exception {
        InputStream inputStream = httpURLConnection.getInputStream();
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try {
            byte[] bArr = new byte[4096];
            do {
                int i = inputStream.read(bArr);
                if (i <= 0) {
                    break;
                }
                byteArrayOutputStream.write(bArr, 0, i);
            } while (byteArrayOutputStream.size() <= 65536);
            return new String(byteArrayOutputStream.toByteArray(), "UTF-8");
        } finally {
            try {
                inputStream.close();
            } catch (Throwable th) {
            }
        }
    }
}
