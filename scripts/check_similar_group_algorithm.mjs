// 相似元素成组算法（ADR 0026 对齐影刀网页 V2，content.js::groupBuildSimilar）真跑判据。
//
// 为什么不能只查源码：这组语义（真实查询驱动贪心收缩 / 属性导致丢样本必须回滚 /
// 冗余节点删掉后命中集与顺序不变 / <a> 父节点修正 / shadow 分段）只有在 DOM 上
// 真执行查询才成立。桩 DOM 按 CSS 选择器语义逐节点匹配，断言同时看：
//   ① 返回的 css（字符串形态与运行时协议一致：CSS / shadow:…::shadow…）
//   ② 用该 css 回查页面真的覆盖两个样本且命中数≥2（不是「函数返回了 ok:true」）
//   ③ diagnostics 记录命中数与采取的约束 / 删掉的节点（捕获期抽样诊断）。
// 用法：node scripts/check_similar_group_algorithm.mjs   （退出码非 0 = 有失败）
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "..", "extension", "content.js"), "utf8");

try {
  new Function(source);
} catch (err) {
  console.error(`FAIL: content.js 语法错误 → ${err.message}`);
  process.exit(1);
}

const start = source.indexOf("const ROLE_NAMES");
const end = source.indexOf("const ensureHint = (");
if (start < 0 || end <= start) {
  console.error("FAIL: 未能从 content.js 定位纯函数区");
  process.exit(1);
}
const slice = source.slice(start, end);

// ---- 轻量 DOM / CSS 选择器替身 ---------------------------------------------
const CSS = {
  escape: (value) => String(value).replace(/[^A-Za-z0-9_-]/g, (ch) => `\\${ch}`),
};
const unescapeCss = (value) => String(value).replace(/\\(.)/g, "$1");

const documentStub = {
  documentElement: null,
  querySelectorAll(selector) {
    const pool = collectElements([this.documentElement]);
    return pool.filter((node) => matchesCss(node, selector));
  },
  evaluate() {
    throw new Error("桩 DOM 不支持 XPath 查询（本判据只覆盖 CSS/shadow 成组）");
  },
};

const makeEl = (tag, spec = {}) => {
  const attrs = { ...(spec.attrs || {}) };
  if (spec.className && !("class" in attrs)) attrs.class = spec.className;
  if (spec.id && !("id" in attrs)) attrs.id = spec.id;
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id: attrs.id || "",
    className: attrs.class || "",
    attributes: attrs,
    textContent: spec.text || "",
    innerText: spec.text || "",
    shadowRoot: null,
    parentElement: null,
    children: [],
    getAttribute(name) {
      return name in this.attributes ? this.attributes[name] : null;
    },
    getAttributeNames() {
      return Object.keys(this.attributes);
    },
    getRootNode() {
      return this._root || documentStub;
    },
  };
  for (const child of spec.children || []) appendChild(node, child);
  if (spec.shadow) attachShadow(node, spec.shadow);
  return node;
};

const setRoots = (node, root) => {
  node._root = root;
  for (const child of node.children) setRoots(child, root);
};

const appendChild = (parent, child) => {
  parent.children.push(child);
  child.parentElement = parent;
  if (parent._root) setRoots(child, parent._root);
  return child;
};

const attachShadow = (host, children) => {
  const root = {
    host,
    _children: [],
    querySelectorAll(selector) {
      const pool = collectElements(this._children);
      return pool.filter((node) => matchesCss(node, selector));
    },
  };
  host.shadowRoot = root;
  for (const child of children) {
    root._children.push(child);
    child.parentElement = null;
    setRoots(child, root);
  }
  return root;
};

const collectElements = (nodes) => {
  const out = [];
  const walk = (node) => {
    out.push(node);
    for (const child of node.children || []) walk(child);
  };
  for (const node of nodes) {
    if (node) walk(node);
  }
  return out;
};

const classListOfNode = (node) => String(node.className || "").trim().split(/\s+/).filter(Boolean);

