# -*- coding: utf-8 -*-
"""0.0.1 壳设置面板：加「文本模型（电脑端）」+「会话（电脑端）」两节。"""
import io

p = r"<WB_ROOT>\_phone_pull\ui_new_ui\pc-chat.js"
s = io.open(p, encoding="utf-8").read()

old = """        '<section class="sect" aria-labelledby="sectAbout">' +"""
new = """        '<section class="sect" aria-labelledby="sectModel">' +
          '<h3 class="sect__title" id="sectModel">文本模型（电脑端）</h3>' +
          '<p class="sect__note">切换会重启电脑上的文本引擎（约 20–60 秒）；有任务在跑时不允许切换。</p>' +
          '<div id="pcModels"><div class="kv__v">读取中…</div></div>' +
          '<button class="btn btn--ghost btn--block" id="pcModelsReload" type="button">刷新模型列表</button>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectSess">' +
          '<h3 class="sect__title" id="sectSess">会话（电脑端）</h3>' +
          '<p class="sect__note">点「打开」切换查看那条会话；「删除」只删电脑上的记录，两次点按确认。</p>' +
          '<div id="pcSessList"><div class="kv__v">读取中…</div></div>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectAbout">' +"""
assert s.count(old) == 1, "sectAbout anchor"
s = s.replace(old, new)

old2 = """    if (document.body) document.body.classList.add('sheet-open');
    loadConfig(true);"""
new2 = """    if (document.body) document.body.classList.add('sheet-open');
    loadConfig(true);
    loadPcModels();
    loadPcSessions();
    var mr = $('pcModelsReload');
    if (mr && mr.getAttribute('data-bound') !== '1') {
      mr.setAttribute('data-bound', '1');
      mr.addEventListener('click', function () { loadPcModels(); });
    }
"""
assert s.count(old2) == 1, "openSheet anchor"
s = s.replace(old2, new2)

old3 = """  function restoreLast() {"""
new3 = open(r"<WB_ROOT>\_phone_pull\ui_new_ui\_patch_block.js",
              encoding="utf-8").read() + """
  function restoreLast() {"""
assert s.count(old3) == 1, "restoreLast anchor"
s = s.replace(old3, new3)

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("js patched", len(s))
