package com.local.workbench;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.nio.charset.Charset;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * Per-device proof of possession for the phone <-> PC handshake.
 *
 * The long-lived shared token stays as the bootstrap credential. On the first
 * successful handshake the phone asks /api/device/pair for one device-bound
 * HMAC key and stores it only in app-private SharedPreferences. Every native
 * PcShell request then carries X-WB-Device / X-WB-Ts / X-WB-Nonce / X-WB-Sig.
 * wb_api verifies those (single-use nonce, 5 min clock window) and treats the
 * request as the paired phone even when it arrived through wb_pubproxy.
 */
public final class DeviceAuth {
    private static final String PREFS = "wb_device_auth";
    private static final char[] HEX = "0123456789abcdef".toCharArray();
    private static volatile Context appCtx;
    private static volatile String sDeviceId = "";
    private static volatile String sSecret = "";
    private static long sLastTry = 0L;
    private static final SecureRandom RNG = new SecureRandom();

    private DeviceAuth() {}

    public static void init(Context ctx) {
        try {
            if (ctx == null) return;
            appCtx = ctx.getApplicationContext();
            loadPrefs();
        } catch (Throwable ignored) {}
    }

    private static void loadPrefs() {
        try {
            if (appCtx == null) return;
            SharedPreferences sp = appCtx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String d = sp.getString("device_id", "");
            String s = sp.getString("secret", "");
            if (d != null) sDeviceId = d;
            if (s != null) sSecret = s;
        } catch (Throwable ignored) {}
    }

    private static String hex(byte[] b) {
        char[] out = new char[b.length * 2];
        for (int i = 0; i < b.length; i++) {
            int v = b[i] & 0xff;
            out[i * 2] = HEX[v >>> 4];
            out[i * 2 + 1] = HEX[v & 15];
        }
        return new String(out);
    }

    private static String randHex(int nbytes) {
        byte[] b = new byte[nbytes];
        RNG.nextBytes(b);
        return hex(b);
    }

    private static byte[] unhex(String s) {
        if (s == null) return null;
        String x = s.trim();
        if ((x.length() & 1) != 0) return null;
        byte[] out = new byte[x.length() / 2];
        for (int i = 0; i < out.length; i++) {
            int hi = Character.digit(x.charAt(i * 2), 16);
            int lo = Character.digit(x.charAt(i * 2 + 1), 16);
            if (hi < 0 || lo < 0) return null;
            out[i] = (byte) ((hi << 4) | lo);
        }
        return out;
    }

    private static String stripBase(String b) {
        String x = b == null ? "" : b.trim();
        while (x.endsWith("/")) x = x.substring(0, x.length() - 1);
        return x;
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "";
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[2048];
        int n;
        while ((n = in.read(buf)) > 0) {
            bos.write(buf, 0, n);
            if (bos.size() > 65536) break;
        }
        return bos.toString("UTF-8");
    }

    /** Called from PcShell.doHandshake with the base that just became reachable. */
    public static synchronized void ensurePairing(String base) {
        if (appCtx == null) return;
        loadPrefs();
        if (sSecret.length() >= 32 && sDeviceId.length() >= 8) return;
        long now = System.currentTimeMillis();
        if (now - sLastTry < 20000L) return;
        sLastTry = now;
        HttpURLConnection c = null;
        try {
            PcChat.Cfg cfg = PcChat.load();
            if (cfg == null) return;
            String tok = cfg.token == null ? "" : cfg.token;
            String b = (base == null || base.length() == 0) ? cfg.base : base;
            b = stripBase(b);
            if (b.length() == 0 || tok.length() == 0) return;
            SharedPreferences sp = appCtx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            if (sDeviceId.length() < 8) {
                sDeviceId = "dev-" + randHex(12);
                sp.edit().putString("device_id", sDeviceId).commit();
            }
            URL u = new URL(b + "/api/device/pair");
            c = (HttpURLConnection) u.openConnection();
            c.setRequestMethod("POST");
            c.setConnectTimeout(5000);
            c.setReadTimeout(5000);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("X-WB-Token", tok);
            c.setDoOutput(true);
            JSONObject body = new JSONObject();
            body.put("device_id", sDeviceId);
            body.put("name", "Android Workbench");
            byte[] bytes = body.toString().getBytes(Charset.forName("UTF-8"));
            OutputStream os = c.getOutputStream();
            os.write(bytes);
            os.flush();
            os.close();
            int code = c.getResponseCode();
            if (code == 200) {
                String txt = readAll(c.getInputStream());
                JSONObject j = new JSONObject(txt);
                String sec = j.optString("secret", "");
                if (sec.length() >= 32) {
                    sSecret = sec;
                    sp.edit().putString("secret", sec).commit();
                }
            }
        } catch (Throwable ignored) {
            // Pairing is retried on a later handshake; token-only path keeps working.
        } finally {
            try { if (c != null) c.disconnect(); } catch (Throwable ignored) {}
        }
    }

    /** No-arg overload for diagnostics/older call sites. */
    public static void ensurePairing() {
        try {
            PcChat.Cfg cfg = PcChat.load();
            if (cfg != null) ensurePairing(cfg.base);
        } catch (Throwable ignored) {}
    }

    /** Add the four proof headers to one native HttpURLConnection. No-op when unpaired. */
    public static void apply(HttpURLConnection conn, String method, String path, byte[] body) {
        try {
            if (conn == null || appCtx == null) return;
            loadPrefs();
            if (sSecret.length() < 32 || sDeviceId.length() < 8) return;
            byte[] key = unhex(sSecret);
            if (key == null) return;
            long ts = System.currentTimeMillis() / 1000L;
            String nonce = randHex(16);
            String m = String.valueOf(method).toUpperCase() + "\n" + String.valueOf(path)
                    + "\n" + ts + "\n" + nonce;
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            String sig = hex(mac.doFinal(m.getBytes(Charset.forName("UTF-8"))));
            conn.setRequestProperty("X-WB-Device", sDeviceId);
            conn.setRequestProperty("X-WB-Ts", String.valueOf(ts));
            conn.setRequestProperty("X-WB-Nonce", nonce);
            conn.setRequestProperty("X-WB-Sig", sig);
        } catch (Throwable ignored) {}
    }

    /** Path-only variant: signs a request opened from a full URL string.
     *  Mirrors the server check (raw_path = path + optional query) so the
     *  chat/SSe helper openPost() can sign too, not just the json helper. */
    public static void applyUrl(HttpURLConnection conn, String method, String fullUrl) {
        try {
            String p = fullUrl == null ? "" : fullUrl.trim();
            int i = p.indexOf("://");
            if (i >= 0) {
                int slash = p.indexOf('/', i + 3);
                p = slash >= 0 ? p.substring(slash) : "/";
            }
            apply(conn, method, p, null);
        } catch (Throwable ignored) {}
    }

    /** True when a device-bound key exists (does not expose it). */
    public static boolean isPaired() {
        loadPrefs();
        return sSecret.length() >= 32 && sDeviceId.length() >= 8;
    }
}
