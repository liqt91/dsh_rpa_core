// 执行横幅「真实运行元数据」判据（S3 接线）。
// 从 background.js 按锚点切出纯函数区求值：只收白名单字段、限长、剥控制字符、
// 拒绝 URL/密钥样片段；opMeta 只按 tabId 定向，不进前台页。
// 用法：node scripts/check_operation_meta.mjs
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "..", "extension", "background.js"), "utf8");

try {
  new Function(source);
} catch (err) {
  console.error(`FAIL: background.js 语法错误 → ${err.message}`);
  process.exit(1);
}

const START = "// [operation-meta:start]";
const END = "// [operation-meta:end]";
const start = source.indexOf(START);
const end = source.indexOf(END);
if (start < 0 || end < 0 || end <= start) {
  console.error(`FAIL: 未能定位元数据纯函数区（锚点 ${START} / ${END}）`);
  process.exit(1);
}
const slice = source.slice(start, end);
const {
  sanitizeOperationMeta,
  operationMetaText,
  OPERATION_META_FIELDS,
} = new Function(
  `${slice}\nreturn { sanitizeOperationMeta, operationMetaText, OPERATION_META_FIELDS };`,
)();

let failed = 0;
const check = (label, actual, expected) => {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) {
    failed += 1;
    console.error(`FAIL | ${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  } else {
    console.log(`PASS | ${label}`);
  }
};

// 白名单四字段：中文流程/节点/元素名 + session 都能进横幅，按固定顺序展示。
check("白名单四字段按序拼接",
  operationMetaText({ flow: "小红书采集", node: "展开正文", element: "帖子列表", session: "run-42" }),
  "流程:小红书采集 · 节点:展开正文 · 元素:帖子列表 · 会话:run-42");

check("非白名单字段被忽略",
  sanitizeOperationMeta({ flow: "正常流程", url: "https://x/?token=abc", debug: "leak" }),
  { flow: "正常流程" });

check("URL 片段被拒（防 query/密钥泄漏）",
  sanitizeOperationMeta({ flow: "https://x.com/a?token=abc", node: "节点" }),
  { node: "节点" });

check("密钥赋值样片段被拒",
  sanitizeOperationMeta({ flow: "api_key=secret123", node: "正常节点" }),
  { node: "正常节点" });

check("bearer 样片段被拒",
  sanitizeOperationMeta({ element: "Bearer abc.def" }), {});

check("控制字符被剥除（防横幅注入换行）",
  sanitizeOperationMeta({ node: "节点\nA\tB" }).node, "节点AB");

check("超长值截断到 40",
  sanitizeOperationMeta({ flow: "x".repeat(100) }).flow.length, 40);

check("数字值可进（如 tabId）", sanitizeOperationMeta({ session: 12345 }).session, "12345");

check("空/非对象元数据返回空串", operationMetaText(null), "");

check("字段顺序固定 flow→node→element→session",
  operationMetaText({ session: "s", element: "元素", node: "节点", flow: "流程" }),
  "流程:流程 · 节点:节点 · 元素:元素 · 会话:s");

// 纯函数区内不得引用外部全局（切片独立求值）。
check("纯函数区不引用 chrome/window/document/OPERATION_LABELS",
  /\b(chrome|window|document|OPERATION_LABELS|OPERATION_COUNTS)\b/.test(
    source.slice(source.indexOf("// [operation-meta:start]"), source.indexOf("// [operation-meta:end]"))
  ), false);

if (failed) {
  console.error(`\n操作横幅元数据判据失败：${failed} 项`);
  process.exit(1);
}