const matchesCompound = (node, compound) => {
  if (!node || node.nodeType !== 1) return false;
  let rest = String(compound);
  const tagMatch = rest.match(/^([a-zA-Z][a-zA-Z0-9-]*|\*)/);
  let tag = "*";
  if (tagMatch) {
    tag = tagMatch[1].toLowerCase();
    rest = rest.slice(tagMatch[0].length);
  }
  if (tag !== "*" && node.tagName.toLowerCase() !== tag) return false;
  while (rest.length) {
    if (rest[0] === ".") {
      const match = rest.match(/^\.((?:\\.|[^.#[\]:\s])+)/);
      const wanted = unescapeCss(match[1]);
      if (!classListOfNode(node).includes(wanted)) return false;
      rest = rest.slice(match[0].length);
      continue;
    }
    if (rest[0] === "#") {
      const match = rest.match(/^#((?:\\.|[^.#[\]:\s])+)/);
      if (String(node.id || "") !== unescapeCss(match[1])) return false;
      rest = rest.slice(match[0].length);
      continue;
    }
    if (rest[0] === "[") {
      const close = rest.indexOf("]");
      if (close < 0) throw new Error(`非法替身选择器：${compound}`);
      const body = rest.slice(1, close);
      rest = rest.slice(close + 1);
      const match = body.match(/^([A-Za-z_][\w-]*)(?:(\*?=)["']([\s\S]*)["'])?$/);
      if (!match) throw new Error(`替身属性谓词不支持：${body}`);
      const actual = node.getAttribute(match[1]);
      if (actual == null) return false;
      if (match[2]) {
        const wanted = unescapeCss(match[3]);
        if (match[2] === "=" && String(actual) !== wanted) return false;
        if (match[2] === "*=" && !String(actual).includes(wanted)) return false;
      }
      continue;
    }
    if (rest.startsWith(":nth-of-type(")) {
      const match = rest.match(/^:nth-of-type\((\d+)\)/);
      rest = rest.slice(match[0].length);
      const parent = node.parentElement;
      if (!parent) return false;
      const same = parent.children.filter((child) => child.tagName === node.tagName);
      if (same.indexOf(node) + 1 !== Number(match[1])) return false;
      continue;
    }
    throw new Error(`替身不支持的选择器片段：${rest}（来自 ${compound}）`);
  }
  return true;
};

const parseSteps = (selector) => {
  // 仅服务本算法生成的协议：选择器内空白/「>」是连接符，属性值不含空白。
  const tokens = selector.trim().split(/\s+/).filter(Boolean);
  const steps = [];
  let combinator = " ";
  for (const token of tokens) {
    if (token === ">") {
      combinator = ">";
      continue;
    }
    steps.push({ compound: token, combinator });
    combinator = " ";
  }
  return steps;
};

const matchesCss = (node, selector) => {
  const steps = parseSteps(selector);
  if (!steps.length) return false;
  const walk = (current, index) => {
    if (!current || !matchesCompound(current, steps[index].compound)) return false;
    if (index === 0) return true;
    if (steps[index].combinator === ">") {
      return Boolean(current.parentElement) && walk(current.parentElement, index - 1);
    }
    let ancestor = current.parentElement;
    while (ancestor) {
      if (walk(ancestor, index - 1)) return true;
      ancestor = ancestor.parentElement;
    }
    return false;
  };
  return walk(node, steps.length - 1);
};

const selectBySelectorStub = (doc, selector) => {
  const raw = String(selector || "");
  if (raw.startsWith("shadow:")) {
    const parts = raw.slice(7).split("::shadow").map((part) => part.trim()).filter(Boolean);
    let roots = [doc];
    let found = [];
    for (let i = 0; i < parts.length; i += 1) {
      found = [];
      for (const scope of roots) {
        if (!scope || typeof scope.querySelectorAll !== "function") continue;
        for (const node of scope.querySelectorAll(parts[i])) {
          if (i === parts.length - 1) found.push(node);
          else if (node.shadowRoot) found.push(node.shadowRoot);
        }
      }
      roots = found;
      if (!roots.length) return [];
    }
    return found;
  }
  return doc.querySelectorAll(raw);
};

const helpers = new Function(
  "document", "CSS",
  `${slice}\nreturn { groupBuildSimilar, selectBySelector, cssSelectorFor };`,
)(documentStub, CSS);

let failed = 0;
const check = (label, actual, expected) => {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) failed += 1;
  console.log(
    `${ok ? "PASS" : "FAIL"} | ${label}${ok ? "" : ` → got ${JSON.stringify(actual)} want ${JSON.stringify(expected)}`}`,
  );
};
const installDocument = (html) => {
  documentStub.documentElement = html;
  setRoots(html, documentStub);
  return html;
};

// ---------------------------------------------------------------- 用例 1：同类列表项
// 文本不同、class 相同；组内命中数 > 样本数；class 累加真的把无关项排除。
{
  const links = [1, 2, 3].map((n) => makeEl("a", {
    className: "title", text: `标题 ${n}`, attrs: { href: `/article/${n}` },
  }));
  const hot = makeEl("a", { className: "hot", text: "广告", attrs: { href: "/ad" } });
  const list = makeEl("ul", {
    className: "result-list",
    children: [
      ...links.map((link) => makeEl("li", { className: "item", children: [link] })),
      makeEl("li", { className: "ad", children: [hot] }),
    ],
  });
  const html = installDocument(makeEl("html", {
    children: [
      makeEl("head", { children: [makeEl("title", { text: "百度搜索" })] }),
      makeEl("body", { children: [makeEl("div", { id: "app", children: [list] })] }),
    ],
  }));
  const result = helpers.groupBuildSimilar(links[0], links[1]);
  check("1 同类列表项成组成功", result.ok, true);
  check("1 组 css 收敛到列表项标题（class 累加 + 短前缀）",
    result.css, "#app > ul.result-list > li > a.title");
  check("1 命中数是真实查询结果（3 个标题，排除广告项）", result.matchedCount, 3);
  check("1 回查 css 覆盖两个样本",
    helpers.groupBuildSimilar(links[0], links[1]).ok
      && selectBySelectorStub(documentStub, result.css).includes(links[0])
      && selectBySelectorStub(documentStub, result.css).includes(links[1]), true);
  check("1 捕获期诊断记录算法与命中数",
    [result.diagnostics.algorithm, result.diagnostics.matchedCount, result.diagnostics.sameShape],
    ["yingdao-v2", 3, true]);
  // ADR 0027 §B：组同时产出影刀 Selector.Path 口径的合并代表链（编辑器画层级/属性）
  check("1 组代表路径是完整祖先链，inCss 层重组出同一条 css",
    result.path.filter((entry) => entry.inCss).map((entry) => entry.tag),
    ["div", "ul", "li", "a"]);
  check("1 组代表路径末级保留 class 精确模式",
    [result.path[result.path.length - 1].compound,
      result.path[result.path.length - 1].usedClasses,
      result.path[result.path.length - 1].classModes],
    [true, ["title"], { title: "精确" }]);
  check("1 组代表路径截短后重排仍是同一条 css",
    result.path.filter((entry) => entry.inCss).length > 0
      && result.css === (() => {
        const picked = [];
        result.path.forEach((entry, index) => { if (entry.inCss) picked.push(index); });
        const last = result.path.length - 1;
        if (!picked.length || picked[picked.length - 1] !== last) picked.push(last);
        let out = "";
        let prev = null;
        for (const index of picked) {
          if (prev !== null) out += index === prev + 1 ? " > " : " ";
          const entry = result.path[index];
          if (!entry.compound) { out += entry.fragment; } else {
            out += entry.tag;
            if (entry.id) out += "#" + CSS.escape(entry.id);
            for (const name of entry.usedClasses || []) {
              out += (entry.classModes || {})[name] === "包含"
                ? `[class*="${name}"]` : "." + CSS.escape(name);
            }
          }
          prev = index;
        }
        return out;
      })(), true);
  // 文本不同不被当共同特征（useText=false）
  check("1 选择器不含文本谓词", /标题/.test(result.css), false);
  void html;
}

// ---------------------------------------------------------------- 用例 2：属性导致丢样本必须回滚
// 样本 B 有 data-id=2、样本 A 有 data-id=1：=2 丢 A、存在 [data-id] 也丢 A ⇒ 都不能被采用。
{
  const a = makeEl("a", { className: "title", attrs: { "data-id": "1" }, text: "A" });
  const b = makeEl("a", { className: "title", attrs: { "data-id": "2" }, text: "B" });
  const c = makeEl("a", { className: "title", attrs: { "data-id": "3" }, text: "C" });
  const extra = makeEl("a", { className: "hot", text: "hot" });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("ul", {
        children: [
          makeEl("li", { children: [a] }),
          makeEl("li", { children: [b] }),
          makeEl("li", { children: [c, extra] }),
        ],
      })],
    })],
  }));
  const result = helpers.groupBuildSimilar(a, b);
  check("2 丢样本属性回滚：成组仍成功且仅用共同 class", result.ok && result.css.endsWith("a.title"), true);
  check("2 选择器不含会导致丢样本的 data-id", /data-id/.test(result.css), false);
  check("2 命中 3 个同类链接", result.matchedCount, 3);
  check("2 诊断里没有记录被回滚的约束", result.diagnostics.constraints, ["a.title"]);
}

