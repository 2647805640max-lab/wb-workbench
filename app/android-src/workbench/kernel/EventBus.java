package com.local.workbench.kernel;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class EventBus {
    private final Map<String, List<Subscription>> byEvent = new LinkedHashMap();

    public interface Sink {
        void onEvent(JSONObject jSONObject);
    }

    private static final class Subscription {
        final String eventId;
        final String pluginId;
        final Sink sink;

        Subscription(String str, String str2, Sink sink) {
            this.pluginId = str;
            this.eventId = str2;
            this.sink = sink;
        }
    }

    public synchronized void subscribe(String str, String str2, Sink sink) {
        if (str2 == null || sink == null) {
            return;
        }
        List<Subscription> arrayList = this.byEvent.get(str2);
        if (arrayList == null) {
            arrayList = new ArrayList<>();
            this.byEvent.put(str2, arrayList);
        }
        for (int i = 0; i < arrayList.size(); i++) {
            Subscription subscription = arrayList.get(i);
            if (subscription.sink == sink && eq(subscription.pluginId, str)) {
                return;
            }
        }
        arrayList.add(new Subscription(str, str2, sink));
    }

    public synchronized void unsubscribePlugin(String str) {
        int i;
        if (str == null) {
            return;
        }
        ArrayList arrayList = new ArrayList();
        Iterator<Map.Entry<String, List<Subscription>>> it = this.byEvent.entrySet().iterator();
        while (true) {
            i = 0;
            if (!it.hasNext()) {
                break;
            }
            Map.Entry<String, List<Subscription>> next = it.next();
            List value = next.getValue();
            ArrayList arrayList2 = new ArrayList();
            while (i < value.size()) {
                if (!str.equals(((Subscription) value.get(i)).pluginId)) {
                    arrayList2.add((Subscription) value.get(i));
                }
                i++;
            }
            value.clear();
            value.addAll(arrayList2);
            if (value.isEmpty()) {
                arrayList.add(next.getKey());
            }
        }
        while (i < arrayList.size()) {
            this.byEvent.remove(arrayList.get(i));
            i++;
        }
    }

    public synchronized void unsubscribe(String str, String str2, Sink sink) {
        List<Subscription> list = this.byEvent.get(str2);
        if (list == null) {
            return;
        }
        for (int size = list.size() - 1; size >= 0; size--) {
            Subscription subscription = list.get(size);
            if (subscription.sink == sink && eq(subscription.pluginId, str)) {
                list.remove(size);
            }
        }
        if (list.isEmpty()) {
            this.byEvent.remove(str2);
        }
    }

    public int publish(String str, JSONObject jSONObject) {
        synchronized (this) {
            List<Subscription> list = this.byEvent.get(str);
            if (list != null && !list.isEmpty()) {
                ArrayList arrayList = new ArrayList(list);
                int i = 0;
                for (int i2 = 0; i2 < arrayList.size(); i2++) {
                    try {
                        ((Subscription) arrayList.get(i2)).sink.onEvent(jSONObject);
                        i++;
                    } catch (Throwable th) {
                    }
                }
                return i;
            }
            return 0;
        }
    }

    public synchronized int subscriberCount(String str) {
        List<Subscription> list;
        list = this.byEvent.get(str);
        return list == null ? 0 : list.size();
    }

    public synchronized int subscriberCountByPlugin(String str) {
        int i;
        i = 0;
        for (List<Subscription> list : this.byEvent.values()) {
            for (int i2 = 0; i2 < list.size(); i2++) {
                if (str.equals(list.get(i2).pluginId)) {
                    i++;
                }
            }
        }
        return i;
    }

    public synchronized void clear() {
        this.byEvent.clear();
    }

    private static boolean eq(String str, String str2) {
        if (str == null) {
            return str2 == null;
        }
        return str.equals(str2);
    }
}
