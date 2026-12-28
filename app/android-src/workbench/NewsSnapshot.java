package com.local.workbench;

import android.content.Context;
import android.util.Log;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Date;
import java.util.HashSet;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import java.util.concurrent.ConcurrentHashMap;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class NewsSnapshot {
    private static final int BODY_MAX = 4000;
    private static final String CACHE_FILE = "news-snapshot-cache.json";
    private static final String CONFIG_FILE = "news-snapshot.json";
    private static final int DEFAULT_ITEMS = 100;
    private static final int MAX_BYTES = 2097152;
    private static final int MAX_ITEMS = 200;
    private static final int SOURCE_MAX = 80;
    private static final int SUMMARY_MAX = 500;
    private static final String TAG = "WB-NewsSnapshot";
    private static final int TIMEOUT_MS = 10000;
    private static final int TITLE_MAX = 200;
    private final Context appContext;
    private static final Map<String, String[]> ETAG_CACHE = new ConcurrentHashMap();
    private static final Map<String, String[]> ALIASES = new ConcurrentHashMap();
    private static final String[][] BUILTIN_ALIASES = {new String[]{"rsshub-zhihu", "http://127.0.0.1:1200/zhihu/daily"}, new String[]{"rsshub-weibo", "http://127.0.0.1:1200/weibo/search/hot"}, new String[]{"rsshub-36kr", "http://127.0.0.1:1200/36kr/newsflashes"}, new String[]{"rsshub-cls", "http://127.0.0.1:1200/cls/telegraph"}, new String[]{"rsshub-thepaper", "http://127.0.0.1:1200/thepaper/featured"}, new String[]{"rsshub-sspai", "http://127.0.0.1:1200/sspai/index"}, new String[]{"rsshub-ithome", "http://127.0.0.1:1200/ithome/it"}, new String[]{"rsshub-wscn", "http://127.0.0.1:1200/wallstreetcn/live/global"}, new String[]{"pc-rsshub-zhihu", "http://100.64.0.1:1200/zhihu/daily"}, new String[]{"pc-rsshub-weibo", "http://100.64.0.1:1200/weibo/search/hot"}, new String[]{"pc-rsshub-36kr", "http://100.64.0.1:1200/36kr/newsflashes"}, new String[]{"pc-rsshub-cls", "http://100.64.0.1:1200/cls/telegraph"}, new String[]{"pc-rsshub-thepaper", "http://100.64.0.1:1200/thepaper/featured"}, new String[]{"pc-rsshub-sspai", "http://100.64.0.1:1200/sspai/index"}, new String[]{"pc-rsshub-ithome", "http://100.64.0.1:1200/ithome/it"}, new String[]{"pc-rsshub-wscn", "http://100.64.0.1:1200/wallstreetcn/live/global"}};
    private static volatile boolean aliasesLoaded = false;

    public NewsSnapshot(Context context) {
        this.appContext = context;
    }

    public JSONObject fetch(String str, String str2, long j, int i) {
        String strTrim;
        int i2;
        NewsSnapshot newsSnapshot = this;
        if (str != null && str.indexOf(44) >= 0) {
            return newsSnapshot.fetchMulti(str, j, i);
        }
        String str3 = "";
        if (str2 == null) {
            strTrim = "";
        } else {
            try {
                strTrim = str2.trim();
            } catch (Throwable th) {
                Log.w(TAG, "快照拉取失败：" + th, null);
                return fail("E_SNAPSHOT_INTERNAL", "快照处理异常");
            }
        }
        int i3 = 0;
        if (str != null && !str.trim().isEmpty()) {
            String[] strArrResolveAlias = newsSnapshot.resolveAlias(str.trim());
            if (strArrResolveAlias == null) {
                return fail("E_SNAPSHOT_NO_ALIAS", "快照别名不存在：" + str + "（内置别名：" + builtinAliasNames() + "；或把配置写进应用私有目录的 " + CONFIG_FILE + "）");
            }
            String str4 = strArrResolveAlias[0];
            if (strArrResolveAlias[1] != null) {
                str3 = strArrResolveAlias[1];
            }
            strTrim = str4;
        }
        if (strTrim.isEmpty()) {
            return fail("E_SNAPSHOT_NO_URL", "既没有 alias 也没有 url");
        }
        if (!strTrim.startsWith("http://") && !strTrim.startsWith("https://")) {
            return fail("E_SNAPSHOT_BAD_URL", "只允许 http/https 快照地址");
        }
        int iMin = i <= 0 ? DEFAULT_ITEMS : Math.min(i, 200);
        JSONObject jSONObjectHttpGetJson = newsSnapshot.httpGetJson(strTrim, str3);
        if (jSONObjectHttpGetJson.optBoolean("notModified", false)) {
            JSONObject jSONObject = new JSONObject();
            safePut(jSONObject, "ok", true);
            safePut(jSONObject, "notModified", true);
            safePut(jSONObject, "count", 0);
            safePut(jSONObject, "items", new JSONArray());
            safePut(jSONObject, "fetchedAt", Long.valueOf(System.currentTimeMillis()));
            safePut(jSONObject, "source", "snapshot");
            return jSONObject;
        }
        if (!jSONObjectHttpGetJson.optBoolean("ok", false)) {
            return fail("E_SNAPSHOT_FETCH", jSONObjectHttpGetJson.optString("error", "拉取失败"));
        }
        JSONArray jSONArrayOptJSONArray = jSONObjectHttpGetJson.optJSONArray("items");
        if (jSONArrayOptJSONArray == null) {
            jSONArrayOptJSONArray = new JSONArray();
        }
        JSONArray jSONArray = new JSONArray();
        int i4 = 0;
        while (i3 < jSONArrayOptJSONArray.length() && i4 < iMin) {
            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i3);
            if (jSONObjectOptJSONObject == null) {
                i2 = iMin;
            } else {
                JSONObject jSONObjectNormalizeItem = newsSnapshot.normalizeItem(jSONObjectOptJSONObject);
                if (jSONObjectNormalizeItem == null) {
                    i2 = iMin;
                } else {
                    i2 = iMin;
                    long jOptLong = jSONObjectNormalizeItem.optLong("publishedAtMillis", 0L);
                    if (j <= 0 || jOptLong <= 0 || jOptLong > j) {
                        jSONArray.put(jSONObjectNormalizeItem);
                        i4++;
                    }
                }
            }
            i3++;
            newsSnapshot = this;
            iMin = i2;
        }
        JSONObject jSONObject2 = new JSONObject();
        safePut(jSONObject2, "ok", true);
        safePut(jSONObject2, "count", Integer.valueOf(i4));
        safePut(jSONObject2, "items", jSONArray);
        safePut(jSONObject2, "fetchedAt", Long.valueOf(System.currentTimeMillis()));
        safePut(jSONObject2, "source", "snapshot");
        return jSONObject2;
    }

    private static void safePut(JSONObject jSONObject, String str, Object obj) {
        try {
            jSONObject.put(str, obj);
        } catch (Throwable th) {
        }
    }

    private JSONObject fetchMulti(String str, long j, int i) {
        String[] strArr;
        JSONArray jSONArray = new JSONArray();
        JSONArray jSONArray2 = new JSONArray();
        HashSet hashSet = new HashSet();
        int iMin = i <= 0 ? DEFAULT_ITEMS : Math.min(i, 200);
        String[] strArrSplit = str.split(",");
        int i2 = 0;
        while (i2 < strArrSplit.length) {
            String strTrim = strArrSplit[i2].trim();
            if (strTrim.isEmpty()) {
                strArr = strArrSplit;
            } else {
                strArr = strArrSplit;
                JSONObject jSONObjectFetch = fetch(strTrim, null, j, iMin);
                if (!jSONObjectFetch.optBoolean("ok", false)) {
                    try {
                        jSONArray2.put(strTrim + ": " + jSONObjectFetch.optString("error", "未知错误"));
                    } catch (Throwable th) {
                    }
                } else {
                    JSONArray jSONArrayOptJSONArray = jSONObjectFetch.optJSONArray("items");
                    if (jSONArrayOptJSONArray != null) {
                        for (int i3 = 0; i3 < jSONArrayOptJSONArray.length() && jSONArray.length() < iMin; i3++) {
                            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i3);
                            if (jSONObjectOptJSONObject != null) {
                                String strOptString = jSONObjectOptJSONObject.optString("link", "");
                                if (strOptString.isEmpty()) {
                                    strOptString = jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_TITLE, "") + "|" + jSONObjectOptJSONObject.optString("publishedAt", "");
                                }
                                if (hashSet.add(strOptString)) {
                                    jSONArray.put(jSONObjectOptJSONObject);
                                }
                            }
                        }
                    }
                }
            }
            i2++;
            strArrSplit = strArr;
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ok", true);
            jSONObject.put("count", jSONArray.length());
            jSONObject.put("items", jSONArray);
            jSONObject.put("fetchedAt", System.currentTimeMillis());
            jSONObject.put("source", "snapshot");
            jSONObject.put("aliases", str);
            if (jSONArray2.length() > 0) {
                jSONObject.put("errors", jSONArray2);
            }
        } catch (Throwable th2) {
        }
        return jSONObject;
    }

    /* JADX WARN: Code duplicated, block: B:29:0x00a4  */
    private JSONObject normalizeItem(JSONObject jSONObject) {
        long millis;
        String strIsoUtc;
        String str = str(jSONObject, MagnetPlayerActivity.EXTRA_TITLE, "name", "headline");
        if (str.isEmpty()) {
            return null;
        }
        String str2 = str(jSONObject, "link", MagnetPlayerActivity.EXTRA_URL, "guid");
        if (str2.isEmpty()) {
            str2 = str(jSONObject, "id");
        }
        Object objOpt = jSONObject.opt("publishedAt");
        if (objOpt == null) {
            objOpt = jSONObject.opt("published_at");
        }
        if (objOpt == null) {
            objOpt = jSONObject.opt("time");
        }
        if (objOpt == null) {
            objOpt = jSONObject.opt("date");
        }
        if (objOpt == null) {
            objOpt = jSONObject.opt("date_published");
        }
        if (objOpt == null) {
            objOpt = jSONObject.opt("pubDate");
        }
        if (objOpt == null) {
            objOpt = jSONObject.opt("published");
        }
        String strTrim = "";
        if (objOpt instanceof Number) {
            millis = ((Number) objOpt).longValue();
        } else if (objOpt instanceof String) {
            String str3 = (String) objOpt;
            if (!str3.trim().isEmpty()) {
                strTrim = str3.trim();
                millis = parseMillis(strTrim);
            } else {
                millis = 0;
            }
        } else {
            millis = 0;
        }
        if (strTrim.isEmpty() && millis > 0) {
            strIsoUtc = isoUtc(millis);
        } else {
            strIsoUtc = strTrim;
        }
        JSONObject jSONObject2 = new JSONObject();
        try {
            jSONObject2.put(MagnetPlayerActivity.EXTRA_TITLE, clip(str, 200));
            jSONObject2.put("link", clip(str2, 500));
            jSONObject2.put("source", clip(str(jSONObject, "source", "site", "feedTitle"), 80));
            jSONObject2.put("publishedAt", strIsoUtc);
            jSONObject2.put("publishedAtMillis", millis);
            jSONObject2.put("summary", clip(stripHtml(str(jSONObject, "summary", "description", "excerpt")), 500));
            jSONObject2.put("body", clip(stripHtml(str(jSONObject, "body", "content_html", "content", "text", "description")), BODY_MAX));
            jSONObject2.put("domain", clip(str(jSONObject, "domain", "category"), 20));
            jSONObject2.put("domainName", clip(str(jSONObject, "domainName", "categoryName"), 40));
            jSONObject2.put("tier", jSONObject.optInt("tier", 3));
            return jSONObject2;
        } catch (Throwable th) {
            return null;
        }
    }

    private static String str(JSONObject jSONObject, String... strArr) {
        for (String str : strArr) {
            if (jSONObject != null) {
                Object objOpt = jSONObject.opt(str);
                if (objOpt != null) {
                    String strTrim = String.valueOf(objOpt).trim();
                    if (!strTrim.isEmpty()) {
                        return strTrim;
                    }
                }
            } else {
                return "";
            }
        }
        return "";
    }

    private static String clip(String str, int i) {
        if (str == null) {
            return "";
        }
        String strTrim = str.trim();
        return strTrim.length() <= i ? strTrim : strTrim.substring(0, i);
    }

    /* JADX WARN: Type inference failed for: r13v18, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v21, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v22, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v23, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v26, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v29, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v3, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v33, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r13v4, types: [java.lang.Throwable] */
    private JSONObject httpGetJson(String str, String str2) {
        JSONArray jSONArray;
        JSONObject jSONObject = new JSONObject();
        HttpURLConnection httpURLConnection = null;
        JSONArray feedText = null;
        try {
            URL url = new URL(str);
            if ((url.getHost() == null ? "" : url.getHost()).isEmpty()) {
                throw new IllegalArgumentException("url 无 host");
            }
            HttpURLConnection httpURLConnection2 = (HttpURLConnection) url.openConnection();
            try {
                httpURLConnection2.setConnectTimeout(TIMEOUT_MS);
                httpURLConnection2.setReadTimeout(TIMEOUT_MS);
                httpURLConnection2.setInstanceFollowRedirects(true);
                httpURLConnection2.setRequestMethod("GET");
                httpURLConnection2.setRequestProperty("Accept", "application/json, application/rss+xml, text/xml;q=0.9, */*;q=0.5");
                httpURLConnection2.setRequestProperty("User-Agent", "DSH-Workbench/0.12 (+local)");
                if (str2 != null && !str2.isEmpty()) {
                    if (!str2.startsWith("Bearer ")) {
                        str2 = "Bearer " + str2;
                    }
                    httpURLConnection2.setRequestProperty("Authorization", str2);
                }
                String[] strArr = ETAG_CACHE.get(str);
                if (strArr != null) {
                    if (strArr[0] != null && !strArr[0].isEmpty()) {
                        httpURLConnection2.setRequestProperty("If-None-Match", strArr[0]);
                    }
                    if (strArr[1] != null && !strArr[1].isEmpty()) {
                        httpURLConnection2.setRequestProperty("If-Modified-Since", strArr[1]);
                    }
                }
                int responseCode = httpURLConnection2.getResponseCode();
                if (responseCode == 304) {
                    safePut(jSONObject, "ok", true);
                    safePut(jSONObject, "notModified", true);
                    if (httpURLConnection2 != null) {
                        try {
                            httpURLConnection2.disconnect();
                        } catch (Throwable th) {
                        }
                    }
                    return jSONObject;
                }
                if (responseCode < 200 || responseCode >= 300) {
                    safePut(jSONObject, "ok", false);
                    safePut(jSONObject, "error", "HTTP " + responseCode);
                    if (httpURLConnection2 != null) {
                        try {
                            httpURLConnection2.disconnect();
                        } catch (Throwable th2) {
                        }
                    }
                    return jSONObject;
                }
                String headerField = httpURLConnection2.getHeaderField("ETag");
                String headerField2 = httpURLConnection2.getHeaderField("Last-Modified");
                if (headerField != null || headerField2 != null) {
                    Map<String, String[]> map = ETAG_CACHE;
                    if (headerField == null) {
                        headerField = "";
                    }
                    if (headerField2 == null) {
                        headerField2 = "";
                    }
                    map.put(str, new String[]{headerField, headerField2});
                    persistCache();
                }
                String str3 = new String(readLimited(httpURLConnection2.getInputStream(), MAX_BYTES), StandardCharsets.UTF_8);
                try {
                    JSONObject jSONObject2 = new JSONObject(str3);
                    jSONArray = jSONObject2.optJSONArray("items");
                    if (jSONArray == null) {
                        jSONArray = jSONObject2.optJSONArray("data");
                    }
                    if (jSONArray == null) {
                        jSONArray = jSONObject2.optJSONArray("articles");
                    }
                    if (jSONArray == null) {
                        jSONArray = jSONObject2.optJSONArray("entries");
                    }
                    if (jSONArray == null) {
                        jSONArray = null;
                    }
                } catch (Throwable th3) {
                    jSONArray = null;
                }
                if (jSONArray == null) {
                    try {
                        jSONArray = new JSONArray(str3);
                    } catch (Throwable th4) {
                        try {
                            feedText = NewsFetcher.parseFeedText(str3, "", 0);
                        } catch (Throwable th5) {
                        }
                        if (feedText == null || feedText.length() <= 0) {
                            safePut(jSONObject, "ok", false);
                            safePut(jSONObject, "error", "返回体既不是 JSON，也不是可解析的 RSS/Atom");
                            if (httpURLConnection2 != null) {
                                try {
                                    httpURLConnection2.disconnect();
                                } catch (Throwable th6) {
                                }
                            }
                            return jSONObject;
                        }
                        jSONArray = feedText;
                    }
                }
                safePut(jSONObject, "ok", true);
                safePut(jSONObject, "items", jSONArray);
                if (httpURLConnection2 != null) {
                    try {
                        httpURLConnection2.disconnect();
                    } catch (Throwable th7) {
                    }
                }
                return jSONObject;
            } catch (Throwable th8) {
                th = th8;
                httpURLConnection = httpURLConnection2;
                try {
                    safePut(jSONObject, "ok", false);
                    safePut(jSONObject, "error", "拉取异常：" + (th.getMessage() == null ? th.getClass().getSimpleName() : th.getMessage()));
                } catch (Throwable th9) {
                }
                if (httpURLConnection != null) {
                    try {
                        httpURLConnection.disconnect();
                    } catch (Throwable th10) {
                    }
                }
                return jSONObject;
            }
        } catch (Throwable th11) {
            th = th11;
        }
    }

    private static byte[] readLimited(InputStream inputStream, int i) throws Exception {
        if (inputStream == null) {
            return new byte[0];
        }
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
        int i2 = 0;
        while (true) {
            int i3 = inputStream.read(bArr);
            if (i3 > 0) {
                i2 += i3;
                if (i2 > i) {
                    throw new IllegalStateException("响应体超过上限");
                }
                byteArrayOutputStream.write(bArr, 0, i3);
            } else {
                return byteArrayOutputStream.toByteArray();
            }
        }
    }

    private String[] resolveAlias(String str) {
        loadAliases();
        String[] strArr = ALIASES.get(str);
        if (strArr != null) {
            return strArr;
        }
        for (String[] strArr2 : BUILTIN_ALIASES) {
            if (strArr2[0].equals(str)) {
                return new String[]{strArr2[1], ""};
            }
        }
        return null;
    }

    private static String builtinAliasNames() {
        StringBuilder sb = new StringBuilder();
        for (String[] strArr : BUILTIN_ALIASES) {
            if (sb.length() > 0) {
                sb.append(", ");
            }
            sb.append(strArr[0]);
        }
        return sb.toString();
    }

    public static JSONArray builtinAliases() {
        JSONArray jSONArray = new JSONArray();
        for (String[] strArr : BUILTIN_ALIASES) {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("alias", strArr[0]);
                jSONObject.put(MagnetPlayerActivity.EXTRA_URL, strArr[1]);
            } catch (Throwable th) {
            }
            jSONArray.put(jSONObject);
        }
        return jSONArray;
    }

    private void loadAliases() {
        if (aliasesLoaded) {
            return;
        }
        synchronized (NewsSnapshot.class) {
            if (aliasesLoaded) {
                return;
            }
            aliasesLoaded = true;
            try {
                File file = new File(this.appContext.getFilesDir(), CONFIG_FILE);
                if (!file.exists()) {
                    return;
                }
                JSONArray jSONArrayOptJSONArray = new JSONObject(new String(readAll(file, 262144), StandardCharsets.UTF_8)).optJSONArray("snapshots");
                if (jSONArrayOptJSONArray == null) {
                    return;
                }
                for (int i = 0; i < jSONArrayOptJSONArray.length(); i++) {
                    JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                    if (jSONObjectOptJSONObject != null) {
                        String strTrim = jSONObjectOptJSONObject.optString("alias", "").trim();
                        String strTrim2 = jSONObjectOptJSONObject.optString(MagnetPlayerActivity.EXTRA_URL, "").trim();
                        if (!strTrim.isEmpty() && !strTrim2.isEmpty()) {
                            ALIASES.put(strTrim, new String[]{strTrim2, jSONObjectOptJSONObject.optString("token", "").trim()});
                        }
                    }
                }
                Log.i(TAG, "已加载快照别名 " + ALIASES.size() + " 个");
            } catch (Throwable th) {
                Log.w(TAG, "读取快照配置失败：" + th, null);
            }
        }
    }

    private void persistCache() {
        try {
            JSONObject jSONObject = new JSONObject();
            for (Map.Entry<String, String[]> entry : ETAG_CACHE.entrySet()) {
                JSONObject jSONObject2 = new JSONObject();
                jSONObject2.put("etag", entry.getValue()[0]);
                jSONObject2.put("lastModified", entry.getValue()[1]);
                jSONObject.put(entry.getKey(), jSONObject2);
            }
            FileOutputStream fileOutputStream = new FileOutputStream(new File(this.appContext.getFilesDir(), CACHE_FILE));
            try {
                fileOutputStream.write(jSONObject.toString().getBytes(StandardCharsets.UTF_8));
            } finally {
                fileOutputStream.close();
            }
        } catch (Throwable th) {
        }
    }

    private static byte[] readAll(File file, int i) throws Exception {
        FileInputStream fileInputStream = new FileInputStream(file);
        try {
            ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
            byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
            int i2 = 0;
            while (true) {
                int i3 = fileInputStream.read(bArr);
                if (i3 <= 0 || (i2 = i2 + i3) > i) {
                    break;
                    break;
                }
                byteArrayOutputStream.write(bArr, 0, i3);
            }
            return byteArrayOutputStream.toByteArray();
        } finally {
            fileInputStream.close();
        }
    }

    private static JSONObject fail(String str, String str2) {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ok", false);
            jSONObject.put("code", str);
            jSONObject.put("error", str2);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    static String stripHtml(String str) {
        return str == null ? "" : str.replaceAll("(?is)<script.*?</script>", " ").replaceAll("(?is)<style.*?</style>", " ").replaceAll("(?is)<br\\s*/?>", "\n").replaceAll("(?is)</p>", "\n").replaceAll("(?s)<[^>]+>", " ").replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replaceAll("[ \\t\\x0B\\f\\r]+", " ").replaceAll("\\n{2,}", "\n").trim();
    }

    /* JADX WARN: Type inference failed for: r2v12, types: [java.time.ZonedDateTime] */
    static long parseMillis(String str) {
        long j = 0;
        if (str == null) {
            return 0L;
        }
        String strTrim = str.trim();
        if (strTrim.isEmpty()) {
            return 0L;
        }
        if (strTrim.matches("\\d{13}")) {
            try {
                return Long.parseLong(strTrim);
            } catch (Throwable th) {
                return 0L;
            }
        }
        if (strTrim.matches("\\d{10}")) {
            try {
                return Long.parseLong(strTrim) * 1000;
            } catch (Throwable th2) {
                return 0L;
            }
        }
        try {
            String strReplace = strTrim.replace(" ", "T");
            if (strReplace.endsWith("Z")) {
                return Instant.parse(strReplace).toEpochMilli();
            }
            return LocalDateTime.parse(strReplace).atZone((ZoneId) ZoneOffset.UTC).toInstant().toEpochMilli();
        } catch (Throwable th3) {
            String[] strArr = {"EEE, dd MMM yyyy HH:mm:ss zzz", "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd"};
            for (int i = 0; i < 3; i++) {
                try {
                    SimpleDateFormat simpleDateFormat = new SimpleDateFormat(strArr[i], Locale.US);
                    simpleDateFormat.setTimeZone(TimeZone.getTimeZone("UTC"));
                    return simpleDateFormat.parse(strTrim).getTime();
                } catch (Throwable th4) {
                }
            }
            return j;
        }
    }

    static String isoUtc(long j) {
        try {
            SimpleDateFormat simpleDateFormat = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
            simpleDateFormat.setTimeZone(TimeZone.getTimeZone("UTC"));
            return simpleDateFormat.format(new Date(j));
        } catch (Throwable th) {
            return "";
        }
    }
}
