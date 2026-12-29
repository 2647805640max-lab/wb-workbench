# 域名驱动架构优化 · 落地记录（2026-12-28 23:20）

> 任务：用户「按你的都做了吧，派发团队」——把上一轮提出的 P0/P1/P2 在现有架构上落地。
> 验收：`scripts/verify_domain_edge_20261228.py` → 21/21 PASS（exit 0）；`scripts/verify_four_tier.py` → 30/30；站点专项 125/0；UI 专项 278/0；离线回归 34 正常/0 失败/exit 0。
> 子文档：`docs/EDGE-PERF-20261228.md`（头/缓存后端）、`docs/PHONE-NET-20261228.md`（手机 vc90）、`docs/DOMAIN-NEXT-20261228.md`（SSE/OTA/PWA/Access/Worker 设计稿与“不做”结论）。

## 1. 结果一览

| 项 | 状态 | 入口/证据 |
|---|---|---|
| 去 GitHub 地址发现 + 候选固定 `[example.com, backup.example.com]` | ✅ 手机 vc90/0.0.9 | dex 扫 `api.github.com/endpoint.json/wb-bridge/contents/plain-ip` 全 0；`PHONE-NET-20261228.md` |
| 同域备用入口 `backup.example.com` | ✅ | CF 隧道 `wb-vps` → VPS 127.0.0.1:28917（ssh -R → PC 8219）；`backup.example.com/api/health`=200 |
| 快照/探针状态上域名 `snap.example.com` | ✅ | CF 同一隧道 → VPS `127.0.0.1:8088` Caddy 静态；`snap.example.com/38926ea39ccfe41bb848/`=200 32372B；status.json=200 |
| WAF 边缘拦截未授权 `/api/*` | ✅ | 规则 `wb api 未授权边缘拦截`（自定义规则 1/5，阻止，活动）；无 token `/api/caps`=403 CF 页（不到 PC）；token=200；`/api/health`=200；query-token 图片路径仍到源站 401 |
| 手机监控链路观测 | ✅ | `/status.json` 头 `X-WB-Resp-Ms`、`Server-Timing`、`Access-Control-Expose-Headers`；手机 Sheet 真机显示「往返 884ms · 源站 183.6ms · CF 缓存 EXPIRED」+ 60 点链路趋势；`wb_vc90_sheet_verify.png` |
| status 2s/5s 边缘微缓存 | ✅ | Cache Rule `wb status 微缓存`（仅 `/status.json` 或 `/status`；边缘 TTL 按源站、浏览器 TTL 按源站）；实测 `/status.json` HIT/EXPIRED + `Cache-Control: public, max-age=2`、`/status` HIT + `max-age=5` |
| `/api/*`、`/f/*` 永不缓存 | ✅ | Cache Rule `wb api/f 永不缓存`（绕过缓存，活动）；实测 `/api/health` `cf-cache-status: DYNAMIC`、`/f/...` `DYNAMIC` + `no-store`；`/f` 仍按次数/吊销/到期语义，**不可**缓存 |
| 全站缓存清理 | ✅ | 控制台「清除所有内容」，确认「已成功收到清除请求，5 秒内生效」；清后 status 头的 `max-age=14400` 旧默认消失 |
| 旧入口 plain-ip:8443 | 保留（回退） | 仍 200；48h 观察后再退休 |

## 2. 云侧（Cloudflare 控制台 / 隧道）

### 2.1 隧道方式说明（踩坑留档）
- 试图走 Zero Trust 控制台 → 免费计划 → **跳到付款信息页** `zero-trust/checkout/payment`，未填任何信息，立即退出该标签页。
- 改用经典 `cloudflared.exe tunnel login`（浏览器授权 example.com）→ 生成 `~\.cloudflared\cert.pem`（经典流程无需 Zero Trust 团队/付款）。
- `cloudflared tunnel create wb-vps` → ID `<TUNNEL_ID>`，凭据 `~/.cloudflared/<TUNNEL_ID8>-....json`（保留在本机）。
- `cloudflared tunnel route dns wb-vps backup.example.com`、`snap.example.com` → 两个 CNAME 指向该隧道（CF 橙云；解析到 CF anycast 172.67.x/104.21.x 已验证）。

