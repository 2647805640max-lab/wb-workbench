package com.local.workbench.core;

import android.content.Context;
import com.local.workbench.pipeline.AnswerCache;
import com.local.workbench.pipeline.RetrievalService;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.UnsupportedEncodingException;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Vault {
    public static final int MAX_DEPTH = 8;
    public static final int MAX_ENTRIES = 2000;
    public static final int MAX_FILE_BYTES = 1048576;
    public static final String[] TEXT_EXTENSIONS = {".md", ".markdown", ".txt"};
    private final Context appContext;
    private final List<File> roots = new ArrayList();

    public static final class VaultError extends RuntimeException {
        public final String code;

        public VaultError(String str, String str2) {
            super(str2);
            this.code = str;
        }
    }

    public Vault(Context context) {
        File externalFilesDir;
        this.appContext = context == null ? null : context.getApplicationContext();
        addRoot(new File(RetrievalService.DEFAULT_ROOT));
        try {
            if (this.appContext == null || (externalFilesDir = this.appContext.getExternalFilesDir(null)) == null) {
                return;
            }
            addRoot(new File(externalFilesDir, "notes"));
        } catch (Throwable th) {
        }
    }

    public Vault(Context context, File[] fileArr) {
        this.appContext = context == null ? null : context.getApplicationContext();
        if (fileArr != null) {
            for (File file : fileArr) {
                addRoot(file);
            }
        }
    }

    private void addRoot(File file) {
        if (file == null) {
            return;
        }
        try {
            file.mkdirs();
        } catch (Throwable th) {
        }
        if (file.isDirectory()) {
            try {
                this.roots.add(file.getAbsoluteFile());
            } catch (Throwable th2) {
            }
        }
    }

    public List<String> rootPaths() {
        ArrayList arrayList = new ArrayList();
        for (int i = 0; i < this.roots.size(); i++) {
            arrayList.add(this.roots.get(i).getAbsolutePath());
        }
        return arrayList;
    }

    public int rootCount() {
        return this.roots.size();
    }

    public static final class Resolved {
        public final File file;
        public final String relative;
        public final String root;

        Resolved(File file, String str, String str2) {
            this.file = file;
            this.relative = str;
            this.root = str2;
        }
    }

    public Resolved resolve(String str, boolean z) {
        String strTrim = str == null ? "" : str.trim();
        if (strTrim.length() == 0) {
            throw new VaultError("E_INVALID", "缺少 path");
        }
        if (strTrim.indexOf(0) >= 0) {
            throw new VaultError("E_INVALID", "path 含非法字符");
        }
        if (strTrim.contains("..")) {
            throw new VaultError("E_FS_FORBIDDEN", "路径里不允许出现 ..");
        }
        if (strTrim.startsWith("/")) {
            for (int i = 0; i < this.roots.size(); i++) {
                File file = this.roots.get(i);
                String strRelativize = relativize(file, new File(strTrim));
                if (strRelativize != null) {
                    return canonicalize(new File(file, strRelativize), strTrim, z);
                }
            }
            throw new VaultError("E_FS_FORBIDDEN", "路径不在允许的目录内：" + strTrim);
        }
        for (int i2 = 0; i2 < this.roots.size(); i2++) {
            File file2 = new File(this.roots.get(i2), strTrim);
            if (file2.exists()) {
                return canonicalize(file2, strTrim, z);
            }
        }
        if (this.roots.isEmpty()) {
            throw new VaultError("E_FS_NOT_FOUND", "没有任何可用的根目录");
        }
        return canonicalize(new File(this.roots.get(0), strTrim), strTrim, z);
    }

    private Resolved canonicalize(File file, String str, boolean z) {
        String strRelativize;
        File file2;
        try {
            File canonicalFile = file.getCanonicalFile();
            int i = 0;
            while (true) {
                if (i >= this.roots.size()) {
                    strRelativize = null;
                    file2 = null;
                    break;
                }
                strRelativize = relativize(this.roots.get(i), canonicalFile);
                if (strRelativize == null) {
                    i++;
                } else {
                    file2 = this.roots.get(i);
                    break;
                }
            }
            if (file2 == null) {
                throw new VaultError("E_FS_FORBIDDEN", "路径越出允许的目录：" + str);
            }
            if (z && canonicalFile.isDirectory()) {
                throw new VaultError("E_FS_FORBIDDEN", "不能把目录当文件写：" + str);
            }
            return new Resolved(canonicalFile, strRelativize, file2.getAbsolutePath());
        } catch (Throwable th) {
            throw new VaultError("E_FS_FORBIDDEN", "路径无法规范化：" + str);
        }
    }

    private File revalidate(Resolved resolved) {
        try {
            File canonicalFile = resolved.file.getCanonicalFile();
            if (!canonicalFile.getPath().equals(resolved.file.getPath())) {
                throw new VaultError("E_FS_FORBIDDEN", "路径在校验之后发生了变化");
            }
            for (int i = 0; i < this.roots.size(); i++) {
                if (relativize(this.roots.get(i), canonicalFile) != null) {
                    return canonicalFile;
                }
            }
            throw new VaultError("E_FS_FORBIDDEN", "路径越出允许的目录");
        } catch (Throwable th) {
            throw new VaultError("E_FS_FORBIDDEN", "路径无法规范化");
        }
    }

    private static String relativize(File file, File file2) {
        try {
            String canonicalPath = file.getCanonicalPath();
            String canonicalPath2 = file2.getCanonicalPath();
            if (canonicalPath2.equals(canonicalPath)) {
                return "";
            }
            if (canonicalPath2.startsWith(canonicalPath + File.separator)) {
                return canonicalPath2.substring(canonicalPath.length() + 1).replace(File.separatorChar, '/');
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    private boolean insideAnyRoot(File file) {
        try {
            File canonicalFile = file.getCanonicalFile();
            for (int i = 0; i < this.roots.size(); i++) {
                if (relativize(this.roots.get(i), canonicalFile) != null) {
                    return true;
                }
            }
            return false;
        } catch (Throwable th) {
            return false;
        }
    }

    private boolean isRoot(File file) {
        try {
            File canonicalFile = file.getCanonicalFile();
            for (int i = 0; i < this.roots.size(); i++) {
                if (canonicalFile.getCanonicalFile().equals(this.roots.get(i).getCanonicalFile())) {
                    return true;
                }
            }
        } catch (Throwable th) {
        }
        return false;
    }

    public static boolean isTextFile(String str) {
        String lowerCase = str == null ? "" : str.toLowerCase(Locale.US);
        for (int i = 0; i < TEXT_EXTENSIONS.length; i++) {
            if (lowerCase.endsWith(TEXT_EXTENSIONS[i])) {
                return true;
            }
        }
        return false;
    }

    public List<Map<String, Object>> list(String str, boolean z) {
        if (str == null || str.trim().length() == 0) {
            str = ".";
        }
        File fileRevalidate = revalidate(resolve(str, false));
        if (!fileRevalidate.isDirectory() && (fileRevalidate = fileRevalidate.getParentFile()) == null) {
            throw new VaultError("E_FS_INVALID", "这个路径不能列目录");
        }
        ArrayList arrayList = new ArrayList();
        collect(fileRevalidate, "", arrayList, z ? 8 : 1);
        return arrayList;
    }

    private void collect(File file, String str, List<Map<String, Object>> list, int i) {
        File[] fileArrListFiles;
        if (i <= 0 || list.size() >= 2000 || (fileArrListFiles = file.listFiles()) == null) {
            return;
        }
        Arrays.sort(fileArrListFiles);
        for (int i2 = 0; i2 < fileArrListFiles.length && list.size() < 2000; i2++) {
            File file2 = fileArrListFiles[i2];
            if (!file2.getName().startsWith(".") && insideAnyRoot(file2)) {
                String name = str.length() == 0 ? file2.getName() : str + "/" + file2.getName();
                LinkedHashMap linkedHashMap = new LinkedHashMap();
                boolean zIsDirectory = file2.isDirectory();
                linkedHashMap.put("name", file2.getName());
                linkedHashMap.put("path", name);
                linkedHashMap.put("type", zIsDirectory ? "dir" : "file");
                linkedHashMap.put("size", Long.valueOf(zIsDirectory ? 0L : file2.length()));
                linkedHashMap.put("mtime", Long.valueOf(file2.lastModified()));
                if (!zIsDirectory) {
                    String lowerCase = file2.getName().toLowerCase(Locale.US);
                    int iLastIndexOf = lowerCase.lastIndexOf(46);
                    linkedHashMap.put("ext", iLastIndexOf >= 0 ? lowerCase.substring(iLastIndexOf + 1) : "");
                    linkedHashMap.put("text", Boolean.valueOf(isTextFile(file2.getName())));
                }
                list.add(linkedHashMap);
                if (zIsDirectory) {
                    collect(file2, name, list, i - 1);
                }
            }
        }
    }

    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r1v10, types: [java.lang.Throwable] */
    /* JADX WARN: Type inference failed for: r8v14, types: [java.lang.Throwable] */
    public String read(String str) throws Throwable {
        FileInputStream fileInputStream;
        VaultError e;
        File fileRevalidate = revalidate(resolve(str, false));
        if (!fileRevalidate.isFile()) {
            throw new VaultError("E_FS_INVALID", "这不是一个文件：" + str);
        }
        if (!isTextFile(fileRevalidate.getName())) {
            throw new VaultError("E_FS_FORBIDDEN", "只能读文本文件：" + fileRevalidate.getName());
        }
        if (fileRevalidate.length() > 1048576) {
            throw new VaultError("E_FS_LIMIT", "文件太大：" + fileRevalidate.getName());
        }
        FileInputStream fileInputStream2 = null;
        Object[] objArr = 0;
        try {
            fileInputStream = new FileInputStream(fileRevalidate);
            try {
                ByteArrayOutputStreamHolder byteArrayOutputStreamHolder = new ByteArrayOutputStreamHolder();
                byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
                do {
                    int i = fileInputStream.read(bArr);
                    if (i > 0) {
                        byteArrayOutputStreamHolder.write(bArr, i);
                    } else {
                        String strText = byteArrayOutputStreamHolder.text();
                        close(fileInputStream);
                        return strText;
                    }
                } while (byteArrayOutputStreamHolder.size() <= 1048576);
                throw new VaultError("E_FS_LIMIT", "文件太大：" + fileRevalidate.getName());
            } catch (VaultError e2) {
                e = e2;
                try {
                    throw e;
                } catch (Throwable th) {
                    th = th;
                    fileInputStream2 = fileInputStream;
                    close(fileInputStream2);
                    throw th;
                }
            } catch (Throwable th2) {
                fileInputStream2 = fileInputStream;
                try {
                    throw new VaultError("E_FS_IO", "读取失败：" + fileRevalidate.getName());
                } catch (Throwable th3) {
                    th = th3;
                    close(fileInputStream2);
                    throw th;
                }
            }
        } catch (VaultError e3) {
            fileInputStream = null;
            e = e3;
        } catch (Throwable th4) {
        }
    }

    public int write(String str, String str2) {
        Resolved resolvedResolve = resolve(str, true);
        File fileRevalidate = revalidate(resolvedResolve);
        if (!isTextFile(fileRevalidate.getName())) {
            throw new VaultError("E_FS_FORBIDDEN", "只能写文本文件：" + fileRevalidate.getName());
        }
        if (str2 == null) {
            str2 = "";
        }
        byte[] bytes = str2.getBytes(Charset.forName("UTF-8"));
        if (bytes.length > 1048576) {
            throw new VaultError("E_FS_LIMIT", "内容太大（上限 1 MB）");
        }
        File parentFile = fileRevalidate.getParentFile();
        if (parentFile != null && !parentFile.isDirectory() && !parentFile.mkdirs()) {
            throw new VaultError("E_FS_IO", "建目录失败");
        }
        File fileRevalidate2 = revalidate(resolvedResolve);
        FileOutputStream fileOutputStream = null;
        try {
            FileOutputStream fileOutputStream2 = new FileOutputStream(fileRevalidate2);
            try {
                fileOutputStream2.write(bytes);
                fileOutputStream2.flush();
                int length = bytes.length;
                close(fileOutputStream2);
                return length;
            } catch (Throwable th) {
                fileOutputStream = fileOutputStream2;
                try {
                    throw new VaultError("E_FS_IO", "写入失败：" + fileRevalidate2.getName());
                } catch (Throwable th2) {
                    close(fileOutputStream);
                    throw th2;
                }
            }
        } catch (Throwable th3) {
        }
    }

    public void delete(String str) {
        File fileRevalidate = revalidate(resolve(str, false));
        if (isRoot(fileRevalidate)) {
            throw new VaultError("E_FS_FORBIDDEN", "不能删除白名单根目录");
        }
        if (!fileRevalidate.exists()) {
            throw new VaultError("E_FS_NOT_FOUND", "文件不存在");
        }
        if (!fileRevalidate.delete()) {
            throw new VaultError("E_FS_IO", "删除失败（目录需为空）");
        }
    }

    public void mkdir(String str) {
        File fileRevalidate = revalidate(resolve(str, false));
        if (!fileRevalidate.isDirectory() && !fileRevalidate.mkdirs()) {
            throw new VaultError("E_FS_IO", "建目录失败");
        }
    }

    public void rename(String str, String str2) {
        Resolved resolvedResolve = resolve(str, false);
        Resolved resolvedResolve2 = resolve(str2, true);
        File fileRevalidate = revalidate(resolvedResolve);
        File fileRevalidate2 = revalidate(resolvedResolve2);
        if (!fileRevalidate.exists()) {
            throw new VaultError("E_FS_NOT_FOUND", "源不存在");
        }
        if (fileRevalidate2.exists()) {
            throw new VaultError("E_FS_EXISTS", "目标已存在");
        }
        File parentFile = fileRevalidate2.getParentFile();
        if (parentFile != null && !parentFile.isDirectory() && !parentFile.mkdirs()) {
            throw new VaultError("E_FS_IO", "建目录失败");
        }
        if (!fileRevalidate.renameTo(revalidate(resolvedResolve2))) {
            throw new VaultError("E_FS_IO", "改名失败");
        }
    }

    public Map<String, Object> stat(String str) {
        String str2;
        Resolved resolvedResolve = resolve(str, false);
        File fileRevalidate = revalidate(resolvedResolve);
        LinkedHashMap linkedHashMap = new LinkedHashMap();
        linkedHashMap.put("path", resolvedResolve.relative);
        linkedHashMap.put("name", fileRevalidate.getName());
        linkedHashMap.put("exists", Boolean.valueOf(fileRevalidate.exists()));
        if (fileRevalidate.isDirectory()) {
            str2 = "dir";
        } else {
            str2 = fileRevalidate.isFile() ? "file" : "none";
        }
        linkedHashMap.put("type", str2);
        linkedHashMap.put("size", Long.valueOf(fileRevalidate.length()));
        linkedHashMap.put("mtime", Long.valueOf(fileRevalidate.lastModified()));
        return linkedHashMap;
    }

    private static void close(Closeable closeable) {
        if (closeable != null) {
            try {
                closeable.close();
            } catch (Throwable th) {
            }
        }
    }

    private static final class ByteArrayOutputStreamHolder {
        private final ByteArrayOutputStream buf;

        private ByteArrayOutputStreamHolder() {
            this.buf = new ByteArrayOutputStream();
        }

        void write(byte[] bArr, int i) throws IOException {
            this.buf.write(bArr, 0, i);
        }

        int size() {
            return this.buf.size();
        }

        String text() {
            try {
                return this.buf.toString("UTF-8");
            } catch (UnsupportedEncodingException e) {
                return this.buf.toString();
            }
        }
    }
}