// ---------------------------------------------------------------- 用例 3：<a> 父节点修正
// 一个样本是 <a>、另一个是同类父卡片 <div>：标签不同 ⇒ <a> 换成父节点后同为 div。
{
  const linkA = makeEl("a", { text: "卡片一" });
  const cardA = makeEl("div", { className: "card", children: [linkA] });
  const cardB = makeEl("div", { className: "card", text: "卡片二" });
  const cardC = makeEl("div", { className: "card", text: "卡片三" });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("ul", {
        className: "cards",
        children: [
          makeEl("li", { children: [cardA] }),
          makeEl("li", { children: [cardB] }),
          makeEl("li", { children: [cardC] }),
        ],
      })],
    })],
  }));
  const result = helpers.groupBuildSimilar(linkA, cardB);
  check("3 <a> 父节点修正后成组", result.ok, true);
  const hits = result.ok ? selectBySelectorStub(documentStub, result.css) : [];
  check("3 修正后的目标是两个卡片 div（命中 3 个）",
    hits.length === 3 && hits.includes(cardA) && hits.includes(cardB), true);
  check("3 选择器落在卡片级而不是 a 级",
    !/(^| > )a(?=[.#[\]: ]|$)/.test(result.css), true);
}

// ---------------------------------------------------------------- 用例 4：不同标签且修正无效
{
  const a = makeEl("a", { className: "title", text: "链接" });
  const span = makeEl("span", { className: "title", text: "文本" });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [
        makeEl("div", { className: "row", children: [a] }),
        makeEl("div", { className: "row", children: [span] }),
      ],
    })],
  }));
  const result = helpers.groupBuildSimilar(a, span);
  check("4 不同标签且非 <a> 修正可解 ⇒ 拒绝成组",
    [result.ok, result.reason], [false, "not-similar"]);
  check("4 同一个样本不与自己成组",
    helpers.groupBuildSimilar(a, a).reason, "same-element");
}

