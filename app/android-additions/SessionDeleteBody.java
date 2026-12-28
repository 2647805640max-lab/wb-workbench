package com.local.workbench;

import org.json.JSONObject;

/** 2026-12-21：LocalServer session/delete 收的是 JSON body {"id":"..."}，而
 * PcShell.sessionDelete(String) 只接受裸会话 id（validId 对整个参数做正则）。
 * 这里把旧 UI 的 body 兼容地取出 id，避免每次删除都被判“不合法的会话 id”。 */
public final class SessionDeleteBody {
    private SessionDeleteBody() {}

    public static String id(String body) {
        try {
            if (body == null) return "";
            String b = body.trim();
            if (b.length() == 0) return "";
            if (b.charAt(0) == '{') {
                return new JSONObject(b).optString("id", "").trim();
            }
            return b;
        } catch (Throwable ignored) {
            return "";
        }
    }
}
