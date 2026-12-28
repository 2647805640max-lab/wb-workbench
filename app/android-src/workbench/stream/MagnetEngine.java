package com.local.workbench.stream;

import android.content.Context;
import android.util.Log;
import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.core.LlmService;
import com.local.workbench.core.VectorStore;
import java.io.File;
import java.io.FileOutputStream;
import java.io.FileWriter;
import java.io.IOException;
import java.io.OutputStream;
import java.io.RandomAccessFile;
import java.net.URLEncoder;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeSet;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import org.libtorrent4j.AddTorrentParams;
import org.libtorrent4j.FileStorage;
import org.libtorrent4j.InfoHash;
import org.libtorrent4j.Priority;
import org.libtorrent4j.SessionManager;
import org.libtorrent4j.SessionParams;
import org.libtorrent4j.SettingsPack;
import org.libtorrent4j.Sha1Hash;
import org.libtorrent4j.TorrentFlags;
import org.libtorrent4j.TorrentHandle;
import org.libtorrent4j.TorrentInfo;
import org.libtorrent4j.TorrentStatus;
import org.libtorrent4j.swig.settings_pack;
import org.libtorrent4j.swig.sha1_hash;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class MagnetEngine {
    private static final int DEADLINE_WINDOW = 24;
    private static final String DIAG_FILE = "/sdcard/Download/DSH-Go/magnet-diag.log";
    private static final long DIAG_FILE_MAX = 262144;
    private static final int DIAG_MAX = 80;
    private static MagnetEngine INSTANCE = null;
    private static final long META_TIMEOUT_SEC = 120;
    private static final long PULSE_MS = 1000;
    private static final long START_BUFFER_BYTES = 1048576;
    private static final String TAG = "WB-Magnet";
    private static final long WAIT_PIECE_MS = 90000;
    private final Context app;
    private SessionManager session;
    private String startError;
    private static final ArrayDeque<String> DIAG = new ArrayDeque<>();
    private static final AtomicInteger hashFails = new AtomicInteger();
    private final SecureRandom random = new SecureRandom();
    private final Object lock = new Object();
    private final LinkedHashMap<String, Task> tasks = new LinkedHashMap<>();
    private final Map<String, PlayWaiter> pendingPlays = new HashMap();

    public static final class Reader {
        public volatile boolean cancelled;
        public volatile int file;
        public volatile long lastWrite;
    }

    public static final class Stats {
        public int peers;
        public float progress;
        public long rate;
        public String state;
    }

    public static synchronized void note(String str) {
        String str2 = new SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(new Date()) + " " + str;
        DIAG.addLast(str2);
        while (DIAG.size() > 80) {
            DIAG.removeFirst();
        }
        Log.i(TAG, str);
        try {
            File file = new File(DIAG_FILE);
            if (file.exists() && file.length() > DIAG_FILE_MAX) {
                file.delete();
            }
            File parentFile = file.getParentFile();
            if (parentFile != null && !parentFile.exists()) {
                parentFile.mkdirs();
            }
            FileWriter fileWriter = new FileWriter(file, true);
            try {
                fileWriter.write(str2 + "\n");
                fileWriter.close();
            } catch (Throwable th) {
                fileWriter.close();
                throw th;
            }
        } catch (Throwable th2) {
        }
    }

    public static synchronized List<String> diagLines() {
        return new ArrayList(DIAG);
    }

    public static synchronized MagnetEngine get(Context context) {
        if (INSTANCE == null) {
            INSTANCE = new MagnetEngine(context.getApplicationContext());
        }
        return INSTANCE;
    }

    private MagnetEngine(Context context) {
        this.app = context;
    }

    public static final class FileEntry {
        public final int index;
        public final String path;
        public final long size;

        FileEntry(int i, String str, long j) {
            this.index = i;
            this.path = str;
            this.size = j;
        }

        public boolean playable() {
            return StreamRange.isPlayable(this.path);
        }
    }

    public static final class Task {
        public final File dir;
        public volatile long doneBytes;
        public volatile String error;
        volatile TorrentHandle handle;
        public volatile int hashFails;
        public final String id;
        volatile TorrentInfo info;
        public final String magnet;
        public volatile int peers;
        volatile int pieceLength;
        public volatile float progress;
        public volatile long rate;
        public final String token;
        public volatile long totalSize;
        public String hash = "";
        public String name = "";
        public volatile String state = "meta";
        public volatile int selected = -1;
        public volatile List<FileEntry> files = new ArrayList();
        volatile int windowPieces = 24;
        final Map<Integer, int[]> windows = new ConcurrentHashMap();
        final Map<Integer, Reader> readers = new ConcurrentHashMap();
        public final long createdAt = System.currentTimeMillis();

        Task(String str, String str2, String str3, File file) {
            this.id = str;
            this.magnet = str2;
            this.token = str3;
            this.dir = file;
        }

        public int metaElapsedSec() {
            return (int) ((System.currentTimeMillis() - this.createdAt) / 1000);
        }

        long infoOffset(int i) {
            TorrentInfo torrentInfo = this.info;
            if (torrentInfo == null) {
                return 0L;
            }
            return torrentInfo.files().fileOffset(i);
        }

        int lastPieceOf(int i) {
            TorrentInfo torrentInfo = this.info;
            if (torrentInfo == null || this.pieceLength <= 0) {
                return 0;
            }
            long jInfoOffset = (infoOffset(i) + torrentInfo.files().fileSize(i)) - 1;
            if (jInfoOffset < 0) {
                return 0;
            }
            return (int) Math.min(jInfoOffset / ((long) this.pieceLength), ((long) torrentInfo.numPieces()) - 1);
        }
    }

    private SessionManager session() throws IOException {
        synchronized (this.lock) {
            if (this.session != null) {
                return this.session;
            }
            if (this.startError != null) {
                throw new IOException(this.startError);
            }
            try {
                SettingsPack settingsPack = new SettingsPack();
                settingsPack.setString(settings_pack.string_types.listen_interfaces.swigValue(), "0.0.0.0:6881");
                settingsPack.setString(settings_pack.string_types.dht_bootstrap_nodes.swigValue(), "router.bittorrent.com:6881,dht.transmissionbt.com:6881,router.utorrent.com:6881,dht.libtorrent.org:25401,dht.aelitis.com:6881,dht.btam.ch:6881");
                settingsPack.setEnableDht(true);
                settingsPack.setEnableLsd(true);
                settingsPack.setInteger(settings_pack.int_types.mixed_mode_algorithm.swigValue(), 0);
                settingsPack.setBoolean(settings_pack.bool_types.enable_outgoing_tcp.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.enable_incoming_tcp.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.enable_upnp.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.enable_natpmp.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.enable_outgoing_utp.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.enable_incoming_utp.swigValue(), true);
                settingsPack.setInteger(settings_pack.int_types.out_enc_policy.swigValue(), 1);
                settingsPack.setInteger(settings_pack.int_types.in_enc_policy.swigValue(), 1);
                settingsPack.setInteger(settings_pack.int_types.allowed_enc_level.swigValue(), 3);
                settingsPack.setBoolean(settings_pack.bool_types.prefer_rc4.swigValue(), true);
                settingsPack.setInteger(settings_pack.int_types.connection_speed.swigValue(), 100);
                settingsPack.setInteger(settings_pack.int_types.peer_timeout.swigValue(), 60);
                settingsPack.setInteger(settings_pack.int_types.request_timeout.swigValue(), 20);
                settingsPack.setInteger(settings_pack.int_types.max_peerlist_size.swigValue(), 3000);
                settingsPack.setInteger(settings_pack.int_types.torrent_connect_boost.swigValue(), 100);
                settingsPack.setInteger(settings_pack.int_types.aio_threads.swigValue(), 4);
                settingsPack.setBoolean(settings_pack.bool_types.announce_to_all_tiers.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.announce_to_all_trackers.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.allow_multiple_connections_per_ip.swigValue(), true);
                settingsPack.setBoolean(settings_pack.bool_types.smooth_connects.swigValue(), false);
                final SessionManager sessionManager = new SessionManager();
                sessionManager.start(new SessionParams(settingsPack));
                try {
                    sessionManager.listenInterfaces("0.0.0.0:6881");
                } catch (Throwable th) {
                }
                sessionManager.maxConnections(VectorStore.CHUNK_TARGET);
                sessionManager.maxPeers(300);
                sessionManager.maxActiveDownloads(4);
                sessionManager.uploadRateLimit(2097152);
                sessionManager.downloadRateLimit(0);
                this.session = sessionManager;
                note("session started listen=" + sessionManager.listenEndpoints() + " dht=" + sessionManager.dhtNodes() + " firewalled=" + sessionManager.isFirewalled());
                Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.stream.MagnetEngine.1
                    @Override // java.lang.Runnable
                    public void run() {
                        for (int i = 1; i <= 4; i++) {
                            try {
                                Thread.sleep(2500L);
                                try {
                                    List<String> listListenEndpoints = sessionManager.listenEndpoints();
                                    if (listListenEndpoints == null || listListenEndpoints.isEmpty()) {
                                        try {
                                            sessionManager.listenInterfaces("0.0.0.0:6881");
                                        } catch (Throwable th2) {
                                        }
                                    }
                                    MagnetEngine.note("session probe#" + i + " listen=" + listListenEndpoints + " dht=" + sessionManager.dhtNodes() + " firewalled=" + sessionManager.isFirewalled() + " conns=" + sessionManager.maxConnections() + " cfg=" + sessionManager.settings().getString(settings_pack.string_types.listen_interfaces.swigValue()));
                                } catch (Throwable th3) {
                                }
                            } catch (InterruptedException e) {
                                return;
                            }
                        }
                    }
                }, "wb-magnet-probe");
                thread.setDaemon(true);
                thread.start();
                return sessionManager;
            } catch (Throwable th2) {
                this.startError = "BT 引擎启动失败：" + msg(th2);
                Log.e(TAG, this.startError, th2);
                throw new IOException(this.startError, th2);
            }
        }
    }

    public Task add(String str) throws IOException {
        String strTrim = str == null ? "" : str.trim();
        if (!strTrim.toLowerCase(Locale.ROOT).startsWith("magnet:?")) {
            throw new IOException("不是磁力链接（要以 magnet:? 开头）");
        }
        SessionManager sessionManagerSession = session();
        StringBuilder sb = new StringBuilder(strTrim);
        List<String> listAll = TrackerList.all(this.app);
        if (listAll.size() > 20) {
            listAll = listAll.subList(0, 20);
        }
        for (int i = 0; i < listAll.size(); i++) {
            sb.append('&').append("tr=").append(URLEncoder.encode(listAll.get(i), "UTF-8"));
        }
        String string = sb.toString();
        try {
            InfoHash infoHashes = AddTorrentParams.parseMagnetUri(string).getInfoHashes();
            Sha1Hash best = infoHashes == null ? null : infoHashes.getBest();
            String hex = best == null ? "" : best.toHex();
            String strNewId = newId();
            File file = new File(new File(this.app.getFilesDir(), MagnetPlayerActivity.EXTRA_MAGNET), (hex == null || hex.length() < 16) ? strNewId : hex.substring(0, 16));
            if (!file.exists() && !file.mkdirs()) {
                throw new IOException("无法创建缓存目录");
            }
            Task task = new Task(strNewId, string, newToken(), file);
            task.hash = hex;
            synchronized (this.lock) {
                this.tasks.put(strNewId, task);
            }
            try {
                sessionManagerSession.download(string, file, TorrentFlags.AUTO_MANAGED);
                StringBuilder sbAppend = new StringBuilder().append("add ").append(strNewId).append(" hash=");
                if (hex.length() > 8) {
                    hex = hex.substring(0, 8);
                }
                note(sbAppend.append(hex).append(" trackers=").append(TrackerList.all(this.app).size()).toString());
                return task;
            } catch (Throwable th) {
                synchronized (this.lock) {
                    this.tasks.remove(strNewId);
                    deleteRecursive(file);
                    throw new IOException("加入 BT 任务失败：" + msg(th));
                }
            }
        } catch (Throwable th2) {
            throw new IOException("磁力链接解析失败：" + msg(th2));
        }
    }

    public Task addTorrentBytes(byte[] bArr) throws IOException {
        if (bArr == null || bArr.length < 64) {
            throw new IOException(".torrent 内容为空");
        }
        SessionManager sessionManagerSession = session();
        try {
            TorrentInfo torrentInfo = new TorrentInfo(bArr);
            if (!torrentInfo.isValid()) {
                throw new IOException(".torrent 无效（可能是 HTML 错误页）");
            }
            String hex = torrentInfo.infoHash() == null ? "" : torrentInfo.infoHash().toHex();
            String strNewId = newId();
            File file = new File(new File(this.app.getFilesDir(), MagnetPlayerActivity.EXTRA_MAGNET), (hex == null || hex.length() < 16) ? strNewId : hex.substring(0, 16));
            if (!file.exists() && !file.mkdirs()) {
                throw new IOException("无法创建缓存目录");
            }
            Task task = new Task(strNewId, "torrent:sha1:" + hex, newToken(), file);
            task.hash = hex;
            task.name = torrentInfo.name();
            synchronized (this.lock) {
                this.tasks.put(strNewId, task);
            }
            try {
                sessionManagerSession.download(torrentInfo, file);
                StringBuilder sbAppend = new StringBuilder().append("add torrent ").append(strNewId).append(" hash=");
                if (hex.length() > 8) {
                    hex = hex.substring(0, 8);
                }
                note(sbAppend.append(hex).toString());
                return task;
            } catch (Throwable th) {
                synchronized (this.lock) {
                    this.tasks.remove(strNewId);
                    throw new IOException("加入 .torrent 任务失败：" + msg(th));
                }
            }
        } catch (Throwable th2) {
            throw new IOException(".torrent 解析失败：" + msg(th2));
        }
    }

    public List<Task> list() {
        ArrayList arrayList;
        synchronized (this.lock) {
            arrayList = new ArrayList(this.tasks.values());
        }
        for (int i = 0; i < arrayList.size(); i++) {
            refresh((Task) arrayList.get(i));
        }
        return arrayList;
    }

    public Task get(String str) {
        Task task;
        synchronized (this.lock) {
            task = this.tasks.get(str);
        }
        if (task != null) {
            refresh(task);
        }
        return task;
    }

    public boolean remove(String str) {
        Task taskRemove;
        synchronized (this.lock) {
            taskRemove = this.tasks.remove(str);
        }
        if (taskRemove == null) {
            return false;
        }
        cancelPlay(str);
        for (Reader reader : taskRemove.readers.values()) {
            if (reader != null) {
                reader.cancelled = true;
            }
        }
        try {
            if (taskRemove.handle != null) {
                session().remove(taskRemove.handle);
            }
        } catch (Throwable th) {
        }
        deleteRecursive(taskRemove.dir);
        return true;
    }

    public boolean select(String str, int i) {
        Task task = get(str);
        if (task == null || !"ready".equals(task.state)) {
            return false;
        }
        TorrentHandle torrentHandle = task.handle;
        TorrentInfo torrentInfo = task.info;
        if (torrentHandle == null || !torrentHandle.isValid() || torrentInfo == null || i < 0 || i >= task.files.size()) {
            return false;
        }
        try {
            if (task.pieceLength > 0 && task.info.numPieces() > 0) {
                int iNumPieces = task.info.numPieces();
                Priority[] priorityArr = new Priority[iNumPieces];
                for (int i2 = 0; i2 < iNumPieces; i2++) {
                    priorityArr[i2] = Priority.IGNORE;
                }
                int iInfoOffset = (int) (task.infoOffset(i) / ((long) task.pieceLength));
                int iLastPieceOf = task.lastPieceOf(i);
                for (int i3 = iInfoOffset; i3 <= iLastPieceOf && i3 < iNumPieces; i3++) {
                    priorityArr[i3] = Priority.LOW;
                }
                torrentHandle.prioritizePieces(priorityArr);
                int i4 = 0;
                while (i4 < task.files.size()) {
                    torrentHandle.filePriority(i4, i4 == i ? Priority.TOP_PRIORITY : Priority.IGNORE);
                    i4++;
                }
                task.windowPieces = Math.max(6, Math.min(24, task.pieceLength <= 0 ? 0 : ((int) ((Math.max(task.rate, 1L) * 20) / ((long) task.pieceLength))) + 2));
                task.selected = i;
                try {
                    pulseUnion(task);
                } catch (Throwable th) {
                }
                note("select " + task.id + " file=" + i + " pieces=" + iInfoOffset + "-" + iLastPieceOf + " window=" + task.windowPieces);
                return true;
            }
            return false;
        } catch (Throwable th2) {
            Log.w(TAG, "选文件失败", th2);
            return false;
        }
    }

    public boolean startBufferReady(Task task, int i) {
        int i2;
        if (task == null || task.info == null || task.handle == null || i < 0 || i >= task.files.size()) {
            return false;
        }
        int iInfoOffset = task.pieceLength <= 0 ? 0 : (int) (task.infoOffset(i) / ((long) task.pieceLength));
        long jMin = Math.min(START_BUFFER_BYTES, task.files.get(i).size);
        if (jMin <= 0) {
            return false;
        }
        long jMax = Math.max(1L, ((jMin + ((long) task.pieceLength)) - 1) / ((long) task.pieceLength));
        for (long j = 0; j < jMax && (i2 = ((int) j) + iInfoOffset) < task.info.numPieces(); j++) {
            if (!task.handle.havePiece(i2)) {
                return false;
            }
        }
        return true;
    }

    public boolean awaitStartBuffer(Task task, int i, long j) {
        String str;
        long jCurrentTimeMillis = System.currentTimeMillis();
        long j2 = 0;
        long j3 = 0;
        while (!startBufferReady(task, i)) {
            long jCurrentTimeMillis2 = System.currentTimeMillis();
            if (jCurrentTimeMillis2 - jCurrentTimeMillis > j) {
                if (task.doneBytes == j2 && task.rate > 10000 && task.hashFails > 0) {
                    str = "对端在发无效数据（哈希校验失败 " + task.hashFails + " 次，常见于广告种）";
                } else if (task.doneBytes == j2 && task.rate < LlmService.QUEUE_WAIT_MS) {
                    str = "几乎没有数据进来（peer 少或都被挡）";
                } else {
                    str = "速度不够或分片不齐";
                }
                note("start buffer timeout " + task.id + " file=" + i + " peers=" + task.peers + " rate=" + task.rate + "B/s done=" + (task.doneBytes / START_BUFFER_BYTES) + "MB hashFail=" + task.hashFails + " → " + str);
                return false;
            }
            if (jCurrentTimeMillis2 - j3 >= 10000) {
                note("start buffering " + task.id + " peers=" + task.peers + " rate=" + task.rate + "B/s done=" + (task.doneBytes / START_BUFFER_BYTES) + "MB hashFail=" + task.hashFails + " progress=" + ((int) (task.progress * 100.0f)) + "%");
                j3 = jCurrentTimeMillis2;
            }
            pulseDeadlines(task, i);
            try {
                Thread.sleep(500L);
                j2 = 0;
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return true;
    }

    private void pulseUnion(Task task) {
        if (task == null || task.info == null || task.handle == null || task.pieceLength <= 0) {
            return;
        }
        try {
            TreeSet treeSet = new TreeSet();
            int iMax = Math.max(4, Math.min(24, task.windowPieces));
            int i = 0;
            int iInfoOffset = (int) (task.infoOffset(Math.max(0, task.selected)) / ((long) task.pieceLength));
            int iNumPieces = task.info.numPieces();
            for (int i2 = iInfoOffset; i2 < Math.min(iInfoOffset + iMax, iNumPieces); i2++) {
                treeSet.add(Integer.valueOf(i2));
            }
            for (int[] iArr : task.windows.values()) {
                for (int i3 = iArr[0]; i3 < Math.min(iArr[1], iNumPieces); i3++) {
                    treeSet.add(Integer.valueOf(i3));
                }
            }
            task.handle.clearPieceDeadlines();
            Iterator it = treeSet.iterator();
            while (it.hasNext()) {
                task.handle.setPieceDeadline(((Integer) it.next()).intValue(), i * 40);
                i++;
            }
        } catch (Throwable th) {
        }
    }

    private void pulseDeadlines(Task task, int i) {
        if (task == null || task.info == null || task.handle == null || task.pieceLength <= 0) {
            return;
        }
        try {
            task.selected = i;
            pulseUnion(task);
        } catch (Throwable th) {
        }
    }

    private static final class PlayWaiter {
        final int file;
        final Thread thread;

        PlayWaiter(int i, Thread thread) {
            this.file = i;
            this.thread = thread;
        }
    }

    public boolean requestPlay(final Task task, final int i, final long j, final Runnable runnable) {
        if (task == null) {
            return false;
        }
        synchronized (this.pendingPlays) {
            PlayWaiter playWaiter = this.pendingPlays.get(task.id);
            if (playWaiter != null && playWaiter.file == i && playWaiter.thread.isAlive()) {
                return false;
            }
            if (playWaiter != null) {
                playWaiter.thread.interrupt();
                this.pendingPlays.remove(task.id);
            }
            Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.stream.MagnetEngine.2
                @Override // java.lang.Runnable
                public void run() {
                    boolean zAwaitStartBuffer = MagnetEngine.this.awaitStartBuffer(task, i, j);
                    synchronized (MagnetEngine.this.pendingPlays) {
                        PlayWaiter playWaiter2 = (PlayWaiter) MagnetEngine.this.pendingPlays.get(task.id);
                        if (playWaiter2 != null && playWaiter2.thread == Thread.currentThread()) {
                            MagnetEngine.this.pendingPlays.remove(task.id);
                        }
                    }
                    if (zAwaitStartBuffer) {
                        try {
                            runnable.run();
                        } catch (Throwable th) {
                            MagnetEngine.note("play onReady failed: " + th);
                        }
                    }
                }
            }, "wb-magnet-play");
            this.pendingPlays.put(task.id, new PlayWaiter(i, thread));
            thread.start();
            return true;
        }
    }

    public void cancelPlay(String str) {
        synchronized (this.pendingPlays) {
            PlayWaiter playWaiterRemove = this.pendingPlays.remove(str);
            if (playWaiterRemove != null) {
                playWaiterRemove.thread.interrupt();
            }
        }
    }

    public void prepareStream(Task task, int i) {
        Reader reader;
        if (task == null) {
            return;
        }
        long jCurrentTimeMillis = System.currentTimeMillis();
        int i2 = 0;
        Integer key = null;
        long j = Long.MAX_VALUE;
        for (Map.Entry<Integer, Reader> entry : task.readers.entrySet()) {
            Reader value = entry.getValue();
            if (value != null) {
                if (value.file != i) {
                    value.cancelled = true;
                } else if (jCurrentTimeMillis - value.lastWrite > 20000) {
                    value.cancelled = true;
                } else {
                    i2++;
                    if (value.lastWrite < j) {
                        long j2 = value.lastWrite;
                        key = entry.getKey();
                        j = j2;
                    }
                }
            }
        }
        if (i2 < 3 || key == null || (reader = task.readers.get(key)) == null) {
            return;
        }
        reader.cancelled = true;
    }

    public Task findForStream(String str, String str2) {
        Task task = get(str);
        if (task == null || str2 == null || !str2.equals(task.token)) {
            return null;
        }
        return task;
    }

    private void refresh(Task task) {
        TorrentHandle torrentHandleFind;
        if (task.handle != null && task.handle.isValid()) {
            updateProgress(task);
        }
        if ("ready".equals(task.state) || "error".equals(task.state)) {
            return;
        }
        try {
            SessionManager sessionManagerSession = session();
            if (task.handle == null && task.hash != null && task.hash.length() == 40 && (torrentHandleFind = sessionManagerSession.find(new Sha1Hash(sha1_hash.from_hex(task.hash)))) != null && torrentHandleFind.isValid()) {
                task.handle = torrentHandleFind;
            }
            if (task.handle != null && task.handle.isValid()) {
                if (!task.handle.status().hasMetadata()) {
                    timeoutMetaIfNeeded(task, "120 秒没拿到元数据：可能没有 peer，或磁力链已失效");
                    return;
                }
                TorrentInfo torrentInfo = task.handle.torrentFile();
                if (torrentInfo != null && torrentInfo.isValid()) {
                    task.name = torrentInfo.name();
                    task.totalSize = torrentInfo.totalSize();
                    FileStorage fileStorageFiles = torrentInfo.files();
                    ArrayList arrayList = new ArrayList();
                    for (int i = 0; i < fileStorageFiles.numFiles(); i++) {
                        String strFilePath = fileStorageFiles.filePath(i);
                        if (strFilePath == null) {
                            strFilePath = "";
                        }
                        arrayList.add(new FileEntry(i, strFilePath.replace('\\', '/'), fileStorageFiles.fileSize(i)));
                    }
                    task.files = arrayList;
                    task.pieceLength = torrentInfo.pieceLength();
                    task.info = torrentInfo;
                    task.state = "ready";
                    try {
                        task.handle.forceReannounce();
                    } catch (Throwable th) {
                    }
                    note("meta ready " + task.id + " files=" + fileStorageFiles.numFiles() + " size=" + task.totalSize);
                    for (int i2 = 0; i2 < fileStorageFiles.numFiles(); i2++) {
                        task.handle.filePriority(i2, Priority.IGNORE);
                    }
                    updateProgress(task);
                    return;
                }
                timeoutMetaIfNeeded(task, "元数据无效");
                return;
            }
            timeoutMetaIfNeeded(task, "120 秒没拿到元数据：可能没有 peer，或磁力链已失效");
        } catch (Throwable th2) {
            Log.w(TAG, "刷新任务失败 " + task.id, th2);
            timeoutMetaIfNeeded(task, "元数据解析失败：" + msg(th2));
        }
    }

    private void timeoutMetaIfNeeded(Task task, String str) {
        if (task.metaElapsedSec() > META_TIMEOUT_SEC) {
            task.state = "error";
            task.error = str;
        }
    }

    private void updateProgress(Task task) {
        try {
            TorrentStatus torrentStatusStatus = task.handle.status();
            task.progress = torrentStatusStatus.progress();
            task.rate = torrentStatusStatus.downloadRate();
            task.doneBytes = torrentStatusStatus.totalDone();
            task.hashFails = hashFails.get();
            task.peers = torrentStatusStatus.numPeers();
            if (torrentStatusStatus.total() > 0) {
                task.totalSize = torrentStatusStatus.total();
            }
            if ((task.name == null || task.name.length() == 0) && torrentStatusStatus.name() != null) {
                task.name = torrentStatusStatus.name();
            }
        } catch (Throwable th) {
        }
    }

    /* JADX WARN: Code duplicated, block: B:108:? A[SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:82:0x01ff A[EXC_TOP_SPLITTER, SYNTHETIC] */
    public void copyRange(Task task, int i, long j, long j2, OutputStream outputStream) throws Throwable {
        RandomAccessFile randomAccessFile;
        Throwable th;
        Task task2 = task;
        long j3 = j;
        if (task2 == null || task2.info == null || task2.handle == null) {
            throw new IOException("任务未就绪");
        }
        if (i < 0 || i >= task2.files.size()) {
            throw new IOException("文件不存在");
        }
        FileEntry fileEntry = task2.files.get(i);
        FileStorage fileStorageFiles = task2.info.files();
        File file = new File(task2.dir, fileEntry.path);
        ensureInside(task2.dir, file);
        long jFileOffset = fileStorageFiles.fileOffset(i);
        long j4 = fileEntry.size + jFileOffset;
        long j5 = jFileOffset + j3;
        long jMin = Math.min(j4, j5 + j2);
        byte[] bArr = new byte[262144];
        int id = (int) Thread.currentThread().getId();
        long jCurrentTimeMillis = System.currentTimeMillis();
        Reader reader = new Reader();
        reader.file = i;
        reader.lastWrite = jCurrentTimeMillis;
        task2.readers.put(Integer.valueOf(id), reader);
        note("stream " + task2.id + " file=" + i + " off=" + j3 + " len=" + j2);
        long j6 = 0;
        while (true) {
            randomAccessFile = null;
            try {
                if (file.exists() || j6 >= WAIT_PIECE_MS) {
                    break;
                }
                Thread.sleep(200L);
                j6 += 200;
            } catch (InterruptedException e) {
            } catch (Throwable th2) {
                th = th2;
                th = th;
                task2.readers.remove(Integer.valueOf(id));
                task2.windows.remove(Integer.valueOf(id));
                pulseUnion(task);
                if (randomAccessFile == null) {
                    throw th;
                }
                try {
                    randomAccessFile.close();
                    throw th;
                } catch (Throwable th3) {
                    throw th;
                }
            }
        }
        RandomAccessFile randomAccessFile2 = new RandomAccessFile(file, "r");
        long j7 = j5;
        int i2 = 0;
        while (j7 < jMin) {
            try {
                if (reader.cancelled) {
                    throw new IOException("client-cancelled");
                }
                try {
                    int i3 = (int) (j7 / ((long) task2.pieceLength));
                    jCurrentTimeMillis = jCurrentTimeMillis;
                    task2 = task;
                    long j8 = j7;
                    long jMin2 = Math.min(jMin, (((long) i3) * ((long) task2.pieceLength)) + ((long) task2.info.pieceSize(i3)));
                    jMin = jMin;
                    task2.windows.put(Integer.valueOf(id), new int[]{i3, Math.max(4, Math.min(24, task2.windowPieces)) + i3});
                    try {
                        waitPiece(task2, i3, reader);
                        randomAccessFile2.seek(j3);
                        int i4 = randomAccessFile2.read(bArr, 0, (int) Math.min(262144, jMin2 - j8));
                        if (i4 <= 0) {
                            i2++;
                            if (i2 > 50) {
                                throw new IOException("分片已下载但磁盘读不到数据");
                            }
                            Thread.sleep(200L);
                            j7 = j8;
                        } else {
                            i2 = 0;
                            try {
                                outputStream.write(bArr, 0, i4);
                                reader.lastWrite = System.currentTimeMillis();
                                long j9 = i4;
                                j3 += j9;
                                j7 = j8 + j9;
                            } catch (IOException e2) {
                                reader.cancelled = true;
                                throw e2;
                            }
                        }
                    } catch (InterruptedException e3) {
                    } catch (Throwable th4) {
                        th = th4;
                        th = th;
                        randomAccessFile = randomAccessFile2;
                        task2.readers.remove(Integer.valueOf(id));
                        task2.windows.remove(Integer.valueOf(id));
                        pulseUnion(task);
                        if (randomAccessFile == null) {
                            throw th;
                        }
                        randomAccessFile.close();
                        throw th;
                    }
                } catch (InterruptedException e4) {
                    task2 = task;
                } catch (Throwable th5) {
                    th = th5;
                    task2 = task;
                }
            } catch (InterruptedException e5) {
            } catch (Throwable th6) {
                th = th6;
            }
            randomAccessFile = randomAccessFile2;
            try {
                Thread.currentThread().interrupt();
                throw new IOException("读取被中断");
            } catch (Throwable th7) {
                th = th7;
                th = th;
                task2.readers.remove(Integer.valueOf(id));
                task2.windows.remove(Integer.valueOf(id));
                pulseUnion(task);
                if (randomAccessFile == null) {
                    throw th;
                }
                randomAccessFile.close();
                throw th;
            }
        }
        outputStream.flush();
        note("stream done " + task2.id + " " + (System.currentTimeMillis() - jCurrentTimeMillis) + "ms");
        task2.readers.remove(Integer.valueOf(id));
        task2.windows.remove(Integer.valueOf(id));
        pulseUnion(task);
        try {
            randomAccessFile2.close();
        } catch (Throwable th8) {
        }
    }

    private void waitPiece(Task task, int i, Reader reader) throws IOException {
        long jCurrentTimeMillis = System.currentTimeMillis();
        long j = 0;
        while (!task.handle.havePiece(i)) {
            if (reader != null && reader.cancelled) {
                throw new IOException("client-cancelled");
            }
            long jCurrentTimeMillis2 = System.currentTimeMillis();
            if (jCurrentTimeMillis2 - jCurrentTimeMillis > WAIT_PIECE_MS) {
                note("wait timeout " + task.id + " piece=" + i + " peers=" + task.peers + " rate=" + task.rate + "B/s progress=" + ((int) (task.progress * 100.0f)) + "%");
                throw new IOException("等待分片超时（没有 peer 或速度过慢）");
            }
            if (jCurrentTimeMillis2 - j >= 1000) {
                pulseUnion(task);
                j = jCurrentTimeMillis2;
            }
            try {
                Thread.sleep(150L);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IOException("读取被中断");
            }
        }
    }

    public long exportFile(Task task, int i, File file) throws IOException {
        if (task == null || task.info == null) {
            throw new IOException("任务未就绪");
        }
        if (i < 0 || i >= task.files.size()) {
            throw new IOException("文件不存在");
        }
        long j = task.files.get(i).size;
        File parentFile = file.getParentFile();
        if (parentFile != null && !parentFile.exists()) {
            parentFile.mkdirs();
        }
        FileOutputStream fileOutputStream = new FileOutputStream(file);
        try {
            copyRange(task, i, 0L, j, fileOutputStream);
            return j;
        } finally {
            try {
                fileOutputStream.close();
            } catch (Throwable th) {
            }
        }
    }

    public Stats stats(Task task) {
        Stats stats = new Stats();
        if (task == null) {
            return stats;
        }
        updateProgress(task);
        stats.progress = task.progress;
        stats.rate = task.rate;
        stats.peers = task.peers;
        stats.state = task.state;
        return stats;
    }

    private String newId() {
        byte[] bArr = new byte[4];
        this.random.nextBytes(bArr);
        return toHex(bArr);
    }

    private String newToken() {
        byte[] bArr = new byte[16];
        this.random.nextBytes(bArr);
        return toHex(bArr);
    }

    private static String toHex(byte[] bArr) {
        StringBuilder sb = new StringBuilder(bArr.length * 2);
        for (byte b : bArr) {
            int i = b & 255;
            if (i < 16) {
                sb.append('0');
            }
            sb.append(Integer.toHexString(i));
        }
        return sb.toString();
    }

    private static void ensureInside(File file, File file2) throws IOException {
        String canonicalPath = file.getCanonicalPath();
        String canonicalPath2 = file2.getCanonicalPath();
        if (!canonicalPath2.equals(canonicalPath) && !canonicalPath2.startsWith(canonicalPath + File.separator)) {
            throw new IOException("文件路径越界");
        }
    }

    private static void deleteRecursive(File file) {
        if (file == null || !file.exists()) {
            return;
        }
        File[] fileArrListFiles = file.listFiles();
        if (fileArrListFiles != null) {
            for (File file2 : fileArrListFiles) {
                deleteRecursive(file2);
            }
        }
        file.delete();
    }

    private static String msg(Throwable th) {
        if (th == null) {
            return "未知错误";
        }
        String message = th.getMessage();
        return (message == null || message.length() == 0) ? th.getClass().getSimpleName() : message;
    }
}
