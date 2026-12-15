// M105 运行期选择器分派门禁：background.js::domOp.query 必须按前缀分派 CSS / xpath / shadow。
// 只跑切片求值，不靠「源码里写了 if」这种代理指标——真给三种选择器，看取回哪几个节点。
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "..", "extension", "background.js"), "utf8");
// ADR 0026 / S7.3：切片从 scopeParent 定义开始（关联父元素），不是光切 query——
// query 现在引用 scopeParent，只切 query 会 ReferenceError（真实设计约束，不能绕过）。
const start = source.indexOf("  const scopeParent = (() => {");
const end = source.indexOf("  const fire = (el, type, init) => {");
if (start < 0 || end < 0 || end <= start) {
  console.error("FAIL: 未能从 background.js 定位 domOp.query 切片");
  process.exit(1);
}
const slice = source.slice(start, end);

const unescape = (value) => String(value).replace(/\\(.)/g, "$1");
const matchesSimple = (node, selector) => {
  const byId = selector.match(/^#(.+)$/);
  if (byId) return node.id === unescape(byId[1]);
  const byClass = selector.match(/^([a-z0-9]+)((?:\.[^.:>\s]+)*)$/i);
  if (byClass) {
    if (node.tagName.toLowerCase() !== byClass[1].toLowerCase()) return false;
    const wanted = byClass[2] ? byClass[2].split(".").filter(Boolean).map(unescape) : [];
    const own = String(node.className || "").trim().split(/\s+/).filter(Boolean);
    return wanted.every((name) => own.includes(name));
  }
  return node.tagName.toLowerCase() === selector.toLowerCase();
};

const el = (tag, id = "", className = "", text = "") => ({
  tagName: tag, id, className, textContent: text, innerText: text,
});
const cssTarget = el("BUTTON", "ok", "primary", "保存");
const xpathTarget = el("DIV", "", "row", "订单 12345 详情");
const shadowTarget = el("SPAN", "", "target", "影子");
const shadowRootStub = {
  querySelectorAll: (selector) => [shadowTarget].filter((node) => matchesSimple(node, selector)),
};
const shadowHost = el("DIV", "host", "", "");
shadowHost.shadowRoot = shadowRootStub;
const page = [cssTarget, xpathTarget, shadowHost];

// ADR 0026 / S7.3：两行同 class 的按钮分属两个父元素——scope 必须只取指定父元素的子树。
const rowA = el("DIV", "row-a", "row", "");
const rowB = el("DIV", "row-b", "row", "");
const btnA = el("BUTTON", "a", "title", "A");
const btnB = el("BUTTON", "b", "title", "B");
rowA.querySelectorAll = (selector) => [btnA].filter((node) => matchesSimple(node, selector));
rowB.querySelectorAll = (selector) => [btnB].filter((node) => matchesSimple(node, selector));
rowA.evaluate = (expr) => ({ snapshotLength: 0, snapshotItem: () => null });
const scopedNodes = [cssTarget, xpathTarget, shadowHost, rowA, rowB];

const documentStub = {
  querySelectorAll: (selector) => page.filter((node) => matchesSimple(node, selector)),
  querySelector: (selector) => scopedNodes.find((node) => matchesSimple(node, selector)) || null,
  evaluate: (expr, root = documentStub) => {
    const match = String(expr).match(/^\/\/([a-z0-9]+)\[contains\(normalize-space\(\.\), '([^']+)'\)\]$/i);
    if (!match) return { snapshotLength: 0, snapshotItem: () => null };
    const pool = root === documentStub ? page : (root === rowA ? [btnA] : [btnB]);
    const out = pool.filter((node) => node.tagName.toLowerCase() === match[1].toLowerCase()
      && String(node.innerText || "").includes(match[2]));
    return { snapshotLength: out.length, snapshotItem: (index) => out[index] };
  },
};

// domOp 的函数体里 `args` 是解构出来的参数；切片注入同名变量供 scopeParent 读取。
const makeQuery = (args) => new Function("document", "args", `${slice}\nreturn query;`)(documentStub, args);
const query = makeQuery({});

let failed = 0;
const check = (label, got, expected) => {
  const ok = JSON.stringify(got) === JSON.stringify(expected);
  if (!ok) failed += 1;
  console.log(`${ok ? "PASS" : "FAIL"} | ${label}${ok ? "" : ` → got ${JSON.stringify(got)} want ${JSON.stringify(expected)}`}`);
};

check("普通 CSS 仍走 querySelectorAll", query("#ok"), [cssTarget]);
check("xpath: 前缀走 document.evaluate",
  query("xpath://div[contains(normalize-space(.), '详情')]"), [xpathTarget]);
check("shadow: 前缀最后一段取目标本身（不是 shadowRoot）",
  query("shadow:#host ::shadow span.target"), [shadowTarget]);
check("非法 XPath 不抛错、返回空集", query("xpath://div[["), []);

check("关联父元素：只在指定父元素子树内命中",
  makeQuery({ scopeSelector: "#row-a" })("button.title"), [btnA]);
check("关联父元素：换一个父元素命中另一个按钮",
  makeQuery({ scopeSelector: "#row-b" })("button.title"), [btnB]);
check("关联父元素找不到时不退化成全文档搜索",
  makeQuery({ scopeSelector: "#not-exist" })("#ok"), []);

if (failed) {
  console.log(`\n${failed} 项失败`);
  process.exit(1);
}
console.log("\n全部通过");
