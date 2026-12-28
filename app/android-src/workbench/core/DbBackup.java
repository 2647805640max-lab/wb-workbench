package com.local.workbench.core;

import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.util.Log;
import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class DbBackup {
    public static final String BACKUP_DIR_NAME = "backups";
    public static final String BACKUP_SUFFIX = ".bak";
    public static final int KEEP_BACKUPS = 5;
    public static final String META_SUFFIX = ".meta";
    public static final String TAG = "WB-DbBackup";

    private DbBackup() {
    }

    public static File backupDir(Context context) {
        if (context == null) {
            throw new IllegalArgumentException("context 不能为空");
        }
        File parentFile = context.getDatabasePath(Db.DB_NAME).getParentFile();
        if (parentFile == null) {
            parentFile = context.getFilesDir();
        }
        return new File(parentFile, BACKUP_DIR_NAME);
    }

    public static File[] listBackups(Context context) {
        File[] fileArrListFiles = backupDir(context).listFiles();
        if (fileArrListFiles == null) {
            return new File[0];
        }
        ArrayList arrayList = new ArrayList();
        for (int i = 0; i < fileArrListFiles.length; i++) {
            if (fileArrListFiles[i].isFile() && fileArrListFiles[i].getName().endsWith(BACKUP_SUFFIX)) {
                arrayList.add(fileArrListFiles[i]);
            }
        }
        Collections.sort(arrayList, new Comparator<File>() { // from class: com.local.workbench.core.DbBackup.1
            @Override // java.util.Comparator
            public int compare(File file, File file2) {
                return file2.getName().compareTo(file.getName());
            }
        });
        return (File[]) arrayList.toArray(new File[arrayList.size()]);
    }

    public static File backupBeforeUpgrade(Context context, int i, int i2) throws IOException {
        return backupBeforeUpgrade(context, null, i, i2);
    }

    public static File backupBeforeUpgrade(Context context, SQLiteDatabase sQLiteDatabase, int i, int i2) throws IOException {
        if (context != null) {
            File databasePath = context.getDatabasePath(Db.DB_NAME);
            if (databasePath == null || !databasePath.exists()) {
                Log.w(TAG, "库文件还不存在（" + databasePath + "），没有数据可备份，跳过备份");
                return null;
            }
            long length = databasePath.length();
            File fileBackupDir = backupDir(context);
            if (!fileBackupDir.isDirectory() && !fileBackupDir.mkdirs() && !fileBackupDir.isDirectory()) {
                throw new IOException("建备份目录失败：" + fileBackupDir);
            }
            String strTimestamp = timestamp();
            File file = new File(fileBackupDir, "wb-core.db.v" + i + "-v" + i2 + "-" + strTimestamp + BACKUP_SUFFIX);
            int i3 = 1;
            while (file.exists()) {
                file = new File(fileBackupDir, "wb-core.db.v" + i + "-v" + i2 + "-" + strTimestamp + "-" + i3 + BACKUP_SUFFIX);
                i3++;
            }
            checkpointQuietly(sQLiteDatabase);
            if (!Db.copyFile(databasePath, file)) {
                deleteQuietly(file);
                throw new IOException("复制库文件失败：" + databasePath);
            }
            if (file.length() != length) {
                long length2 = file.length();
                deleteQuietly(file);
                throw new IOException("备份大小与源文件不一致（源=" + length + " 备份=" + length2 + "）：" + databasePath);
            }
            copySidecar(databasePath, file, "-wal");
            writeMeta(file, databasePath, i, i2, strTimestamp);
            prune(context);
            Log.i(TAG, "升级前备份完成：路径=" + file.getAbsolutePath() + " 时间=" + strTimestamp + " 版本=v" + i + "→v" + i2 + " 大小=" + length);
            return file;
        }
        throw new IOException("context 不能为空");
    }

    private static void checkpointQuietly(SQLiteDatabase sQLiteDatabase) {
        if (sQLiteDatabase == null) {
            return;
        }
        try {
            Cursor cursorRawQuery = sQLiteDatabase.rawQuery("PRAGMA wal_checkpoint(FULL)", null);
            if (cursorRawQuery != null) {
                try {
                    if (cursorRawQuery.moveToFirst()) {
                        long j = cursorRawQuery.getLong(0);
                        if (j != 0) {
                            Log.w(TAG, "WAL checkpoint 未完成（busy=" + j + "），备份会连 -wal 一起复制");
                        }
                    }
                } finally {
                    cursorRawQuery.close();
                }
            }
        } catch (Throwable th) {
            Log.w(TAG, "备份前 WAL checkpoint 失败（不影响备份，-wal 会一并复制）：" + th.getMessage());
        }
    }

    private static void copySidecar(File file, File file2, String str) throws IOException {
        File file3 = new File(file.getAbsolutePath() + str);
        if (file3.exists()) {
            File file4 = new File(file2.getAbsolutePath() + str);
            for (int i = 0; i < 2; i++) {
                long length = file3.length();
                if (!Db.copyFile(file3, file4)) {
                    deleteQuietly(file4);
                    throw new IOException("复制边车文件失败：" + file3);
                }
                long length2 = file3.length();
                if (length2 == length && file4.length() == length) {
                    return;
                }
                Log.w(TAG, "复制 " + str + " 期间源文件长度变了（" + length + "→" + length2 + "），重试一次");
                deleteQuietly(file4);
            }
            throw new IOException("复制边车文件时它一直在变（" + file3 + "），无法得到一致的备份");
        }
    }

    private static void writeMeta(File file, File file2, int i, int i2, String str) {
        File file3 = new File(file.getAbsolutePath() + META_SUFFIX);
        StringBuilder sb = new StringBuilder();
        sb.append("time=").append(str).append('\n');
        sb.append("from=v").append(i).append('\n');
        sb.append("to=v").append(i2).append('\n');
        sb.append("source=").append(file2.getAbsolutePath()).append('\n');
        sb.append("size=").append(file2.length()).append('\n');
        sb.append("sha256=").append(sha256Quietly(file2)).append('\n');
        FileOutputStream fileOutputStream = null;
        try {
            FileOutputStream fileOutputStream2 = new FileOutputStream(file3);
            try {
                fileOutputStream2.write(sb.toString().getBytes("UTF-8"));
                fileOutputStream2.flush();
                closeQuietly(fileOutputStream2);
            } catch (Throwable th) {
                th = th;
                fileOutputStream = fileOutputStream2;
                try {
                    Log.w(TAG, "写备份元信息失败（不影响备份本体）：" + th);
                } finally {
                    closeQuietly(fileOutputStream);
                }
            }
        } catch (Throwable th2) {
            th = th2;
        }
    }

    static void prune(Context context) {
        File[] fileArrListBackups = listBackups(context);
        for (int i = 5; i < fileArrListBackups.length; i++) {
            File file = fileArrListBackups[i];
            deleteQuietly(new File(file.getAbsolutePath() + META_SUFFIX));
            deleteQuietly(new File(file.getAbsolutePath() + "-wal"));
            deleteQuietly(new File(file.getAbsolutePath() + "-shm"));
            deleteQuietly(file);
            Log.i(TAG, "清理旧备份：" + file.getName());
        }
    }

    static String timestamp() {
        return new SimpleDateFormat("yyyyMMdd-HHmmss-SSS", Locale.US).format(new Date());
    }

    public static void restoreToLive(Context context, File file) throws Throwable {
        if (context == null) {
            throw new IOException("context 不能为空");
        }
        if (file == null || !file.exists() || file.length() <= 0) {
            throw new IOException("备份文件不存在或为空：" + file);
        }
        verifyBackup(file);
        File databasePath = context.getDatabasePath(Db.DB_NAME);
        File parentFile = databasePath.getParentFile();
        if (parentFile != null && !parentFile.isDirectory() && !parentFile.mkdirs() && !parentFile.isDirectory()) {
            throw new IOException("建库目录失败：" + parentFile);
        }
        deleteQuietly(new File(databasePath.getAbsolutePath() + "-wal"));
        deleteQuietly(new File(databasePath.getAbsolutePath() + "-shm"));
        if (!Db.copyFile(file, databasePath)) {
            throw new IOException("回滚失败：备份拷不回原位：" + file);
        }
        File file2 = new File(file.getAbsolutePath() + "-wal");
        if (file2.exists() && file2.length() > 0 && !Db.copyFile(file2, new File(databasePath.getAbsolutePath() + "-wal"))) {
            throw new IOException("回滚失败：备份 WAL 拷不回原位：" + file2);
        }
        Log.i(TAG, "已回滚到备份：" + file.getAbsolutePath() + " → " + databasePath.getAbsolutePath() + "（大小=" + databasePath.length() + "）");
    }

    private static void verifyBackup(File file) throws Throwable {
        String strMetaValue = metaValue(readTextQuietly(new File(file.getAbsolutePath() + META_SUFFIX)), "sha256");
        if (strMetaValue == null || strMetaValue.length() == 0) {
            throw new IOException("备份缺少 sha256 元信息，拒绝恢复：" + file);
        }
        String strSha256Quietly = sha256Quietly(file);
        if (strSha256Quietly == null || strSha256Quietly.length() == 0 || !strSha256Quietly.equalsIgnoreCase(strMetaValue)) {
            throw new IOException("备份 sha256 校验不通过，拒绝恢复：" + file);
        }
        checkIntegrity(file);
    }

    private static String metaValue(String str, String str2) {
        if (str == null) {
            return null;
        }
        for (String str3 : str.split("\n")) {
            String strTrim = str3.trim();
            int iIndexOf = strTrim.indexOf(61);
            if (iIndexOf > 0 && strTrim.substring(0, iIndexOf).trim().equalsIgnoreCase(str2)) {
                return strTrim.substring(iIndexOf + 1).trim();
            }
        }
        return null;
    }

    /* JADX WARN: Code duplicated, block: B:55:0x00c1 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    private static void checkIntegrity(File file) throws Throwable {
        SQLiteDatabase sQLiteDatabase;
        Throwable th;
        SQLiteDatabase sQLiteDatabase2 = null;
        try {
            try {
                try {
                    sQLiteDatabase = (SQLiteDatabase) SQLiteDatabase.class.getMethod("openDatabase", String.class, SQLiteDatabase.CursorFactory.class, Integer.TYPE).invoke(null, file.getAbsolutePath(), null, 1);
                    try {
                        Cursor cursorRawQuery = sQLiteDatabase.rawQuery("PRAGMA integrity_check", null);
                        boolean zEqualsIgnoreCase = false;
                        if (cursorRawQuery != null) {
                            try {
                                if (cursorRawQuery.moveToFirst()) {
                                    String string = cursorRawQuery.getString(0);
                                    zEqualsIgnoreCase = "ok".equalsIgnoreCase(string == null ? "" : string.trim());
                                }
                            } catch (Throwable th2) {
                                if (cursorRawQuery != null) {
                                    cursorRawQuery.close();
                                }
                                throw th2;
                            }
                        }
                        if (cursorRawQuery != null) {
                            cursorRawQuery.close();
                        }
                        if (!zEqualsIgnoreCase) {
                            throw new IOException("备份 integrity_check 未通过，拒绝恢复：" + file);
                        }
                        if (sQLiteDatabase != null) {
                            sQLiteDatabase.close();
                        }
                    } catch (IOException e) {
                    } catch (NoSuchMethodException e2) {
                        sQLiteDatabase2 = sQLiteDatabase;
                        checkSqliteHeader(file);
                        if (sQLiteDatabase2 == null) {
                        } else {
                            sQLiteDatabase2.close();
                        }
                    } catch (Throwable th3) {
                        th = th3;
                        try {
                            throw new IOException("备份无法做完整性检查，拒绝恢复：" + file + "（" + th + "）", th);
                        } catch (Throwable th4) {
                            th = th4;
                            if (sQLiteDatabase != null) {
                                try {
                                    sQLiteDatabase.close();
                                } catch (Throwable th5) {
                                }
                            }
                            throw th;
                        }
                    }
                } catch (Throwable th6) {
                    th = th6;
                    sQLiteDatabase = null;
                    if (sQLiteDatabase != null) {
                        sQLiteDatabase.close();
                    }
                    throw th;
                }
            } catch (IOException e3) {
                throw e3;
            } catch (NoSuchMethodException e4) {
            } catch (Throwable th7) {
                sQLiteDatabase = null;
                th = th7;
            }
        } catch (Throwable th8) {
        }
    }

    private static void checkSqliteHeader(File file) throws Throwable {
        FileInputStream fileInputStream;
        Throwable th;
        FileInputStream fileInputStream2 = null;
        try {
            fileInputStream = new FileInputStream(file);
            try {
                byte[] bArr = new byte[16];
                int i = 0;
                while (i < 16) {
                    int i2 = fileInputStream.read(bArr, i, 16 - i);
                    if (i2 <= 0) {
                        break;
                    } else {
                        i += i2;
                    }
                }
                if (!"SQLite format 3\u0000".equals(i == 16 ? new String(bArr, "US-ASCII") : "")) {
                    throw new IOException("备份不是有效的 SQLite 文件，拒绝恢复：" + file);
                }
                closeQuietly(fileInputStream);
            } catch (IOException e) {
                e = e;
                fileInputStream2 = fileInputStream;
                try {
                    throw e;
                } catch (Throwable th2) {
                    th = th2;
                    fileInputStream = fileInputStream2;
                    closeQuietly(fileInputStream);
                    throw th;
                }
            } catch (Throwable th3) {
                th = th3;
                try {
                    throw new IOException("读取备份文件头失败，拒绝恢复：" + file, th);
                } catch (Throwable th4) {
                    th = th4;
                    closeQuietly(fileInputStream);
                    throw th;
                }
            }
        } catch (IOException e2) {
            e = e2;
        } catch (Throwable th5) {
            fileInputStream = null;
            th = th5;
        }
    }

    private static String readTextQuietly(File file) {
        FileInputStream fileInputStream;
        try {
            fileInputStream = new FileInputStream(file);
            try {
                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
                while (true) {
                    int i = fileInputStream.read(bArr);
                    if (i <= 0) {
                        String string = byteArrayOutputStream.toString("UTF-8");
                        closeQuietly(fileInputStream);
                        return string;
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
            } catch (Throwable th) {
                closeQuietly(fileInputStream);
                return null;
            }
        } catch (Throwable th2) {
            fileInputStream = null;
        }
    }

    static String sha256Quietly(File file) {
        int i;
        FileInputStream fileInputStream = null;
        try {
            MessageDigest messageDigest = MessageDigest.getInstance("SHA-256");
            FileInputStream fileInputStream2 = new FileInputStream(file);
            try {
                byte[] bArr = new byte[65536];
                while (true) {
                    int i2 = fileInputStream2.read(bArr);
                    if (i2 <= 0) {
                        break;
                    }
                    messageDigest.update(bArr, 0, i2);
                }
                byte[] bArrDigest = messageDigest.digest();
                StringBuilder sb = new StringBuilder(bArrDigest.length * 2);
                for (i = 0; i < bArrDigest.length; i++) {
                    sb.append(Character.forDigit((bArrDigest[i] >>> 4) & 15, 16));
                    sb.append(Character.forDigit(bArrDigest[i] & 15, 16));
                }
                String string = sb.toString();
                closeQuietly(fileInputStream2);
                return string;
            } catch (Throwable th) {
                th = th;
                fileInputStream = fileInputStream2;
                try {
                    Log.w(TAG, "算 sha256 失败：" + th);
                    return "";
                } finally {
                    closeQuietly(fileInputStream);
                }
            }
        } catch (Throwable th2) {
            th = th2;
        }
    }

    private static void deleteQuietly(File file) {
        if (file == null) {
            return;
        }
        try {
            if (file.exists()) {
                file.delete();
            }
        } catch (Throwable th) {
        }
    }

    private static void closeQuietly(Closeable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (Throwable th) {
        }
    }
}