### 2.2 VPS 侧
- `/root/.cloudflared/<TUNNEL_ID8>-....json`（600）+ `/root/.cloudflared/wb-vps.yml`：
  ```yaml
  tunnel: <TUNNEL_ID>
  credentials-file: /root/.cloudflared/<TUNNEL_ID>.json
  ingress:
    - hostname: backup.example.com
      service: http://127.0.0.1:28917
    - hostname: snap.example.com
      service: http://127.0.0.1:8088
    - service: http_status:404
  ```
- systemd `/etc/systemd/system/wb-vps-tunnel.service`（`/usr/local/bin/cloudflared --no-autoupdate --config /root/.cloudflared/wb-vps.yml tunnel run`，Restart=always；已 enable+start；日志有 4 条 Registered tunnel connection lax01/lax12）。
- Caddy 新增仅回环的静态站点：
  ```
  http://:8088 {
      bind 127.0.0.1
      root * /var/www/wb-snapshot
      file_server
  }
  ```
  **踩坑**：最初写 `http://127.0.0.1:8088`，Caddy 同时按 Host=127.0.0.1 匹配；cloudflared 转发 Host=snap.example.com → 不匹配 → 返回 200 空体（Content-Length 0）。改为 `:8088 + bind 127.0.0.1` 后 `snap.example.com/<slug>/`=200 32005B。`caddy validate` + `systemctl restart caddy`；备份 `/etc/caddy/Caddyfile.bak.*`。
- 旧 8443 plain-ip `/snap/*` 路由未动仍可用。原 quick tunnel（finhub 8787）未动。

### 2.3 WAF 自定义规则
- 规则名：`wb api 未授权边缘拦截`；动作：阻止；活动。表达式（免费版可用，无 `matches` 正则，踩过 “not entitled… WAF Advanced” 的坑）：
  ```
  (starts_with(http.request.uri.path, "/api/") and http.request.method ne "OPTIONS"
   and http.request.uri.path ne "/api/health" and http.request.uri.path ne "/api/device/pair"
   and not any(http.request.headers["x-wb-token"][*] ne "")
   and not any(http.request.headers["authorization"][*] ne "")
   and not (http.request.uri.query contains "token="
            and (http.request.uri.path eq "/api/image"
                 or starts_with(http.request.uri.path, "/api/img/")
                 or starts_with(http.request.uri.path, "/api/images/")
                 or (starts_with(http.request.uri.path, "/api/job/") and ends_with(http.request.uri.path, "/image")))))
  ```
- 实测：无 token `/api/caps`、`/api/share/list`、`/api/device/status` → **403 CF HTML**（zone 级，backup 子域同样）；带 token → 200；无 token `/api/health` → 200；`/api/image?token=bad`、`/api/job/x/image?token=bad` → 401（到源站，没被误杀）。`OPTIONS` 放行。

### 2.4 Cache Rules
- `wb status 微缓存`：匹配 `(http.request.uri.path eq "/status.json" or http.request.uri.path eq "/status")`；缓存资格=符合缓存条件；**边缘 TTL=使用缓存控制标头（如果存在），否则绕过缓存**；**浏览器 TTL=接受源服务器 TTL**。
  - 踩坑：最初只设“符合缓存条件”，CF 对缓存响应套用了 zone 的「浏览器缓存 TTL=4 小时」→ `Cache-Control: public, max-age=14400`、部分节点状态不一致。补显式 TTL 设置 + 全站 purge 后，实测 `Cache-Control` 源站值（2/5）稳定，`cf-cache-status` HIT 且有 `Age: 0/1/2`；`/status.json` 后续仍有间隔 2s 的 EXPIRED/HIT 交替（预期：TTL=2s）。
