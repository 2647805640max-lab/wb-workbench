package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class SystemState {
    public static final String KIND_KNOWLEDGE_STATS = "knowledge.stats";
    public static final String KIND_NEWS_STATS = "news.stats";
    public final List<Item> items;
    public final String kind;
    public final String label;
    public final String source;
    public final Double total;
    public final String unit;

    public SystemState(String str, String str2, String str3, String str4, List<Item> list, Double d) {
        List<Item> listUnmodifiableList;
        this.kind = str == null ? "" : str;
        this.source = str2 == null ? "" : str2;
        this.label = str3;
        this.unit = str4;
        if (list == null) {
            listUnmodifiableList = Collections.emptyList();
        } else {
            listUnmodifiableList = Collections.unmodifiableList(new ArrayList(list));
        }
        this.items = listUnmodifiableList;
        this.total = d;
    }

    public SystemState(String str, String str2, List<Item> list, Double d) {
        this(str, str2, null, null, list, d);
    }

    public static SystemState count(String str, String str2, String str3, String str4, long j) {
        return new SystemState(str, str2, str3, str4, new ArrayList(), Double.valueOf(j));
    }

    public static final class Item {
        public final String label;
        public final String unit;
        public final String value;

        public Item(String str, String str2, String str3) {
            this.label = str == null ? "" : str;
            this.value = str2 == null ? "" : str2;
            this.unit = str3;
        }

        public String asText() {
            StringBuilder sb = new StringBuilder();
            sb.append(this.label);
            if (this.value != null && this.value.length() > 0) {
                if (this.label.length() > 0) {
                    sb.append(" ");
                }
                sb.append(this.value);
            }
            if (this.unit != null && this.unit.length() > 0) {
                sb.append(this.unit);
            }
            return sb.toString();
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("label", this.label);
                jSONObject.put("value", this.value);
                if (this.unit != null && this.unit.length() > 0) {
                    jSONObject.put("unit", this.unit);
                }
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }

    public String asText() {
        StringBuilder sb = new StringBuilder();
        if (this.total != null) {
            sb.append("本机共有 ").append(num(this.total.doubleValue()));
            if (this.unit != null && this.unit.length() > 0) {
                sb.append(this.unit);
            }
            if (this.label != null && this.label.length() > 0) {
                sb.append(this.label);
            }
        }
        if (this.items != null && !this.items.isEmpty()) {
            StringBuilder sb2 = new StringBuilder();
            for (int i = 0; i < this.items.size(); i++) {
                Item item = this.items.get(i);
                if (item != null) {
                    String strAsText = item.asText();
                    if (strAsText.length() != 0) {
                        if (sb2.length() > 0) {
                            sb2.append("、");
                        }
                        sb2.append(strAsText);
                    }
                }
            }
            if (sb2.length() > 0) {
                if (sb.length() > 0) {
                    sb.append("（").append((CharSequence) sb2).append("）");
                } else {
                    sb.append((CharSequence) sb2);
                }
            }
        }
        if (sb.length() == 0) {
            sb.append("（无状态数据）");
        }
        return sb.toString();
    }

    public JSONObject toJson() {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("kind", this.kind);
            jSONObject.put("source", this.source);
            if (this.label != null && this.label.length() > 0) {
                jSONObject.put("label", this.label);
            }
            if (this.unit != null && this.unit.length() > 0) {
                jSONObject.put("unit", this.unit);
            }
            if (this.total != null) {
                jSONObject.put("total", this.total.doubleValue());
            }
            JSONArray jSONArray = new JSONArray();
            for (int i = 0; i < this.items.size(); i++) {
                Item item = this.items.get(i);
                if (item != null) {
                    jSONArray.put(item.toJson());
                }
            }
            jSONObject.put("items", jSONArray);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    private static String num(double d) {
        if (d == Math.floor(d) && !Double.isInfinite(d)) {
            return String.valueOf((long) d);
        }
        return String.format(Locale.US, "%.2f", Double.valueOf(d));
    }

    public String toString() {
        return this.kind + " " + asText();
    }
}
