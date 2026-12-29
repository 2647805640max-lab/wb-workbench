# 安全收口：APK 去内嵌 token + 收紧明文流量（vc91 / 0.0.10）

- 日期：2026-12-28 23:40 – 2026-12-29 00:05（Asia/Shanghai）
- 任务：`task-9`（team tree `tree-7a26a157abfb1044`）；执行：phone-ui；基线 commit `9ef5b79`
- 范围：`_phone_pull/wb_dec_vc87`（PcChat.smali / AndroidManifest.xml / res/xml / apktool.yml / assets/ui/pc-core.js）、`_phone_pull/wb_vc91_*`、`scripts/test_security_apk_20261228.py`、本文件。**未改** `wb_api.py`、`config.json`、`.pc-bridge.md`/手机笔记、其它后端/队友代码；**未轮换 token**（按 lead 指示留给 root 在安装后做）。
- 凭据纪律：token 只在脚本内存中读取用于字节计数/哈希指纹，**本文件、脚本输出、日志均不含 token 值**（只出现长度与 sha256 前 12 位）。cookie 值同样不打印。

## 0. 结论速查

| 项 | 结果 |
|---|---|
| 最终 APK | `_phone_pull/wb_vc91_signed.apk`，**122,843,064 B**，sha256 **`b969a897014bbd268c6caa2cd0c53c820bb0c5373868c3dbee02876752cb2af5`** |
| 版本 | `versionCode=91` / `versionName=0.0.10`（`aapt2 dump badging` + 真机 `dumpsys package` 均为 91/0.0.10） |
| 签名 | debug 证书 SHA-256 **`0ff975c7980d31a0405b0569e53d5e3d2bbdc655b4781c396ea805654c9ec6f4`**（CN=Android Debug，与 vc88/89/90 同一把）；`apksigner verify` exit 0；`zipalign -c 4` exit 0 |
| 内嵌 token | **已移除**：vc91 APK 57 个条目（含 4 个 dex、resources.arsc、全部 assets/res）token 字节出现 **0 次**；源码树 2,100+ 文件 **0 次**；vc90 旧包同类扫描 1 次（证明扫描器有效） |
| vault 缺失行为 | `PcChat.load()` 在既无 vault `.pc-bridge.md` 又无 `/sdcard/Documents/DSH-Notes/.pc-bridge.md` 时 **返回 null**（不再回退内嵌 token/base/model）；调用方统一按「未配置」明确失败，不发出无/空 token 的请求 |
| 明文流量 | Manifest：`usesCleartextTraffic="false"` + `networkSecurityConfig="@xml/network_security_config"`；NSC：`base-config cleartext=false`，仅 `127.0.0.1 / localhost / ::1` 的 `domain-config cleartext=true`（编译产物 AXML 逐项解析通过） |
| 离线测试 | `python scripts\test_security_apk_20261228.py --no-device` → exit 0，**PASS 40 / FAIL 0 / SKIP 1**（SKIP=真机，已另行全量跑） |
| 全量测试（含真机） | `python scripts\test_security_apk_20261228.py` → exit 0，**PASS 56 / FAIL 0 / SKIP 0**；日志 `_phone_pull/wb_vc91_selftest.log` |
| 安装 | `adb -s 7b557194 install -r wb_vc91_signed.apk` → `Success`；`versionCode=91`、`versionName=0.0.10`；pid 12097 存活、`MainActivity` 前台；截图 `_phone_pull/wb_vc91_after_install.png`（新 UI 正常渲染，WebView 本地页可加载） |
| 真机关键证据 | 本地 8790 `GET /` 200（17,696 B）；`GET /api/pc/config` → `hasToken=true, hasConfig=true, base=https://example.com`；`GET /api/pc/handshake?refresh=1` → `ok=true, modelName=trunk40-UD-IQ4_XS, mode=text, rttMs=561`；`wb-notify` 10s 内 3 次 `poll items=0`；`state/device_auth.json` `last_seen` 推进 36.1s；logcat 无 CLEARTEXT 拦截/`token empty`/`cfg is null`/`FATAL EXCEPTION`/NSC 解析异常 |
| 回滚 | `_phone_pull/wb_vc90_signed.apk`（122,789,393 B，sha256 `50809a61e1ac4cff6c0ec64c3976bf619738d2826dedf85a328e528a622986bf`）保留；`adb -s 7b557194 install -r -d …`（降级需 `-d`） |

