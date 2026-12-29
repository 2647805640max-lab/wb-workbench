# -*- coding: utf-8 -*-
"""修正：插在 :cond_4c 锚点前面的块落在标签之外，其它路由跳转直接跳过了它。
把 :cond_4c 移到块开头，块里的失败分支改跳 :cond_ob3（原 sessions 路由的新标签）。"""
import io
P = r"<WB_ROOT>\_phone_pull\wb_dec2\smali\com\local\workbench\LocalServer.smali"
s = io.open(P, encoding="utf-8").read()
if "    :cond_ob3\n    const-string v2, \"/api/pc/sessions\"" in s:
    print("already fixed"); raise SystemExit(0)
a = '    .line 589\n    const-string v2, "/api/pc/outbox"\n'
assert s.count(a) == 1
s = s.replace(a, '    .line 589\n    :cond_4c\n    const-string v2, "/api/pc/outbox"\n')
b = '    :cond_4c\n    const-string v2, "/api/pc/sessions"\n'
assert s.count(b) == 1
s = s.replace(b, '    :cond_ob3\n    const-string v2, "/api/pc/sessions"\n')
# inside outbox block: the two "if-eqz v2, :cond_4c" before the sessions label
i = s.index('const-string v2, "/api/pc/outbox"\n')
j = s.index('    :cond_ob3\n    const-string v2, "/api/pc/sessions"')
blk = s[i:j]
assert blk.count('if-eqz v2, :cond_4c') == 2, blk.count('if-eqz v2, :cond_4c')
blk = blk.replace('if-eqz v2, :cond_4c', 'if-eqz v2, :cond_ob3')
s = s[:i] + blk + s[j:]
io.open(P, "w", encoding="utf-8", newline="\n").write(s)
print("fixed label placement")