// ---------------------------------------------------------------- 用例 5：样本深度不同
// 一个 a 直接在容器下、另一个在 wrapper 下：按公共祖先的后代 + 叶标签起手，真实查询仍覆盖两者。
{
  const direct = makeEl("a", { className: "link", text: "1" });
  const nested = makeEl("a", { className: "link", text: "2" });
  const other = makeEl("a", { className: "other", text: "3" });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", {
        id: "container",
        children: [direct, makeEl("div", { className: "wrap", children: [nested] }), other],
      })],
    })],
  }));
  const result = helpers.groupBuildSimilar(direct, nested);
  check("5 深度不同仍成组（后代模式）", result.ok && result.diagnostics.sameShape === false, true);
  check("5 选择器只保留共同叶特征", result.css, "#container a.link");
  check("5 命中 2 个共同链接（排除 other）", result.matchedCount, 2);
  // 深度不同的后代关系必须靠「中间层不参与」表达，否则 compose 会拼成 >
  check("5 组代表路径用不参与层表达后代关系",
    result.path.filter((entry) => entry.inCss).map((entry) => entry.tag),
    ["div", "a"]);
  check("5 中间祖先层保留在 path 里但不参与",
    result.path.some((entry) => entry.tag === "div" && !entry.inCss), true);
}

// ---------------------------------------------------------------- 用例 6：Shadow DOM 分段
{
  const shadowLinks = [1, 2, 3].map((n) => makeEl("a", {
    className: "item", text: `影子 ${n}`, attrs: { href: `/s/${n}` },
  }));
  const shadowExtra = makeEl("a", { className: "other", text: "影子广告" });
  const shadowUl = makeEl("ul", {
    className: "list",
    children: [
      ...shadowLinks.map((link) => makeEl("li", { children: [link] })),
      makeEl("li", { children: [shadowExtra] }),
    ],
  });
  const host = makeEl("div", { id: "host", shadow: [shadowUl] });
  installDocument(makeEl("html", {
    children: [makeEl("body", { children: [host] })],
  }));
  const result = helpers.groupBuildSimilar(shadowLinks[0], shadowLinks[1]);
  check("6 跨 shadow 成组成功且产出 shadow: 分段选择器",
    result.ok && result.css.startsWith("shadow:") && result.css.includes("::shadow"), true);
  check("6 shadow 命中数 3（跨 host 真查）", result.matchedCount, 3);
  check("6 shadow 选择器回查真的覆盖两个样本",
    result.ok
      && selectBySelectorStub(documentStub, result.css).includes(shadowLinks[0])
      && selectBySelectorStub(documentStub, result.css).includes(shadowLinks[1]), true);
  check("6 诊断标记 shadow", result.diagnostics.shadow, true);
  check("6 shadow 组不产代表路径（层级模型不表达 ::shadow，留在可编辑文本框）",
    result.path, null);
}

// ---------------------------------------------------------------- 用例 7：删除冗余节点（保留语义标签）
// 两个样本分属 root 下两个 pad 分支（公共祖先 root）；pad 是非语义中间层，
// 删掉后命中集与顺序不变 ⇒ 删；ul/li/a 是受保护语义标签 ⇒ 留。
{
  const linkA = makeEl("a", { className: "t", text: "条目 1" });
  const linkB = makeEl("a", { className: "t", text: "条目 2" });
  const extra = makeEl("a", { className: "hot", text: "广告" });
  const pad = (link) => makeEl("div", {
    className: "pad",
    children: [makeEl("ul", {
      className: "items",
      children: [makeEl("li", { children: [link] })],
    })],
  });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", {
        id: "root",
        children: [pad(linkA), pad(linkB), pad(extra)],
      })],
    })],
  }));
  const result = helpers.groupBuildSimilar(linkA, linkB);
  check("7 非语义冗余节点被删除（pad 不进选择器）",
    result.ok && !/pad/.test(result.css), true);
  check("7 受保护语义标签 ul/li/a 保留", result.css, "#root ul > li > a.t");
  check("7 诊断记录删除的节点", result.diagnostics.removed.includes("div"), true);
  check("7 删除后命中集仍为 2 个", result.matchedCount, 2);
}