> **构建快照说明（重要）**：另一个会话（UI-REF / PHONE-UI-REDESIGN）在我构建期间仍在并发修改 `assets/ui`（pc-computer.js / pc-nav.css / pc-monitor.js 等）和 `smali`（PcShell / LocalServer 的 share 改动）。按 lead 指示不等其冻结：我在 **2026-12-28T23:58:27+08:00** 对 `wb_dec_vc87` 做整目录快照（排除 `build/`）到 `_phone_pull/wb_vc91_buildsnap`，**从快照构建**，并把快照内 23 个 `assets/ui` 文件逐文件 sha256 写入 `_phone_pull/wb_vc91_buildsnap_manifest.json`。因此「APK assets/ui 一致」的口径是 **== 构建快照**（23/23 全一致，无多余文件）；快照之后 live 树的 UI 改动（测试时 1 个文件 `pc-computer.js:changed`）不计 FAIL、也不在 vc91 APK 内。快照同时包含另一会话截至 23:58:27 已写入的 smali 改动（PcShell/LocalServer），非本任务改动、未由本任务审阅。

## 1. 内嵌 token 移除

### 1.1 发现（不打印值）

- token 指纹：`len=32`，`sha256[:12]=906d9bab20d1`（仅作标识，非原值）。
- 扫描方式：从 `config.json` 读 `auth.token` 到内存，对字节做 `count()`；同时扫小写原值与大写变体；只输出文件/条目名与次数。
- 修改前命中（2026-12-28 23:40 左右）：
  - 解包树 `wb_dec_vc87` 2,114 文件：**仅** `smali/com/local/workbench/PcChat.smali` 命中 **2 次**——(a) `.field private static final DEF_TOKEN:Ljava/lang/String; = "<原值>"`（方法区 L30 附近）；(b) `load()` 无配置回退块里 `const-string v1, "<原值>"` → `iput-object v1, v0, PcChat$Cfg;->token`。
  - APK：`wb_vc90_signed.apk`、`wb_vc89_signed.apk`、`wb_vc88_signed.apk` 均只在 `classes.dex` 命中 **1 次**（编译后字符串池合并）。
  - `assets/*`、`res/*`、`lib/*`、`original/*`、其它 smali/dex：**0 次**。`PcPrefs` 只存 `engine`/`last_base`，不存 token。
- 相关读取路径（vc90 反编译核对）：`PcChat.readConfigText()` 先读 `Core.vault().read(".pc-bridge.md")`，空/异常再读 `/sdcard/Documents/DSH-Notes/.pc-bridge.md`、`/storage/emulated/0/Documents/DSH-Notes/.pc-bridge.md`（≤256KB，UTF-8）；`PcChat.load()` 解析 `base:` / `token:` / `model:` 三行；只有 `readConfigText()` 为 null/空时才走内嵌回退。

### 1.2 改动（`smali/com/local/workbench/PcChat.smali`）

- 删除字段 `DEF_TOKEN`（`.field private static final DEF_TOKEN:… = "<原值>"` 整行）→ 源码树中 `DEF_TOKEN` 出现 0 次。
- `load()` 的无配置回退（L2603–2606）改为只返回 null：

```smali
    .line 139
    :cond_8
    :goto_3
    const/4 v0, 0x0
    :try_end_0
    .catchall {:try_start_0 .. :try_end_0} :catchall_0

    .line 141
    return-object v0
```

  （原来这里是 `new-instance PcChat$Cfg` + `base="https://example.com"` + `token="<原值>"` + `model="qwen4"`。现在 try 区与 catchall 都返回 null。）
- `load()` 上方加注释（L2432–2434）：`# vc91 security: NO embedded token. Missing vault config (.pc-bridge.md) / sdcard notes => load() returns null. Callers treat null as noconfig (explicit failure; no request is sent with an empty token).`
- 解析分支（有配置时）**未改**：仍从 vault/notes 文本读 `base:` / `token:` / `model:`；`token:` 为空时 `Cfg.token=""`（构造器默认），下游按失败处理（见下）。
- `DEF_BASE`（`https://example.com`）常量仍保留，仅用于 `fetchCandidates()` 的公网候选地址（非凭据）；`load()` 回退不再使用它。
- 未改 `PcChat$Cfg` 构造器（base/token/model 默认空串）。

### 1.3 vault 缺失时的行为（明确失败，不静默空 token）

`load()` 返回 null 后，各调用方的既有失败路径（vc90 反编译源码核对，均未改调用方）：

