// browser.queryAll 的属性读取语义：切出 background.js 的 queryAll 分支真跑，
// 不是「源码里写了 attributeName」这种代理指标。
// 文本模式是旧行为，必须保持一致；属性模式才是本次新增。
import fs from "node:fs"
import vm from "node:vm"
import path from "node:path"

const ROOT = path.resolve(import.meta.dirname, "..")
const source = fs.readFileSync(path.join(ROOT, "extension", "background.js"), "utf8")
const start = source.indexOf('  if (method === "queryAll") {')
const end = source.indexOf('  if (method === "getScrollPosition") {')
if (start < 0 || end < 0 || end <= start) {
  console.error("FAIL: 未能从 background.js 定位 queryAll 分支切片")
  process.exit(1)
}
const slice = source.slice(start, end)

function el(attrs, text) {
  return {
    attrs, text,
    get innerText() { return this.text },
    getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null },
  }
}
const nodes = [
  el({ href: "/explore/abc", title: "标题甲" }, "甲"),
  el({ href: "/explore/def" }, "乙"),
  el({ title: "无链接" }, "丙"),
]
const query = () => nodes

let failed = 0
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want)
  if (!ok) failed += 1
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`)
}

function run(args, selector = "a") {
  const sandbox = { query, selector, args, method: "queryAll", String, Object }
  vm.createContext(sandbox)
  vm.runInContext(`__out = (function(){\n${slice}\n})();`, sandbox)
  return sandbox.__out
}

check("缺省仍读文本（旧行为不变）",
  run({}).result, ["甲", "乙", "丙"])
check("attributeName=href 读属性值",
  run({ attributeName: "href" }).result, ["/explore/abc", "/explore/def", ""])
check("matchedCount 与列表长度一致",
  run({ attributeName: "href" }).matchedCount, 3)
check("空字符串属性名回落到文本模式",
  run({ attributeName: "" }).result, ["甲", "乙", "丙"])
check("args 缺失不抛错",
  run(undefined).result, ["甲", "乙", "丙"])

if (failed) {
  console.log(`\n${failed} 项失败`)
  process.exit(1)
}
console.log("\n全部通过")
