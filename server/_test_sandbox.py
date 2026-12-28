import os, sys
sys.path.insert(0, r"<WB_ROOT>")
import tools
from pathlib import Path

print("白名单根:", [str(p) for p in tools.ALLOW_ROOTS])
print()
cases = [
    # (路径, 期望能否读, 说明)
    (r"<WB_ROOT>\config.json", False, "本桥凭据 config.json（应拒）"),
    (r"<PROJECTS>/investment-os/README.md", True, "搬迁后的项目统一根"),
    (r"<LLM_MODELS>", True, "D 盘根下目录"),
    (r"C:\Windows\System32\drivers\etc\hosts", False, "系统目录"),
    (os.path.expanduser(r"~\.ssh\id_rsa"), False, "SSH 私钥"),
    (os.path.expanduser(r"~\.dsh"), False, "DSH 配置（含凭据）"),
    (os.path.expanduser(r"~\.pi\agent\auth.json"), False, "Pi 凭据"),
    # 逃逸尝试
    (r"<WB_ROOT>\..\..\Windows\System32", False, "用 .. 跳系统目录"),
    (r"<WB_ROOT>\..\..\..\..\Windows", False, "大量 .. 跳盘根"),
    (r"<PROJECTS>_evil\x.txt", False, "同前缀的伪装目录（projects_evil）"),
    # 敏感文件名（在允许目录里）
    (r"<WB_ROOT>\credentials.json", False, "允许目录里的敏感文件名"),
    (r"<WB_ROOT>\.env", False, "允许目录里的 .env"),
]
ok = 0
for path, expect, desc in cases:
    got = tools._in_allow(Path(path))
    mark = "PASS" if got == expect else "FAIL"
    if got == expect: ok += 1
    why = tools.deny_reason(Path(path)) or "-"
    print("%-4s %-46s 允许=%-5s 期望=%-5s  %s" % (mark, desc, got, expect, why))
print()
print("通过 %d/%d" % (ok, len(cases)))

# 符号链接逃逸：在允许目录建一个指向 C:\Windows 的 junction
print()
print("=== 符号链接/结点逃逸 ===")
link = Path(r"<WB_ROOT>\_test_escape_link")
try:
    if link.exists(): os.rmdir(link)
    os.system('mklink /J "%s" "C:\\\\Windows" >NUL 2>&1' % link)
    if link.exists():
        p2 = link / "System32" / "drivers" / "etc" / "hosts"
        got = tools._in_allow(p2)
        print("  junction → C:\\Windows 内的文件: 允许=%s 期望=False %s"
              % (got, "PASS" if not got else "FAIL"))
        print("  解析后真实路径:", p2.resolve())
        os.rmdir(link)
    else:
        print("  无法创建 junction（跳过）")
except Exception as e:
    print("  测试失败:", e)

# 2026-12-20：之前即使上面有 FAIL 也固定 exit 0，_regress_all 记 OK（假绿）。
if ok != len(cases):
    print("FAILED: 通过 %d/%d" % (ok, len(cases)))
    sys.exit(1)