| 调用方 | 行为 |
|---|---|
| `PcShell.doHandshake()` | `cfg==null` → `fail("未配置电脑地址与令牌", "noconfig", "")` → `ok:false` |
| `PcShell` 其余 30+ 个入口（`sessionDelete/.../configPost` 等） | 逐个检查 `if (cfgLoad == null) return fail("还没配置 PC 地址", "noconfig", …)`；`configGet()` → `hasConfig=false, hasToken=false`（不抛异常） |
| `PcChat.chat()/complete()/status()/sessionRequest()` | `cfg==null` → `Result.error="还没配置 PC 地址…"` / `{ok:false,error:"no_config"}` / `return null` |
| `PcOutbox.jsonGet()/fetch()` | `cfg==null` → `fail("还没配置 PC 地址", "noconfig")` / `Binary.error="还没配置 PC 地址"` |
| `PcTasks.available()` | `PcChat.load() != null` → false（不启用 PC 提取） |
| `DeviceAuth.ensurePairing()` | `cfg==null` → 直接 return（不配对、不发请求） |
| `WorkbenchNotifications.tick()` | `cfg==null` → `Log.w("wb-notify","cfg is null")` 并 return；`token` 为空 → `Log.w(...,"token empty")` return（不发自空 token 的请求） |
| `LocalServer` 简单对话走 PC 分支 | `PcChat.load() != null` 才进入（否则走本机/云端分支） |

结论：vault 缺失 → `load()==null` → UI/接口得到 `ok:false`/`noconfig` 或 `hasConfig=false` 的明确「未配置」失败；不会静默带空 token 请求 PC。若 vault 文件存在但缺 `token:` 行 → `Cfg.token=""`：`open()` 不加 `X-WB-Token` 头，缺失路径会得到 401/403 → 文案「PC 拒绝了令牌（HTTP 401）」；`WorkbenchNotifications` 直接记 `token empty` 不发请求——同样是显式失败，不会伪装成功。

### 1.4 「token 只来自 vault」的实测证据

- 安装最终 vc91 后（旧 token 仍在 vault/notes 内、未轮换）：`GET /api/pc/config` → `ok=true, hasToken=true, hasConfig=true, model=Qwen4-35B-a3b, base=https://example.com`。APK 已无任何内嵌 token 字节，因此该 `hasToken=true` 只能来自 vault/notes 配置。
- `GET /api/pc/handshake?refresh=1` → `ok=true, kind=null, model=Qwen4-35B-a3b, modelName=trunk40-UD-IQ4_XS, mode=text, rttMs=561`（vault token 通过 PC 鉴权，握手成功）。
- 设备侧 `/sdcard/Documents/DSH-Notes/.pc-bridge.md` 存在（`wc -c` = **155 B**；只查大小，未读取/打印内容）。`/sdcard` 笔记文件与 vault 均未被本任务修改（未写入、未删除、未重命名）。

### 1.5 扫描结果（布尔/计数）

| 对象 | 扫描范围 | 命中 |
|---|---|---|
| vc91 源码树（live，最新） | `wb_dec_vc87` 排除 `build/`：2,092 文件 | **0** |
| 构建快照 `wb_vc91_buildsnap` | 2,117 文件 | **0** |
| vc91 APK `wb_vc91_signed.apk` | 57 条目（含 `classes.dex` / `classes2.dex` / `classes3.dex` / `classes4.dex`、`resources.arsc`、全部 `res/*`、`assets/*`、`lib/*`） | **0** |
| jadx 反编译 `classes.dex` 的 `PcChat.java` | 116,129 字符 | **0**，且无 `DEF_TOKEN`；`load()` 反编译为「有配置→解析返回；否则 `return null`」 |
| 对照：`wb_vc90_signed.apk`（旧） | 全条目 | **1**（`classes.dex`）→ 证明扫描器能发现旧泄漏 |

## 2. 明文流量收紧

### 2.1 改动

- `AndroidManifest.xml`（`<application>` 标签，L11）：
  - `android:usesCleartextTraffic="true"` → **`"false"`**
  - 新增 **`android:networkSecurityConfig="@xml/network_security_config"`**
  - 修改后整行：`<application android:extractNativeLibs="true" android:icon="@mipmap/ic_launcher" android:label="私人工作台" android:theme="@android:style/Theme.DeviceDefault.NoActionBar" android:usesCleartextTraffic="false" android:networkSecurityConfig="@xml/network_security_config">`
- 新增 `res/xml/network_security_config.xml`（536 B）：

```xml
<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="true">
        <domain includeSubdomains="false">127.0.0.1</domain>
        <domain includeSubdomains="false">localhost</domain>
        <domain includeSubdomains="false">::1</domain>
    </domain-config>
</network-security-config>
```

语义：默认禁止所有明文 HTTP（含 WebView 与原生 HttpURLConnection）；仅本机回环三个 host 放行——WebView 本地页 `http://127.0.0.1:8790`、本机生图 iframe `http://127.0.0.1:8082`、以及 `localhost`/`::1` 回环地址。公网/内网/Tailscale 域名一律禁止 cleartext（HTTPS 不受影响）。

