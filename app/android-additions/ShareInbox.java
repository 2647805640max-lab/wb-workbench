package com.local.workbench;

import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;
import android.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * S1-D text share inbox (app-private, no old Documents path).
 * Persistence: filesDir/share_inbox/inbox.json; tombstones remain so deleted items do not revive.
 * The list/read/delete HTTP surface is exposed through LocalServer /api/pc/share-inbox.
 */
public final class ShareInbox {
    private static final String DIR = "share_inbox";
    private static final String INDEX = "inbox.json";
    private static final Object LOCK = new Object();

    private ShareInbox() {}

    private static File dir(Context ctx) {
        File d = new File(ctx.getFilesDir(), DIR);
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private static JSONArray readIndex(File d) {
        File f = new File(d, INDEX);
        if (!f.exists()) return new JSONArray();
        try {
            byte[] b = readAll(f, 2 * 1024 * 1024);
            return new JSONArray(new String(b, "UTF-8"));
        } catch (Throwable e) {
            return new JSONArray();
        }
    }

    private static void writeIndex(File d, JSONArray arr) throws Exception {
        File tmp = new File(d, INDEX + ".tmp");
        FileOutputStream out = new FileOutputStream(tmp);
        try { out.write(arr.toString().getBytes("UTF-8")); out.getFD().sync(); }
        finally { out.close(); }
        File dst = new File(d, INDEX);
        if (!tmp.renameTo(dst)) {
            // Extremely rare fallback; same-directory rename normally replaces atomically.
            FileOutputStream fo = new FileOutputStream(dst);
            try { fo.write(arr.toString().getBytes("UTF-8")); } finally { fo.close(); }
            tmp.delete();
        }
    }

    private static byte[] readAll(File f, int limit) throws Exception {
        FileInputStream in = new FileInputStream(f);
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n; int total = 0;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > limit) throw new IllegalArgumentException("too large");
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally { in.close(); }
    }