// ---------------------------------------------------------------- 用例 8：公共祖先即样本本身
{
  const parent = makeEl("div", { id: "p", children: [makeEl("a", { className: "x", text: "1" })] });
  const child = parent.children[0];
  installDocument(makeEl("html", { children: [makeEl("body", { children: [parent] })] }));
  const result = helpers.groupBuildSimilar(parent, child);
  check("8 公共祖先就是样本之一 ⇒ 拒绝（不能退化成单点）",
    [result.ok, result.reason], [false, "not-similar"]);
}

// ---------------------------------------------------------------- 用例 9：content.js 捕获接线
// 纯函数正确不等于用户路径接上：arm 必须接住 msg.group、第二样本点击必须调用
// groupBuildSimilar、成功时回传 elementKind=group 且 selector 只留 css。
{
  const checks = [
    ["arm 读 msg.group", /pendingGroup = armed && msg\.group && typeof msg\.group === "object"/],
    ["启动查态读 reply.group", /pendingGroup = reply\.group && typeof reply\.group === "object"/],
    ["第二样本调用真实查询成组", /groupBuildSimilar\(first, el\)/],
    ["组描述符 elementKind=group", /elementKind: "group"/],
    ["组描述符 selector 带 css/candidates 与可选 path",
      /const groupSelector = \{ css: groupResult\.css, candidates: \[\] \}[\s\S]*groupSelector\.path = groupResult\.path/],
    ["首样本引用缓存", /if \(!pendingGroup\) lastCapturedEl = el/],
  ];
  for (const [label, pattern] of checks) {
    check(`9 接线：${label}`, pattern.test(source), true);
  }
}

// ---------------------------------------------------------------- 用例 10：通用属性进组 path
// 同类兄弟里混入一个没有 data-testid 的同 class 元素：普通属性 =值 收窄命中集后被采用，
// 代表路径必须在 attrs 里保留它，重排 css 仍带 [data-testid="row"]。
{
  const items = [1, 2, 3].map((n) => makeEl("a", {
    className: "title", attrs: { "data-testid": "row" }, text: `条 ${n}`,
  }));
  const decoy = makeEl("a", { className: "title", text: "干扰" });
  installDocument(makeEl("html", {
    children: [makeEl("body", { children: [makeEl("ul", {
      className: "list",
      children: [...items, decoy].map((link) => makeEl("li", { children: [link] })),
    })] })],
  }));
  const result = helpers.groupBuildSimilar(items[0], items[1]);
  check("10 普通属性进入组选择器",
    result.ok && result.css.includes('a[data-testid="row"]'), true);
  const leaf = result.path && result.path[result.path.length - 1];
  check("10 代表路径末级保留通用属性",
    leaf && leaf.attrs, [{ name: "data-testid", value: "row", op: "=" }]);
  check("10 命中数排除无属性干扰项", result.matchedCount, 3);
}

