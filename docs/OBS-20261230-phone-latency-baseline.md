# 手机端"慢"基线采集（2026-12-30）

> 目的：把「体感慢」变成可量化的基准数字。本次**只加日志**，不改任何行为。
> 数据源：`logs/wb_api.log`（人读）+ `logs/perf-YYYYMMDD.jsonl`（2026-12-30 新增，机读）。

## 一、2026-12-30 的现状数字（改造前，来自 wb_api.log 统计）

| 指标 | 数值 | 出处 |
|---|---|---|
| 模式切换次数（全天） | **44 次**，累计 **2771 s**，平均 **63 s/次** | `ARBITER switch->` |
| ├ 切 image（qwen21/h3） | 52–127 s（多数 52–56 s，冷启 127 s） | 同上 |
| └ 切 text（Strata） | 126–133 s | 同上 |
| 空闲自动切回文本 | **13 次**（阈值 180 s） | `出图模式已空闲 … 自动切回` |
| 切到 image 后没出图 | 15:47、16:05 两次（无 job 提交）→ 空转 190 s 再切回 | `job … 已提交` 缺失 |
| 对话流（chat/stream→agent） | 4 条：52.3 / 59.9 / 62.4 / 62.6 s，**3 条 0 字正文** | `chat/stream→agent … ~out=0字` |
| 客户端断开 | 4 次（都在 ~60 s） | `客户端断开 → 后台任务继续跑` |
| agent 后台任务补完 | 101–103 s（用户早已断线，挂未读重连补发） | `agent 任务结束 … 用时=` |
| `/slots` 探活超时 | **739 行/天**（切模式期间文本引擎离线，每次 1.5 s 超时） | `caps: /slots 取上下文失败` |
| 返回正文时的分片 | 16:19:53 那次 62.4 s、**一次给完 1456 字**（deltas 未见；新日志已开始记） | `~out=1456字` |

典型时间线（15:47–16:20）：
```
15:47:10 切 image 开始 → 15:49:17 就绪(127s) → 期间无 job → 15:52:27 空闲 190s 自动切回 text
15:52:27 切 text  → 15:54:40 就绪(133s)
16:05:11 切 image → 16:05:49 就绪(52s) → 无 job → 16:09:07 空闲 198s 自动切回 text
16:09:22 切 text  → 16:11:14 就绪(127s)
```
⇒ 用户两次"点生图"，客户端在等切换的 ~60 s 里断开，请求丢失；服务端空切一圈再切回来。

## 二、本次加的采集（只写日志，无行为改动）

文件：`logs/perf-YYYYMMDD.jsonl`，每行 `{"ts","ev",...}`（由 `wb_api.perf()` 追加写，失败静默、不 print、不影响主流程）。

| ev | 触发点 | 字段 |
|---|---|---|
| `switch` | `gpu_arbiter.switch()` 结束 | target, engine, **why**（api/queue/h_image/do_switch/…）, prev, ok, gen, **sec**, err, msg |
| `stream_done` | `_chat_stream_via_agent` 正常结束 | sid, sec, in_chars, msgs, out_chars, **deltas**（分片数）, thinks, **ttft**（首个正文分片耗时，没出正文为 null）, plain |
| `stream_abort` | 客户端断开（CancelledError） | sid, sec, in_chars, msgs, out_chars, deltas, ttft |
| `agent_done` | agent 后台任务收尾 | sid, status, chars, **think_chars**, **tools**（工具调用次数）, tool_names, **ctx_tok**, sec, saved |
| `idle_switchback` | 空闲巡看触发回切 | idle, threshold, mode |
| `image_enqueue` | 出图请求入队 | task, jid, engine, kind, w, h, steps, n |
| `image_task_start` | 队列 worker 真正开工 | task, jid, engine, **queue_wait**（入队→开工，含切模式时间） |
| `slots_fail` | `/slots` 探活超时（**60 s 聚合一条**，原来每次一行） | n（60 s 内次数）, mode, err |

同时 `ARBITER switch->…` 那行末尾补了 `why=<触发源>`（前面字段顺序不变）。
`caps: /slots 取上下文失败` 改成 `×N/60s mode=…` 的聚合形式。

### 相关代码位置

- `wb_api.py` `perf()` 定义：日志段（`log()` 之后）
- `wb_api.py` `ctx_usage()`（slots 失败聚合）/ `_SLOTS_FAIL`
- `wb_api.py` `_chat_stream_via_agent()`：`n_deltas / n_thinks / t_first` 计数器 + `stream_done` / `stream_abort`
- `wb_api.py` agent 任务 `finally` 段：`agent_done`
- `wb_api.py` `_idle_watchdog()`：`idle_switchback`
- `wb_api.py` 出图入队 / `_task_exec_image()`：`image_enqueue` / `image_task_start`
- `gpu_arbiter.py` `switch()` 尾部：`why=` + `switch`

### 备份与验证

