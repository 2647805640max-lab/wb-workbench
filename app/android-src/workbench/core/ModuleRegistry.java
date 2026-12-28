package com.local.workbench.core;

import android.content.Context;
import android.content.res.AssetManager;
import com.local.workbench.kernel.EffectJournal;
import com.local.workbench.kernel.PluginManifest;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ModuleRegistry {
    public static final String ASSETS_DIR = "modules";
    public static final String DEV_DIR_NAME = "DSH-Plugins";
    public static final String MANIFEST_NAME = "module.json";
    public static final int MAX_ENTRY_BYTES = 524288;
    public static final int MAX_MANIFEST_BYTES = 65536;
    public static final int MAX_MODULES = 64;
    public static final String SOURCE_BUILTIN = "builtin";
    public static final String SOURCE_DEV = "dev";
    private final Context appContext;
    private static final Pattern ID_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{1,31}$");
    private static final Pattern VERSION_PATTERN = Pattern.compile("^\\d+\\.\\d+\\.\\d+$");
    private static final Pattern ICON_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{0,31}$");
    private static final Pattern PAGE_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{0,63}$");
    private static final Pattern SETTING_ID_PATTERN = Pattern.compile("^[a-z][a-z0-9_]{0,31}$");
    public static final String[] RESERVED_IDS = {"shell", "core", "system", LegacyMigration.LEGACY_MODULE, "llm"};
    public static final String[] PERMISSIONS = {"db.read", "db.write", "vec.search", "vec.write", "llm.chat", "fs.read", "fs.write", "diag.read"};
    private static volatile Set<String> knownIcons = null;
    private final Map<String, Manifest> modules = new LinkedHashMap();
    private final List<LoadError> errors = new ArrayList();
    private final Set<String> pageIds = new HashSet();
    private final Set<String> declaredServiceIds = new HashSet();
    private final Set<String> declaredEventIds = new HashSet();
    private final Set<String> declaredToolIds = new HashSet();
    private boolean loaded = false;

    public static final class Manifest {
        public final JSONArray dependencies;
        public final String dirPath;
        public final JSONObject effects;
        public final String entry;
        public final JSONArray events;
        public final String icon;
        public final String id;
        public final long mtime;
        public final JSONObject name;
        public final boolean overridesBuiltin;
        public final List<String> permissions;
        public final PluginManifest plugin;
        public final JSONArray services;
        public final JSONArray settings;
        public final JSONObject slots;
        public final String source;
        public final JSONArray tools;
        public final String version;

        Manifest(String str, JSONObject jSONObject, String str2, String str3, JSONObject jSONObject2, String str4, List<String> list, JSONArray jSONArray, JSONArray jSONArray2, JSONArray jSONArray3, JSONArray jSONArray4, JSONArray jSONArray5, JSONObject jSONObject3, PluginManifest pluginManifest, String str5, String str6, long j, boolean z) {
            this.id = str;
            this.name = jSONObject;
            this.version = str2;
            this.icon = str3;
            this.slots = jSONObject2;
            this.entry = str4;
            this.permissions = list;
            this.settings = jSONArray;
            this.dependencies = jSONArray2;
            this.services = jSONArray3;
            this.events = jSONArray4;
            this.tools = jSONArray5;
            this.effects = jSONObject3;
            this.plugin = pluginManifest;
            this.source = str5;
            this.dirPath = str6;
            this.mtime = j;
            this.overridesBuiltin = z;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("name", this.name);
                jSONObject.put("version", this.version);
                jSONObject.put("icon", this.icon);
                jSONObject.put("slots", this.slots);
                JSONArray jSONArray = new JSONArray();
                for (int i = 0; i < this.permissions.size(); i++) {
                    jSONArray.put(this.permissions.get(i));
                }
                jSONObject.put("permissions", jSONArray);
                jSONObject.put("settings", this.settings);
            } catch (Throwable th) {
            }
            return jSONObject;
        }

        public JSONObject toPluginJson() {
            JSONObject json = toJson();
            try {
                json.put("dependencies", this.dependencies == null ? new JSONArray() : this.dependencies);
                json.put("services", this.services == null ? new JSONArray() : this.services);
                json.put("events", this.events == null ? new JSONArray() : this.events);
                json.put("tools", this.tools == null ? new JSONArray() : this.tools);
                json.put("effects", this.effects == null ? new JSONObject() : this.effects);
            } catch (Throwable th) {
            }
            return json;
        }

        public boolean hasService(String str) {
            return findById(this.services, str) != null;
        }

        public String serviceVersion(String str) {
            JSONObject jSONObjectFindById = findById(this.services, str);
            return jSONObjectFindById == null ? "" : jSONObjectFindById.optString("version", "");
        }

        public boolean hasEvent(String str) {
            return findById(this.events, str) != null;
        }

        public boolean hasTool(String str) {
            return findById(this.tools, str) != null;
        }

        public JSONObject toolInput(String str) {
            JSONObject jSONObjectFindById = findById(this.tools, str);
            if (jSONObjectFindById == null) {
                return null;
            }
            return jSONObjectFindById.optJSONObject("input");
        }

        public JSONObject toolOutput(String str) {
            JSONObject jSONObjectFindById = findById(this.tools, str);
            if (jSONObjectFindById == null) {
                return null;
            }
            return jSONObjectFindById.optJSONObject("output");
        }

        public List<String> dependencyIds() {
            ArrayList arrayList = new ArrayList();
            if (this.dependencies == null) {
                return arrayList;
            }
            for (int i = 0; i < this.dependencies.length(); i++) {
                JSONObject jSONObjectOptJSONObject = this.dependencies.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    String strOptString = jSONObjectOptJSONObject.optString("id", "");
                    if (strOptString.length() > 0) {
                        arrayList.add(strOptString);
                    }
                }
            }
            return arrayList;
        }

        private static JSONObject findById(JSONArray jSONArray, String str) {
            if (jSONArray == null || str == null) {
                return null;
            }
            for (int i = 0; i < jSONArray.length(); i++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                if (jSONObjectOptJSONObject != null && str.equals(jSONObjectOptJSONObject.optString("id", ""))) {
                    return jSONObjectOptJSONObject;
                }
            }
            return null;
        }

        public int homeOrder() {
            try {
                JSONObject jSONObjectOptJSONObject = this.slots.optJSONObject("home");
                if (jSONObjectOptJSONObject != null && jSONObjectOptJSONObject.has("order")) {
                    return jSONObjectOptJSONObject.optInt("order", 100);
                }
            } catch (Throwable th) {
            }
            return 100;
        }
    }

    public static final class LoadError {
        public final String code;
        public final String message;
        public final String moduleId;

        LoadError(String str, String str2, String str3) {
            this.moduleId = str;
            this.code = str2;
            this.message = str3;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("module", this.moduleId == null ? "" : this.moduleId);
                jSONObject.put("code", this.code);
                jSONObject.put("message", this.message);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    private static final class SourceDir {
        final File dir;
        final String dirPath;
        final String name;
        final String source;

        SourceDir(String str, String str2, String str3, File file) {
            this.name = str;
            this.source = str2;
            this.dirPath = str3;
            this.dir = file;
        }
    }

    public ModuleRegistry(Context context) {
        this.appContext = context.getApplicationContext() != null ? context.getApplicationContext() : context;
    }

    public static void setKnownIcons(Set<String> set) {
        knownIcons = set == null ? null : new HashSet(set);
    }

    public Context context() {
        return this.appContext;
    }

    public synchronized void reload() {
        File file;
        String[] list;
        this.modules.clear();
        this.errors.clear();
        this.pageIds.clear();
        this.declaredServiceIds.clear();
        this.declaredEventIds.clear();
        this.declaredToolIds.clear();
        this.loaded = true;
        ArrayList arrayList = new ArrayList();
        appendDevCandidates(arrayList, devRootOrNull());
        try {
            File externalFilesDir = this.appContext.getExternalFilesDir(null);
            file = externalFilesDir != null ? new File(externalFilesDir, ASSETS_DIR) : null;
        } catch (Throwable th) {
            file = null;
        }
        appendDevCandidates(arrayList, file);
        HashSet hashSet = new HashSet();
        AssetManager assets = this.appContext.getAssets();
        try {
            list = assets.list(ASSETS_DIR);
        } catch (Throwable th2) {
            list = null;
        }
        if (list != null) {
            ArrayList arrayList2 = new ArrayList();
            for (int i = 0; i < list.length; i++) {
                if (list[i] != null && list[i].length() > 0) {
                    arrayList2.add(list[i]);
                }
            }
            Collections.sort(arrayList2);
            for (int i2 = 0; i2 < arrayList2.size(); i2++) {
                String str = (String) arrayList2.get(i2);
                hashSet.add(str);
                arrayList.add(new SourceDir(str, SOURCE_BUILTIN, "assets:modules/" + str, null));
            }
        }
        for (int i3 = 0; i3 < arrayList.size(); i3++) {
            if (this.modules.size() >= 64) {
                this.errors.add(new LoadError(((SourceDir) arrayList.get(i3)).name, "E_MANIFEST", "模块数量超过 64，已截断"));
                break;
            }
            SourceDir sourceDir = (SourceDir) arrayList.get(i3);
            String str2 = sourceDir.name;
            if (!str2.startsWith(".")) {
                if (isReservedId(str2)) {
                    this.errors.add(new LoadError(str2, "E_MANIFEST", "目录名是保留 id"));
                } else {
                    String manifest = readManifest(assets, sourceDir);
                    if (manifest == null) {
                        this.errors.add(new LoadError(str2, "E_MANIFEST", "缺少 module.json"));
                    } else {
                        String strPeekId = peekId(manifest);
                        if (strPeekId == null || strPeekId.length() <= 0 || !this.modules.containsKey(strPeekId)) {
                            int size = this.declaredServiceIds.size();
                            int size2 = this.declaredEventIds.size();
                            int size3 = this.declaredToolIds.size();
                            Manifest manifestValidateAndParse = validateAndParse(sourceDir, manifest, hashSet);
                            if (manifestValidateAndParse == null) {
                                trimTo(this.declaredServiceIds, size);
                                trimTo(this.declaredEventIds, size2);
                                trimTo(this.declaredToolIds, size3);
                            } else {
                                this.modules.put(manifestValidateAndParse.id, manifestValidateAndParse);
                            }
                        }
                    }
                }
            }
        }
    }

    private static String peekId(String str) {
        try {
            return new JSONObject(str).optString("id", "").trim();
        } catch (Throwable th) {
            return null;
        }
    }

    private static void appendDevCandidates(List<SourceDir> list, File file) {
        File[] fileArrListFiles;
        if (file == null) {
            return;
        }
        try {
            fileArrListFiles = file.listFiles();
        } catch (Throwable th) {
            fileArrListFiles = null;
        }
        if (fileArrListFiles == null) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        for (int i = 0; i < fileArrListFiles.length; i++) {
            if (fileArrListFiles[i] != null && fileArrListFiles[i].isDirectory()) {
                arrayList.add(fileArrListFiles[i]);
            }
        }
        Collections.sort(arrayList, new Comparator<File>() { // from class: com.local.workbench.core.ModuleRegistry.1
            @Override // java.util.Comparator
            public int compare(File file2, File file3) {
                return file2.getName().compareTo(file3.getName());
            }
        });
        for (int i2 = 0; i2 < arrayList.size(); i2++) {
            File file2 = (File) arrayList.get(i2);
            list.add(new SourceDir(file2.getName(), SOURCE_DEV, file2.getAbsolutePath(), file2));
        }
    }

    private static void trimTo(Set<String> set, int i) {
        while (set.size() > i) {
            Iterator<String> it = set.iterator();
            if (it.hasNext()) {
                it.next();
                it.remove();
            } else {
                return;
            }
        }
    }

    private String readManifest(AssetManager assetManager, SourceDir sourceDir) {
        byte[] file;
        String str = sourceDir.name;
        if (sourceDir.dir == null) {
            try {
                file = readAll(assetManager.open("modules/" + str + "/" + MANIFEST_NAME));
            } catch (Throwable th) {
                file = null;
            }
        } else {
            try {
                File file2 = new File(sourceDir.dir, MANIFEST_NAME);
                file = file2.exists() ? readFile(file2) : null;
            } catch (Throwable th2) {
                file = null;
            }
        }
        if (file == null) {
            return null;
        }
        if (file.length > 65536) {
            this.errors.add(new LoadError(str, "E_MANIFEST", "清单超过 64 KB"));
            return null;
        }
        try {
            return new String(file, "UTF-8");
        } catch (Throwable th3) {
            this.errors.add(new LoadError(str, "E_MANIFEST", "清单不是合法 UTF-8"));
            return null;
        }
    }

    /* JADX WARN: Code duplicated, block: B:295:0x0724  */
    /* JADX WARN: Code duplicated, block: B:299:0x0780  */
    /* JADX WARN: Code duplicated, block: B:303:0x07a5 A[LOOP:9: B:293:0x071e->B:303:0x07a5, LOOP_END] */
    /* JADX WARN: Code duplicated, block: B:307:0x07b6  */
    /* JADX WARN: Code duplicated, block: B:311:0x080a  */
    /* JADX WARN: Code duplicated, block: B:315:0x082f A[LOOP:10: B:305:0x07b0->B:315:0x082f, LOOP_END] */
    /* JADX WARN: Code duplicated, block: B:323:0x0842  */
    /* JADX WARN: Code duplicated, block: B:324:0x0863  */
    /* JADX WARN: Code duplicated, block: B:327:0x0873  */
    /* JADX WARN: Code duplicated, block: B:332:0x0883  */
    /* JADX WARN: Code duplicated, block: B:400:0x0757 A[SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:401:0x0786 A[SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:402:0x07e1 A[SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:403:0x0810 A[SYNTHETIC] */
    private Manifest validateAndParse(SourceDir sourceDir, String str, Set<String> set) {
        JSONObject jSONObject;
        JSONArray jSONArray;
        JSONObject jSONObject2;
        HashSet hashSet;
        int i;
        HashSet hashSet2;
        int i2;
        PluginManifest pluginManifest;
        String str2;
        long jMax;
        ArrayList arrayList;
        boolean z;
        String strTrim;
        String strTrim2;
        String strReplace;
        String str3;
        boolean z2;
        String str4 = sourceDir.name;
        try {
            JSONObject jSONObject3 = new JSONObject(str);
            String strTrim3 = jSONObject3.optString("id", "").trim();
            if (strTrim3.length() == 0) {
                this.errors.add(new LoadError(str4, "E_MANIFEST", "缺少 id"));
                return null;
            }
            if (!ID_PATTERN.matcher(strTrim3).matches()) {
                this.errors.add(new LoadError(str4, "E_MANIFEST", "id 不合法（^[a-z][a-z0-9-]{1,31}$）"));
                return null;
            }
            if (isReservedId(strTrim3)) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "id 是保留字"));
                return null;
            }
            if (this.modules.containsKey(strTrim3)) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_DUPLICATE_ID", "id 重复"));
                return null;
            }
            if (!strTrim3.equals(str4)) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "id 必须等于目录名"));
                return null;
            }
            JSONObject jSONObjectOptJSONObject = jSONObject3.optJSONObject("name");
            if (jSONObjectOptJSONObject == null) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "缺少 name"));
                return null;
            }
            String str5 = "zh";
            if (jSONObjectOptJSONObject.optString("zh", "").trim().length() == 0) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "缺少 name.zh"));
                return null;
            }
            Iterator<String> itKeys = jSONObjectOptJSONObject.keys();
            while (itKeys.hasNext()) {
                String next = itKeys.next();
                if (!"zh".equals(next) && !"en".equals(next)) {
                    this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "name 只能有 zh / en"));
                    return null;
                }
            }
            String strTrim4 = jSONObject3.optString("version", "").trim();
            if (!VERSION_PATTERN.matcher(strTrim4).matches()) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "version 必须形如 1.0.0"));
                return null;
            }
            String strTrim5 = jSONObject3.optString("icon", "").trim();
            if (!ICON_PATTERN.matcher(strTrim5).matches()) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "icon 不合法"));
                return null;
            }
            Set<String> set2 = knownIcons;
            if (set2 != null && !set2.contains(strTrim5)) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "icon 不在壳内置图标表里"));
                return null;
            }
            String strTrim6 = jSONObject3.optString("entry", "index.js").trim();
            String str6 = strTrim6.length() != 0 ? strTrim6 : "index.js";
            if (str6.contains("..") || str6.startsWith("/")) {
                Manifest manifest = null;
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "entry 不合法"));
                return manifest;
            }
            if (!entryExists(sourceDir, str6)) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "entry 文件不存在"));
                return null;
            }
            JSONArray jSONArrayOptJSONArray = jSONObject3.optJSONArray("permissions");
            if (jSONArrayOptJSONArray == null) {
                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "缺少 permissions"));
                return null;
            }
            ArrayList arrayList2 = new ArrayList();
            HashSet hashSet3 = new HashSet();
            int i3 = 0;
            while (true) {
                String str7 = str5;
                if (i3 < jSONArrayOptJSONArray.length()) {
                    String strTrim7 = jSONArrayOptJSONArray.optString(i3, "").trim();
                    JSONArray jSONArray2 = jSONArrayOptJSONArray;
                    if (!isKnownPermission(strTrim7)) {
                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_PERMISSION", "未知权限：" + strTrim7));
                        return null;
                    }
                    if (!hashSet3.add(strTrim7)) {
                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_PERMISSION", "权限重复：" + strTrim7));
                        return null;
                    }
                    arrayList2.add(strTrim7);
                    i3++;
                    str5 = str7;
                    jSONArrayOptJSONArray = jSONArray2;
                } else {
                    JSONObject jSONObjectOptJSONObject2 = jSONObject3.optJSONObject("slots");
                    if (jSONObjectOptJSONObject2 == null) {
                        jSONObjectOptJSONObject2 = new JSONObject();
                    }
                    JSONObject jSONObject4 = jSONObjectOptJSONObject2;
                    JSONArray jSONArrayOptJSONArray2 = jSONObject4.optJSONArray("pages");
                    if (jSONArrayOptJSONArray2 == null) {
                        jSONObject = jSONObjectOptJSONObject;
                    } else {
                        HashSet hashSet4 = new HashSet();
                        int i4 = 0;
                        while (true) {
                            jSONObject = jSONObjectOptJSONObject;
                            if (i4 >= jSONArrayOptJSONArray2.length()) {
                                break;
                            }
                            String strTrim8 = jSONArrayOptJSONArray2.optString(i4, "").trim();
                            JSONArray jSONArray3 = jSONArrayOptJSONArray2;
                            if (!PAGE_PATTERN.matcher(strTrim8).matches()) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "page id 不合法：" + strTrim8));
                                return null;
                            }
                            HashSet hashSet5 = hashSet4;
                            if (!hashSet4.add(strTrim8)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_DUPLICATE_PAGE", "page 重复：" + strTrim8));
                                return null;
                            }
                            if (this.pageIds.add(strTrim8)) {
                                i4++;
                                jSONObjectOptJSONObject = jSONObject;
                                jSONArrayOptJSONArray2 = jSONArray3;
                                hashSet4 = hashSet5;
                            } else {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_DUPLICATE_PAGE", "page id 全局重复：" + strTrim8));
                                return null;
                            }
                        }
                    }
                    JSONObject jSONObjectOptJSONObject3 = jSONObject4.optJSONObject("home");
                    if (jSONObjectOptJSONObject3 != null && jSONObjectOptJSONObject3.has("order")) {
                        Object objOpt = jSONObjectOptJSONObject3.opt("order");
                        if (!(objOpt instanceof Number)) {
                            this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "slots.home.order 必须是整数"));
                            return null;
                        }
                        int iIntValue = ((Number) objOpt).intValue();
                        if (iIntValue < 0 || iIntValue > 9999) {
                            this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "slots.home.order 超出 0–9999"));
                            return null;
                        }
                    }
                    try {
                        PluginManifest.readUiFields(jSONObject3, strTrim3);
                        JSONArray jSONArrayOptJSONArray3 = jSONObject3.optJSONArray("settings");
                        if (jSONArrayOptJSONArray3 == null) {
                            jSONArrayOptJSONArray3 = new JSONArray();
                        }
                        JSONArray jSONArray4 = jSONArrayOptJSONArray3;
                        HashSet hashSet6 = new HashSet();
                        int i5 = 0;
                        while (i5 < jSONArray4.length()) {
                            JSONObject jSONObjectOptJSONObject4 = jSONArray4.optJSONObject(i5);
                            if (jSONObjectOptJSONObject4 == null) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "settings 项不是对象"));
                                return null;
                            }
                            JSONObject jSONObject5 = jSONObject4;
                            String strTrim9 = jSONObjectOptJSONObject4.optString("id", "").trim();
                            JSONArray jSONArray5 = jSONArray4;
                            if (!SETTING_ID_PATTERN.matcher(strTrim9).matches()) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "settings.id 不合法：" + strTrim9));
                                return null;
                            }
                            if (!hashSet6.add(strTrim9)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "settings.id 重复：" + strTrim9));
                                return null;
                            }
                            String strOptString = jSONObjectOptJSONObject4.optString("type", "");
                            HashSet hashSet7 = hashSet6;
                            ArrayList arrayList3 = arrayList2;
                            if ("switch".equals(strOptString)) {
                                str3 = str6;
                            } else {
                                str3 = str6;
                                if (!"text".equals(strOptString) && !"number".equals(strOptString)) {
                                    this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "settings.type 不合法：" + strOptString));
                                    return null;
                                }
                            }
                            if (jSONObjectOptJSONObject4.has("default")) {
                                Object objOpt2 = jSONObjectOptJSONObject4.opt("default");
                                if ("switch".equals(strOptString)) {
                                    z2 = objOpt2 instanceof Boolean;
                                } else {
                                    z2 = "number".equals(strOptString) ? objOpt2 instanceof Number : objOpt2 instanceof String;
                                }
                                if (!z2) {
                                    this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "settings.default 与 type 不匹配：" + strTrim9));
                                    return null;
                                }
                            }
                            i5++;
                            jSONArray4 = jSONArray5;
                            jSONObject4 = jSONObject5;
                            hashSet6 = hashSet7;
                            str6 = str3;
                            arrayList2 = arrayList3;
                        }
                        JSONObject jSONObject6 = jSONObject4;
                        JSONArray jSONArray6 = jSONArray4;
                        ArrayList arrayList4 = arrayList2;
                        String str8 = str6;
                        JSONArray jSONArrayOptJSONArray4 = jSONObject3.optJSONArray("dependencies");
                        if (jSONArrayOptJSONArray4 == null) {
                            jSONArrayOptJSONArray4 = new JSONArray();
                        }
                        JSONArray jSONArray7 = jSONArrayOptJSONArray4;
                        for (int i6 = 0; i6 < jSONArray7.length(); i6++) {
                            JSONObject jSONObjectOptJSONObject5 = jSONArray7.optJSONObject(i6);
                            if (jSONObjectOptJSONObject5 == null) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "dependencies 项不是对象"));
                                return null;
                            }
                            String strTrim10 = jSONObjectOptJSONObject5.optString("id", "").trim();
                            if (!ID_PATTERN.matcher(strTrim10).matches()) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "dependencies[].id 不合法：" + strTrim10));
                                return null;
                            }
                            if (strTrim10.equals(strTrim3)) {
                                this.errors.add(new LoadError(strTrim3, "E_DEPENDENCY_CYCLE", "插件不能依赖自己"));
                                return null;
                            }
                            String strTrim11 = jSONObjectOptJSONObject5.optString("version", "").trim();
                            if (!SemVer.isValidConstraint(strTrim11)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "dependencies[].version 写法不支持：" + strTrim11));
                                return null;
                            }
                            if (jSONObjectOptJSONObject5.has("optional") && !(jSONObjectOptJSONObject5.opt("optional") instanceof Boolean)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "dependencies[].optional 必须是布尔"));
                                return null;
                            }
                        }
                        JSONArray jSONArrayOptJSONArray5 = jSONObject3.optJSONArray("services");
                        if (jSONArrayOptJSONArray5 == null) {
                            jSONArrayOptJSONArray5 = new JSONArray();
                        }
                        JSONArray jSONArray8 = jSONArrayOptJSONArray5;
                        JSONArray jSONArrayOptJSONArray6 = jSONObject3.optJSONArray("events");
                        if (jSONArrayOptJSONArray6 == null) {
                            jSONArrayOptJSONArray6 = new JSONArray();
                        }
                        JSONArray jSONArray9 = jSONArrayOptJSONArray6;
                        JSONArray jSONArrayOptJSONArray7 = jSONObject3.optJSONArray("tools");
                        if (jSONArrayOptJSONArray7 == null) {
                            jSONArrayOptJSONArray7 = new JSONArray();
                        }
                        JSONArray jSONArray10 = jSONArrayOptJSONArray7;
                        Set<String> hashSet8 = new HashSet<>();
                        JSONArray jSONArray11 = jSONArray10;
                        JSONArray jSONArray12 = jSONArray9;
                        if (!checkInterfaceIds(strTrim3, jSONArray8, "services", hashSet8, this.declaredServiceIds) || !checkInterfaceIds(strTrim3, jSONArray12, "events", hashSet8, this.declaredEventIds) || !checkInterfaceIds(strTrim3, jSONArray11, "tools", hashSet8, this.declaredToolIds)) {
                            return null;
                        }
                        int i7 = 0;
                        while (i7 < jSONArray11.length()) {
                            JSONArray jSONArray13 = jSONArray11;
                            JSONObject jSONObjectOptJSONObject6 = jSONArray13.optJSONObject(i7);
                            if (jSONObjectOptJSONObject6 == null) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "tools 项不是对象"));
                                return null;
                            }
                            JSONObject jSONObjectOptJSONObject7 = jSONObjectOptJSONObject6.optJSONObject("name");
                            if (jSONObjectOptJSONObject7 != null && jSONObjectOptJSONObject7.optString(str7, "").trim().length() != 0) {
                                if (checkTypeMap(strTrim3, jSONObjectOptJSONObject6.optJSONObject("input")) && checkTypeMap(strTrim3, jSONObjectOptJSONObject6.optJSONObject("output"))) {
                                    i7++;
                                    jSONArray11 = jSONArray13;
                                } else {
                                    return null;
                                }
                            } else {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "tools[].name 缺少 zh"));
                                return null;
                            }
                        }
                        JSONArray jSONArray14 = jSONArray11;
                        for (int i8 = 0; i8 < jSONArray8.length(); i8++) {
                            JSONObject jSONObjectOptJSONObject8 = jSONArray8.optJSONObject(i8);
                            if (jSONObjectOptJSONObject8 == null || !SemVer.isValid(jSONObjectOptJSONObject8.optString("version", ""))) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "services[].version 必须形如 1.0.0"));
                                return null;
                            }
                        }
                        int i9 = 0;
                        while (i9 < jSONArray12.length()) {
                            JSONArray jSONArray15 = jSONArray12;
                            JSONObject jSONObjectOptJSONObject9 = jSONArray15.optJSONObject(i9);
                            if (jSONObjectOptJSONObject9 != null && SemVer.isValid(jSONObjectOptJSONObject9.optString("version", ""))) {
                                i9++;
                                jSONArray12 = jSONArray15;
                            } else {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST", "events[].version 必须形如 1.0.0"));
                                return null;
                            }
                        }
                        JSONArray jSONArray16 = jSONArray12;
                        Object objOpt3 = jSONObject3.opt("effects");
                        JSONObject jSONObject7 = new JSONObject();
                        JSONArray jSONArray17 = new JSONArray();
                        JSONArray jSONArray18 = new JSONArray();
                        try {
                            if (objOpt3 instanceof JSONArray) {
                                JSONArray jSONArray19 = (JSONArray) objOpt3;
                                int i10 = 0;
                                while (i10 < jSONArray19.length()) {
                                    JSONObject jSONObjectOptJSONObject10 = jSONArray19.optJSONObject(i10);
                                    if (jSONObjectOptJSONObject10 == null) {
                                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects[" + i10 + "] 必须是对象"));
                                        return null;
                                    }
                                    JSONArray jSONArray20 = jSONArray19;
                                    String strTrim12 = jSONObjectOptJSONObject10.optString("kind", "").trim();
                                    JSONArray jSONArray21 = jSONArray14;
                                    String strTrim13 = jSONObjectOptJSONObject10.optString("target", "").trim();
                                    if (EffectJournal.KIND_TABLE.equals(strTrim12)) {
                                        jSONArray17.put(strTrim13);
                                    } else {
                                        if (!"collection".equals(strTrim12)) {
                                            this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects 不支持 kind=" + strTrim12 + "（只允许 table / collection）"));
                                            return null;
                                        }
                                        jSONArray18.put(strTrim13);
                                    }
                                    i10++;
                                    jSONArray19 = jSONArray20;
                                    jSONArray14 = jSONArray21;
                                }
                                jSONArray = jSONArray14;
                                try {
                                    jSONObject7.put("tables", jSONArray17);
                                    jSONObject7.put("collections", jSONArray18);
                                } catch (Throwable th) {
                                }
                            } else {
                                jSONArray = jSONArray14;
                                if (objOpt3 instanceof JSONObject) {
                                    JSONObject jSONObject8 = (JSONObject) objOpt3;
                                    JSONArray jSONArrayOptJSONArray8 = jSONObject8.optJSONArray("tables");
                                    if (jSONArrayOptJSONArray8 == null) {
                                        jSONArrayOptJSONArray8 = new JSONArray();
                                    }
                                    jSONArray17 = jSONArrayOptJSONArray8;
                                    jSONArray18 = jSONObject8.optJSONArray("collections");
                                    if (jSONArray18 == null) {
                                        jSONArray18 = new JSONArray();
                                    }
                                    jSONObject2 = jSONObject8;
                                } else if (objOpt3 != null) {
                                    this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects 必须是对象或数组"));
                                    return null;
                                }
                                hashSet = new HashSet();
                                for (i = 0; i < jSONArray17.length(); i++) {
                                    strTrim2 = jSONArray17.optString(i, "").trim();
                                    strReplace = strTrim3.replace('-', '_');
                                    if (!strTrim2.matches("^p_" + Pattern.quote(strReplace) + "__[a-z][a-z0-9_]*$")) {
                                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.tables 必须形如 p_" + strReplace + "__xxx：" + strTrim2));
                                        return null;
                                    }
                                    if (!hashSet.add(strTrim2)) {
                                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.tables 重复：" + strTrim2));
                                        return null;
                                    }
                                }
                                hashSet2 = new HashSet();
                                for (i2 = 0; i2 < jSONArray18.length(); i2++) {
                                    strTrim = jSONArray18.optString(i2, "").trim();
                                    if (!strTrim.matches("^" + Pattern.quote(strTrim3) + ":[a-z][a-z0-9-]*$")) {
                                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.collections 必须形如 " + strTrim3 + ":xxx：" + strTrim));
                                        return null;
                                    }
                                    if (!hashSet2.add(strTrim)) {
                                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.collections 重复：" + strTrim));
                                        return null;
                                    }
                                }
                                pluginManifest = PluginManifest.parse(jSONObject3);
                                if (sourceDir.dir != null) {
                                    str2 = str8;
                                    jMax = 0;
                                } else {
                                    str2 = str8;
                                    jMax = Math.max(lastModifiedOf(new File(sourceDir.dir, MANIFEST_NAME)), lastModifiedOf(new File(sourceDir.dir, str2)));
                                }
                                if (!SOURCE_DEV.equals(sourceDir.source)) {
                                    arrayList = arrayList4;
                                } else {
                                    arrayList = arrayList4;
                                    if (set == null && set.contains(strTrim3)) {
                                        z = true;
                                    }
                                    return new Manifest(strTrim3, jSONObject, strTrim4, strTrim5, jSONObject6, str2, arrayList, jSONArray6, jSONArray7, jSONArray8, jSONArray16, jSONArray, jSONObject2, pluginManifest, sourceDir.source, sourceDir.dirPath, jMax, z);
                                }
                                z = false;
                                return new Manifest(strTrim3, jSONObject, strTrim4, strTrim5, jSONObject6, str2, arrayList, jSONArray6, jSONArray7, jSONArray8, jSONArray16, jSONArray, jSONObject2, pluginManifest, sourceDir.source, sourceDir.dirPath, jMax, z);
                            }
                            pluginManifest = PluginManifest.parse(jSONObject3);
                        } catch (Throwable th2) {
                            pluginManifest = null;
                        }
                        jSONObject2 = jSONObject7;
                        hashSet = new HashSet();
                        while (i < jSONArray17.length()) {
                            strTrim2 = jSONArray17.optString(i, "").trim();
                            strReplace = strTrim3.replace('-', '_');
                            if (!strTrim2.matches("^p_" + Pattern.quote(strReplace) + "__[a-z][a-z0-9_]*$")) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.tables 必须形如 p_" + strReplace + "__xxx：" + strTrim2));
                                return null;
                            }
                            if (!hashSet.add(strTrim2)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.tables 重复：" + strTrim2));
                                return null;
                            }
                        }
                        hashSet2 = new HashSet();
                        while (i2 < jSONArray18.length()) {
                            strTrim = jSONArray18.optString(i2, "").trim();
                            if (!strTrim.matches("^" + Pattern.quote(strTrim3) + ":[a-z][a-z0-9-]*$")) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.collections 必须形如 " + strTrim3 + ":xxx：" + strTrim));
                                return null;
                            }
                            if (!hashSet2.add(strTrim)) {
                                this.errors.add(new LoadError(strTrim3, "E_MANIFEST_EFFECT", "effects.collections 重复：" + strTrim));
                                return null;
                            }
                        }
                        if (sourceDir.dir != null) {
                            str2 = str8;
                            jMax = 0;
                        } else {
                            str2 = str8;
                            jMax = Math.max(lastModifiedOf(new File(sourceDir.dir, MANIFEST_NAME)), lastModifiedOf(new File(sourceDir.dir, str2)));
                        }
                        if (!SOURCE_DEV.equals(sourceDir.source)) {
                            arrayList = arrayList4;
                            if (set == null) {
                            }
                            return new Manifest(strTrim3, jSONObject, strTrim4, strTrim5, jSONObject6, str2, arrayList, jSONArray6, jSONArray7, jSONArray8, jSONArray16, jSONArray, jSONObject2, pluginManifest, sourceDir.source, sourceDir.dirPath, jMax, z);
                        }
                        arrayList = arrayList4;
                        z = false;
                        return new Manifest(strTrim3, jSONObject, strTrim4, strTrim5, jSONObject6, str2, arrayList, jSONArray6, jSONArray7, jSONArray8, jSONArray16, jSONArray, jSONObject2, pluginManifest, sourceDir.source, sourceDir.dirPath, jMax, z);
                    } catch (PluginManifest.ManifestException e) {
                        this.errors.add(new LoadError(strTrim3, "E_MANIFEST", e.getMessage()));
                        return null;
                    }
                }
            }
        } catch (Throwable th3) {
            this.errors.add(new LoadError(str4, "E_MANIFEST", "module.json 不是合法 JSON 对象"));
            return null;
        }
    }

    private boolean checkInterfaceIds(String str, JSONArray jSONArray, String str2, Set<String> set, Set<String> set2) {
        for (int i = 0; i < jSONArray.length(); i++) {
            JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
            if (jSONObjectOptJSONObject == null) {
                this.errors.add(new LoadError(str, "E_MANIFEST", str2 + " 项不是对象"));
                return false;
            }
            String strTrim = jSONObjectOptJSONObject.optString("id", "").trim();
            if (!strTrim.matches("^[a-z][a-z0-9-]{1,31}\\.[a-z][a-z0-9_-]{0,31}$")) {
                this.errors.add(new LoadError(str, "E_MANIFEST_NAMESPACE", str2 + ".id 格式不合法：" + strTrim));
                return false;
            }
            if (!strTrim.startsWith(str + ".")) {
                this.errors.add(new LoadError(str, "E_MANIFEST_NAMESPACE", str2 + ".id 必须以 " + str + ". 开头：" + strTrim));
                return false;
            }
            if (!set.add(strTrim)) {
                this.errors.add(new LoadError(str, "E_MANIFEST_NAMESPACE", "同一个 id 不能有两种身份：" + strTrim));
                return false;
            }
            if (!set2.add(strTrim)) {
                this.errors.add(new LoadError(str, "E_MANIFEST_NAMESPACE", "接口 id 全局重复：" + strTrim));
                return false;
            }
        }
        return true;
    }

    private boolean checkTypeMap(String str, JSONObject jSONObject) {
        if (jSONObject == null) {
            return true;
        }
        Iterator<String> itKeys = jSONObject.keys();
        while (itKeys.hasNext()) {
            String next = itKeys.next();
            if (!next.matches("^[A-Za-z][A-Za-z0-9_]{0,63}$")) {
                this.errors.add(new LoadError(str, "E_MANIFEST", "类型表键名不合法：" + next));
                return false;
            }
            String strOptString = jSONObject.optString(next, "");
            if (!"string".equals(strOptString) && !"number".equals(strOptString) && !"boolean".equals(strOptString) && !"json".equals(strOptString)) {
                this.errors.add(new LoadError(str, "E_MANIFEST", "类型只能是 string|number|boolean|json：" + strOptString));
                return false;
            }
        }
        return true;
    }

    public synchronized List<Manifest> list() {
        ArrayList arrayList;
        ensureLoaded();
        arrayList = new ArrayList(this.modules.values());
        Collections.sort(arrayList, new Comparator<Manifest>() { // from class: com.local.workbench.core.ModuleRegistry.2
            @Override // java.util.Comparator
            public int compare(Manifest manifest, Manifest manifest2) {
                return manifest.homeOrder() != manifest2.homeOrder() ? manifest.homeOrder() - manifest2.homeOrder() : manifest.id.compareTo(manifest2.id);
            }
        });
        return arrayList;
    }

    public synchronized Manifest get(String str) {
        ensureLoaded();
        if (str == null) {
            return null;
        }
        return this.modules.get(str);
    }

    public static File devRoot(Context context) {
        File fileDevRootOrNull = devRootOrNull();
        return fileDevRootOrNull != null ? fileDevRootOrNull : new File("/sdcard/Documents/DSH-Plugins");
    }

    private static File devRootOrNull() {
        File fileExternalStorageDir = externalStorageDir();
        if (fileExternalStorageDir == null) {
            return null;
        }
        return new File(fileExternalStorageDir, "Documents/DSH-Plugins");
    }

    public String devRootPath() {
        try {
            return devRoot(this.appContext).getAbsolutePath();
        } catch (Throwable th) {
            return "/sdcard/Documents/DSH-Plugins";
        }
    }

    public File manifestFileOf(String str) {
        Manifest manifest = get(str);
        if (manifest == null || !SOURCE_DEV.equals(manifest.source) || manifest.dirPath == null) {
            return null;
        }
        try {
            File file = new File(manifest.dirPath, MANIFEST_NAME);
            if (file.isFile()) {
                return file;
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    public File findSourceFile(String str, String str2) {
        Manifest manifest;
        if (str == null || str2 == null) {
            return null;
        }
        String strTrim = str2.trim();
        if (strTrim.length() == 0 || strTrim.indexOf("..") >= 0 || strTrim.startsWith("/") || strTrim.startsWith("\\")) {
            return null;
        }
        try {
            if (new File(strTrim).isAbsolute() || (manifest = get(str)) == null || !SOURCE_DEV.equals(manifest.source) || manifest.dirPath == null) {
                return null;
            }
            try {
                File canonicalFile = new File(manifest.dirPath).getCanonicalFile();
                File canonicalFile2 = new File(canonicalFile, strTrim).getCanonicalFile();
                String path = canonicalFile.getPath();
                String path2 = canonicalFile2.getPath();
                if ((path2.equals(path) || path2.startsWith(path + File.separator)) && canonicalFile2.isFile()) {
                    return canonicalFile2;
                }
                return null;
            } catch (Throwable th) {
                return null;
            }
        } catch (Throwable th2) {
            return null;
        }
    }

    private static File externalStorageDir() {
        try {
            Object objInvoke = Class.forName("android.os.Environment").getMethod("getExternalStorageDirectory", new Class[0]).invoke(null, new Object[0]);
            if (objInvoke instanceof File) {
                return (File) objInvoke;
            }
        } catch (Throwable th) {
        }
        return null;
    }

    public synchronized boolean checkPermission(String str, String str2) {
        if (str2 != null) {
            if (str2.trim().length() != 0) {
                if (str != null && str.trim().length() != 0) {
                    Manifest manifest = get(str);
                    if (manifest == null) {
                        return false;
                    }
                    return manifest.permissions.contains(str2.trim());
                }
                return true;
            }
        }
        return true;
    }

    public synchronized List<LoadError> errors() {
        ensureLoaded();
        return new ArrayList(this.errors);
    }

    public synchronized JSONArray listArray() {
        JSONArray jSONArray;
        ensureLoaded();
        jSONArray = new JSONArray();
        List<Manifest> list = list();
        for (int i = 0; i < list.size(); i++) {
            jSONArray.put(list.get(i).toJson());
        }
        return jSONArray;
    }

    private void ensureLoaded() {
        if (!this.loaded) {
            reload();
        }
    }

    static boolean isReservedId(String str) {
        if (str == null) {
            return false;
        }
        for (int i = 0; i < RESERVED_IDS.length; i++) {
            if (RESERVED_IDS[i].equals(str)) {
                return true;
            }
        }
        return false;
    }

    static boolean isKnownPermission(String str) {
        for (int i = 0; i < PERMISSIONS.length; i++) {
            if (PERMISSIONS[i].equals(str)) {
                return true;
            }
        }
        return false;
    }

    /* JADX WARN: Bottom block not found for handler: all -> 0x0068 */
    /*
        Code decompiled incorrectly, please refer to instructions dump.
        To view partially-correct add '--show-bad-code' argument
    */
    private boolean entryExists(com.local.workbench.core.ModuleRegistry.SourceDir r11, java.lang.String r12) {
        /*
            r10 = this;
            java.lang.String r0 = r11.name
            java.io.File r1 = r11.dir
            r2 = 1
            r3 = 524288(0x80000, double:2.590327E-318)
            r5 = 0
            if (r1 != 0) goto L6a
            android.content.Context r11 = r10.appContext     // Catch: java.lang.Throwable -> L68
            android.content.res.AssetManager r11 = r11.getAssets()     // Catch: java.lang.Throwable -> L68
            java.lang.StringBuilder r1 = new java.lang.StringBuilder     // Catch: java.lang.Throwable -> L68
            r1.<init>()     // Catch: java.lang.Throwable -> L68
            java.lang.String r6 = "modules/"
            java.lang.StringBuilder r1 = r1.append(r6)     // Catch: java.lang.Throwable -> L68
            java.lang.StringBuilder r1 = r1.append(r0)     // Catch: java.lang.Throwable -> L68
            java.lang.String r6 = "/"
            java.lang.StringBuilder r1 = r1.append(r6)     // Catch: java.lang.Throwable -> L68
            java.lang.StringBuilder r12 = r1.append(r12)     // Catch: java.lang.Throwable -> L68
            java.lang.String r12 = r12.toString()     // Catch: java.lang.Throwable -> L68
            java.io.InputStream r11 = r11.open(r12)     // Catch: java.lang.Throwable -> L68
            r12 = 8192(0x2000, float:1.148E-41)
            byte[] r12 = new byte[r12]     // Catch: java.lang.Throwable -> L61
            r6 = 0
        L39:
            int r1 = r11.read(r12)     // Catch: java.lang.Throwable -> L61
            if (r1 <= 0) goto L5a
            long r8 = (long) r1     // Catch: java.lang.Throwable -> L61
            long r6 = r6 + r8
            int r1 = (r6 > r3 ? 1 : (r6 == r3 ? 0 : -1))
            if (r1 <= 0) goto L39
            java.util.List<com.local.workbench.core.ModuleRegistry$LoadError> r12 = r10.errors     // Catch: java.lang.Throwable -> L61
            com.local.workbench.core.ModuleRegistry$LoadError r1 = new com.local.workbench.core.ModuleRegistry$LoadError     // Catch: java.lang.Throwable -> L61
            java.lang.String r2 = "E_MANIFEST"
            java.lang.String r3 = "entry 超过 512 KB"
            r1.<init>(r0, r2, r3)     // Catch: java.lang.Throwable -> L61
            r12.add(r1)     // Catch: java.lang.Throwable -> L61
            r11.close()     // Catch: java.lang.Throwable -> L58
            goto L59
        L58:
            r11 = move-exception
        L59:
            return r5
        L5a:
            r11.close()     // Catch: java.lang.Throwable -> L5e
            goto L60
        L5e:
            r11 = move-exception
        L60:
            return r2
        L61:
            r12 = move-exception
            r11.close()     // Catch: java.lang.Throwable -> L66
            goto L67
        L66:
            r11 = move-exception
        L67:
            throw r12     // Catch: java.lang.Throwable -> L68
        L68:
            r11 = move-exception
            return r5
        L6a:
            java.io.File r0 = new java.io.File     // Catch: java.lang.Throwable -> L82
            java.io.File r11 = r11.dir     // Catch: java.lang.Throwable -> L82
            r0.<init>(r11, r12)     // Catch: java.lang.Throwable -> L82
            boolean r11 = r0.isFile()     // Catch: java.lang.Throwable -> L82
            if (r11 == 0) goto L80
            long r11 = r0.length()     // Catch: java.lang.Throwable -> L82
            int r11 = (r11 > r3 ? 1 : (r11 == r3 ? 0 : -1))
            if (r11 > 0) goto L80
            goto L81
        L80:
            r2 = r5
        L81:
            return r2
        L82:
            r11 = move-exception
            return r5
        */
        throw new UnsupportedOperationException("Method not decompiled: com.local.workbench.core.ModuleRegistry.entryExists(com.local.workbench.core.ModuleRegistry$SourceDir, java.lang.String):boolean");
    }

    private static long lastModifiedOf(File file) {
        if (file != null) {
            try {
                if (file.exists()) {
                    return file.lastModified();
                }
                return 0L;
            } catch (Throwable th) {
                return 0L;
            }
        }
        return 0L;
    }

    private static byte[] readAll(InputStream inputStream) {
        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
        try {
            try {
                byte[] bArr = new byte[4096];
                while (true) {
                    int i = inputStream.read(bArr);
                    if (i <= 0) {
                        break;
                    }
                    byteArrayOutputStream.write(bArr, 0, i);
                }
                if (inputStream != null) {
                    inputStream.close();
                }
            } catch (Throwable th) {
                if (inputStream != null) {
                    inputStream.close();
                }
            }
        } catch (Throwable th2) {
        }
        return byteArrayOutputStream.toByteArray();
    }

    private static byte[] readFile(File file) {
        try {
            return readAll(new FileInputStream(file));
        } catch (Throwable th) {
            return null;
        }
    }
}