// ---------------------------------------------------------------- 用例 11：动态属性值一律不进组（跨页失配）
// 同页两样本上恰好相同的属性值不等于稳定：JSON 埋点 / 时间戳 / 会话 id / 递增序号 /
// 哈希 / 中文文本，跨页都会变。统一过影刀 isStableValue（按 -/_ 切分后每段须全字母），
// 任何含数字/符号/中文的值都不采纳。干扰项故意不带该属性，令「加它能减少命中」成立
// ——否则负向注入删掉判据时打不中（假绿）。
const volatileCases = [
  ["11a 百度埋点 JSON", '{"temp_type":"text","tplname":"www_index"}'],
  ["11b 时间戳", "1737000000000"],
  ["11c 会话 id", "sess-a3f9b2"],
  ["11d 递增序号", "item12"],
  ["11e 哈希串", "d41d8cd98f"],
  ["11f 中文动态值", "搜索结果"],
];
for (const [label, value] of volatileCases) {
  const itemOf = (text, withAttr) => makeEl("h3", {
    attrs: withAttr ? { "data-dyn": value } : {},
    children: [makeEl("a", {
      children: [makeEl("span", { children: [makeEl("span", { text })] })],
    })],
  });
  const items = [itemOf("结果一", true), itemOf("结果二", true), itemOf("结果三", true), itemOf("无属性标题", false)];
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: items })],
    })],
  }));
  const result = helpers.groupBuildSimilar(items[0], items[1]);
  check(`${label} 成组成功`, result.ok, true);
  check(`${label} 动态值不进组选择器`, /data-dyn/.test(result.css), false);
  check(`${label} 跨页稳定：结构匹配全部 4 个标题`, result.matchedCount, 4);
  check(`${label} 诊断约束不含动态属性`,
    result.diagnostics.constraints.some((item) => item.includes("data-dyn")), false);
}
// 稳定字母值仍可进组（用例 10 的 data-testid="row" 已覆盖）——确认判据不是「一律不收属性」。
// 这里再钉一条：带连字符的全字母值同样视为稳定（影刀按 -/_ 切分）。
{
  const items = [1, 2, 3].map((n) => makeEl("h3", {
    attrs: { "data-kind": "search-result" },
    children: [makeEl("a", { children: [makeEl("span", { children: [makeEl("span", { text: `条 ${n}` })] })] })],
  }));
  const decoy = makeEl("h3", {
    children: [makeEl("a", { children: [makeEl("span", { children: [makeEl("span", { text: "干扰" })] })] })],
  });
  installDocument(makeEl("html", {
    children: [makeEl("body", { children: [makeEl("div", { id: "content_left", children: [...items, decoy] })] })],
  }));
  const result = helpers.groupBuildSimilar(items[0], items[1]);
  check("11g 稳定字母值（带连字符）仍进组", /data-kind="search-result"/.test(result.css), true);
}

// ---------------------------------------------------------------- 用例 12：跨模板标题（a vs span）
// 同一搜索结果页混排不同卡片模板：模板 A 的标题是 h3.c-title > a（点中 <a>），
// 模板 B 的标题是 h3.cosc-title > a > span > span（点中文本 <span>）。两者标签/深度
// 都不同，但都落在各自结果标题的 h3 内 ⇒ 归一打标题层，由真实查询命中全部结果标题，
// 不能退回成宽泛的 #content_left a / span（会把正文链接/摘要也收进组）。
{
  const directTitle = makeEl("h3", {
    className: "c-title",
    children: [makeEl("a", { className: "title-link", text: "模板 A 标题" })],
  });
  const richTitle = makeEl("h3", {
    className: "cosc-title",
    children: [makeEl("a", {
      className: "cosc-title-a",
      children: [makeEl("span", {
        className: "cosc-title-slot",
        children: [makeEl("span", { className: "cos-line-clamp-1", text: "模板 B 标题" })],
      })],
    })],
  });
  const cardA = makeEl("div", {
    className: "result",
    children: [makeEl("div", {
      className: "bk_polysemy",
      children: [directTitle, makeEl("span", { className: "summary", text: "摘要 A" })],
    })],
  });
  const cardB = makeEl("div", {
    className: "result",
    children: [makeEl("div", {
      className: "cosc-card",
      children: [makeEl("div", {
        className: "title-wrapper",
        children: [makeEl("div", { className: "title-box", children: [richTitle] })],
      }), makeEl("span", { className: "summary", text: "摘要 B" })],
    })],
  });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", {
        id: "content_left",
        children: [cardA, cardB],
      })],
    })],
  }));
  const sampleA = directTitle.children[0];
  const sampleB = richTitle.children[0].children[0].children[0];
  const result = helpers.groupBuildSimilar(sampleA, sampleB);
  check("12 跨模板标题（a vs span）归一到标题层后成组", result.ok, true);
  check("12 组选择器落在 h3 标题层", result.css, "#content_left h3");
  check("12 命中 2 个标题（不收摘要里的 span/a）", result.matchedCount, 2);
}

// ---------------------------------------------------------------- 用例 13：跨层重叠（首样本 h1、次样本外层 div）
// 结果卡片是 div > div > h1；两次点击稍有偏移，首样本点中 h1，次样本点中包裹它的 div。
// 以首样本层级为准归一到另一张卡片的 h1，再走真实查询，生成标题组而不是拒绝。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [makeEl("div", {
      className: "inner",
      children: [
        makeEl("h1", { className: "title", text: `标题 ${n}` }),
        makeEl("span", { className: "summary", text: `摘要 ${n}` }),
      ],
    })],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  // 干扰卡片：标题也是 h1 但没有 title class，用来验证 class 约束真的收窄命中集
  const cardC = makeEl("div", {
    className: "card",
    children: [makeEl("div", {
      className: "inner",
      children: [makeEl("h1", { text: "其他标题" })],
    })],
  });
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB, cardC] })],
    })],
  }));
  const h1A = cardA.children[0].children[0];
  const result = helpers.groupBuildSimilar(h1A, cardB);
  check("13 首样本 h1 + 次样本外层 div：按首样本层级归一后成组", result.ok, true);
  check("13 选择器落在 h1 标题层", result.css, "#content_left h1.title");
  check("13 命中 2 个标题、不收摘要与干扰卡片", result.matchedCount, 2);
  check("13 诊断样本标签已对齐为 h1/h1", result.diagnostics ? result.diagnostics.sampleTags : null, ["h1", "h1"]);
}

