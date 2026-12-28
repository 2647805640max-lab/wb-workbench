package com.local.workbench;

// 2026-12-18: 私人工作台 App「文件」页（PC 发来的图片/文件）的原生代理与保存。
// 作为 classes2.dex 打进 APK；由 LocalServer 新增的 /api/pc/outbox* 三条路由调用。
// 只依赖 PcChat.load()/chooseBase() 与 PcShell.Binary 字段（均已有，签名不变）。

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

import org.json.JSONObject;

public final class PcOutbox {
    private static final int CONNECT_MS = 8000;
    private static final int READ_MS = 180000;
    private static final int MAX_BYTES = 33554432;   // 32MB native guard; PC side enforces 30MB per file

    private PcOutbox() {
    }

    private static final class Reply {
        int status;
        String contentType = "";
        byte[] body = new byte[0];
        String error = "";
        String kind = "other";
    }

    private static JSONObject fail(String msg, String kind) {
        JSONObject o = new JSONObject();
        try {
            o.put("ok", false);
            o.put("error", msg == null ? "未知错误" : msg);
            o.put("kind", kind == null ? "other" : kind);
        } catch (Throwable t) {
        }
        return o;
    }

    private static String baseOf(PcChat.Cfg cfg) {
        try {
            return PcChat.chooseBase(cfg);
        } catch (Throwable t) {
            return null;
        }
    }

    private static boolean validId(String id) {
        if (id == null) return false;
        int n = id.length();
        if (n < 8 || n > 32) return false;
        for (int i = 0; i < n; i++) {
            char c = id.charAt(i);
            boolean okc = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
            if (!okc) return false;
        }
        return true;
    }

    private static Reply get(PcChat.Cfg cfg, String base, String path, int maxBytes) {
        Reply r = new Reply();
        HttpURLConnection c = null;
        try {
            String b = base;
            while (b.endsWith("/")) b = b.substring(0, b.length() - 1);
            c = (HttpURLConnection) new URL(b + path).openConnection();
            c.setRequestMethod("GET");
            c.setConnectTimeout(CONNECT_MS);
            c.setReadTimeout(READ_MS);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("User-Agent", "workbench-pcchat");
            if (cfg.token != null && cfg.token.length() > 0) {
                c.setRequestProperty("X-WB-Token", cfg.token);
            }
            int code = c.getResponseCode();
            r.status = code;
            String ct = c.getContentType();
            r.contentType = ct == null ? "" : ct;
            InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            if (in != null) {
                byte[] buf = new byte[16384];
                while (true) {
                    int n = in.read(buf);
                    if (n <= 0) break;
                    if (bo.size() + n > maxBytes) {
                        r.status = 0;
                        r.kind = "other";
                        r.error = "PC 返回内容过大";
                        return r;
                    }
                    bo.write(buf, 0, n);
                }
                in.close();
            }
            r.body = bo.toByteArray();
            return r;
        } catch (java.net.SocketTimeoutException e) {
            r.status = 0;
            r.kind = "timeout";
            r.error = "PC 连接超时";
            return r;
        } catch (Throwable t) {
            r.status = 0;
            r.kind = "offline";
            r.error = "连不上 PC：" + t;
            return r;
        } finally {
            if (c != null) {
                try {
                    c.disconnect();
                } catch (Throwable e) {
                }
            }
        }
    }

    private static String withQuery(String path, String query) {
        String q = query == null ? "" : query.trim();
        if (q.startsWith("?")) q = q.substring(1);
        return path + (q.length() > 0 ? "?" + q : "");
    }

