# -*- coding: utf-8 -*-
"""把「量化流水」卡装进 FinHub PWA（app/index.html），并让 sw.js 对 quant.json 走网络优先。

## 为什么不再注入 index.js
2026-12-04 UI 重做后，插件 index.js 只剩一层壳（状态条 + 同源 iframe），
里面既没有 `htmlBody` 也没有 `/* QUANT:BEGIN */` 锚点。
真正渲染的是 app/index.html，数据是 app/data/*.json。
所以量化流水改为：PC 侧写 app/data/quant.json → PWA 自己 fetch 渲染。

## 三条纪律
1. **幂等**：已有 `<!-- QUANT-FLOW:v1 -->` 标记就一个字节都不改。
2. **可重入**：index.html 将来被重做/覆盖，重跑本脚本即可补回。
3. **不动别人的东西**：只插一个自包含块（自带 <style> + <script>），
   不依赖页面里的 esc/render/money 等任何函数，不修改 render()。

用法：
    python install_quant_ui.py            # 安装（留备份）
    python install_quant_ui.py --dry-run  # 只看会不会改
"""
import argparse
import os
import shutil
import sys
import time
from pathlib import Path

APP = Path(r"<PLUGINS>/finhub-v3\app")
INDEX = APP / "index.html"
SW = APP / "sw.js"

MARK = "<!-- QUANT-FLOW:v1 -->"


def _atomic_write(path, text, enc="utf-8"):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding=enc, newline="") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _backup(path, keep=5):
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bak = path.with_name("%s.bak_%s" % (path.name, stamp))
    shutil.copy2(path, bak)
    olds = sorted(path.parent.glob(path.name + ".bak_*"))
    for old in olds[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    return bak


BLOCK = r'''<!-- QUANT-FLOW:v1 -->
<style>
#quantflow{margin-top:10px}
#quantflow .qf-card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
#quantflow .qf-sum{list-style:none;cursor:pointer;padding:12px 14px;font-size:13px;color:var(--dim);
  font-weight:600;display:flex;justify-content:space-between;align-items:center;gap:8px}
#quantflow .qf-sum::-webkit-details-marker{display:none}
#quantflow .qf-sum b{color:var(--txt);font-size:13px}
#quantflow .qf-sum:after{content:"▾";color:var(--dim);font-size:11px}
#quantflow details[open] .qf-sum:after{content:"▴"}
#quantflow .qf-meta{font-size:11px;color:var(--dim);font-weight:400;margin-left:auto}
#quantflow .qf-item{padding:10px 14px;border-top:1px solid var(--line)}
#quantflow .qf-h{display:flex;justify-content:space-between;gap:8px;font-size:12.5px;color:var(--txt)}
#quantflow .qf-d{font-size:11px;color:var(--dim);white-space:nowrap}
#quantflow .qf-t{font-size:12px;color:#a9b8cd;margin-top:4px;line-height:1.5;white-space:pre-wrap}
#quantflow .qf-s{font-size:10.5px;color:var(--dim);margin-top:3px}
</style>
<script>
/* 量化流水卡：自包含，不依赖页面任何全局函数。
   数据 = 同目录 data/quant.json（PC 侧 build_quant_snapshot.py 产出）。
   空/取不到 → 整卡不出现，不占位、不报错。 */
(function () {
  var ESC = function (x) {
    return String(x == null ? '' : x).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  function host() {
    var el = document.getElementById('quantflow');
    if (el) return el;
    var app = document.getElementById('app');
    if (!app || !app.parentNode) return null;
    el = document.createElement('div');
    el.id = 'quantflow';
    el.hidden = true;
    app.parentNode.insertBefore(el, app.nextSibling);
    return el;
  }
  function render(q) {
    var el = host();
    if (!el) return;
    if (!q || !q.items || !q.items.length) { el.hidden = true; el.innerHTML = ''; return; }
    var rows = q.items.map(function (it) {
      return '<div class="qf-item">' +
        '<div class="qf-h"><b>' + ESC(it.title || '') + '</b>' +
        '<span class="qf-d">' + ESC(it.date || '') + '</span></div>' +
        (it.text ? '<div class="qf-t">' + ESC(it.text) + '</div>' : '') +
        (it.source ? '<div class="qf-s">' + ESC(it.source) + '</div>' : '') +
        '</div>';
    }).join('');
    el.innerHTML = '<details class="qf-card"><summary class="qf-sum">' +
      '<b>量化流水</b><span class="qf-meta">' + q.items.length + ' 条 · ' +
      ESC(String(q.generatedAt || '').slice(0, 16)) + '</span></summary>' + rows + '</details>';
    el.hidden = false;
  }
  function load() {
    if (!window.fetch) return;
    fetch('data/quant.json?_=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(render)
      .catch(function () { /* 取不到就当没有，静默 */ });
  }
  function boot() {
    if (document.getElementById('app')) { load(); return; }
    var n = 0;
    var t = setInterval(function () {
      if (document.getElementById('app') || ++n > 50) { clearInterval(t); if (n <= 50) load(); }
    }, 200);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
  window.__quantflowLoad = load;
})();
</script>
<!-- /QUANT-FLOW:v1 -->
'''


def patch_index(dry_run=False):
    src = INDEX.read_text(encoding="utf-8")
    if MARK in src:
        return "already", len(src), len(src)
    if "</body>" not in src:
        raise SystemExit("index.html 里找不到 </body>，不敢瞎插")
    idx = src.rfind("</body>")
    out = src[:idx] + BLOCK + "\n" + src[idx:]
    if not dry_run:
        _backup(INDEX)
        _atomic_write(INDEX, out)
    return "installed", len(src), len(out)


def patch_sw(dry_run=False):
    src = SW.read_text(encoding="utf-8")
    # 注意：替换进去的是正则转义形态 `quant\.json`，所以两种写法都要认
    if "quant.json" in src or r"quant\.json" in src:
        return "already", len(src), len(src)
    old = r"board\.json|state\.json|personal\.json|audit\.jsonl"
    if old not in src:
        return "anchor-missing", len(src), len(src)
    out = src.replace(old, r"board\.json|state\.json|personal\.json|quant\.json|audit\.jsonl", 1)
    if not dry_run:
        _backup(SW)
        _atomic_write(SW, out)
    return "installed", len(src), len(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    ok = True
    for name, fn in (("index.html", patch_index), ("sw.js", patch_sw)):
        st, before, after = fn(a.dry_run)
        flag = "DRY" if a.dry_run else "OK "
        print("[%s] %-11s %-14s %d -> %d 字节" % (flag, name, st, before, after))
        if st == "anchor-missing":
            ok = False
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