- 备份：`~\.openclaw\tmp\wb_api.py.bak_20261230_1630`、`gpu_arbiter.py.bak_20261230_1630`
- 语法：`py_compile` 通过；`pytest tests -q` → **127 passed / 188 subtests passed / 1 error**（`tests/reliability/test_pi_opt_20261228.py::test_mcp_call_tool` 缺 `tools` fixture，改前就存在）
- 重启：16:34:55 杀 PID 36984（text 模式就绪后），16:35:25 新 PID **35480** health 200
- 首条 perf 记录（验证管线通）：16:38:16 `stream_done`：sec=62.6, deltas=0, thinks=50, out_chars=0, ttft=null, in_chars=4253, msgs=14

### 怎么看

```bash
cd <WB_ROOT>
# 今天所有事件
cat logs\perf-20261230.jsonl
# 只看切换（谁触发、多慢）
python -c "import json;[print(r['ts'],r['ev'],r.get('why'),r.get('target'),r.get('sec'),r.get('ok')) for r in map(json.loads,open('logs/perf-20261230.jsonl',encoding='utf-8')) if r['ev']=='switch']"
```

## 三、日后优化的候选（本轮不做，等基准够数再定）

1. 出图空闲回切阈值 180 s → 拉长（10–30 分钟），砍掉 13 次/天的空切换
2. 切模式期间给客户端发进度/心跳（SSE），或让 App 的等待超时从 ~60 s 调到 ≥150 s
3. agent 首字：现路径先 think（50 个分片）再出正文 → 正文 TTFT 被思考吃掉；可考虑提前发"正在思考"帧或减少 think 下发
4. `/slots` 探活在 `mode==switching` 时直接跳过（现在只是把日志聚合了）

## 四、链路（公网/隧道/机房）采集（2026-12-30 17:00 追加）

同一个 `logs/perf-YYYYMMDD.jsonl`，两个新事件：

| ev | 触发点 | 字段 |
|---|---|---|
| `link_check` | `_links_refresh()`，**每 60 s** 一行 | public / tailnet / peers / attempts（1=一次过，2=重试过）/ **ms**（公网探测耗时）/ status / **colo**（CF-Ray 尾缀，本机探测落点）/ probe_err / **ha**（隧道 HA 连接数）/ **colos**（隧道注册到的边缘机房）/ req, err, c200, c401, c502（累计）/ **d_req, d_err, d_502**（较上次的增量） |
| `cf_colo` | `guard` 中间件（有 `CF-Ray` 头的公网请求），**只记变化** | colo / path（= 手机请求的落点机房，与 link_check 的本机落点对照） |

配套改动：`_probe_health()` 把单次探测的耗时/状态/CF-Ray 机房写进 `_PROBE_META`（返回值仍是 bool）；
`_probe_public_link()` 记尝试次数；`_tunnel_metrics()` 读 `127.0.0.1:20242/metrics` 压成一行；
`guard` 只读 `cf-ray` 请求头，鉴权/限流/响应行为不变。

### 2026-12-30 17:01 首条基准（`link_check`）
```json
{"ev":"link_check","ha":4,"colos":"lax01,sjc01,sjc07","req":15150,"err":109,
 "c200":11831,"c401":2975,"c502":103,"public":true,"tailnet":true,"peers":0,
 "attempts":1,"ms":1265,"status":200,"colo":"AMS"}
{"ev":"cf_colo","colo":"AMS","path":"/api/health"}
```
⇒ 本机探测 1265 ms / 落到 **AMS**；隧道 4 条连接全在美西（lax01/sjc01/sjc07）；公网请求（含手机）也从 AMS 进。
（与「实测 2026-12-30 16:00 前后」的结论一致：慢在入口落 AMS，而不是隧道或本机。）

参考量级（当日抓样，非代码采集）：公网首字节 0.94–2.15 s；走公网下载 1.34MB 约 109 KB/s；
直连 CF 另一 anycast IP（LAX）同文件 310–900 KB/s。已排错的方向：http2 与 quic 无显著差别；日本线路吞吐与 LAX 相当（~330KB/s）。

### 重启记录
- 17:01:1x 杀 PID 35480（queue waiting=0/running=0，GPU 0%），17:01:17 新进程起、17:01:26 health 200（新 PID **18836**）
- 首条 perf 验证：17:01:27 `cf_colo` AMS + `link_check` ms=1265 colo=AMS ha=4
- `pytest tests -q`：127 passed / 188 subtests / 1 旧 error（同前）

## 六、2026-12-30 17:44–17:56「链路错位」排查 —— 落点日志归因错位已证伪/证实

用户报「不跟手，看看链接日志是不是错位」。17:52:43 重启（PID 18836 → 4972）加了两个纯日志探针后归因：

### 新增采集（只写 perf，不改行为）
| 事件 | 落点 | 字段 |
|---|---|---|
| `pub_req` | `pub_trace` 中间件（`middlewares=[cors, pub_trace, guard]`），**每个带 `CF-Ray` 的请求**一行 | path / q（query）/ m / **colo** / **ip**（CF-Connecting-IP，IPv4 末段打码、IPv6 只留前 16 字符）/ **ua**(48) / self(=1 本机自检) / org(X-WB-Origin) / **st** / **ms**（服务端处理耗时） |
| `E2E 拒绝 …` | `wb_e2e.handle_e2e` 的 `except E2EError`（原来**一条都不记**） | code / message / method / ip / dev |