### 2.2 编译产物核验（不是只看源文件）

自写最小 AXML 解析器（`scripts/test_security_apk_20261228.py` 内 `parse_axml`）解析 APK 内编译后的二进制 XML：

- `AndroidManifest.xml`：`<application>` 的 `usesCleartextTraffic` = **`false`**（typed boolean）；`networkSecurityConfig` = **`@0x7f020000`**；`aapt2 dump resources` 中 `resource 0x7f020000 xml/network_security_config` → 引用一致。
- `res/xml/network_security_config.xml`（APK 内 768 B 编译后 AXML）：`base-config cleartextTrafficPermitted="false"`；`domain-config cleartextTrafficPermitted="true"`；`domain` 文本恰为 `['127.0.0.1','localhost','::1']` 且三个 `includeSubdomains="false"`。

### 2.3 真机验证（vc91 安装后）

- App 启动正常：pid 12097、`MainActivity` 前台，无 `FATAL EXCEPTION`、无 `Resources$NotFoundException`/`XmlPullParserException`（若 NSC 解析失败，Android 会在启动/首次网络请求时直接崩溃；未发生）。
- WebView 本地页可加载（明文 127.0.0.1 放行）：`adb forward tcp:18791 tcp:8790` 后 `GET /` → **200**，17,696 B，HTML 内含 pc-core.js；截图 `_phone_pull/wb_vc91_after_install.png` 显示新 UI（「电脑」页）已正常渲染并加载到实时数据。WebView 实际渲染本身也是 127.0.0.1:8790 明文可用的证据（页面由该服务提供并执行脚本）。
- `/api/*` 本地接口：先 `GET /` 取 `Set-Cookie: wb_legacy=…`（HttpOnly，本地会话凭据；值不打印），带 cookie 后 `GET /api/pc/config` → 200 `hasToken=true,hasConfig=true`；`GET /api/pc/handshake?refresh=1` → 200 `ok=true`（App 通过本机明文 8790 调本地服务 → 再以 HTTPS 连 `https://example.com`，两段都通）。
- logcat（清空后 10s 窗口，`-t 4000`）：匹配 `CLEARTEXT|not permitted by network security policy|Cleartext HTTP traffic` 的行 **0**；`token empty` 0；`cfg is null` 0；`FATAL EXCEPTION` 0。
- `wb-notify`（原生通知轮询，走 `PcChat.load()` 的 vault token + HTTPS）：10s 内 **3 次** `poll items=0`，未出现 token empty/cfg is null。
- 设备签名请求：`state/device_auth.json` 的 `last_seen` 在测试前后由 `1798473606` → `1798473642`（**+36.1s**），说明 `PcShell` 的 `DeviceAuth.apply` 请求被 PC 接受（依赖 vault token 握手成功）。
- `adb install -r` 为覆盖安装：未卸载，设备密钥/SharedPreferences/vault 均保留。

### 2.4 行为变化与限制（如实记录）

- 该 App 内**非回环的明文 HTTP 现在一律被系统拦截**：包括用户在配置里填 `http://192.168.x.x`、`http://10.x.x.x`、`http://100.x.x.x`（Tailscale CGNAT）等（`PcChat.isSafeBase()` 仍允许这些地址，但 Android NSC 会拒绝明文）。默认配置 `https://example.com` 及候选 `https://backup.example.com` 不受影响；本机 `127.0.0.1:8082`（本机生图 iframe）为回环，放行。若将来需要局域网/Tailscale 明文，需要该地址用 HTTPS（或另行评估 NSC 例外）；本任务按 lead 要求只放行回环。
- 未直接触发「App 内请求外部 http 被拦」的用例（正常功能不发这类请求；未改 vault 配置来制造）；该结论基于 Android NSC 机制 + 编译产物逐项核验 + 真机启动/本地明文/HTTPS 均正常、logcat 无拦截记录。`::1` 的运行时匹配未单独演练（App 实际用 `127.0.0.1`）。

## 3. 版本 / 构建 / 签名 / 安装

### 3.1 版本

- `apktool.yml` L10–11：`versionCode: 90 → 91`、`versionName: 0.0.9 → 0.0.10`。
- `assets/ui/pc-core.js` L13–14：`C.VERSION` 原已是 `'0.0.10'`；`WB_UI_BUILD` `'2026-12-29.1' → '2026-12-29.2'`（注释标注 vc91 安全收口；同时保留该文件里并发 UI 会话的 vc90 说明）。
- `pc-brief`/其它 UI 未由本任务改动（并发 UI 会话的改动原样留在快照与 live 树）。

### 3.2 构建快照（详见 §0 说明）

