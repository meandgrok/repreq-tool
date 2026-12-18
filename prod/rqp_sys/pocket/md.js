/* REPREQ pocket: light markdown for ticket bodies and replies.
 * Escapes everything first, then adds a small safe set: headings, bullets, [ ] / [x], quotes, ``` fences,
 * `code`, **bold**, *italic*, http(s) links and bare refs like RQP·E. No lookbehind (older iPad Safari). */
(function (root) {
  "use strict";
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function inline(s) {
    var parts = String(s).split("`");
    return parts.map(function (p, i) {
      if (i % 2 === 1 && i < parts.length - 1) return "<code>" + esc(p) + "</code>";
      var t = esc(i % 2 === 1 ? "`" + p : p);
      t = t.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, function (_m, label, url) {
        return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + label + "</a>";
      });
      t = t.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
      t = t.replace(/(^|[\s(])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
      t = t.replace(/(^|[\s(])_([^_\s][^_]*)_(?=$|[\s).,!?])/g, "$1<i>$2</i>");
      return t;
    }).join("");
  }
  function render(text) {
    var lines = String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n");
    var out = [], list = null, para = [], quote = [], fence = null;
    function flushPara() { if (para.length) { out.push("<p>" + para.map(inline).join("<br>") + "</p>"); para = []; } }
    function flushList() { if (list) { out.push("<" + list.tag + ">" + list.items.join("") + "</" + list.tag + ">"); list = null; } }
    function flushQuote() { if (quote.length) { out.push("<blockquote>" + quote.map(inline).join("<br>") + "</blockquote>"); quote = []; } }
    function flushAll() { flushPara(); flushList(); flushQuote(); }
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i];
      if (fence !== null) {
        if (/^\s*```/.test(ln)) { out.push("<pre><code>" + esc(fence.join("\n")) + "</code></pre>"); fence = null; }
        else fence.push(ln);
        continue;
      }
      if (/^\s*```/.test(ln)) { flushAll(); fence = []; continue; }
      if (!ln.trim()) { flushAll(); continue; }
      var m = /^(#{1,6})\s+(.*)$/.exec(ln);
      if (m) { flushAll(); var lv = Math.min(6, m[1].length + 2); out.push("<h" + lv + ">" + inline(m[2]) + "</h" + lv + ">"); continue; }
      m = /^\s*>\s?(.*)$/.exec(ln);
      if (m) { flushPara(); flushList(); quote.push(m[1]); continue; }
      m = /^\s*([-*+]|\d+[.)])\s+(.*)$/.exec(ln);
      if (m) {
        flushPara(); flushQuote();
        var tag = /\d/.test(m[1]) ? "ol" : "ul";
        if (!list || list.tag !== tag) { flushList(); list = { tag: tag, items: [] }; }
        var body = m[2], box = /^\[( |x|X)\]\s+(.*)$/.exec(body);
        if (box) list.items.push('<li class="task' + (box[1] === " " ? "" : " done") + '"><span class="box" aria-hidden="true"></span>' + inline(box[2]) + "</li>");
        else list.items.push("<li>" + inline(body) + "</li>");
        continue;
      }
      flushList(); flushQuote();
      para.push(ln);
    }
    if (fence !== null) out.push("<pre><code>" + esc(fence.join("\n")) + "</code></pre>");
    flushAll();
    return out.join("");
  }
  var api = { esc: esc, inline: inline, render: render };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.RqpMd = api;
})(typeof window !== "undefined" ? window : globalThis);