### 归因结果：同一分钟里其实是 **三个不同来源**，`cf_colo` 把它们混成了一个「落点在变」
17:52:44–17:56，122 条 `pub_req`：

| 来源 | 身份 | 落点 | 频率 | 说明 |
|---|---|---|---|---|
| 手机 App | `<PHONE_IPV6>…`（电信 IPv6）+ UA `workbench-e2e/1` | **AMS**（98/98，零例外） | ~28 次/分 | 全部 `POST /e2e`（业务全走 E2E 信封） |
| VPS 监视器 | `203.0.113.10` + UA `wb-vps-probe/1.0`（`/root/wb-monitor/monitor.py`，60 s 一次，打 `example.com` 与 `backup.example.com` 两条） | **LAX** | 2 次/分 | **之前误认为「手机的心跳」的就是它** |
| 本机自检 | `198.51.100.7` + `wb-api-selfcheck/1.1`（`_links_refresh`，绕代理） | **AMS** | 1 次/分 | `link_check` 那一行 ms/colo 就是它 |

⇒ 所以 17:01 起 `公网落点变化：LAX ↔ AMS` 每秒来回闪，**不是手机换机房**，
是三个来源（AMS 手机 / LAX VPS 监视器 / AMS 本机自检）被 `_CF_COLO` 这个**全局单值**去重后混成一条流水。
`cf_colo` 只记「变化」且没有客户端标识，天生无法归因 —— 这就是「日志看着错位」的根因（**归因错位**，不是网络错位）。

### 真实链路形状（17:53 实测）
```
手机(IPv6 <PHONE_IPV6>…) ──CF 边缘 AMS──▶ sub.example.com ──tunnel <TUNNEL_ID8>(在 VPS)──▶ VPS 127.0.0.1:28917
      ──ssh -R──▶ PC 127.0.0.1:8219(wb_pubproxy) ──▶ 8210 wb_api
```
- 手机业务流量 **100% 走 gate 这条三跳路**（CF→VPS→ssh），`/e2e` 落点恒为 AMS；
- 主域 `example.com` 的 `/e2e` 被 CF WAF #3 全 403，所以手机**用不到** PC 自己那条 cloudflared 直连隧道（lax01/sjc01/sjc07）；
- 实测 RTT：PC↔CF anycast(AMS) **159 ms**、PC↔VPS **162 ms**、PC↔另一 anycast IP **228 ms**；
- 服务端处理耗时（`pub_req.ms`，不含网络）：`/e2e` n=98，中位 **67 ms**，p90 **2500 ms**，最大 **6720 ms**（长的是 SSE / 长轮询那几条）。

### 遗留
- 17:04–17:25 那 13 条 `LAX /e2e` 仍未归因（那时没有 ip 字段）。怀疑是手机走 **IPv4** 时的落点（CF 对同一 anycast IP 的 v4/v6 落点可不同），
  但当时全为「变化」记录，无 IP。新增 `pub_req` 后若再现，会直接带 IP/UA，可直接判定。
- 17:25:22 之后 `/e2e` 再无 LAX（98/98 全 AMS），与「用户手机网络切换」时间点吻合，但无客户端日志佐证。

## 五、参照图上传 / 回读采集（2026-12-30 18:1x 补上；上一轮只在对话里说过「记好了」，代码里没落地）

| 事件 | 落点 | 字段 |
|---|---|---|
| `image_ref` | `media_gen.decode_refs()` 每张图一条 | idx / n（本次几张）/ **rid**（sha256[:16]）/ **in_bytes**（手机传来的原始字节）/ **w,h**（原图）/ **out_w,out_h**（落盘前是否被缩到 1600 长边）/ **stored_bytes**（存成 PNG 的字节） |
| `image_ref_actual` | `media_gen._upload_one()` 上传进 ComfyUI 之后**回读 `/view`** | rid / **sent_bytes**（本地发出去） / **actual_bytes**（ComfyUI 存下 / 读回的） / **actual_w,actual_h** |
| 日志 warning | `decode_refs()` 结束时 | 总量 >20MB 打一行「参照图总量 x.xMB（>20MB；单张上限 12MB / 总量 24MB）」 |

对照口径：`in_bytes` vs `stored_bytes`（服务端有没有削）、`stored_bytes` vs `actual_bytes`（上传到 ComfyUI 有没有截）、`w,h` vs `out_w,out_h`（有没有被缩边）。

已知相关上限（没改，只是记下来）：单张 12MB / 总量 24MB / 单张 ≤16MP、累计 ≤64MP / 长边 >1600 会缩；`/e2e` 信封 `MAX_ENVELOPE=4MB`。
手机端 `app/ui/pc-image.js` 先缩到长边 ≤1024、JPEG q0.82（data URL >1.2MB 再降到 q0.68）——所以正常不该触发上面任何上限。
