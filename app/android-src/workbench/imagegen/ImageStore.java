package com.local.workbench.imagegen;

import com.local.workbench.pipeline.AnswerCache;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ImageStore {
    public static final int MAX_KEEP = 200;
    public static final Pattern NAME_RE = Pattern.compile("^gen-[0-9]{8}-[0-9]{6}-[0-9a-f]{4,8}\\.png$");
    public static final String PUBLIC_DIR = "/sdcard/Pictures/DSH-Images";
    private final File dir;

    public ImageStore(File file) {
        this.dir = file;
        if (this.dir == null || this.dir.isDirectory()) {
            return;
        }
        this.dir.mkdirs();
    }

    public static ImageStore open(File file) {
        try {
            File file2 = new File(PUBLIC_DIR);
            if (!file2.isDirectory()) {
                file2.mkdirs();
            }
            if (file2.isDirectory() && file2.canWrite()) {
                return new ImageStore(file2);
            }
        } catch (Throwable th) {
        }
        return file == null ? new ImageStore(null) : new ImageStore(new File(file, "images"));
    }

    public File dir() {
        return this.dir;
    }

    public String dirPath() {
        return this.dir == null ? "" : this.dir.getAbsolutePath();
    }

    public String newName(long j) {
        return "gen-" + new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date(j)) + "-" + Integer.toHexString((int) (Math.random() * 65535.0d)) + ".png";
    }

    public String save(byte[] bArr, long j) {
        FileOutputStream fileOutputStream;
        if (this.dir == null || bArr == null || bArr.length == 0) {
            return null;
        }
        if (j <= 0) {
            j = System.currentTimeMillis();
        }
        String strNewName = newName(j);
        try {
            fileOutputStream = new FileOutputStream(new File(this.dir, strNewName), false);
            try {
                fileOutputStream.write(bArr);
                fileOutputStream.flush();
                try {
                    fileOutputStream.close();
                } catch (Throwable th) {
                }
                return strNewName;
            } catch (Throwable th2) {
                if (fileOutputStream != null) {
                    try {
                        fileOutputStream.close();
                    } catch (Throwable th3) {
                    }
                }
                return null;
            }
        } catch (Throwable th4) {
            fileOutputStream = null;
        }
    }

    public byte[] read(String str) {
        if (!isSafeName(str) || this.dir == null) {
            return null;
        }
        File file = new File(this.dir, str);
        if (!file.isFile()) {
            return null;
        }
        try {
            FileInputStream fileInputStream = new FileInputStream(file);
            try {
                ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                byte[] bArr = new byte[AnswerCache.MAX_ANSWER_CHARS];
                while (true) {
                    int i = fileInputStream.read(bArr);
                    if (i <= 0) {
                        return byteArrayOutputStream.toByteArray();
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
            } finally {
                fileInputStream.close();
            }
        } catch (Throwable th) {
            return null;
        }
    }

    public static boolean isSafeName(String str) {
        if (str == null || str.length() == 0 || str.length() > 80 || str.indexOf(47) >= 0 || str.indexOf(92) >= 0 || str.indexOf("..") >= 0) {
            return false;
        }
        return NAME_RE.matcher(str).matches();
    }

    public List<JSONObject> recent(int i) {
        File[] fileArrListFiles;
        ArrayList arrayList = new ArrayList();
        if (this.dir == null || (fileArrListFiles = this.dir.listFiles()) == null) {
            return arrayList;
        }
        ArrayList<File> arrayList2 = new ArrayList(Arrays.asList(fileArrListFiles));
        Collections.sort(arrayList2, new Comparator<File>() { // from class: com.local.workbench.imagegen.ImageStore.1
            @Override // java.util.Comparator
            public int compare(File file, File file2) {
                long jLastModified = file.lastModified();
                long jLastModified2 = file2.lastModified();
                if (jLastModified == jLastModified2) {
                    return 0;
                }
                return jLastModified > jLastModified2 ? -1 : 1;
            }
        });
        if (i <= 0) {
            i = 24;
        }
        for (File file : arrayList2) {
            if (arrayList.size() >= i) {
                break;
            }
            if (file != null && file.isFile() && isSafeName(file.getName())) {
                JSONObject jSONObject = new JSONObject();
                try {
                    jSONObject.put("name", file.getName());
                    jSONObject.put("bytes", file.length());
                    jSONObject.put("ts", file.lastModified());
                } catch (Throwable th) {
                }
                arrayList.add(jSONObject);
            }
        }
        return arrayList;
    }

    public void prune() {
        File[] fileArrListFiles;
        if (this.dir == null || (fileArrListFiles = this.dir.listFiles()) == null || fileArrListFiles.length <= 200) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        for (File file : fileArrListFiles) {
            if (file != null && file.isFile() && isSafeName(file.getName())) {
                arrayList.add(file);
            }
        }
        Collections.sort(arrayList, new Comparator<File>() { // from class: com.local.workbench.imagegen.ImageStore.2
            @Override // java.util.Comparator
            public int compare(File file2, File file3) {
                long jLastModified = file2.lastModified();
                long jLastModified2 = file3.lastModified();
                if (jLastModified == jLastModified2) {
                    return 0;
                }
                return jLastModified < jLastModified2 ? -1 : 1;
            }
        });
        int size = arrayList.size() - 200;
        for (int i = 0; i < size; i++) {
            try {
                ((File) arrayList.get(i)).delete();
            } catch (Throwable th) {
            }
        }
    }

    public JSONObject stats() {
        File[] fileArrListFiles;
        JSONObject jSONObject = new JSONObject();
        int i = 0;
        long j = 0;
        if (this.dir != null && (fileArrListFiles = this.dir.listFiles()) != null) {
            int length = fileArrListFiles.length;
            long length2 = 0;
            int i2 = 0;
            while (i < length) {
                File file = fileArrListFiles[i];
                if (file != null && file.isFile() && isSafeName(file.getName())) {
                    i2++;
                    length2 += file.length();
                }
                i++;
            }
            i = i2;
            j = length2;
        }
        try {
            jSONObject.put("count", i);
            jSONObject.put("bytes", j);
            jSONObject.put("dir", dirPath());
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public String saveForTest(byte[] bArr, long j) throws IOException {
        return save(bArr, j);
    }
}
