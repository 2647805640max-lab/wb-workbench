package com.local.workbench;

import android.content.Context;
import android.util.Log;
import com.local.workbench.core.CoreApi;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.StringReader;
import java.net.URL;
import java.text.ParsePosition;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.net.ssl.HttpsURLConnection;
import javax.xml.parsers.DocumentBuilder;
import javax.xml.parsers.DocumentBuilderFactory;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.w3c.dom.Document;
import org.w3c.dom.Element;
import org.w3c.dom.Node;
import org.xml.sax.EntityResolver;
import org.xml.sax.ErrorHandler;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.SAXParseException;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class NewsFetcher {
    private static final long ALL_SOURCES_TIMEOUT_MS = 25000;
    private static final int BODY_MAX_CHARS = 4000;
    private static final long CACHE_TTL_MS = 300000;
    public static final int DEFAULT_LIMIT = 40;
    private static final int FETCH_THREADS = 8;
    private static final int MAX_CACHED_ITEMS = 120;
    private static final long MAX_ITEM_AGE_MS = 2592000000L;
    private static final int MAX_RESPONSE_BYTES = 2097152;
    private static final int RAW_DATE_MAX_CHARS = 64;
    private static final long SOURCE_COOLDOWN_MS = 600000;
    private static final int SUMMARY_MAX_CHARS = 120;
    private static final String TAG = "NewsFetcher";
    private static final long TIER5_BATCH_TIMEOUT_MS = 8000;
    private static final long TIER5_COOLDOWN_MS = 21600000;
    private static final boolean TIER5_ENABLED = true;
    private static final int TIER5_FAIL_THRESHOLD = 2;
    private static final int TIER5_TIMEOUT_MS = 4000;
    public static final int TIER_AUTHORITATIVE = 1;
    public static final int TIER_COMMUNITY = 4;
    public static final int TIER_DEFAULT = 3;
    public static final int TIER_FINANCIAL = 2;
    public static final int TIER_INTERNATIONAL = 5;
    public static final int TIER_VERTICAL = 3;
    private static final int TIMEOUT_MS = 6000;
    private static final String USER_AGENT = "Workbench/0.5";
    private static ExecutorService fetchPool = null;
    private static final String[][] DOMAINS = {new String[]{"tech", "科技"}, new String[]{"finance", "财经"}, new String[]{"world", "国际"}, new String[]{"sport", "体育"}, new String[]{"entertainment", "娱乐"}, new String[]{"life", "生活"}};
    private static final Source[] SOURCES = {new Source("新华社", "https://www.news.cn/politics/news_politics.xml", "world", 1), new Source("新华网要闻", "https://www.news.cn/fortune/news_fortune.xml", "world", 1), new Source("中新网要闻", "https://www.chinanews.com.cn/rss/importnews.xml", "world", 1), new Source("中新网国际", "https://www.chinanews.com.cn/rss/world.xml", "world", 1), new Source("中新网社会", "https://www.chinanews.com.cn/rss/society.xml", "world", 1), new Source("中新网财经", "https://www.chinanews.com.cn/rss/finance.xml", "finance", 1), new Source("中新网体育", "https://www.chinanews.com.cn/rss/sports.xml", "sport", 1), new Source("中新网文化", "https://www.chinanews.com.cn/rss/culture.xml", "entertainment", 1), new Source("中新网生活", "https://www.chinanews.com.cn/rss/life.xml", "life", 1), new Source("中新网健康", "https://www.chinanews.com.cn/rss/health.xml", "life", 1), new Source("联合国新闻", "https://news.un.org/feed/subscribe/zh/news/all/rss.xml", "world", 1), new Source("华尔街见闻", "https://dedicated.wallstreetcn.com/rss.xml", "finance", 2), new Source("界面新闻", "https://a.jiemian.com/index.php?m=article&a=rss", "finance", 2), new Source("财新", "https://www.caixin.com/rss/all.xml", "finance", 2), new Source("第一财经", "https://www.yicai.com/rss/news.xml", "finance", 2), new Source("钛媒体", "https://www.tmtpost.com/feed", "finance", 2), new Source("IT之家", "https://www.ithome.com/rss/", "tech", 3), new Source("少数派", "https://sspai.com/feed", "tech", 3), new Source("Solidot", "https://www.solidot.org/index.rss", "tech", 3), new Source("极客公园", "https://www.geekpark.net/rss", "tech", 3), new Source("量子位", "https://www.qbitai.com/feed", "tech", 3), new Source("爱范儿", "https://www.ifanr.com/feed", "tech", 3), new Source("阮一峰周刊", "https://www.ruanyifeng.com/blog/atom.xml", "tech", 3), new Source("36氪", "https://36kr.com/feed", "tech", 3), new Source("雷锋网", "https://www.leiphone.com/feed", "tech", 3), new Source("InfoQ中文", "https://www.infoq.cn/feed", "tech", 3), new Source("虎嗅", "https://www.huxiu.com/rss/0.xml", "finance", 3), new Source("Nature", "https://www.nature.com/nature.rss", "life", 3), new Source("ESPN", "https://www.espn.com/espn/rss/news", "sport", 3), new Source("Sky Sports", "https://feeds.skynews.com/feeds/rss/sports.xml", "sport", 3), new Source("Variety", "https://variety.com/feed/", "entertainment", 3), new Source("Hollywood Reporter", "https://www.hollywoodreporter.com/feed/", "entertainment", 3), new Source("雪球热帖", "https://xueqiu.com/hots/topic/rss", "finance", 4), new Source("什么值得买", "https://post.smzdm.com/feed", "life", 4), new Source("豆瓣一刻·影评", "https://www.douban.com/feed/review/movie", "entertainment", 4), new Source("开源中国", "https://www.oschina.net/news/rss", "tech", 4), new Source("联合早报中文（转发）", "https://plink.anyfeeder.com/zaobao/realtime/china", "world", 4)};
    private static final Source[] TIER5_SOURCES = {new Source("彭博中文", "https://feeds.bloomberg.com/politics/news.rss", "world", 5), new Source("路透中文", "https://cn.reuters.com/rssFeed/CNTopGenNews", "world", 5), new Source("纽约时报中文", "https://cn.nytimes.com/rss/", "world", 5), new Source("华尔街日报中文", "https://cn.wsj.com/zh-hans/rss", "world", 5), new Source("泰晤士报", "https://www.thetimes.co.uk/rss", "world", 5), new Source("经济学人", "https://www.economist.com/latest/rss.xml", "world", 5), new Source("BBC中文", "https://feeds.bbci.co.uk/zhongwen/simp/rss.xml", "world", 5), new Source("德国之声中文", "https://rss.dw.com/rdf/rss-chi-all", "world", 5), new Source("法国国际广播中文", "https://www.rfi.fr/cn/rss", "world", 5)};
    private static final Object LOCK = new Object();
    private static List<Item> cache = null;
    private static long cacheAt = 0;
    private static String lastStatus = "0 sources, 0 items";
    private static final Map<String, Long> sourceCooldown = new HashMap();
    private static final Map<String, Long> tier5Cooldown = new HashMap();
    private static final Map<String, Integer> tier5FailStreak = new HashMap();
    private static Context appContext = null;
    private static final Pattern SCRIPT_PATTERN = Pattern.compile("(?is)<script[^>]*>.*?</script>");
    private static final Pattern STYLE_PATTERN = Pattern.compile("(?is)<style[^>]*>.*?</style>");
    private static final Pattern TAG_PATTERN = Pattern.compile("(?s)<[^>]+>");
    private static final Pattern WHITESPACE_PATTERN = Pattern.compile("\\s+");
    private static final Pattern ENTITY_PATTERN = Pattern.compile("&(#[xX]?[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);");
    private static final String[] DATE_PATTERNS = {"EEE, dd MMM yyyy HH:mm:ss Z", "EEE, dd MMM yyyy HH:mm:ss z", "EEE, d MMM yyyy HH:mm:ss Z", "EEE, d MMM yyyy HH:mm:ss z", "EEE, dd MMM yyyy HH:mm Z", "dd MMM yyyy HH:mm:ss Z", "EEE, dd MMM yy HH:mm:ss Z", "yyyy-MM-dd'T'HH:mm:ss.SSSZ", "yyyy-MM-dd'T'HH:mm:ssZ", "yyyy-MM-dd'T'HH:mmZ", "yyyy-MM-dd'T'HH:mm:ss.SSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy/MM/dd HH:mm:ss", "yyyy-MM-dd"};
    private static final Comparator<Item> DOMAIN_TIER_NEWEST = new Comparator<Item>() { // from class: com.local.workbench.NewsFetcher.6
        @Override // java.util.Comparator
        public int compare(Item item, Item item2) {
            int iDomainOrder = NewsFetcher.domainOrder(item.domain);
            int iDomainOrder2 = NewsFetcher.domainOrder(item2.domain);
            if (iDomainOrder != iDomainOrder2) {
                return iDomainOrder < iDomainOrder2 ? -1 : 1;
            }
            if (item.tier != item2.tier) {
                return item.tier < item2.tier ? -1 : 1;
            }
            long j = item.publishedAtMillis > 0 ? item.publishedAtMillis : 0L;
            long j2 = item2.publishedAtMillis > 0 ? item2.publishedAtMillis : 0L;
            if (j == j2) {
                return 0;
            }
            return j < j2 ? 1 : -1;
        }
    };

    private static synchronized ExecutorService pool() {
        if (fetchPool == null) {
            fetchPool = Executors.newFixedThreadPool(8, new ThreadFactory() { // from class: com.local.workbench.NewsFetcher.1
                @Override // java.util.concurrent.ThreadFactory
                public Thread newThread(Runnable runnable) {
                    Thread thread = new Thread(runnable, "news-fetch");
                    thread.setDaemon(true);
                    return thread;
                }
            });
        }
        return fetchPool;
    }

    public static String domainName(String str) {
        if (str == null || str.isEmpty()) {
            return "";
        }
        for (int i = 0; i < DOMAINS.length; i++) {
            if (DOMAINS[i][0].equals(str)) {
                return DOMAINS[i][1];
            }
        }
        return str;
    }

    public static String[] domainIds() {
        String[] strArr = new String[DOMAINS.length];
        for (int i = 0; i < DOMAINS.length; i++) {
            strArr[i] = DOMAINS[i][0];
        }
        return strArr;
    }

    private NewsFetcher() {
    }

    public static void init(Context context) {
        appContext = context == null ? null : context.getApplicationContext();
        Log.i(TAG, "init: " + SOURCES.length + " 主源(tier1-4) + " + TIER5_SOURCES.length + " 可选源(tier5), cache TTL 300s");
    }

    public static JSONArray fetch(int i) {
        try {
            return fetchInternal(i);
        } catch (Throwable th) {
            Log.e(TAG, "fetch 未预期异常，返回空数组", th);
            return new JSONArray();
        }
    }

    private static JSONArray fetchInternal(int i) {
        List<Item> listLoadItems = loadItems();
        if (i <= 0) {
            i = 40;
        }
        return toJson(listLoadItems, i);
    }

    private static List<Item> loadItems() {
        int i;
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (appContext == null) {
            Log.w(TAG, "init() 尚未调用，按纯网络模式抓取（不影响功能）");
        }
        synchronized (LOCK) {
            if (cache != null && jCurrentTimeMillis - cacheAt < CACHE_TTL_MS) {
                Log.i(TAG, "loadItems: 命中缓存 " + cache.size() + " items, age=" + (jCurrentTimeMillis - cacheAt) + "ms");
                return cache;
            }
            ArrayList arrayList = new ArrayList();
            ArrayList<Source> arrayList2 = new ArrayList();
            long jCurrentTimeMillis2 = System.currentTimeMillis();
            synchronized (LOCK) {
                i = 0;
                for (int i2 = 0; i2 < SOURCES.length; i2++) {
                    Source source = SOURCES[i2];
                    Long l = sourceCooldown.get(source.url);
                    if (l != null && jCurrentTimeMillis2 - l.longValue() < SOURCE_COOLDOWN_MS) {
                        i++;
                    } else {
                        arrayList2.add(source);
                    }
                }
                if (arrayList2.isEmpty()) {
                    arrayList2 = new ArrayList(Arrays.asList(SOURCES));
                    i = 0;
                }
            }
            ArrayList arrayList3 = new ArrayList();
            for (final Source source2 : arrayList2) {
                arrayList3.add(pool().submit(new Callable<List<Item>>() { // from class: com.local.workbench.NewsFetcher.2
                    @Override // java.util.concurrent.Callable
                    public List<Item> call() throws Exception {
                        return NewsFetcher.fetchSource(source2);
                    }
                }));
            }
            int i3 = 0;
            int i4 = 0;
            for (int i5 = 0; i5 < arrayList3.size(); i5++) {
                Source source3 = (Source) arrayList2.get(i5);
                try {
                    List list = (List) ((Future) arrayList3.get(i5)).get(25000L, TimeUnit.MILLISECONDS);
                    arrayList.addAll(list);
                    i3++;
                    synchronized (LOCK) {
                        try {
                            sourceCooldown.remove(source3.url);
                        } catch (Throwable th) {
                            throw th;
                        }
                    }
                    Log.i(TAG, "源成功: " + source3.name + " [" + source3.domain + "] -> " + list.size() + " items");
                } catch (Throwable th2) {
                    i4++;
                    Log.w(TAG, "源失败，已跳过: " + source3.name + " (" + source3.url + "): " + th2);
                    synchronized (LOCK) {
                        sourceCooldown.put(source3.url, Long.valueOf(System.currentTimeMillis()));
                        try {
                            ((Future) arrayList3.get(i5)).cancel(true);
                        } catch (Throwable th3) {
                        }
                    }
                }
            }
            if (!arrayList.isEmpty()) {
                List<Item> listFetchTier5Batch = fetchTier5Batch();
                if (!listFetchTier5Batch.isEmpty()) {
                    arrayList.addAll(listFetchTier5Batch);
                }
            }
            List<Item> listDedupeByLink = dedupeByLink(arrayList);
            Collections.sort(listDedupeByLink, DOMAIN_TIER_NEWEST);
            if (listDedupeByLink.size() > 120) {
                listDedupeByLink = new ArrayList(listDedupeByLink.subList(0, 120));
            }
            String str = i3 + " sources, " + listDedupeByLink.size() + " items" + (i4 > 0 ? ", " + i4 + " failed" : "") + (i > 0 ? ", " + i + " skipped" : "");
            long jCurrentTimeMillis3 = System.currentTimeMillis() - jCurrentTimeMillis;
            synchronized (LOCK) {
                cache = listDedupeByLink;
                cacheAt = System.currentTimeMillis();
                lastStatus = str;
            }
            Log.i(TAG, "fetch 完成: " + str + ", cost=" + jCurrentTimeMillis3 + "ms" + (i4 > 0 ? ", 失败源=" + i4 : ""));
            return listDedupeByLink;
        }
    }

    private static List<Item> fetchTier5Batch() {
        int i;
        ArrayList arrayList = new ArrayList();
        long jCurrentTimeMillis = System.currentTimeMillis();
        long j = TIER5_BATCH_TIMEOUT_MS + jCurrentTimeMillis;
        ArrayList<Source> arrayList2 = new ArrayList();
        long jCurrentTimeMillis2 = System.currentTimeMillis();
        synchronized (LOCK) {
            for (int i2 = 0; i2 < TIER5_SOURCES.length; i2++) {
                Source source = TIER5_SOURCES[i2];
                Long l = tier5Cooldown.get(source.url);
                if (l == null || jCurrentTimeMillis2 - l.longValue() >= TIER5_COOLDOWN_MS) {
                    arrayList2.add(source);
                }
            }
        }
        if (arrayList2.isEmpty()) {
            Log.i(TAG, "tier5 可选批次: 全部处于冷却中，本轮跳过");
            return arrayList;
        }
        ArrayList arrayList3 = new ArrayList();
        for (final Source source2 : arrayList2) {
            arrayList3.add(pool().submit(new Callable<List<Item>>() { // from class: com.local.workbench.NewsFetcher.3
                @Override // java.util.concurrent.Callable
                public List<Item> call() throws Exception {
                    return NewsFetcher.fetchSource(source2, 4000);
                }
            }));
        }
        int i3 = 0;
        int i4 = 0;
        for (i = 0; i < arrayList3.size(); i++) {
            Source source3 = (Source) arrayList2.get(i);
            long jCurrentTimeMillis3 = j - System.currentTimeMillis();
            if (jCurrentTimeMillis3 <= 0) {
                i4++;
                markTier5Failed(source3);
                try {
                    ((Future) arrayList3.get(i)).cancel(true);
                } catch (Throwable th) {
                }
            } else {
                try {
                    List list = (List) ((Future) arrayList3.get(i)).get(jCurrentTimeMillis3, TimeUnit.MILLISECONDS);
                    arrayList.addAll(list);
                    i3++;
                    markTier5Succeeded(source3);
                    Log.i(TAG, "tier5 源成功: " + source3.name + " -> " + list.size() + " items");
                } catch (Throwable th2) {
                    i4++;
                    markTier5Failed(source3);
                    Log.w(TAG, "tier5 源失败，已跳过: " + source3.name + " (" + source3.url + "): " + th2);
                    try {
                        ((Future) arrayList3.get(i)).cancel(true);
                    } catch (Throwable th3) {
                    }
                }
            }
        }
        Log.i(TAG, "tier5 可选批次完成: ok=" + i3 + ", failed=" + i4 + ", items=" + arrayList.size() + ", cost=" + (System.currentTimeMillis() - jCurrentTimeMillis) + "ms");
        return arrayList;
    }

    private static int tier5FailStreak(String str) {
        int iIntValue;
        synchronized (LOCK) {
            Integer num = tier5FailStreak.get(str);
            iIntValue = num == null ? 0 : num.intValue();
        }
        return iIntValue;
    }

    private static void markTier5Succeeded(Source source) {
        synchronized (LOCK) {
            tier5Cooldown.remove(source.url);
            tier5FailStreak.remove(source.url);
        }
    }

    private static void markTier5Failed(Source source) {
        synchronized (LOCK) {
            Integer num = tier5FailStreak.get(source.url);
            int iIntValue = (num == null ? 0 : num.intValue()) + 1;
            tier5FailStreak.put(source.url, Integer.valueOf(iIntValue));
            if (iIntValue >= 2) {
                tier5Cooldown.put(source.url, Long.valueOf(System.currentTimeMillis()));
                Log.i(TAG, "tier5 源 " + source.name + " 连续失败 " + iIntValue + " 次，进入 6 小时长冷却");
            } else {
                tier5Cooldown.remove(source.url);
                Log.i(TAG, "tier5 源 " + source.name + " 第 " + iIntValue + " 次失败，未达冷却门槛，下轮再试");
            }
        }
    }

    public static JSONArray fetchByDomain(String str, int i) {
        if (str == null || str.isEmpty()) {
            return new JSONArray();
        }
        try {
            List<Item> listLoadItems = loadItems();
            ArrayList arrayList = new ArrayList();
            for (int i2 = 0; i2 < listLoadItems.size(); i2++) {
                if (str.equals(listLoadItems.get(i2).domain)) {
                    arrayList.add(listLoadItems.get(i2));
                }
            }
            if (i <= 0) {
                i = 40;
            }
            return toJson(arrayList, i);
        } catch (Throwable th) {
            Log.e(TAG, "fetchByDomain 未预期异常，返回空数组", th);
            return new JSONArray();
        }
    }

    public static JSONArray domainCounts() {
        JSONArray jSONArray = new JSONArray();
        try {
            List<Item> listLoadItems = loadItems();
            for (int i = 0; i < DOMAINS.length; i++) {
                String str = DOMAINS[i][0];
                int i2 = 0;
                for (int i3 = 0; i3 < listLoadItems.size(); i3++) {
                    if (str.equals(listLoadItems.get(i3).domain)) {
                        i2++;
                    }
                }
                JSONObject jSONObject = new JSONObject();
                jSONObject.put("id", str);
                jSONObject.put("name", DOMAINS[i][1]);
                jSONObject.put("count", i2);
                jSONArray.put(jSONObject);
            }
        } catch (Throwable th) {
            Log.e(TAG, "domainCounts 未预期异常", th);
        }
        return jSONArray;
    }

    public static String status() {
        String str;
        synchronized (LOCK) {
            str = lastStatus;
        }
        return str;
    }

    public static void clearCache() {
        synchronized (LOCK) {
            cache = null;
            cacheAt = 0L;
            lastStatus = "0 sources, 0 items";
            sourceCooldown.clear();
            tier5Cooldown.clear();
            tier5FailStreak.clear();
        }
        Log.i(TAG, "clearCache: 内存缓存已清空");
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static List<Item> fetchSource(Source source) throws Exception {
        return fetchSource(source, TIMEOUT_MS);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static List<Item> fetchSource(Source source, int i) throws Exception {
        HttpsURLConnection httpsURLConnection;
        URL url = new URL(source.url);
        if (!"https".equalsIgnoreCase(url.getProtocol())) {
            throw new IOException("非 HTTPS 数据源已拒绝: " + source.url);
        }
        long jCurrentTimeMillis = System.currentTimeMillis() + ((long) i);
        InputStream inputStream = null;
        try {
            httpsURLConnection = (HttpsURLConnection) url.openConnection();
            try {
                httpsURLConnection.setConnectTimeout(i);
                httpsURLConnection.setReadTimeout(i);
                httpsURLConnection.setInstanceFollowRedirects(true);
                httpsURLConnection.setUseCaches(false);
                httpsURLConnection.setRequestProperty("User-Agent", USER_AGENT);
                httpsURLConnection.setRequestProperty("Accept", "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8");
                httpsURLConnection.setRequestProperty("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8");
                int responseCode = httpsURLConnection.getResponseCode();
                if (responseCode < 200 || responseCode >= 300) {
                    throw new IOException("HTTP " + responseCode);
                }
                if (System.currentTimeMillis() > jCurrentTimeMillis) {
                    throw new IOException("超时(>" + i + "ms)，已放弃该源");
                }
                InputStream inputStream2 = httpsURLConnection.getInputStream();
                Document xml = parseXml(readBody(inputStream2, jCurrentTimeMillis, i));
                ArrayList arrayList = new ArrayList();
                collectElements(xml.getDocumentElement(), "item", arrayList);
                collectElements(xml.getDocumentElement(), "entry", arrayList);
                ArrayList arrayList2 = new ArrayList(arrayList.size());
                Iterator it = arrayList.iterator();
                while (it.hasNext()) {
                    Item item = parseItem((Element) it.next(), source);
                    if (item != null) {
                        arrayList2.add(item);
                    }
                }
                if (inputStream2 != null) {
                    try {
                        inputStream2.close();
                    } catch (Throwable th) {
                    }
                }
                if (httpsURLConnection != null) {
                    try {
                        httpsURLConnection.disconnect();
                    } catch (Throwable th2) {
                    }
                }
                return arrayList2;
            } catch (Throwable th3) {
                th = th3;
                if (0 != 0) {
                    try {
                        inputStream.close();
                    } catch (Throwable th4) {
                    }
                }
                if (httpsURLConnection != null) {
                    try {
                        httpsURLConnection.disconnect();
                        throw th;
                    } catch (Throwable th5) {
                        throw th;
                    }
                }
                throw th;
            }
        } catch (Throwable th6) {
            th = th6;
            httpsURLConnection = null;
        }
    }

    private static byte[] readBody(InputStream inputStream, long j, int i) throws IOException {
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream(CoreApi.MAX_META_BYTES);
        byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
        int i2 = 0;
        while (System.currentTimeMillis() <= j) {
            int i3 = inputStream.read(bArr);
            if (i3 >= 0) {
                i2 += i3;
                if (i2 > MAX_RESPONSE_BYTES) {
                    throw new IOException("响应体超过 2MB，已放弃该源");
                }
                byteArrayOutputStream.write(bArr, 0, i3);
            } else {
                return byteArrayOutputStream.toByteArray();
            }
        }
        throw new IOException("读取超时(>" + i + "ms)，已放弃该源");
    }

    private static Document parseXml(byte[] bArr) throws Exception {
        try {
            return parseXml(bArr, true);
        } catch (Exception e) {
            try {
                Document xml = parseXml(bArr, false);
                Log.w(TAG, "命名空间解析失败，已用非命名空间模式重试: " + e);
                return xml;
            } catch (Exception e2) {
                throw new IOException("XML 解析失败: " + e2.getMessage(), e2);
            }
        }
    }

    private static Document parseXml(byte[] bArr, boolean z) throws Exception {
        DocumentBuilderFactory documentBuilderFactoryNewInstance = DocumentBuilderFactory.newInstance();
        documentBuilderFactoryNewInstance.setNamespaceAware(z);
        documentBuilderFactoryNewInstance.setExpandEntityReferences(false);
        try {
            documentBuilderFactoryNewInstance.setCoalescing(true);
        } catch (Throwable th) {
        }
        try {
            documentBuilderFactoryNewInstance.setIgnoringComments(true);
        } catch (Throwable th2) {
        }
        try {
            documentBuilderFactoryNewInstance.setXIncludeAware(false);
        } catch (Throwable th3) {
        }
        try {
            documentBuilderFactoryNewInstance.setFeature("http://xml.org/sax/features/external-general-entities", false);
        } catch (Throwable th4) {
        }
        try {
            documentBuilderFactoryNewInstance.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
        } catch (Throwable th5) {
        }
        try {
            documentBuilderFactoryNewInstance.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
        } catch (Throwable th6) {
        }
        DocumentBuilder documentBuilderNewDocumentBuilder = documentBuilderFactoryNewInstance.newDocumentBuilder();
        documentBuilderNewDocumentBuilder.setEntityResolver(new EntityResolver() { // from class: com.local.workbench.NewsFetcher.4
            @Override // org.xml.sax.EntityResolver
            public InputSource resolveEntity(String str, String str2) {
                return new InputSource(new StringReader(""));
            }
        });
        documentBuilderNewDocumentBuilder.setErrorHandler(new ErrorHandler() { // from class: com.local.workbench.NewsFetcher.5
            @Override // org.xml.sax.ErrorHandler
            public void warning(SAXParseException sAXParseException) {
            }

            @Override // org.xml.sax.ErrorHandler
            public void error(SAXParseException sAXParseException) throws SAXException {
                throw sAXParseException;
            }

            @Override // org.xml.sax.ErrorHandler
            public void fatalError(SAXParseException sAXParseException) throws SAXException {
                throw sAXParseException;
            }
        });
        return documentBuilderNewDocumentBuilder.parse(new ByteArrayInputStream(bArr));
    }

    private static void collectElements(Node node, String str, List<Element> list) {
        for (Node firstChild = node.getFirstChild(); firstChild != null; firstChild = firstChild.getNextSibling()) {
            if (firstChild.getNodeType() == 1) {
                String strLocalName = localName(firstChild);
                if (str.equals(strLocalName)) {
                    list.add((Element) firstChild);
                } else if (!"item".equals(strLocalName) && !"entry".equals(strLocalName)) {
                    collectElements(firstChild, str, list);
                }
            }
        }
    }

    private static Item parseItem(Element element, Source source) {
        String strCleanHtml;
        String strTruncate;
        String strCleanHtml2 = cleanHtml(firstChildText(element, MagnetPlayerActivity.EXTRA_TITLE, "headline"));
        if (strCleanHtml2.isEmpty()) {
            strCleanHtml = cleanHtml(firstDescendantText(element, MagnetPlayerActivity.EXTRA_TITLE, "headline"));
        } else {
            strCleanHtml = strCleanHtml2;
        }
        String strExtractLink = extractLink(element, source);
        if (strCleanHtml.isEmpty() || strExtractLink.isEmpty()) {
            return null;
        }
        String strFirstChildText = firstChildText(element, "description", "summary", "content", "encoded", "fullitem");
        if (strFirstChildText.isEmpty()) {
            strFirstChildText = firstDescendantText(element, "description", "summary", "content", "encoded");
        }
        String strTruncate2 = truncate(cleanHtml(strFirstChildText), 120);
        String strTruncate3 = strFirstChildText.isEmpty() ? "" : truncate(cleanHtml(strFirstChildText), 4000);
        String strFirstChildText2 = firstChildText(element, "pubDate", "published", "updated", "date", "created", "issued", "modified");
        if (strFirstChildText2.isEmpty()) {
            strFirstChildText2 = firstDescendantText(element, "pubDate", "published", "updated", "date", "created", "issued", "modified");
        }
        long dateToMillis = parseDateToMillis(strFirstChildText2);
        if (dateToMillis > 0 && System.currentTimeMillis() - dateToMillis > MAX_ITEM_AGE_MS) {
            return null;
        }
        if (dateToMillis > 0) {
            strTruncate = formatIsoUtc(dateToMillis);
        } else {
            strTruncate = truncate(strFirstChildText2.trim(), 64);
        }
        return new Item(strCleanHtml, strExtractLink, source.name, strTruncate2, strTruncate3, strTruncate, dateToMillis, source.domain, source.tier);
    }

    private static String extractLink(Element element, Source source) {
        ArrayList<Element> arrayList = new ArrayList();
        collectElements(element, "link", arrayList);
        String strAbsolutize = "";
        for (Element element2 : arrayList) {
            String strAttr = attr(element2, "href");
            String strLower = lower(attr(element2, "rel"));
            String strTrim = trim(element2.getTextContent());
            if (strAttr.isEmpty()) {
                strAttr = strTrim;
            }
            if (!strAttr.isEmpty()) {
                if (strLower.isEmpty() || "alternate".equals(strLower)) {
                    return absolutize(strAttr, source.url);
                }
                if (strAbsolutize.isEmpty()) {
                    strAbsolutize = absolutize(strAttr, source.url);
                }
            }
        }
        if (!strAbsolutize.isEmpty()) {
            return strAbsolutize;
        }
        String[] strArr = {"guid", "id", "origLink"};
        for (int i = 0; i < 3; i++) {
            String str = strArr[i];
            String strFirstChildText = firstChildText(element, str);
            if (strFirstChildText.isEmpty()) {
                strFirstChildText = firstDescendantText(element, str);
            }
            String strAbsolutize2 = absolutize(strFirstChildText);
            if (!strAbsolutize2.isEmpty()) {
                return strAbsolutize2;
            }
        }
        String strAttr2 = attr(element, "about");
        if (strAttr2.isEmpty()) {
            strAttr2 = attrByLocalName(element, "about");
        }
        return absolutize(strAttr2, source.url);
    }

    private static String cleanHtml(String str) {
        if (str == null || str.isEmpty()) {
            return "";
        }
        return WHITESPACE_PATTERN.matcher(decodeEntities(TAG_PATTERN.matcher(STYLE_PATTERN.matcher(SCRIPT_PATTERN.matcher(str).replaceAll(" ")).replaceAll(" ")).replaceAll(" ")).replace((char) 160, ' ')).replaceAll(" ").trim();
    }

    private static String decodeEntities(String str) {
        int i;
        Matcher matcher = ENTITY_PATTERN.matcher(str);
        StringBuilder sb = new StringBuilder(str.length());
        int iEnd = 0;
        while (matcher.find()) {
            sb.append((CharSequence) str, iEnd, matcher.start());
            String strGroup = matcher.group(1);
            if (strGroup.charAt(0) == '#') {
                try {
                    if (strGroup.length() > 1 && (strGroup.charAt(1) == 'x' || strGroup.charAt(1) == 'X')) {
                        i = Integer.parseInt(strGroup.substring(2), 16);
                    } else {
                        i = Integer.parseInt(strGroup.substring(1));
                    }
                } catch (NumberFormatException e) {
                    i = -1;
                }
                if (isValidCodePoint(i)) {
                    sb.appendCodePoint(i);
                } else {
                    sb.append(matcher.group());
                }
            } else {
                String strNamedEntity = namedEntity(strGroup);
                if (strNamedEntity == null) {
                    strNamedEntity = matcher.group();
                }
                sb.append(strNamedEntity);
            }
            iEnd = matcher.end();
        }
        sb.append((CharSequence) str, iEnd, str.length());
        return sb.toString();
    }

    private static boolean isValidCodePoint(int i) {
        return i > 0 && i <= 1114111 && (i < 55296 || i > 57343);
    }

    private static String namedEntity(String str) {
        String lowerCase = str.toLowerCase(Locale.US);
        if ("amp".equals(lowerCase)) {
            return "&";
        }
        if ("lt".equals(lowerCase)) {
            return "<";
        }
        if ("gt".equals(lowerCase)) {
            return ">";
        }
        if ("quot".equals(lowerCase)) {
            return "\"";
        }
        if ("apos".equals(lowerCase)) {
            return "'";
        }
        if ("nbsp".equals(lowerCase) || "ensp".equals(lowerCase) || "emsp".equals(lowerCase) || "thinsp".equals(lowerCase)) {
            return " ";
        }
        if ("mdash".equals(lowerCase)) {
            return "—";
        }
        if ("ndash".equals(lowerCase)) {
            return "–";
        }
        if ("hellip".equals(lowerCase)) {
            return "…";
        }
        if ("ldquo".equals(lowerCase)) {
            return "“";
        }
        if ("rdquo".equals(lowerCase)) {
            return "”";
        }
        if ("lsquo".equals(lowerCase)) {
            return "‘";
        }
        if ("rsquo".equals(lowerCase)) {
            return "’";
        }
        if ("middot".equals(lowerCase)) {
            return "·";
        }
        if ("bull".equals(lowerCase)) {
            return "•";
        }
        if ("copy".equals(lowerCase)) {
            return "©";
        }
        if ("reg".equals(lowerCase)) {
            return "®";
        }
        if ("trade".equals(lowerCase)) {
            return "™";
        }
        if ("deg".equals(lowerCase)) {
            return "°";
        }
        if ("times".equals(lowerCase)) {
            return "×";
        }
        if ("divide".equals(lowerCase)) {
            return "÷";
        }
        if ("yen".equals(lowerCase)) {
            return "¥";
        }
        if ("euro".equals(lowerCase)) {
            return "€";
        }
        if ("pound".equals(lowerCase)) {
            return "£";
        }
        if ("laquo".equals(lowerCase)) {
            return "«";
        }
        if ("raquo".equals(lowerCase)) {
            return "»";
        }
        return null;
    }

    private static String truncate(String str, int i) {
        if (str == null || str.isEmpty()) {
            return "";
        }
        if (str.codePointCount(0, str.length()) <= i) {
            return str;
        }
        return str.substring(0, str.offsetByCodePoints(0, i)).trim();
    }

    private static long parseDateToMillis(String str) {
        long j = -1;
        if (str == null) {
            return -1L;
        }
        String strTrim = str.trim();
        if (strTrim.isEmpty()) {
            return -1L;
        }
        if (strTrim.length() == 10 && isDigits(strTrim)) {
            try {
                return Long.parseLong(strTrim) * 1000;
            } catch (NumberFormatException e) {
                return -1L;
            }
        }
        if (strTrim.length() == 13 && isDigits(strTrim)) {
            try {
                return Long.parseLong(strTrim);
            } catch (NumberFormatException e2) {
                return -1L;
            }
        }
        String strNormalizeIso = normalizeIso(strTrim);
        for (String str2 : DATE_PATTERNS) {
            try {
                SimpleDateFormat simpleDateFormat = new SimpleDateFormat(str2, Locale.US);
                simpleDateFormat.setLenient(false);
                ParsePosition parsePosition = new ParsePosition(0);
                Date date = simpleDateFormat.parse(strNormalizeIso, parsePosition);
                if (date != null && parsePosition.getIndex() >= strNormalizeIso.length()) {
                    return date.getTime();
                }
            } catch (Throwable th) {
            }
        }
        return j;
    }

    private static String normalizeIso(String str) {
        String strTrim = str.trim();
        if (strTrim.endsWith("Z") || strTrim.endsWith("z")) {
            strTrim = strTrim.substring(0, strTrim.length() - 1) + "+0000";
        }
        int length = strTrim.length();
        if (length >= 6) {
            int i = length - 6;
            if (strTrim.charAt(i) == '+' || strTrim.charAt(i) == '-') {
                int i2 = length - 3;
                if (strTrim.charAt(i2) == ':') {
                    strTrim = strTrim.substring(0, i2) + strTrim.substring(length - 2);
                    length = strTrim.length();
                }
            }
        }
        if (length >= 13 && strTrim.indexOf(84) > 0) {
            int i3 = length - 3;
            if ((strTrim.charAt(i3) == '+' || strTrim.charAt(i3) == '-') && isDigits(strTrim.substring(length - 2))) {
                return strTrim + "00";
            }
            return strTrim;
        }
        return strTrim;
    }

    private static String formatIsoUtc(long j) {
        SimpleDateFormat simpleDateFormat = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
        simpleDateFormat.setTimeZone(TimeZone.getTimeZone("UTC"));
        return simpleDateFormat.format(new Date(j));
    }

    private static boolean isDigits(String str) {
        if (str == null || str.isEmpty()) {
            return false;
        }
        for (int i = 0; i < str.length(); i++) {
            if (!Character.isDigit(str.charAt(i))) {
                return false;
            }
        }
        return true;
    }

    private static String localName(Node node) {
        int i;
        String localName = node.getLocalName();
        if (localName == null || localName.isEmpty()) {
            localName = node.getNodeName();
        }
        if (localName == null) {
            return "";
        }
        int iLastIndexOf = localName.lastIndexOf(58);
        if (iLastIndexOf >= 0 && (i = iLastIndexOf + 1) < localName.length()) {
            localName = localName.substring(i);
        }
        return localName.toLowerCase(Locale.US);
    }

    private static Element findChildElement(Element element, String str) {
        for (Node firstChild = element.getFirstChild(); firstChild != null; firstChild = firstChild.getNextSibling()) {
            if (firstChild.getNodeType() == 1 && str.equalsIgnoreCase(localName(firstChild))) {
                return (Element) firstChild;
            }
        }
        return null;
    }

    private static String firstChildText(Element element, String... strArr) {
        for (String str : strArr) {
            Element elementFindChildElement = findChildElement(element, str);
            if (elementFindChildElement != null) {
                String strTrim = trim(elementFindChildElement.getTextContent());
                if (!strTrim.isEmpty()) {
                    return strTrim;
                }
            }
        }
        return "";
    }

    private static String firstDescendantText(Element element, String... strArr) {
        for (String str : strArr) {
            ArrayList arrayList = new ArrayList();
            collectElements(element, str, arrayList);
            Iterator it = arrayList.iterator();
            while (it.hasNext()) {
                String strTrim = trim(((Element) it.next()).getTextContent());
                if (!strTrim.isEmpty()) {
                    return strTrim;
                }
            }
        }
        return "";
    }

    private static String attr(Element element, String str) {
        String attribute;
        return (element == null || !element.hasAttribute(str) || (attribute = element.getAttribute(str)) == null) ? "" : attribute.trim();
    }

    private static String trim(String str) {
        return str == null ? "" : str.trim();
    }

    private static String lower(String str) {
        return str == null ? "" : str.toLowerCase(Locale.US);
    }

    private static String absolutize(String str) {
        return absolutize(str, null);
    }

    private static String absolutize(String str, String str2) {
        String strTrim = trim(str);
        if (strTrim.isEmpty()) {
            return "";
        }
        if (strTrim.startsWith("//")) {
            return "https:" + strTrim;
        }
        String lowerCase = strTrim.toLowerCase(Locale.US);
        if (lowerCase.startsWith("https://") || lowerCase.startsWith("http://")) {
            return strTrim;
        }
        int iIndexOf = strTrim.indexOf(58);
        if (iIndexOf > 0) {
            boolean z = false;
            int i = 0;
            while (true) {
                if (i >= iIndexOf) {
                    z = true;
                    break;
                }
                char cCharAt = strTrim.charAt(i);
                if (!Character.isLetterOrDigit(cCharAt) && cCharAt != '.' && cCharAt != '+' && cCharAt != '-') {
                    break;
                }
                i++;
            }
            if (z) {
                return "";
            }
        }
        if (str2 == null || str2.isEmpty()) {
            return "";
        }
        try {
            return new URL(new URL(str2), strTrim).toString();
        } catch (Throwable th) {
            return "";
        }
    }

    private static String attrByLocalName(Element element, String str) {
        int iLastIndexOf;
        int i;
        if (element == null) {
            return "";
        }
        for (int i2 = 0; i2 < element.getAttributes().getLength(); i2++) {
            Node nodeItem = element.getAttributes().item(i2);
            if (nodeItem != null) {
                String localName = nodeItem.getLocalName();
                if ((localName == null || localName.isEmpty()) && (iLastIndexOf = (localName = nodeItem.getNodeName()).lastIndexOf(58)) >= 0 && (i = iLastIndexOf + 1) < localName.length()) {
                    localName = localName.substring(i);
                }
                if (str.equals(localName.toLowerCase(Locale.US))) {
                    String nodeValue = nodeItem.getNodeValue();
                    return nodeValue == null ? "" : nodeValue.trim();
                }
            }
        }
        return "";
    }

    private static List<Item> dedupeByLink(List<Item> list) {
        HashSet hashSet = new HashSet();
        ArrayList arrayList = new ArrayList(list.size());
        for (Item item : list) {
            if (hashSet.add(item.link)) {
                arrayList.add(item);
            }
        }
        return arrayList;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static int domainOrder(String str) {
        for (int i = 0; i < DOMAINS.length; i++) {
            if (DOMAINS[i][0].equals(str)) {
                return i;
            }
        }
        return DOMAINS.length;
    }

    private static JSONArray toJson(List<Item> list, int i) {
        JSONArray jSONArray = new JSONArray();
        if (list == null || list.isEmpty()) {
            return jSONArray;
        }
        int iMin = Math.min(i, list.size());
        for (int i2 = 0; i2 < iMin; i2++) {
            Item item = list.get(i2);
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, item.title);
                jSONObject.put("link", item.link);
                jSONObject.put("source", item.source);
                jSONObject.put("summary", item.summary);
                jSONObject.put("body", item.body);
                jSONObject.put("publishedAt", item.publishedAt);
                jSONObject.put("domain", item.domain);
                jSONObject.put("domainName", domainName(item.domain));
                jSONObject.put("tier", item.tier);
                jSONArray.put(jSONObject);
            } catch (JSONException e) {
                Log.w(TAG, "组装 JSON 失败，已跳过一条: " + item.link, e);
            }
        }
        return jSONArray;
    }

    private static final class Source {
        final String domain;
        final String name;
        final int tier;
        final String url;

        Source(String str, String str2, String str3, int i) {
            this.name = str;
            this.url = str2;
            this.domain = (str3 == null || str3.isEmpty()) ? "tech" : str3;
            this.tier = i <= 0 ? 3 : i;
        }
    }

    public static JSONArray parseFeedText(String str, String str2, int i) {
        JSONArray jSONArray = new JSONArray();
        if (str == null || str.trim().isEmpty()) {
            return jSONArray;
        }
        if (i <= 0) {
            i = 200;
        }
        try {
            Document xml = parseXml(str.getBytes("UTF-8"));
            ArrayList<Element> arrayList = new ArrayList();
            collectElements(xml.getDocumentElement(), "item", arrayList);
            collectElements(xml.getDocumentElement(), "entry", arrayList);
            if (str2 == null || str2.isEmpty()) {
                str2 = "快照";
            }
            Source source = new Source(str2, "", "tech", 3);
            for (Element element : arrayList) {
                if (jSONArray.length() >= i) {
                    break;
                }
                Item item = parseItem(element, source);
                if (item != null) {
                    JSONObject jSONObject = new JSONObject();
                    try {
                        jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, item.title);
                        jSONObject.put("link", item.link);
                        jSONObject.put("source", item.source);
                        jSONObject.put("summary", item.summary);
                        jSONObject.put("body", item.body);
                        jSONObject.put("publishedAt", item.publishedAt);
                        jSONObject.put("publishedAtMillis", item.publishedAtMillis);
                        jSONObject.put("domain", item.domain);
                        jSONObject.put("domainName", domainName(item.domain));
                        jSONObject.put("tier", item.tier);
                    } catch (Throwable th) {
                    }
                    jSONArray.put(jSONObject);
                }
            }
        } catch (Throwable th2) {
            Log.w(TAG, "解析 RSS 文本失败：" + th2, null);
        }
        return jSONArray;
    }

    private static final class Item {
        final String body;
        final String domain;
        final String link;
        final String publishedAt;
        final long publishedAtMillis;
        final String source;
        final String summary;
        final int tier;
        final String title;

        Item(String str, String str2, String str3, String str4, String str5, String str6, long j, String str7, int i) {
            this.title = str;
            this.link = str2;
            this.source = str3;
            this.summary = str4;
            this.body = str5 == null ? "" : str5;
            this.publishedAt = str6;
            this.publishedAtMillis = j;
            this.domain = (str7 == null || str7.isEmpty()) ? "tech" : str7;
            this.tier = i <= 0 ? 3 : i;
        }
    }
}
