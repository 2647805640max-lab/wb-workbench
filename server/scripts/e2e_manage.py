#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""E2E 网关管理（PC 侧）：

    python scripts/e2e_manage.py status
    python scripts/e2e_manage.py devices [--json]
    python scripts/e2e_manage.py revoke <dev> [--also-device-auth]

只读/改 state/e2e_devices.json 与（可选）state/device_auth.json。
**绝不打印** 私钥、设备 secret、token；devices 只显示公钥短指纹。
服务端每次都从磁盘读注册表 → revoke 立即生效（无需重启 wb_api）。
revoke 默认只删 E2E 注册（保留 device_auth 配对）；--also-device-auth 一并撤销配对密钥。
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb_e2e            # noqa: E402
import device_auth       # noqa: E402


def _fmt_ts(v):
    try:
        v = float(v or 0)
    except Exception:
        v = 0.0
    if v <= 0:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v))


def _da_ids():
    try:
        d = json.loads(Path(device_auth.state_path()).read_text(encoding="utf-8"))
        return set((d.get("devices") or {}).keys())
    except Exception:
        return set()


def cmd_status(args):
    st = wb_e2e.identity_status()
    devs = wb_e2e.list_devices_safe()
    da = _da_ids()
    if args.json:
        print(json.dumps({"identity": st, "devices": devs, "device_auth_count": len(da),
                          "devices_path": str(wb_e2e.devices_path())},
                         ensure_ascii=False, indent=1))
        return 0
    print("== E2E 网关状态 ==")
    print("身份文件 : %s（%s，%d 字节）" % (
        st["path"], "已生成" if st["exists"] else "尚未生成（首次 /e2e/pub 时生成）", st["bytes"]))
    print("PC 指纹  : %s" % (st["fp"] or "-"))
    print("创建时间 : %s" % _fmt_ts(st["created"]))
    print("E2E 注册 : %d 台" % len(devs))
    print("device_auth 已配对 : %d 台（%s）" % (
        len(da), ", ".join(sorted(da)) if da else "无"))
    print("注册表   : %s" % wb_e2e.devices_path())
    return 0


def cmd_devices(args):
    devs = wb_e2e.list_devices_safe()
    da = _da_ids()
    for d in devs:
        d["paired"] = d["device_id"] in da
    if args.json:
        print(json.dumps({"count": len(devs), "devices": devs}, ensure_ascii=False, indent=1))
        return 0
    print("E2E 已注册设备（%d 台）：" % len(devs))
    if not devs:
        print("  （无）")
    for d in devs:
        print("  %s" % d["device_id"])
        print("    name=%s  device_auth=%s" % (d["name"] or "-", "yes" if d["paired"] else "no"))
        print("    created=%s  last_seen=%s" % (_fmt_ts(d["created"]), _fmt_ts(d["last_seen"])))
        print("    ecdh_fp=%s  sign_fp=%s" % (d["ecdh_fp"] or "-", d["sign_fp"] or "-"))
    return 0


def cmd_revoke(args):
    dev = str(args.dev or "").strip()
    if not dev:
        print("用法: e2e_manage.py revoke <dev> [--also-device-auth]", file=sys.stderr)
        return 2
    removed = wb_e2e.remove_device(dev)
    print(("已从 E2E 注册表删除: %s" % dev) if removed
          else ("不在 E2E 注册表（无需删除）: %s" % dev))
    if args.also_device_auth:
        try:
            ok = device_auth.revoke_device(dev)
        except Exception as e:
            print("device_auth 撤销失败：%s" % type(e).__name__, file=sys.stderr)
            return 1
        print(("已同时撤销 device_auth 配对: %s" % dev) if ok
              else ("device_auth 里本来就没有: %s" % dev))
    else:
        print("（device_auth 配对记录保留；加 --also-device-auth 可一并撤销）")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="wb_pcapi E2E 网关管理（不打印任何密钥）")
    sub = ap.add_subparsers(dest="cmd")
    p1 = sub.add_parser("status", help="身份/注册表概览")
    p1.add_argument("--json", action="store_true")
    p2 = sub.add_parser("devices", help="列出已注册设备（仅短指纹）")
    p2.add_argument("--json", action="store_true")
    p3 = sub.add_parser("revoke", help="从 E2E 注册表删除设备")
    p3.add_argument("dev")
    p3.add_argument("--also-device-auth", action="store_true",
                    help="同时撤销 device_auth 里的配对密钥")
    p3.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "devices":
        return cmd_devices(args)
    if args.cmd == "revoke":
        return cmd_revoke(args)
    ap.print_help()
    return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