- 命令/结果：整目录复制 `wb_dec_vc87`（排除 `build/`）→ `_phone_pull/wb_vc91_buildsnap`，**2,117 文件**，快照时刻 **2026-12-28T23:58:27+08:00**。
- 快照自检：token 字节 0 次；全部 `.smali` 方法内无重复 label（自写扫描，排除 `pswitch_*` 表项）；23 个 `assets/ui` 文件中全部 `.js` 通过 `node --check`；无 token/凭据文件混入。
- 清单：`_phone_pull/wb_vc91_buildsnap_manifest.json`（快照时刻、23 个 UI 文件的 size/mtime/sha256、4 个安全源文件 sha256）。
- 安全源文件哈希（快照=live，测试时一致）：
  - `PcChat.smali` 154,674 B `6c1c3f527bababcbfa06db0a79c4dd0c6dc14a47c0c67bfc51dc79e6274ac021`
  - `AndroidManifest.xml` 4,674 B `d100fd979538f5b5f47a96460b84a6185ade71b699c267ca68ae699d65349bc2`
  - `res/xml/network_security_config.xml` 536 B `0cd4e88015c27adf54e218ef85752df85fceb2c83adb213c5ef8ebd43504c812`
  - `apktool.yml` 377 B `ecd4efd663684b7e8240dc0deb520b3c3614984f9c3a508f33b0d09e05e2886c`
  - `assets/ui/pc-core.js`（快照内）14,311 B `33ed082caa9ad7ace1b261572d071aee0a94d1829da839e4bb8b5ed4fe2371b1`；UI 23 文件合计 733,898 B（清单见 manifest）。
- 快照目录保留在 `_phone_pull/wb_vc91_buildsnap`（153,212,876 B，含构建产物 `build/`）；仅作证据/复现，可删（不影响 APK，`wb_vc91_buildsnap_manifest.json` 足以复核 APK 的 assets/ui）。

### 3.3 构建过程（命令与退出码）

```powershell
# 从快照构建（不用 live 树，避免并发改动混入；build/ 已排除 → 天然清缓存）
java -jar <TOOLS_DIR>\apktool\apktool.jar b <WB_ROOT>\_phone_pull\wb_vc91_buildsnap -o <WB_ROOT>\_phone_pull\wb_vc91_unsigned.apk   # exit 0，23:58:56
<ANDROID_SDK> -f 4 wb_vc91_unsigned.apk wb_vc91_aligned.apk                         # exit 0
<ANDROID_SDK> sign --ks ~/.android/debug.keystore --ks-pass pass:android --key-pass pass:android --ks-key-alias androiddebugkey --out wb_vc91_signed.apk wb_vc91_aligned.apk   # exit 0
apksigner.bat verify --print-certs wb_vc91_signed.apk        # exit 0；SHA-256 0ff975c7…9ec6f4
aapt2.exe dump badging wb_vc91_signed.apk                    # versionCode='91' versionName='0.0.10'
zipalign.exe -c 4 wb_vc91_signed.apk                         # exit 0
adb -s 7b557194 install -r wb_vc91_signed.apk                # Success
adb -s 7b557194 shell am start -n com.local.workbench/.MainActivity   # 启动（装后当时前台是微信）
```

构建过程留档（避免重复踩坑）：

1. **23:51 第一次构建**（从 live 树）成功，badging 91/0.0.10，但随即发现 live `assets/ui` 又被并发会话改动（pc-monitor.js 23:51:41 等），离线检查 4 个文件 sha 不一致 → 该包作废，改走快照。另外 23:51 构建后 live `wb_dec_vc87/build/` 被另一会话使用（23:57:10 出现新 `build/apk/classes.dex`），所以后续坚持**从快照构建**，不碰 live 的 build 缓存。
2. **快照 #1（23:56:21）构建失败**：`Could not smali file: …\wb_vc91_buildsnap\smali\com\local\workbench\PcShell.smali[9090,4] There is already a label with that name.` —— 并发会话当时正把 share 相关代码写进 live `PcShell.smali`（23:57:07 改完，出现重复 `:cond_5` 的中间态）。等 live 修复后重取快照（并新增方法内重复 label 扫描，排除 `pswitch_*` 表项；首次扫描误报 `pswitch` 属正常 smali 结构，已修正）→ 快照 #3 通过。
3. **最终快照 #3（23:58:27）**构建成功。23:59:01 zipalign、23:59:02 签名。之后只安装了两次：23:56 左右装过一次 23:51 的第一版 vc91（用于先跑真机），00:00 前重装最终包（`pid` 变 12097）。最终 APK 即 §0 所列哈希。

### 3.4 产物

