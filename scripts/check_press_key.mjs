// browser.pressKey 的扩展侧语义：切出 domOp 的 pressKey 分支真跑，
// 验证 keydown/keyup 链、Escape 键码、document/body 双派发与 selector 模式。
import fs from "node:fs"
import vm from "node:vm"
import path from "node:path"

const ROOT = path.resolve(import.meta.dirname, "..")
const source = fs.readFileSync(path.join(ROOT, "extension", "background.js"), "utf8")
const start = source.indexOf('  if (method === "pressKey") {')
const end = source.indexOf('  if (method === "getScrollPosition") {')
if (start < 0 || end < 0 || end <= start) {
  console.error("FAIL: 未能从 background.js 定位 pressKey 分支切片")
  process.exit(1)
}
const slice = source.slice(start, end)

let events = []
function el(name) {
  return {
    name,
    dispatchEvent(event) { events.push(`${name}:${event.type}:${event.key}:${event.keyCode}`); return true },
  }
}
const doc = el("document")
const body = el("body")
const target = el("button")
doc.body = body

let failed = 0
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want)
  if (!ok) failed += 1
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : ` — got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`}`)
}
function run(args, selector = "") {
  events = []
  const sandbox = {
    args, selector, method: "pressKey",
    query: () => (selector ? [target] : []),
    document: doc,
    String, Object,
  }
  vm.createContext(sandbox)
  const fire = (node, type, init) => {
    node.dispatchEvent({ type, key: init.key, keyCode: init.keyCode })
  }
  sandbox.fire = fire
  vm.runInContext(`__out = (function(){\n${slice}\n})();`, sandbox)
  return sandbox.__out
}

const out = run({ keys: "Escape" })
check("缺省 keys=Escape", events[0], "document:keydown:Escape:27")
check("keydown 与 keyup 成对", events[1], "document:keyup:Escape:27")
check("document 与 body 双派发", events.slice(2, 4), ["body:keydown:Escape:27", "body:keyup:Escape:27"])
check("缺省派发两个目标", out.matchedCount, 2)

run({ keys: "enter" })
check("键名大小写归一", events[0], "document:keydown:Enter:13")

run({ keys: "Escape" }, "#close")
check("selector 模式只派发给目标", events.map((e) => e.split(":")[0]), ["button", "button"])

if (failed) {
  console.log(`\n${failed} 项失败`)
  process.exit(1)
}
console.log("\n全部通过")
