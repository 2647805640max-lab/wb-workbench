package com.local.workbench.kernel;

import com.local.workbench.core.Db;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class EffectJournal {
    public static final String KIND_COLLECTION = "collection";
    private final Db db;
    public static final String KIND_TABLE = "table";
    public static final String KIND_DOC = "doc";
    public static final String KIND_CHUNK = "chunk";
    public static final String KIND_VECTOR = "vector";
    public static final String KIND_STATE = "state";
    public static final String KIND_SETTING = "setting";
    private static final String[] KINDS = {KIND_TABLE, "collection", KIND_DOC, KIND_CHUNK, KIND_VECTOR, KIND_STATE, KIND_SETTING};

    public interface Cleaner {
        int deleteChunks(String str, String str2);

        int deleteDocs(String str, String str2);

        int deleteSettings(String str);

        int deleteStates(String str);

        int deleteVectorCollections(String str, String str2);

        int deleteVectors(String str, String str2);

        int dropTable(String str, String str2);
    }

    public static final class Effect {
        public final long createdAt;
        public final long id;
        public final String kind;
        public final String pluginId;
        public final String target;

        Effect(long j, String str, String str2, String str3, long j2) {
            this.id = j;
            this.pluginId = str;
            this.kind = str2;
            this.target = str3;
            this.createdAt = j2;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("id", this.id);
                jSONObject.put("plugin", this.pluginId);
                jSONObject.put("kind", this.kind);
                jSONObject.put("target", this.target);
                jSONObject.put("created_at", this.createdAt);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public static final class DbCleaner implements Cleaner {
        private final Db db;

        public DbCleaner(Db db) {
            this.db = db;
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteVectors(String str, String str2) {
            if (str2 == null) {
                return this.db.exec("DELETE FROM vec WHERE module = ?", new Object[]{str});
            }
            return this.db.exec("DELETE FROM vec WHERE module = ? AND collection = ?", new Object[]{str, str2});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteChunks(String str, String str2) {
            if (str2 == null) {
                return this.db.exec("DELETE FROM chunk WHERE module = ?", new Object[]{str});
            }
            return this.db.exec("DELETE FROM chunk WHERE module = ? AND collection = ?", new Object[]{str, str2});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteDocs(String str, String str2) {
            if (str2 == null) {
                return this.db.exec("DELETE FROM doc WHERE module = ?", new Object[]{str});
            }
            return this.db.exec("DELETE FROM doc WHERE module = ? AND collection = ?", new Object[]{str, str2});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteVectorCollections(String str, String str2) {
            if (str2 == null) {
                return this.db.exec("DELETE FROM vec_collection WHERE module = ?", new Object[]{str});
            }
            return this.db.exec("DELETE FROM vec_collection WHERE module = ? AND collection = ?", new Object[]{str, str2});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteStates(String str) {
            return this.db.exec("DELETE FROM module_state WHERE module = ?", new Object[]{str});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int deleteSettings(String str) {
            return this.db.exec("DELETE FROM setting WHERE key LIKE ?", new Object[]{"module:" + str + ":%"});
        }

        @Override // com.local.workbench.kernel.EffectJournal.Cleaner
        public int dropTable(String str, String str2) {
            if (str2 == null || !PluginManifest.isPluginTableOf(str2, str)) {
                return 0;
            }
            return this.db.exec("DROP TABLE IF EXISTS \"" + str2 + "\"");
        }
    }

    public static final class CleanupStats {
        public int chunks;
        public int docs;
        public int settings;
        public int states;
        public int vectors;
        public final List<String> tables = new ArrayList();
        public final List<String> collections = new ArrayList();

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
                jSONObject.put("docs", this.docs);
                jSONObject.put("chunks", this.chunks);
                jSONObject.put("vectors", this.vectors);
                jSONObject.put("states", this.states);
                jSONObject.put("settings", this.settings);
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public EffectJournal(Db db) {
        this.db = db;
    }

    public static boolean belongsTo(String str, String str2, String str3) {
        if (str == null || str.length() == 0 || str2 == null || str2.length() == 0 || str3 == null || str3.length() == 0) {
            return false;
        }
        if (KIND_TABLE.equals(str2)) {
            return PluginManifest.isPluginTableOf(str3, str);
        }
        if ("collection".equals(str2) || KIND_DOC.equals(str2) || KIND_CHUNK.equals(str2) || KIND_VECTOR.equals(str2)) {
            return str3.startsWith(str + ":");
        }
        if (KIND_SETTING.equals(str2)) {
            return PluginManifest.isPluginSettingKeyOf(str3, str);
        }
        if (!KIND_STATE.equals(str2)) {
            return false;
        }
        return PluginManifest.isPluginStateKeyOf(str3, str);
    }

    public synchronized long record(String str, String str2, String str3) {
        Db.Result resultQueryResult;
        if (str != null) {
            if (str.length() != 0) {
                if (str2 == null || str3 == null || str3.length() == 0) {
                    throw new IllegalArgumentException("副作用登记缺少 kind / target");
                }
                if (!isKind(str2)) {
                    throw new IllegalArgumentException("未知副作用类型：" + str2);
                }
                if (!belongsTo(str, str2, str3)) {
                    throw new IllegalArgumentException("副作用登记的目标不属于插件 " + str + "：" + str2 + "/" + str3);
                }
                this.db.exec("INSERT OR IGNORE INTO plugin_effect(plugin_id, kind, target, created_at) VALUES(?,?,?,?)", new Object[]{str, str2, str3, Long.valueOf(System.currentTimeMillis())});
                resultQueryResult = this.db.queryResult("SELECT id FROM plugin_effect WHERE plugin_id = ? AND kind = ? AND target = ? ORDER BY id ASC", new Object[]{str, str2, str3});
                if (resultQueryResult == null || resultQueryResult.rows.isEmpty()) {
                    throw new IllegalStateException("副作用登记后查不到记录：" + str + "/" + str2 + "/" + str3);
                }
            }
        }
        throw new IllegalArgumentException("副作用登记缺少 pluginId");
        return asLong(resultQueryResult.rows.get(0)[0]);
    }

    public synchronized boolean hasEffect(String str, String str2, String str3) {
        Db.Result resultQueryResult;
        resultQueryResult = this.db.queryResult("SELECT id FROM plugin_effect WHERE plugin_id = ? AND kind = ? AND target = ?", new Object[]{str, str2, str3});
        return (resultQueryResult == null || resultQueryResult.rows.isEmpty()) ? false : true;
    }

    public synchronized List<Effect> list(String str) {
        ArrayList arrayList = new ArrayList();
        if (str == null) {
            return arrayList;
        }
        Db.Result resultQueryResult = this.db.queryResult("SELECT id, plugin_id, kind, target, created_at FROM plugin_effect WHERE plugin_id = ? ORDER BY id ASC", new Object[]{str});
        if (resultQueryResult == null) {
            return arrayList;
        }
        for (int i = 0; i < resultQueryResult.rows.size(); i++) {
            Object[] objArr = resultQueryResult.rows.get(i);
            arrayList.add(new Effect(asLong(objArr[0]), str(objArr[1]), str(objArr[2]), str(objArr[3]), asLong(objArr[4])));
        }
        return arrayList;
    }

    public synchronized JSONObject undo(String str) {
        return undo(str, null);
    }

    public synchronized JSONObject undo(String str, Cleaner cleaner) {
        return undoStats(str, cleaner).toJson();
    }

    public synchronized CleanupStats undoStats(final String str, Cleaner cleaner) {
        final CleanupStats cleanupStats = new CleanupStats();
        if (str == null) {
            return cleanupStats;
        }
        if (cleaner == null) {
            cleaner = new DbCleaner(this.db);
        }
        final Cleaner cleaner2 = cleaner;
        final List<Effect> list = list(str);
        final LinkedHashSet linkedHashSet = new LinkedHashSet();
        final LinkedHashSet linkedHashSet2 = new LinkedHashSet();
        Db.Result resultQueryResult = this.db.queryResult("SELECT DISTINCT collection FROM vec_collection WHERE module=?", new Object[]{str});
        for (int i = 0; i < resultQueryResult.rows.size(); i++) {
            Object obj = resultQueryResult.rows.get(i)[0];
            if (obj != null && String.valueOf(obj).length() > 0) {
                linkedHashSet2.add(String.valueOf(obj));
            }
        }
        try {
            Db.Result resultQueryResult2 = this.db.queryResult("SELECT DISTINCT collection FROM doc WHERE module=?", new Object[]{str});
            for (int i2 = 0; i2 < resultQueryResult2.rows.size(); i2++) {
                Object obj2 = resultQueryResult2.rows.get(i2)[0];
                if (obj2 != null && String.valueOf(obj2).length() > 0) {
                    linkedHashSet2.add(String.valueOf(obj2));
                }
            }
        } catch (Throwable th) {
        }
        this.db.runInTransaction(new Runnable() { // from class: com.local.workbench.kernel.EffectJournal.1
            @Override // java.lang.Runnable
            public void run() {
                for (int i3 = 0; i3 < list.size(); i3++) {
                    Effect effect = (Effect) list.get(i3);
                    if ("collection".equals(effect.kind)) {
                        linkedHashSet2.add(effect.target);
                        cleanupStats.vectors += cleaner2.deleteVectors(str, effect.target);
                        cleanupStats.chunks += cleaner2.deleteChunks(str, effect.target);
                        cleanupStats.docs += cleaner2.deleteDocs(str, effect.target);
                    } else if (EffectJournal.KIND_VECTOR.equals(effect.kind)) {
                        cleanupStats.vectors += cleaner2.deleteVectors(str, null);
                    } else if (EffectJournal.KIND_CHUNK.equals(effect.kind)) {
                        cleanupStats.chunks += cleaner2.deleteChunks(str, null);
                    } else if (EffectJournal.KIND_DOC.equals(effect.kind)) {
                        cleanupStats.docs += cleaner2.deleteDocs(str, null);
                    }
                }
                cleanupStats.vectors += cleaner2.deleteVectors(str, null);
                cleanupStats.chunks += cleaner2.deleteChunks(str, null);
                cleanupStats.docs += cleaner2.deleteDocs(str, null);
                cleaner2.deleteVectorCollections(str, null);
                Iterator it = linkedHashSet2.iterator();
                while (it.hasNext()) {
                    cleaner2.deleteVectorCollections(str, (String) it.next());
                }
                cleanupStats.states += cleaner2.deleteStates(str);
                cleanupStats.settings += cleaner2.deleteSettings(str);
                for (int i4 = 0; i4 < list.size(); i4++) {
                    Effect effect2 = (Effect) list.get(i4);
                    if (EffectJournal.KIND_TABLE.equals(effect2.kind)) {
                        cleaner2.dropTable(str, effect2.target);
                        linkedHashSet.add(effect2.target);
                    }
                }
                EffectJournal.this.db.exec("DELETE FROM plugin_effect WHERE plugin_id = ?", new Object[]{str});
            }
        });
        cleanupStats.tables.addAll(linkedHashSet);
        cleanupStats.collections.addAll(linkedHashSet2);
        return cleanupStats;
    }

    public synchronized int clear(String str) {
        if (str == null) {
            return 0;
        }
        return this.db.exec("DELETE FROM plugin_effect WHERE plugin_id = ?", new Object[]{str});
    }

    public synchronized int forget(String str, String str2, String str3) {
        if (str == null || str2 == null || str3 == null) {
            return 0;
        }
        return this.db.exec("DELETE FROM plugin_effect WHERE plugin_id = ? AND kind = ? AND target = ?", new Object[]{str, str2, str3});
    }

    public static boolean isKind(String str) {
        for (int i = 0; i < KINDS.length; i++) {
            if (KINDS[i].equals(str)) {
                return true;
            }
        }
        return false;
    }

    private static String str(Object obj) {
        return obj == null ? "" : String.valueOf(obj);
    }

    private static long asLong(Object obj) {
        if (obj instanceof Number) {
            return ((Number) obj).longValue();
        }
        try {
            return Long.parseLong(String.valueOf(obj));
        } catch (Throwable th) {
            return 0L;
        }
    }
}