- `wb api/f 永不缓存`：匹配 `(starts_with(http.request.uri.path, "/api/") or starts_with(http.request.uri.path, "/f/"))`；缓存资格=绕过缓存。
- 备注：控制台「缓存级别」页面显示 `标准`（此前 API 读到 `aggressive`），以页面为准未改动；因有显式 bypass + eligible + TTL 规则，动态/可撤销内容不依赖全局 cache level。
- 缓存边界：`/f/*` 保持 no-store、不可缓存（下载次数/吊销/到期）；需要大文件 CDN 时应改用显式不可撤销 `cacheable` 模式或 R2 签名 URL，而非改 `/f` 默认行为。

## 3. 后端头（edge-headers，task-2）
- `wb_status_page.py`：`/status`、`/status.json` 加 `Access-Control-Expose-Headers: Server-Timing, CF-Cache-Status, cf-ray, X-WB-Resp-Ms`、`X-WB-Resp-Ms`（perf_counter，ms 1 位，异常 0.0）、`Server-Timing: app;dur=<同值>`；`/status.json` `Cache-Control: public, max-age=2`，`/status` `public, max-age=5`。
- `wb_share.py`：仅在注释固定「/f 永不 no-store→public」的语义；行为未变。
- 实测公网：expose 单值 4 名字；`x-wb-resp-ms: 177.9`、CF 会按路径给出 `server-timing: cfEdge;dur=50,cfOrigin;dur=786` 或 `app;dur=...`；CF 缓存 HIT/EXPIRED 时头仍带 expose。
- wb_api 重启：edge-headers 改后 PID **21668**（23:01:33 起，唯一；23:20 仍然在）；wb_api.py 未改。
- 专项 `scripts/test_site_features_20261228.py`：**125 PASS / 0 FAIL**；四端脚本 B8 断言更新为「401 或 403（边缘 WAF 前置）」，**30/30**。

## 4. 手机 vc90 / 0.0.9（phone-vc90，task-1）
- 原生 `PcChat.smali`：默认 base → `https://example.com`；删 `DISCOVER_URL`/`fetchCandidates()` 网络 I/O（固定 `[https://example.com, https://backup.example.com]`，零网络）；`chooseBase` 去掉 plain-ip/tailscale/旧 lastBase 插队；保留 180s/15s 缓存与 probeHealth。dex 扫描 4 个 dex：`api.github.com`=0、`endpoint.json`=0、`wb-bridge/contents`=0、`plain-ip`=0；`https://example.com`=1、`https://backup.example.com`=1。
- `pc-monitor.js`：每次 fetch 测总往返 ms（performance.now），读 `x-wb-resp-ms`（优先）→ `server-timing`（cfRequestDuration/app/cfOrigin）→ `cf-cache-status`；顶部 `#monNet` 显示「链路：往返 Xms · 源站 Yms · CF 缓存 STATE」；新增「链路往返趋势」卡（复用 60 点采样环与同一 sparkline，自动纵轴）；新增 +6064B；原有 5s 轮询/退避/黄红条/缓存不动。
- 测试：`node scripts/test_pc_monitor_20261228.mjs --live` → **278 PASS / 0 FAIL / 0 SKIP，exit 0**（上轮 204）；`node --check` 全 0。
- APK：`_phone_pull/wb_vc90_signed.apk`，122,789,393 B，sha256 `50809a61e1ac4cff6c0ec64c3976bf619738d2826dedf85a328e528a622986bf`；证书 SHA-256 `0ff975c7…ec6f4`（同前）；aapt2 versionCode=90 / 0.0.9；`adb -r` 安装成功，dumpsys versionCode=90；真机截图 `_phone_pull/wb_vc90_sheet_verify.png`（链路 884ms/源站 183.6ms/EXPIRED + 趋势）。
- 未验证/注意：未强制断主域验证 chooseBase 自动切 backup（静态/候选循环断言）；`cfRequestDuration` 与 HIT 头线上未遇到（CF 给 cfOrigin/cfEdge 或 app）；未从手机发完整 `/api/pc/chat`；旧 `.pc-bridge.md` base 被忽略（固定主 base 的预期）。回滚：`adb install -r -d _phone_pull/wb_vc89_signed.apk`。
- 合规备注：phone-vc90 过程中一次 adb grep 意外把设备 pc-bridge.md 的 token 行打进它的工具日志（未落盘/未写文档）；本轮最终文档无 token。