| 文件 | 字节 | sha256 |
|---|---|---|
| `_phone_pull/wb_vc91_unsigned.apk` | 122,715,291 | `dc86ce645d153cddf5291ce46be539c3225ca2088b0ebf0eb8eb89560fc754f4` |
| `_phone_pull/wb_vc91_aligned.apk` | 122,715,345 | `ffcdd8ddceae2bc458f70c5347dbb31481fda0497e36009f24f094ec5e011049` |
| **`_phone_pull/wb_vc91_signed.apk`（最终）** | **122,843,064** | **`b969a897014bbd268c6caa2cd0c53c820bb0c5373868c3dbee02876752cb2af5`** |
| 回滚 `_phone_pull/wb_vc90_signed.apk` | 122,789,393 | `50809a61e1ac4cff6c0ec64c3976bf619738d2826dedf85a328e528a622986bf` |

- `apksigner verify --print-certs`：`C=US, O=Android, CN=Android Debug`；SHA-256 `0ff975c7980d31a0405b0569e53d5e3d2bbdc655b4781c396ea805654c9ec6f4`。
- APK 内 `assets/ui`：与构建快照清单 **23/23 文件 sha256 一致**、无快照外多余文件（脚本断言）。
- APK 内 `assets/ui` 与测试时刻的 live 树：1 个文件（`pc-computer.js`）不同（并发 UI 会话在快照后继续改）——按 lead 指示 **不计 FAIL**，脚本以 `INFO` 打印。
- 版本/证书/对齐/扫描/源码检查结果见 §0、§1.5、§2.2。

### 3.5 安装后状态与证据

- `dumpsys package com.local.workbench`：`versionCode=91 minSdk=24 targetSdk=35`、`versionName=0.0.10`。
- `pidof` → `12097`；`topResumedActivity=com.local.workbench/.MainActivity`。
- 截图：`_phone_pull/wb_vc91_after_install.png`（1200×2670，00:01 截取；新「电脑」页正常显示「电脑在线 · 一切正常」、GPU/内存/队列/服务/QIS/链路与底部 5 栏导航 —— 说明基于快照打包的 UI 与 WebView 本地明文加载均正常）。
- 测试日志：`_phone_pull/wb_vc91_selftest.log`（56 PASS / 0 FAIL / 0 SKIP）。
- （设备端中间文件 `/sdcard/wb_vc91_after_install.png` 未清理；截图副本在 `_phone_pull/`。）

## 4. 测试脚本

`scripts/test_security_apk_20261228.py`（Python 3，复用 `adb` / `<ANDROID_SDK>` / `<TOOLS_DIR>\jadx`）：

```powershell
python <WB_ROOT>\scripts\test_security_apk_20261228.py --no-device   # 离线：exit 0，PASS 40 / FAIL 0 / SKIP 1
python <WB_ROOT>\scripts\test_security_apk_20261228.py                # 含真机：exit 0，PASS 56 / FAIL 0 / SKIP 0
# 可选：--apk <path> --no-jadx --port 18791
```

覆盖内容：

- **A 源码树**（20 项 PASS）：token 字节 0；`PcChat.smali` 无 `DEF_TOKEN`/无 token 字面量；`load()` 回退块只剩 `const/4 v0, 0x0` 返回 null；Manifest 源两属性；NSC 源 XML 语义（base=false / domain-config=true / 3 个 domain 精确相等）；`apktool.yml` 91/0.0.10；`pc-core.js` `C.VERSION=0.0.10` 与 `WB_UI_BUILD=2026-12-29.2*`。
- **B 产物 APK**（20 项 PASS + 1 INFO）：57 条目 token 0 次、4 个 dex；vc90 基线命中 1（扫描器自证）；assets/ui == 快照清单 23/23 + 无多余；安全源文件仍与快照一致；badging 91/0.0.10；证书 SHA-256；zipalign -c；编译后 Manifest AXML（application 的 usesCleartextTraffic=false、NSC 引用 0x7f020000 对应 xml/network_security_config）；编译后 NSC AXML（base/domain-config/domains/includeSubdomains）；jadx 反编译 `classes.dex` 的 `PcChat.java` 无 token/DEF_TOKEN 且 `load()` 缺失分支 `return null`。
- **C 真机**（16 项 PASS）：包版本 91/0.0.10；进程存活/前台；adb forward → 本地 `GET /` 200 + 下发会话 cookie（不打印值）；`/api/pc/config` `hasToken=true,hasConfig=true`；`/api/pc/handshake?refresh=1` `ok=true`（记录 model/modelName/mode/rttMs，不打印敏感字段）；清 logcat 后 10s 窗口：`wb-notify poll` ≥2 次、无 CLEARTEXT 拦截、无 `token empty`、无 `cfg is null`、无 `FATAL EXCEPTION`、无 NSC/启动资源异常；`state/device_auth.json` `last_seen` 推进。

