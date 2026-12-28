# 手机端工作台 App（com.local.workbench）

这是一个 Android WebView 壳 + 本地 HTTP 代理的「随身工作台」。

## 结构

| 目录 | 说明 |
|---|---|
| `ui/` | WebView 加载的前端资源。`index.html` 起，`pc-core.js` 是公共层（会话/设置/令牌），`pc-chat.js` 对话与 SSE，`pc-tasks.js` 任务，`pc-image.js` 生图，`pc-brief.js` 简报，`pc-files.js` 文件，`pc-polish.css` 观感。**这是真实源码，改 UI 改这里。** |
| `android-src/` | `com.local.workbench` 的 Java 反编译参考（jadx）。核心类：`MainActivity`（WebView 壳与 `wb://` 协议）、`LocalServer`（`127.0.0.1:8790` 静态托管 + `/api/pc/*` 反代、Cookie 会话、注入 `X-WB-Token`）、`PcChat`（PC 端基址/令牌/模型配置与发现）、`PcShell`、`CloudChat`、`core/*`（模块/工具/向量库/权限网关）等。反编译产物仅供阅读，**不建议直接拿去编译**。 |
| `android-additions/` | 后期手写的原生源码：`WorkbenchNotifications`（前台通知轮询）、`PcOutbox`（PC→手机出件箱）、`PcVoiceAsr`（离线语音转写）、`ShareInbox*`/`DeviceAuth` 等。 |
| `build/` | 打包脚本：`build_files_apk.py` 用 apktool 重建 APK、合并新增 `classes*.dex`、zipalign + 签名；`patch_smali_*.py` 是对 smali 的定点补丁（同步/出件箱/标签/会话时间戳）；`patch_ui_v2.py` 替换 `assets/ui`。 |

## 连接方式

- App 内 `PcChat.DEF_BASE` 指向 PC 的 `wb_api` 地址（发布版为占位域名 `https://203.0.113.10.example.com:8443` / tailnet `100.64.0.1:8210`），`DEF_TOKEN` 与 `config.json → auth.token` 一致（发布版占位 `<WB_TOKEN>`）。
- `PcChat.DISCOVER_URL` 指向一个 GitHub 仓库里的 `endpoint.json`（`your-github-user/wb-bridge`），用于读取随时可变的公网入口地址；不用就置空。
- 公网入口会带 `X-WB-Origin: public`，PC 端据此降级为**只读会话**。

## 重新打包（概要）

1. 准备基座 APK（**本仓库不含**，需你自己的 APK），用 `apktool d` 解出目录，替换 `assets/ui` 为新版 `ui/`。
2. 把 `android-additions/` 编译成 `classes*.dex`（需要对应 android.jar 与依赖 stub，见 `build_files_apk.py` 里的 dex 合并逻辑）。
3. 把需要的 smali 补丁用 `patch_smali_*.py` 打进解码目录。
4. 运行 `build_files_apk.py <TAG>`：apktool 构建 → 合并 dex → zipalign → apksigner 签名（`debug.keystore` 自行生成）。

脚本里的工具路径是 Windows 占位符（`<ANDROID_SDK>`、`<TOOLS_DIR>`），按你的环境改。