    /** 通用 JSON GET：路径可带 query（例：/api/tasks?limit=100&ver=abc）。失败也返回 {ok:false,...}。 */
    private static JSONObject jsonGet(String path, String query, int maxBytes) {
        String what = "读取数据失败";
        try {
            PcChat.Cfg cfg = PcChat.load();
            if (cfg == null) return fail("还没配置 PC 地址", "noconfig");
            String base = baseOf(cfg);
            if (base == null) return fail("PC 离线：候选地址都探不通", "offline");
            Reply r = get(cfg, base, withQuery(path, query), maxBytes);
            if (r.status == 0) return fail(r.error, r.kind);
            if (r.status == 401 || r.status == 403) return fail("PC 拒绝了令牌（HTTP " + r.status + "）", "auth");
            if (r.status != 200) return fail("PC 返回 HTTP " + r.status, "other");
            try {
                return new JSONObject(new String(r.body, StandardCharsets.UTF_8));
            } catch (Throwable t) {
                return fail("PC 返回的不是 JSON", "other");
            }
        } catch (Throwable t) {
            return fail(what + "：" + t, "other");
        }
    }

    /** GET /api/pc/outbox?since=… → PC /api/outbox（时间码增量）；query 为空 = 全量。 */
    public static JSONObject list(String query) {
        return jsonGet("/api/outbox", query, 8 * 1024 * 1024);
    }

    /** GET /api/pc/sync/brief?ver=… → PC /api/brief（内容版本号；没变时 PC 只回 ~80B notModified）。 */
    public static JSONObject brief(String query) {
        return jsonGet("/api/brief", query, 8 * 1024 * 1024);
    }

    /** GET /api/pc/sync/live → PC /api/resource/live（实时指标，不含 brief 正文，~9KB）。 */
    public static JSONObject live(String query) {
        return jsonGet("/api/resource/live", query, 4 * 1024 * 1024);
    }

    /** GET /api/pc/sync/tasks?limit=100&ver=… → PC /api/tasks（带内容版本，没变只回 ~90B）。 */
    public static JSONObject tasks(String query) {
        return jsonGet("/api/tasks", query, 8 * 1024 * 1024);
    }

    /** GET /api/pc/sync/unread?ver=… → PC /api/agent/unread（带内容版本，没变只回 ~90B）。 */
    public static JSONObject unread(String query) {
        return jsonGet("/api/agent/unread", query, 8 * 1024 * 1024);
    }

    /** 从 PC 取一个出件箱文件的字节。 */
    public static PcShell.Binary fetch(String id) {
        PcShell.Binary out = new PcShell.Binary();
        try {
            if (!validId(id)) {
                out.error = "id 不合法";
                out.kind = "bad_request";
                return out;
            }
            PcChat.Cfg cfg = PcChat.load();
            if (cfg == null) {
                out.error = "还没配置 PC 地址";
                out.kind = "noconfig";
                return out;
            }
            String base = baseOf(cfg);
            if (base == null) {
                out.error = "PC 离线：候选地址都探不通";
                out.kind = "offline";
                return out;
            }
            Reply r = get(cfg, base, "/api/outbox/file/" + id, MAX_BYTES);
            if (r.status == 0) {
                out.error = r.error;
                out.kind = r.kind;
                return out;
            }
            if (r.status == 401 || r.status == 403) {
                out.error = "PC 拒绝了令牌（HTTP " + r.status + "）";
                out.kind = "auth";
                return out;
            }
            if (r.status != 200) {
                out.error = "PC 返回 HTTP " + r.status;
                out.kind = r.status == 404 ? "notfound" : "other";
                return out;
            }
            String ct = r.contentType == null ? "" : r.contentType;
            int semi = ct.indexOf(';');
            if (semi > 0) ct = ct.substring(0, semi);
            ct = ct.trim();
            out.contentType = ct.length() > 0 ? ct : "application/octet-stream";
            out.bytes = r.body;
            out.ok = true;
            return out;
        } catch (Throwable t) {
            out.ok = false;
            out.error = "读取文件失败：" + t;
            out.kind = "other";
            return out;
        }
    }