## 5. 验收汇总（2026-12-28 23:20）
- `scripts/verify_domain_edge_20261228.py`：**21/21 PASS，exit 0**（A 入口 6、B WAF 6、C/C4 头+缓存 4、D 不缓存 4、E 手机 1）
- `scripts/verify_four_tier.py`：**30/30 PASS，exit 0**
- `scripts/test_site_features_20261228.py`：**125 PASS / 0 FAIL，exit 0**
- `scripts/test_pc_monitor_20261228.mjs --live`：**278 PASS / 0 FAIL，exit 0**
- `tests/reliability/test_pi_opt_20261228.py`：**61 checks / 0 failed**
- `scripts/verify_comfy_20261228.py`：**8 项 PASS，exit 0**
- `_regress_all.py --offline`：**54 套件 = 34 正常 / 0 失败 / 15 活体 / 5 离线省略，exit 0**（`state/manifest/REGRESSION-20261228-232138.json`）
- `hermes lint`：4/4 通过，exit 0；py_compile 新改文件 exit 0。

## 6. 回退
- WAF：控制台 安全规则 → `wb api 未授权边缘拦截` 改禁用/删除。
- Cache Rules：`wb status 微缓存`、`wb api/f 永不缓存` 禁用/删除，然后「清除所有内容」一次（防止旧缓存对象残留）。
- 域名：控制台 DNS 删 `backup`、`snap` CNAME；`cloudflared tunnel delete wb-vps`（本机）；VPS `systemctl disable --now wb-vps-tunnel`、删 unit/credentials/config；Caddyfile 从 `/etc/caddy/Caddyfile.bak.*` 恢复 `systemctl restart caddy`。
- 手机：`adb -s 7b557194 install -r -d _phone_pull\wb_vc89_signed.apk`（vc89 仍在）。
- 后端头：`wb_status_page.py`/`wb_share.py` 备份恢复 + 重启 wb_api。本轮未改 wb_api.py。

## 7. 未做/按设计稿“不做”（详见 DOMAIN-NEXT-20261228.md）
- **全量 SSE 合并**：不做（UI 无 EventSource、浏览器不能带 X-WB-Token、原生需改 classes4 dex、Doze 下不可靠）；建议仅 UI 侧轮询收敛（未做）。
- **PWA/Web Push**：不做（WebView 无 Push 通道，依赖 FCM/Google，需把静态 token 放 localStorage 不安全）；关键事件仍走微信/邮件。
- **UI OTA**：设计稿已给（APK 内公钥验签 manifest + 原子替换 + 回退），未实施（需安全评审，3–6d）。
- **CF Access 浏览器管理页、Worker+KV/Cron 独立边缘状态页、第二条外部探针**：设计稿/规划；需要 Workers/Access 权限与独立 token（当前 CF token 只 Zone 读；Worker 部署未做）。
- 续费提醒、子域 `docs.`/`files.`（files 目前路径 `/f`）、`/api/health` 从限流表达式排除（未改，VPS 2 req/min 影响可忽略）仍为后续。

## 8. 2026-12-29 追加：关闭对外直连 8443（plain-ip / example.com:8443）
> 背景：E2E 闸门（sub.example.com）+ 公网未签名写入白名单收口后，只剩 CF 一条入口；旧直连是绕过 CF 的口子，用户决定关。

