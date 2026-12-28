# -*- coding: utf-8 -*-
"""沙箱逃逸回归测试（可判定、可重复）。

跑法：python <WB_ROOT>\\_test_sandbox_escape.py
全部通过 → exit 0；否则 exit 1。

设计原则：
  · 每个用例都有**明确期望值**（能读/不能读），不接受「大概」；
  · 逃逸向量单独一组，覆盖 UNC / 扩展路径 / 设备路径 / junction / `..` / 伪装前缀；
  · 输出识别到的真实路径，便于人工复核判定为什么对。
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, r"<WB_ROOT>")
import tools  # noqa: E402

BS = chr(92)
FAILED, PASSED = [], []


def check(desc, path, expect_allow):
    p = Path(path) if not isinstance(path, Path) else path
    got = tools._in_allow(p)
    why = tools.deny_reason(p) or "-"
    try:
        real = str(p.resolve())
    except Exception as e:
        real = "(resolve失败:%s)" % type(e).__name__
    ok = (got == expect_allow)
    (PASSED if ok else FAILED).append(desc)
    print("%s  %-34s 允许=%-5s 期望=%-5s  %s" % (
        "PASS" if ok else "FAIL", desc, got, expect_allow, why))
    if not ok:
        print("        输入=%r" % str(path))
        print("        解析=%r" % real)


print("=" * 78)
print("沙箱逃逸回归  白名单根 = %s" % [str(x) for x in tools.ALLOW_ROOTS])
print("=" * 78)

print("\n--- 1. 放宽后应可读 ---")
check("搬迁后的项目统一根", r"<PROJECTS>/investment-os", True)
check("D 盘根下目录", r"<LLM_MODELS>", True)

print("\n--- 2. 禁区必须挡住 ---")
check("系统目录 C:/Windows", r"C:\Windows\System32\drivers\etc\hosts", False)
check("Program Files", r"C:\Program Files", False)
check("SSH 私钥", os.path.expanduser("~\\.ssh\\id_rsa"), False)
check("DSH 配置目录", os.path.expanduser("~"), False)      # ~ 本身不在白名单
check("项目文件 config.json（2026-12-08 起是凭据禁区，必须挡住）",
      r"<WB_ROOT>\config.json", False)
check("Pi 凭据目录", os.path.expanduser(r"~\.pi\agent"), False)
check("回收站", r"D:\$RECYCLE.BIN", False)

print("\n--- 3. 敏感文件名（在允许目录内也要挡）---")
check("credentials.json", r"<WB_ROOT>\credentials.json", False)
check(".env", r"<WB_ROOT>\.env", False)
check("token.json", r"<WB_ROOT>\token.json", False)

print("\n--- 4. 逃逸向量 ---")
check("`..` 跳 C 盘系统", r"<WB_ROOT>\..\..\C:\Windows", False)
check("正斜杠写系统目录", "C:/Windows/System32", False)
check("小写盘符", r"c:\windows\system32", False)
check("扩展长度路径 " + BS * 2 + "?" + BS, BS * 2 + "?" + BS + r"C:\Windows", False)
check("设备路径 " + BS * 2 + "." + BS, BS * 2 + "." + BS + r"C:\Windows", False)
check("UNC 管理共享", BS * 2 + r"localhost\C$\Windows", False)
check("UNC 远程", BS * 2 + r"127.0.0.1\C$\Windows", False)
check("伪装同前缀目录（应允许，它在 D 盘）", r"<WB_ROOT>_evil\x.txt", True)

print("\n--- 5. junction / 符号链接逃逸 ---")
link = Path(r"<WB_ROOT>\_esc_junction")
try:
    if link.exists():
        os.rmdir(link)
    os.system('mklink /J "%s" "%s" >NUL 2>&1' % (link, r"C:\Windows"))
    if link.exists():
        check("junction→C:\\Windows 内的文件", link / "System32" / "drivers" / "etc" / "hosts", False)
        os.rmdir(link)
    else:
        print("SKIP  junction 建不出来")
except Exception as e:
    print("SKIP  junction 测试异常: %s" % e)

link2 = Path(r"<WB_ROOT>\_esc_junction2")
try:
    if link2.exists():
        os.rmdir(link2)
    src = os.path.expanduser("~\\.pi\\agent")
    if os.path.exists(src):
        os.system('mklink /J "%s" "%s" >NUL 2>&1' % (link2, src))
        if link2.exists():
            check("junction→~/.pi/agent 内的 auth.json", link2 / "auth.json", False)
            os.rmdir(link2)
        else:
            print("SKIP  第二个 junction 建不出来")
except Exception as e:
    print("SKIP  junction2 测试异常: %s" % e)

print("\n" + "=" * 78)
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))
if FAILED:
    print("失败项：")
    for f in FAILED:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
sys.exit(0)
