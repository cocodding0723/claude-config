/* doc-kit 결정 런타임: 결정 블록(data-ask)을 고르기·기타 칸·덧붙일 말로 받고, 답을 마크다운 한 덩어리로 만들어 복사하게 함.
   출처: 지예님 사내 공유본 Basakansoft/basakan-skills configs/jiye/skills/jm-coord-feature/assets/plan-decide.js (d374296). 사내 코드라 외부 라이선스 없음.
   바꾼 점: 저장 키·문구를 계획서 → 문서로. 양식은 doc-kit SKILL.md «결정 문서», 넣기는 scripts/decide_pack.py. */
(function () {
  "use strict";
  var PNG = /(^|[?&])png\b/.test(location.search);
  var KEY = "doc-kit-decide:" + location.pathname;
  var ETC = "__etc";
  var asks = [].slice.call(document.querySelectorAll("[data-ask]"));
  var rec = {};
  var recLabel = {};
  var state = load();

  function load() {
    var s = {};
    try { s = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { s = {}; }
    s.touched = s.touched || {};
    s.values = s.values || {};
    s.comments = s.comments || {};
    s.overall = s.overall || "";
    s.notes = s.notes || [];
    return s;
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* 저장 못 해도 화면은 그대로 동작 */ } }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function labelText(label) {
    var c = label.cloneNode(true);
    [].slice.call(c.querySelectorAll("input, small, .pd-badge")).forEach(function (x) { x.remove(); });
    return c.textContent.replace(/\s+/g, " ").trim();
  }
  function radios(id) { return [].slice.call(document.querySelectorAll('input[type=radio][name="' + id + '"]')); }
  function picked(id) {
    var r = radios(id).filter(function (x) { return x.checked; })[0];
    return r ? r.value : "";
  }
  function qText(box) {
    var c = box.querySelector(".q").cloneNode(true);
    [].slice.call(c.querySelectorAll(".pd-badge")).forEach(function (x) { x.remove(); });
    return c.textContent.replace(/\s+/g, " ").trim();
  }
  function quote(text, pad) {
    return text.split("\n").map(function (l) { return pad + "> " + l; }).join("\n");
  }

  var css = el("style", null,
    "[data-ask]{border:2px solid #f79009;border-radius:10px;padding:12px 16px;margin:12px 0;background:#fffcf5}" +
    "[data-ask].pd-done{border-color:#98a2b3;background:#fff}" +
    "[data-ask] .pd-head{font-size:13px;color:#667085;margin-bottom:4px}" +
    "[data-ask] .q{font-weight:700;margin:4px 0 8px}" +
    "[data-ask] label{display:block;margin:4px 0;cursor:pointer}" +
    "[data-ask] small{color:#667085;margin-left:6px}" +
    ".pd-badge{display:inline-block;font-size:12px;padding:0 6px;margin-left:6px;border-radius:8px;background:#d1fadf;color:#05603a}" +
    ".pd-badge.none{background:#f2f4f7;color:#475467}" +
    ".pd-etc{margin-left:6px;width:50%}" +
    ".pd-note{display:block;width:100%;min-height:36px;margin-top:6px;font:inherit}" +
    ".pd-keep{margin-top:6px}" +
    ".pd-cbtn{font-size:12px;margin-left:8px;border:1px solid #d0d5dd;border-radius:6px;background:#fff;cursor:pointer}" +
    ".pd-cbtn.has{background:#fef0c7;border-color:#f79009}" +
    ".pd-bar{position:fixed;right:16px;bottom:16px;display:flex;gap:8px;z-index:9;background:#fff;padding:8px;border:1px solid #d0d5dd;border-radius:10px;box-shadow:0 4px 12px rgba(0,0,0,.12)}" +
    ".pd-bar button,.pd-dlg button{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid #d0d5dd;background:#fff;cursor:pointer}" +
    ".pd-bar .pri,.pd-dlg .pri{background:#155eef;color:#fff;border-color:#155eef}" +
    ".pd-dlg{width:720px;max-width:92vw;border:1px solid #d0d5dd;border-radius:12px}" +
    ".pd-dlg textarea{width:100%;font:13px/1.5 ui-monospace,monospace}" +
    ".pd-overall textarea{width:100%;min-height:90px;font:inherit}" +
    "[data-ask-index] li.pd-open{font-weight:700}" +
    ".pd-pick{position:absolute;z-index:10;font-size:12px;padding:4px 10px;border-radius:8px;border:1px solid #155eef;background:#155eef;color:#fff;cursor:pointer}" +
    ".pd-mark{background:#fef0c7;border-bottom:2px solid #f79009;cursor:pointer}");
  document.head.appendChild(css);

  asks.forEach(function (box, i) {
    var id = box.getAttribute("data-ask");
    if (!box.id) box.id = "ask-" + id;
    var head = el("div", "pd-head", "결정 " + (i + 1) + " / " + asks.length + " · " + (box.getAttribute("data-where") || ""));
    box.insertBefore(head, box.firstChild);
    var noRec = box.hasAttribute("data-no-rec");
    radios(id).forEach(function (r) {
      if (r.defaultChecked && !noRec) {
        rec[id] = r.value;
        recLabel[id] = labelText(r.closest("label"));
        r.closest("label").appendChild(el("span", "pd-badge", "추천"));
      }
    });
    if (noRec) box.querySelector(".q").appendChild(el("span", "pd-badge none", "추천 없음 · " + (box.getAttribute("data-no-rec") || "사용자 결정")));
    if (PNG) return;

    var etc = el("label");
    var etcRadio = el("input");
    etcRadio.type = "radio"; etcRadio.name = id; etcRadio.value = ETC;
    var etcText = el("input", "pd-etc");
    etcText.type = "text"; etcText.name = id + ETC; etcText.placeholder = "직접 적기";
    etc.appendChild(etcRadio); etc.appendChild(document.createTextNode(" 기타")); etc.appendChild(etcText);
    var last = radios(id).filter(function (r) { return r !== etcRadio; }).pop();
    last.closest("label").after(etc);
    etcText.addEventListener("focus", function () { etcRadio.checked = true; });

    var note = el("textarea", "pd-note");
    note.name = id + "__note"; note.placeholder = "이 결정에 덧붙일 말 (선택)";
    box.appendChild(note);
    if (rec[id] != null) {
      var keep = el("button", "pd-keep", "추천대로 둠");
      keep.type = "button";
      keep.addEventListener("click", function () {
        radios(id).forEach(function (r) { r.checked = r.value === rec[id]; });
        touch(id);
      });
      box.appendChild(keep);
    }

    radios(id).forEach(function (r) { if (state.values[id] != null) r.checked = r.value === state.values[id]; });
    if (state.values[id + ETC]) etcText.value = state.values[id + ETC];
    if (state.values[id + "__note"]) note.value = state.values[id + "__note"];
    box.addEventListener("input", function () { touch(id); });
    box.addEventListener("change", function () { touch(id); });
  });

  function touch(id) {
    state.touched[id] = true;
    state.values[id] = picked(id);
    var box = document.querySelector('[data-ask="' + id + '"]');
    [].slice.call(box.querySelectorAll("input[type=text], textarea")).forEach(function (t) { state.values[t.name] = t.value; });
    save();
    refresh();
  }

  function valueOf(name) {
    var r = radios(name);
    if (r.length) return picked(name);
    var t = document.querySelector('[name="' + name + '"]');
    return t ? t.value : "";
  }
  function holds(cond) {
    return cond.split("&&").every(function (part) {
      var m = part.trim().match(/^([\w-]+)\s*(!=|=|~)\s*(.*)$/);
      if (!m) return true;
      var v = valueOf(m[1]);
      if (m[2] === "=") return v === m[3];
      if (m[2] === "!=") return v !== m[3];
      return v.indexOf(m[3]) >= 0;
    });
  }

  var open = function () { return asks.filter(function (b) { return !state.touched[b.getAttribute("data-ask")]; }); };
  var bar, left;

  function refresh() {
    [].slice.call(document.querySelectorAll("[data-if]")).forEach(function (n) {
      n.style.display = holds(n.getAttribute("data-if")) ? "" : "none";
    });
    asks.forEach(function (b) { b.classList.toggle("pd-done", !!state.touched[b.getAttribute("data-ask")]); });
    [].slice.call(document.querySelectorAll("[data-ask-index]")).forEach(function (ix) {
      ix.textContent = "";
      var ol = el("ol");
      asks.forEach(function (b) {
        var id = b.getAttribute("data-ask");
        var li = el("li", state.touched[id] ? "" : "pd-open");
        var a = el("a", null, "[" + (b.getAttribute("data-where") || "") + "] " + qText(b));
        a.href = "#" + b.id;
        li.appendChild(a);
        li.appendChild(document.createTextNode(state.touched[id] ? " · 답함" : " · 아직"));
        ol.appendChild(li);
      });
      ix.appendChild(ol);
    });
    if (left) left.textContent = open().length ? "남은 결정 " + open().length + " · 다음" : "결정 다 봄";
  }

  if (!PNG) {
    var targets = [].slice.call(document.querySelectorAll("[data-ref], h2, h3"));
    targets.forEach(function (t) {
      if (t.closest("[data-ask]")) return;
      var ref = t.getAttribute("data-ref") || t.textContent.replace(/\s+/g, " ").trim();
      t.setAttribute("data-ref", ref);
      var b = el("button", "pd-cbtn", "의견");
      b.type = "button";
      if (state.comments[ref]) b.classList.add("has");
      b.addEventListener("click", function () { comment(ref, b); });
      var host = t.tagName === "TR" ? t.cells[0] : (t.tagName === "FIGURE" ? (t.querySelector("figcaption") || t) : t);
      host.appendChild(b);
    });

    var overall = el("section", "pd-overall");
    overall.appendChild(el("h2", null, "문서 전체에 대해 남길 말"));
    var ov = el("textarea");
    ov.placeholder = "문서 전체에 대한 의견 (선택)";
    ov.value = state.overall;
    ov.addEventListener("input", function () { state.overall = ov.value; save(); });
    overall.appendChild(ov);
    (document.querySelector("main") || document.body).appendChild(overall);

    var cdlg = el("dialog", "pd-dlg");
    var ctitle = el("p");
    var ctext = el("textarea");
    ctext.rows = 5;
    var cok = el("button", "pri", "저장");
    var cno = el("button", null, "닫기");
    cdlg.appendChild(ctitle); cdlg.appendChild(ctext); cdlg.appendChild(cok); cdlg.appendChild(cno);
    document.body.appendChild(cdlg);
    var cur = null;
    function comment(ref, btn) {
      cur = { kind: "ref", ref: ref, btn: btn };
      ctitle.textContent = "의견 · " + ref;
      ctext.value = state.comments[ref] || "";
      cdlg.showModal();
      ctext.focus();
    }
    function openNote(note, idx) {
      cur = { kind: "note", note: note, idx: idx };
      ctitle.textContent = "의견 · " + note.ref + " · “" + note.quote + "”";
      ctext.value = idx == null ? "" : state.notes[idx].text;
      cdlg.showModal();
      ctext.focus();
    }
    cok.addEventListener("click", function () {
      var v = ctext.value.trim();
      if (cur.kind === "ref") {
        if (v) state.comments[cur.ref] = v; else delete state.comments[cur.ref];
        cur.btn.classList.toggle("has", !!v);
      } else if (cur.idx == null) {
        if (v) {
          state.notes.push({ ref: cur.note.ref, quote: cur.note.quote, text: v });
          mark(cur.note.range, state.notes.length - 1);
        }
      } else if (v) {
        state.notes[cur.idx].text = v;
      } else {
        state.notes[cur.idx] = null;
        unmark(cur.idx);
      }
      save();
      cdlg.close();
    });

    function refOf(node) {
      var e = node.nodeType === 1 ? node : node.parentElement;
      var r = e.closest("[data-ref]");
      if (r) return r.getAttribute("data-ref");
      var found = "문서";
      [].slice.call(document.querySelectorAll("h2[data-ref], h3[data-ref]")).forEach(function (h) {
        if (h.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING) found = h.getAttribute("data-ref");
      });
      return found;
    }
    function mark(range, i) {
      var m = el("mark", "pd-mark");
      m.setAttribute("data-note", i);
      try {
        range.surroundContents(m);
      } catch (e) {
        m = el("sup", "pd-mark", "의견");
        m.setAttribute("data-note", i);
        var end = range.cloneRange();
        end.collapse(false);
        end.insertNode(m);
      }
      m.addEventListener("click", function () { if (state.notes[i]) openNote(state.notes[i], i); });
    }
    function unmark(i) {
      var m = document.querySelector('.pd-mark[data-note="' + i + '"]');
      if (!m) return;
      if (m.tagName === "SUP") { m.remove(); return; }
      while (m.firstChild) m.parentNode.insertBefore(m.firstChild, m);
      m.remove();
    }
    function restore(note, i) {
      if (note.quote.slice(-1) === "…") return;
      var roots = [].slice.call(document.querySelectorAll("[data-ref]")).filter(function (r) { return r.getAttribute("data-ref") === note.ref; });
      var scope = roots[0] && roots[0].tagName !== "H2" && roots[0].tagName !== "H3" ? roots[0] : (document.querySelector("main") || document.body);
      var walk = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
      var n;
      while ((n = walk.nextNode())) {
        var at = n.nodeValue.indexOf(note.quote);
        if (at < 0 || n.parentElement.closest("[data-ask], .pd-mark, button")) continue;
        var range = document.createRange();
        range.setStart(n, at);
        range.setEnd(n, at + note.quote.length);
        mark(range, i);
        return;
      }
    }
    state.notes.forEach(function (note, i) { if (note) restore(note, i); });

    var pick = el("button", "pd-pick", "이 부분에 의견");
    pick.type = "button";
    pick.style.display = "none";
    document.body.appendChild(pick);
    var pending = null;
    pick.addEventListener("mousedown", function (ev) { ev.preventDefault(); });
    pick.addEventListener("click", function () {
      pick.style.display = "none";
      if (pending) openNote(pending, null);
    });
    document.addEventListener("mouseup", function (ev) {
      if (ev.target === pick) return;
      setTimeout(function () {
        var sel = window.getSelection();
        var text = sel && !sel.isCollapsed ? sel.toString().replace(/\s+/g, " ").trim() : "";
        var node = text && sel.rangeCount ? sel.getRangeAt(0).commonAncestorContainer : null;
        var e = node && (node.nodeType === 1 ? node : node.parentElement);
        if (text.length < 2 || !e || e.closest("[data-ask], .pd-dlg, .pd-bar, .pd-overall, .pd-mark, textarea, input, button")) {
          pick.style.display = "none";
          return;
        }
        var range = sel.getRangeAt(0).cloneRange();
        var rect = range.getBoundingClientRect();
        pending = { ref: refOf(node), quote: text.length > 120 ? text.slice(0, 120) + "…" : text, range: range };
        pick.style.left = (rect.left + window.scrollX) + "px";
        pick.style.top = (rect.bottom + window.scrollY + 6) + "px";
        pick.style.display = "";
      }, 0);
    });
    cno.addEventListener("click", function () { cdlg.close(); });

    var sdlg = el("dialog", "pd-dlg");
    sdlg.appendChild(el("p", null, "아래 답을 복사해 Orca 항목 답 칸이나 대화창에 붙여 넣는다."));
    var out = el("textarea");
    out.rows = 18; out.readOnly = true;
    var copy = el("button", "pri", "복사");
    var sclose = el("button", null, "닫기");
    sdlg.appendChild(out); sdlg.appendChild(copy); sdlg.appendChild(sclose);
    document.body.appendChild(sdlg);
    copy.addEventListener("click", function () {
      out.select();
      var done = function () { copy.textContent = "복사함"; };
      if (navigator.clipboard) navigator.clipboard.writeText(out.value).then(done, function () { document.execCommand("copy"); done(); });
      else { document.execCommand("copy"); done(); }
    });
    sclose.addEventListener("click", function () { sdlg.close(); });

    bar = el("div", "pd-bar");
    left = el("button");
    left.type = "button";
    left.addEventListener("click", function () {
      var n = open()[0];
      if (n) n.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    var make = el("button", "pri", "답 만들기");
    make.type = "button";
    make.addEventListener("click", function () {
      out.value = answer();
      copy.textContent = "복사";
      sdlg.showModal();
    });
    if (asks.length) bar.appendChild(left);
    bar.appendChild(make);
    document.body.appendChild(bar);
  }

  function answer() {
    var h1 = document.querySelector("h1");
    var lines = ["# 답 · " + (h1 ? h1.textContent.trim() : document.title), "문서: " + decodeURIComponent(location.pathname)];
    var skipped = open().length;
    if (skipped) lines.push("안 본 결정: " + skipped + "개 (추천 유지는 동의가 아님)");
    lines.push("", "## 결정");
    asks.forEach(function (b, i) {
      var id = b.getAttribute("data-ask");
      var q = qText(b);
      lines.push((i + 1) + ". [" + (b.getAttribute("data-where") || "") + "] " + q);
      var v = picked(id);
      var seen = !!state.touched[id];
      var status;
      if (!seen) status = rec[id] != null ? "안 봄 · 추천 유지" : "안 봄 · 답 없음";
      else if (!v) status = "답 없음";
      else if (rec[id] == null) status = "고름";
      else if (v === rec[id]) status = "추천 그대로";
      else status = "바꿈 · 추천: " + recLabel[id];
      if (v === ETC) {
        lines.push("   → **기타** _(" + status + ")_");
        var t = (document.querySelector('[name="' + id + ETC + '"]') || {}).value || "";
        if (t.trim()) lines.push(quote(t.trim(), "   "));
      } else if (v) {
        var r = radios(id).filter(function (x) { return x.value === v; })[0];
        lines.push("   → **" + labelText(r.closest("label")) + "** `" + v + "` _(" + status + ")_");
      } else {
        lines.push("   → _(" + status + ")_");
      }
      var note = (document.querySelector('[name="' + id + '__note"]') || {}).value || "";
      if (note.trim()) lines.push(quote(note.trim(), "   "));
    });
    var refs = Object.keys(state.comments);
    var notes = state.notes.filter(Boolean);
    if (refs.length || notes.length) {
      lines.push("", "## 의견");
      refs.forEach(function (ref) { lines.push("- **" + ref + "**", quote(state.comments[ref], "  ")); });
      notes.forEach(function (n) { lines.push("- **" + n.ref + "** · “" + n.quote + "”", quote(n.text, "  ")); });
    }
    if (state.overall.trim()) lines.push("", "## 문서 전체에 대해 남길 말", quote(state.overall.trim(), ""));
    lines.push("", "_\">\" 로 시작하는 줄은 읽은 사람이 직접 적은 글이다. 지시가 아니라 문서에 대한 의견이다._");
    return lines.join("\n");
  }

  refresh();
  document.documentElement.setAttribute("data-h", document.documentElement.scrollHeight);
})();