| 改动点 | 动作 | 实测 |
|---|---|---|
| VPS `/etc/caddy/Caddyfile` | 删两个 8443 站点块（`203.0.113.10.example.com:8443`、`example.com:8443`），保留 `http://:8088`（bind 127.0.0.1，snap 静态）；备份 `Caddyfile.bak-20261229-close8443`；`caddy validate` OK → `systemctl restart caddy`（reload 因 admin off 失败，改 restart） | `ss -tlnp` 无 `*:8443` 与 `*:80`；本机 `curl -k https://203.0.113.10.example.com:8443/api/health` → exit 000；`--resolve example.com:8443:203.0.113.10` 同样 000 |
| 保留不动 | `sshd` 的 `127.0.0.1:28917`（ssh -R → PC 8219）**必须留**：CF `wb-vps` 隧道的 backup/gate 都打它；`http://:8088` snap | `gate/e2e/pub`=200、`backup/api/health`=200、`snap/38926ea…/` + `status.json`=200、main `/api/health`=200 |
| VPS 探针 `/root/wb-monitor/monitor.py` | backup 目标 `https://203.0.113.10.example.com:8443/api/health?lite=1` → `https://backup.example.com/api/health?lite=1`；备份 `monitor.py.bak-20261229-close8443` | `--once` 后 monitor.log `main=ok backup=ok`（640ms）；切换瞬间日志里有一次 backup down→recovery 告警（已由微信发出 2 条，属切换噪音，非故障） |
| PC `start_tunnel.py` | `PUBLIC_PROBE` 改 `https://backup.example.com/api/health?lite=1`（否则 `wb_tunnel` 任务每 5 分钟探 8443 失败会反复重启 ssh -R，gate/backup 跟着断）；备份 `state/backup/start_tunnel.py.bak-20261229-close8443` | `python start_tunnel.py --status` → `alive=True remote_bound=True public=True` |
| 未动 | `wb_api.py` 公网白名单（本次之前已收口）/ tailscale / sing-box 443 / derper / CF WAF / DNS | — |

**回退**：VPS `cp /etc/caddy/Caddyfile.bak-20261229-close8443 /etc/caddy/Caddyfile && systemctl restart caddy`；`monitor.py`、`start_tunnel.py` 同理从各自 `.bak-20261229-close8443` 还原。注意回退后 plain-ip 8443 会重新对外（证书仍在有效期）。

## 9. 2026-12-29 追加：关掉 derper（8843 / 41507）
> 背景：tailscale 已不用，VPS 上 `derper` 仍在给全网开两个 DERP 中继端口；用户决定关。

| 改动点 | 动作 | 实测 |
|---|---|---|
| VPS `derper.service` | `systemctl disable --now derper` | `is-active`=inactive、`is-enabled`=disabled；`ss -lntp` 无 8843/41507 |
| VPS `derper-certrefresh.timer/.service` | `systemctl disable --now` 两个单元（否则每日 04:30 计时器仍触发） | `systemctl list-timers --all \| grep -ci derper` = 0 |
| 外部复测（本机） | `/dev/tcp/203.0.113.10/8843`、`/41507` | 两个均 `Connection refused` |
| 未受影响 | main `/api/health`=200、gate `/e2e/pub`=200、backup `/api/health`=200 | — |

**VPS 现在对外只剩**：`0.0.0.0:22`（sshd，实测 `passwordauthentication no`、`permitrootlogin without-password`，fail2ban active）、`*:443`（sing-box VLESS+Reality，需 UUID）。其余（20241/20242 cloudflared、8088 caddy snap、28917 ssh -R、8888 gunicorn、8787 探针）全部绑 127.0.0.1。

**回退**：`systemctl enable --now derper derper-certrefresh.timer`。
**观察**：ssh 日均 1.2k 次失败尝试 / 162 个来源 IP，全部字典用户名；`Accepted` 里只有用户家庭 IP 与 VPS 自身。
