package com.local.workbench.core;

import android.content.Context;
import java.io.File;
import java.util.HashMap;
import java.util.Map;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ConnectionPool {
    public static final long IDLE_CLOSE_MS = 30000;
    private static final Map<String, ConnectionPool> POOLS = new HashMap();
    private static final long WATCH_INTERVAL_MS = 5000;
    private long closeCount;
    private final Context ctx;
    private Db db;
    private boolean disposed;
    private final String key;
    private long lastReleaseAt;
    private long openCount;
    private int refCount;
    private Thread watcher;

    public static final class Lease {
        private final Db db;
        private final ConnectionPool pool;
        private boolean released;

        Lease(ConnectionPool connectionPool, Db db) {
            this.pool = connectionPool;
            this.db = db;
        }

        public Db db() {
            return this.db;
        }

        public void release() {
            if (this.released) {
                return;
            }
            this.released = true;
            this.pool.release();
        }

        public boolean released() {
            return this.released;
        }
    }

    private ConnectionPool(Context context, String str) {
        this.ctx = context;
        this.key = str;
    }

    public static ConnectionPool of(Context context) {
        ConnectionPool connectionPool;
        String absolutePath = null;
        if (context == null) {
            return null;
        }
        try {
            File databasePath = context.getDatabasePath(Db.DB_NAME);
            if (databasePath != null) {
                absolutePath = databasePath.getAbsolutePath();
            }
        } catch (Throwable th) {
        }
        if (absolutePath == null) {
            absolutePath = "default";
        }
        synchronized (POOLS) {
            connectionPool = POOLS.get(absolutePath);
            if (connectionPool == null) {
                connectionPool = new ConnectionPool(context, absolutePath);
                POOLS.put(absolutePath, connectionPool);
            }
        }
        return connectionPool;
    }

    public synchronized Lease borrow() {
        if (this.disposed) {
            return null;
        }
        if (this.db == null) {
            this.db = Db.create(this.ctx);
            this.openCount++;
            startWatcher();
        }
        this.refCount++;
        return new Lease(this, this.db);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public synchronized void release() {
        if (this.refCount > 0) {
            this.refCount--;
        }
        this.lastReleaseAt = System.currentTimeMillis();
    }

    public synchronized boolean closeIfIdle(long j) {
        if (!this.disposed && this.db != null) {
            if (this.refCount > 0) {
                return false;
            }
            if (this.lastReleaseAt <= 0) {
                return false;
            }
            if (j - this.lastReleaseAt < 30000) {
                return false;
            }
            closeNow();
            return true;
        }
        return false;
    }

    private void closeNow() {
        Db db = this.db;
        this.db = null;
        this.closeCount++;
        if (db == null) {
            return;
        }
        try {
            db.close();
        } catch (Throwable th) {
        }
    }

    public synchronized void dispose() {
        this.disposed = true;
        closeNow();
        this.refCount = 0;
        synchronized (POOLS) {
            if (POOLS.get(this.key) == this) {
                POOLS.remove(this.key);
            }
        }
        Thread thread = this.watcher;
        if (thread != null) {
            try {
                thread.interrupt();
            } catch (Throwable th) {
            }
            this.watcher = null;
        }
    }

    public synchronized int refCount() {
        return this.refCount;
    }

    public synchronized boolean open() {
        return this.db != null;
    }

    public synchronized JSONObject stats() {
        JSONObject jSONObject;
        jSONObject = new JSONObject();
        try {
            jSONObject.put("refCount", Integer.valueOf(this.refCount));
            jSONObject.put("open", Boolean.valueOf(this.db != null));
            jSONObject.put("openedTotal", Long.valueOf(this.openCount));
            jSONObject.put("closedTotal", Long.valueOf(this.closeCount));
            jSONObject.put("idleCloseMs", (Object) 30000L);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    private void startWatcher() {
        if (this.watcher != null) {
            return;
        }
        try {
            Thread thread = new Thread(new Runnable() { // from class: com.local.workbench.core.ConnectionPool.1
                @Override // java.lang.Runnable
                public void run() {
                    while (true) {
                        try {
                            Thread.sleep(ConnectionPool.WATCH_INTERVAL_MS);
                            ConnectionPool.this.closeIfIdle(System.currentTimeMillis());
                        } catch (InterruptedException e) {
                            return;
                        }
                    }
                }
            }, "db-pool-watcher");
            thread.setDaemon(true);
            thread.start();
            this.watcher = thread;
        } catch (Throwable th) {
        }
    }
}
