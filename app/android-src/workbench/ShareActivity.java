package com.local.workbench;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.widget.Toast;
import com.local.workbench.inbox.ShareStore;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ShareActivity extends Activity {
    /* JADX WARN: Code duplicated, block: B:24:0x0063  */
    /* JADX WARN: Multi-variable type inference failed */
    /* JADX WARN: Type inference failed for: r3v0 */
    /* JADX WARN: Type inference failed for: r3v1 */
    /* JADX WARN: Type inference failed for: r3v12 */
    /* JADX WARN: Type inference failed for: r3v13 */
    /* JADX WARN: Type inference failed for: r3v2, types: [java.lang.String] */
    /* JADX WARN: Type inference failed for: r3v3 */
    /* JADX WARN: Type inference failed for: r3v4 */
    /* JADX WARN: Type inference failed for: r3v6, types: [boolean] */
    /* JADX WARN: Type inference failed for: r3v8 */
    @Override // android.app.Activity
    protected void onCreate(Bundle bundle) {
        String action;
        ?? Equals;
        String strReferrerPackage;
        boolean z;
        super.onCreate(bundle);
        String str = "";
        try {
            Intent intent = getIntent();
            if (intent == null) {
                strReferrerPackage = "";
                Equals = strReferrerPackage;
            } else {
                action = intent.getAction();
                Equals = "android.intent.action.SEND".equals(action);
                try {
                    if (Equals != 0) {
                        action = str(intent.getStringExtra("android.intent.extra.TEXT"));
                        try {
                            String str2 = str(intent.getStringExtra("android.intent.extra.SUBJECT"));
                            if (action.length() == 0) {
                                action = str(intent.getCharSequenceExtra("android.intent.extra.TEXT"));
                            }
                            strReferrerPackage = referrerPackage(intent);
                            str = action;
                            Equals = str2;
                        } catch (Throwable th) {
                            Equals = "";
                            strReferrerPackage = str;
                            str = action;
                        }
                    } else if (!"android.intent.action.PROCESS_TEXT".equals(action)) {
                        strReferrerPackage = "";
                        Equals = strReferrerPackage;
                    } else {
                        String str3 = str(intent.getCharSequenceExtra("android.intent.extra.PROCESS_TEXT"));
                        String str4 = "划词";
                        strReferrerPackage = referrerPackage(intent);
                        str = str3;
                        Equals = str4;
                    }
                } catch (Throwable th2) {
                }
            }
        } catch (Throwable th3) {
            action = str;
            Equals = action;
        }
        try {
            if (str.trim().length() <= 0 && Equals.trim().length() <= 0) {
                z = false;
            } else {
                z = ShareStore.save(this, Equals, str, strReferrerPackage) != null;
            }
        } catch (Throwable th4) {
            z = false;
        }
        try {
            Toast.makeText(this, z ? "已存进工作台收件箱" : "没能存下来（内容为空或权限不足）", 0).show();
        } catch (Throwable th5) {
        }
        finish();
    }

    private static String str(CharSequence charSequence) {
        return charSequence == null ? "" : charSequence.toString();
    }

    private static String referrerPackage(Intent intent) {
        String referrerString;
        try {
            return (intent.getExtras() == null || (referrerString = getReferrerString(intent)) == null || referrerString.length() <= 0) ? "" : referrerString;
        } catch (Throwable th) {
            return "";
        }
    }

    private static String getReferrerString(Intent intent) {
        try {
            Uri uri = (Uri) intent.getExtras().getParcelable("android.intent.extra.REFERRER");
            if (uri != null) {
                return "android-app".equals(uri.getScheme()) ? uri.getHost() : uri.toString();
            }
            return "";
        } catch (Throwable th) {
            return "";
        }
    }
}
