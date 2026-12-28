# -*- coding: utf-8 -*-
"""markdown → 手机可读纯文本（PC 侧降级保险）。

为什么存在：手机端那个界面目前**没有开 markdown 渲染**，`## 标题`、`**粗体**`、
`|---:|` 表格全是原样显示（2026-12-06 截图实证）。真正的解法是手机端接
marked + DOMPurify；在它修好之前，PC 提供 `plain=1` 开关，把 markdown
转成「不靠渲染也能读」的纯文本。

设计原则：
  · **只降不编**：不改字句、不删数字，只去标记、把表格换成行。
  · 手机是比例字体，所以**不做列对齐**（对齐只在等宽字体下成立，比例字体会更乱）。
    两列表格 → `标签：值`；多列 → `标签 ｜ 值 ｜ 值`。
  · 幂等：对已经不含 markdown 的文本调用，输出与输入基本一致。
"""
import re

_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")


def _strip_inline(s):
    """去掉行内标记：**粗** *斜* ~~删~~ `代码` [文字](链接) ![图](url)。"""
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"（图：\1）", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1（\2）", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*\*(.+?)\*\*\*", r"\1", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = s.replace("\\*", "*").replace("\\_", "_").replace("\\|", "|")
    return s


def _is_sep_row(cells):
    return all(re.fullmatch(r":?-{2,}:?", c.strip() or "") for c in cells if c.strip()) \
        and any(c.strip() for c in cells)


def _split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _render_table(block):
    """表格块 → 纯文本行。

    `||累计|` + `|---|----:|` + `|QIS 最好一族|+20% ~ +24%|`
      →  【累计】
         · QIS 最好一族：+20% ~ +24%
    """
    rows = [_split_row(l) for l in block if l.strip()]
    if not rows:
        return []
    head, body = None, rows
    if len(rows) >= 2 and _is_sep_row(rows[1]):
        head, body = rows[0], rows[2:]
    out = []
    if head:
        named = [c for c in head if c]
        if named:
            out.append("【%s】" % " ｜ ".join(_strip_inline(c) for c in named))
    for r in body:
        cells = [_strip_inline(c) for c in r]
        cells = [c for c in cells if c != ""] if len(cells) > 2 else cells
        cells = [c for c in cells if c != ""]
        if not cells:
            continue
        if len(cells) == 1:
            out.append("· " + cells[0])
        elif len(cells) == 2:
            out.append("· %s：%s" % (cells[0], cells[1]))
        else:
            out.append("· " + " ｜ ".join(cells))
    return out


def to_plain(md):
    """把 markdown 转成纯文本。表格、标题、粗体、列表、代码块都会降级。"""
    if not md:
        return ""
    text = str(md).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    out = []
    i = 0
    n = len(lines)
    in_code = False
    while i < n:
        raw = lines[i]
        line = raw.rstrip()
        stripped = line.strip()

        # 代码块：原样保留（缩两格），但不留 ``` 标记
        if stripped.startswith("```"):
            in_code = not in_code
            i += 1
            continue
        if in_code:
            out.append("  " + raw)
            i += 1
            continue

        # 表格：连续以 | 开头的行
        if stripped.startswith("|"):
            block = []
            while i < n and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            out.extend(_render_table(block))
            continue

        # 分隔线
        if re.fullmatch(r"\s*([-*_])\1{2,}\s*", line):
            out.append("──────")
            i += 1
            continue

        # 标题：去掉 # 号，原文保留
        m = re.match(r"^(#{1,6})\s*(.+)$", stripped)
        if m:
            title = _strip_inline(m.group(2)).strip()
            if out and out[-1] != "":
                out.append("")
            out.append(title)
            out.append("")
            i += 1
            continue

        # 引用
        if stripped.startswith("> "):
            out.append("｜ " + _strip_inline(stripped[2:]))
            i += 1
            continue
        if stripped == ">":
            out.append("｜")
            i += 1
            continue

        # 列表：无序换 · ；有序保留编号
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if m:
            indent = "  " if len(m.group(1)) >= 2 else ""
            out.append(indent + "· " + _strip_inline(m.group(2)))
            i += 1
            continue
        m = re.match(r"^(\s*)(\d+[.)])\s+(.*)$", line)
        if m:
            indent = "  " if len(m.group(1)) >= 2 else ""
            out.append(indent + m.group(2) + " " + _strip_inline(m.group(3)))
            i += 1
            continue

        out.append(_strip_inline(line))
        i += 1

    # 收尾：多余空行压成一行，首尾去空
    res = []
    for l in out:
        if l == "" and res and res[-1] == "":
            continue
        res.append(l)
    while res and res[0] == "":
        res.pop(0)
    while res and res[-1] == "":
        res.pop()
    return "\n".join(res)


if __name__ == "__main__":   # 手动跑：python mdplain.py < in.md
    import sys
    sys.stdout.write(to_plain(sys.stdin.read()))
