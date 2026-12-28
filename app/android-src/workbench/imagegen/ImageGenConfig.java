package com.local.workbench.imagegen;

import com.local.workbench.PcPrefs;
import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class ImageGenConfig {
    public String endpoint = "";
    public String apiKey = "";
    public String model = "moss-image";
    public int width = 1024;
    public int height = 1024;
    public int steps = 50;
    public String mode = PcPrefs.AUTO;

    public static ImageGenConfig load(File file) {
        ImageGenConfig imageGenConfig = new ImageGenConfig();
        File file2 = file(file);
        if (file2 == null || !file2.isFile()) {
            return imageGenConfig;
        }
        BufferedReader bufferedReader = null;
        try {
            try {
                BufferedReader bufferedReader2 = new BufferedReader(new InputStreamReader(new FileInputStream(file2), "UTF-8"));
                try {
                    StringBuilder sb = new StringBuilder();
                    while (true) {
                        String line = bufferedReader2.readLine();
                        if (line == null) {
                            break;
                        }
                        sb.append(line);
                    }
                    JSONObject jSONObject = new JSONObject(sb.toString());
                    imageGenConfig.endpoint = jSONObject.optString("endpoint", imageGenConfig.endpoint);
                    imageGenConfig.apiKey = jSONObject.optString("apiKey", imageGenConfig.apiKey);
                    imageGenConfig.model = jSONObject.optString("model", imageGenConfig.model);
                    imageGenConfig.width = jSONObject.optInt("width", imageGenConfig.width);
                    imageGenConfig.height = jSONObject.optInt("height", imageGenConfig.height);
                    imageGenConfig.steps = jSONObject.optInt("steps", imageGenConfig.steps);
                    imageGenConfig.mode = jSONObject.optString("mode", imageGenConfig.mode);
                    bufferedReader2.close();
                } catch (Throwable th) {
                    bufferedReader = bufferedReader2;
                    if (bufferedReader != null) {
                        bufferedReader.close();
                    }
                    return imageGenConfig;
                }
            } catch (Throwable th2) {
            }
        } catch (Throwable th3) {
        }
        return imageGenConfig;
    }

    public boolean save(File file) {
        File file2 = file(file);
        boolean z = false;
        if (file2 == null) {
            return false;
        }
        File file3 = new File(file2.getParentFile(), "config.json.tmp");
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("endpoint", this.endpoint);
            jSONObject.put("apiKey", this.apiKey);
            jSONObject.put("model", this.model);
            jSONObject.put("width", this.width);
            jSONObject.put("height", this.height);
            jSONObject.put("steps", this.steps);
            jSONObject.put("mode", this.mode);
        } catch (Throwable th) {
        }
        OutputStreamWriter outputStreamWriter = null;
        try {
            OutputStreamWriter outputStreamWriter2 = new OutputStreamWriter(new FileOutputStream(file3), "UTF-8");
            try {
                outputStreamWriter2.write(jSONObject.toString());
                outputStreamWriter2.flush();
                outputStreamWriter2.close();
                if (file3.renameTo(file2) || (file2.delete() && file3.renameTo(file2))) {
                    z = true;
                }
                if (file3.isFile()) {
                    file3.delete();
                }
                return z;
            } catch (Throwable th2) {
                outputStreamWriter = outputStreamWriter2;
                if (outputStreamWriter != null) {
                    try {
                        outputStreamWriter.close();
                    } catch (Throwable th3) {
                    }
                }
                if (file3.isFile()) {
                    file3.delete();
                }
                return false;
            }
        } catch (Throwable th4) {
        }
    }

    private static File file(File file) {
        if (file == null) {
            return null;
        }
        File file2 = new File(file, "imagegen");
        file2.mkdirs();
        return new File(file2, "config.json");
    }

    public boolean configured() {
        return this.endpoint != null && this.endpoint.trim().length() > 0;
    }

    public JSONObject toSafeJson() {
        JSONObject jSONObject = new JSONObject();
        try {
            jSONObject.put("endpoint", this.endpoint);
            jSONObject.put("model", this.model);
            jSONObject.put("width", this.width);
            jSONObject.put("height", this.height);
            jSONObject.put("steps", this.steps);
            jSONObject.put("mode", this.mode);
            jSONObject.put("configured", configured());
            jSONObject.put("mode", this.mode);
            String str = "";
            String str2 = this.apiKey == null ? "" : this.apiKey;
            if (str2.length() > 4) {
                str = "****" + str2.substring(str2.length() - 4);
            } else if (str2.length() != 0) {
                str = "****";
            }
            jSONObject.put("keyHint", str);
        } catch (Throwable th) {
        }
        return jSONObject;
    }

    public String generateUrl() {
        String strTrim = this.endpoint == null ? "" : this.endpoint.trim();
        if (strTrim.length() == 0) {
            return "";
        }
        if (strTrim.endsWith("/generations")) {
            return strTrim;
        }
        if (strTrim.endsWith("/images")) {
            return strTrim + "/generations";
        }
        if (strTrim.endsWith("/v1")) {
            return strTrim + "/images/generations";
        }
        return strTrim.endsWith("/") ? strTrim + "v1/images/generations" : strTrim + "/v1/images/generations";
    }
}
