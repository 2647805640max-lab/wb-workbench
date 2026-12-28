package com.local.workbench.pipeline;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class EvidencePack {
    public static final String MODE_CHAT = "chat";
    public static final String MODE_GROUNDED = "grounded";
    public final String mode;
    public final String question;
    public final List<Evidence> sources;
    public final Stats stats;

    public EvidencePack(String str, List<Evidence> list, Stats stats, String str2) {
        List<Evidence> listUnmodifiableList;
        this.question = str == null ? "" : str;
        if (list == null) {
            listUnmodifiableList = Collections.emptyList();
        } else {
            listUnmodifiableList = Collections.unmodifiableList(new ArrayList(list));
        }
        this.sources = listUnmodifiableList;
        this.stats = stats == null ? new Stats() : stats;
        this.mode = str2 == null ? "grounded" : str2;
    }

    public boolean hasEvidence() {
        return !this.sources.isEmpty();
    }

    public int evidenceChars() {
        int length = 0;
        for (int i = 0; i < this.sources.size(); i++) {
            Evidence evidence = this.sources.get(i);
            if (evidence != null && evidence.text != null) {
                length += evidence.text.length();
            }
        }
        return length;
    }

    public static EvidencePack empty(String str, Stats stats) {
        return new EvidencePack(str, new ArrayList(), stats, "grounded");
    }

    public Evidence byCitation(int i) {
        if (i < 1 || i > this.sources.size()) {
            return null;
        }
        return this.sources.get(i - 1);
    }

    public JSONObject toEventJson() {
        JSONObject jSONObject = new JSONObject();
        try {
            JSONArray jSONArray = new JSONArray();
            for (int i = 0; i < this.sources.size(); i++) {
                Evidence evidence = this.sources.get(i);
                if (evidence != null) {
                    jSONArray.put(evidence.toJson());
                }
            }
            jSONObject.put("sources", jSONArray);
            jSONObject.put("mode", this.mode);
            if (!hasEvidence()) {
                jSONObject.put("noEvidence", true);
            }
            jSONObject.put("stats", this.stats.toJson());
            if (this.stats != null && this.stats.localTotal > 0) {
                jSONObject.put("total", this.stats.localTotal);
            }
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public static final class Stats {
        public int answerTokenBudget;
        public boolean cached;
        public int candidates;
        public int droppedOverLimit;
        public long embedMs;
        public String error;
        public int estPromptTokens;
        public int filteredByScope;
        public int flaggedByGuard;
        public String guardReasons;
        public int kept;
        public int localTotal;
        public int missingFields;
        public int promptChars;
        public int rejectedByDanger;
        public int rejectedByGuard;
        public int rejectedByType;
        public double routeConfidence;
        public String routeIntent;
        public String routeLevel;
        public String routeReason;
        public String routeTrace;
        public long searchMs;
        public String timeScope = "";
        public long totalMs;
        public int truncatedByGuard;

        public Stats copy() {
            Stats stats = new Stats();
            stats.embedMs = this.embedMs;
            stats.searchMs = this.searchMs;
            stats.totalMs = this.totalMs;
            stats.candidates = this.candidates;
            stats.kept = this.kept;
            stats.promptChars = this.promptChars;
            stats.estPromptTokens = this.estPromptTokens;
            stats.answerTokenBudget = this.answerTokenBudget;
            stats.cached = this.cached;
            stats.error = this.error;
            stats.filteredByScope = this.filteredByScope;
            stats.rejectedByGuard = this.rejectedByGuard;
            stats.rejectedByType = this.rejectedByType;
            stats.rejectedByDanger = this.rejectedByDanger;
            stats.truncatedByGuard = this.truncatedByGuard;
            stats.flaggedByGuard = this.flaggedByGuard;
            stats.droppedOverLimit = this.droppedOverLimit;
            stats.missingFields = this.missingFields;
            stats.guardReasons = this.guardReasons;
            stats.localTotal = this.localTotal;
            stats.routeLevel = this.routeLevel;
            stats.routeIntent = this.routeIntent;
            stats.routeConfidence = this.routeConfidence;
            stats.routeReason = this.routeReason;
            stats.routeTrace = this.routeTrace;
            return stats;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("embedMs", this.embedMs);
                jSONObject.put("searchMs", this.searchMs);
                jSONObject.put("totalMs", this.totalMs);
                jSONObject.put("candidates", this.candidates);
                jSONObject.put("kept", this.kept);
                jSONObject.put("promptChars", this.promptChars);
                jSONObject.put("estPromptTokens", this.estPromptTokens);
                jSONObject.put("answerTokenBudget", this.answerTokenBudget);
                jSONObject.put("cached", this.cached);
                jSONObject.put("filteredByScope", this.filteredByScope);
                jSONObject.put("rejectedByGuard", this.rejectedByGuard);
                jSONObject.put("rejectedByType", this.rejectedByType);
                jSONObject.put("rejectedByDanger", this.rejectedByDanger);
                jSONObject.put("truncatedByGuard", this.truncatedByGuard);
                jSONObject.put("flaggedByGuard", this.flaggedByGuard);
                jSONObject.put("droppedOverLimit", this.droppedOverLimit);
                jSONObject.put("missingFields", this.missingFields);
                jSONObject.put("localTotal", this.localTotal);
                if (this.routeLevel != null || this.routeIntent != null) {
                    JSONObject jSONObject2 = new JSONObject();
                    if (this.routeLevel != null) {
                        jSONObject2.put("level", this.routeLevel);
                    }
                    if (this.routeIntent != null) {
                        jSONObject2.put("intent", this.routeIntent);
                    }
                    jSONObject2.put("confidence", this.routeConfidence);
                    if (this.routeReason != null && this.routeReason.length() > 0) {
                        jSONObject2.put("reason", this.routeReason);
                    }
                    if (this.routeTrace != null && this.routeTrace.length() > 0) {
                        jSONObject2.put("trace", this.routeTrace);
                    }
                    jSONObject.put("route", jSONObject2);
                }
                if (this.guardReasons != null && this.guardReasons.length() > 0) {
                    jSONObject.put("guardReasons", this.guardReasons);
                }
                if (this.error != null && this.error.length() > 0) {
                    jSONObject.put("error", this.error);
                }
            } catch (Throwable th) {
            }
            return jSONObject;
        }
    }
}
