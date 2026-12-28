package com.local.workbench.core;

import com.local.workbench.ModelManager;
import java.io.File;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ModelRegistry {
    public static final String KIND_CHAT = "chat";
    public static final String KIND_EMBED = "embed";
    private static final long MB = 1048576;
    private static final Map<String, Descriptor> REGISTRY = new LinkedHashMap();

    public static final class Descriptor {
        public final String fileName;
        public final String id;
        public final String kind;
        public final long minBytes;
        public final String name;

        public Descriptor(String str, String str2, String str3, String str4, long j) {
            this.id = str;
            this.kind = str2;
            this.name = str3;
            this.fileName = str4;
            this.minBytes = j;
        }
    }

    static {
        register(new Descriptor("qwen3.5-0.8b-q4_k_m", "chat", "Qwen3.5-0.8B", ModelManager.MODEL_NAME, 104857600L));
        register(new Descriptor(VectorStore.EMBED_MODEL_ID, KIND_EMBED, "Qwen3-Embedding-0.6B", "Qwen3-Embedding-0.6B-Q8_0.gguf", 524288000L));
    }

    public static synchronized boolean register(Descriptor descriptor) {
        if (descriptor != null) {
            if (descriptor.id != null && descriptor.id.length() != 0) {
                if (!isValidFileName(descriptor.fileName)) {
                    return false;
                }
                REGISTRY.put(descriptor.id, descriptor);
                return true;
            }
        }
        return false;
    }

    public static boolean isValidFileName(String str) {
        if (str == null) {
            return false;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0 || strTrim.length() > 255 || ".".equals(strTrim) || "..".equals(strTrim) || strTrim.indexOf(47) >= 0 || strTrim.indexOf(92) >= 0 || strTrim.contains("..")) {
            return false;
        }
        for (int i = 0; i < strTrim.length(); i++) {
            char cCharAt = strTrim.charAt(i);
            if (cCharAt < ' ' || cCharAt == 127) {
                return false;
            }
        }
        return true;
    }

    public static synchronized void unregister(String str) {
        if (str == null) {
            return;
        }
        REGISTRY.remove(str);
    }

    public static synchronized List<Descriptor> descriptors() {
        return new ArrayList(REGISTRY.values());
    }

    public static JSONArray list() {
        JSONArray jSONArray = new JSONArray();
        List<Descriptor> listDescriptors = descriptors();
        for (int i = 0; i < listDescriptors.size(); i++) {
            jSONArray.put(toJson(listDescriptors.get(i)));
        }
        return jSONArray;
    }

    public static JSONObject get(String str) {
        Descriptor descriptorFind = find(str);
        if (descriptorFind == null) {
            return null;
        }
        return toJson(descriptorFind);
    }

    public static boolean isReady(String str) {
        Descriptor descriptorFind = find(str);
        return descriptorFind != null && isReady(descriptorFind);
    }

    private static synchronized Descriptor find(String str) {
        if (str == null) {
            return null;
        }
        return REGISTRY.get(str);
    }

    private static JSONObject toJson(Descriptor descriptor) {
        JSONObject jSONObject = new JSONObject();
        File fileResolve = resolve(descriptor);
        long length = 0;
        if (fileResolve != null) {
            try {
                if (fileResolve.exists()) {
                    length = fileResolve.length();
                }
            } catch (Throwable th) {
            }
        }
        try {
            jSONObject.put("id", descriptor.id);
            jSONObject.put("kind", descriptor.kind);
            jSONObject.put("file", fileResolve == null ? "" : fileResolve.getAbsolutePath());
            jSONObject.put("ready", isReady(descriptor));
            jSONObject.put("sizeMB", Long.valueOf(((length + MB) - 1) / MB));
        } catch (Throwable th2) {
        }
        return jSONObject;
    }

    private static File resolve(Descriptor descriptor) {
        try {
            if (descriptor.kind != null && descriptor.kind.equals("chat") && ModelManager.MODEL_NAME.equals(descriptor.fileName)) {
                return ModelManager.modelFile();
            }
            if (descriptor.kind != null && descriptor.kind.equals(KIND_EMBED) && "Qwen3-Embedding-0.6B-Q8_0.gguf".equals(descriptor.fileName)) {
                return ModelManager.embedFile();
            }
            if (!isValidFileName(descriptor.fileName)) {
                return null;
            }
            try {
                File parentFile = ModelManager.modelFile().getParentFile();
                if (parentFile == null) {
                    return null;
                }
                return new File(parentFile, descriptor.fileName);
            } catch (Throwable th) {
                return null;
            }
        } catch (Throwable th2) {
        }
    }

    private static boolean isReady(Descriptor descriptor) {
        File fileResolve = resolve(descriptor);
        if (fileResolve == null) {
            return false;
        }
        try {
            return fileResolve.exists() && fileResolve.length() >= descriptor.minBytes;
        } catch (Throwable th) {
            return false;
        }
    }
}
