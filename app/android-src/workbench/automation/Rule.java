package com.local.workbench.automation;

import com.local.workbench.MagnetPlayerActivity;
import com.local.workbench.core.VectorStore;
import com.local.workbench.kernel.PluginHost;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Rule {
    public static final String ACTION_INBOX_DIGEST = "inbox_digest";
    public static final String ACTION_NOTIFY = "notify";
    public static final String ACTION_WEB_WATCH = "web_watch";
    public static final String TRIGGER_DAILY = "daily";
    public static final String TRIGGER_INTERVAL = "interval";
    public String id = "";
    public String name = "";
    public boolean enabled = true;
    public String triggerType = TRIGGER_INTERVAL;
    public int intervalMinutes = 180;
    public int hour = 8;
    public int minute = 0;
    public String include = "";
    public String exclude = "";
    public String actionType = ACTION_WEB_WATCH;
    public String url = "";
    public String text = "";
    public long lastRunTs = 0;
    public int failCount = 0;

    public static Rule fromJson(JSONObject jSONObject) {
        Rule rule = new Rule();
        if (jSONObject == null) {
            return rule;
        }
        rule.id = jSONObject.optString("id", "");
        rule.name = jSONObject.optString("name", "");
        rule.enabled = jSONObject.optBoolean("enabled", true);
        JSONObject jSONObjectOptJSONObject = jSONObject.optJSONObject("trigger");
        if (jSONObjectOptJSONObject != null) {
            rule.triggerType = jSONObjectOptJSONObject.optString("type", TRIGGER_INTERVAL);
            rule.intervalMinutes = jSONObjectOptJSONObject.optInt("minutes", rule.intervalMinutes);
            rule.hour = jSONObjectOptJSONObject.optInt("hour", rule.hour);
            rule.minute = jSONObjectOptJSONObject.optInt("minute", rule.minute);
        }
        JSONObject jSONObjectOptJSONObject2 = jSONObject.optJSONObject("condition");
        if (jSONObjectOptJSONObject2 != null) {
            rule.include = jSONObjectOptJSONObject2.optString("include", "");
            rule.exclude = jSONObjectOptJSONObject2.optString("exclude", "");
        }
        JSONObject jSONObjectOptJSONObject3 = jSONObject.optJSONObject("action");
        if (jSONObjectOptJSONObject3 != null) {
            rule.actionType = jSONObjectOptJSONObject3.optString("type", ACTION_WEB_WATCH);
            rule.url = jSONObjectOptJSONObject3.optString(MagnetPlayerActivity.EXTRA_URL, "");
            rule.text = jSONObjectOptJSONObject3.optString("text", "");
        }
        rule.lastRunTs = jSONObject.optLong("lastRunTs", 0L);
        rule.failCount = jSONObject.optInt("failCount", 0);
        return rule;
    }

    public JSONObject toJson() {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("id", this.id);
            jSONObject.put("name", this.name);
            jSONObject.put("enabled", this.enabled);
            JSONObject jSONObject2 = new JSONObject();
            jSONObject2.put("type", this.triggerType);
            jSONObject2.put("minutes", this.intervalMinutes);
            jSONObject2.put("hour", this.hour);
            jSONObject2.put("minute", this.minute);
            jSONObject.put("trigger", jSONObject2);
            JSONObject jSONObject3 = new JSONObject();
            jSONObject3.put("include", this.include);
            jSONObject3.put("exclude", this.exclude);
            jSONObject.put("condition", jSONObject3);
            JSONObject jSONObject4 = new JSONObject();
            jSONObject4.put("type", this.actionType);
            jSONObject4.put(MagnetPlayerActivity.EXTRA_URL, this.url);
            jSONObject4.put("text", this.text);
            jSONObject.put("action", jSONObject4);
            jSONObject.put("lastRunTs", this.lastRunTs);
            jSONObject.put("failCount", this.failCount);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public String triggerLabel() {
        if (TRIGGER_DAILY.equals(this.triggerType)) {
            return "每天 " + two(this.hour) + ":" + two(this.minute);
        }
        int i = this.intervalMinutes <= 0 ? 60 : this.intervalMinutes;
        return i % 60 == 0 ? "每 " + (i / 60) + " 小时" : "每 " + i + " 分钟";
    }

    public String actionLabel() {
        if (ACTION_WEB_WATCH.equals(this.actionType)) {
            return "监控网页变化";
        }
        return ACTION_INBOX_DIGEST.equals(this.actionType) ? "汇总收件箱" : "发通知";
    }

    private static String two(int i) {
        return i < 10 ? "0" + i : String.valueOf(i);
    }

    public boolean isDue(long j) {
        if (!this.enabled) {
            return false;
        }
        long j2 = this.lastRunTs;
        if (j2 <= 0) {
            return true;
        }
        if (TRIGGER_DAILY.equals(this.triggerType)) {
            return dayIndex(j) > dayIndex(j2) && minuteOfDay(j) >= (this.hour * 60) + this.minute;
        }
        return j - j2 >= (((long) Math.max(1, this.intervalMinutes)) * PluginHost.DEFAULT_FUSE_RESET_MS) * ((long) Math.min(4, Math.max(1, this.failCount)));
    }

    private static long dayIndex(long j) {
        return j / VectorStore.DAY_MS;
    }

    private static int minuteOfDay(long j) {
        return (int) ((j % VectorStore.DAY_MS) / PluginHost.DEFAULT_FUSE_RESET_MS);
    }
}
