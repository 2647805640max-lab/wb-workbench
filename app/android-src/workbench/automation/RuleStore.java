package com.local.workbench.automation;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class RuleStore {
    public static final int MAX_HISTORY = 200;
    public static final int MAX_RULES = 50;
    private final File dir;

    public RuleStore(File file) {
        this.dir = file == null ? null : new File(file, "rules");
        if (this.dir == null || this.dir.isDirectory()) {
            return;
        }
        this.dir.mkdirs();
    }

    public static RuleStore forFiles(File file) {
        return new RuleStore(file);
    }

    public File dir() {
        return this.dir;
    }

    private File rulesFile() {
        if (this.dir == null) {
            return null;
        }
        return new File(this.dir, "rules.json");
    }

    private File historyFile() {
        if (this.dir == null) {
            return null;
        }
        return new File(this.dir, "history.jsonl");
    }

    public List<Rule> load() {
        ArrayList arrayList = new ArrayList();
        File fileRulesFile = rulesFile();
        if (fileRulesFile == null || !fileRulesFile.isFile()) {
            return arrayList;
        }
        BufferedReader bufferedReader = null;
        try {
            try {
                BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(fileRulesFile), "UTF-8"));
                try {
                    StringBuilder sb = new StringBuilder();
                    while (true) {
                        String line = bufferedReader2.readLine();
                        if (line == null) {
                            break;
                        }
                        sb.append(line).append('\n');
                    }
                    JSONArray jSONArrayOptJSONArray = new JSONObject(sb.toString()).optJSONArray("rules");
                    if (jSONArrayOptJSONArray != null) {
                        for (int i = 0; i < jSONArrayOptJSONArray.length() && arrayList.size() < 50; i++) {
                            JSONObject jSONObjectOptJSONObject = jSONArrayOptJSONArray.optJSONObject(i);
                            if (jSONObjectOptJSONObject != null) {
                                arrayList.add(Rule.fromJson(jSONObjectOptJSONObject));
                            }
                        }
                    }
                    bufferedReader2.close();
                } catch (Throwable th) {
                    bufferedReader = bufferedReader2;
                    if (bufferedReader != null) {
                        bufferedReader.close();
                    }
                    return arrayList;
                }
            } catch (Throwable th2) {
            }
        } catch (Throwable th3) {
        }
        return arrayList;
    }

    public boolean save(List<Rule> list) {
        File fileRulesFile = rulesFile();
        if (fileRulesFile == null) {
            return false;
        }
        JSONArray jSONArray = new JSONArray();
        if (list != null) {
            try {
                for (Rule rule : list) {
                    if (rule != null && jSONArray.length() < 50) {
                        jSONArray.put(rule.toJson());
                    }
                }
            } catch (Throwable th) {
            }
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("rules", jSONArray);
            jSONObject.put("updatedAt", System.currentTimeMillis());
        } catch (Throwable th2) {
        }
        return writeAtomic(fileRulesFile, jSONObject.toString());
    }

    public boolean upsert(Rule rule) {
        boolean z;
        if (rule == null) {
            return false;
        }
        if (rule.id == null || rule.id.trim().length() == 0) {
            rule.id = "r-" + Long.toString(System.currentTimeMillis(), 36);
        }
        List<Rule> listLoad = load();
        int i = 0;
        while (true) {
            if (i >= listLoad.size()) {
                z = false;
                break;
            }
            if (rule.id.equals(listLoad.get(i).id)) {
                listLoad.set(i, rule);
                z = true;
                break;
            }
            i++;
        }
        if (!z) {
            if (listLoad.size() >= 50) {
                return false;
            }
            listLoad.add(rule);
        }
        return save(listLoad);
    }

    public boolean remove(String str) {
        List<Rule> listLoad = load();
        for (int i = 0; i < listLoad.size(); i++) {
            if (listLoad.get(i).id.equals(str)) {
                listLoad.remove(i);
                return save(listLoad);
            }
        }
        return false;
    }

    public void appendHistory(String str, String str2, boolean z, String str3, long j) {
        File fileHistoryFile = historyFile();
        if (fileHistoryFile == null) {
            return;
        }
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("ruleId", str);
            jSONObject.put("ruleName", str2);
            jSONObject.put("ok", z);
            if (str3 == null) {
                str3 = "";
            }
            jSONObject.put("message", str3);
            if (j <= 0) {
                j = System.currentTimeMillis();
            }
            jSONObject.put("ts", j);
        } catch (Throwable th) {
        }
        OutputStreamWriter outputStreamWriter = null;
        try {
            try {
                OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(fileHistoryFile, true), "UTF-8");
                try {
                    outputStreamWriter2.write(jSONObject.toString());
                    outputStreamWriter2.write("\n");
                    outputStreamWriter2.flush();
                    outputStreamWriter2.close();
                } catch (Throwable th2) {
                    outputStreamWriter = outputStreamWriter2;
                    if (outputStreamWriter != null) {
                        outputStreamWriter.close();
                    }
                    trimHistory();
                }
            } catch (Throwable th3) {
            }
        } catch (Throwable th4) {
        }
        trimHistory();
    }

    private void trimHistory() {
        File fileHistoryFile = historyFile();
        if (fileHistoryFile == null || !fileHistoryFile.isFile() || fileHistoryFile.length() < 262144) {
            return;
        }
        try {
            ArrayList arrayList = new ArrayList();
            BufferedReader bufferedReader = new BufferedReader(new InputStreamReader(new FileInputStream(fileHistoryFile), "UTF-8"));
            while (true) {
                String line = bufferedReader.readLine();
                if (line == null) {
                    break;
                } else {
                    arrayList.add(line);
                }
            }
            bufferedReader.close();
            OutputStreamWriter outputStreamWriter = new OutputStreamWriter(new FileOutputStream(fileHistoryFile, false), "UTF-8");
            for (int iMax = Math.max(0, arrayList.size() - 200); iMax < arrayList.size(); iMax++) {
                outputStreamWriter.write((String) arrayList.get(iMax));
                outputStreamWriter.write("\n");
            }
            outputStreamWriter.close();
        } catch (Throwable th) {
        }
    }

    /* JADX WARN: Code duplicated, block: B:22:0x0045  */
    public JSONArray recentHistory(int i) {
        int size;
        JSONArray jSONArray = new JSONArray();
        File fileHistoryFile = historyFile();
        if (fileHistoryFile == null || !fileHistoryFile.isFile()) {
            return jSONArray;
        }
        ArrayList arrayList = new ArrayList();
        BufferedReader bufferedReader = null;
        try {
            try {
                BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(fileHistoryFile), "UTF-8"));
                while (true) {
                    try {
                        String line = bufferedReader2.readLine();
                        if (line == null) {
                            break;
                        }
                        arrayList.add(line);
                    } catch (Throwable th) {
                        bufferedReader = bufferedReader2;
                        if (bufferedReader != null) {
                            bufferedReader.close();
                        }
                        if (i <= 0) {
                            i = 30;
                        }
                        for (size = arrayList.size() - 1; size >= 0; size--) {
                            try {
                                jSONArray.put(new JSONObject((String) arrayList.get(size)));
                            } catch (Throwable th2) {
                            }
                        }
                        return jSONArray;
                    }
                }
                bufferedReader2.close();
            } catch (Throwable th3) {
            }
        } catch (Throwable th4) {
        }
        if (i <= 0) {
            i = 30;
        }
        while (size >= 0 && jSONArray.length() < i) {
            jSONArray.put(new JSONObject((String) arrayList.get(size)));
        }
        return jSONArray;
    }

    private boolean writeAtomic(File file, String str) {
        File file2 = new File(file.getParentFile(), file.getName() + ".tmp");
        boolean z = false;
        OutputStreamWriter outputStreamWriter = null;
        try {
            OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(file2), "UTF-8");
            try {
                outputStreamWriter2.write(str);
                outputStreamWriter2.flush();
                outputStreamWriter2.close();
                if (file2.renameTo(file) || (file.delete() && file2.renameTo(file))) {
                    z = true;
                }
                if (file2.isFile()) {
                    file2.delete();
                }
                return z;
            } catch (Throwable th) {
                outputStreamWriter = outputStreamWriter2;
                if (outputStreamWriter != null) {
                    try {
                        outputStreamWriter.close();
                    } catch (Throwable th2) {
                    }
                }
                if (file2.isFile()) {
                    file2.delete();
                }
                return false;
            }
        } catch (Throwable th3) {
        }
    }
}
