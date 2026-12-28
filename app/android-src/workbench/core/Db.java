package com.local.workbench.core;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import android.database.sqlite.SQLiteStatement;
import android.util.Base64;
import android.util.Log;
import com.local.workbench.kernel.EffectJournal;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Db {
    public static final String DB_NAME = "wb-core.db";
    public static final int MAX_ROWS = 1000;
    public static final int MAX_SQL_LENGTH = 65536;
    private static final String MIGRATION_4_ADD_COLUMN = "ALTER TABLE chunk ADD COLUMN published_at INTEGER";
    private static final String MIGRATION_4_INDEX = "CREATE INDEX IF NOT EXISTS idx_chunk_published ON chunk(module, published_at)";
    public static final int SCHEMA_VERSION = 4;
    private static final String TAG = "WB-Db";
    private final Context appContext;
    private boolean closed = false;
    private SQLiteDatabase db;
    private final Helper helper;
    private int txDepth;
    private String upgradeError;
    private static final String[] MIGRATION_1 = {"CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL, applied_at INTEGER NOT NULL, PRIMARY KEY (version))", "CREATE TABLE IF NOT EXISTS module_state(module TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at INTEGER NOT NULL, PRIMARY KEY (module, key))", "CREATE TABLE IF NOT EXISTS setting(key TEXT NOT NULL, value TEXT NOT NULL, updated_at INTEGER NOT NULL, PRIMARY KEY (key))", "CREATE TABLE IF NOT EXISTS doc(id TEXT NOT NULL, module TEXT NOT NULL, collection TEXT NOT NULL, title TEXT, source_uri TEXT, content TEXT, meta TEXT, hash TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, deleted_at INTEGER, PRIMARY KEY (module, id))", "CREATE TABLE IF NOT EXISTS chunk(id TEXT NOT NULL, module TEXT NOT NULL, doc_id TEXT NOT NULL, collection TEXT NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL, char_start INTEGER, char_end INTEGER, hash TEXT NOT NULL, created_at INTEGER NOT NULL, published_at INTEGER, PRIMARY KEY (module, id))", "CREATE TABLE IF NOT EXISTS vec(module TEXT NOT NULL, chunk_id TEXT NOT NULL, collection TEXT NOT NULL, model_id TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL, updated_at INTEGER NOT NULL, PRIMARY KEY (module, chunk_id))", "CREATE TABLE IF NOT EXISTS vec_collection(module TEXT NOT NULL, collection TEXT NOT NULL, model_id TEXT, dim INTEGER, chunk_count INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL, PRIMARY KEY (module, collection))", "CREATE INDEX IF NOT EXISTS idx_doc_collection ON doc(module, collection, updated_at DESC)", "CREATE INDEX IF NOT EXISTS idx_doc_hash ON doc(module, hash)", "CREATE INDEX IF NOT EXISTS idx_chunk_doc ON chunk(module, doc_id, ordinal)", "CREATE INDEX IF NOT EXISTS idx_chunk_collection ON chunk(module, collection)", "CREATE INDEX IF NOT EXISTS idx_chunk_hash ON chunk(module, hash)", "CREATE INDEX IF NOT EXISTS idx_vec_collection ON vec(module, collection)", "CREATE INDEX IF NOT EXISTS idx_state_updated ON module_state(module, updated_at DESC)"};
    private static final String[] MIGRATION_2 = {"CREATE TABLE IF NOT EXISTS plugin_state(plugin_id TEXT PRIMARY KEY, state TEXT NOT NULL, version TEXT, installed_at INTEGER, updated_at INTEGER)", "CREATE TABLE IF NOT EXISTS plugin_effect(id INTEGER PRIMARY KEY AUTOINCREMENT, plugin_id TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, created_at INTEGER NOT NULL)", "CREATE INDEX IF NOT EXISTS idx_plugin_effect_plugin ON plugin_effect(plugin_id, kind)", "CREATE INDEX IF NOT EXISTS idx_plugin_state_state ON plugin_state(state)"};
    private static final String[] MIGRATION_3 = {"DELETE FROM plugin_effect WHERE id NOT IN (SELECT MIN(id) FROM plugin_effect GROUP BY plugin_id, kind, target)", "CREATE UNIQUE INDEX IF NOT EXISTS idx_plugin_effect_unique ON plugin_effect(plugin_id, kind, target)"};
    private static final Map<String, Db> LIVE_INSTANCES = new HashMap();

    public static final class LimitException extends RuntimeException {
        public LimitException(String str) {
            super(str);
        }
    }

    public static final class BackupFailedException extends RuntimeException {
        public BackupFailedException(String str, Throwable th) {
            super(str, th);
        }
    }

    public static final class Result {
        public final String[] columns;
        public final List<Object[]> rows;

        Result(String[] strArr, List<Object[]> list) {
            this.columns = strArr;
            this.rows = list;
        }
    }

    private Db(Context context) {
        SQLiteDatabase writableDatabase;
        this.appContext = context.getApplicationContext() != null ? context.getApplicationContext() : context;
        Helper helper = new Helper(this.appContext);
        try {
            writableDatabase = helper.getWritableDatabase();
        } catch (BackupFailedException e) {
            this.upgradeError = e.getMessage();
            Log.e(TAG, "升级前备份失败 → 已中止 schema 升级（schema 未改动）：" + e.getMessage());
            int iFailedOldVersion = helper.failedOldVersion();
            try {
                helper.close();
            } catch (Throwable th) {
            }
            if (iFailedOldVersion <= 0) {
                throw e;
            }
            helper = new Helper(this.appContext, iFailedOldVersion);
            writableDatabase = helper.getWritableDatabase();
        }
        this.helper = helper;
        this.db = writableDatabase;
        warnIfMultipleConnections();
    }

    public synchronized String upgradeError() {
        return this.upgradeError;
    }

    public static synchronized Db create(Context context) {
        try {
            if (context == null) {
                throw new IllegalArgumentException("context 不能为空");
            }
        } catch (Throwable th) {
            throw th;
        }
        return new Db(context);
    }

    private void warnIfMultipleConnections() {
        String strDatabaseFileKey = databaseFileKey();
        if (strDatabaseFileKey == null) {
            return;
        }
        synchronized (LIVE_INSTANCES) {
            Db db = LIVE_INSTANCES.get(strDatabaseFileKey);
            if (db != null && db != this && !db.closed) {
                Log.w(TAG, "同一个库文件被打开了多条连接（WAL 下并发写可能出现 database is locked）：" + strDatabaseFileKey);
            }
            LIVE_INSTANCES.put(strDatabaseFileKey, this);
        }
    }

    private String databaseFileKey() {
        try {
            File databasePath = this.appContext.getDatabasePath(DB_NAME);
            if (databasePath == null) {
                return null;
            }
            return databasePath.getAbsolutePath();
        } catch (Throwable th) {
            return null;
        }
    }

    public File databaseFile() {
        return this.appContext.getDatabasePath(DB_NAME);
    }

    public File backupDir() {
        return DbBackup.backupDir(this.appContext);
    }

    public File[] listBackups() {
        return DbBackup.listBackups(this.appContext);
    }

    public void restoreFromBackup(File file) throws Throwable {
        DbBackup.restoreToLive(this.appContext, file);
    }

    public synchronized int exec(String str, Object[] objArr) {
        if (str != null) {
            if (str.trim().length() != 0) {
                ensureOpen();
                checkSqlLength(str);
                ExecBinding execBindingInlineIntPlaceholders = inlineIntPlaceholders(normalizeSqlWhitespace(str), objArr);
                SQLiteStatement sQLiteStatementCompileStatement = this.db.compileStatement(execBindingInlineIntPlaceholders.sql);
                try {
                    if (execBindingInlineIntPlaceholders.params != null && execBindingInlineIntPlaceholders.params.length > 0) {
                        bind(sQLiteStatementCompileStatement, execBindingInlineIntPlaceholders.params);
                    }
                    sQLiteStatementCompileStatement.execute();
                    closeQuietly(sQLiteStatementCompileStatement);
                    return changes();
                } catch (Throwable th) {
                    closeQuietly(sQLiteStatementCompileStatement);
                    throw th;
                }
            }
        }
        return 0;
    }

    public int exec(String str) {
        return exec(str, null);
    }

    public synchronized Result queryResult(String str, Object[] objArr) {
        return queryResult(str, objArr, 1000);
    }

    public synchronized Result queryResult(String str, Object[] objArr, int i) {
        if (str != null) {
            if (str.trim().length() != 0) {
                ensureOpen();
                checkSqlLength(str);
                String strNormalizeSqlWhitespace = normalizeSqlWhitespace(str);
                if (i > 0) {
                    strNormalizeSqlWhitespace = applyLimitGate(strNormalizeSqlWhitespace, i + 1);
                }
                QueryBinding queryBindingBindQueryParams = bindQueryParams(strNormalizeSqlWhitespace, objArr);
                Cursor cursor = null;
                try {
                    Cursor cursorRawQuery = this.db.rawQuery(queryBindingBindQueryParams.sql, queryBindingBindQueryParams.args);
                    String[] columnNames = cursorRawQuery.getColumnNames();
                    ArrayList arrayList = new ArrayList();
                    while (cursorRawQuery.moveToNext()) {
                        if (i > 0 && arrayList.size() >= i) {
                            throw new LimitException("结果集超过 " + i + " 行");
                        }
                        Object[] objArr2 = new Object[columnNames.length];
                        for (int i2 = 0; i2 < columnNames.length; i2++) {
                            objArr2[i2] = readColumn(cursorRawQuery, i2);
                        }
                        arrayList.add(objArr2);
                    }
                    Result result = new Result(columnNames, arrayList);
                    if (cursorRawQuery != null) {
                        try {
                            cursorRawQuery.close();
                        } catch (Throwable th) {
                        }
                    }
                    return result;
                } catch (Throwable th2) {
                    if (0 != 0) {
                        try {
                            cursor.close();
                        } catch (Throwable th3) {
                        }
                    }
                    throw th2;
                }
            }
        }
        return new Result(new String[0], new ArrayList());
    }

    public synchronized JSONObject query(String str, Object[] objArr) {
        JSONObject jSONObject;
        Result resultQueryResult = queryResult(str, objArr);
        jSONObject = new JSONObject();
        JSONArray jSONArray = new JSONArray();
        for (int i = 0; i < resultQueryResult.columns.length; i++) {
            jSONArray.put(resultQueryResult.columns[i]);
        }
        JSONArray jSONArray2 = new JSONArray();
        for (int i2 = 0; i2 < resultQueryResult.rows.size(); i2++) {
            Object[] objArr2 = resultQueryResult.rows.get(i2);
            JSONObject jSONObject2 = new JSONObject();
            for (int i3 = 0; i3 < objArr2.length; i3++) {
                try {
                    jSONObject2.put(resultQueryResult.columns[i3], jsonValue(objArr2[i3]));
                } catch (Throwable th) {
                }
            }
            jSONArray2.put(jSONObject2);
        }
        try {
            jSONObject.put("columns", jSONArray);
            jSONObject.put("rows", jSONArray2);
        } catch (Throwable th2) {
        }
        return jSONObject;
    }

    public JSONObject query(String str) {
        return query(str, null);
    }

    public synchronized void beginTransaction() {
        ensureOpen();
        if (this.txDepth == 0) {
            this.db.beginTransaction();
        } else {
            this.db.execSQL("SAVEPOINT " + savepointName(this.txDepth));
        }
        this.txDepth++;
    }

    public synchronized void commit() {
        if (this.txDepth <= 0) {
            return;
        }
        ensureOpen();
        int i = this.txDepth;
        if (i > 1) {
            int i2 = i - 1;
            this.db.execSQL("RELEASE SAVEPOINT " + savepointName(i2));
            this.txDepth = i2;
            return;
        }
        try {
            this.db.setTransactionSuccessful();
            e = null;
        } catch (RuntimeException e) {
            e = e;
        }
        try {
            try {
                this.db.endTransaction();
            } catch (RuntimeException e2) {
                if (e == null) {
                    e = e2;
                } else {
                    e.addSuppressed(e2);
                }
            }
            this.txDepth = 0;
            if (e != null) {
                throw e;
            }
        } catch (Throwable th) {
            this.txDepth = 0;
            throw th;
        }
    }

    public synchronized void rollback() {
        if (this.txDepth <= 0) {
            return;
        }
        ensureOpen();
        int i = this.txDepth;
        if (i == 1) {
            try {
                this.db.endTransaction();
                this.txDepth = 0;
                return;
            } catch (Throwable th) {
                this.txDepth = 0;
                throw th;
            }
        }
        int i2 = i - 1;
        String strSavepointName = savepointName(i2);
        this.db.execSQL("ROLLBACK TO SAVEPOINT " + strSavepointName);
        this.db.execSQL("RELEASE SAVEPOINT " + strSavepointName);
        this.txDepth = i2;
    }

    public synchronized void runInTransaction(Runnable runnable) {
        if (runnable == null) {
            return;
        }
        beginTransaction();
        try {
            runnable.run();
            commit();
        } catch (Error e) {
            rollbackQuietly(e);
            throw e;
        } catch (RuntimeException e2) {
            rollbackQuietly(e2);
            throw e2;
        }
    }

    private void rollbackQuietly(Throwable th) {
        try {
            rollback();
        } catch (RuntimeException e) {
            th.addSuppressed(e);
        }
    }

    private static String savepointName(int i) {
        return "wb_sp_" + i;
    }

    public synchronized boolean inTransaction() {
        return this.txDepth > 0;
    }

    public synchronized int schemaVersion() {
        try {
            Result resultQueryResult = queryResult("SELECT MAX(version) AS v FROM schema_version", null);
            if (!resultQueryResult.rows.isEmpty()) {
                Object obj = resultQueryResult.rows.get(0)[0];
                if (obj instanceof Number) {
                    return ((Number) obj).intValue();
                }
            }
            Log.w(TAG, "schema_version 表里没有版本号（库可能是空的或已损坏），按 0 处理");
        } catch (Throwable th) {
            Log.w(TAG, "读取 schema 版本失败（按 0 处理）：" + th.getMessage());
        }
        return 0;
    }

    public synchronized void checkpoint() {
        checkpointOrWarn();
    }

    private boolean checkpointOrWarn() {
        Cursor cursorRawQuery = null;
        try {
            cursorRawQuery = this.db.rawQuery("PRAGMA wal_checkpoint(FULL)", null);
            if (cursorRawQuery != null) {
                cursorRawQuery.close();
            }
            if (cursorRawQuery == null) {
                return true;
            }
            try {
                cursorRawQuery.close();
                return true;
            } catch (Throwable th) {
                return true;
            }
        } catch (Throwable th2) {
            try {
                Log.w(TAG, "WAL checkpoint 失败（WAL 里的数据可能还没落进主库文件）：" + th2.getMessage());
                if (cursorRawQuery != null) {
                    try {
                        return false;
                    } catch (Throwable th3) {
                        return false;
                    }
                }
                return false;
            } finally {
                if (cursorRawQuery != null) {
                    try {
                        cursorRawQuery.close();
                    } catch (Throwable th4) {
                    }
                }
            }
        }
    }

    public synchronized File backupTo(File file, String str) {
        String strTrim;
        File file2;
        try {
            if (file == null) {
                throw new IllegalArgumentException("缺少备份目录");
            }
            if (!file.isDirectory() && !file.mkdirs()) {
                throw new IllegalStateException("建备份目录失败：" + file);
            }
            checkpointOrWarn();
            File fileDatabaseFile = databaseFile();
            if (str == null || str.trim().length() == 0) {
                strTrim = "wb-core.db-" + System.currentTimeMillis();
            } else {
                strTrim = str.trim();
            }
            file2 = new File(file, strTrim);
            if (!copyFile(fileDatabaseFile, file2)) {
                throw new IllegalStateException("复制库文件失败：" + fileDatabaseFile);
            }
            copyFile(new File(fileDatabaseFile.getAbsolutePath() + "-wal"), new File(file2.getAbsolutePath() + "-wal"));
            copyFile(new File(fileDatabaseFile.getAbsolutePath() + "-shm"), new File(file2.getAbsolutePath() + "-shm"));
        } catch (Throwable th) {
            throw th;
        }
        return file2;
    }

    /* JADX WARN: Code duplicated, block: B:23:0x0064 A[Catch: all -> 0x007b, TryCatch #3 {, blocks: (B:3:0x0001, B:5:0x0005, B:9:0x000f, B:16:0x0038, B:21:0x005e, B:23:0x0064, B:24:0x0066, B:32:0x0078, B:20:0x0042, B:15:0x001c, B:17:0x003b, B:25:0x0067, B:27:0x006f, B:28:0x0074, B:10:0x0011, B:12:0x0015), top: B:44:0x0001, inners: #0, #1, #2 }] */
    /* JADX WARN: Code duplicated, block: B:27:0x006f A[Catch: all -> 0x0076, TryCatch #1 {, blocks: (B:25:0x0067, B:27:0x006f, B:28:0x0074), top: B:40:0x0067, outer: #3 }] */
    /* JADX WARN: Code duplicated, block: B:40:0x0067 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    public synchronized void close() {
        String strDatabaseFileKey;
        if (this.closed) {
            Log.w(TAG, "重复关闭数据库连接（已忽略）");
            return;
        }
        this.closed = true;
        try {
            if (this.db != null) {
                this.db.close();
                this.db = null;
                try {
                    this.helper.close();
                } catch (Throwable th) {
                    Log.w(TAG, "关闭数据库 Helper 失败：" + th.getMessage());
                }
                strDatabaseFileKey = databaseFileKey();
                if (strDatabaseFileKey != null) {
                    synchronized (LIVE_INSTANCES) {
                        if (LIVE_INSTANCES.get(strDatabaseFileKey) == this) {
                            LIVE_INSTANCES.remove(strDatabaseFileKey);
                        }
                    }
                }
                return;
            }
            this.db = null;
            this.helper.close();
            strDatabaseFileKey = databaseFileKey();
            if (strDatabaseFileKey != null) {
                synchronized (LIVE_INSTANCES) {
                    if (LIVE_INSTANCES.get(strDatabaseFileKey) == this) {
                        LIVE_INSTANCES.remove(strDatabaseFileKey);
                    }
                }
            }
            return;
        } catch (Throwable th2) {
            Log.w(TAG, "关闭数据库连接失败：" + th2.getMessage());
        }
        throw th;
    }

    private void ensureOpen() {
        if (this.closed || this.db == null) {
            throw new IllegalStateException("数据库已关闭");
        }
    }

    private static void checkSqlLength(String str) {
        if (str != null && str.length() > 65536) {
            throw new IllegalArgumentException("SQL 太长（上限 65536 字符，实际 " + str.length() + "）");
        }
    }

    public static String normalizeSqlWhitespace(String str) {
        int i;
        int i2;
        StringBuilder sb = null;
        if (str == null) {
            return null;
        }
        int length = str.length();
        int iSkipQuoted = 0;
        while (iSkipQuoted < length) {
            char cCharAt = str.charAt(iSkipQuoted);
            if (cCharAt == '\'' || cCharAt == '\"' || cCharAt == '`') {
                iSkipQuoted = skipQuoted(str, iSkipQuoted, cCharAt);
            } else if (cCharAt == '[') {
                int iIndexOf = str.indexOf(93, iSkipQuoted + 1);
                iSkipQuoted = iIndexOf < 0 ? length : iIndexOf + 1;
            } else if (cCharAt == '-' && (i2 = iSkipQuoted + 1) < length && str.charAt(i2) == '-') {
                int iIndexOf2 = str.indexOf(10, iSkipQuoted + 2);
                iSkipQuoted = iIndexOf2 < 0 ? length : iIndexOf2 + 1;
            } else if (cCharAt == '/' && (i = iSkipQuoted + 1) < length && str.charAt(i) == '*') {
                int iIndexOf3 = str.indexOf("*/", iSkipQuoted + 2);
                iSkipQuoted = iIndexOf3 < 0 ? length : iIndexOf3 + 2;
            } else {
                if (needsAsciiSpace(cCharAt)) {
                    if (sb == null) {
                        sb = new StringBuilder(str);
                    }
                    sb.setCharAt(iSkipQuoted, ' ');
                }
                iSkipQuoted++;
            }
        }
        return sb == null ? str : sb.toString();
    }

    private static boolean needsAsciiSpace(char c) {
        if (c == ' ' || c == '\t' || isLineTerminator(c)) {
            return false;
        }
        return Character.isSpaceChar(c) || Character.isWhitespace(c);
    }

    private static boolean isLineTerminator(char c) {
        return c == '\n' || c == '\r' || c == 133 || c == 8232 || c == 8233;
    }

    private static QueryBinding bindQueryParams(String str, Object[] objArr) {
        QueryBinding queryBinding = new QueryBinding();
        queryBinding.sql = str;
        queryBinding.args = null;
        if (objArr == null || objArr.length == 0) {
            return queryBinding;
        }
        SqlScan sqlScanScanSql = scanSql(str);
        if (sqlScanScanSql.placeholders.size() != objArr.length) {
            throw new IllegalArgumentException("查询参数个数(" + objArr.length + ")与占位符个数(" + sqlScanScanSql.placeholders.size() + ")不一致");
        }
        ArrayList arrayList = new ArrayList();
        StringBuilder sb = new StringBuilder(str.length() + 16);
        int i = 0;
        for (int i2 = 0; i2 < objArr.length; i2++) {
            int iIntValue = sqlScanScanSql.placeholders.get(i2).intValue();
            sb.append((CharSequence) str, i, iIntValue);
            Object obj = objArr[i2];
            String strTypedLiteral = typedLiteral(obj);
            if (strTypedLiteral == null) {
                sb.append('?');
                arrayList.add(String.valueOf(obj));
            } else {
                sb.append(strTypedLiteral);
            }
            i = iIntValue + 1;
        }
        sb.append((CharSequence) str, i, str.length());
        queryBinding.sql = sb.toString();
        if (!arrayList.isEmpty()) {
            queryBinding.args = (String[]) arrayList.toArray(new String[arrayList.size()]);
        }
        return queryBinding;
    }

    private static String typedLiteral(Object obj) {
        if (obj == null) {
            return "NULL";
        }
        if (obj instanceof String) {
            return null;
        }
        if (obj instanceof Boolean) {
            return ((Boolean) obj).booleanValue() ? "1" : "0";
        }
        if ((obj instanceof Byte) || (obj instanceof Short) || (obj instanceof Integer) || (obj instanceof Long)) {
            return String.valueOf(((Number) obj).longValue());
        }
        if ((obj instanceof Float) || (obj instanceof Double)) {
            double dDoubleValue = ((Number) obj).doubleValue();
            if (Double.isNaN(dDoubleValue) || Double.isInfinite(dDoubleValue)) {
                throw new IllegalArgumentException("非有限数值不能作为 SQL 参数：" + dDoubleValue);
            }
            return String.valueOf(dDoubleValue);
        }
        if (obj instanceof byte[]) {
            return "X'" + hex((byte[]) obj) + "'";
        }
        return null;
    }

    private static String hex(byte[] bArr) {
        StringBuilder sb = new StringBuilder(bArr.length * 2);
        for (byte b : bArr) {
            int i = b & 255;
            sb.append(Character.forDigit(i >>> 4, 16));
            sb.append(Character.forDigit(i & 15, 16));
        }
        return sb.toString();
    }

    /* JADX WARN: Multi-variable type inference failed */
    private static ExecBinding inlineIntPlaceholders(String str, Object[] objArr) {
        ExecBinding execBinding = new ExecBinding();
        execBinding.sql = str;
        execBinding.params = objArr;
        if (str == null || objArr == null || objArr.length == 0) {
            return execBinding;
        }
        SqlScan sqlScanScanSql = scanSql(str);
        if (sqlScanScanSql.intSlots.isEmpty()) {
            return execBinding;
        }
        HashMap map = new HashMap();
        for (int i = 0; i < sqlScanScanSql.intSlots.size(); i++) {
            int iIntValue = sqlScanScanSql.intSlots.get(i).intValue();
            if (iIntValue < objArr.length) {
                long jIntValueOf = intValueOf(objArr[iIntValue]);
                if (jIntValueOf < 0) {
                    throw new IllegalArgumentException("LIMIT / OFFSET 必须是整数，收到：" + objArr[iIntValue]);
                }
                map.put(Integer.valueOf(iIntValue), String.valueOf(jIntValueOf));
            }
        }
        if (map.isEmpty()) {
            return execBinding;
        }
        StringBuilder sb = new StringBuilder(str.length() + 8);
        ArrayList arrayList = new ArrayList();
        int i2 = 0;
        for (int i3 = 0; i3 < sqlScanScanSql.placeholders.size(); i3++) {
            int iIntValue2 = sqlScanScanSql.placeholders.get(i3).intValue();
            sb.append((CharSequence) str, i2, iIntValue2);
            String str2 = (String) map.get(Integer.valueOf(i3));
            if (str2 == null) {
                sb.append('?');
                if (i3 < objArr.length) {
                    arrayList.add(objArr[i3]);
                }
            } else {
                sb.append(str2);
            }
            i2 = iIntValue2 + 1;
        }
        sb.append((CharSequence) str, i2, str.length());
        execBinding.sql = sb.toString();
        execBinding.params = arrayList.isEmpty() ? null : arrayList.toArray(new Object[arrayList.size()]);
        return execBinding;
    }

    private static long intValueOf(Object obj) {
        if (obj instanceof Boolean) {
            return ((Boolean) obj).booleanValue() ? 1L : 0L;
        }
        if ((obj instanceof Byte) || (obj instanceof Short) || (obj instanceof Integer) || (obj instanceof Long)) {
            return ((Number) obj).longValue();
        }
        if ((obj instanceof Float) || (obj instanceof Double)) {
            double dDoubleValue = ((Number) obj).doubleValue();
            if (Double.isNaN(dDoubleValue) || Double.isInfinite(dDoubleValue) || dDoubleValue != Math.floor(dDoubleValue)) {
                return -1L;
            }
            return (long) dDoubleValue;
        }
        if (!(obj instanceof String)) {
            return -1L;
        }
        try {
            return Long.parseLong(((String) obj).trim());
        } catch (Throwable th) {
            return -1L;
        }
    }

    private static String applyLimitGate(String str, int i) {
        if (!isSelectLike(str)) {
            return str;
        }
        SqlScan sqlScanScanSql = scanSql(str);
        if (sqlScanScanSql.offsetCountStart >= 0 && sqlScanScanSql.offsetCountValue > i) {
            str = str.substring(0, sqlScanScanSql.offsetCountStart) + i + str.substring(sqlScanScanSql.offsetCountEnd);
        }
        if (sqlScanScanSql.limitCountStart >= 0 && sqlScanScanSql.limitCountValue > i) {
            str = str.substring(0, sqlScanScanSql.limitCountStart) + i + str.substring(sqlScanScanSql.limitCountEnd);
        }
        if (sqlScanScanSql.limitPresent || sqlScanScanSql.endsInComment) {
            return str;
        }
        if (sqlScanScanSql.offsetKeywordPos >= 0) {
            return str.substring(0, sqlScanScanSql.offsetKeywordPos) + " LIMIT " + i + " " + str.substring(sqlScanScanSql.offsetKeywordPos);
        }
        String strTrim = str.trim();
        if (strTrim.endsWith(";")) {
            strTrim = strTrim.substring(0, strTrim.length() - 1).trim();
        }
        return strTrim + " LIMIT " + i;
    }

    private static final class QueryBinding {
        String[] args;
        String sql;

        private QueryBinding() {
        }
    }

    private static final class ExecBinding {
        Object[] params;
        String sql;

        private ExecBinding() {
        }
    }

    private static final class SqlScan {
        boolean endsInComment;
        final List<Integer> intSlots;
        int limitCountEnd;
        int limitCountStart;
        long limitCountValue;
        boolean limitPresent;
        int offsetCountEnd;
        int offsetCountStart;
        long offsetCountValue;
        int offsetKeywordPos;
        final List<Integer> placeholders;

        private SqlScan() {
            this.placeholders = new ArrayList();
            this.intSlots = new ArrayList();
            this.limitCountStart = -1;
            this.limitCountEnd = -1;
            this.limitCountValue = -1L;
            this.offsetCountStart = -1;
            this.offsetCountEnd = -1;
            this.offsetCountValue = -1L;
            this.limitPresent = false;
            this.offsetKeywordPos = -1;
            this.endsInComment = false;
        }
    }

    private static SqlScan scanSql(String str) {
        int i;
        int i2;
        SqlScan sqlScan = new SqlScan();
        int length = str.length();
        int iSkipQuoted = 0;
        int i3 = -1;
        int i4 = -1;
        long j = -1;
        int i5 = -1;
        int i6 = -1;
        long j2 = -1;
        int i7 = 0;
        boolean z = false;
        boolean z2 = false;
        boolean z3 = false;
        while (iSkipQuoted < length) {
            char cCharAt = str.charAt(iSkipQuoted);
            if (cCharAt == '\'') {
                iSkipQuoted = skipQuoted(str, iSkipQuoted, '\'');
            } else if (cCharAt == '\"') {
                iSkipQuoted = skipQuoted(str, iSkipQuoted, '\"');
            } else if (cCharAt == '`') {
                iSkipQuoted = skipQuoted(str, iSkipQuoted, '`');
            } else if (cCharAt == '[') {
                int iIndexOf = str.indexOf(93, iSkipQuoted + 1);
                iSkipQuoted = iIndexOf < 0 ? length : iIndexOf + 1;
            } else if (cCharAt == '-' && (i2 = iSkipQuoted + 1) < length && str.charAt(i2) == '-') {
                int iIndexOf2 = str.indexOf(10, iSkipQuoted + 2);
                if (iIndexOf2 < 0) {
                    sqlScan.endsInComment = true;
                    iSkipQuoted = length;
                } else {
                    iSkipQuoted = iIndexOf2 + 1;
                }
            } else if (cCharAt == '/' && (i = iSkipQuoted + 1) < length && str.charAt(i) == '*') {
                int iIndexOf3 = str.indexOf("*/", iSkipQuoted + 2);
                if (iIndexOf3 < 0) {
                    sqlScan.endsInComment = true;
                    iSkipQuoted = length;
                } else {
                    iSkipQuoted = iIndexOf3 + 2;
                }
            } else if (cCharAt == '(') {
                i7++;
                iSkipQuoted++;
            } else if (cCharAt == ')') {
                i7--;
                iSkipQuoted++;
            } else if (cCharAt == ',') {
                if (z) {
                    z = false;
                } else if (z2 && i7 == 0) {
                    z = true;
                    z3 = true;
                    i3 = -1;
                    i4 = -1;
                    j = -1;
                    z2 = false;
                }
                iSkipQuoted++;
            } else if (cCharAt == '?') {
                int size = sqlScan.placeholders.size();
                sqlScan.placeholders.add(Integer.valueOf(iSkipQuoted));
                if (z && i7 == 0) {
                    sqlScan.intSlots.add(Integer.valueOf(size));
                    z2 = true;
                    z = false;
                }
                iSkipQuoted++;
            } else if (isWordChar(cCharAt)) {
                int i8 = iSkipQuoted;
                while (i8 < length && isWordChar(str.charAt(i8))) {
                    i8++;
                }
                String strSubstring = str.substring(iSkipQuoted, i8);
                if (z && i7 == 0 && isDigits(strSubstring)) {
                    if (z3) {
                        j = Long.parseLong(strSubstring);
                        i4 = i8;
                        i3 = iSkipQuoted;
                    } else {
                        j2 = Long.parseLong(strSubstring);
                        i6 = i8;
                        i5 = iSkipQuoted;
                    }
                    iSkipQuoted = i8;
                    z2 = true;
                    z = false;
                } else {
                    if (z) {
                        z = false;
                    }
                    if (i7 == 0 && "LIMIT".equalsIgnoreCase(strSubstring)) {
                        sqlScan.limitPresent = true;
                        iSkipQuoted = i8;
                        z = true;
                        z3 = true;
                        i3 = -1;
                        i4 = -1;
                        j = -1;
                        z2 = false;
                    } else if (i7 != 0 || !"OFFSET".equalsIgnoreCase(strSubstring)) {
                        iSkipQuoted = i8;
                    } else {
                        sqlScan.offsetKeywordPos = iSkipQuoted;
                        iSkipQuoted = i8;
                        z = true;
                        i5 = -1;
                        i6 = -1;
                        j2 = -1;
                        z2 = false;
                        z3 = false;
                    }
                }
            } else {
                if (!Character.isWhitespace(cCharAt)) {
                    z = false;
                }
                iSkipQuoted++;
            }
        }
        if (sqlScan.limitPresent && i3 >= 0) {
            sqlScan.limitCountStart = i3;
            sqlScan.limitCountEnd = i4;
            sqlScan.limitCountValue = j;
        }
        if (sqlScan.offsetKeywordPos >= 0 && i5 >= 0) {
            sqlScan.offsetCountStart = i5;
            sqlScan.offsetCountEnd = i6;
            sqlScan.offsetCountValue = j2;
        }
        return sqlScan;
    }

    private static int skipQuoted(String str, int i, char c) {
        int length = str.length();
        int i2 = i + 1;
        while (i2 < length) {
            if (str.charAt(i2) == c) {
                int i3 = i2 + 1;
                if (i3 >= length || str.charAt(i3) != c) {
                    return i3;
                }
                i2 += 2;
            } else {
                i2++;
            }
        }
        return length;
    }

    private static boolean isWordChar(char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || ((c >= '0' && c <= '9') || c == '_');
    }

    private static boolean isDigits(String str) {
        if (str == null || str.length() == 0) {
            return false;
        }
        for (int i = 0; i < str.length(); i++) {
            char cCharAt = str.charAt(i);
            if (cCharAt < '0' || cCharAt > '9') {
                return false;
            }
        }
        return true;
    }

    private static boolean isSelectLike(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0) {
            return false;
        }
        int i = 0;
        while (i < strTrim.length() && Character.isWhitespace(strTrim.charAt(i))) {
            i++;
        }
        int i2 = i;
        while (i2 < strTrim.length() && isWordChar(strTrim.charAt(i2))) {
            i2++;
        }
        String upperCase = strTrim.substring(i, i2).toUpperCase(Locale.US);
        return "SELECT".equals(upperCase) || "WITH".equals(upperCase);
    }

    private static void bind(SQLiteStatement sQLiteStatement, Object[] objArr) {
        int i = 0;
        while (i < objArr.length) {
            int i2 = i + 1;
            Object obj = objArr[i];
            if (obj == null) {
                sQLiteStatement.bindNull(i2);
            } else if (obj instanceof String) {
                sQLiteStatement.bindString(i2, (String) obj);
            } else if (obj instanceof Integer) {
                sQLiteStatement.bindLong(i2, ((Integer) obj).longValue());
            } else if (obj instanceof Long) {
                sQLiteStatement.bindLong(i2, ((Long) obj).longValue());
            } else if (obj instanceof Short) {
                sQLiteStatement.bindLong(i2, ((Short) obj).shortValue());
            } else if (obj instanceof Byte) {
                sQLiteStatement.bindLong(i2, ((Byte) obj).byteValue());
            } else if (obj instanceof Boolean) {
                sQLiteStatement.bindLong(i2, ((Boolean) obj).booleanValue() ? 1L : 0L);
            } else if (obj instanceof Float) {
                sQLiteStatement.bindDouble(i2, ((Float) obj).doubleValue());
            } else if (obj instanceof Double) {
                sQLiteStatement.bindDouble(i2, ((Double) obj).doubleValue());
            } else if (obj instanceof byte[]) {
                sQLiteStatement.bindBlob(i2, (byte[]) obj);
            } else {
                sQLiteStatement.bindString(i2, String.valueOf(obj));
            }
            i = i2;
        }
    }

    private static Object readColumn(Cursor cursor, int i) {
        switch (cursor.getType(i)) {
            case DeviceStatus.THERMAL_NONE /* 0 */:
                return null;
            case 1:
                return Long.valueOf(cursor.getLong(i));
            case 2:
                return Double.valueOf(cursor.getDouble(i));
            case 3:
            default:
                return cursor.getString(i);
            case 4:
                return cursor.getBlob(i);
        }
    }

    private static Object jsonValue(Object obj) {
        if (obj == null) {
            return JSONObject.NULL;
        }
        return obj instanceof byte[] ? Base64.encodeToString((byte[]) obj, 2) : obj;
    }

    private int changes() {
        int i = 0;
        Cursor cursorRawQuery = null;
        try {
            try {
                cursorRawQuery = this.db.rawQuery("SELECT changes()", null);
                if (cursorRawQuery.moveToFirst()) {
                    i = cursorRawQuery.getInt(0);
                    if (cursorRawQuery != null) {
                        try {
                            cursorRawQuery.close();
                        } catch (Throwable th) {
                        }
                    }
                    return i;
                }
                if (cursorRawQuery != null) {
                    cursorRawQuery.close();
                }
            } catch (Throwable th2) {
                try {
                    Log.w(TAG, "读取受影响行数失败（按 0 处理）：" + th2.getMessage());
                    if (cursorRawQuery != null) {
                        cursorRawQuery.close();
                    }
                } catch (Throwable th3) {
                    if (cursorRawQuery != null) {
                        try {
                            cursorRawQuery.close();
                        } catch (Throwable th4) {
                        }
                    }
                    throw th3;
                }
            }
        } catch (Throwable th5) {
        }
        return i;
    }

    private static void closeQuietly(SQLiteStatement sQLiteStatement) {
        if (sQLiteStatement != null) {
            try {
                sQLiteStatement.close();
            } catch (Throwable th) {
            }
        }
    }

    static boolean copyFile(File file, File file2) {
        FileOutputStream fileOutputStream;
        FileInputStream fileInputStream = null;
        try {
            FileInputStream fileInputStream2 = new FileInputStream(file);
            try {
                fileOutputStream = new FileOutputStream(file2);
                try {
                    byte[] bArr = new byte[65536];
                    while (true) {
                        int i = fileInputStream2.read(bArr);
                        if (i <= 0) {
                            break;
                        }
                        fileOutputStream.write(bArr, 0, i);
                    }
                    fileOutputStream.flush();
                    try {
                        fileInputStream2.close();
                    } catch (Throwable th) {
                    }
                    try {
                        fileOutputStream.close();
                        return true;
                    } catch (Throwable th2) {
                        return true;
                    }
                } catch (Throwable th3) {
                    fileInputStream = fileInputStream2;
                    if (fileInputStream != null) {
                        try {
                            fileInputStream.close();
                        } catch (Throwable th4) {
                        }
                    }
                    if (fileOutputStream != null) {
                        try {
                            fileOutputStream.close();
                        } catch (Throwable th5) {
                        }
                    }
                    return false;
                }
            } catch (Throwable th6) {
                fileOutputStream = null;
            }
        } catch (Throwable th7) {
            fileOutputStream = null;
        }
    }

    private static final class Helper extends SQLiteOpenHelper {
        private final Context appContext;
        private int failedOldVersion;
        private final int targetVersion;

        Helper(Context context) {
            this(context, 4);
        }

        Helper(Context context, int i) {
            super(context, Db.DB_NAME, (SQLiteDatabase.CursorFactory) null, i);
            this.failedOldVersion = 0;
            this.targetVersion = i;
            if (context == null) {
                context = null;
            } else if (context.getApplicationContext() != null) {
                context = context.getApplicationContext();
            }
            this.appContext = context;
            try {
                setWriteAheadLoggingEnabled(true);
            } catch (Throwable th) {
            }
        }

        int failedOldVersion() {
            return this.failedOldVersion;
        }

        @Override // android.database.sqlite.SQLiteOpenHelper
        public void onConfigure(SQLiteDatabase sQLiteDatabase) {
            super.onConfigure(sQLiteDatabase);
            try {
                sQLiteDatabase.setForeignKeyConstraintsEnabled(true);
            } catch (Throwable th) {
            }
        }

        @Override // android.database.sqlite.SQLiteOpenHelper
        public void onCreate(SQLiteDatabase sQLiteDatabase) {
            migrate(sQLiteDatabase, 0);
        }

        @Override // android.database.sqlite.SQLiteOpenHelper
        public void onUpgrade(SQLiteDatabase sQLiteDatabase, int i, int i2) {
            this.failedOldVersion = i;
            backupOrAbort(sQLiteDatabase, i, i2);
            migrate(sQLiteDatabase, i);
        }

        @Override // android.database.sqlite.SQLiteOpenHelper
        public void onDowngrade(SQLiteDatabase sQLiteDatabase, int i, int i2) {
            this.failedOldVersion = i;
            backupOrAbort(sQLiteDatabase, i, i2);
            writeSchemaVersion(sQLiteDatabase, this.targetVersion);
        }

        private void backupOrAbort(SQLiteDatabase sQLiteDatabase, int i, int i2) {
            if (this.appContext == null) {
                throw new BackupFailedException("升级前备份失败：没有 Context，无法定位库文件（已中止 schema 变更）", null);
            }
            try {
                DbBackup.backupBeforeUpgrade(this.appContext, sQLiteDatabase, i, i2);
            } catch (Throwable th) {
                Log.e(Db.TAG, "升级前备份失败 → 已中止 schema 升级（schema 未改动）：" + th);
                throw new BackupFailedException("升级前备份失败，已中止 schema 升级（v" + i + "→v" + i2 + "）：" + th.getMessage(), th);
            }
        }

        private void migrate(SQLiteDatabase sQLiteDatabase, int i) {
            sQLiteDatabase.beginTransaction();
            while (true) {
                i++;
                if (i <= 4) {
                    try {
                        applyMigration(sQLiteDatabase, i);
                    } catch (Throwable th) {
                        sQLiteDatabase.endTransaction();
                        throw th;
                    }
                } else {
                    sQLiteDatabase.setTransactionSuccessful();
                    sQLiteDatabase.endTransaction();
                    return;
                }
                sQLiteDatabase.endTransaction();
                throw th;
            }
        }

        private void applyMigration(SQLiteDatabase sQLiteDatabase, int i) {
            int i2 = 0;
            if (i == 1) {
                while (i2 < Db.MIGRATION_1.length) {
                    sQLiteDatabase.execSQL(Db.MIGRATION_1[i2]);
                    i2++;
                }
            } else if (i == 2) {
                while (i2 < Db.MIGRATION_2.length) {
                    sQLiteDatabase.execSQL(Db.MIGRATION_2[i2]);
                    i2++;
                }
            } else if (i == 3) {
                while (i2 < Db.MIGRATION_3.length) {
                    sQLiteDatabase.execSQL(Db.MIGRATION_3[i2]);
                    i2++;
                }
            } else if (i == 4) {
                applyChunkPublishedAt(sQLiteDatabase);
            }
            writeSchemaVersion(sQLiteDatabase, i);
        }

        private void applyChunkPublishedAt(SQLiteDatabase sQLiteDatabase) {
            if (!hasColumn(sQLiteDatabase, EffectJournal.KIND_CHUNK, "published_at")) {
                sQLiteDatabase.execSQL(Db.MIGRATION_4_ADD_COLUMN);
            }
            sQLiteDatabase.execSQL(Db.MIGRATION_4_INDEX);
        }

        private static boolean hasColumn(SQLiteDatabase sQLiteDatabase, String str, String str2) {
            if (sQLiteDatabase == null || str == null || str2 == null) {
                return false;
            }
            Cursor cursor = null;
            try {
                Cursor cursorRawQuery = sQLiteDatabase.rawQuery("PRAGMA table_info(" + str + ")", null);
                if (cursorRawQuery == null) {
                    if (cursorRawQuery != null) {
                        try {
                            cursorRawQuery.close();
                        } catch (Throwable th) {
                        }
                    }
                    return false;
                }
                while (cursorRawQuery.moveToNext()) {
                    String string = cursorRawQuery.getString(1);
                    if (string != null && string.equalsIgnoreCase(str2)) {
                        if (cursorRawQuery != null) {
                            try {
                                cursorRawQuery.close();
                            } catch (Throwable th2) {
                            }
                        }
                        return true;
                    }
                }
                if (cursorRawQuery != null) {
                    try {
                        cursorRawQuery.close();
                    } catch (Throwable th3) {
                    }
                }
                return false;
            } catch (Throwable th4) {
                if (0 != 0) {
                    try {
                        cursor.close();
                    } catch (Throwable th5) {
                    }
                }
                return false;
            }
        }

        private void writeSchemaVersion(SQLiteDatabase sQLiteDatabase, int i) {
            sQLiteDatabase.execSQL("INSERT OR REPLACE INTO schema_version(version, applied_at) VALUES(?,?)", new Object[]{Integer.valueOf(i), Long.valueOf(System.currentTimeMillis())});
            try {
                sQLiteDatabase.execSQL("PRAGMA user_version = " + i);
            } catch (Throwable th) {
            }
        }
    }
}
