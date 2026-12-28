package com.local.workbench.kernel;

import com.local.workbench.core.SemVer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class PluginManifest {
    public static final String CATEGORY_BUSINESS = "business";
    public static final String CATEGORY_SYSTEM = "system";
    public final String category;
    public final List<Dependency> dependencies;
    public final Effects effects;
    public final List<EventDef> events;
    public final boolean experimental;
    public final boolean homeQuick;
    public final String homeStatus;
    public final String id;
    public final JSONObject name;
    public final List<ServiceDef> services;
    public final List<ToolDef> tools;
    public final String version;
    private static final Pattern SEMVER_PATTERN = Pattern.compile("^\\d+\\.\\d+\\.\\d+(?:-[0-9A-Za-z.-]+)?(?:\\+[0-9A-Za-z.-]+)?$");
    private static final Pattern PLUGIN_ID_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{1,31}$");
    private static final Pattern TABLE_NAME_PATTERN = Pattern.compile("^p_[a-z0-9][a-z0-9_-]{0,62}$");
    private static final Pattern COLLECTION_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{0,31}(:[a-z][a-z0-9-]{0,63})?$");
    private static final Pattern TABLE_SUFFIX_PATTERN = Pattern.compile("^[a-z][a-z0-9_]*$");
    private static final Pattern TOOL_KEY_PATTERN = Pattern.compile("^[A-Za-z][A-Za-z0-9_]{0,63}$");
    private static final Set<String> TOOL_TYPES = new HashSet(Arrays.asList("string", "number", "boolean", "json"));
    private static final Pattern STATUS_ID_PATTERN = Pattern.compile("^[a-z][a-z0-9-]{1,31}\\.[a-z][a-z0-9-]{0,31}$");

    public static final class ManifestException extends Exception {
        public final String code;

        public ManifestException(String str, String str2) {
            super(str2);
            this.code = str == null ? "E_MANIFEST" : str;
        }
    }

    public static final class ServiceDef {
        public final JSONObject description;
        public final String id;
        public final String version;

        public ServiceDef(String str, String str2, JSONObject jSONObject) {
            this.id = str;
            this.version = str2;
            this.description = jSONObject == null ? new JSONObject() : jSONObject;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("version", this.version);
                jSONObject.put("description", this.description);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class EventDef {
        public final JSONObject description;
        public final String id;
        public final String version;

        public EventDef(String str, String str2, JSONObject jSONObject) {
            this.id = str;
            this.version = str2;
            this.description = jSONObject == null ? new JSONObject() : jSONObject;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("version", this.version);
                jSONObject.put("description", this.description);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class ToolDef {
        public final String id;
        public final JSONObject input;
        public final JSONObject name;
        public final JSONObject output;
        public final String version;

        public ToolDef(String str, String str2, JSONObject jSONObject, JSONObject jSONObject2, JSONObject jSONObject3) {
            this.id = str;
            this.version = str2;
            this.name = jSONObject == null ? new JSONObject() : jSONObject;
            this.input = jSONObject2 == null ? new JSONObject() : jSONObject2;
            this.output = jSONObject3 == null ? new JSONObject() : jSONObject3;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("version", this.version);
                jSONObject.put("name", this.name);
                jSONObject.put("input", this.input);
                jSONObject.put("output", this.output);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class Dependency {
        public final String id;
        public final boolean optional;
        public final String version;

        public Dependency(String str, String str2, boolean z) {
            this.id = str;
            this.version = str2;
            this.optional = z;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("version", this.version);
                jSONObject.put("optional", this.optional);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class Effects {
        public final List<String> collections;
        public final List<String> tables;

        public Effects(List<String> list, List<String> list2) {
            this.tables = list == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList(list));
            this.collections = list2 == null ? Collections.emptyList() : Collections.unmodifiableList(new ArrayList(list2));
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            JSONArray jSONArray = new JSONArray();
            for (int i = 0; i < this.tables.size(); i++) {
                jSONArray.put(this.tables.get(i));
            }
            JSONArray jSONArray2 = new JSONArray();
            for (int i2 = 0; i2 < this.collections.size(); i2++) {
                jSONArray2.put(this.collections.get(i2));
            }
            try {
                jSONObject.put("tables", jSONArray);
                jSONObject.put("collections", jSONArray2);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class UiFields {
        public final String category;
        public final boolean experimental;
        public final boolean homeQuick;
        public final String homeStatus;

        private UiFields(String str, boolean z, boolean z2, String str2) {
            this.category = str;
            this.experimental = z;
            this.homeQuick = z2;
            this.homeStatus = str2;
        }
    }

    private PluginManifest(String str, String str2, JSONObject jSONObject, List<ServiceDef> list, List<EventDef> list2, List<ToolDef> list3, List<Dependency> list4, Effects effects, UiFields uiFields) {
        this.id = str;
        this.version = str2;
        this.name = jSONObject == null ? new JSONObject() : jSONObject;
        this.services = Collections.unmodifiableList(list);
        this.events = Collections.unmodifiableList(list2);
        this.tools = Collections.unmodifiableList(list3);
        this.dependencies = Collections.unmodifiableList(list4);
        this.effects = effects;
        uiFields = uiFields == null ? new UiFields(CATEGORY_BUSINESS, false, true, null) : uiFields;
        this.category = uiFields.category;
        this.experimental = uiFields.experimental;
        this.homeQuick = uiFields.homeQuick;
        this.homeStatus = uiFields.homeStatus;
    }

    public static PluginManifest parse(JSONObject jSONObject) throws ManifestException {
        return parse(jSONObject, null, null, null);
    }

    public static PluginManifest parse(JSONObject jSONObject, Set<String> set, Set<String> set2, Set<String> set3) throws ManifestException {
        String str;
        String str2;
        String str3;
        String str4;
        ArrayList arrayList;
        String str5;
        String str6;
        String str7;
        String str8;
        String str9;
        String str10;
        ArrayList arrayList2;
        String str11;
        String str12;
        if (jSONObject == null) {
            throw new ManifestException("E_MANIFEST", "清单为空");
        }
        String str13 = "id";
        String str14 = "";
        String strTrim = jSONObject.optString("id", "").trim();
        if (strTrim.length() == 0) {
            throw new ManifestException("E_MANIFEST", "缺少 id");
        }
        if (!PLUGIN_ID_PATTERN.matcher(strTrim).matches()) {
            throw new ManifestException("E_MANIFEST", "id 不合法（^[a-z][a-z0-9-]{1,31}$）");
        }
        String str15 = "version";
        String strTrim2 = jSONObject.optString("version", "").trim();
        if (isSemver(strTrim2)) {
            JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("name");
            if (jSONObjectOptJSONObject == null) {
                jSONObjectOptJSONObject = new JSONObject();
            }
            JSONObject jSONObject2 = jSONObjectOptJSONObject;
            try {
                if (jSONObject2.optString("zh", "").trim().length() == 0) {
                    jSONObject2.put("zh", strTrim);
                }
            } catch (Throwable th) {
            }
            ArrayList arrayList3 = new ArrayList();
            JSONArray jSONArrayOptJSONArray = jSONObject.optJSONArray("services");
            String str16 = "E_MANIFEST_DUPLICATE_ID";
            String str17 = "zh";
            String str18 = "name";
            String str19 = ".";
            String str20 = "] 缺少 id";
            String str21 = "] 不是对象";
            if (jSONArrayOptJSONArray == null) {
                str = "] 不是对象";
                str2 = "id";
            } else {
                int i = 0;
                while (true) {
                    String str22 = str21;
                    if (i >= jSONArrayOptJSONArray.length()) {
                        str2 = str13;
                        str = str22;
                        break;
                    }
                    JSONObject jSONObjectOptJSONObject2 = jSONArrayOptJSONArray.optJSONObject(i);
                    JSONArray jSONArray = jSONArrayOptJSONArray;
                    if (jSONObjectOptJSONObject2 == null) {
                        throw new ManifestException("E_MANIFEST", "services[" + i + str22);
                    }
                    String str23 = str13;
                    String strTrim3 = jSONObjectOptJSONObject2.optString(str13, "").trim();
                    if (strTrim3.length() == 0) {
                        throw new ManifestException("E_MANIFEST", "services[" + i + "] 缺少 id");
                    }
                    if (!strTrim3.startsWith(strTrim + ".")) {
                        throw new ManifestException("E_MANIFEST", "服务 id 必须以 " + strTrim + ". 开头：" + strTrim3);
                    }
                    String strTrim4 = jSONObjectOptJSONObject2.optString("version", strTrim2).trim();
                    if (!isSemver(strTrim4)) {
                        throw new ManifestException("E_MANIFEST", "服务 version 必须是 semver：" + strTrim3);
                    }
                    if (set != 0 && !set.add(strTrim3)) {
                        throw new ManifestException("E_MANIFEST_DUPLICATE_ID", "服务 id 全局重复：" + strTrim3);
                    }
                    arrayList3.add(new ServiceDef(strTrim3, strTrim4, jSONObjectOptJSONObject2.optJSONObject("description")));
                    i++;
                    str21 = str22;
                    jSONArrayOptJSONArray = jSONArray;
                    str13 = str23;
                }
            }
            ArrayList arrayList4 = new ArrayList();
            JSONArray jSONArrayOptJSONArray2 = jSONObject.optJSONArray("events");
            if (jSONArrayOptJSONArray2 == null) {
                str3 = "version";
                str4 = strTrim2;
                arrayList = arrayList3;
                str5 = str2;
                str6 = str;
                str7 = "";
            } else {
                int i2 = 0;
                while (true) {
                    String str24 = str;
                    if (i2 >= jSONArrayOptJSONArray2.length()) {
                        str3 = str15;
                        arrayList = arrayList3;
                        str5 = str2;
                        str7 = str14;
                        str4 = strTrim2;
                        str6 = str24;
                        break;
                    }
                    JSONObject jSONObjectOptJSONObject3 = jSONArrayOptJSONArray2.optJSONObject(i2);
                    JSONArray jSONArray2 = jSONArrayOptJSONArray2;
                    if (jSONObjectOptJSONObject3 == null) {
                        throw new ManifestException("E_MANIFEST", "events[" + i2 + str24);
                    }
                    ArrayList arrayList5 = arrayList3;
                    String str25 = str2;
                    String str26 = str14;
                    String strTrim5 = jSONObjectOptJSONObject3.optString(str25, str14).trim();
                    if (strTrim5.length() == 0) {
                        throw new ManifestException("E_MANIFEST", "events[" + i2 + "] 缺少 id");
                    }
                    if (!strTrim5.startsWith(strTrim + ".")) {
                        throw new ManifestException("E_MANIFEST", "事件 id 必须以 " + strTrim + ". 开头：" + strTrim5);
                    }
                    String strTrim6 = jSONObjectOptJSONObject3.optString(str15, strTrim2).trim();
                    if (!isSemver(strTrim6)) {
                        throw new ManifestException("E_MANIFEST", "事件 version 必须是 semver：" + strTrim5);
                    }
                    String str27 = str15;
                    String str28 = strTrim2;
                    if (set2 != null && !set2.add(strTrim5)) {
                        throw new ManifestException("E_MANIFEST_DUPLICATE_ID", "事件 id 全局重复：" + strTrim5);
                    }
                    arrayList4.add(new EventDef(strTrim5, strTrim6, jSONObjectOptJSONObject3.optJSONObject("description")));
                    i2++;
                    jSONArrayOptJSONArray2 = jSONArray2;
                    str = str24;
                    strTrim2 = str28;
                    str15 = str27;
                    str14 = str26;
                    str2 = str25;
                    arrayList3 = arrayList5;
                }
            }
            ArrayList arrayList6 = new ArrayList();
            JSONArray jSONArrayOptJSONArray3 = jSONObject.optJSONArray("tools");
            if (jSONArrayOptJSONArray3 == null) {
                str8 = str5;
                str9 = str3;
                str10 = str7;
                arrayList2 = arrayList4;
                str11 = str4;
            } else {
                int i3 = 0;
                while (i3 < jSONArrayOptJSONArray3.length()) {
                    JSONObject jSONObjectOptJSONObject4 = jSONArrayOptJSONArray3.optJSONObject(i3);
                    if (jSONObjectOptJSONObject4 == null) {
                        throw new ManifestException("E_MANIFEST", "tools[" + i3 + str6);
                    }
                    String str29 = str7;
                    JSONArray jSONArray3 = jSONArrayOptJSONArray3;
                    String strTrim7 = jSONObjectOptJSONObject4.optString(str5, str29).trim();
                    if (strTrim7.length() == 0) {
                        throw new ManifestException("E_MANIFEST", "tools[" + i3 + str20);
                    }
                    String str30 = str20;
                    if (!strTrim7.startsWith(strTrim + str19)) {
                        throw new ManifestException("E_MANIFEST", "工具 id 必须以 " + strTrim + ". 开头：" + strTrim7);
                    }
                    String str31 = str4;
                    String str32 = str19;
                    String str33 = str3;
                    String strTrim8 = jSONObjectOptJSONObject4.optString(str33, str31).trim();
                    if (!isSemver(strTrim8)) {
                        throw new ManifestException("E_MANIFEST", "工具 version 必须是 semver：" + strTrim7);
                    }
                    ArrayList arrayList7 = arrayList4;
                    str20 = str30;
                    if (set3 != null && !set3.add(strTrim7)) {
                        throw new ManifestException(str16, "工具 id 全局重复：" + strTrim7);
                    }
                    String str34 = str18;
                    String str35 = str16;
                    JSONObject jSONObjectOptJSONObject5 = jSONObjectOptJSONObject4.optJSONObject(str34);
                    if (jSONObjectOptJSONObject5 != null) {
                        String str36 = str17;
                        if (jSONObjectOptJSONObject5.optString(str36, str29).trim().length() != 0) {
                            str17 = str36;
                            checkTypeMap("tools[" + i3 + "].input", jSONObjectOptJSONObject4.optJSONObject("input"));
                            checkTypeMap("tools[" + i3 + "].output", jSONObjectOptJSONObject4.optJSONObject("output"));
                            arrayList6.add(new ToolDef(strTrim7, strTrim8, jSONObjectOptJSONObject5, jSONObjectOptJSONObject4.optJSONObject("input"), jSONObjectOptJSONObject4.optJSONObject("output")));
                            i3++;
                            jSONArrayOptJSONArray3 = jSONArray3;
                            str16 = str35;
                            str19 = str32;
                            arrayList4 = arrayList7;
                            str4 = str31;
                            str3 = str33;
                            str5 = str5;
                            str18 = str34;
                            str7 = str29;
                        }
                    }
                    throw new ManifestException("E_MANIFEST", "tools[" + i3 + "].name 缺少 zh：" + strTrim7);
                }
                str8 = str5;
                str9 = str3;
                str10 = str7;
                arrayList2 = arrayList4;
                str11 = str4;
            }
            ArrayList arrayList8 = new ArrayList();
            JSONArray jSONArrayOptJSONArray4 = jSONObject.optJSONArray("dependencies");
            if (jSONArrayOptJSONArray4 != 0) {
                int i4 = 0;
                while (i4 < jSONArrayOptJSONArray4.length()) {
                    JSONObject jSONObjectOptJSONObject6 = jSONArrayOptJSONArray4.optJSONObject(i4);
                    if (jSONObjectOptJSONObject6 != null) {
                        str12 = str8;
                    } else {
                        String strTrim9 = jSONArrayOptJSONArray4.optString(i4, str10).trim();
                        if (strTrim9.length() == 0) {
                            throw new ManifestException("E_MANIFEST", "dependencies[" + i4 + str6);
                        }
                        JSONObject jSONObject3 = new JSONObject();
                        str12 = str8;
                        try {
                            jSONObject3.put(str12, strTrim9);
                        } catch (Throwable th2) {
                        }
                        jSONObjectOptJSONObject6 = jSONObject3;
                    }
                    String strTrim10 = jSONObjectOptJSONObject6.optString(str12, str10).trim();
                    if (strTrim10.length() == 0) {
                        throw new ManifestException("E_MANIFEST", "dependencies[" + i4 + str20);
                    }
                    if (!PLUGIN_ID_PATTERN.matcher(strTrim10).matches()) {
                        throw new ManifestException("E_MANIFEST", "依赖 id 不合法：" + strTrim10);
                    }
                    if (strTrim10.equals(strTrim)) {
                        throw new ManifestException("E_MANIFEST", "插件不能依赖自己：" + strTrim10);
                    }
                    String str37 = str9;
                    String strTrim11 = jSONObjectOptJSONObject6.optString(str37, "*").trim();
                    if (!isVersionRange(strTrim11)) {
                        throw new ManifestException("E_MANIFEST", "依赖 version 不是合法版本范围：" + strTrim11);
                    }
                    arrayList8.add(new Dependency(strTrim10, strTrim11, readOptional(jSONObjectOptJSONObject6)));
                    i4++;
                    str8 = str12;
                    str9 = str37;
                }
            }
            ArrayList arrayList9 = new ArrayList();
            ArrayList arrayList10 = new ArrayList();
            JSONObject jSONObjectOptJSONObject7 = jSONObject.optJSONObject("effects");
            if (jSONObjectOptJSONObject7 != null) {
                JSONArray jSONArrayOptJSONArray5 = jSONObjectOptJSONObject7.optJSONArray("tables");
                if (jSONArrayOptJSONArray5 != null) {
                    for (int i5 = 0; i5 < jSONArrayOptJSONArray5.length(); i5++) {
                        String strTrim12 = jSONArrayOptJSONArray5.optString(i5, str10).trim();
                        if (!isPluginTableOf(strTrim12, strTrim)) {
                            throw new ManifestException("E_MANIFEST", "effects.tables 里的表必须形如 " + pluginTablePrefix(strTrim) + "[a-z][a-z0-9_]*：" + strTrim12);
                        }
                        if (!arrayList9.contains(strTrim12)) {
                            arrayList9.add(strTrim12);
                        }
                    }
                }
                JSONArray jSONArrayOptJSONArray6 = jSONObjectOptJSONObject7.optJSONArray("collections");
                if (jSONArrayOptJSONArray6 != null) {
                    for (int i6 = 0; i6 < jSONArrayOptJSONArray6.length(); i6++) {
                        String strTrim13 = jSONArrayOptJSONArray6.optString(i6, str10).trim();
                        if (!strTrim13.startsWith(strTrim + ":")) {
                            throw new ManifestException("E_MANIFEST", "effects.collections 里的集合必须以 " + strTrim + ": 开头：" + strTrim13);
                        }
                        if (!COLLECTION_PATTERN.matcher(strTrim13).matches()) {
                            throw new ManifestException("E_MANIFEST", "effects.collections 里的集合名不合法：" + strTrim13);
                        }
                        if (!arrayList10.contains(strTrim13)) {
                            arrayList10.add(strTrim13);
                        }
                    }
                }
            }
            return new PluginManifest(strTrim, str11, jSONObject2, arrayList, arrayList2, arrayList6, arrayList8, new Effects(arrayList9, arrayList10), readUiFields(jSONObject, strTrim));
        }
        throw new ManifestException("E_MANIFEST", "version 必须是 semver（形如 1.0.0）");
    }

    public static UiFields readUiFields(JSONObject jSONObject, String str) throws ManifestException {
        String str2;
        boolean zBooleanValue;
        String str3;
        if (jSONObject == null) {
            throw new ManifestException("E_MANIFEST", "清单为空");
        }
        String strTrim = str == null ? "" : str.trim();
        if (strTrim.length() == 0) {
            strTrim = jSONObject.optString("id", "").trim();
        }
        if (!jSONObject.has("category")) {
            str2 = CATEGORY_BUSINESS;
        } else {
            Object objOpt = jSONObject.opt("category");
            if (!(objOpt instanceof String)) {
                throw new ManifestException("E_MANIFEST", "category 必须是字符串（business | system）");
            }
            String str4 = (String) objOpt;
            if (!CATEGORY_BUSINESS.equals(str4) && !"system".equals(str4)) {
                throw new ManifestException("E_MANIFEST", "category 只能是 business | system：" + str4);
            }
            str2 = str4;
        }
        if (!jSONObject.has("experimental")) {
            zBooleanValue = false;
        } else {
            Object objOpt2 = jSONObject.opt("experimental");
            if (!(objOpt2 instanceof Boolean)) {
                throw new ManifestException("E_MANIFEST", "experimental 必须是布尔");
            }
            zBooleanValue = ((Boolean) objOpt2).booleanValue();
        }
        JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("slots");
        JSONObject jSONObjectOptJSONObject2 = jSONObjectOptJSONObject == null ? null : jSONObjectOptJSONObject.optJSONObject("home");
        boolean zBooleanValue2 = true;
        if (jSONObjectOptJSONObject2 == null) {
            str3 = null;
        } else {
            if (jSONObjectOptJSONObject2.has("quick")) {
                Object objOpt3 = jSONObjectOptJSONObject2.opt("quick");
                if (!(objOpt3 instanceof Boolean)) {
                    throw new ManifestException("E_MANIFEST", "slots.home.quick 必须是布尔");
                }
                zBooleanValue2 = ((Boolean) objOpt3).booleanValue();
            }
            if (!jSONObjectOptJSONObject2.has("status")) {
                str3 = null;
            } else {
                Object objOpt4 = jSONObjectOptJSONObject2.opt("status");
                if (!(objOpt4 instanceof String)) {
                    throw new ManifestException("E_MANIFEST", "slots.home.status 必须是字符串");
                }
                String str5 = (String) objOpt4;
                if (!STATUS_ID_PATTERN.matcher(str5).matches()) {
                    throw new ManifestException("E_MANIFEST", "slots.home.status 格式不合法（必须形如 <模块id>.<名称>）：" + str5);
                }
                if (!str5.startsWith(strTrim + ".")) {
                    throw new ManifestException("E_MANIFEST", "slots.home.status 必须以 " + strTrim + ". 开头：" + str5);
                }
                str3 = str5;
            }
        }
        return new UiFields(str2, zBooleanValue, zBooleanValue2, str3);
    }

    public static boolean isSemver(String str) {
        return SemVer.isValid(str == null ? null : str.trim());
    }

    public static boolean isVersionRange(String str) {
        return SemVer.isValidConstraint(str);
    }

    public static boolean satisfies(String str, String str2) {
        if (str == null) {
            return true;
        }
        String strTrim = str.trim();
        if (strTrim.length() == 0 || "*".equals(strTrim)) {
            return true;
        }
        return SemVer.satisfies(str2 == null ? "" : str2.trim(), strTrim);
    }

    public static int compare(String str, String str2) {
        return SemVer.compare(str, str2);
    }

    public static String pluginTablePrefix(String str) {
        if (str == null || str.length() == 0) {
            return "p___";
        }
        return "p_" + str.replace('-', '_') + "__";
    }

    public static boolean isPluginTable(String str) {
        if (str == null) {
            return false;
        }
        return TABLE_NAME_PATTERN.matcher(str).matches();
    }

    public static boolean isPluginTableOf(String str, String str2) {
        if (!isPluginTable(str)) {
            return false;
        }
        String strReplace = str.replace('-', '_');
        String strPluginTablePrefix = pluginTablePrefix(str2);
        if (strReplace.length() <= strPluginTablePrefix.length() || !strReplace.startsWith(strPluginTablePrefix)) {
            return false;
        }
        return TABLE_SUFFIX_PATTERN.matcher(strReplace.substring(strPluginTablePrefix.length())).matches();
    }

    private static boolean readOptional(JSONObject jSONObject) {
        Object objOpt;
        if (jSONObject == null || (objOpt = jSONObject.opt("optional")) == null || objOpt == JSONObject.NULL) {
            return false;
        }
        if (objOpt instanceof Boolean) {
            return ((Boolean) objOpt).booleanValue();
        }
        return true;
    }

    private static void checkTypeMap(String str, JSONObject jSONObject) throws ManifestException {
        if (jSONObject == null) {
            return;
        }
        Iterator<String> itKeys = jSONObject.keys();
        while (itKeys.hasNext()) {
            String next = itKeys.next();
            if (!TOOL_KEY_PATTERN.matcher(next).matches()) {
                throw new ManifestException("E_MANIFEST", str + " 的键名不合法：" + next);
            }
            String strOptString = jSONObject.optString(next, "");
            if (!TOOL_TYPES.contains(strOptString)) {
                throw new ManifestException("E_MANIFEST", str + " 的类型只能是 string|number|boolean|json：" + strOptString);
            }
        }
    }

    public static boolean isPluginCollectionOf(String str, String str2) {
        if (str == null || str2 == null || str2.length() == 0 || !str.startsWith(str2 + ":")) {
            return false;
        }
        return COLLECTION_PATTERN.matcher(str).matches();
    }

    public static boolean isPluginSettingKeyOf(String str, String str2) {
        if (str == null || str2 == null || str2.length() == 0) {
            return false;
        }
        return str.startsWith("module:" + str2 + ":");
    }

    public static boolean isPluginStateKeyOf(String str, String str2) {
        if (str == null || str2 == null || str2.length() == 0) {
            return false;
        }
        return str.startsWith(new StringBuilder().append(str2).append(".").toString()) || str.startsWith(new StringBuilder().append(str2).append(":").toString());
    }

    public ServiceDef service(String str) {
        for (int i = 0; i < this.services.size(); i++) {
            if (this.services.get(i).id.equals(str)) {
                return this.services.get(i);
            }
        }
        return null;
    }

    public EventDef event(String str) {
        for (int i = 0; i < this.events.size(); i++) {
            if (this.events.get(i).id.equals(str)) {
                return this.events.get(i);
            }
        }
        return null;
    }

    public ToolDef tool(String str) {
        for (int i = 0; i < this.tools.size(); i++) {
            if (this.tools.get(i).id.equals(str)) {
                return this.tools.get(i);
            }
        }
        return null;
    }

    public String category() {
        return this.category;
    }

    public boolean experimental() {
        return this.experimental;
    }

    public boolean homeQuick() {
        return this.homeQuick;
    }

    public String homeStatus() {
        return this.homeStatus;
    }
}
