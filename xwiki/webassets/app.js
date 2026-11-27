/* xwiki 站点前端：客户端 BM25 搜索 + 问答面板。无框架、无依赖。 */
(function () {
  "use strict";

  var CFG = window.XWIKI_CONFIG || {};
  var BASE = CFG.base || (document.body && document.body.dataset.base) || "";

  // ---------- 主题 ----------
  var root = document.documentElement;
  try {
    var saved = localStorage.getItem("xwiki-theme");
    if (saved) root.dataset.theme = saved;
  } catch (e) {}
  var themeBtn = document.querySelector(".theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var current = root.dataset.theme;
      if (!current) {
        current = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
      }
      var next = current === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("xwiki-theme", next); } catch (e) {}
    });
  }

  // ---------- 分词：与 xwiki/tokenize.py 保持一致 ----------
  var EN_STOP = new Set(("a an the and or of to in for on with by as at from is are was were be been being " +
    "this that these those it its their there here which who whom whose what when where how " +
    "can could may might must shall should will would do does did done not no nor than then " +
    "we our you your i my me he she they them his her also such into over under between " +
    "using used use based via per vs et al").split(" "));

  var CJK_STOP_CHARS = new Set("的了在和与及或是对为等中上下一有也而不就都把被从到个这那其之用可很更最又与于以便".split(""));
  var CJK_STOP_BIGRAMS = new Set(("我们 他们 你们 什么 怎么 如何 可以 需要 进行 通过 由于 因此 所以 但是 如果 已经 " +
    "这些 那些 这个 那个 其中 以及 并且 或者 之后 之前 目前 相关 情况 问题 方面").split(" "));

  var WORD_RE = /[a-z0-9]+(?:[-_'][a-z0-9]+)*/g;
  var CJK_RE = /[\u3400-\u4dbf\u4e00-\u9fff]+/g;

  function tokenize(text) {
    if (!text) return [];
    text = String(text).normalize("NFKC").toLowerCase();
    var tokens = [];
    var m;
    WORD_RE.lastIndex = 0;
    while ((m = WORD_RE.exec(text))) {
      var w = m[0];
      if (!EN_STOP.has(w) && w.length > 1) tokens.push(w);
    }
    CJK_RE.lastIndex = 0;
    while ((m = CJK_RE.exec(text))) {
      var run = m[0];
      for (var i = 0; i < run.length; i++) {
        if (!CJK_STOP_CHARS.has(run[i])) tokens.push(run[i]);
      }
      for (var j = 0; j < run.length - 1; j++) {
        var bg = run.slice(j, j + 2);
        if (!CJK_STOP_BIGRAMS.has(bg)) tokens.push(bg);
      }
    }
    return tokens;
  }

  function countTerms(tokens) {
    var map = new Map();
    for (var i = 0; i < tokens.length; i++) {
      map.set(tokens[i], (map.get(tokens[i]) || 0) + 1);
    }
    return map;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // ---------- 索引 ----------
  var indexData = null;
  var indexPromise = null;
  var postings = null;

  function buildPostings(chunks) {
    var map = new Map();
    for (var i = 0; i < chunks.length; i++) {
      var tf = chunks[i].tf || {};
      for (var term in tf) {
        if (!Object.prototype.hasOwnProperty.call(tf, term)) continue;
        var list = map.get(term);
        if (!list) { list = []; map.set(term, list); }
        list.push([i, tf[term]]);
      }
    }
    return map;
  }

  function loadIndex() {
    if (indexPromise) return indexPromise;
    indexPromise = fetch(BASE + "search-index.json", { cache: "no-cache" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        indexData = data;
        postings = buildPostings(data.chunks || []);
        return data;
      });
    return indexPromise;
  }

  function bm25Search(query, limit) {
    limit = limit || 12;
    if (!indexData) return [];
    var terms = countTerms(tokenize(query));
    if (!terms.size) return [];
    var k1 = indexData.k1 || 1.5;
    var b = indexData.b || 0.75;
    var avgdl = indexData.avgdl || 1;
    var n = indexData.n || (indexData.chunks || []).length;
    var scores = new Map();

    terms.forEach(function (qtf, term) {
      var df = indexData.df ? (indexData.df[term] || 0) : 0;
      if (!df) return;
      var idf = Math.log(1 + (n - df + 0.5) / (df + 0.5));
      var list = postings.get(term);
      if (!list) return;
      var qweight = 1 + Math.log(qtf);
      for (var i = 0; i < list.length; i++) {
        var idx = list[i][0];
        var tf = list[i][1];
        var chunk = indexData.chunks[idx];
        var dl = chunk.dl || 0;
        var denom = tf + k1 * (1 - b + (b * dl) / avgdl);
        var add = idf * ((tf * (k1 + 1)) / denom) * qweight;
        scores.set(idx, (scores.get(idx) || 0) + add);
      }
    });

    // 地图是导航、说明是元信息：同分时让物种/药剂/方法卡优先（和 CLI 的 TYPE_WEIGHT 一致）
    var ranked = Array.from(scores.entries()).map(function (entry) {
      var type = (indexData.chunks[entry[0]] || {}).type || "";
      var weight = type === "moc" ? 0.7 : (type === "meta" ? 0.2 : 1);
      return [entry[0], entry[1] * weight];
    }).sort(function (a, b) { return b[1] - a[1]; });
    var out = [];
    var perNote = {};
    var seen = new Set();
    for (var k = 0; k < ranked.length && out.length < limit; k++) {
      var hit = indexData.chunks[ranked[k][0]];
      if (!hit || seen.has(hit.text)) continue;
      var rel = hit.rel || "";
      if ((perNote[rel] || 0) >= 2) continue;
      perNote[rel] = (perNote[rel] || 0) + 1;
      seen.add(hit.text);
      out.push({ chunk: hit, score: ranked[k][1] });
    }
    return out;
  }

  // ---------- 摘要与高亮 ----------
  function plainText(md) {
    return String(md)
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/`([^`\n]+)`/g, "$1")
      .replace(/!\[\[[^\]]+\]\]/g, " ")
      .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
      .replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?\|([^\]]+)\]\]/g, "$2")
      .replace(/\[\[([^\]]+)\]\]/g, "$1")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/^\s*>\s?/gm, "")
      .replace(/\[!\w+\][+-]?/g, " ")
      .replace(/^\s{0,3}#{1,6}\s+/gm, "")
      .replace(/^\s*([-*+]|\d+[.)])\s+/gm, "")
      .replace(/[*_~=`|]/g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function snippetFor(text, terms) {
    var plain = plainText(text);
    var lower = plain.toLowerCase();
    var pos = -1;
    terms.forEach(function (term) {
      if (term.length < 2) return;
      var p = lower.indexOf(term);
      if (p >= 0 && (pos < 0 || p < pos)) pos = p;
    });
    var start = pos < 0 ? 0 : Math.max(0, pos - 46);
    var end = pos < 0 ? 118 : Math.min(plain.length, pos + 96);
    var piece = plain.slice(start, end);
    if (start > 0) piece = "…" + piece;
    if (end < plain.length) piece = piece + "…";
    var safe = escapeHtml(piece);
    var unique = Array.from(new Set(terms.filter(function (t) { return t.length > 1; }))).sort(function (a, b) { return b.length - a.length; }).slice(0, 8);
    unique.forEach(function (term) {
      var pattern = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      try {
        safe = safe.replace(new RegExp(pattern, "gi"), function (m) { return "<mark>" + m + "</mark>"; });
      } catch (e) {}
    });
    return safe;
  }

  // ---------- 首页：搜索 ----------
  var qInput = document.getElementById("q");
  var resultsEl = document.getElementById("results");
  var lowerEl = document.querySelector(".home-lower");
  var searchTimer = null;

  function hrefFor(chunk) {
    return BASE + chunk.url + (chunk.anchor ? "#" + chunk.anchor : "");
  }

  function renderResults(query) {
    if (!resultsEl) return;
    var hits = bm25Search(query, 12);
    var terms = Array.from(countTerms(tokenize(query)).keys());
    if (!query.trim()) {
      resultsEl.hidden = true;
      if (lowerEl) lowerEl.classList.remove("is-hidden");
      return;
    }
    resultsEl.hidden = false;
    if (lowerEl) lowerEl.classList.add("is-hidden");
    if (!hits.length) {
      resultsEl.innerHTML =
        '<p class="result-meta">“' + escapeHtml(query) + '” 没有命中</p>' +
        '<div class="empty">库里没有这段内容。换个说法，或直接看下面的分类。<br>' +
        '<span class="muted">检索只覆盖已发布的笔记，不会用通用知识补答案。</span></div>';
      return;
    }
    var html = '<p class="result-meta">找到 ' + hits.length + ' 段相关内容 · 按 BM25 排序</p>';
    hits.forEach(function (hit) {
      var c = hit.chunk;
      var head = c.heading ? '<span class="result-head">§ ' + escapeHtml(c.heading.split(" > ").pop()) + "</span>" : "";
      html +=
        '<a class="result" href="' + hrefFor(c) + '">' +
        '<span class="result-title">' + escapeHtml(c.title || c.stem) + "</span>" + head +
        '<p class="result-snippet">' + snippetFor(c.text, terms) + "</p>" +
        "</a>";
    });
    resultsEl.innerHTML = html;
  }

  function runSearch(query) {
    if (!qInput) return;
    if (!query.trim()) {
      renderResults("");
      return;
    }
    loadIndex().then(function () {
      renderResults(query);
    }).catch(function (err) {
      resultsEl.hidden = false;
      resultsEl.innerHTML =
        '<div class="error">搜索索引加载失败（' + escapeHtml(err.message) + '）。' +
        "<br>如果直接双击打开了 HTML 文件，浏览器会拦截本地 JSON：请用 " +
        "<code>python3 -m xwiki serve</code> 预览，或部署到静态托管。</div>";
    });
  }

  if (qInput) {
    var searchBtn = document.getElementById("search-btn");
    if (searchBtn) {
      searchBtn.addEventListener("click", function () {
        clearTimeout(searchTimer);
        runSearch(qInput.value);
      });
    }
    qInput.addEventListener("input", function () {
      clearTimeout(searchTimer);
      var value = qInput.value;
      searchTimer = setTimeout(function () {
        runSearch(value);
        try {
          var url = new URL(window.location.href);
          if (value.trim()) url.searchParams.set("q", value); else url.searchParams.delete("q");
          history.replaceState(null, "", url);
        } catch (e) {}
      }, 120);
    });
    qInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        clearTimeout(searchTimer);
        runSearch(qInput.value);
      }
      if (event.key === "Escape") {
        qInput.value = "";
        renderResults("");
      }
    });
    var initial = "";
    try { initial = new URLSearchParams(window.location.search).get("q") || ""; } catch (e) {}
    if (initial) {
      qInput.value = initial;
      runSearch(initial);
    } else {
      // 预取索引，第一次输入就不用等
      loadIndex().catch(function () {});
    }
    window.addEventListener("keydown", function (event) {
      var tag = (document.activeElement && document.activeElement.tagName) || "";
      var typing = tag === "INPUT" || tag === "TEXTAREA" || (document.activeElement && document.activeElement.isContentEditable);
      if (event.key === "/" && !typing) {
        event.preventDefault();
        qInput.focus();
        qInput.select();
      }
    });
  }

  // ---------- 首页：问答 ----------
  var tabs = Array.prototype.slice.call(document.querySelectorAll(".tab"));
  var askPanel = document.getElementById("ask-panel");
  var askForm = document.getElementById("ask-form");
  var askBox = document.getElementById("ask-q");
  var askAnswer = document.getElementById("ask-answer");
  var noteMap = null;

  function switchTab(name) {
    tabs.forEach(function (tab) {
      var active = tab.dataset.tab === name;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
    if (askPanel) askPanel.hidden = name !== "ask";
    if (name === "ask") {
      if (resultsEl) resultsEl.hidden = true;
      if (lowerEl) lowerEl.classList.add("is-hidden");
      if (askAnswer && !askAnswer.innerHTML) {
        askAnswer.innerHTML = '<p class="muted">问吧。回答只使用站内笔记，末尾会列出处。</p>';
      }
      if (askBox && !askBox.disabled) askBox.focus();
    } else if (qInput) {
      runSearch(qInput.value);
    }
  }

  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () { switchTab(tab.dataset.tab); });
  });

  function loadNotesMap() {
    if (noteMap) return Promise.resolve(noteMap);
    return fetch(BASE + "notes.json", { cache: "no-cache" })
      .then(function (res) { return res.ok ? res.json() : { notes: [] }; })
      .then(function (data) {
        noteMap = new Map();
        (data.notes || []).forEach(function (note) {
          var url = BASE + note.url;
          [note.stem, note.title].concat(note.aliases || []).forEach(function (name) {
            if (name) noteMap.set(String(name).toLowerCase(), url);
          });
        });
        return noteMap;
      })
      .catch(function () { noteMap = new Map(); return noteMap; });
  }

  function linkifyWiki(text, map) {
    return text.replace(/\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]/g, function (all, target, label) {
      var name = label || target.split("/").pop();
      var key = String(target).trim().toLowerCase();
      var url = map.get(key) || map.get(key.split("/").pop()) || map.get(String(name).trim().toLowerCase());
      if (url) return '<a class="cite" href="' + url + '">' + name + "</a>";
      return '<span class="cite">' + name + "</span>";
    });
  }

  function fmtInline(text, map) {
    var out = linkifyWiki(escapeHtml(text), map);
    out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    out = out.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
    out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
    return out;
  }

  function renderAnswerMarkdown(text, map) {
    var lines = String(text).replace(/\r/g, "").split("\n");
    var html = "";
    var paragraph = [];
    var list = null;

    function closeList() {
      if (list) { html += "</" + list + ">"; list = null; }
    }
    function flushParagraph() {
      if (!paragraph.length) return;
      var joined = paragraph.join("\n");
      html += "<p>" + fmtInline(joined, map).replace(/\n/g, "<br>") + "</p>";
      paragraph = [];
    }
    function openList(tag) {
      flushParagraph();
      if (list !== tag) { closeList(); html += "<" + tag + ">"; list = tag; }
    }

    lines.forEach(function (line) {
      var h = line.match(/^(#{2,4})\s+(.*)$/);
      var ul = line.match(/^\s*[-*+]\s+(.*)$/);
      var ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (h) {
        flushParagraph(); closeList();
        var level = Math.min(4, h[1].length + 1);
        html += "<h" + level + ">" + fmtInline(h[2], map) + "</h" + level + ">";
      } else if (ul) {
        openList("ul");
        html += "<li>" + fmtInline(ul[1], map) + "</li>";
      } else if (ol) {
        openList("ol");
        html += "<li>" + fmtInline(ol[1], map) + "</li>";
      } else if (!line.trim()) {
        flushParagraph(); closeList();
      } else {
        paragraph.push(line);
      }
    });
    flushParagraph(); closeList();
    return html;
  }

  function askToken() {
    try { return localStorage.getItem("xwiki-ask-token") || ""; } catch (e) { return ""; }
  }

  function setAskToken(value) {
    try { localStorage.setItem("xwiki-ask-token", value); } catch (e) {}
  }

  function postAsk(question, token) {
    var headers = { "Content-Type": "application/json" };
    if (token) headers["X-Ask-Token"] = token;
    return fetch(CFG.askApi + "/ask", {
      method: "POST",
      headers: headers,
      body: JSON.stringify({ q: question })
    });
  }

  function renderSources(sources) {
    if (!sources || !sources.length) return "";
    var links = sources.map(function (source) {
      var url = BASE + source.url + (source.anchor ? "#" + source.anchor : "");
      var label = source.title + (source.heading ? " § " + source.heading.split(" > ").pop() : "");
      return '<a href="' + url + '">' + escapeHtml(label) + "</a>";
    });
    return '<div class="sources">出处：' + links.join("") + "</div>";
  }

  if (askForm) {
    askForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var question = (askBox.value || "").trim();
      if (!question) return;
      if (!CFG.askApi) {
        askAnswer.innerHTML = '<div class="error">这个站点没有配置问答接口。请运行 xwiki serve，或用 --ask-api 指向你的服务。</div>';
        return;
      }
      var submit = askForm.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
      askAnswer.innerHTML = '<p class="muted"><span class="spinner"></span>正在检索笔记、组织答案…</p>';

      var token = askToken();
      postAsk(question, token).then(function (res) {
        if (res.status === 401) {
          var entered = window.prompt("这个问答接口需要口令：");
          if (!entered) throw new Error("已取消");
          setAskToken(entered.trim());
          return postAsk(question, entered.trim());
        }
        if (res.status === 429) throw new Error("提问太频繁，稍后再试。");
        if (!res.ok) {
          return res.json().catch(function () { return {}; }).then(function (data) {
            throw new Error(data.error || ("接口返回 " + res.status));
          });
        }
        return res.json();
      }).then(function (data) {
        if (!data) return;
        return loadNotesMap().then(function (map) {
          askAnswer.innerHTML =
            renderAnswerMarkdown(data.answer || "", map) +
            renderSources(data.sources) +
            '<p class="disclaimer">模型只读取了站内笔记；回答可能不完整，数字与结论请回原文核对。</p>';
        });
      }).catch(function (err) {
        askAnswer.innerHTML = '<div class="error">' + escapeHtml(err.message || String(err)) + "</div>";
      }).then(function () {
        if (submit) submit.disabled = false;
      });
    });
  }

  // ---------- 笔记页：目录高亮 ----------
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll(".toc a"));
  if (tocLinks.length) {
    var byId = new Map();
    tocLinks.forEach(function (link) {
      var id = link.getAttribute("href").slice(1);
      byId.set(id, link.parentElement);
    });
    var headings = Array.prototype.slice.call(document.querySelectorAll(".note-body h2[id], .note-body h3[id], .note-body h4[id]"));
    var ticking = false;

    function highlight() {
      ticking = false;
      var current = null;
      for (var i = 0; i < headings.length; i++) {
        var rect = headings[i].getBoundingClientRect();
        if (rect.top <= 120) current = headings[i]; else break;
      }
      byId.forEach(function (li) { li.classList.remove("active"); });
      if (current && byId.get(current.id)) byId.get(current.id).classList.add("active");
    }

    window.addEventListener("scroll", function () {
      if (!ticking) { ticking = true; window.requestAnimationFrame(highlight); }
    }, { passive: true });
    highlight();
  }
})();
