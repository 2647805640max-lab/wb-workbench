package com.local.workbench;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class Startup {
    private static final List<String> LINES = new ArrayList();
    private static final SimpleDateFormat FMT = new SimpleDateFormat("HH:mm:ss", Locale.US);

    private Startup() {
    }

    public static synchronized void stage(String str) {
        if (LINES.size() > 60) {
            LINES.remove(0);
        }
        LINES.add(FMT.format(new Date()) + " " + str);
    }

    public static synchronized String dump() {
        StringBuilder sb;
        sb = new StringBuilder();
        Iterator<String> it = LINES.iterator();
        while (it.hasNext()) {
            sb.append(it.next()).append('\n');
        }
        return sb.toString();
    }
}
