package com.local.workbench;

import com.local.workbench.core.LlmService;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class CloudChat {
    private static final String ANTHROPIC_VERSION = "2023-06-01";
    private static final int CONNECT_RETRY = 1;
    public static final int DEFAULT_TIMEOUT_MS = 15000;
    private static final String ENDPOINT = "https://api.deepseek.com/anthropic/v1/messages";
    private static final int ERROR_BODY_MAX_BYTES = 4096;
    private static final int ERROR_BODY_MAX_CHARS = 300;
    public static final String E_CLOUD_HTTP = "E_CLOUD_HTTP";
    public static final String E_CLOUD_KEY = "E_CLOUD_KEY";
    public static final String E_CLOUD_NETWORK = "E_CLOUD_NETWORK";
    public static final String E_CLOUD_QUOTA = "E_CLOUD_QUOTA";
    public static final String E_CLOUD_REQUEST = "E_CLOUD_REQUEST";
    public static final String E_CLOUD_TIMEOUT = "E_CLOUD_TIMEOUT";
    public static final int MAX_REQUEST_BYTES = 1000000;
    public static final int MAX_RESPONSE_BYTES = 8000000;
    private static final long RETRY_BACKOFF_MS = 300;
    private static final int STREAM_BUFFER = 4096;
    private static final int TAIL_WINDOW_CHARS = 4096;
    private static volatile boolean requireEndMarker = true;
    private static volatile int connectTimeoutMs = 15000;
    public static final int DEFAULT_READ_TIMEOUT_MS = 120000;
    private static volatile int readTimeoutMs = DEFAULT_READ_TIMEOUT_MS;

    public static boolean requireEndMarker() {
        return requireEndMarker;
    }

    public static void setRequireEndMarker(boolean z) {
        requireEndMarker = z;
    }

    public static boolean sseEnded(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        return str.contains("[DONE]") || str.contains("message_stop") || str.contains("stop_reason");
    }

    public static boolean exceedsRequestLimit(int i) {
        return i > 1000000;
    }

    public static boolean exceedsResponseLimit(long j) {
        return j > 8000000;
    }

    private CloudChat() {
    }

    public static int getTimeoutMs() {
        return connectTimeoutMs;
    }

    public static void setTimeoutMs(int i) {
        if (i <= 0) {
            i = 15000;
        }
        connectTimeoutMs = i;
    }

    public static int getReadTimeoutMs() {
        return readTimeoutMs;
    }

    public static void setReadTimeoutMs(int i) {
        if (i <= 0) {
            i = DEFAULT_READ_TIMEOUT_MS;
        }
        readTimeoutMs = i;
    }

    public static void resetTimeouts() {
        connectTimeoutMs = 15000;
        readTimeoutMs = DEFAULT_READ_TIMEOUT_MS;
    }

    public static final class CloudException extends IOException {
        public final String code;

        public CloudException(String str, String str2) {
            super(str2);
            this.code = str == null ? CloudChat.E_CLOUD_NETWORK : str;
        }

        public CloudException(String str, String str2, Throwable th) {
            super(str2);
            this.code = str == null ? CloudChat.E_CLOUD_NETWORK : str;
            if (th != null) {
                initCause(th);
            }
        }
    }

    public static String errorCodeOf(Throwable th) {
        if (th instanceof CloudException) {
            return ((CloudException) th).code;
        }
        return "";
    }

    public static boolean isFallbackable(Throwable th) {
        String strErrorCodeOf = errorCodeOf(th);
        if (strErrorCodeOf.length() == 0) {
            return false;
        }
        return !E_CLOUD_REQUEST.equals(strErrorCodeOf);
    }

    public static String endpoint() {
        return ENDPOINT;
    }

    public static boolean hasKey() {
        return KeyStore.hasKey();
    }

    public static void stream(String str, OutputStream outputStream) throws Throwable {
        stream(str, outputStream, connectTimeoutMs, readTimeoutMs);
    }

    public static void stream(String str, OutputStream outputStream, int i) throws Throwable {
        if (i <= 0) {
            i = connectTimeoutMs;
        }
        stream(str, outputStream, i, readTimeoutMs);
    }

    private static void stream(String str, OutputStream outputStream, int i, int i2) throws Throwable {
        if (outputStream == null) {
            throw new CloudException(E_CLOUD_REQUEST, "CloudChat.stream: clientOut 为 null");
        }
        if (str == null || str.isEmpty()) {
            throw new CloudException(E_CLOUD_REQUEST, "CloudChat.stream: 请求体为空");
        }
        byte[] bytes = str.getBytes(StandardCharsets.UTF_8);
        if (exceedsRequestLimit(bytes.length)) {
            throw new CloudException(E_CLOUD_REQUEST, "请求体过大（" + bytes.length + " 字节，上限 " + MAX_REQUEST_BYTES + "）");
        }
        String key = KeyStore.getKey();
        if (key == null) {
            throw new CloudException(E_CLOUD_KEY, "未配置 DeepSeek API Key，请先在设置里保存");
        }
        IOException e = null;
        for (int i3 = 0; i3 <= 1; i3++) {
            Counter counter = new Counter();
            try {
                streamOnce(bytes, key, outputStream, i, i2, counter);
                return;
            } catch (CloudException e2) {
                throw e2;
            } catch (IOException e3) {
                e = e3;
                if (counter.written > 0) {
                    throw e;
                }
                if (i3 < 1) {
                    try {
                        Thread.sleep(RETRY_BACKOFF_MS);
                    } catch (InterruptedException e4) {
                        Thread.currentThread().interrupt();
                        throw new CloudException(E_CLOUD_NETWORK, "云端连接失败（重试被中断）", e4);
                    }
                } else {
                    throw wrapNetwork(e);
                }
            }
        }
        throw wrapNetwork(e);
    }

    private static CloudException wrapNetwork(IOException iOException) {
        if (iOException == null) {
            return new CloudException(E_CLOUD_NETWORK, "云端连接失败");
        }
        if (iOException instanceof SocketTimeoutException) {
            return new CloudException(E_CLOUD_TIMEOUT, "云端请求超时", iOException);
        }
        if (iOException instanceof UnknownHostException) {
            return new CloudException(E_CLOUD_NETWORK, "云端不可达：域名解析失败", iOException);
        }
        if (iOException instanceof SSLException) {
            return new CloudException(E_CLOUD_NETWORK, "云端不可达：TLS 握手失败", iOException);
        }
        return new CloudException(E_CLOUD_NETWORK, "云端连接失败：" + safeIoMessage(iOException), iOException);
    }

    private static final class Counter {
        long written;

        private Counter() {
            this.written = 0L;
        }
    }

    private static void streamOnce(byte[] bArr, String str, OutputStream outputStream, int i, int i2, Counter counter) throws Throwable {
        HttpsURLConnection httpsURLConnection = null;
        int i3 = 0;
        try {
            try {
                HttpsURLConnection httpsURLConnection2 = (HttpsURLConnection) new URL(ENDPOINT).openConnection();
                try {
                    try {
                        httpsURLConnection2.setConnectTimeout(i);
                        httpsURLConnection2.setReadTimeout(i2);
                        httpsURLConnection2.setRequestMethod("POST");
                        httpsURLConnection2.setDoOutput(true);
                        httpsURLConnection2.setDoInput(true);
                        httpsURLConnection2.setUseCaches(false);
                        httpsURLConnection2.setInstanceFollowRedirects(false);
                        httpsURLConnection2.setFixedLengthStreamingMode(bArr.length);
                        httpsURLConnection2.setRequestProperty("x-api-key", str);
                        httpsURLConnection2.setRequestProperty("anthropic-version", ANTHROPIC_VERSION);
                        httpsURLConnection2.setRequestProperty("content-type", "application/json; charset=utf-8");
                        httpsURLConnection2.setRequestProperty("accept", "text/event-stream");
                        OutputStream outputStream2 = httpsURLConnection2.getOutputStream();
                        try {
                            outputStream2.write(bArr);
                            outputStream2.flush();
                            closeQuietly(outputStream2);
                            int responseCode = httpsURLConnection2.getResponseCode();
                            if (responseCode < 200 || responseCode >= 300) {
                                throw httpError(httpsURLConnection2, responseCode);
                            }
                            InputStream inputStream = httpsURLConnection2.getInputStream();
                            try {
                                try {
                                    byte[] bArr2 = new byte[4096];
                                    StringBuilder sb = new StringBuilder();
                                    long j = 0;
                                    boolean z = false;
                                    while (true) {
                                        int i4 = inputStream.read(bArr2);
                                        if (i4 == -1) {
                                            outputStream.flush();
                                            if (requireEndMarker && !z) {
                                                throw new CloudException(E_CLOUD_HTTP, "云端流提前结束（未收到结束标记）");
                                            }
                                            closeQuietly(inputStream);
                                            if (httpsURLConnection2 != null) {
                                                httpsURLConnection2.disconnect();
                                                return;
                                            }
                                            return;
                                        }
                                        long j2 = i4;
                                        j += j2;
                                        if (exceedsResponseLimit(j)) {
                                            throw new CloudException(E_CLOUD_HTTP, "云端响应过大（超过 8000000 字节），已中止");
                                        }
                                        outputStream.write(bArr2, i3, i4);
                                        outputStream.flush();
                                        counter.written += j2;
                                        sb.append(new String(bArr2, 0, i4, StandardCharsets.UTF_8));
                                        if (sb.length() > 4096) {
                                            i3 = 0;
                                            sb.delete(0, sb.length() - 4096);
                                        } else {
                                            i3 = 0;
                                        }
                                        if (sseEnded(sb.toString())) {
                                            z = true;
                                        }
                                    }
                                } catch (IOException e) {
                                    e = e;
                                    i3 = 1;
                                    if (i3 == 0) {
                                        throw new CloudException(E_CLOUD_NETWORK, "云端连接失败：" + safeIoMessage(e), e);
                                    }
                                    throw e;
                                }
                            } catch (Throwable th) {
                                closeQuietly(inputStream);
                                throw th;
                            }
                        } catch (Throwable th2) {
                            closeQuietly(outputStream2);
                            throw th2;
                        }
                    } catch (IOException e2) {
                        e = e2;
                    }
                } catch (CloudException e3) {
                } catch (SocketTimeoutException e4) {
                    e = e4;
                    throw new CloudException(E_CLOUD_TIMEOUT, "云端请求超时（" + i + "ms 内未响应）", e);
                } catch (UnknownHostException e5) {
                    e = e5;
                    throw new CloudException(E_CLOUD_NETWORK, "云端不可达：域名解析失败", e);
                } catch (SSLException e6) {
                    e = e6;
                    throw new CloudException(E_CLOUD_NETWORK, "云端不可达：TLS 握手失败", e);
                } catch (Throwable th3) {
                    th = th3;
                    httpsURLConnection = httpsURLConnection2;
                    if (httpsURLConnection != null) {
                        httpsURLConnection.disconnect();
                    }
                    throw th;
                }
            } catch (Throwable th4) {
                th = th4;
            }
        } catch (CloudException e7) {
            throw e7;
        } catch (SocketTimeoutException e8) {
            e = e8;
        } catch (UnknownHostException e9) {
            e = e9;
        } catch (SSLException e10) {
            e = e10;
        } catch (IOException e11) {
            e = e11;
        }
    }

    private static CloudException httpError(HttpURLConnection httpURLConnection, int i) {
        String str;
        String strSafeReason = safeReason(httpURLConnection);
        String strRedactSnippet = redactSnippet(readLimited(httpURLConnection.getErrorStream()));
        if (i == 401 || i == 403) {
            str = E_CLOUD_KEY;
        } else if (i == 429) {
            str = E_CLOUD_QUOTA;
        } else {
            str = E_CLOUD_HTTP;
        }
        return new CloudException(str, "DeepSeek API 请求失败：HTTP " + i + (strSafeReason.isEmpty() ? "" : " " + strSafeReason) + "，摘要：" + strRedactSnippet);
    }

    private static String redactSnippet(String str) {
        if (str == null || str.length() == 0) {
            return "(空)";
        }
        String strTrim = str.replace('\r', ' ').replace('\n', ' ').replaceAll("sk-[A-Za-z0-9_\\-]{8,}", "sk-***").replaceAll("(?i)(bearer\\s+)[A-Za-z0-9._\\-]{6,}", "$1***").replaceAll("(?i)((?:api[_-]?key|apikey|token|secret)\\s*[:=]\\s*)\\S{4,}", "$1***").trim();
        if (strTrim.length() > 300) {
            strTrim = strTrim.substring(0, 300) + "…";
        }
        return strTrim.length() == 0 ? "(空)" : strTrim;
    }

    private static String safeIoMessage(IOException iOException) {
        if (iOException == null) {
            return "未知错误";
        }
        String message = iOException.getMessage();
        if (message == null || message.length() == 0) {
            return iOException.getClass().getSimpleName();
        }
        if (message.length() > 120) {
            message = message.substring(0, 120) + "…";
        }
        return iOException.getClass().getSimpleName() + "：" + message;
    }

    private static String safeReason(HttpURLConnection httpURLConnection) {
        try {
            String responseMessage = httpURLConnection.getResponseMessage();
            return responseMessage == null ? "" : responseMessage.trim();
        } catch (IOException e) {
            return "";
        }
    }

    private static String readLimited(InputStream inputStream) {
        int i;
        if (inputStream == null) {
            return "(空)";
        }
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try {
            byte[] bArr = new byte[LlmService.DEFAULT_MAX_TOKENS];
            int i2 = 0;
            while (i2 < 4096 && (i = inputStream.read(bArr)) != -1) {
                int iMin = Math.min(i, 4096 - i2);
                byteArrayOutputStream.write(bArr, 0, iMin);
                i2 += iMin;
            }
        } catch (IOException e) {
        } catch (Throwable th) {
            closeQuietly(inputStream);
            throw th;
        }
        closeQuietly(inputStream);
        String strTrim = new String(byteArrayOutputStream.toByteArray(), StandardCharsets.UTF_8).trim();
        if (strTrim.isEmpty()) {
            return "(空)";
        }
        if (strTrim.length() > 300) {
            return strTrim.substring(0, 300) + "…";
        }
        return strTrim;
    }

    private static void closeQuietly(Closeable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (IOException e) {
        }
    }
}
