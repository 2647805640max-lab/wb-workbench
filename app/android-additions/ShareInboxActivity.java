package com.local.workbench;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;
import org.json.JSONObject;

/**
 * S1-D replacement share entry (text/plain first slice): persist share text to app-private
 * ShareInbox, then open MainActivity, whose new UI polls /api/pc/share-inbox and puts the
 * exact text in the composer. Old ShareActivity is disabled in the manifest.
 */
public class ShareInboxActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        try {
            Intent in = getIntent();
            if (in != null && in.getBooleanExtra("wb_share_clear", false)) {
                ShareInbox.clearAll(this);
                Toast.makeText(this, "已清除分享收件箱", Toast.LENGTH_SHORT).show();
                finish(); return;
            }
            String act = in == null ? null : in.getAction();
            String type = in == null ? null : in.getType();
            if (!Intent.ACTION_SEND.equals(act)) {
                Toast.makeText(this, "不支持的分享动作", Toast.LENGTH_SHORT).show();
                finish(); return;
            }
            boolean isText = type != null && type.startsWith("text/");
            boolean isImage = type != null && type.startsWith("image/");
            boolean isPdf = "application/pdf".equals(type);
            JSONObject r;
            if (isText) {
                CharSequence cs = in.getCharSequenceExtra(Intent.EXTRA_TEXT);
                String text = cs == null ? "" : cs.toString();
                if (text.length() == 0) {
                    Toast.makeText(this, "分享内容为空，未导入", Toast.LENGTH_SHORT).show();
                    finish(); return;
                }
                r = ShareInbox.storeText(this, text);
            } else if (isImage || isPdf) {
                Uri uri = null;
                try {
                    Object st = in.getParcelableExtra(Intent.EXTRA_STREAM);
                    if (st instanceof Uri) uri = (Uri) st;
                } catch (Throwable ignored) {}
                if (uri == null) {
                    Toast.makeText(this, "分享里没有可读取的附件", Toast.LENGTH_LONG).show();
                    finish(); return;
                }
                r = ShareInbox.storeUri(this, uri, type, null);
            } else {
                Toast.makeText(this, "暂不支持此分享类型：" + (type == null ? "未知" : type), Toast.LENGTH_LONG).show();
                finish(); return;
            }
            if (!r.optBoolean("ok", false)) {
                String er = r.optString("error", "unknown");
                String msg = "导入失败：" + er;
                if ("too_large".equals(er)) msg = "文件过大（超过 25MB），本轮未导入";
                if ("unsupported_type".equals(er)) msg = "暂不支持此分享类型";
                Toast.makeText(this, msg, Toast.LENGTH_LONG).show();
                finish(); return;
            }
            if (r.optBoolean("deleted", false)) {
                Toast.makeText(this, "这条内容此前已从分享收件箱删除，不会重新加入", Toast.LENGTH_LONG).show();
                finish(); return;
            }
            if (r.optBoolean("duplicate", false)) {
                Toast.makeText(this, "已收到（重复分享，未新增）", Toast.LENGTH_SHORT).show();
            } else if (isText) {
                Toast.makeText(this, "已导入工作台输入区，可继续编辑", Toast.LENGTH_SHORT).show();
            } else {
                Toast.makeText(this, "已导入工作台附件托盘，可继续发送/上传", Toast.LENGTH_SHORT).show();
            }
            Intent m = new Intent(this, MainActivity.class);
            m.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            startActivity(m);
            finish();
        } catch (Throwable e) {
            Toast.makeText(this, "导入失败：" + e, Toast.LENGTH_LONG).show();
            finish();
        }
    }
}