    /** GET /api/pc/outbox/file?id=... → 二进制（错误时 404 + JSON）。写完关闭 socket。 */
    public static void serveBinary(java.net.Socket socket, String id) {
        try {
            PcShell.Binary b = fetch(id);
            OutputStream os = socket.getOutputStream();
            if (!b.ok) {
                String body = "{\"ok\":false,\"error\":" + JSONObject.quote(b.error == null ? "读取文件失败" : b.error)
                        + ",\"kind\":" + JSONObject.quote(b.kind == null ? "other" : b.kind) + "}";
                byte[] bb = body.getBytes(StandardCharsets.UTF_8);
                os.write(("HTTP/1.1 404 Not Found\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: "
                        + bb.length + "\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.UTF_8));
                os.write(bb);
                os.flush();
                socket.close();
                return;
            }
            String ct = b.contentType == null ? "application/octet-stream" : b.contentType;
            ct = ct.replace("\r", "").replace("\n", "");
            byte[] data = b.bytes == null ? new byte[0] : b.bytes;
            os.write(("HTTP/1.1 200 OK\r\nContent-Type: " + ct + "\r\nContent-Length: " + data.length
                    + "\r\nCache-Control: private, max-age=300\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.UTF_8));
            os.write(data);
            os.flush();
            socket.close();
        } catch (Throwable t) {
            try {
                socket.close();
            } catch (Throwable e) {
            }
        }
    }

    private static String safeName(String raw) {
        String s = raw == null ? "" : raw;
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' || c == '"' || c == '<' || c == '>' || c == '|' || c < ' ') {
                continue;
            }
            sb.append(c);
        }
        String r = sb.toString().trim();
        while (r.startsWith(".")) r = r.substring(1);
        if (r.length() > 120) r = r.substring(r.length() - 120);
        return r;
    }

    /** POST /api/pc/outbox/save body {id,name} → 保存到手机 下载/私人工作台/<name>。 */
    public static JSONObject save(Context ctx, String body) {
        try {
            JSONObject req = new JSONObject(body == null ? "{}" : body);
            String id = req.optString("id", "");
            String name = safeName(req.optString("name", ""));
            if (name.length() == 0) name = "file-" + safeName(id);
            PcShell.Binary b = fetch(id);
            if (!b.ok) return fail(b.error, b.kind);
            if (ctx == null) return fail("没有上下文", "other");
            String mime = b.contentType == null || b.contentType.length() == 0 ? "application/octet-stream" : b.contentType;
            String where;
            if (Build.VERSION.SDK_INT >= 29) {
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, name);
                cv.put(MediaStore.Downloads.MIME_TYPE, mime);
                cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/私人工作台");
                cv.put(MediaStore.Downloads.IS_PENDING, 1);
                ContentResolver cr = ctx.getContentResolver();
                Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (uri == null) return fail("系统没有给出保存位置", "other");
                OutputStream os = cr.openOutputStream(uri);
                if (os == null) return fail("打不开保存流", "other");
                os.write(b.bytes);
                os.flush();
                os.close();
                ContentValues done = new ContentValues();
                done.put(MediaStore.Downloads.IS_PENDING, 0);
                cr.update(uri, done, null, null);
                where = Environment.DIRECTORY_DOWNLOADS + "/私人工作台/" + name;
            } else {
                File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "私人工作台");
                if (!dir.isDirectory() && !dir.mkdirs()) return fail("无法创建下载目录", "other");
                File f = new File(dir, name);
                FileOutputStream fo = new FileOutputStream(f);
                fo.write(b.bytes);
                fo.flush();
                fo.close();
                where = f.getAbsolutePath();
            }
            JSONObject ok = new JSONObject();
            ok.put("ok", true);
            ok.put("name", name);
            ok.put("bytes", b.bytes == null ? 0 : b.bytes.length);
            ok.put("path", where);
            return ok;
        } catch (Throwable t) {
            return fail("保存失败：" + t, "other");
        }
    }
}
