// 校验 domOp 按 matchIndex 取命中项（ADR 0026 S4，影刀元素对象定位）。
// 从 background.js 切片「matchIndex 声明 → matchedCount」那段，用桩 list 真跑：
// 默认取第 0 个、指定 index 取对应项、越界返回 null（不回退第 0 个）。
// 用法：node scripts/check_match_index.mjs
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

const START = "const matchIndex = Number((args && args.matchIndex) || 0);";
const END = "if (!el || matchedCount === 0) return { matchedCount: 0, result: null };";
const start = source.indexOf(START);
const end = source.indexOf(END, start);
if (start < 0 || end < 0) {
  console.error(`FAIL: 未能定位 matchIndex 切片（锚点 ${START}）`);
  process.exit(1);
}
const slice = source.slice(start, end + END.length);

// 求值：把 list 作为自由变量注入，返回 el / matchedCount。
// 命中时返回 {el, matchedCount}；越界/空集时源码里的 early return 直接返回
// { matchedCount: 0, result: null }——这正是"未命中"语义，保留它。
const pick = new Function("list", "args", `${slice}\nreturn { el, matchedCount };`);

let failed = 0;
const check = (label, got, expected) => {
  const ok = JSON.stringify(got) === JSON.stringify(expected);
  if (!ok) {
    failed += 1;
    console.error(`FAIL | ${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(got)}`);
  } else {
    console.log(`PASS | ${label}`);
  }
};

const list = ["a", "b", "c"];
check("默认（无 matchIndex）取第 0 项", pick(list, {}), { el: "a", matchedCount: 3 });
check("matchIndex=1 取第 1 项", pick(list, { matchIndex: 1 }), { el: "b", matchedCount: 3 });
check("matchIndex=2 取最后一项", pick(list, { matchIndex: 2 }), { el: "c", matchedCount: 3 });
// 越界/负数/空集：早退返回未命中信封（result:null），绝不带出 el=a 回退
check("matchIndex 越界未命中（不回退第 0 项）",
  pick(list, { matchIndex: 9 }), { matchedCount: 0, result: null });
check("matchIndex 负数未命中",
  pick(list, { matchIndex: -1 }), { matchedCount: 0, result: null });
check("空命中集未命中",
  pick([], { matchIndex: 0 }), { matchedCount: 0, result: null });

console.log(failed ? `\n${failed} 项失败` : "\n全部通过");
process.exit(failed ? 1 : 0);