    private static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format("%02x", x & 0xff));
        return sb.toString();
    }

    private static String textId(String text) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        return "sh-" + hex(md.digest(text.getBytes(StandardCharsets.UTF_8))).substring(0, 20);
    }

    /** Persist a text share; same text still in inbox is deduped by content hash (duplicate=true, no new row). */
    public static JSONObject storeText(Context ctx, String text) {
        synchronized (LOCK) {
            try {
                if (text == null) text = "";
                if (text.length() == 0) return err("empty");
                if (text.getBytes(StandardCharsets.UTF_8).length > 200000) return err("too_large");
                File d = dir(ctx);
                JSONArray arr = readIndex(d);
                String id = textId(text);
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject old = arr.optJSONObject(i);
                    if (old != null && id.equals(old.optString("id", ""))) {
                        JSONObject r = new JSONObject();
                        r.put("ok", true); r.put("id", id);
                        r.put("duplicate", true);
                        r.put("deleted", old.optBoolean("deleted", false));
                        return r;
                    }
                }
                JSONObject it = new JSONObject();
                it.put("id", id); it.put("kind", "text"); it.put("mime", "text/plain");
                it.put("name", "分享文本"); it.put("text", text);
                it.put("created", System.currentTimeMillis()); it.put("deleted", false);
                arr.put(it);
                writeIndex(d, arr);
                JSONObject r = new JSONObject();
                r.put("ok", true); r.put("id", id); r.put("duplicate", false); r.put("deleted", false);
                return r;
            } catch (Throwable e) {
                return err(String.valueOf(e));
            }
        }
    }

    private static byte[] readStream(InputStream in, int limit) throws Exception {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n; int total = 0;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > limit) throw new IllegalArgumentException("too_large");
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } finally { try { in.close(); } catch (Throwable ignored) {} }
    }

    private static String extForMime(String mime) {
        if (mime == null) return "";
        String m = mime.toLowerCase();
        if (m.equals("image/png")) return ".png";
        if (m.equals("image/jpeg")) return ".jpg";
        if (m.equals("image/webp")) return ".webp";
        if (m.equals("image/gif")) return ".gif";
        if (m.equals("application/pdf")) return ".pdf";
        return "";
    }

    private static String cleanName(String name, String mime) {
        if (name == null) name = "";
        name = name.replace('\\', '/');
        int p = name.lastIndexOf('/');
        if (p >= 0) name = name.substring(p + 1);
        name = name.trim();
        if (name.length() == 0) name = "分享文件";
        if (name.length() > 120) name = name.substring(name.length() - 120);
        if (name.indexOf('.') < 0) name = name + extForMime(mime);
        return name;
    }

    /** Persist one content:// (or file://) attachment; dedupe by SHA-256 of bytes (stable id). */
    public static JSONObject storeUri(Context ctx, Uri uri, String mime, String displayName) {
        synchronized (LOCK) {
            try {
                if (uri == null) return err("missing_uri");
                if (mime == null) mime = "application/octet-stream";
                String name = displayName;
                if (name == null || name.trim().length() == 0) {
                    Cursor c = null;
                    try {
                        c = ctx.getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
                        if (c != null && c.moveToFirst()) name = c.getString(0);
                    } catch (Throwable ignored) {}
                    finally { if (c != null) try { c.close(); } catch (Throwable ignored) {} }
                }
                if (name == null || name.trim().length() == 0) {
                    String seg = uri.getLastPathSegment();
                    if (seg != null && seg.indexOf('.') >= 0) name = seg;
                }
                name = cleanName(name, mime);
                if (!mime.startsWith("image/") && !mime.equals("application/pdf")) return err("unsupported_type");
                InputStream in = ctx.getContentResolver().openInputStream(uri);
                if (in == null) return err("unreadable");
                byte[] data = readStream(in, 25 * 1024 * 1024);
                if (data.length == 0) return err("empty");
                String id = "sh-" + hex(MessageDigest.getInstance("SHA-256").digest(data)).substring(0, 20);
                File d = dir(ctx); JSONArray arr = readIndex(d);
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject old = arr.optJSONObject(i);
                    if (old != null && id.equals(old.optString("id", ""))) {
                        JSONObject r = new JSONObject();
                        r.put("ok", true); r.put("id", id);
                        r.put("duplicate", true);
                        r.put("deleted", old.optBoolean("deleted", false));
                        return r;
                    }
                }
                String fname = id + ".bin";
                File tmp = new File(d, fname + ".tmp");
                FileOutputStream fo = new FileOutputStream(tmp);
                try { fo.write(data); fo.getFD().sync(); } finally { fo.close(); }
                File dst = new File(d, fname);
                if (!tmp.renameTo(dst)) throw new IllegalStateException("rename failed");
                JSONObject it = new JSONObject();
                it.put("id", id); it.put("kind", mime.startsWith("image/") ? "image" : "file");
                it.put("mime", mime); it.put("name", name); it.put("size", data.length);
                it.put("file", fname); it.put("created", System.currentTimeMillis()); it.put("deleted", false);
                arr.put(it); writeIndex(d, arr);
                JSONObject r = new JSONObject();
                r.put("ok", true); r.put("id", id); r.put("duplicate", false); r.put("deleted", false);
                return r;
            } catch (Throwable e) {
                return err(String.valueOf(e));
            }
        }
    }

    private static JSONObject err(String s) {
        JSONObject r = new JSONObject();
        try { r.put("ok", false); r.put("error", s); } catch (Throwable ignored) {}
        return r;
    }

    /** Handle LocalServer query: action=list|get|delete (id=<stable id>), response is a JSON string. */
    public static String handle(Context ctx, String query) {
        synchronized (LOCK) {
            try {
                Uri u = Uri.parse("http://x/?" + (query == null ? "" : query));
                String action = u.getQueryParameter("action");
                if (action == null || action.length() == 0) action = "list";
                if ("deeplink".equals(action)) {
                    JSONObject o = new JSONObject();
                    o.put("ok", true);
                    String pend = WorkbenchNotifications.consumeDeepLink(ctx);
                    if (pend != null && pend.length() > 0) o.put("pending", new JSONObject(pend));
                    return o.toString();
                }
                File d = dir(ctx); JSONArray arr = readIndex(d);
                if ("list".equals(action)) {
                    JSONArray outItems = new JSONArray();
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject it = arr.optJSONObject(i);
                        if (it == null || it.optBoolean("deleted", false)) continue;
                        JSONObject copy = new JSONObject(it.toString());
                        outItems.put(copy);
                    }
                    JSONObject o = new JSONObject();
                    o.put("ok", true); o.put("count", outItems.length()); o.put("items", outItems);
                    return o.toString();
                }
                String id = u.getQueryParameter("id");
                if (id == null) id = "";
                int pos = -1;
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject it = arr.optJSONObject(i);
                    if (it != null && id.equals(it.optString("id", ""))) { pos = i; break; }
                }
                if ("get".equals(action)) {
                    JSONObject o = new JSONObject();
                    if (pos < 0) { o.put("ok", false); o.put("error", "not_found"); return o.toString(); }
                    JSONObject it = arr.getJSONObject(pos);
                    if ("text".equals(it.optString("kind", ""))) {
                        o.put("ok", true); o.put("item", it); return o.toString();
                    }
                    File f = new File(d, it.optString("file", ""));
                    if (!f.isFile()) { o.put("ok", false); o.put("error", "file_missing"); return o.toString(); }
                    byte[] b = readAll(f, 25 * 1024 * 1024);
                    o.put("ok", true); o.put("item", it);
                    o.put("data", Base64.encodeToString(b, Base64.NO_WRAP));
                    return o.toString();
                }
                if ("delete".equals(action)) {
                    JSONObject o = new JSONObject();
                    if (pos >= 0) {
                        JSONObject it = arr.getJSONObject(pos);
                        String fn = it.optString("file", "");
                        if (fn.length() > 0) { try { new File(d, fn).delete(); } catch (Throwable ignored) {} it.remove("file"); }
                        it.put("deleted", true);
                        it.put("deleted_at", System.currentTimeMillis());
                        writeIndex(d, arr);
                        o.put("ok", true); o.put("deleted", true);
                    } else { o.put("ok", true); o.put("deleted", false); }
                    return o.toString();
                }
                JSONObject o = new JSONObject(); o.put("ok", false); o.put("error", "bad_action"); return o.toString();
            } catch (Throwable e) {
                return "{\"ok\":false,\"error\":\"internal\"}";
            }
        }
    }

    public static void clearAll(Context ctx) {
        synchronized (LOCK) {
            try {
                File d = dir(ctx);
                JSONArray old = readIndex(d);
                for (int i = 0; i < old.length(); i++) {
                    JSONObject it = old.optJSONObject(i);
                    if (it == null) continue;
                    String fn = it.optString("file", "");
                    if (fn.length() > 0) { try { new File(d, fn).delete(); } catch (Throwable ignored) {} }
                }
                writeIndex(d, new JSONArray());
            } catch (Throwable ignored) {}
        }
    }
}