// ---------------------------------------------------------------- 用例 14：跨层重叠反向（首样本卡片 div、次样本 h1）
// 首样本是卡片外层 div、次样本偏移点中卡片内 h1：保持首样本层级，把 h1 对齐回其外层卡片。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [makeEl("div", {
      className: "inner",
      children: [makeEl("h1", { className: "title", text: `标题 ${n}` })],
    })],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB] })],
    })],
  }));
  const h1B = cardB.children[0].children[0];
  const result = helpers.groupBuildSimilar(cardA, h1B);
  check("14 首样本外层 div + 次样本 h1：按首样本层级归一后成组", result.ok, true);
  const hits = result.ok ? selectBySelectorStub(documentStub, result.css) : [];
  check("14 命中两张卡片本身（不落到内层 div）",
    hits.length === 2 && hits.includes(cardA) && hits.includes(cardB), true);
  check("14 诊断样本标签已对齐为 div/div", result.diagnostics ? result.diagnostics.sampleTags : null, ["div", "div"]);
}

// ---------------------------------------------------------------- 用例 15：同一卡片内嵌套同实例仍拒绝
// 首样本 h1 与次样本就是它自己的外层 div（公共祖先即样本之一）：不是重复单元，不能成组。
// 同标签的 div 套 div 同理保持 nested-sample 拒绝。
{
  const card = makeEl("div", {
    className: "card",
    children: [makeEl("div", { className: "inner", children: [makeEl("h1", { text: "标题" })] })],
  });
  installDocument(makeEl("html", { children: [makeEl("body", { children: [card] })] }));
  const h1 = card.children[0].children[0];
  const crossTag = helpers.groupBuildSimilar(h1, card);
  check("15 同一卡片内 h1 与其外层 div 仍拒绝",
    [crossTag.ok, crossTag.reason], [false, "not-similar"]);
  const sameTag = helpers.groupBuildSimilar(card, card.children[0]);
  check("15 同一卡片内 div 套 div 仍判嵌套样本",
    [sameTag.ok, sameTag.reason], [false, "nested-sample"]);
}

// ---------------------------------------------------------------- 用例 16：同标签跨层（卡片 div vs 内层 div）
// 两个样本都是 div，但一个在卡片外层、一个在卡片内层：按首样本层级对齐到两张卡片，
// 不能退化成 #content_left div 把内层 wrapper 也收进组。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [makeEl("div", {
      className: "inner",
      children: [makeEl("h1", { className: "title", text: `标题 ${n}` })],
    })],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB] })],
    })],
  }));
  const innerB = cardB.children[0];
  const result = helpers.groupBuildSimilar(cardA, innerB);
  check("16 同标签跨层按首样本层级对齐", result.ok, true);
  const hits = result.ok ? selectBySelectorStub(documentStub, result.css) : [];
  check("16 只命中两张卡片（不把内层 div 收进组）",
    hits.length === 2 && hits.includes(cardA) && hits.includes(cardB), true);
  const reversed = helpers.groupBuildSimilar(cardA.children[0], cardB);
  check("16 反向（首样本内层 div）保持内层层级", reversed.ok, true);
  const revHits = reversed.ok ? selectBySelectorStub(documentStub, reversed.css) : [];
  check("16 反向命中两个内层 div",
    revHits.length === 2
      && revHits.includes(cardA.children[0]) && revHits.includes(cardB.children[0]), true);
}

