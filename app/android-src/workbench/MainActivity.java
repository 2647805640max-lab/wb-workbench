package com.local.workbench;

import android.app.Activity;
import android.content.Intent;
import android.media.AudioRecord;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;
import com.local.workbench.core.CoreApi;
import com.local.workbench.core.LlmService;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public class MainActivity extends Activity {
    private static final String ASR_URL = "http://127.0.0.1:8792/transcribe";
    private static final int REQ_NOTIFY = 2482;
    private static final int REQ_PICK_IMAGE = 2481;
    private static final int REQ_VOICE_PERM = 2484;
    private static final int VOICE_MAX_SECONDS = 60;
    private static final int VOICE_SR = 16000;
    private ValueCallback<Uri[]> filePathCallback;
    private LocalServer server;
    private WebView web;
    private volatile boolean voiceRecording = false;
    private volatile boolean voiceStop = false;
    private volatile boolean voiceTranscribing = false;
    private volatile AudioRecord voiceRecord = null;
    private final Object voiceLock = new Object();

    @Override // android.app.Activity
    protected void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        try {
            Startup.stage("onCreate start, SDK=" + Build.VERSION.SDK_INT + " ABI=" + Build.SUPPORTED_ABIS[0]);
            ModelManager.init(this);
            Startup.stage("ModelManager ok");
            ModelManager.ensureFromAssets();
            ModelManager.ensureEmbedFromAssets();
            Startup.stage("model unpack scheduled");
            this.server = AppCore.ensure(this);
            Startup.stage("AppCore ok, server bound=" + this.server.waitBound(LlmService.QUEUE_WAIT_MS));
            if (BgPrefs.keepAlive(this)) {
                WorkbenchService.start(this);
            }
            try {
                this.web = new WebView(this);
                WebSettings settings = this.web.getSettings();
                settings.setJavaScriptEnabled(true);
                settings.setDomStorageEnabled(true);
                settings.setDatabaseEnabled(true);
                settings.setLoadWithOverviewMode(true);
                settings.setUseWideViewPort(true);
                settings.setSupportZoom(false);
                settings.setMixedContentMode(1);
                settings.setAllowFileAccess(false);
                settings.setAllowContentAccess(true);
                settings.setSavePassword(false);
                CookieManager.getInstance().setAcceptCookie(true);
                final String str = "http://127.0.0.1:8790/index.html#t=" + this.server.token();
                this.web.setWebViewClient(new WebViewClient() { // from class: com.local.workbench.MainActivity.1
                    private boolean retried = false;

                    @Override // android.webkit.WebViewClient
                    public boolean shouldOverrideUrlLoading(WebView webView, WebResourceRequest webResourceRequest) {
                        String string = webResourceRequest.getUrl().toString();
                        if (string.startsWith("wb://grant-storage")) {
                            MainActivity.this.openStorageSettings();
                            return true;
                        }
                        if (string.startsWith("wb://voice-stop")) {
                            MainActivity.this.stopVoiceInput();
                            return true;
                        }
                        if (string.startsWith("wb://voice")) {
                            MainActivity.this.startVoiceInput();
                            return true;
                        }
                        if (string.startsWith("http://127.0.0.1") || string.startsWith("file://")) {
                            return false;
                        }
                        try {
                            MainActivity.this.startActivity(new Intent("android.intent.action.VIEW", webResourceRequest.getUrl()));
                        } catch (Throwable th) {
                        }
                        return true;
                    }

                    @Override // android.webkit.WebViewClient
                    public void onReceivedError(WebView webView, WebResourceRequest webResourceRequest, WebResourceError webResourceError) {
                        if (!this.retried && webResourceRequest != null && webResourceRequest.isForMainFrame()) {
                            this.retried = true;
                            webView.postDelayed(new Runnable() { // from class: com.local.workbench.MainActivity.1.1
                                @Override // java.lang.Runnable
                                public void run() {
                                    MainActivity.this.web.loadUrl(str);
                                }
                            }, 800L);
                        }
                    }
                });
                this.web.setWebChromeClient(new WebChromeClient() { // from class: com.local.workbench.MainActivity.2
                    @Override // android.webkit.WebChromeClient
                    public boolean onShowFileChooser(WebView webView, ValueCallback<Uri[]> valueCallback, WebChromeClient.FileChooserParams fileChooserParams) {
                        Intent intent;
                        if (MainActivity.this.filePathCallback != null) {
                            MainActivity.this.filePathCallback.onReceiveValue(null);
                        }
                        MainActivity.this.filePathCallback = valueCallback;
                        try {
                            List acceptTypes = MainActivity.parseAcceptTypes(fileChooserParams);
                            boolean z = !acceptTypes.isEmpty();
                            for (int i = 0; i < acceptTypes.size(); i++) {
                                if (!MainActivity.isImageAccept((String) acceptTypes.get(i))) {
                                    z = false;
                                    break;
                                }
                            }
                            if (z) {
                                if (Build.VERSION.SDK_INT >= 33) {
                                    intent = new Intent("android.provider.action.PICK_IMAGES");
                                } else {
                                    intent = new Intent("android.intent.action.GET_CONTENT");
                                    intent.addCategory("android.intent.category.OPENABLE");
                                    intent.setType("image/*");
                                }
                                MainActivity.this.startActivityForResult(Intent.createChooser(intent, "选择照片"), MainActivity.REQ_PICK_IMAGE);
                            } else {
                                Intent intent2 = new Intent("android.intent.action.OPEN_DOCUMENT");
                                intent2.addCategory("android.intent.category.OPENABLE");
                                intent2.setType("*/*");
                                intent2.putExtra("android.intent.extra.ALLOW_MULTIPLE", true);
                                String[] strArrBuildMimeTypes = MainActivity.buildMimeTypes(acceptTypes);
                                if (strArrBuildMimeTypes.length > 0) {
                                    intent2.putExtra("android.intent.extra.MIME_TYPES", strArrBuildMimeTypes);
                                }
                                MainActivity.this.startActivityForResult(intent2, MainActivity.REQ_PICK_IMAGE);
                            }
                            return true;
                        } catch (Throwable th) {
                            MainActivity.this.filePathCallback = null;
                            if (valueCallback != null) {
                                try {
                                    valueCallback.onReceiveValue(null);
                                } catch (Throwable th2) {
                                }
                            }
                            return false;
                        }
                    }
                });
                setContentView(this.web, new ViewGroup.LayoutParams(-1, -1));
                ensureNotifyPermission();
                try {
                    LocalMobi.startAsync(getApplicationContext());
                } catch (Throwable th) {
                }
                this.web.loadUrl(str);
                Startup.stage("webview loaded");
            } catch (Throwable th2) {
                Startup.stage("webview failed: " + th2);
                TextView textView = new TextView(this);
                textView.setText("界面加载失败：" + th2 + "\n\n" + Startup.dump());
                textView.setTextSize(12.0f);
                setContentView(textView);
            }
        } catch (Throwable th3) {
            Startup.stage("init failed: " + th3);
            TextView textView2 = new TextView(this);
            textView2.setText("启动失败：" + th3 + "\n\n" + (NativeLlama.loadError() == null ? "" : NativeLlama.loadError()));
            textView2.setTextSize(13.0f);
            int i = (int) (getResources().getDisplayMetrics().density * 16.0f);
            textView2.setPadding(i, i, i, i);
            setContentView(textView2);
        }
    }

    private void ensureNotifyPermission() {
        try {
            Notifier.ensureChannels(this);
            if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != 0) {
                requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_NOTIFY);
            }
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void openStorageSettings() {
        try {
            if (Build.VERSION.SDK_INT >= 30) {
                startActivity(new Intent("android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION", Uri.parse("package:" + getPackageName())));
            } else {
                startActivity(new Intent("android.settings.APPLICATION_DETAILS_SETTINGS", Uri.parse("package:" + getPackageName())));
            }
        } catch (Throwable th) {
            try {
                startActivity(new Intent("android.settings.MANAGE_ALL_FILES_ACCESS_PERMISSION"));
            } catch (Throwable th2) {
            }
        }
    }

    private void handleBack() {
        if (this.web == null) {
            return;
        }
        this.web.evaluateJavascript("(function(){try{return (window.__wbBack && window.__wbBack()) ? 'handled' : 'none';}catch(e){return 'none';}})()", new ValueCallback<String>() { // from class: com.local.workbench.MainActivity.3
            @Override // android.webkit.ValueCallback
            public void onReceiveValue(String str) {
                if (str == null || str.contains("none")) {
                    if (MainActivity.this.web.canGoBack()) {
                        MainActivity.this.web.goBack();
                    } else {
                        MainActivity.this.moveTaskToBack(true);
                    }
                }
            }
        });
    }

    @Override // android.app.Activity
    public void onBackPressed() {
        handleBack();
    }

    @Override // android.app.Activity, android.view.KeyEvent.Callback
    public boolean onKeyDown(int i, KeyEvent keyEvent) {
        if (i == 4) {
            handleBack();
            return true;
        }
        return super.onKeyDown(i, keyEvent);
    }

    @Override // android.app.Activity
    protected void onActivityResult(int i, int i2, Intent intent) {
        if (i == REQ_PICK_IMAGE) {
            ValueCallback<Uri[]> valueCallback = this.filePathCallback;
            Uri[] uriArr = null;
            this.filePathCallback = null;
            if (valueCallback == null) {
                super.onActivityResult(i, i2, intent);
                return;
            }
            if (i2 == -1 && intent != null) {
                if (intent.getClipData() != null) {
                    int itemCount = intent.getClipData().getItemCount();
                    ArrayList arrayList = new ArrayList();
                    for (int i3 = 0; i3 < itemCount; i3++) {
                        Uri uri = intent.getClipData().getItemAt(i3).getUri();
                        if (uri != null) {
                            arrayList.add(uri);
                        }
                    }
                    if (!arrayList.isEmpty()) {
                        uriArr = (Uri[]) arrayList.toArray(new Uri[0]);
                    }
                }
                if (uriArr == null && intent.getData() != null) {
                    uriArr = new Uri[]{intent.getData()};
                }
            }
            valueCallback.onReceiveValue(uriArr);
            return;
        }
        super.onActivityResult(i, i2, intent);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void startVoiceInput() {
        if (this.voiceTranscribing) {
            return;
        }
        if (this.voiceRecording) {
            stopVoiceInput();
            return;
        }
        try {
            if (checkSelfPermission("android.permission.RECORD_AUDIO") != 0) {
                requestPermissions(new String[]{"android.permission.RECORD_AUDIO"}, REQ_VOICE_PERM);
            } else {
                startRecording();
            }
        } catch (Throwable th) {
            evalVoiceResult("error", "", "申请麦克风权限失败");
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void stopVoiceInput() {
        if (this.voiceRecording) {
            this.voiceStop = true;
            evalVoiceResult("transcribing", "", "");
        }
    }

    private void startRecording() {
        final AudioRecord audioRecord;
        Throwable th;
        synchronized (this.voiceLock) {
            if (!this.voiceRecording && !this.voiceTranscribing) {
                int minBufferSize = AudioRecord.getMinBufferSize(VOICE_SR, 16, 2);
                try {
                    audioRecord = new AudioRecord(1, VOICE_SR, 16, 2, Math.max(minBufferSize > 0 ? minBufferSize * 2 : 4096, AnswerCache.MAX_ANSWER_CHARS));
                    try {
                        if (audioRecord.getState() != 1) {
                            throw new IllegalStateException("麦克风不可用");
                        }
                        audioRecord.startRecording();
                        this.voiceRecord = audioRecord;
                        this.voiceStop = false;
                        this.voiceRecording = true;
                        Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.MainActivity.4
                            @Override // java.lang.Runnable
                            public void run() {
                                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                                short[] sArr = new short[1600];
                                int i = 0;
                                while (!MainActivity.this.voiceStop && i < 960000) {
                                    try {
                                        try {
                                            int i2 = audioRecord.read(sArr, 0, 1600);
                                            if (i2 <= 0) {
                                                if (i2 < 0) {
                                                    break;
                                                }
                                            } else {
                                                int iMin = Math.min(i2, 960000 - i);
                                                for (int i3 = 0; i3 < iMin; i3++) {
                                                    short s = sArr[i3];
                                                    byteArrayOutputStream.write(s & 255);
                                                    byteArrayOutputStream.write((s >> 8) & 255);
                                                }
                                                i += iMin;
                                            }
                                        } catch (Throwable th2) {
                                            try {
                                                audioRecord.stop();
                                            } catch (Throwable th3) {
                                            }
                                            audioRecord.release();
                                        }
                                    } catch (Throwable th4) {
                                    }
                                }
                                try {
                                    audioRecord.stop();
                                } catch (Throwable th5) {
                                }
                                audioRecord.release();
                                synchronized (MainActivity.this.voiceLock) {
                                    MainActivity.this.voiceRecord = null;
                                    MainActivity.this.voiceRecording = false;
                                }
                                byte[] byteArray = byteArrayOutputStream.toByteArray();
                                if (i < 4800) {
                                    MainActivity.this.voiceTranscribing = false;
                                    MainActivity.this.evalVoiceResult("cancel", "", "");
                                } else {
                                    MainActivity.this.voiceTranscribing = true;
                                    MainActivity.this.evalVoiceResult("transcribing", "", "");
                                    final byte[] bArrWav16k = MainActivity.wav16k(byteArray);
                                    new Thread(new Runnable() { // from class: com.local.workbench.MainActivity.4.1
                                        @Override // java.lang.Runnable
                                        public void run() {
                                            MainActivity.this.transcribeWav(bArrWav16k);
                                        }
                                    }, "wb-voice-asr").start();
                                }
                            }
                        }, "wb-voice-rec");
                        thread.setDaemon(true);
                        thread.start();
                    } catch (Throwable th2) {
                        th = th2;
                        if (audioRecord != null) {
                            try {
                                audioRecord.release();
                            } catch (Throwable th3) {
                            }
                        }
                        evalVoiceResult("error", "", "无法打开麦克风：" + (th.getMessage() == null ? "请检查是否被占用" : th.getMessage()));
                    }
                } catch (Throwable th4) {
                    audioRecord = null;
                    th = th4;
                }
            }
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static byte[] wav16k(byte[] bArr) {
        int length = bArr.length;
        byte[] bArr2 = new byte[length + 44];
        byte[] bArr3 = new byte[44];
        try {
            ByteBuffer byteBufferOrder = ByteBuffer.wrap(bArr3).order(ByteOrder.LITTLE_ENDIAN);
            byteBufferOrder.put("RIFF".getBytes("US-ASCII"));
            byteBufferOrder.putInt(length + 36);
            byteBufferOrder.put("WAVE".getBytes("US-ASCII"));
            byteBufferOrder.put("fmt ".getBytes("US-ASCII"));
            byteBufferOrder.putInt(16);
            byteBufferOrder.putShort((short) 1);
            byteBufferOrder.putShort((short) 1);
            byteBufferOrder.putInt(VOICE_SR);
            byteBufferOrder.putInt(CoreApi.MAX_MESSAGE_CHARS);
            byteBufferOrder.putShort((short) 2);
            byteBufferOrder.putShort((short) 16);
            byteBufferOrder.put("data".getBytes("US-ASCII"));
            byteBufferOrder.putInt(length);
        } catch (Throwable th) {
        }
        System.arraycopy(bArr3, 0, bArr2, 0, 44);
        System.arraycopy(bArr, 0, bArr2, 44, length);
        return bArr2;
    }

    /* JADX INFO: Access modifiers changed from: private */
    /* JADX WARN: Type inference failed for: r0v1, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r11v1, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r11v22, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r6v14, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r6v17, types: [java.lang.Throwable] */
    public void transcribeWav(byte[] bArr) {
        String str;
        HttpURLConnection httpURLConnection = null;
        JSONObject jSONObject = null;
        HttpURLConnection httpURLConnection2 = null;
        HttpURLConnection httpURLConnection3 = null;
        try {
            try {
                try {
                    HttpURLConnection httpURLConnection4 = (HttpURLConnection) new URL(ASR_URL).openConnection();
                    try {
                        httpURLConnection4.setConnectTimeout(3000);
                        httpURLConnection4.setReadTimeout(60000);
                        httpURLConnection4.setRequestMethod("POST");
                        httpURLConnection4.setDoOutput(true);
                        httpURLConnection4.setFixedLengthStreamingMode(bArr.length);
                        httpURLConnection4.setRequestProperty("Content-Type", "audio/wav");
                        httpURLConnection4.setRequestProperty("User-Agent", "workbench-voice/0.0.1");
                        OutputStream outputStream = httpURLConnection4.getOutputStream();
                        outputStream.write(bArr);
                        outputStream.flush();
                        outputStream.close();
                        int responseCode = httpURLConnection4.getResponseCode();
                        InputStream errorStream = responseCode >= 400 ? httpURLConnection4.getErrorStream() : httpURLConnection4.getInputStream();
                        if (errorStream != null) {
                            ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                            byte[] bArr2 = new byte[4096];
                            while (true) {
                                int i = errorStream.read(bArr2);
                                if (i > 0) {
                                    byteArrayOutputStream.write(bArr2, 0, i);
                                } else {
                                    try {
                                        break;
                                    } catch (Throwable th) {
                                    }
                                }
                            }
                            errorStream.close();
                            str = new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                        } else {
                            str = "";
                        }
                        try {
                            jSONObject = new JSONObject(str);
                        } catch (Throwable th2) {
                        }
                        if (responseCode == 200 && jSONObject != null && jSONObject.optBoolean("ok", false)) {
                            this.voiceTranscribing = false;
                            evalVoiceResult("ok", jSONObject.optString("text", ""), "");
                            if (httpURLConnection4 != null) {
                                try {
                                    httpURLConnection4.disconnect();
                                    return;
                                } catch (Throwable th3) {
                                    return;
                                }
                            }
                            return;
                        }
                        this.voiceTranscribing = false;
                        String strOptString = jSONObject == null ? "" : jSONObject.optString("error", "");
                        if (strOptString.length() == 0) {
                            strOptString = "离线语音识别失败（HTTP " + responseCode + "）";
                        }
                        evalVoiceResult("error", "", strOptString);
                        if (httpURLConnection4 != null) {
                            httpURLConnection4.disconnect();
                        }
                    } catch (ConnectException e) {
                        httpURLConnection2 = httpURLConnection4;
                        this.voiceTranscribing = false;
                        evalVoiceResult("unavailable", "", "本机离线语音服务未启动（需要 DSH 本机引擎在运行）");
                        if (httpURLConnection2 == null) {
                        } else {
                            httpURLConnection2.disconnect();
                        }
                    } catch (SocketTimeoutException e2) {
                        httpURLConnection3 = httpURLConnection4;
                        this.voiceTranscribing = false;
                        evalVoiceResult("error", "", "离线语音识别超时，再试一次");
                        if (httpURLConnection3 == null) {
                        } else {
                            httpURLConnection3.disconnect();
                        }
                    } catch (Throwable th4) {
                        th = th4;
                        httpURLConnection = httpURLConnection4;
                        this.voiceTranscribing = false;
                        evalVoiceResult("error", "", "离线语音识别失败：" + (th.getMessage() == null ? "网络异常" : th.getMessage()));
                        if (httpURLConnection == null) {
                        } else {
                            httpURLConnection.disconnect();
                        }
                    }
                } catch (Throwable th5) {
                    if (0 != 0) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th6) {
                        }
                    }
                    throw th5;
                }
            } catch (ConnectException e3) {
            } catch (SocketTimeoutException e4) {
            } catch (Throwable th7) {
                th = th7;
            }
        } catch (Throwable th8) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void evalVoiceResult(String str, String str2, String str3) {
        WebView webView = this.web;
        if (webView == null) {
            return;
        }
        try {
            JSONObject jSONObject = new JSONObject();
            if (str == null) {
                str = "error";
            }
            jSONObject.put("status", str);
            if (str2 == null) {
                str2 = "";
            }
            jSONObject.put("text", str2);
            if (str3 == null) {
                str3 = "";
            }
            jSONObject.put("message", str3);
            final String str4 = "window.WBVoiceResult && window.WBVoiceResult(" + jSONObject.toString() + ")";
            webView.post(new Runnable() { // from class: com.local.workbench.MainActivity.5
                @Override // java.lang.Runnable
                public void run() {
                    if (MainActivity.this.web == null) {
                        return;
                    }
                    try {
                        MainActivity.this.web.evaluateJavascript(str4, null);
                    } catch (Throwable th) {
                    }
                }
            });
        } catch (Throwable th) {
        }
    }

    @Override // android.app.Activity
    public void onRequestPermissionsResult(int i, String[] strArr, int[] iArr) {
        if (i == REQ_VOICE_PERM) {
            boolean z = false;
            if (iArr != null && iArr.length > 0 && iArr[0] == 0) {
                z = true;
            }
            if (z) {
                startRecording();
                return;
            } else {
                evalVoiceResult("denied", "", "没有麦克风权限，无法使用语音输入");
                return;
            }
        }
        super.onRequestPermissionsResult(i, strArr, iArr);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static List<String> parseAcceptTypes(WebChromeClient.FileChooserParams fileChooserParams) {
        String[] acceptTypes;
        ArrayList arrayList = new ArrayList();
        if (fileChooserParams != null) {
            try {
                acceptTypes = fileChooserParams.getAcceptTypes();
            } catch (Throwable th) {
            }
        } else {
            acceptTypes = null;
        }
        if (acceptTypes == null) {
            return arrayList;
        }
        for (int i = 0; i < acceptTypes.length; i++) {
            if (acceptTypes[i] != null) {
                String[] strArrSplit = acceptTypes[i].split(",");
                for (int i2 = 0; i2 < strArrSplit.length; i2++) {
                    String lowerCase = strArrSplit[i2] == null ? "" : strArrSplit[i2].trim().toLowerCase(Locale.US);
                    if (lowerCase.length() > 0) {
                        arrayList.add(lowerCase);
                    }
                }
            }
        }
        return arrayList;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static boolean isImageAccept(String str) {
        if (str == null) {
            return false;
        }
        String lowerCase = str.trim().toLowerCase(Locale.US);
        if (lowerCase.startsWith("image/")) {
            return true;
        }
        if (lowerCase.startsWith(".")) {
            return ".jpg".equals(lowerCase) || ".jpeg".equals(lowerCase) || ".png".equals(lowerCase) || ".gif".equals(lowerCase) || ".webp".equals(lowerCase) || ".bmp".equals(lowerCase) || ".heic".equals(lowerCase) || ".heif".equals(lowerCase) || ".avif".equals(lowerCase);
        }
        return false;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String[] buildMimeTypes(List<String> list) {
        LinkedHashSet linkedHashSet = new LinkedHashSet();
        for (int i = 0; list != null && i < list.size(); i++) {
            String lowerCase = list.get(i) == null ? "" : list.get(i).trim().toLowerCase(Locale.US);
            if (lowerCase.length() != 0) {
                if (lowerCase.startsWith(".")) {
                    String strMimeOfExt = mimeOfExt(lowerCase);
                    if (strMimeOfExt.length() > 0) {
                        linkedHashSet.add(strMimeOfExt);
                    }
                } else if (lowerCase.indexOf(47) > 0) {
                    if ("image/*".equals(lowerCase)) {
                        linkedHashSet.add("image/*");
                        linkedHashSet.add("image/jpeg");
                        linkedHashSet.add("image/png");
                        linkedHashSet.add("image/gif");
                        linkedHashSet.add("image/webp");
                        linkedHashSet.add("image/bmp");
                        linkedHashSet.add("image/heic");
                        linkedHashSet.add("image/heif");
                    } else if ("text/*".equals(lowerCase)) {
                        linkedHashSet.add("text/*");
                        linkedHashSet.add("text/plain");
                        linkedHashSet.add("text/markdown");
                        linkedHashSet.add("text/x-markdown");
                        linkedHashSet.add("text/csv");
                        linkedHashSet.add("text/yaml");
                        linkedHashSet.add("application/json");
                        linkedHashSet.add("application/x-yaml");
                    } else {
                        linkedHashSet.add(lowerCase);
                    }
                }
            }
        }
        return (String[]) linkedHashSet.toArray(new String[0]);
    }

    private static String mimeOfExt(String str) {
        if (".txt".equals(str) || ".log".equals(str)) {
            return "text/plain";
        }
        if (".md".equals(str) || ".markdown".equals(str)) {
            return "text/markdown";
        }
        if (".json".equals(str)) {
            return "application/json";
        }
        if (".csv".equals(str)) {
            return "text/csv";
        }
        if (".yaml".equals(str) || ".yml".equals(str)) {
            return "application/x-yaml";
        }
        if (".jpg".equals(str) || ".jpeg".equals(str)) {
            return "image/jpeg";
        }
        if (".png".equals(str)) {
            return "image/png";
        }
        if (".gif".equals(str)) {
            return "image/gif";
        }
        if (".webp".equals(str)) {
            return "image/webp";
        }
        if (".bmp".equals(str)) {
            return "image/bmp";
        }
        if (".heic".equals(str)) {
            return "image/heic";
        }
        if (".heif".equals(str)) {
            return "image/heif";
        }
        return ".pdf".equals(str) ? "application/pdf" : "";
    }

    @Override // android.app.Activity
    protected void onDestroy() {
        try {
            this.voiceStop = true;
        } catch (Throwable th) {
        }
        try {
            AudioRecord audioRecord = this.voiceRecord;
            if (audioRecord != null) {
                try {
                    audioRecord.stop();
                } catch (Throwable th2) {
                }
                try {
                    audioRecord.release();
                } catch (Throwable th3) {
                }
            }
        } catch (Throwable th4) {
        }
        if (this.web != null) {
            this.web.destroy();
            this.web = null;
        }
        super.onDestroy();
    }
}