说明：本地 `/api/*` 需要本地会话 cookie（`GET /` 的 HTML 响应带 `Set-Cookie: wb_legacy=…; HttpOnly; SameSite=Strict`），脚本用 `http.cookiejar` 自动携带；**第一次直接不带 cookie 的探测得到 403 `缺少会话凭据`，是预期鉴权（不是 App 故障），已修正测试方法**。cookie 值同样不打印、不落盘。

## 5. 回滚

```powershell
adb -s 7b557194 install -r -d <WB_ROOT>\_phone_pull\wb_vc90_signed.apk
# 或回到基线源码：git checkout 9ef5b79 -- <files>（见下）
```
- `wb_vc90_signed.apk`：122,789,393 B，sha256 `50809a61e1ac4cff6c0ec64c3976bf619738d2826dedf85a328e528a622986bf`；同 debug 证书，`-d` 允许降 versionCode；不卸载、不丢数据。
- ⚠️ 回滚到 vc90 会重新带回**内嵌旧 token** 与 `usesCleartextTraffic=true`，安全上只应作应急；root 轮换 token 后 vc90 内嵌的旧 token 已失效。
- 源码回退：
  - `worktree_backup` 备份（含修改前原件）：`~\.agents\file-guard\aab96cc4308073ffea3e775619b0e2c4\external\<WB_ROOT>\_phone_pull\wb_dec_vc87\…` 下 `smali\com\local\workbench\PcChat.smali`、`AndroidManifest.xml`、`apktool.yml`、`assets\ui\pc-core.js`。注意：这些备份里的 `PcChat.smali` 仍含原 token 字面量（轮换后即失效）；**不要整文件回滚 `pc-core.js`/其它 UI 文件**（并发 UI 会话已在其上继续改动），只需回退安全相关 hunk（PcChat.smali/Manifest/NSC/apktool.yml；`pc-core.js` 仅一行 `WB_UI_BUILD`）。
  - 新增文件：`res/xml/network_security_config.xml`（删除即可撤销 NSC，但同时要改回 Manifest 的两个属性）；构建快照/清单/自测日志/截图在 `_phone_pull/wb_vc91_*`（可删）。
  - 基线 commit `9ef5b79`（wb 2026-12-28 稳定基线）不含本次改动；`git checkout 9ef5b79 -- _phone_pull/wb_dec_vc87/smali/com/local/workbench/PcChat.smali …` 也可还原（但会把并发会话之后对 PcShell/LocalServer 的改动风险留给他们自行处理；回滚前先与其对齐）。
- 旧版本 APK 说明：`_phone_pull/` 下历史包（vc88/vc89/vc90 及更早 `wb_*.apk`）都内嵌同一旧 token；本任务未改它们。**轮换 token 后这些旧包里的 token 即失效**；建议不要继续分发旧包。

## 6. 未验证项 / 已知限制 / 瑕疵留档

| 项 | 说明 |
|---|---|
| vault 缺失的真机演练 | 未做（不能改/删手机笔记与 vault）。证据链：jadx 反编译 `load()` 缺失→`return null`；静态单测断言 smali 回退只 `const/4 v0, 0x0`；逐个调用方（PcShell/PcOutbox/PcChat/PcTasks/DeviceAuth/WorkbenchNotifications/LocalServer）的 null 分支已源码核对并列表（§1.3）。`/api/pc/config` 的 `hasConfig=false` 逻辑来自同一 `cfg==null` 分支。 |
| App 内非回环明文 HTTP 被拦的实际触发 | 未直接发一个 `http://` 外网/内网请求验证拦截文案（正常配置是 HTTPS，且不能改 vault）。依据：Android NSC 官方语义 + 编译后 Manifest/NSC AXML 逐字段核验 + 真机启动/本地 127.0.0.1 明文可用/HTTPS 可用/logcat 无 CLEARTEXT。 |
| `::1` 运行时匹配 | 未演练（App 实际用 `127.0.0.1`/`localhost`）；NSC 已列出 `::1`（includeSubdomains=false）。 |
| 局域网/Tailscale `http://` base | 按新策略会被拦截（行为变化）；vault 现用 `https://example.com`，未改配置测试 LAN http 场景。 |
| 轮换 token + 推送新笔记后的 | root 负责（在安装 vc91 之后）；本任务验证的是「轮换前、vault 旧 token 仍可用」；轮换后预期 vc91 从新笔记读取新 token 继续工作，未由我验证。 |
| 其它会话的并发改动 | 构建快照包含 UI 改版（底部 5 栏/电脑页/分享等）与 PcShell/LocalServer share 改动（截至 23:58:27）；这些非本任务改动、未由本任务审阅；快照后他们的最新改动不在 vc91 APK 内。live 树 `assets/ui` 与快照有差异（测试时 1 个文件），不计 FAIL。 |
| 历史 APK / 备份中的旧 token | `wb_vc90/89/88*.apk`、`worktree_backup` 的旧 `PcChat.smali`、设备上可能存在的旧装包缓存都含旧 token；本次只保证 vc91 安装包与源码树 0 命中；轮换后旧 token 失效。 |
| **操作瑕疵（如实留档）** | 定位 `DEF_TOKEN` 期间有一次未脱敏的 `grep` 把含原值的 `PcChat.smali` 行打印到了本地工具日志（仅终端/会话日志，未写入任何文档、脚本、测试输出或本报告；之后所有定位/核验改为脚本布尔/计数与脱敏输出）。该 token 已由 root 安排在本任务后轮换，且 vc90 及更早 APK 本就内嵌它。 |
| 真机并发 | 测试期间另一会话也在操作手机/改 UI；最终真机检查窗口（10s logcat + 三次本地接口调用）全部通过；截图显示的是当时新 UI 的「电脑」页。 |