// ---------------------------------------------------------------- 用例 17：同/跨卡片不同区块（标题 vs 摘要）不误配
// 卡片里 div.title 与 div.summary 同为 div、同深度但类名互不相干：选标题区块与摘要区块
// 不能当相似元素成组（否则会把卡片钉成 nth-of-type(1) 收两个区块，或退化成宽泛 div）。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [
      makeEl("div", {
        className: "title",
        children: [
          makeEl("h1", { className: "t", text: `标题 ${n}` }),
          makeEl("a", { className: "hit", attrs: { href: `/l/${n}` } }),
        ],
      }),
      makeEl("div", {
        className: "summary",
        children: [makeEl("p", { children: [makeEl("span", { className: "sum", text: `摘要 ${n}` })] })],
      }),
    ],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB] })],
    })],
  }));
  const titleA = cardA.children[0];
  const titleB = cardB.children[0];
  const summaryA = cardA.children[1];
  const summaryB = cardB.children[1];
  const spanB = summaryB.children[0].children[0];
  const pB = summaryB.children[0];
  const sameCard = helpers.groupBuildSimilar(titleA, summaryA);
  check("17a 同卡片标题区块 vs 摘要区块拒绝",
    [sameCard.ok, sameCard.reason], [false, "not-similar"]);
  const crossSameTag = helpers.groupBuildSimilar(titleA, summaryB);
  check("17b 跨卡片标题 div vs 摘要 div 拒绝",
    [crossSameTag.ok, crossSameTag.reason], [false, "not-similar"]);
  const crossSpan = helpers.groupBuildSimilar(titleA, spanB);
  check("17c 跨卡片标题 div vs 摘要 span 拒绝（不误对齐到摘要容器）",
    [crossSpan.ok, crossSpan.reason], [false, "not-similar"]);
  const crossP = helpers.groupBuildSimilar(titleA, pB);
  check("17d 跨卡片标题 div vs 摘要 p 拒绝",
    [crossP.ok, crossP.reason], [false, "not-similar"]);
  void titleB;
}

// ---------------------------------------------------------------- 用例 18：多候选按区域兼容收窄
// 首样本是标题区块 div.title，次样本偏移点中另一张卡片外层 div（内含 title/summary 两个
// 同标签子 div）：候选不唯一时按类名兼容只留 title，落到标题区块组而不是宽泛 div。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [
      makeEl("div", { className: "title", children: [makeEl("h1", { className: "t", text: `标题 ${n}` })] }),
      makeEl("div", { className: "summary", children: [makeEl("p", { text: `摘要 ${n}` })] }),
    ],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB] })],
    })],
  }));
  const titleA = cardA.children[0];
  const titleB = cardB.children[0];
  const result = helpers.groupBuildSimilar(titleA, cardB);
  check("18 多候选按区域兼容收窄后成组", result.ok, true);
  check("18 选择器落在标题区块", result.css, "#content_left div.title");
  const hits = result.ok ? selectBySelectorStub(documentStub, result.css) : [];
  check("18 命中两个标题区块、不含摘要区块",
    hits.length === 2 && hits.includes(titleA) && hits.includes(titleB), true);
}

// ---------------------------------------------------------------- 用例 19：覆盖锚点（整块标题上盖 <a>）
// 标题容器 div.title 里同时有 h1 与覆盖整块区域的 a.hit（兄弟节点）：鼠标偏移会点到
// a.hit。两样本都在标题区域时，<a> 换父节点后再结构对应归一，落到标题层而不是拒绝。
{
  const makeCard = (n) => makeEl("div", {
    className: "card",
    children: [
      makeEl("div", {
        className: "title",
        children: [
          makeEl("h1", { className: "t", text: `标题 ${n}` }),
          makeEl("a", { className: "hit", attrs: { href: `/l/${n}` } }),
        ],
      }),
      makeEl("div", {
        className: "summary",
        children: [makeEl("p", { children: [makeEl("span", { className: "sum", text: `摘要 ${n}` })] })],
      }),
    ],
  });
  const cardA = makeCard(1);
  const cardB = makeCard(2);
  installDocument(makeEl("html", {
    children: [makeEl("body", {
      children: [makeEl("div", { id: "content_left", children: [cardA, cardB] })],
    })],
  }));
  const h1A = cardA.children[0].children[0];
  const h1B = cardB.children[0].children[0];
  const hitA = cardA.children[0].children[1];
  const hitB = cardB.children[0].children[1];
  const spanB = cardB.children[1].children[0].children[0];
  const forward = helpers.groupBuildSimilar(h1A, hitB);
  check("19a 首样本 h1 + 次样本覆盖锚点：归一到标题层成组",
    [forward.ok, forward.css, forward.matchedCount], [true, "#content_left h1", 2]);
  const backward = helpers.groupBuildSimilar(hitA, h1B);
  check("19b 首样本覆盖锚点 + 次样本 h1：按首样本父层落到标题区块",
    [backward.ok, backward.css, backward.matchedCount], [true, "#content_left div.title", 2]);
  const sameCard = helpers.groupBuildSimilar(h1A, hitA);
  check("19c 同一卡片的 h1 与其覆盖锚点仍拒绝",
    [sameCard.ok, sameCard.reason], [false, "not-similar"]);
  const wrongRegion = helpers.groupBuildSimilar(h1A, spanB);
  check("19d 摘要 span 不会借覆盖锚点规则被误对齐",
    [wrongRegion.ok, wrongRegion.reason], [false, "not-similar"]);
}

console.log(failed ? `\n${failed} 项失败` : "\n全部通过");
process.exit(failed ? 1 : 0);
