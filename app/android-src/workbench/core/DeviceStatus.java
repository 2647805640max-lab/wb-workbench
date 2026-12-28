package com.local.workbench.core;

import android.content.Context;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public final class DeviceStatus {
    public static final int LOW_BATTERY_PERCENT = 15;
    public static final int THERMAL_CRITICAL = 4;
    public static final int THERMAL_EMERGENCY = 5;
    public static final int THERMAL_LIGHT = 1;
    public static final int THERMAL_MODERATE = 2;
    public static final int THERMAL_NONE = 0;
    public static final int THERMAL_SEVERE = 3;
    public static final int THERMAL_SHUTDOWN = 6;
    public static final int THERMAL_UNKNOWN = -1;
    public static final int UNKNOWN = -1;

    public interface Reader {
        int batteryLevel();

        boolean charging();

        boolean powerSaveMode();

        int thermalStatus();
    }

    private DeviceStatus() {
    }

    public static final class Snapshot {
        public final int batteryLevel;
        public final boolean charging;
        public final boolean degraded;
        public final boolean powerSave;
        public final String reason;
        public final boolean skipLocalModel;
        public final boolean suggestCloud;
        public final int thermal;
        public final String thermalName;

        Snapshot(int i, boolean z, boolean z2, int i2, String str, boolean z3, String str2, boolean z4, boolean z5) {
            this.batteryLevel = i;
            this.charging = z;
            this.powerSave = z2;
            this.thermal = i2;
            this.thermalName = str;
            this.degraded = z3;
            this.reason = str2 == null ? "" : str2;
            this.suggestCloud = z4;
            this.skipLocalModel = z5;
        }

        public JSONObject toJson() {
            JSONObject jSONObject = new JSONObject();
            try {
                jSONObject.put("ok", true);
                jSONObject.put("batteryLevel", Integer.valueOf(this.batteryLevel));
                jSONObject.put("charging", Boolean.valueOf(this.charging));
                jSONObject.put("powerSave", Boolean.valueOf(this.powerSave));
                jSONObject.put("thermal", Integer.valueOf(this.thermal));
                jSONObject.put("thermalName", this.thermalName);
                jSONObject.put("degraded", Boolean.valueOf(this.degraded));
                jSONObject.put("reason", this.reason);
                jSONObject.put("suggestCloud", Boolean.valueOf(this.suggestCloud));
                jSONObject.put("skipLocalModel", Boolean.valueOf(this.skipLocalModel));
            } catch (Throwable th) {
            }
            return jSONObject;
        }

        public String toString() {
            return "Snapshot{battery=" + this.batteryLevel + ", charging=" + this.charging + ", powerSave=" + this.powerSave + ", thermal=" + this.thermalName + ", degraded=" + this.degraded + ", reason=" + this.reason + "}";
        }
    }

    public static Snapshot snapshot(Context context) {
        return snapshot(new AndroidReader(context));
    }

    public static Snapshot snapshot(Reader reader) {
        int iBatteryLevel;
        boolean zCharging;
        int i;
        boolean z;
        int i2;
        boolean z2;
        int i3 = -1;
        boolean zPowerSaveMode = false;
        if (reader == null) {
            i2 = -1;
            i = -1;
            z2 = false;
            z = false;
        } else {
            try {
                iBatteryLevel = reader.batteryLevel();
                if (iBatteryLevel < 0 || iBatteryLevel > 100) {
                    iBatteryLevel = -1;
                }
            } catch (Throwable th) {
                iBatteryLevel = -1;
            }
            try {
                zCharging = reader.charging();
            } catch (Throwable th2) {
                zCharging = false;
            }
            try {
                zPowerSaveMode = reader.powerSaveMode();
            } catch (Throwable th3) {
            }
            try {
                int iThermalStatus = reader.thermalStatus();
                if (iThermalStatus >= 0 && iThermalStatus <= 6) {
                    i3 = iThermalStatus;
                }
                i = i3;
                z = zPowerSaveMode;
                i2 = iBatteryLevel;
                z2 = zCharging;
            } catch (Throwable th4) {
                i = -1;
                z = zPowerSaveMode;
                i2 = iBatteryLevel;
                z2 = zCharging;
            }
        }
        boolean zIsDegraded = isDegraded(i2, z2, i);
        return new Snapshot(i2, z2, z, i, thermalName(i), zIsDegraded, reasonOf(i2, z2, i), zIsDegraded, zIsDegraded);
    }

    public static boolean isDegraded(int i, boolean z, int i2) {
        if (i2 >= 3) {
            return true;
        }
        return i >= 0 && i <= 15 && !z;
    }

    public static String reasonOf(int i, boolean z, int i2) {
        StringBuilder sb = new StringBuilder();
        if (i2 >= 3) {
            if (sb.length() > 0) {
                sb.append(',');
            }
            sb.append("thermal:").append(thermalName(i2));
        }
        if (i >= 0 && i <= 15 && !z) {
            if (sb.length() > 0) {
                sb.append(',');
            }
            sb.append("battery:").append(i);
        }
        return sb.toString();
    }

    public static String thermalName(int i) {
        switch (i) {
            case THERMAL_NONE /* 0 */:
                return "none";
            case 1:
                return "light";
            case 2:
                return "moderate";
            case 3:
                return "severe";
            case 4:
                return "critical";
            case 5:
                return "emergency";
            case 6:
                return "shutdown";
            default:
                return "unknown";
        }
    }

    public static final class AndroidReader implements Reader {
        private static final int PROPERTY_CAPACITY = 4;
        private static final int SDK_THERMAL_STATUS = 29;
        private static final String SERVICE_BATTERY = "battery";
        private static final String SERVICE_POWER = "power";
        private final Context ctx;

        public AndroidReader(Context context) {
            this.ctx = context;
        }

        @Override // com.local.workbench.core.DeviceStatus.Reader
        public int batteryLevel() {
            int iIntValue;
            Object objSystemService = DeviceStatus.systemService(this.ctx, SERVICE_BATTERY);
            if (objSystemService != null) {
                Object objCall = DeviceStatus.call(objSystemService, "getIntProperty", new Class[]{Integer.TYPE}, new Object[]{4});
                if (!(objCall instanceof Number) || (iIntValue = ((Number) objCall).intValue()) < 0 || iIntValue > 100) {
                    return -1;
                }
                return iIntValue;
            }
            return -1;
        }

        @Override // com.local.workbench.core.DeviceStatus.Reader
        public boolean charging() {
            Object objSystemService = DeviceStatus.systemService(this.ctx, SERVICE_BATTERY);
            if (objSystemService != null) {
                Object objCall = DeviceStatus.call(objSystemService, "isCharging", new Class[0], new Object[0]);
                return (objCall instanceof Boolean) && ((Boolean) objCall).booleanValue();
            }
            return false;
        }

        @Override // com.local.workbench.core.DeviceStatus.Reader
        public boolean powerSaveMode() {
            Object objSystemService = DeviceStatus.systemService(this.ctx, SERVICE_POWER);
            if (objSystemService != null) {
                Object objCall = DeviceStatus.call(objSystemService, "isPowerSaveMode", new Class[0], new Object[0]);
                return (objCall instanceof Boolean) && ((Boolean) objCall).booleanValue();
            }
            return false;
        }

        @Override // com.local.workbench.core.DeviceStatus.Reader
        public int thermalStatus() {
            Object objSystemService;
            int iIntValue;
            if (DeviceStatus.sdkInt() < SDK_THERMAL_STATUS || (objSystemService = DeviceStatus.systemService(this.ctx, SERVICE_POWER)) == null) {
                return -1;
            }
            Object objCall = DeviceStatus.call(objSystemService, "getCurrentThermalStatus", new Class[0], new Object[0]);
            if ((objCall instanceof Number) && (iIntValue = ((Number) objCall).intValue()) >= 0 && iIntValue <= 6) {
                return iIntValue;
            }
            return -1;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static Object systemService(Context context, String str) {
        if (context == null) {
            return null;
        }
        try {
            return context.getClass().getMethod("getSystemService", String.class).invoke(context, str);
        } catch (Throwable th) {
            return null;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static Object call(Object obj, String str, Class<?>[] clsArr, Object[] objArr) {
        if (obj == null) {
            return null;
        }
        try {
            return obj.getClass().getMethod(str, clsArr).invoke(obj, objArr);
        } catch (Throwable th) {
            return null;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static int sdkInt() {
        try {
            return Class.forName("android.os.Build$VERSION").getField("SDK_INT").getInt(null);
        } catch (Throwable th) {
            return 0;
        }
    }
}
