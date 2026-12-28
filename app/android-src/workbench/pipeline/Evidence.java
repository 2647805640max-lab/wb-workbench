package com.local.workbench.pipeline;

import com.local.workbench.MagnetPlayerActivity;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Evidence {
    public static final String KIND_NEWS = "news";
    public static final String KIND_NOTE = "note";
    public static final int TEXT_PREVIEW_MAX_CHARS = 300;
    public final String checksum;
    public final String flags;
    public final String id;
    public final String kind;
    public final String ref;
    public final double score;
    public final String sourceId;
    public final String text;
    public final long time;
    public final String title;
    public final boolean truncated;

    public Evidence(String str, String str2, String str3, String str4, String str5, String str6, double d, String str7) {
        this(str, str2, str3, str4, str5, str6, d, str7, 0L);
    }

    public Evidence(String str, String str2, String str3, String str4, String str5, String str6, double d, String str7, long j) {
        this(str, str2, str3, str4, str5, str6, d, str7, j, false, "");
    }

    public Evidence(String str, String str2, String str3, String str4, String str5, String str6, double d, String str7, long j, boolean z, String str8) {
        this.id = str == null ? "" : str;
        this.sourceId = str2 == null ? "" : str2;
        this.kind = str3 == null ? "note" : str3;
        this.title = str4 == null ? "" : str4;
        this.ref = str5 == null ? "" : str5;
        this.text = str6 == null ? "" : str6;
        this.score = d;
        this.checksum = str7 == null ? "" : str7;
        this.time = j;
        this.truncated = z;
        this.flags = str8 == null ? "" : str8;
    }

    public boolean hasTime() {
        return this.time > 0;
    }

    public boolean isNews() {
        return "news".equals(this.kind);
    }

    public JSONObject toJson() {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("id", this.id);
            jSONObject.put("sourceId", this.sourceId);
            jSONObject.put("kind", this.kind);
            jSONObject.put(MagnetPlayerActivity.EXTRA_TITLE, this.title);
            jSONObject.put("ref", this.ref);
            jSONObject.put("score", Math.round(this.score * 1000.0d) / 1000.0d);
            jSONObject.put("checksum", this.checksum);
            jSONObject.put("time", this.time);
            jSONObject.put(PayloadGuard.FLAG_TRUNCATED, this.truncated);
            jSONObject.put("flags", this.flags);
            jSONObject.put("text", previewText());
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public String previewText() {
        if (this.text == null) {
            return "";
        }
        return this.text.length() <= 300 ? this.text : this.text.substring(0, 299) + "…";
    }

    public String toString() {
        return this.kind + ":" + this.id + " (" + this.sourceId + ") " + this.score;
    }
}
