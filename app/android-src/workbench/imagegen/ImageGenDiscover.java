package com.local.workbench.imagegen;

import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.core.VectorStore;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.Iterator;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ImageGenDiscover {
    public static final int[] DEFAULT_PORTS = {8000, 8188, 7860, 1234};

    private ImageGenDiscover() {
    }

    public static List<String> localPrivateIps() {
        ArrayList arrayList = new ArrayList();
        try {
            Enumeration<NetworkInterface> networkInterfaces = NetworkInterface.getNetworkInterfaces();
            while (networkInterfaces != null && networkInterfaces.hasMoreElements()) {
                NetworkInterface networkInterfaceNextElement = networkInterfaces.nextElement();
                if (networkInterfaceNextElement != null && networkInterfaceNextElement.isUp() && !networkInterfaceNextElement.isLoopback()) {
                    Enumeration<InetAddress> inetAddresses = networkInterfaceNextElement.getInetAddresses();
                    while (inetAddresses.hasMoreElements()) {
                        InetAddress inetAddressNextElement = inetAddresses.nextElement();
                        if (inetAddressNextElement instanceof Inet4Address) {
                            String hostAddress = inetAddressNextElement.getHostAddress();
                            if (isPrivate(hostAddress) && !arrayList.contains(hostAddress)) {
                                arrayList.add(hostAddress);
                            }
                        }
                    }
                }
            }
        } catch (Throwable th) {
        }
        return arrayList;
    }

    public static boolean isPrivate(String str) {
        if (str == null) {
            return false;
        }
        try {
            String[] strArrSplit = str.split("\\.");
            if (strArrSplit.length != 4) {
                return false;
            }
            int i = Integer.parseInt(strArrSplit[0]);
            int i2 = Integer.parseInt(strArrSplit[1]);
            if (i == 10) {
                return true;
            }
            if (i == 172 && i2 >= 16 && i2 <= 31) {
                return true;
            }
            if (i == 192 && i2 == 168) {
                return true;
            }
        } catch (Throwable th) {
        }
        return false;
    }

    public static JSONArray discover(int[] iArr, final int i) {
        JSONArray jSONArray = new JSONArray();
        if (iArr == null || iArr.length == 0) {
            iArr = DEFAULT_PORTS;
        }
        List<String> listLocalPrivateIps = localPrivateIps();
        if (listLocalPrivateIps.isEmpty()) {
            return jSONArray;
        }
        ArrayList<String> arrayList = new ArrayList();
        for (String str : listLocalPrivateIps) {
            String strSubstring = str.substring(0, str.lastIndexOf(46) + 1);
            for (int i2 = 1; i2 < 255; i2++) {
                arrayList.add(strSubstring + i2);
            }
        }
        ExecutorService executorServiceNewFixedThreadPool = Executors.newFixedThreadPool(48);
        ArrayList arrayList2 = new ArrayList();
        if (i <= 0) {
            i = VectorStore.CHUNK_TARGET;
        }
        try {
            for (final String str2 : arrayList) {
                for (final int i3 : iArr) {
                    arrayList2.add(executorServiceNewFixedThreadPool.submit(new Callable<JSONObject>() { // from class: com.local.workbench.imagegen.ImageGenDiscover.1
                        @Override // java.util.concurrent.Callable
                        public JSONObject call() {
                            if (ImageGenDiscover.tcpOpen(str2, i3, i)) {
                                return ImageGenDiscover.identify(str2, i3);
                            }
                            return null;
                        }
                    }));
                }
            }
            Iterator it = arrayList2.iterator();
            while (it.hasNext()) {
                try {
                    JSONObject jSONObject = (JSONObject) ((Future) it.next()).get(3L, TimeUnit.SECONDS);
                    if (jSONObject != null) {
                        jSONArray.put(jSONObject);
                    }
                } catch (Throwable th) {
                }
            }
            return jSONArray;
        } finally {
            try {
                executorServiceNewFixedThreadPool.shutdownNow();
            } catch (Throwable th2) {
            }
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static boolean tcpOpen(String str, int i, int i2) {
        Socket socket = null;
        try {
            Socket socket2 = new Socket();
            try {
                socket2.connect(new InetSocketAddress(str, i), i2);
                try {
                    socket2.close();
                    return true;
                } catch (Throwable th) {
                    return true;
                }
            } catch (Throwable th2) {
                socket = socket2;
                if (socket != null) {
                    try {
                        socket.close();
                        return false;
                    } catch (Throwable th3) {
                        return false;
                    }
                }
                return false;
            }
        } catch (Throwable th4) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static JSONObject identify(String str, int i) {
        String strProbe;
        String str2;
        String str3 = "http://" + str + ":" + i;
        if (probe(str3 + "/health") != null) {
            strProbe = probe(str3 + "/health");
            str2 = "image-gen";
        } else if (probe(str3 + "/v1/models") != null) {
            strProbe = probe(str3 + "/v1/models");
            str2 = "openai";
        } else {
            return null;
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("host", str);
            jSONObject.put("port", i);
            jSONObject.put(MagnetPlayerActivity.EXTRA_URL, str3);
            jSONObject.put("kind", str2);
            if (strProbe == null) {
                strProbe = "";
            }
            jSONObject.put("detail", strProbe);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    private static String probe(String str) {
        HttpURLConnection httpURLConnection;
        try {
            httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection.setConnectTimeout(1200);
                httpURLConnection.setReadTimeout(1500);
                httpURLConnection.setRequestMethod("GET");
                int responseCode = httpURLConnection.getResponseCode();
                if (responseCode >= 200 && responseCode < 300) {
                    BufferedReader bufferedReader = new BufferedReader(new InputStreamReader(httpURLConnection.getInputStream(), "UTF-8"));
                    StringBuilder sb = new StringBuilder();
                    int length = 0;
                    while (true) {
                        String line = bufferedReader.readLine();
                        if (line == null || length >= 400) {
                            break;
                        }
                        sb.append(line);
                        length += line.length();
                    }
                    bufferedReader.close();
                    String strTrim = sb.toString().trim();
                    if (strTrim.length() > 200) {
                        strTrim = strTrim.substring(0, 200);
                    }
                    if (httpURLConnection != null) {
                        try {
                            httpURLConnection.disconnect();
                        } catch (Throwable th) {
                        }
                    }
                    return strTrim;
                }
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th2) {
                    }
                }
                return null;
            } catch (Throwable th3) {
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th4) {
                    }
                }
                return null;
            }
        } catch (Throwable th5) {
            httpURLConnection = null;
        }
    }

    public static JSONObject test(String str) {
        JSONObject jSONObject = new JSONObject();
        String strTrim = str == null ? "" : str.trim();
        if (strTrim.endsWith("/")) {
            strTrim = strTrim.substring(0, strTrim.length() - 1);
        }
        if (strTrim.endsWith("/v1/images/generations")) {
            strTrim = strTrim.substring(0, strTrim.length() - "/v1/images/generations".length());
        }
        try {
            if (strTrim.length() == 0) {
                jSONObject.put("ok", false);
                jSONObject.put("message", "地址为空");
                return jSONObject;
            }
            String strProbe = probe(strTrim + "/health");
            if (strProbe != null) {
                jSONObject.put("ok", true);
                jSONObject.put("message", "服务可达 /health：" + strProbe);
                jSONObject.put("kind", "image-gen");
                return jSONObject;
            }
            String strProbe2 = probe(strTrim + "/v1/models");
            if (strProbe2 != null) {
                jSONObject.put("ok", true);
                jSONObject.put("message", "服务可达 /v1/models：" + strProbe2);
                jSONObject.put("kind", "openai");
                return jSONObject;
            }
            jSONObject.put("ok", false);
            jSONObject.put("message", "连不上：" + strTrim + "（端口没开 / 不在同一网段 / 防火墙拦了）");
            return jSONObject;
        } catch (Throwable th) {
            try {
                jSONObject.put("ok", false);
                jSONObject.put("message", String.valueOf(th));
            } catch (Throwable th2) {
            }
            return jSONObject;
        }
    }
}