## 7. 证据文件

| 文件 | 内容 |
|---|---|
| `_phone_pull/wb_vc91_signed.apk` | 最终 vc91 安全包（见 §3.4 哈希） |
| `_phone_pull/wb_vc90_signed.apk` | 回滚包（未改） |
| `_phone_pull/wb_vc91_buildsnap/` | 构建快照（2,117 文件；含构建产物；153,212,876 B，可删） |
| `_phone_pull/wb_vc91_buildsnap_manifest.json` | 快照时刻、23 个 UI 文件 sha256/size/mtime、4 个安全源文件 sha256 |
| `_phone_pull/wb_vc91_selftest.log` | `test_security_apk_20261228.py` 全量输出（56 PASS / 0 FAIL / 0 SKIP） |
| `_phone_pull/wb_vc91_after_install.png` | 安装 vc91 后真机截图（新 UI「电脑」页） |
| `scripts/test_security_apk_20261228.py` | 可复跑校验脚本（不含任何密钥） |

## 8. 2026-12-29 00:45 收尾补记（并发 UI 会话覆盖 vc91 产物）

- 本文件 §2–§4 的验收对象是 phone-ui 在 **23:59:02** 构建的 `b969a897…52cb2af5`（122,843,064 B，含真机 56/0/0、轮换前旧 vault token 握手、轮换后 00:06 App 重启 `last_seen` +65 s）。
- 此后并发 UI 会话在 **00:12:54** 重建并覆盖了同一路径 `_phone_pull/wb_vc91_signed.apk`（并在 00:13:01 真机 `install -r`，仍为 vc91/0.0.10）。**当前盘上/真机上的 vc91 = `665bb27b94061121baaeb745838e0670332d82e11b68bb43313c54324f21abc8`**（122,843,064 B）。被覆盖的 `b969a897…` 未另行留存。
- root 对当前 `665bb27b…` 独立复扫（值只在内存，不打印）：
  - 57 条目（4 dex + resources.arsc + assets + res + lib）旧 token **0 次**、新 token **0 次**；
  - `res/xml/network_security_config.xml` 存在；aapt2 `versionCode=91 versionName=0.0.10`；Manifest `usesCleartextTraffic=false`、`networkSecurityConfig=@0x7f020000`（即 `xml/network_security_config`）；NSC base `cleartextTrafficPermitted=false`，`127.0.0.1` / `localhost` / `::1` 三个 domain 允许且 `includeSubdomains=false`；
  - `apksigner verify` 证书 SHA-256 仍 `0ff975c7980d31a0405b0569e53d5e3d2bbdc655b4781c396ea805654c9ec6f4`。
- 因此：「去内嵌 token + 明文收紧」在最终 `665bb27b…` 上仍成立（静态复核）；「含真机安全断言 56/56」是在 `b969a897…` 上做的；`665bb27b…` 的真机功能/UI/分享/电脑页证据见 `docs/PHONE-UI-REDESIGN-20261229.md` §10（00:13–00:16，含新 token 生效后的实时电脑页与分享链路）。两部设备后离线（`adb devices` 空），未再重跑安全专项真机断言。
- 另有 E2E 会话 00:42 生成的 `_phone_pull/wb_vc92_signed.apk`（122,900,466 B，58 条目，含 classes5.dex，E2E 默认关闭，**未安装**）：root 复扫旧/新 token 均 0、`has_nsc=True`；属 `docs/E2E-LINK-20261229.md` 范围，不在本次 P0/P1 tag 内。
