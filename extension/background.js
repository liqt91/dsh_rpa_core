// rpa_core 扩展 background service worker（MV3，零构建）
//
// 两条通道，均经 **Native Messaging 长连接**（ADR 0015）：
//   ① 捕获通道：host 推送 capture_arm/capture_disarm → 广播到全部标签页；
//      content script 的捕获结果经 port 回传 host。
//   ② 执行通道（一等公民）：host 推送 command → 本地执行（tabs/scripting/cookies）
//      → result 经 port 回传。
//
// host 名 `com.rpa_core.ext_bridge`，由浏览器按需拉起（无 8765 常驻服务、无 HTTP 轮询）。
// 权限：默认「整个浏览器」（全部窗口/标签页/Cookie）；可用 chrome.storage.local 的
//      rpaExecPermission 收窄为 {mode:"tabs",tabIds:[...]} 或 {mode:"origins",allow:[...]}。
const HOST_NAME = "com.rpa_core.ext_bridge";
// 构建标识：与 manifest.json 的 version 保持一致（契约测试钉三方相等）。
// **Load unpacked 的扩展不会因源码文件更新而自动重载**——浏览器里跑的永远是加载那一刻的
// 快照（2026-09-29 真机排障：仓库已修好「已开网页无红框」，但浏览器还跑着旧 background，
// 表现成「修复无效」）。把标识随 ack/进度/结果回传，host 侧对账即可判「扩展过期」，
// 不用再靠症状猜。
const EXT_BUILD = "0.18.0";
const RECONNECT_MS = 3000;      // 断开后的重连退避
const ALARM_NAME = "rpa-bridge-reconnect";  // SW 被回收时的兜底拉起（MV3 alarm 最小 30s）
const PERMISSION_KEY = "rpaExecPermission";
const INSTANCE_KEY = "rpaInstanceId";

let port = null;
let connecting = false;
let cachedInstanceId = "";
let cachedFocusedAt = 0;
let lastBridgeError = "";
let captureSessionId = null;
// 相似元素组第二样本（ADR 0026）：arm 时由 host 下发首样本定位信息，随广播送到
// content script；撤防即清。仅内存（同一次捕获会话内有效，SW 重启重 arm 会补发）。
let captureGroup = null;
// 捕获激活态：旧 HTTP 模型每 5s 重复广播，新页面/新标签页自然被 arm；改为推送后
// 必须自己维持该语义（content script 启动时查询 + 页面加载完成时补发）。
const CAPTURE_ARMED_KEY = "rpaCaptureArmed";

async function setCaptureArmed(armed) {
  try {
    await chrome.storage.session.set({ [CAPTURE_ARMED_KEY]: !!armed });
  } catch { /* session storage 不可用：退化为仅内存 */ }
}

async function isCaptureArmed() {
  try {
    const data = await chrome.storage.session.get(CAPTURE_ARMED_KEY);
    return !!data[CAPTURE_ARMED_KEY];
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------- 宿主身份
// 扩展装在哪个浏览器里，执行通道就用哪个浏览器（扩展通道没有"启动浏览器"概念）。
// 宿主身份随 hello 上报 host，供「打开网页」校验执行宿主。
function detectHostBrowser() {
  const ua = navigator.userAgent || "";
  // 顺序敏感：Edge/Opera/Brave 的 UA 里都含 "Chrome/"，必须先判壳
  if (/Edg\//.test(ua) || /EdgA\//.test(ua)) return "msedge";
  if (/OPR\//.test(ua) || /Opera/.test(ua)) return "opera";
  if (/Brave/.test(ua)) return "brave";
  if (/Vivaldi/.test(ua)) return "vivaldi";
  if (/Firefox\//.test(ua)) return "firefox";
  if (/Chrome\//.test(ua)) return "chrome";
  if (/Safari\//.test(ua)) return "safari";
  return "unknown";
}

function hostInfo() {
  let extVersion = "";
  try {
    extVersion = (chrome.runtime.getManifest && chrome.runtime.getManifest().version) || "";
  } catch { /* 极端情况拿不到 manifest，置空 */ }
  return {
    browser: detectHostBrowser(),
    instanceId: cachedInstanceId || "",
    // 浏览器内核版本（如 Chromium/xxx），仅诊断用
    version: navigator.userAgentData && navigator.userAgentData.brands
      ? (navigator.userAgentData.brands.find((b) => /Chromium/.test(b.brand)) || {}).version || ""
      : "",
    // 插件自身版本（manifest.json 的 version），用于判断是否最新
    extVersion,
    platform: navigator.platform || "",
    userAgent: navigator.userAgent || "",
  };
}

// 持久 per-profile 实例 id：同一 profile 的多个窗口/页签（同一 storage）共用同一 id，
// 不同用户数据目录各自生成 —— 正好区分"同浏览器不同实例"（多 profile）。
async function ensureInstanceId() {
  if (cachedInstanceId) return cachedInstanceId;
  try {
    const stored = (await chrome.storage.local.get(INSTANCE_KEY)).rpaInstanceId;
    if (typeof stored === "string" && stored) {
      cachedInstanceId = stored;
    } else {
      cachedInstanceId = (crypto.randomUUID && crypto.randomUUID()) || String(Date.now());
      await chrome.storage.local.set({ [INSTANCE_KEY]: cachedInstanceId });
    }
  } catch {
    // storage 不可用（极端）：退回运行时随机 id，实例区分退化为"当轮运行时"
    cachedInstanceId = (crypto.randomUUID && crypto.randomUUID()) || String(Date.now());
  }
  return cachedInstanceId;
}

// 最近一次检测到宿主浏览器窗口处于前台聚焦的时刻（wall clock ms）。
// 仅内存缓存（SW 回收会丢，属可接受近似）；`focused` 与影刀「焦点优先→最后失去焦点」路由对应。
async function focusedState() {
  let focused = false;
  try {
    const win = await chrome.windows.getLastFocused();
    focused = !!win.focused;
  } catch { focused = false; }   // 无窗口/API 不可用统一按无焦点处理
  if (focused) cachedFocusedAt = Date.now();
  return { focused, focusedAt: cachedFocusedAt };
}

// ---------------------------------------------------------------- 连接（串行化）
// S0 实测：并发调用 connectNative 会拉起多个 host 进程，必须用 connecting 标志串行化。
async function connect() {
  if (port || connecting) return;
  connecting = true;
  try {
    const instanceId = await ensureInstanceId();
    if (port) return;
    try {
      port = chrome.runtime.connectNative(HOST_NAME);
    } catch (err) {
      port = null;
      lastBridgeError = String(err);
      scheduleReconnect();
      return;
    }
    port.onMessage.addListener(onHostMessage);
    port.onDisconnect.addListener(() => {
      lastBridgeError = chrome.runtime.lastError ? chrome.runtime.lastError.message : "";
      port = null;
      // host 断开 ⇒ 捕获会话必然已经结束（会话由 host 单方发起）。**必须自行撤防**：
      // 推送模型没有心跳，capture_disarm 只能由 host 下发，通道一断就再也送不出去了
      // ——页面会永久停在「捕获态」：红框跟着鼠标走，而怎么点都捕获不到
      // （M42 维护者报障「捕获元素后网页上红框还在」）。arm 状态同理要落盘置假，
      // 否则之后新开的页面查态会查到一个永远为真的 armed。
      disarmCapture();
      scheduleReconnect();
    });
    lastBridgeError = "";
    const focus = await focusedState();
    post({
      type: "hello",
      browser: detectHostBrowser(),
      instanceId,
      extVersion: hostInfo().extVersion,
      version: hostInfo().version,
      platform: navigator.platform || "",
      userAgent: navigator.userAgent || "",
      focused: focus.focused,
      focusedAt: focus.focusedAt,
    });
  } finally {
    connecting = false;
  }
}

function scheduleReconnect() {
  setTimeout(connect, RECONNECT_MS);
}

function post(payload) {
  if (!port) return false;
  try {
    port.postMessage(payload);
    return true;
  } catch (err) {
    lastBridgeError = String(err);
    return false;
  }
}

// ---------------------------------------------------------------- host → 扩展
function onHostMessage(msg) {
  if (!msg || typeof msg.type !== "string") return;
  switch (msg.type) {
    case "ready":
      // host 已绑定本地端点（诊断用；身份由 hello 上报）
      break;
    case "command":
      runCommand(msg);
      break;
    case "capture_arm":
      captureSessionId = msg.sessionId || null;
      captureGroup = msg.group && typeof msg.group === "object" ? msg.group : null;
      // **先落盘捕获态再广播**：补注入的脚本启动时会查 storage.session 拿当前态，
      // 先广播后落盘会让它在窗口期内读到 false——arm 在这一页丢失，用户侧又是
      // 「已经打开的网页上不生效」。
      setCaptureArmed(true).then(() => {
        if (captureSessionId !== null) broadcast(true);
      });
      // ack：让发起方确认 arm 已到达扩展（诊断用，host 会广播给客户端）；
      // extBuild 供 host 对账「浏览器里跑的扩展是不是当前构建」
      post({ type: "capture_armed", sessionId: captureSessionId, extBuild: EXT_BUILD });
      break;
    case "capture_disarm":
      disarmCapture();
      post({ type: "capture_disarmed", sessionId: null });
      break;
    case "capture_verify":
      // 活体校验（M47）：独立于捕获会话的按需请求——host 的校验通道只等
      // capture_verify_result（按 requestId 配对），与本会话的 arm/disarm 互不干扰。
      runVerify(msg);
      break;
    case "cancel":
      // 宿主已按超时返回调用方；迟到结果会被 host 丢弃，这里无需额外处理
      break;
    case "ping":
      post({ type: "pong", seq: msg.seq });
      break;
    default:
      break;
  }
}

// ---------------------------------------------------------------- 捕获通道
// content script 启动时查询当前捕获态（新页面/新标签页无需等下一轮广播）。
// 返回是否送达——失败有两种成因，**都不该被静默吞掉**：① 受保护页面（chrome:// 等）
// 本来就没有脚本，无需处理；② **扩展装载/重载之前就已打开的标签页**，它要么没有脚本、
// 要么只剩一个与扩展断链的僵尸脚本（见 content.js 的接管守卫），必须补注入才能让这一页
// 可用（M42 维护者报障「不会在已经打开的网页上生效」）。
async function armTab(tabId, armed, group = null) {
  try {
    const message = { type: "rpa-capture-arm", armed };
    if (group) message.group = group;
    await chrome.tabs.sendMessage(tabId, message);
    return true;
  } catch {
    return false;
  }
}

// 补注入 content script。声明式 content_scripts **只在页面加载时**注入，所以对
// 「已经打开的标签页」而言这是唯一手段。幂等由 content.js 的实例守卫保证：活实例被拦下，
// 僵尸实例先被拆干净再接管。
async function ensureContentScript(tab) {
  if (!tab || tab.id == null) return false;
  if (!/^(https?|file):\/\//i.test(tab.url || "")) return false;   // 受保护页面注入必失败
  try {
    await chrome.scripting.executeScript({
      target: { tabId: tab.id, allFrames: false },
      files: ["content.js"],
    });
    return true;
  } catch {
    return false;   // 页面已卸载等：这一页不需要脚本
  }
}

async function broadcast(armed) {
  const group = armed ? captureGroup : null;
  const tabs = await chrome.tabs.query({});
  // **活跃标签页优先**：用户眼前这页（每个窗口的 active tab）先送。标签页多时
  // 逐页「送一次失败→补注入→再送」是串行的，可能要数秒才轮到后排——不能让
  // 眼前这页排在队尾（2026-09-29 维护者复现「已经打开的网页没有红框，必须刷新」）。
  const active = tabs.filter((tab) => tab.active);
  const rest = tabs.filter((tab) => !tab.active);
  const progress = { tabs: tabs.length, armedCount: 0, injected: 0, failed: 0 };
  const armOne = async (tab) => {
    if (await armTab(tab.id, armed, group)) {
      progress.armedCount += 1;
      return;
    }
    // 撤防不补注入：新注入的脚本默认就是未 arm，为撤防塞一遍脚本毫无收益
    // （捕获态由 arm 建立，能收到 arm 的页面必然也能收到撤防）。
    if (!armed) return;
    if (!(await ensureContentScript(tab))) {
      progress.failed += 1;
      return;
    }
    progress.injected += 1;
    if (await armTab(tab.id, armed, group)) progress.armedCount += 1;
    else progress.failed += 1;
  };
  for (const tab of active) await armOne(tab);
  for (const tab of rest) await armOne(tab);
  // 现场取证：广播结果回传 host（客户端侧落进计时日志）。真机再报「某页无红框」时
  // 按这几个数就能定位是「送达了但脚本没接住」还是「注入没发生」，不用再猜。
  post({
    type: "capture_arm_progress",
    sessionId: captureSessionId,
    armed,
    extBuild: EXT_BUILD,
    ...progress,
  });
}

// 统一撤防：清会话 id + 落盘捕获态 + 广播到全部标签页。
// 「落盘」供新页面/补注入脚本查态，「广播」是已打开页面的出路——两者都要做。
function disarmCapture() {
  captureSessionId = null;
  captureGroup = null;
  setCaptureArmed(false).then(() => {
    if (captureSessionId === null) broadcast(false);
  });
}

function sendCapture(descriptor) {
  post({
    type: "capture_result",
    sessionId: captureSessionId,
    extBuild: EXT_BUILD,
    ...descriptor,
  });
  disarmCapture();
}

// 活体校验（M47）/ 编辑预览（M48）：在**用户眼前的活跃标签页**上查找 css 并让
// content script 黄框闪烁（flash）或驻留高亮（preview）或清场（clear）——mode 由
// host 信封携带，原样透传给 content script，语义收口在那里。
// 只发活跃页是有意的：校验的对象是「刚捕获元素的那一页」，广播到全部标签页既慢
// 又可能命中别的页面上的同名结构，给出误导性的计数。页面没有脚本（或只剩僵尸）时
// 补注入一次再试——与 arm 广播同款语义。结果按 requestId 回传，host 侧据此配对。
//
// [verify-target:start]
// 选定校验目标页。**真前台窗口优先**：Chrome 整体在前台时（正常使用），
// `windows.getAll()` 里恰有一个 `focused:true` 的窗口，取它的活跃标签页就是用户眼前那页。
//
// 为什么不能只用 `tabs.query({active:true, lastFocusedWindow:true})`（2026-10-08 真机实锤）：
// `lastFocusedWindow` 是**窗口**级的「最近聚焦」记忆，Chrome 整体失去前台（GUI 对话框抢
// 焦点、切到别的应用）时它**不会失效**，仍指向上一次聚焦的那个窗口。开了两个浏览器窗口时
// 它就在两个窗口之间来回指——真机 trace 抓到同一条 css 的回复一拨来自 explore 页（count 0）、
// 一拨来自 search_result_ai 页（count 1），**计数抖动其实是「打到了哪一页」在抖**。
// 因此顺序是：① 真前台窗口的活跃页（准）→ ② 最近聚焦窗口的活跃页（Chrome 不在前台时的
// 近似，保留旧行为兜底）→ ③ 任一活跃页（极端兜底，如只剩无窗口的标签页）。
async function pickVerifyTab() {
  try {
    const windows = await chrome.windows.getAll({ populate: false });
    const focused = windows.find((win) => win.focused && win.id != null);
    if (focused) {
      const tabs = await chrome.tabs.query({ active: true, windowId: focused.id });
      if (tabs.length) return tabs[0] || null;
    }
  } catch {
    // windows API 不可用/无窗口：退回下面的兜底链，不让取页失败变成校验失败
  }
  let tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tabs.length) tabs = await chrome.tabs.query({ active: true });
  return tabs[0] || null;
}

// 本浏览器**在操作系统级是否前台**。
//
// 为什么需要它（2026-10-08 维护者报障「Chrome 与 Edge 都开了同样的页面，校验时
// **两个页面都闪黄框**，虽然命中数只算 1 个」）：host 侧的 `ElementVerifier._exchange`
// 把 `capture_verify` 广播给**全部在线端点**（端点 = 一个浏览器实例）——本机实测就有
// `chrome` + `msedge` 两个 ⇒ 两个浏览器都收到、都闪框；而 host 只认**首个回传**，
// 所以命中数仍是 1 个。修法：把「是否前台」这个只有浏览器自己知道的事实交给浏览器
// 自判——**非前台的浏览器不闪框**（并且延后应答，把「首个应答」让给前台那个）。
//
// `windows.getLastFocused().focused`：浏览器整体失焦（前台被另一个浏览器/应用占住）时
// 为 false，正是需要的语义（与 `focusedState()` 同源）。API 不可用/无窗口时返回 **true**
// ——fail-open：宁可多闪一个框，也不能让「判不出前台」变成「谁也不应答、host 等满超时」。
async function isBrowserForeground() {
  try {
    const win = await chrome.windows.getLastFocused();
    return !!win.focused;
  } catch {
    return true;
  }
}
// [verify-target:end]

// 非前台浏览器延后应答的时长：给前台那个浏览器「先回」的机会（host 认首个回传）。
// 必须远小于 host 侧 5s 硬超时（`ElementVerifier(timeout=5.0)`），否则会把
// 「两个浏览器都不在前台」这种正常情形拖成 verify-timeout。
const VERIFY_BACKGROUND_ANSWER_DELAY_MS = 120;

async function runVerify(msg) {
  const mode = String(msg.mode || "flash");
  // 预览页签要的是「页面截图 + 红框」（M47.11，对齐影刀）：截图本身由 host 的
  // `wantShot` 触发（编辑区只在**点开预览页签**时才要图，普通 flash 校验不要——
  // 每次都截一张 base64 PNG 既慢又占内存）。
  const wantShot = msg.wantShot === true;
  const reply = {
    type: "capture_verify_result",
    sessionId: msg.sessionId || null,
    requestId: msg.requestId || null,
    extBuild: EXT_BUILD,
  };
  try {
    // 非前台：不闪框、且延后应答。前台那个浏览器会**立即**回，host 认首个回传 ⇒
    // 命中数与黄框都锁定「用户眼前那个浏览器」。两个浏览器都不在前台时，各自
    // 延后 120ms 后仍会以 silent 应答 ⇒ 不闪框、计数照常有值（等价旧行为，不假超时）。
    // 延后期间用户可能切回来了：那时再判一次，前台就转正常路径。
    let silent = false;
    if (!(await isBrowserForeground())) {
      silent = true;
      await new Promise((resolve) =>
        setTimeout(resolve, VERIFY_BACKGROUND_ANSWER_DELAY_MS)
      );
      if (await isBrowserForeground()) silent = false;
    }
    const tab = await pickVerifyTab();
    if (!tab || tab.id == null) {
      post({ ...reply, error: "no-active-tab" });
      return;
    }
    // 要截图时让 content 把黄框**驻留**住：截图必须先有框、后拍照，否则拍到空页面。
    // 拍完由 content 自己 700ms 后清（见 shot 分支），不依赖 host 再发一次 clear。
    const ask = {
      type: "rpa-capture-verify",
      css: String(msg.css || ""),
      mode,
      silent,
      keepFlash: wantShot,
    };
    let resp = null;
    try {
      resp = await chrome.tabs.sendMessage(tab.id, ask);
    } catch {
      // 没脚本 / 僵尸脚本：补注入后重试一次
      if (!(await ensureContentScript(tab))) {
        post({ ...reply, error: "inject-failed", url: tab.url || "" });
        return;
      }
      try {
        resp = await chrome.tabs.sendMessage(tab.id, ask);
      } catch {
        post({ ...reply, error: "no-response", url: tab.url || "" });
        return;
      }
    }
    // M47.12：预览截图**改由 host 统一走桌面坐标截屏**（ImageGrab 截窗口那块屏幕），
    // 与影刀同一路（维护者实测：影刀的 web 元素截图会把浏览器前面窗口也截进去，
    // 那正是坐标截屏的特征）。所以扩展侧**不再拍图**，只负责把 content 算好的
    // 视口矩形 / 视口屏幕原点回传——拍图要窗口绝对矩形，那是 host 的活。
    //
    // `windowId` 要留着：host 靠它找窗口矩形。chrome.windows.get 能拿到该窗口的
    // 顶层 hwnd（Windows 上 Chrome 的窗口句柄），拿不到就只回 windowId 让host
    // 自己在 Z 序里找。
    let shot = null;
    let shotProbe = null;
    if (wantShot && !silent) {
      const got = await windowHandleFor(tab);
      shot = got.hwnd;
      shotProbe = got.probe;
    }
    post({
      ...reply,
      ...(resp || {}),
      silent,
      url: tab.url || "",
      ...(shot ? { windowHandle: shot } : {}),
      ...(shotProbe ? { devProbe: shotProbe } : {}),
    });
  } catch (err) {
    post({ ...reply, error: String((err && err.message) || err) });
  }
}

// 顶层窗口句柄：host 侧桌面坐标截屏需要窗口的绝对矩形，而截图已从扩展移到 host
// （M47.12）。Windows 上 chrome.windows.get 的 winId 就是 Chrome 的顶层 hwnd；
// 拿不到（权限/其它平台）返回 null，host 会退回按进程名在 Z 序里找那个浏览器窗。
// **不抛**：句柄拿不到只影响预览出图，不影响命中数这条真判据。
async function windowHandleFor(tab) {
  // 诊断（M47.12 真机：换到 Edge 后has_hwnd 一直 false）：把**原始形态**一并回传，
  // 免得只能靠猜「是字段不存在 / 类型不对 / get 抛错」。devProbe 只在 wantShot
  // 时附带，体积可忽略，且不含用户数据（只有 windowId 与句柄数值）。
  const probe = {
    hasTab: !!tab,
    windowId: tab ? tab.windowId : null,
    hasWindowId: !!(tab && tab.windowId != null),
  };
  try {
    if (!tab || tab.windowId == null || tab.windowId === chrome.windows.WINDOW_ID_NONE) {
      probe.reason = "no-window-id";
      return { hwnd: null, probe };
    }
    const win = await chrome.windows.get(tab.windowId, { populate: false });
    probe.gotWindow = !!win;
    const raw = win && win["nativeWindowHandle"];
    probe.rawType = typeof raw;
    probe.rawValue = typeof raw === "number" ? raw : null;
    probe.hasKey = !!(win && "nativeWindowHandle" in win);
    const hwnd = raw;
    // 只认「像是真句柄」的值（正整数）；其它形态（0 / undefined）一律当拿不到。
    probe.accepted = typeof hwnd === "number" && hwnd > 0;
    if (!probe.accepted) probe.reason = "not-a-number-or-zero";
    return { hwnd: probe.accepted ? hwnd : null, probe };
  } catch (err) {
    probe.reason = "throw";
    probe.error = String((err && err.message) || err);
    return { hwnd: null, probe };
  }
}

// 页面加载完成时补发 arm：推送模型下新页面不会自动收到此前的广播
chrome.tabs.onUpdated.addListener(async (tabId, info) => {
  if (info.status !== "complete") return;
  if (await isCaptureArmed()) armTab(tabId, true);
});

// ---------------------------------------------------------------- 视口截图（M102 S2b）
// 元素缩略图的**权威图源**：captureVisibleTab 给的就是「页面可见区域」，与元素的
// getBoundingClientRect() 同一个坐标系，host 侧只要按「图宽 / 视口宽」放大就能裁准。
// 窗口截图那条路要先猜「视口在窗口里偏了多少」——Edge 开侧栏时真机算出负的
// origin_y，元素直接被判成「滚出窗口」（2026-11-19 trace：viewport 1628 / 窗口 1920）。
//
// 为什么在 background 截：content script 没有这个 API。为什么转 JPEG：1920×1040 的
// 页面 PNG base64 后 1~3MB，native messaging 的单条消息扛不住；缩略图最终只显示几百
// 像素，q=0.9 的 JPEG 看不出差别，而**坐标完全不变**，裁剪精度不受影响。
const SHOT_JPEG_QUALITY = 0.9;

async function shrinkToJpeg(dataUrl) {
  let bitmap = null;
  try {
    const blob = await (await fetch(dataUrl)).blob();
    bitmap = await createImageBitmap(blob);
    const canvas = new OffscreenCanvas(bitmap.width, bitmap.height);
    canvas.getContext("2d").drawImage(bitmap, 0, 0);
    const out = await canvas.convertToBlob({ type: "image/jpeg", quality: SHOT_JPEG_QUALITY });
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(out);
    });
    return encoded.startsWith("data:image/jpeg") ? encoded : null;
  } catch {
    return null;   // 压缩失败就用原 PNG：宁可大一点，也别没图
  } finally {
    if (bitmap && typeof bitmap.close === "function") bitmap.close();
  }
}

async function captureVisibleShot() {
  let dataUrl = null;
  try {
    dataUrl = await chrome.tabs.captureVisibleTab(
      chrome.windows.WINDOW_ID_CURRENT, { format: "png" });
  } catch {
    return null;   // 无权限/页面不可见/配额：捕获本身不该因此失败
  }
  if (typeof dataUrl !== "string" || !dataUrl.startsWith("data:image/")) return null;
  return (await shrinkToJpeg(dataUrl)) || dataUrl;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "rpa-capture-state") {
    isCaptureArmed().then((armed) =>
      sendResponse(armed && captureGroup ? { armed, group: captureGroup } : { armed }));
    return true;   // 异步应答
  }
  if (msg && msg.type === "rpa-shot-request") {
    // content 在**点击那一刻**请求，此时用户眼前的页面就是刚捕获的那一页
    captureVisibleShot().then((dataUrl) => {
      sendResponse(dataUrl ? { ok: true, dataUrl } : { ok: false });
    });
    return true;
  }
  if (msg && msg.type === "rpa-capture-result") {
    // contentBuild：页面里 content script 自己报的构建标识——background 是新的不代表
    // 页面里的脚本是新的（补注入前的那份可能还是扩展上次加载时的快照）
    // viewportShot：捕获那一刻的视口图（M102 S2b）。**必须显式透传**：这里若只挑
    // descriptor/contentBuild 两个字段，图在 background 就被丢掉，host 侧永远收不到，
    // 表现是「网页元素没有缩略图」而链路上每一段都「看起来没问题」。
    sendCapture({
      descriptor: msg.descriptor,
      contentBuild: msg.contentBuild,
      viewportShot: msg.viewportShot,
    });
    sendResponse({ ok: true });
    return false;
  }
  if (msg && msg.type === "rpa-capture-cancelled") {
    sendCapture({ cancelled: true });
    sendResponse({ ok: true });
    return false;
  }
  return false;
});

// ------------------------------------------------- CDP 输入通道（第 2 层，M107 S2）
//
// 为什么需要它：`page.call` 的 click 是页面内 `dispatchEvent`（isTrusted=false），
// 而操作系统级注入（SendInput）在企业环境会被 EDR 降权拦掉——进程令牌是 Low 时，
// SendInput 返回 1 但事件被吞、SetCursorPos 返回 0 且**不设错误码**（实测深信服 EDR）。
// `chrome.debugger` + `Input.dispatchMouseEvent` 由浏览器自己生成事件（isTrusted=true），
// 不经过 OS 输入队列，也不需要窗口置前——EDR 拦不到，多屏负坐标/遮挡/DPI 一并绕开。
//
// 代价：attach 期间浏览器顶部会有「正在调试此浏览器」横幅，所以默认用完即 detach
// （`detachAfter !== false`）；连续点击可显式传 false 复用同一条调试会话，减少横幅闪烁。
const CDP_VERSION = "1.3";
const CDP_ATTACHED = new Map(); // tabId -> attach 时间戳（ms）
const CDP_HOLDERS = new Map();  // tabId -> Set<holder>（允许网络监听/弹窗/上传共存，互不误 detach）
const CDP_PENDING_DIALOG = new Map(); // tabId -> { url, message, type, defaultPrompt, ts }
const CDP_DIALOG_WAITERS = new Map(); // tabId -> Array<(info) => void>
const NET_MONITORS = new Map(); // tabId -> { url, useWildcard, resourceType, maxEntries, requests: Map, entries: Array }
// Input.dispatchMouseEvent 的 modifiers 是位掩码，与 DOM 的 altKey/ctrlKey 不是一回事
const CDP_MODIFIER_BITS = [
  [["alt"], 1],
  [["ctrl", "control"], 2],
  [["win", "meta", "cmd", "command"], 4],
  [["shift"], 8],
];
const CDP_BUTTON_BITS = { left: 1, right: 2, middle: 4 };

function cdpModifierMask(modifiers) {
  let mask = 0;
  for (const item of Array.isArray(modifiers) ? modifiers : []) {
    const name = String(item == null ? "" : item).trim().toLowerCase();
    for (const [aliases, bit] of CDP_MODIFIER_BITS) {
      if (aliases.includes(name)) mask |= bit;
    }
  }
  return mask;
}

function cdpButton(raw) {
  const name = String(raw == null ? "left" : raw).trim().toLowerCase();
  return name === "right" || name === "middle" ? name : "left";
}

async function cdpAttach(tabId, holder = "default") {
  let holders = CDP_HOLDERS.get(tabId);
  if (!holders) {
    holders = new Set();
    CDP_HOLDERS.set(tabId, holders);
  }
  holders.add(holder);
  if (CDP_ATTACHED.has(tabId)) return { attached: false, reused: true };
  // manifest 加了 debugger 权限但扩展没重载时，chrome.debugger 是 undefined——
  // 报成 TypeError 会被 errorCode 兜成 EXECUTOR_FAILED，看不出「只是没重载」。
  if (!chrome.debugger) {
    holders.delete(holder);
    const error = new Error("扩展没有 debugger 权限：manifest 已改但扩展未重载");
    error.code = "CDP_ATTACH_FAILED";
    throw error;
  }
  try {
    await chrome.debugger.attach({ tabId }, CDP_VERSION);
  } catch (err) {
    holders.delete(holder);
    const message = String((err && err.message) || err);
    const error = new Error(message);
    // 「已有调试器挂着」与「attach 被拒」必须分开：前者关掉 DevTools 即可，后者是权限/版本问题
    error.code = /another debugger|already attached/i.test(message)
      ? "CDP_ALREADY_ATTACHED"
      : "CDP_ATTACH_FAILED";
    throw error;
  }
  CDP_ATTACHED.set(tabId, Date.now());
  return { attached: true, reused: false };
}

async function cdpDetach(tabId, holder = "default") {
  const holders = CDP_HOLDERS.get(tabId);
  if (holders) {
    holders.delete(holder);
    if (holders.size > 0) return false;
    CDP_HOLDERS.delete(tabId);
  }
  if (!CDP_ATTACHED.has(tabId)) return false;
  CDP_ATTACHED.delete(tabId);
  try {
    await chrome.debugger.detach({ tabId });
  } catch (_) {
    // 页面已关或已被外部 detach：状态已清掉，不必再抛
  }
  return true;
}

async function cdpSend(tabId, method, params) {
  try {
    return await chrome.debugger.sendCommand({ tabId }, method, params);
  } catch (err) {
    const error = new Error(String((err && err.message) || err));
    error.code = "CDP_COMMAND_FAILED";
    throw error;
  }
}

// [cdp-human-helpers:start]
// 纯函数区：scripts/check_click_helpers.mjs 按标记抽取求值（与 click-helpers 同机制）。
// 把 CDP 拟人参数钉死成可测决策，避免「manifest 声明了、executor 转发了、扩展却没读」。
// hover 决策：默认 before（兼容依赖 mouseover 才展开的菜单），只有显式 none 才跳过。
const cdpHoverFirst = (options) =>
  String(options == null || options.hoverMode == null ? "before" : options.hoverMode)
    .trim().toLowerCase() !== "none";
// 按键间隔：非法/负值归零，上限 2000ms（误填天数不能把流程挂死）。
const cdpPressDelay = (options) => {
  const raw = Number(options == null ? 0 : options.pressDelayMs);
  return Number.isFinite(raw) && raw > 0 ? Math.min(raw, 2000) : 0;
};
// [cdp-human-helpers:end]

// 按下与抬起之间留一点人手间隔（同毫秒内 press/release 是典型脚本特征）
async function cdpPressGap(options) {
  const ms = cdpPressDelay(options);
  if (!ms) return;
  await new Promise((resolve) => setTimeout(resolve, ms));
}

async function cdpClickAt(tabId, point, options) {
  const button = cdpButton(options.button);
  const clickCount =
    String(options.clickType == null ? "single" : options.clickType).trim().toLowerCase() === "double"
      ? 2
      : 1;
  const modifiers = cdpModifierMask(options.modifiers);
  const buttons = CDP_BUTTON_BITS[button] || 1;
  // hoverMode=none：跳过 mouseMoved，避免 hover 和 click 都触发同一动作的组件
  // （popover/toggle 类）出现「hover 展开 → click 又关掉」的双触发。
  // 默认 before 保持历史行为：很多菜单依赖 mouseover 才出现，直接 press 会点空。
  const hoverFirst = cdpHoverFirst(options);
  let dispatched = 0;
  if (hoverFirst) {
    await cdpSend(tabId, "Input.dispatchMouseEvent", {
      type: "mouseMoved", x: point.x, y: point.y, button: "none", buttons: 0, modifiers,
    });
    dispatched += 1;
  }
  for (let round = 1; round <= clickCount; round += 1) {
    await cdpSend(tabId, "Input.dispatchMouseEvent", {
      type: "mousePressed", x: point.x, y: point.y, button, buttons, modifiers, clickCount: round,
    });
    dispatched += 1;
    await cdpPressGap(options);
    await cdpSend(tabId, "Input.dispatchMouseEvent", {
      type: "mouseReleased", x: point.x, y: point.y, button, buttons: 0, modifiers, clickCount: round,
    });
    dispatched += 1;
  }
  return { dispatched, clickCount, button, hoverFirst };
}

async function cdpClick(args) {
  const tabId = Number(args.tabId);
  if (!args.tabId || !Number.isFinite(tabId)) throw new Error("cdp.click 需要 tabId");
  if (!args.selector) throw new Error("cdp.click 需要 selector");
  const state = await cdpAttach(tabId);
  try {
    // 坐标与预检都复用页面侧唯一实现（domOp 的 actionPoint 分支）——
    // 「判定是否被遮挡的点」与「真正派发的点」必须同源，不能各算一套。
    const probe = await pageCall({
      tabId,
      selector: args.selector,
      method: "actionPoint",
      args: {
        clickPosition: args.clickPosition,
        offsetX: args.offsetX,
        offsetY: args.offsetY,
      },
    });
    if (probe && probe.precheck && probe.precheck.code) {
      return { matchedCount: 0, precheck: probe.precheck };
    }
    const count = Number((probe && probe.matchedCount) || 0);
    if (count <= 0 || !probe.result) return { matchedCount: count, result: null };
    const point = { x: Number(probe.result.x), y: Number(probe.result.y) };
    if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) {
      throw new Error(`cdp.click 拿到非法坐标 ${JSON.stringify(probe.result)}`);
    }
    const hit = await cdpClickAt(tabId, point, args);
    return {
      matchedCount: count,
      result: {
        ...hit,
        x: point.x,
        y: point.y,
        attached: !!state.attached,
        reusedSession: !!state.reused,
        cdpVersion: CDP_VERSION,
      },
    };
  } finally {
    if (args.detachAfter !== false) await cdpDetach(tabId);
  }
}

async function cdpHover(args) {
  const tabId = Number(args.tabId);
  if (!args.tabId || !Number.isFinite(tabId)) throw new Error("cdp.hover 需要 tabId");
  if (!args.selector) throw new Error("cdp.hover 需要 selector");
  const state = await cdpAttach(tabId);
  try {
    // 与 cdpClick 同源：坐标与遮挡预检都走页面侧 actionPoint，绝不各算一套
    const probe = await pageCall({
      tabId,
      selector: args.selector,
      method: "actionPoint",
      args: {
        clickPosition: args.clickPosition,
        offsetX: args.offsetX,
        offsetY: args.offsetY,
      },
    });
    if (probe && probe.precheck && probe.precheck.code) {
      return { matchedCount: 0, precheck: probe.precheck };
    }
    const count = Number((probe && probe.matchedCount) || 0);
    if (count <= 0 || !probe.result) return { matchedCount: count, result: null };
    const point = { x: Number(probe.result.x), y: Number(probe.result.y) };
    if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) {
      throw new Error(`cdp.hover 拿到非法坐标 ${JSON.stringify(probe.result)}`);
    }
    await cdpSend(tabId, "Input.dispatchMouseEvent", {
      type: "mouseMoved", x: point.x, y: point.y, button: "none", buttons: 0, modifiers: 0,
    });
    return {
      matchedCount: count,
      result: {
        x: point.x,
        y: point.y,
        attached: !!state.attached,
        reusedSession: !!state.reused,
        cdpVersion: CDP_VERSION,
      },
    };
  } finally {
    if (args.detachAfter !== false) await cdpDetach(tabId);
  }
}

// CDP 上传文件（browser.upload）：DOM.setFileInputFiles 直接注入本地路径，无需弹出系统文件框
async function cdpUpload(args) {
  const tabId = Number(args.tabId);
  if (!args.tabId || !Number.isFinite(tabId)) throw new Error("cdp.upload 需要 tabId");
  const selector = String(args.selector || "");
  if (!selector) throw new Error("cdp.upload 需要 selector");
  const files = Array.isArray(args.files) ? args.files.map((f) => String(f)) : [];
  if (!files.length) throw new Error("cdp.upload 需要非空 files");
  await cdpAttach(tabId);
  try {
    await cdpSend(tabId, "DOM.enable");
    const expr = `((s) => {
      if (!s) return null;
      if (s.startsWith("xpath:")) {
        try {
          const snap = document.evaluate(s.slice(6), document, null, 5, null);
          return snap.snapshotLength > 0 ? snap.snapshotItem(0) : null;
        } catch { return null; }
      }
      if (s.startsWith("shadow:")) {
        const parts = s.slice(7).split("::shadow").map((p) => p.trim()).filter(Boolean);
        let roots = [document];
        for (let i = 0; i < parts.length; i += 1) {
          const found = [];
          for (const scope of roots) {
            for (const node of scope.querySelectorAll(parts[i])) {
              if (i === parts.length - 1 || node.shadowRoot) {
                found.push(i === parts.length - 1 ? node : node.shadowRoot);
              }
            }
          }
          roots = found;
          if (!roots.length) return null;
        }
        return roots[0] || null;
      }
      return document.querySelector(s);
    })(${JSON.stringify(selector)})`;
    const evalRes = await cdpSend(tabId, "Runtime.evaluate", {
      expression: expr,
      returnByValue: false,
      objectGroup: "rpa_upload",
    });
    const remote = evalRes && evalRes.result;
    if (!remote || !remote.objectId || remote.subtype === "null") {
      return { matchedCount: 0, result: null };
    }
    const kindRes = await cdpSend(tabId, "Runtime.callFunctionOn", {
      objectId: remote.objectId,
      functionDeclaration:
        'function() { return this && this.tagName === "INPUT" && String(this.type || "").toLowerCase() === "file"; }',
      returnByValue: true,
    });
    const isFileInput = !!(kindRes && kindRes.result && kindRes.result.value);
    if (!isFileInput) {
      return {
        matchedCount: 1,
        result: null,
        inputRejected: true,
        message: '目标元素不是 <input type="file"> 文件上传控件',
      };
    }
    await cdpSend(tabId, "DOM.setFileInputFiles", {
      files,
      objectId: remote.objectId,
    });
    return { matchedCount: 1, result: { fileCount: files.length } };
  } finally {
    await cdpSend(tabId, "Runtime.releaseObjectGroup", { objectGroup: "rpa_upload" }).catch(() => {});
    await cdpDetach(tabId);
  }
}

// 扩展下载等待（browser.download）：支持直接 URL、点击触发或等待当前在途下载完成
async function downloadsSave(args) {
  if (!chrome.downloads) {
    throw new Error("扩展未开启 downloads 权限：manifest 已声明但扩展未重载");
  }
  const tabId = Number(args.tabId);
  const timeoutMs = Math.max(1000, Number(args.timeoutMs) || 60000);
  const url = args.url ? String(args.url) : "";
  const selector = args.selector ? String(args.selector) : "";

  let createdHandler = null;
  let changedHandler = null;
  let timer = null;
  try {
    let targetId = null;
    const waitForComplete = (idPromise) => new Promise((resolve, reject) => {
      const done = (ok, val) => {
        if (timer) clearTimeout(timer);
        if (createdHandler) chrome.downloads.onCreated.removeListener(createdHandler);
        if (changedHandler) chrome.downloads.onChanged.removeListener(changedHandler);
        if (ok) resolve(val);
        else reject(val);
      };
      timer = setTimeout(() => done(false, new Error(`等待下载完成超时（timeoutMs=${timeoutMs}）`)), timeoutMs);
      changedHandler = (delta) => {
        if (targetId == null || delta.id !== targetId) return;
        if (delta.state && delta.state.current === "complete") {
          chrome.downloads.search({ id: targetId }).then((items) => {
            const item = (items && items[0]) || {};
            done(true, {
              matchedCount: 1,
              filename: item.filename || "",
              mime: item.mime || "",
              totalBytes: Number(item.totalBytes || 0),
              url: item.finalUrl || item.url || url,
            });
          }).catch((err) => done(false, err));
        } else if (delta.state && delta.state.current === "interrupted") {
          const reason = (delta.error && delta.error.current) || "interrupted";
          done(false, new Error(`下载中断：${reason}`));
        }
      };
      chrome.downloads.onChanged.addListener(changedHandler);
      Promise.resolve(idPromise).then(async (id) => {
        targetId = id;
        const items = await chrome.downloads.search({ id });
        const item = items && items[0];
        if (item && item.state === "complete") {
          done(true, {
            matchedCount: 1,
            filename: item.filename || "",
            mime: item.mime || "",
            totalBytes: Number(item.totalBytes || 0),
            url: item.finalUrl || item.url || url,
          });
        } else if (item && item.state === "interrupted") {
          done(false, new Error(`下载中断：${item.error || "interrupted"}`));
        }
      }).catch((err) => done(false, err));
    });

    if (url) {
      const dlId = await chrome.downloads.download({ url });
      return await waitForComplete(dlId);
    }

    let resolveId = null;
    const nextIdPromise = new Promise((res) => { resolveId = res; });
    createdHandler = (item) => {
      if (targetId == null && resolveId) {
        const fn = resolveId;
        resolveId = null;
        fn(item.id);
      }
    };
    chrome.downloads.onCreated.addListener(createdHandler);

    if (selector) {
      const clicked = await pageCall({ tabId, selector, method: "click", args: {} });
      if (clicked && clicked.precheck && clicked.precheck.code) {
        return { matchedCount: 0, precheck: clicked.precheck };
      }
      if (!clicked || !clicked.matchedCount) {
        return { matchedCount: 0 };
      }
    } else {
      const activeItems = await chrome.downloads.search({ state: "in_progress", orderBy: ["-startTime"] });
      if (activeItems && activeItems.length > 0 && resolveId) {
        const fn = resolveId;
        resolveId = null;
        fn(activeItems[0].id);
      }
    }
    return await waitForComplete(nextIdPromise);
  } finally {
    if (timer) clearTimeout(timer);
    if (createdHandler) chrome.downloads.onCreated.removeListener(createdHandler);
    if (changedHandler) chrome.downloads.onChanged.removeListener(changedHandler);
  }
}

function matchNetworkEntry(urlVal, resourceVal, filterUrl, useWildcard, filterType) {
  if (filterType && filterType !== "All") {
    const norm = String(resourceVal || "Other").toLowerCase();
    if (norm !== String(filterType).toLowerCase()) return false;
  }
  const needle = String(filterUrl || "");
  if (!needle) return true;
  const target = String(urlVal || "");
  if (useWildcard) {
    const esc = needle.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
    try {
      return new RegExp(`^${esc}$`, "i").test(target) || new RegExp(esc, "i").test(target);
    } catch {
      return target.includes(needle);
    }
  }
  return target.includes(needle);
}

async function cdpHandleDialog(args) {
  const tabId = Number(args.tabId);
  if (!args.tabId || !Number.isFinite(tabId)) throw new Error("cdp.handleDialog 需要 tabId");
  const action = String(args.action || "accept").toLowerCase();
  const accept = action !== "dismiss";
  const timeoutMs = Math.max(500, Math.min(Number(args.timeoutMs) || 10000, 30000));
  await cdpAttach(tabId, "dialog");
  try {
    await cdpSend(tabId, "Page.enable");
    let info = CDP_PENDING_DIALOG.get(tabId) || null;
    if (!info) {
      info = await new Promise((resolve) => {
        const timer = setTimeout(() => {
          const list = CDP_DIALOG_WAITERS.get(tabId) || [];
          const idx = list.indexOf(onDialog);
          if (idx >= 0) list.splice(idx, 1);
          resolve(null);
        }, timeoutMs);
        const onDialog = (evtInfo) => {
          clearTimeout(timer);
          resolve(evtInfo);
        };
        const list = CDP_DIALOG_WAITERS.get(tabId) || [];
        list.push(onDialog);
        CDP_DIALOG_WAITERS.set(tabId, list);
      });
    }
    if (!info) {
      throw new Error(`等待网页弹窗超时（timeoutMs=${timeoutMs}ms）：未检测到原生 alert/confirm/prompt 对话框`);
    }
    const params = { accept };
    if (accept && args.promptText != null) params.promptText = String(args.promptText);
    await cdpSend(tabId, "Page.handleJavaScriptDialog", params);
    CDP_PENDING_DIALOG.delete(tabId);
    return {
      handled: true,
      message: String(info.message || ""),
      dialogType: String(info.type || ""),
    };
  } finally {
    await cdpDetach(tabId, "dialog");
  }
}

async function networkStart(args) {
  const tabId = Number(args.tabId);
  if (!args.tabId || !Number.isFinite(tabId)) throw new Error("network.start 需要 tabId");
  const maxEntries = Math.max(1, Math.min(Number(args.maxEntries) || 200, 1000));
  NET_MONITORS.set(tabId, {
    url: String(args.url || ""),
    useWildcard: !!args.useWildcard,
    resourceType: String(args.resourceType || "All"),
    maxEntries,
    requests: new Map(),
    entries: [],
  });
  await cdpAttach(tabId, "network");
  await cdpSend(tabId, "Network.enable");
  return { monitoring: true };
}

async function networkGetResponses(args) {
  const tabId = Number(args.tabId);
  const mon = NET_MONITORS.get(tabId);
  if (!mon) return { responses: [], count: 0 };
  const fUrl = String(args.url || "");
  const fWild = !!args.useWildcard;
  const fType = String(args.resourceType || "All");
  const matched = mon.entries.filter((item) =>
    matchNetworkEntry(item.url, item.resourceType, fUrl, fWild, fType),
  );
  if (args.clearAfterRead) {
    mon.entries = mon.entries.filter((item) => !matched.includes(item));
  }
  return { responses: matched, count: matched.length };
}

async function networkStop(args) {
  const tabId = Number(args.tabId);
  NET_MONITORS.delete(tabId);
  if (CDP_ATTACHED.has(tabId)) {
    try { await cdpSend(tabId, "Network.disable"); } catch (_) { /* ignore */ }
    await cdpDetach(tabId, "network");
  }
  return { stopped: true };
}

function clearTabCdpState(tabId) {
  CDP_ATTACHED.delete(tabId);
  CDP_HOLDERS.delete(tabId);
  CDP_PENDING_DIALOG.delete(tabId);
  CDP_DIALOG_WAITERS.delete(tabId);
  NET_MONITORS.delete(tabId);
}

// 标签页关闭 / 调试器被外部 detach 时清状态，避免下次 attach 被「已经挂着」挡住。
// ★ 必须容错注册：没有 debugger 权限时 `chrome.debugger` 就是 undefined，
// 顶层无条件 addListener 会让整个 background.js 在加载时抛异常（扩展直接不可用，
// 而不是「cdp 不可用」）。脚本侧的桩环境也没有这些事件对象。
function registerCdpCleanup() {
  try {
    if (chrome.tabs && chrome.tabs.onRemoved) {
      chrome.tabs.onRemoved.addListener((tabId) => { clearTabCdpState(Number(tabId)); });
    }
    if (chrome.debugger && chrome.debugger.onDetach) {
      chrome.debugger.onDetach.addListener((source) => {
        if (source && source.tabId != null) clearTabCdpState(Number(source.tabId));
      });
    }
    if (chrome.debugger && chrome.debugger.onEvent) {
      chrome.debugger.onEvent.addListener((source, method, params) => {
        if (!source || source.tabId == null) return;
        const tabId = Number(source.tabId);
        if (method === "Page.javascriptDialogOpening" && params) {
          const info = {
            url: params.url || "",
            message: params.message || "",
            type: params.type || "",
            defaultPrompt: params.defaultPrompt || "",
            ts: Date.now(),
          };
          CDP_PENDING_DIALOG.set(tabId, info);
          const waiters = CDP_DIALOG_WAITERS.get(tabId) || [];
          CDP_DIALOG_WAITERS.delete(tabId);
          for (const fn of waiters) {
            try { fn(info); } catch (_) { /* ignore */ }
          }
          return;
        }
        const mon = NET_MONITORS.get(tabId);
        if (!mon || !params) return;
        if (method === "Network.requestWillBeSent" && params.request) {
          mon.requests.set(params.requestId, {
            requestId: params.requestId,
            url: params.request.url || "",
            method: params.request.method || "GET",
            resourceType: params.type || "Other",
            requestHeaders: params.request.headers || {},
            timestamp: Date.now(),
          });
        } else if (method === "Network.responseReceived" && params.response) {
          const req = mon.requests.get(params.requestId) || {
            requestId: params.requestId,
            url: params.response.url || "",
            method: "GET",
            resourceType: params.type || "Other",
            timestamp: Date.now(),
          };
          if (!matchNetworkEntry(req.url, req.resourceType, mon.url, mon.useWildcard, mon.resourceType)) {
            mon.requests.delete(params.requestId);
            return;
          }
          const entry = {
            requestId: params.requestId,
            url: req.url,
            method: req.method,
            resourceType: req.resourceType,
            status: Number(params.response.status || 0),
            statusText: params.response.statusText || "",
            mimeType: params.response.mimeType || "",
            headers: params.response.headers || {},
            body: "",
            timestamp: req.timestamp,
          };
          mon.entries.push(entry);
          if (mon.entries.length > mon.maxEntries) {
            mon.entries.splice(0, mon.entries.length - mon.maxEntries);
          }
        } else if (method === "Network.loadingFinished") {
          const entry = mon.entries.find((e) => e.requestId === params.requestId);
          if (entry && chrome.debugger && chrome.debugger.sendCommand) {
            chrome.debugger.sendCommand(
              { tabId },
              "Network.getResponseBody",
              { requestId: params.requestId },
            ).then((res) => {
              if (res && typeof res.body === "string") {
                entry.body = res.base64Encoded ? `[base64:${res.body.length}]` : res.body.slice(0, 262144);
              }
            }).catch(() => {});
          }
          mon.requests.delete(params.requestId);
        }
      });
    }
  } catch (_) {
    // 清理只是兜底：注册不上不影响命令执行，真实 attach/detach 仍会自己维护状态
  }
}
registerCdpCleanup();

// ---------------------------------------------------------------- 执行通道

async function getPermission() {
  const data = await chrome.storage.local.get(PERMISSION_KEY);
  const perm = data[PERMISSION_KEY];
  return perm && perm.mode ? perm : { mode: "browser" };   // 默认整个浏览器
}

// 权限校验点：默认放行全部；收窄后才逐条比对（与宿主侧 ExtensionExecHub.allows 同语义）
async function assertAllowed(cmd) {
  const perm = await getPermission();
  if (perm.mode === "browser") return;
  const args = cmd.args || {};
  if (perm.mode === "tabs") {
    const allowed = (perm.tabIds || []).map(String);
    if (args.tabId && allowed.includes(String(args.tabId))) return;
    throw new Error(`tab ${args.tabId || "(any)"} outside allowed tab scope`);
  }
  if (perm.mode === "origins") {
    const allow = perm.allow || [];
    const url = args.url || "";
    if (url && allow.some((origin) => url.startsWith(origin))) return;
    throw new Error(`url ${url || "(none)"} outside allowed origins`);
  }
  throw new Error(`unknown permission mode ${perm.mode}`);
}

const OPERATION_COUNTS = new Map(); // tabId -> 正在执行的命令数
const OPERATION_LABELS = {
  click: "点击",
  input: "输入",
  getText: "读取文本",
  queryAll: "读取列表",
  dataScraping: "采集数据",
  waitFor: "等待元素",
};

// [operation-meta:start]
// 执行横幅的真实运行元数据（S3 接线）：host 在命令信封上带 opMeta，
// background 按 tabId 定向转发给 content 显示「谁在跑、跑到哪个节点/元素」。
// 纯函数区（scripts/check_operation_meta.mjs 按锚点切片求值），不引用外部变量。
// 硬约束：只收白名单字段、限长、剥控制字符、拒绝 URL / 密钥样片段——
// 横幅是给用户看的任何页面的浮层，不能成为 URL/token 的泄漏面。
const OPERATION_META_FIELDS = ["flow", "node", "element", "session"];
const OPERATION_META_MAX = 40;
const OPERATION_META_LABELS = {
  flow: "流程", node: "节点", element: "元素", session: "会话",
};
const OPERATION_META_UNSAFE = /(?:[a-z][a-z0-9+.-]*:\/\/|[?&]|(?:api[_-]?key|token|secret|password|authorization)\s*=|bearer\s+)/i;
const sanitizeOperationMeta = (meta) => {
  const out = {};
  if (!meta || typeof meta !== "object") return out;
  for (const key of OPERATION_META_FIELDS) {
    const raw = meta[key];
    if (typeof raw !== "string" && typeof raw !== "number") continue;
    const cleaned = String(raw).replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, OPERATION_META_MAX);
    if (!cleaned || OPERATION_META_UNSAFE.test(cleaned)) continue;
    out[key] = cleaned;
  }
  return out;
};
const operationMetaText = (meta) => {
  const safe = sanitizeOperationMeta(meta);
  return OPERATION_META_FIELDS
    .filter((key) => safe[key])
    .map((key) => `${OPERATION_META_LABELS[key]}:${safe[key]}`)
    .join(" · ");
};
// [operation-meta:end]

function operationText(cmd) {
  const args = cmd.args || {};
  // 无元数据时保持历史文案，既有判据与用户习惯不变；有元数据时附在动作之后。
  const meta = operationMetaText(cmd.opMeta);
  const suffix = meta ? ` · ${meta}` : "";
  if (cmd.op === "page.call") {
    const action = OPERATION_LABELS[args.method] || String(args.method || "执行页面命令");
    return `RPA 正在操作此页面 · ${action}${suffix}`;
  }
  if (cmd.op === "screenshot") return `RPA 正在截取此页面${suffix}`;
  return `RPA 正在操作此页面 · ${cmd.op}${suffix}`;
}

async function updateOperationHint(cmd, delta) {
  const tabId = Number((cmd.args || {}).tabId);
  if (!tabId) return;
  const next = Math.max(0, (OPERATION_COUNTS.get(tabId) || 0) + delta);
  if (next) OPERATION_COUNTS.set(tabId, next);
  else OPERATION_COUNTS.delete(tabId);
  // 只在「开始一条」和「最后一条结束」时发消息；中间计数变化不刷新，
  // 否则第二条结束会把第一条仍在执行的提示无意义地重画一次。
  if (delta <= 0 && next > 0) return;
  await chrome.tabs.sendMessage(tabId, {
    type: "rpa-operation-hint",
    active: next > 0,
    text: next > 0 ? operationText(cmd) : "",
  }).catch(() => { /* 页面正在导航或脚本尚未就绪：不影响命令本身 */ });
}

async function runCommand(cmd) {
  await updateOperationHint(cmd, 1);
  let payload;
  try {
    await assertAllowed(cmd);
    const value = await executeCommand(cmd);
    // 预检失败：扩展不抛异常（抛出去的 message 会被 errorCode 的文本启发式误判），
    // 而是在返回值里带结构化 precheck；这里把它翻成与执行器对齐的失败响应。
    if (value && value.precheck && value.precheck.code) {
      payload = {
        type: "result",
        id: cmd.id,
        ok: false,
        error: { ...value.precheck, code: value.precheck.code, message: value.precheck.message },
      };
      post(payload);
      return;
    }
    payload = { type: "result", id: cmd.id, ok: true, value: value || {} };
  } catch (err) {
    payload = {
      type: "result",
      id: cmd.id,
      ok: false,
      error: { code: errorCode(err), message: String(err && err.message || err) },
    };
  } finally {
    await updateOperationHint(cmd, -1);
  }
  post(payload);
}

// 预检/通道的稳定错误码白名单：优先用结构化 code（M28 S2），文本启发式只作兜底
const KNOWN_ERROR_CODES = [
  "ELEMENT_NOT_FOUND",
  "ELEMENT_AMBIGUOUS",
  "ELEMENT_COVERED",
  "ELEMENT_DISABLED",
  "ELEMENT_NOT_VISIBLE",
  "PERMISSION_DENIED",
  "TIMEOUT",
  // CDP 输入通道（M107 S2）：attach 被拒 / 已有调试器 / 命令失败，各自可诊断，不混成 EXECUTOR_FAILED
  "CDP_ATTACH_FAILED",
  "CDP_ALREADY_ATTACHED",
  "CDP_COMMAND_FAILED",
];

function errorCode(err) {
  const code = String((err && err.code) || "").trim().toUpperCase();
  if (KNOWN_ERROR_CODES.includes(code)) return code;
  const msg = String(err && err.message || err);
  if (msg.includes("did not match") || msg.includes("no element")) return "ELEMENT_NOT_FOUND";
  if (msg.includes("outside allowed")) return "PERMISSION_DENIED";
  if (msg.includes("Timeout") || msg.includes("timeout")) return "TIMEOUT";
  return "EXECUTOR_FAILED";
}

async function executeCommand(cmd) {
  const args = cmd.args || {};
  switch (cmd.op) {
    case "ping":
      return {
        version: chrome.runtime.getManifest().version,
        host: hostInfo(),
        permissions: await getPermission(),
      };
    case "tabs.list": {
      const [tabs, focusedWin] = await Promise.all([
        chrome.tabs.query({}),
        chrome.windows.getLastFocused().catch(() => null),
      ]);
      const focusedId = focusedWin && focusedWin.id;
      return {
        tabs: tabs.map((tab) => ({
          id: tab.id, index: tab.index, url: tab.url || "", title: tab.title || "",
          active: !!tab.active, windowId: tab.windowId,
          focusedWindow: focusedId != null && tab.windowId === focusedId,
        })),
      };
    }
    case "tabs.create": {
      const tab = await createTab(args);
      const done = await waitComplete(tab.id, args.timeoutMs || 30000);
      return { tabId: tab.id, url: done.url || args.url, title: done.title || "", completed: done.completed, timedOut: done.timedOut };
    }
    case "tabs.navigate": {
      const tabId = Number(args.tabId);
      await chrome.tabs.update(tabId, { url: args.url });
      const done = await waitComplete(tabId, args.timeoutMs || 30000);
      // completed/timedOut 供执行器按 onTimeout 策略处理（旧版缺省视为已完成）
      return { tabId: args.tabId, url: done.url || args.url, completed: done.completed, timedOut: done.timedOut };
    }
    case "tabs.history": {
      const tabId = Number(args.tabId);
      if (args.action === "back" || args.action === "forward") {
        // 不用 chrome.tabs.goBack/goForward：实测它对「历史栈明明有上一页」的
        // 标签页也报 "Cannot find a next page in history"（M38 S4.4 真机探针，
        // history.length=2 仍必现）——该 API 在 MV3 下不可靠。改用页内
        // history.back()/forward()：语义一致，且所有 Chromium 版本行为相同。
        const before = await chrome.tabs.get(tabId).catch(() => ({}));
        await chrome.scripting.executeScript({
          target: { tabId },
          world: "MAIN",
          func: (action) => { window.history[action](); },
          args: [args.action],
        });
        // 先等导航**开始**（status 离开 complete 或 url 变化），否则 waitComplete
        // 会在导航还没起步时就看到 complete 而提前返回，把「真的 back 了」误判成
        // 「没有历史」。3s 宽限覆盖 SW/页面调度的正常抖动。
        const moveDeadline = Date.now() + 3000;
        let moving = false;
        while (Date.now() < moveDeadline) {
          const t = await chrome.tabs.get(tabId).catch(() => null);
          if (!t) break;
          if (t.status === "loading" || (t.url && t.url !== (before.url || ""))) {
            moving = true;
            break;
          }
          await new Promise((resolve) => setTimeout(resolve, 100));
        }
        if (!moving) {
          throw new Error(`no ${args.action} page in history`);
        }
        const done = await waitComplete(tabId, args.timeoutMs || 30000);
        const tab = await chrome.tabs.get(tabId).catch(() => ({}));
        return { tabId: args.tabId, url: tab.url || done.url || "" };
      }
      await chrome.tabs.reload(tabId);
      const done = await waitComplete(tabId, args.timeoutMs || 30000);
      const tab = await chrome.tabs.get(tabId).catch(() => ({}));
      return { tabId: args.tabId, url: tab.url || done.url || "" };
    }
    case "tabs.close":
      await chrome.tabs.remove(Number(args.tabId));
      return { closed: true };
    case "tabs.closeMany": {
      // 批量关闭（M32 S1）：tabIds 显式列表 / all=当前窗口全部标签，二者互斥。
      // 逐个 remove 并**如实分别记账**：一个失败不该让整批静默成功——调用方要的
      // 是「哪些关了、哪些没关」，只有关成功的进 closedTabIds。
      // 注意：chrome.tabs.remove 对最后一个标签的行为——Chrome/Edge 会**关闭整个窗口**
      // （除非是应用窗口），这是浏览器语义，我们不额外造「留一个空白页」的假动作。
      // M37：ignoreBeforeUnload（缺省视为 true，对齐影刀）——remove 前先向目标页
      // 注入 MAIN world 脚本清掉 window.onbeforeunload，避免「离开此页面？」确认框
      // 卡住程序化关闭。best-effort：注入失败（chrome://、已休眠标签等）不阻断
      // remove；addEventListener 形式注册的拦截无法枚举清除，仍可能弹窗 → remove
      // 失败如实进 failedTabIds，调用方看到的就是真实结果。injectImmediately 使
      // 注入不等页面加载完成（永不 idle 的页面不会把整个 op 拖到超时）。
      const tabIds = Array.isArray(args.tabIds) ? args.tabIds : null;
      let targets = [];
      if (tabIds) {
        targets = tabIds.map((id) => Number(id)).filter((id) => Number.isFinite(id));
      } else if (args.all === true) {
        const current = args.windowId == null
          ? await chrome.windows.getCurrent().catch(() => null)
          : { id: Number(args.windowId) };
        const tabs = await chrome.tabs.query(
          current && current.id != null ? { windowId: current.id } : {},
        );
        targets = tabs.map((tab) => tab.id).filter((id) => id != null);
      }
      const ignoreBeforeUnload = args.ignoreBeforeUnload !== false;
      const closedTabIds = [];
      const failedTabIds = [];
      for (const tabId of targets) {
        if (ignoreBeforeUnload) {
          try {
            await chrome.scripting.executeScript({
              target: { tabId },
              world: "MAIN",
              injectImmediately: true,
              func: () => {
                try { window.onbeforeunload = null; } catch (_) { /* 个别页面冻结了 window */ }
                return true;
              },
            });
          } catch (_) {
            // best-effort：注入失败（无 host 权限、已休眠等）不阻断关闭
          }
        }
        try {
          await chrome.tabs.remove(tabId);
          closedTabIds.push(tabId);
        } catch (_) {
          failedTabIds.push(tabId);
        }
      }
      return { closedTabIds, failedTabIds };
    }
    case "tabs.listWindows": {
      // 窗口清单（closeBrowser 的「关窗口」路径用）：只报 id/状态，不报 URL 等页面内容
      const windows = await chrome.windows.getAll({ populate: false });
      return {
        windows: windows.map((win) => ({
          windowId: win.id,
          focused: !!win.focused,
          incognito: !!win.incognito,
          type: win.type || "normal",
          tabCount: Array.isArray(win.tabs) ? win.tabs.length : 0,
        })),
      };
    }
    case "tabs.activate":
      await chrome.tabs.update(Number(args.tabId), { active: true });
      return { tabId: args.tabId };
    case "tabs.stopLoading": {
      const tabId = Number(args.tabId);
      const results = await chrome.scripting.executeScript({
        target: { tabId },
        func: () => { window.stop(); return location.href; },
      });
      const tab = await chrome.tabs.get(tabId).catch(() => ({}));
      return { url: tab.url || (results && results[0] && results[0].result) || "" };
    }
    case "tabs.waitLoad": {
      const tabId = Number(args.tabId);
      const done = await waitComplete(tabId, args.timeoutMs || 30000);
      // completed/timedOut 供执行器按 onTimeout 策略处理（旧版缺省视为已完成）
      return { url: done.url || "", completed: done.completed, timedOut: done.timedOut };
    }
    case "tabs.details": {
      const tabId = Number(args.tabId);
      const infoType = String(args.infoType || "url");
      const tab = await chrome.tabs.get(tabId);
      if (infoType === "url") return { value: tab.url || "" };
      if (infoType === "title") return { value: tab.title || "" };
      const results = await chrome.scripting.executeScript({
        target: { tabId },
        world: "MAIN",
        func: (kind) => {
          if (kind === "html") {
            return document.documentElement ? document.documentElement.outerHTML : "";
          }
          return document.body ? (document.body.innerText || document.body.textContent || "") : "";
        },
        args: [infoType],
      });
      return { value: String((results && results[0] && results[0].result) || "") };
    }
    case "screenshot": {
      const tabId = Number(args.tabId);
      const tab = await chrome.tabs.get(tabId);
      if (!tab.windowId) throw new Error("no window for screenshot");
      const area = String(args.area || "viewport");
      const format = args.format || "png";
      if (area === "element" && args.selector) {
        const probeRes = await chrome.scripting.executeScript({
          target: { tabId },
          world: "MAIN",
          func: async (sel) => {
            const findEl = (s) => {
              if (!s) return null;
              if (s.startsWith("xpath:")) {
                try {
                  const snap = document.evaluate(s.replace(/^xpath:/, ""), document, null, 5, null);
                  return snap.snapshotLength > 0 ? snap.snapshotItem(0) : null;
                } catch { return null; }
              }
              if (s.startsWith("shadow:")) {
                const parts = s.replace(/^shadow:/, "").split("::shadow").map((p) => p.trim()).filter(Boolean);
                let roots = [document];
                for (let i = 0; i < parts.length; i += 1) {
                  const found = [];
                  for (const scope of roots) {
                    for (const node of scope.querySelectorAll(parts[i])) {
                      if (i === parts.length - 1 || node.shadowRoot) {
                        found.push(i === parts.length - 1 ? node : node.shadowRoot);
                      }
                    }
                  }
                  roots = found;
                  if (!roots.length) return null;
                }
                return roots[0] || null;
              }
              return document.querySelector(s);
            };
            const el = findEl(String(sel || ""));
            if (!el) return { matchedCount: 0 };
            el.scrollIntoView({ block: "center", inline: "nearest" });
            await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
            const rect = el.getBoundingClientRect();
            return {
              matchedCount: 1,
              rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
              viewport: { width: window.innerWidth, height: window.innerHeight, dpr: window.devicePixelRatio || 1 },
            };
          },
          args: [String(args.selector)],
        });
        const info = probeRes && probeRes[0] ? probeRes[0].result : null;
        if (!info || !info.matchedCount) {
          return { dataUrl: "", matchedCount: 0 };
        }
        if (!tab.active) await chrome.tabs.update(tabId, { active: true });
        const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format });
        return {
          dataUrl: dataUrl || "",
          crop: info.rect,
          viewport: info.viewport,
          matchedCount: info.matchedCount,
        };
      }
      if (area === "fullPage") {
        // 优先走 CDP captureBeyondViewport：单帧完整整页，避免滚动抖动和吸顶导航重复；
        // 若 DevTools 已占用调试器等原因失败，则退回滚动分页 captureVisibleTab 由宿主端拼接。
        try {
          await cdpAttach(tabId);
          try {
            const cdpRes = await cdpSend(tabId, "Page.captureScreenshot", {
              format,
              captureBeyondViewport: true,
            });
            if (cdpRes && cdpRes.data) {
              return { dataUrl: `data:image/${format};base64,${cdpRes.data}` };
            }
          } finally {
            await cdpDetach(tabId);
          }
        } catch { /* 调试器不可用或被占用，落回滚动拼接 */ }
        if (!tab.active) await chrome.tabs.update(tabId, { active: true });
        const metricsRes = await chrome.scripting.executeScript({
          target: { tabId },
          world: "MAIN",
          func: () => {
            const docEl = document.documentElement || {};
            const bodyEl = document.body || {};
            return {
              origX: window.scrollX,
              origY: window.scrollY,
              totalHeight: Math.min(30000, Math.max(docEl.scrollHeight || 0, bodyEl.scrollHeight || 0)),
              viewportWidth: window.innerWidth,
              viewportHeight: window.innerHeight,
            };
          },
        });
        const m = (metricsRes && metricsRes[0] && metricsRes[0].result) || {};
        const totalH = Number(m.totalHeight || 0);
        const vpH = Math.max(1, Number(m.viewportHeight || 800));
        const tiles = [];
        try {
          let targetY = 0;
          for (let step = 0; step < 25; step += 1) {
            const scrolledRes = await chrome.scripting.executeScript({
              target: { tabId },
              world: "MAIN",
              func: async (y) => {
                window.scrollTo(0, y);
                await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
                return window.scrollY;
              },
              args: [targetY],
            });
            const actualY = Number((scrolledRes && scrolledRes[0] && scrolledRes[0].result) ?? targetY);
            if (step > 0) await new Promise((r) => setTimeout(r, 520));
            const sliceUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format });
            tiles.push({ y: actualY, dataUrl: sliceUrl || "" });
            if (actualY + vpH >= totalH || targetY + vpH >= totalH) break;
            targetY = actualY + vpH;
          }
        } finally {
          await chrome.scripting.executeScript({
            target: { tabId },
            world: "MAIN",
            func: (x, y) => window.scrollTo(x, y),
            args: [Number(m.origX || 0), Number(m.origY || 0)],
          }).catch(() => {});
        }
        return {
          tiles,
          totalHeight: totalH,
          viewportWidth: Number(m.viewportWidth || 0),
          viewportHeight: vpH,
        };
      }
      // 视口截图也必须绑定目标 tabId：captureVisibleTab 拍的是窗口前台页，
      // 直接用会在后台流程会话时拍到用户正在看的另一个页面。优先走 CDP 定向截图，
      // 不抢前台；调试通道不可用时才激活目标页作为兜底。
      // 真机实测：默认 Page.captureScreenshot（fromSurface）在目标页处于后台时会截到
      // 窗口的前台页（红页截出蓝页像素）。用 captureBeyondViewport + 当前视口 clip
      // 强制渲染目标页自身、只裁视口；scale 取 devicePixelRatio 保持与旧图同像素尺寸。
      try {
        await cdpAttach(tabId, "screenshot");
        try {
          const dprRes = await chrome.scripting.executeScript({
            target: { tabId },
            world: "MAIN",
            func: () => Number(window.devicePixelRatio || 1),
          });
          const dpr = Math.max(1, Number((dprRes && dprRes[0] && dprRes[0].result) || 1));
          const metrics = await cdpSend(tabId, "Page.getLayoutMetrics");
          const view = (metrics && (metrics.cssVisualViewport || metrics.visualViewport)) || {};
          const width = Math.max(1, Math.ceil(Number(view.clientWidth || 0)));
          const height = Math.max(1, Math.ceil(Number(view.clientHeight || 0)));
          const cdpRes = await cdpSend(tabId, "Page.captureScreenshot", {
            format,
            captureBeyondViewport: true,
            clip: {
              x: Number(view.pageX || 0),
              y: Number(view.pageY || 0),
              width,
              height,
              scale: dpr,
            },
          });
          if (cdpRes && cdpRes.data) {
            return { dataUrl: `data:image/${format};base64,${cdpRes.data}` };
          }
        } finally {
          await cdpDetach(tabId, "screenshot");
        }
      } catch { /* 调试器不可用：回退到激活目标页后拍视口 */ }
      if (!tab.active) await chrome.tabs.update(tabId, { active: true });
      const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format });
      return { dataUrl: dataUrl || "" };
    }
    case "page.call":
      return await pageCall(args);
    case "page.eval":
      return await pageEval(args);
    case "cdp.click":
      // 真事件点击：浏览器自己生成 mousedown/mouseup/click（isTrusted=true），
      // 不经过 OS 输入队列 ⇒ 不受 EDR 对合成输入的拦截影响。
      return await cdpClick(args);
    case "cdp.hover":
      // 真事件悬停：只派发 mouseMoved，触发 CSS :hover / mouseover（isTrusted=true）。
      return await cdpHover(args);
    case "cdp.upload":
      return await cdpUpload(args);
    case "cdp.handleDialog":
      return await cdpHandleDialog(args);
    case "network.start":
      return await networkStart(args);
    case "network.getResponses":
      return await networkGetResponses(args);
    case "network.stop":
      return await networkStop(args);
    case "downloads.save":
      return await downloadsSave(args);
    case "cookies.getAll": {
      const filter = {};
      for (const key of ["url", "name", "domain", "path"]) {
        if (args[key]) filter[key] = args[key];
      }
      const url = args.url || await tabUrl(args.tabId);
      if (url && !filter.url) filter.url = url;
      return { cookies: await chrome.cookies.getAll(filter) };
    }
    case "cookies.get": {
      const url = args.url || await tabUrl(args.tabId);
      const cookie = await chrome.cookies.get({ url, name: args.name });
      return { value: cookie ? cookie.value : null };
    }
    case "cookies.set": {
      let count = 0;
      const url = args.url || await tabUrl(args.tabId);
      for (const cookie of args.cookies || []) {
        await chrome.cookies.set({ ...cookie, url: cookie.url || url });
        count += 1;
      }
      return { count };
    }
    case "cookies.remove": {
      const url = args.url || await tabUrl(args.tabId);
      if (!args.name) {
        const all = await chrome.cookies.getAll({ url });
        let count = 0;
        for (const cookie of all) {
          const removed = await chrome.cookies.remove({ url, name: cookie.name });
          if (removed) count += 1;
        }
        return { count };
      }
      const removed = await chrome.cookies.remove({ url, name: args.name });
      return { count: removed ? 1 : 0 };
    }
    default:
      throw new Error(`unsupported op: ${cmd.op}`);
  }
}

// 建标签页：浏览器处于「后台驻留但无窗口」时（Edge/Chrome 的 --no-startup-window，
// 用户把窗口全关了但进程还在、扩展 SW 仍在线），chrome.tabs.create 会抛 Chromium 的
// "No current window"。此时退化为新建窗口，保证「打开网页」在无窗口状态下也能用。
async function createTab(args) {
  const url = args.url;
  const active = args.active !== false;
  try {
    return await chrome.tabs.create({ url, active });
  } catch (err) {
    const message = String((err && err.message) || err);
    if (!/No current window/i.test(message)) throw err;
    const win = await chrome.windows.create({ url, focused: active });
    const tabs = (win && win.tabs) || (await chrome.tabs.query({ windowId: win.id }));
    const tab = tabs && tabs[0];
    if (!tab) throw new Error("no tab after creating window");
    return tab;
  }
}

// 页面 DOM 原语：注入主 world 执行（规避扩展 CSP 对 eval 的限制，不依赖 content script 注入时机）
async function pageCall(args) {
  const tabId = Number(args.tabId);
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    world: "MAIN",
    func: domOp,
    args: [{ selector: args.selector || "", method: args.method, args: args.args || {} }],
  });
  return (results && results[0] && results[0].result) || { matchedCount: 0, result: null };
}

async function domOp(payload) {
  const { selector, method, args } = payload;
  // M105：选择器前缀是协议的一部分（不扩 page.call 参数面，测试桩保持可用）：
  //   `xpath:` → document.evaluate；`shadow:` → 按 ::shadow 逐 shadowRoot 穿透；
  //   其它（含主 css）仍走 querySelectorAll。未知前缀按原样进 CSS 查询，由浏览器报错。
  // ADR 0026 / S7.3：关联父元素 scope——给定 scopeSelector 时先在文档里找到父元素，
  // 之后所有定位（css/xpath/shadow）都只在父元素子树内进行；父元素找不到 ⇒ 空命中集
  // （上层报 ELEMENT_NOT_FOUND），绝不退化成全文档搜索——那会把「这一行里的按钮」点成
  // 别行的同名按钮，静默点错。
  const scopeParent = (() => {
    const raw = args && args.scopeSelector;
    if (!raw || typeof raw !== "string") return document;
    const found = document.querySelector(raw.replace(/^xpath:/, ""));
    return found || null;
  })();
  const query = (sel) => {
    if (!sel || !scopeParent) return [];
    if (sel.startsWith("xpath:")) {
      try {
        const snapshot = document.evaluate(
          sel.replace(/^xpath:/, ""), scopeParent, null, 5 /* ORDERED_NODE_SNAPSHOT_TYPE */, null,
        );
        const out = [];
        for (let i = 0; i < snapshot.snapshotLength; i += 1) out.push(snapshot.snapshotItem(i));
        return out;
      } catch {
        return [];
      }
    }
    if (sel.startsWith("shadow:")) {
      const parts = sel.replace(/^shadow:/, "").split("::shadow")
        .map((part) => part.trim()).filter(Boolean);
      let roots = [scopeParent];
      for (let i = 0; i < parts.length; i += 1) {
        const found = [];
        for (const scope of roots) {
          for (const node of scope.querySelectorAll(parts[i])) {
            // 最后一段取目标本身；前面各段只负责穿透到下一层 shadowRoot。
            if (i === parts.length - 1 || node.shadowRoot) {
              found.push(i === parts.length - 1 ? node : node.shadowRoot);
            }
          }
        }
        roots = found;
        if (!roots.length) return [];
      }
      return roots;
    }
    return Array.from(scopeParent.querySelectorAll(sel));
  };
  const fire = (el, type, init) => {
    el.dispatchEvent(new (type.startsWith("key") ? KeyboardEvent : MouseEvent)(type, init));
  };
  // [input-helpers:start]
  // 纯函数区：scripts/check_input_helpers.mjs 按标记抽取求值（标记独占一行便于切片）
  // 输入模式归一化：fill（别名 set）/ type / clipboard；未知值按 fill（与 manifest 默认一致）
  const inputMode = (raw) => {
    const value = String(raw == null ? "" : raw).trim().toLowerCase();
    if (value === "set") return "fill";
    if (["fill", "type", "clipboard"].includes(value)) return value;
    return "fill";
  };
  // 逐字间隔：非数字/负数一律 0（不因脏数据卡死），上限 5s 防误配
  const inputGapMs = (raw) => {
    const value = Number(raw);
    if (!Number.isFinite(value) || value <= 0) return 0;
    return Math.min(value, 5000);
  };
  // [input-helpers:end]
  // [precheck-helpers:start]
  // 纯函数区：scripts/check_precheck_helpers.mjs 按标记抽取求值（标记独占一行便于切片）。
  // M28 S2 执行前预检：命中元素但**不可安全操作**时必须显式失败，绝不静默点到遮罩层上。
  const PRECHECK_MESSAGES = {
    ELEMENT_NOT_VISIBLE: "目标元素不可见（display/visibility/opacity 隐藏、零尺寸或不在视口内）",
    ELEMENT_DISABLED: "目标元素处于禁用状态（disabled / aria-disabled / inert）",
    ELEMENT_COVERED: "目标元素被其它元素遮挡，点击会落在遮挡者身上",
  };
  // 元素可见性判定——**单一事实来源**（M32）。
  //
  // 此前这里是全扩展唯一一份可见性判定，但只查「有 client rects + 非 visibility:hidden/display:none」；
  // 而 `count`（waitFor 用它当命中信号）另有一份更宽松的同名实现。两份口径不一致，于是
  // `opacity: 0` 或落在视口外的元素会让 `waitFor(state=visible)` 判定「等到了」，
  // 紧接着的点击却报 `ELEMENT_NOT_VISIBLE`——**同一个词在两步里意思不同**，是最难排查的一类不一致。
  //
  // 现在统一到这个严格口径（比旧的 count 版严，与旧 precheck 版等价），`count` 复用它：
  // 去掉 `checkOpacity` 以外的项都是在「说可见但其实点不到」，而 waitFor 的全部价值就是
  // 「等到能操作」——宽松判定会让它给出假的绿灯。
  const isElementVisible = (el) => {
    if (!el || el.isConnected !== true) return false;
    const rects = el.getClientRects ? el.getClientRects() : null;
    if (!rects || rects.length === 0) return false;
    const style = window.getComputedStyle(el);
    if (style.visibility === "hidden" || style.display === "none") return false;
    if (typeof el.checkVisibility === "function") {
      // checkOpacity 覆盖 `opacity: 0`（以及祖先链上的 opacity:0）；
      // checkVisibilityCSS 覆盖 visibility/display（比上面两行更完整，但保留它们是
      // 为了在旧内核没有 checkVisibility 时仍有兜底）。
      if (!el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    }
    const rect = rects[0];
    return rect.width > 0 && rect.height > 0;
  };
  // 可操作动作：只有这些 method 需要预检（读取类 getText/getPosition 等照旧允许读隐藏元素）
  const precheckRequired = (raw) => {
    const value = String(raw == null ? "" : raw).trim().toLowerCase();
    // actionPoint：CDP 通道只取坐标（事件由 background 的 Input.dispatchMouseEvent 派发），
    // 必须走同一套预检，否则「判定可点」与「实际派发点」会分成两套口径。
    // ★ 这里比对的是 value（已 toLowerCase），所以必须是全小写 "actionpoint"；
    // 写成驼峰会静默不命中 → actionPoint 恒 null → CDP 一律报 ELEMENT_NOT_VISIBLE。
    return ["click", "hover", "input", "select", "check", "drag", "actionpoint"].includes(value);
  };
  // 元素是否禁用：原生 disabled + ARIA 语义 + inert 子树（继承祖先可用 closest 判定）
  const isDisabledElement = (el) => {
    if (!el) return false;
    if (el.disabled === true) return true;
    if (String(el.getAttribute && el.getAttribute("aria-disabled") || "").toLowerCase() === "true") {
      return true;
    }
    if (el.closest && el.closest("[inert]")) return true;
    return false;
  };
  // 元素是否被视口内其它元素遮挡：取**即将点击的那个点**做 elementFromPoint 包含性判定。
  // 返回 null 表示未被遮挡；否则返回遮挡者的可读描述（写进 details，便于排查）。
  // `point` 缺省时退回元素中心（保持旧行为）；M29 起 click 会传入实际点击点——
  // 「按中心判遮挡、按随机点落点击」会让遮挡判定形同虚设。
  const coveringElement = (el, rects, point) => {
    if (!el || typeof document.elementFromPoint !== "function") return null;
    const rect = (rects && rects[0]) || (el.getBoundingClientRect ? el.getBoundingClientRect() : null);
    if (!rect || !(rect.width > 0) || !(rect.height > 0)) return null;
    const x = point && Number.isFinite(point.x) ? point.x : rect.left + rect.width / 2;
    const y = point && Number.isFinite(point.y) ? point.y : rect.top + rect.height / 2;
    if (x < 0 || y < 0 || x > window.innerWidth || y > window.innerHeight) return null;
    const top = document.elementFromPoint(x, y);
    if (!top || top === el || el.contains(top) || top.contains(el)) return null;
    return {
      tag: String(top.tagName || "").toLowerCase(),
      id: String(top.id || ""),
      className: String((typeof top.className === "string" ? top.className : "") || "").slice(0, 120),
    };
  };
  // 预检总入口：通过 → null；不通过 → { code, message, ... }（code 用稳定错误码）
  const elementPrecheck = (el) => {
    if (!el || el.isConnected !== true) {
      return { code: "ELEMENT_NOT_FOUND", message: "目标元素已从页面移除" };
    }
    if (isDisabledElement(el)) {
      return { code: "ELEMENT_DISABLED", message: PRECHECK_MESSAGES.ELEMENT_DISABLED };
    }
    // 可见性判定复用 `isElementVisible`（M32 统一口径）——预检与 count/waitFor
    // 现在问的是同一个问题，不会再出现「waitFor 说可见、预检说不可见」。
    if (!isElementVisible(el)) {
      return { code: "ELEMENT_NOT_VISIBLE", message: PRECHECK_MESSAGES.ELEMENT_NOT_VISIBLE };
    }
    return null;
  };
  // [precheck-helpers:end]
  // [url-prefix-helpers:start]
  // 纯函数区：scripts/check_url_prefix_helpers.mjs 按标记抽取求值（标记独占一行便于切片）。
  // 「智能识别并补充地址前缀(http:// 或 https://)」——对标影刀「获取元素信息」同名选项，
  // 按维护者定案**只对 infoType=href 生效**。HTTP 前缀的判据与 host 侧同口径
  // （`browser.py` 的 `_SCHEME_RE`：`^[a-zA-Z][a-zA-Z0-9+.-]*:`）。
  // 五种形态各有归处，逐条可测：
  //   ① 已有协议头（http/https/file/data/about/…）→ 原样返回；
  //   ② 空值/纯空白 → 返回空串（不做「这串文本看着像网址」的猜测，见 manifest 描述）；
  //   ③ 以 `//` 开头（协议相对）→ 补「当前页面协议 + :」；
  //   ④ 以 `/` `.` `#` `?` 开头（相对引用）→ 用**浏览器解析后的绝对地址**（调用方传 el.href），
  //      传不进来才退回原值（补前缀反而会把 `/next` 拼成 `https:///next`）；
  //   ⑤ 其余（裸域名/裸文本地址）→ 补「当前页面协议 + //」。
  // 补哪个协议按**当前页面**协议：页面是 http 就补 http，其余（https/file/…）一律 https。
  const completeUrlPrefix = (raw, resolved, pageProtocol) => {
    const text = String(raw == null ? "" : raw).trim();
    if (!text) return "";
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(text)) return text;
    const scheme = String(pageProtocol) === "http:" ? "http:" : "https:";
    if (text.startsWith("//")) return scheme + text;
    if (/^[./#?]/.test(text)) return String(resolved || text);
    return scheme + "//" + text;
  };
  // [url-prefix-helpers:end]
  // [click-helpers:start]
  // 纯函数区：scripts/check_click_helpers.mjs 按标记抽取求值（标记独占一行便于切片）。
  // M29：`browser.click` 的 `simulateHuman` / `clickPosition` 此前**声明了不生效**；
  // 这里把「点哪个坐标」「要不要走事件链」「修饰键怎么映射」钉死成可测的纯函数。
  // 点击点：center=元素几何中心；random=元素内「偏中心带」随机点（避开 1px 边框与内边距边沿）。
  // 一律裁剪进「元素矩形 ∩ 视口」——两者不相交时返回 null（调用方按不可见报错）。
  // 之所以必须裁剪：scrollIntoView 只保证元素**与视口相交**（可能有一半在视口外），
  // 直接按元素坐标派发事件会把点落在视口外，等于点了个不存在的坐标。
  const CLICK_POINT_BAND = 0.35; // random 落在中心 ±35%（即 0.15~0.85 区间）
  const clampNumber = (value, low, high) => Math.min(Math.max(value, low), high);
  // 位置归一化：manifest 只有 center/random，其余值（含缺省）按 center
  const clickPositionMode = (raw) =>
    String(raw == null ? "" : raw).trim().toLowerCase() === "random" ? "random" : "center";
  const clickPoint = (position, rect, rand, viewport) => {
    if (!rect) return null;
    const maxX = Math.max(Number(viewport && viewport.width ? viewport.width : 0) - 1, 0);
    const maxY = Math.max(Number(viewport && viewport.height ? viewport.height : 0) - 1, 0);
    const left = clampNumber(rect.left, 0, maxX);
    const top = clampNumber(rect.top, 0, maxY);
    const right = clampNumber(rect.right == null ? rect.left + rect.width : rect.right, 0, maxX);
    const bottom = clampNumber(rect.bottom == null ? rect.top + rect.height : rect.bottom, 0, maxY);
    if (!(right > left) || !(bottom > top)) return null;
    const random = clickPositionMode(position) === "random";
    const roll = typeof rand === "function" ? rand : Math.random;
    const ratio = () => {
      if (!random) return 0.5;
      const raw = Number(roll());
      const unit = Number.isFinite(raw) ? clampNumber(raw, 0, 1) : 0;
      return 0.5 - CLICK_POINT_BAND + 2 * CLICK_POINT_BAND * unit;
    };
    return {
      x: Math.round(left + (right - left) * ratio()),
      y: Math.round(top + (bottom - top) * ratio()),
    };
  };
  // 修饰键归一化：manifest 的枚举是 Alt/Ctrl/Shift/Win，而 DOM 事件字段是
  // altKey/ctrlKey/metaKey/shiftKey——"Ctrl"/"Win" 必须映射到 ctrlKey/metaKey，
  // 否则用户勾了「Ctrl」却一个修饰键都没生效（此前的静默漂移）。
  const modifierFlags = (modifiers) => {
    const flags = { altKey: false, ctrlKey: false, metaKey: false, shiftKey: false };
    for (const item of Array.isArray(modifiers) ? modifiers : []) {
      const name = String(item == null ? "" : item).trim().toLowerCase();
      if (name === "alt") flags.altKey = true;
      else if (name === "ctrl" || name === "control") flags.ctrlKey = true;
      else if (name === "win" || name === "meta" || name === "cmd" || name === "command") {
        flags.metaKey = true;
      } else if (name === "shift") flags.shiftKey = true;
    }
    return flags;
  };
  // simulateHuman：manifest 默认 true。只有**显式** false（含字符串 "false"）才走最短路径
  const simulateHumanEnabled = (raw) =>
    String(raw == null ? "" : raw).trim().toLowerCase() !== "false";
  // 是否走最短路径 el.click()：仅当显式关掉「模拟人工」，且参数面上没有 el.click() 表达不了的东西
  // （右键/中键、辅助键、双击）。**这些情况下仍走事件链**——静默忽略参数就是新的漂移。
  const useProgrammaticClick = (simulateHuman, button, modifiers, clickType) =>
    !simulateHumanEnabled(simulateHuman) &&
    String(button == null ? "left" : button).trim().toLowerCase() === "left" &&
    (Array.isArray(modifiers) ? modifiers.length === 0 : true) &&
    String(clickType == null ? "single" : clickType).trim().toLowerCase() === "single";
  const applyPointOffset = (point, offsetX, offsetY) => {
    if (!point) return null;
    const ox = Number(offsetX);
    const oy = Number(offsetY);
    return {
      x: Math.round(point.x + (Number.isFinite(ox) ? ox : 0)),
      y: Math.round(point.y + (Number.isFinite(oy) ? oy : 0)),
    };
  };
  const hasPointOffset = (offsetX, offsetY) =>
    (Number(offsetX) || 0) !== 0 || (Number(offsetY) || 0) !== 0;
  // [click-helpers:end]
  const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const pressEnter = (el) => {
    const enter = { key: "Enter", code: "Enter", keyCode: 13, bubbles: true };
    fire(el, "keydown", enter);
    fire(el, "keypress", enter);
    fire(el, "keyup", enter);
    if (el.form && el.form.requestSubmit) el.form.requestSubmit();
  };
  const clickElement = (el) => {
    const init = { bubbles: true, cancelable: true, view: window, button: 0 };
    fire(el, "mousedown", init);
    if (el.focus) el.focus();
    fire(el, "mouseup", init);
    fire(el, "click", init);
  };
  const selectAll = (el) => {
    if (typeof el.select === "function") {
      el.select();
      return;
    }
    const range = document.createRange();
    range.selectNodeContents(el);
    const selection = window.getSelection();
    if (selection) {
      selection.removeAllRanges();
      selection.addRange(range);
    }
  };
  // 注入粘贴：beforeinput(insertFromPaste)/paste（带 DataTransfer）→ 校验内容是否变化；
  // 未变化再退 execCommand('insertText')；仍未变化返回 false（调用方显式失败）。
  const injectPaste = (el, text) => {
    const snapshot = () => (el.value == null ? el.innerText : String(el.value));
    const before = snapshot();
    let dataTransfer = null;
    try {
      dataTransfer = new DataTransfer();
      dataTransfer.setData("text/plain", text);
    } catch (error) {
      dataTransfer = null;
    }
    if (dataTransfer) {
      try {
        el.dispatchEvent(
          new InputEvent("beforeinput", {
            bubbles: true,
            cancelable: true,
            inputType: "insertFromPaste",
            data: text,
            dataTransfer,
          }),
        );
        el.dispatchEvent(
          new ClipboardEvent("paste", {
            bubbles: true,
            cancelable: true,
            clipboardData: dataTransfer,
          }),
        );
      } catch (error) {
        /* 构造失败（老内核）落回 execCommand 路径 */
      }
      if (snapshot() !== before) {
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      }
    }
    try {
      document.execCommand("insertText", false, text);
    } catch (error) {
      return false;
    }
    if (snapshot() !== before) {
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    }
    return false;
  };

  if (method === "count") {
    let list = query(selector);
    // 复用 `isElementVisible`（M32 统一口径）：这里的计数是 `waitFor(state=visible)`
    // 的命中信号，必须与动作命令预检问同一个问题。
    if (args.visible) list = list.filter(isElementVisible);
    return { matchedCount: list.length, result: list.length };
  }
  if (method === "scroll") {
    const target = selector ? query(selector)[0] || null : null;
    if (selector && !target) return { matchedCount: 0, result: null };
    const behavior = args.smooth ? "smooth" : "auto";
    const position = args.position || "bottom";
    const host = target || window;
    const scroller = target || document.documentElement;
    if (position === "top") host.scrollTo({ top: 0, behavior });
    else if (position === "point") host.scrollTo({ top: args.y || 0, left: args.x || 0, behavior });
    else if (position === "page") host.scrollBy({ top: target ? host.clientHeight : window.innerHeight, behavior });
    else host.scrollTo({ top: scroller.scrollHeight, behavior });
    return {
      matchedCount: target ? 1 : 1,
      result: target ? host.scrollTop : window.scrollY,
    };
  }
  if (method === "queryAll") {
    const list = selector ? query(selector) : [];
    // 属性模式：href/src 这类必须先过 URL 解析的内容，交给指令取属性值，
    // 流程里就不必为「读链接」再写一段 page.eval。属性不存在按空串返回，
    // 与文本模式下 innerText 缺省的口径一致。
    const attributeName = String((args && args.attributeName) || "");
    const items = list.map((n) => {
      if (attributeName) {
        const value = typeof n.getAttribute === "function" ? n.getAttribute(attributeName) : null;
        return value == null ? "" : String(value);
      }
      return (n.innerText == null ? n.textContent : n.innerText) || "";
    });
    return { matchedCount: items.length, result: items };
  }
  if (method === "pressKey") {
    // 合成键盘事件（isTrusted=false）：与原本在页面脚本里手写的 KeyboardEvent 等价，
    // 能触发页面自己的 keydown 处理器（如弹层按 Esc 关闭）；原生浏览器弹窗不吃合成事件。
    const raw = String((args && args.keys) || "Escape").trim();
    const key = raw.length === 1 ? raw : raw.charAt(0).toUpperCase() + raw.slice(1);
    const codes = {
      Escape: { code: "Escape", keyCode: 27 },
      Enter: { code: "Enter", keyCode: 13 },
      Tab: { code: "Tab", keyCode: 9 },
      " ": { code: "Space", keyCode: 32 },
      ArrowUp: { code: "ArrowUp", keyCode: 38 },
      ArrowDown: { code: "ArrowDown", keyCode: 40 },
    };
    const normalized = codes[key] || { code: key, keyCode: 0 };
    const init = {
      key: key === " " ? " " : key,
      code: normalized.code,
      keyCode: normalized.keyCode,
      which: normalized.keyCode,
      bubbles: true,
      cancelable: true,
    };
    const targets = selector
      ? query(selector)
      : [document, document.body].filter(Boolean);
    targets.forEach((target) => {
      fire(target, "keydown", init);
      fire(target, "keyup", init);
    });
    return { matchedCount: targets.length, result: targets.length };
  }
  if (method === "getScrollPosition") {
    // M53：除当前位置外，额外如实回带**可滚动内容总长**（scrollWidth/scrollHeight），
    // 供「底部位置（即滚动条长度）」口径使用。轴向与口径的选取**不在这里做**——
    // 扩展只报数，host 侧 `browser.py::_scroll_position_value` 是唯一权威（两套算法会漂移）。
    const target = selector ? query(selector)[0] || null : null;
    if (selector && !target) return { matchedCount: 0, result: null };
    if (target) {
      return {
        matchedCount: 1,
        result: {
          scrollX: target.scrollLeft || 0,
          scrollY: target.scrollTop || 0,
          scrollWidth: target.scrollWidth || 0,
          scrollHeight: target.scrollHeight || 0,
        },
      };
    }
    // 整页滚动：文档内容总长取 documentElement 与 body 的较大者
    // （quirks 模式下 documentElement.scrollHeight 会小于 body 的）。
    const docEl = document.documentElement || {};
    const bodyEl = document.body || {};
    return {
      matchedCount: 1,
      result: {
        scrollX: window.scrollX,
        scrollY: window.scrollY,
        scrollWidth: Math.max(docEl.scrollWidth || 0, bodyEl.scrollWidth || 0),
        scrollHeight: Math.max(docEl.scrollHeight || 0, bodyEl.scrollHeight || 0),
      },
    };
  }

  const list = selector ? query(selector) : [];
  // ADR 0026 S4：元素对象（ElementValue）按 index 取命中集里的指定项。
  // 默认 0 保持既有行为；index 越界视为未命中，交上层报 ELEMENT_NOT_FOUND，
  // 绝不回退第 0 个——那会把「点错标题」伪装成成功。
  const matchIndex = Number((args && args.matchIndex) || 0);
  const el = list[matchIndex] || null;
  const matchedCount = list.length;
  if (!el || matchedCount === 0) return { matchedCount: 0, result: null };

  // 可操作动作先让元素进入视口：预检的「在视口内 / 未被遮挡」必须在滚动后再判，
  // 否则元素刚被选中就因落在视口外而误报不可见。滚动后再跑 elementPrecheck。
  // 滚动没把它带进视口（多为祖先容器 overflow 裁剪或滚动被拦截）→ 直接报不可见，
  // 绝不带着错误坐标继续点（否则「点击」会落在视口内的其它元素上，静默点错）。
  // M29：这里同时算出**实际要点击的那个点**（click 按 manifest 的 clickPosition 选点，
  // 其余动作取中心），该点既用于遮挡判定、也用于派发事件坐标——判定与落点必须是同一个点。
  let actionPoint = null;
  if (precheckRequired(method)) {
    el.scrollIntoView({ block: "center", inline: "nearest" });
    const rect = el.getBoundingClientRect();
    actionPoint = clickPoint(
      // actionPoint 是 CDP 通道的「只要坐标、不要合成事件」分支：选点口径必须与 click 完全一致，
      // 否则「判定是否被遮挡的点」和「真正派发鼠标事件的点」会变成两个点。
      method === "click" || method === "actionPoint" ? args.clickPosition : "center",
      rect,
      Math.random,
      { width: window.innerWidth, height: window.innerHeight },
    );
    if (!actionPoint) {
      return {
        matchedCount,
        result: null,
        precheck: { code: "ELEMENT_NOT_VISIBLE", message: PRECHECK_MESSAGES.ELEMENT_NOT_VISIBLE },
      };
    }
    const failed = elementPrecheck(el);
    if (failed) return { matchedCount, result: null, precheck: failed };
    const blocker = coveringElement(el, el.getClientRects(), actionPoint);
    if (blocker) {
      const label = [
        blocker.tag,
        blocker.id ? `#${blocker.id}` : "",
        blocker.className ? `.${blocker.className.trim().split(/\s+/).join(".")}` : "",
      ].join("");
      return {
        matchedCount,
        result: null,
        precheck: {
          code: "ELEMENT_COVERED",
          message: PRECHECK_MESSAGES.ELEMENT_COVERED,
          blockedBy: blocker,
          blockedByLabel: label,
        },
      };
    }
    if ((method === "click" || method === "actionPoint") && hasPointOffset(args.offsetX, args.offsetY)) {
      actionPoint = applyPointOffset(actionPoint, args.offsetX, args.offsetY);
    }
  }

  switch (method) {
    case "getPosition": {
      const r = el.getBoundingClientRect();
      return { matchedCount, result: { x: r.x, y: r.y, width: r.width, height: r.height } };
    }
    case "actionPoint": {
      // 只回带坐标，不派发任何事件：真正的鼠标事件由 background 走 chrome.debugger 的
      // Input.dispatchMouseEvent 生成（事件由浏览器自己发，isTrusted=true）。
      if (!actionPoint) {
        return {
          matchedCount,
          result: null,
          precheck: { code: "ELEMENT_NOT_VISIBLE", message: PRECHECK_MESSAGES.ELEMENT_NOT_VISIBLE },
        };
      }
      return { matchedCount, result: { x: actionPoint.x, y: actionPoint.y } };
    }
    case "getSelectOptions": {
      const options = Array.from(el.options || []).map((o, index) => ({
        index, value: o.value || "", label: o.label || o.text || "", selected: !!o.selected,
      }));
      return { matchedCount, result: { options, count: options.length } };
    }
    case "setValue": {
      const way = args.setWay || "value";
      const value = args.value == null ? "" : String(args.value);
      if (way === "innerText") el.innerText = value;
      else if (way === "innerHTML") el.innerHTML = value;
      else { el.value = value; el.dispatchEvent(new Event("input", { bubbles: true })); }
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { matchedCount, result: true };
    }
    case "setAttribute": {
      el.setAttribute(String(args.name || ""), String(args.value == null ? "" : args.value));
      return { matchedCount, result: true };
    }
    case "drag": {
      const srcRect = el.getBoundingClientRect();
      const sx = srcRect.x + srcRect.width / 2;
      const sy = srcRect.y + srcRect.height / 2;
      const ox = Number(args.offsetX) || 0;
      const oy = Number(args.offsetY) || 0;
      const targetSel = String(args.targetSelector || "");
      let target = null;
      let endX = sx + ox;
      let endY = sy + oy;
      if (targetSel) {
        target = query(targetSel)[0] || null;
        if (!target) return { matchedCount: 0, targetMissing: true, result: null };
        const dstRect = target.getBoundingClientRect();
        endX = dstRect.x + dstRect.width / 2 + ox;
        endY = dstRect.y + dstRect.height / 2 + oy;
      } else {
        target = document.elementFromPoint(endX, endY) || el;
      }
      const steps = 8;
      const dx = (endX - sx) / steps;
      const dy = (endY - sy) / steps;
      const base = { bubbles: true, cancelable: true, view: window };
      fire(el, "pointerdown", { ...base, clientX: sx, clientY: sy });
      fire(el, "mousedown", { ...base, button: 0, clientX: sx, clientY: sy });
      for (let i = 1; i <= steps; i += 1) {
        const cx = sx + dx * i;
        const cy = sy + dy * i;
        const evt = new MouseEvent("mousemove", { ...base, clientX: cx, clientY: cy, button: 0 });
        fire(el, "pointermove", { ...base, clientX: cx, clientY: cy });
        (document.elementFromPoint(cx, cy) || el).dispatchEvent(evt);
      }
      fire(target, "pointerup", { ...base, clientX: endX, clientY: endY });
      fire(target, "mouseup", { ...base, button: 0, clientX: endX, clientY: endY });
      fire(target, "drop", { ...base, clientX: endX, clientY: endY });
      return { matchedCount, result: true };
    }
    case "click": {
      el.scrollIntoView({ block: "center", inline: "nearest" });
      const button = args.button === "right" ? 2 : (args.button === "middle" ? 1 : 0);
      const modifiers = args.modifiers || [];
      // 坐标与遮挡判定用同一个点（actionPoint 在预检块里算好）；
      // 此前事件完全没有坐标（clientX/clientY 恒为 0），按坐标做区域判断的页面会读到假数据。
      const point = actionPoint || { x: 0, y: 0 };
      if (
        !hasPointOffset(args.offsetX, args.offsetY) &&
        useProgrammaticClick(args.simulateHuman, args.button, modifiers, args.clickType)
      ) {
        // 最短路径（simulateHuman=false 且是普通左键单击、无偏移）：直接触发激活行为，不派发 mousedown/mouseup
        el.click();
        return { matchedCount, result: true };
      }
      const init = {
        bubbles: true,
        cancelable: true,
        button,
        view: window,
        clientX: point.x,
        clientY: point.y,
      };
      Object.assign(init, modifierFlags(modifiers));
      if (button === 2) fire(el, "contextmenu", init);
      fire(el, "mousedown", init);
      fire(el, "mouseup", init);
      if (args.clickType === "double") {
        fire(el, "click", init);
        fire(el, "dblclick", init);
      } else {
        fire(el, "click", init);
      }
      return { matchedCount, result: true };
    }
    case "hover": {
      el.scrollIntoView({ block: "center", inline: "nearest" });
      const init = { bubbles: true, cancelable: true, view: window };
      fire(el, "mouseover", init);
      fire(el, "mouseenter", { bubbles: false, view: window });
      fire(el, "mousemove", init);
      return { matchedCount, result: true };
    }
    case "input": {
      el.scrollIntoView({ block: "center", inline: "nearest" });
      const text = args.text == null ? "" : String(args.text);
      const mode = inputMode(args.mode);
      const readVal = () => String(el.value == null ? (el.innerText || "") : el.value);
      const initialBefore = readVal();
      const expected = args.append ? initialBefore + text : text;
      const verifyEnabled = !!args.verifyInput;
      const maxRetries = verifyEnabled ? Math.max(0, Math.min(10, Number(args.retryCount ?? 3) || 0)) : 0;
      const setNativeValue = (targetEl, val) => {
        const proto = Object.getPrototypeOf(targetEl);
        const desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
        if (desc && typeof desc.set === "function") {
          desc.set.call(targetEl, val);
        } else {
          targetEl.value = val;
        }
      };
      if (args.clickBeforeInput) clickElement(el);
      if (el.focus) el.focus();
      for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
        if (mode === "clipboard") {
          if (!args.append) selectAll(el);
          const accepted = injectPaste(el, text);
          if (!accepted) {
            return {
              matchedCount,
              result: null,
              inputRejected: true,
              message:
                "该元素未接受剪贴板粘贴注入（可能只接受真实粘贴或按键输入）；"
                + "请改用「直接填写」或「逐字模拟人工输入」模式",
            };
          }
        } else if (mode === "fill") {
          const base = args.append ? initialBefore : "";
          setNativeValue(el, base + text);
          el.dispatchEvent(new Event("input", { bubbles: true }));
          el.dispatchEvent(new Event("change", { bubbles: true }));
        } else {
          if (el.value != null) {
            setNativeValue(el, args.append ? initialBefore : "");
          }
          const gap = inputGapMs(args.keyIntervalMs);
          const chars = Array.from(text);
          for (let index = 0; index < chars.length; index += 1) {
            const ch = chars[index];
            fire(el, "keydown", { key: ch, bubbles: true });
            setNativeValue(el, (el.value || "") + ch);
            el.dispatchEvent(new Event("input", { bubbles: true }));
            fire(el, "keyup", { key: ch, bubbles: true });
            if (gap > 0 && index < chars.length - 1) await delay(gap);
          }
          el.dispatchEvent(new Event("change", { bubbles: true }));
        }
        if (!verifyEnabled || readVal() === expected) break;
        if (attempt === maxRetries) {
          return {
            matchedCount,
            result: readVal(),
            inputRejected: true,
            inputVerifyFailed: true,
            message: `输入后回读验证失败（重试 ${maxRetries} 次后内容仍与预期不一致）`,
          };
        }
        await delay(80);
      }
      if (args.pressEnter) pressEnter(el);
      return { matchedCount, result: mode === "clipboard" ? (el.value == null ? el.innerText : el.value) : (el.value == null ? null : el.value) };
    }
    case "getText": {
      const info = args.infoType || "text";
      let result = null;
      if (info === "html") result = el.innerHTML;
      else if (info === "outerHTML") result = el.outerHTML;
      else if (info === "value") result = el.value == null ? "" : String(el.value);
      else if (info === "attribute") {
        // M53「获取元素属性」：任意属性名，取不到返回空串（不区分「属性不存在」与「属性值为空」）
        result = el.getAttribute(String(args.attributeName || "")) || "";
      } else if (info === "href") result = el.getAttribute("href") || el.href || "";
      else result = el.innerText == null ? el.textContent : el.innerText;
      // 「智能补全地址前缀」只对 infoType=href 生效（维护者定案：严格对标影刀
      //「获取网页链接地址」那一项）。第二个入参给浏览器解析后的绝对地址，供相对引用那一类用。
      if (info === "href" && args.completeUrlPrefix) {
        result = completeUrlPrefix(result, el.href, location.protocol);
      }
      return { matchedCount, result: result == null ? "" : result };
    }
    case "select": {
      const by = args.selectBy || "value";
      const wanted = String(args.value == null ? "" : args.value);
      let hit = null;
      for (const option of Array.from(el.options || [])) {
        if (by === "label" && option.label === wanted) hit = option;
        else if (by === "text" && option.text === wanted) hit = option;
        else if (by === "index" && String(option.index) === wanted) hit = option;
        else if (by === "value" && option.value === wanted) hit = option;
        if (hit) break;
      }
      if (!hit) return { matchedCount: 0, result: null };
      el.value = hit.value;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { matchedCount, result: el.value };
    }
    case "check": {
      const operation = args.operation || "check";
      const before = !!el.checked;
      el.checked = operation === "check" ? true : (operation === "uncheck" ? false : !before);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      // 不要再补发 click：合成 click 在 checkbox/radio 上会触发**激活行为**（再切换
      // 一次 checked），把刚设的值翻回去——check/uncheck/toggle 三个操作曾因此全部
      // 反转（M38 S4.3 L2 真机探针实测抓住；L1 桩断言天然看不见这类病）。
      // input+change 是框架监听状态变更的标准事件面，足够了。
      return { matchedCount, result: !!el.checked };
    }
    case "dataScraping": {
      const rowSel = args.rowSelector ? String(args.rowSelector) : "";
      const colSels = Array.isArray(args.colSelectors) ? args.colSelectors.map((s) => String(s || "").trim()).filter(Boolean) : [];
      const maxRows = Math.max(0, Number(args.maxRows) || 0);
      let rowEls = [];
      if (rowSel) {
        rowEls = Array.from(el.querySelectorAll(rowSel));
      } else if (el.tagName === "TABLE") {
        rowEls = Array.from(el.querySelectorAll("tr"));
      } else {
        rowEls = Array.from(el.children || []);
      }
      if (maxRows > 0) rowEls = rowEls.slice(0, maxRows);
      const cleanText = (node) => (node ? String(node.innerText != null ? node.innerText : (node.textContent || "")).trim() : "");
      const rows = rowEls.map((row) => {
        if (colSels.length > 0) {
          return colSels.map((cs) => cleanText(row.querySelector(cs)));
        }
        if (row.tagName === "TR") {
          return Array.from(row.querySelectorAll("th, td")).map(cleanText);
        }
        const cells = Array.from(row.children || []);
        if (cells.length > 1) return cells.map(cleanText);
        return [cleanText(row)];
      });
      return { matchedCount, result: rows };
    }
    default:
      throw new Error(`unsupported page method: ${method}`);
  }
}

// 任意 JS（browser.executeScript）：支持 MAIN / ISOLATED 执行环境与可选元素选择器
async function pageEval(args) {
  const tabId = Number(args.tabId);
  const world = String(args.world || "MAIN").trim().toUpperCase() === "ISOLATED" ? "ISOLATED" : "MAIN";
  const sel = String(args.selector || "");
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    world,
    func: (code, argv, selector) => {
      const findEl = (s) => {
        if (!s) return null;
        if (s.startsWith("xpath:")) {
          try {
            const snap = document.evaluate(s.replace(/^xpath:/, ""), document, null, 5, null);
            return snap.snapshotLength > 0 ? snap.snapshotItem(0) : null;
          } catch {
            return null;
          }
        }
        if (s.startsWith("shadow:")) {
          const parts = s.replace(/^shadow:/, "").split("::shadow").map((p) => p.trim()).filter(Boolean);
          let roots = [document];
          for (let i = 0; i < parts.length; i += 1) {
            const found = [];
            for (const scope of roots) {
              for (const node of scope.querySelectorAll(parts[i])) {
                if (i === parts.length - 1 || node.shadowRoot) {
                  found.push(i === parts.length - 1 ? node : node.shadowRoot);
                }
              }
            }
            roots = found;
            if (!roots.length) return null;
          }
          return roots[0] || null;
        }
        return document.querySelector(s);
      };
      let targetEl = null;
      if (selector) {
        targetEl = findEl(selector);
        if (!targetEl) return { __notFound: true, matchedCount: 0 };
      }
      // eslint-disable-next-line no-new-func
      const fn = new Function("__RPA_ARGS__", "__RPA_EL__", `"use strict";\n${code}`);
      return { __ok: true, value: fn.call(targetEl, argv, targetEl) };
    },
    args: [String(args.script || ""), args.args || [], sel],
  });
  const out = results && results[0] ? results[0].result : null;
  if (out && out.__notFound) {
    return { result: null, matchedCount: 0, elementNotFound: true };
  }
  return { result: out && out.__ok ? out.value : null };
}

function waitComplete(tabId, timeoutMs) {
  return new Promise((resolve) => {
    const deadline = Date.now() + (timeoutMs || 30000);
    const tick = async () => {
      let tab = null;
      try {
        tab = await chrome.tabs.get(tabId);
      } catch { /* tab 已关闭 */ }
      const timedOut = Date.now() >= deadline;
      // 页面加载完成或到达超时窗口即返回；超时如实上报 completed/timedOut，
      // 供执行器按 onTimeout 策略（报错或停止加载继续）处理。
      if ((tab && tab.status === "complete") || timedOut) {
        resolve({
          id: tabId,
          url: (tab && tab.url) || "",
          title: (tab && tab.title) || "",
          status: tab ? tab.status : "unloaded",
          completed: !!(tab && tab.status === "complete"),
          timedOut,
        });
        return;
      }
      setTimeout(tick, 200);
    };
    tick();
  });
}

// 取 tab 当前 URL：cookie 等浏览器级操作需要 url 做作用域，但会话只存 tabId
async function tabUrl(tabId) {
  if (tabId == null) return "";
  try {
    const tab = await chrome.tabs.get(Number(tabId));
    return tab.url || "";
  } catch {
    return "";
  }
}

// ---------------------------------------------------------------- 焦点上报
chrome.windows.onFocusChanged.addListener(async () => {
  const focus = await focusedState();
  post({ type: "focus", focused: focus.focused, focusedAt: focus.focusedAt });
});

// popup 查询宿主身份与桥接状态（状态展示「扩展装在哪 / bridge 是否连上」）
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "rpa-ext-host-info") {
    sendResponse({
      host: hostInfo(),
      hostName: HOST_NAME,
      connected: port !== null,
      lastError: lastBridgeError,
    });
  }
  return false;
});

// ---------------------------------------------------------------- 启动
chrome.alarms.create(ALARM_NAME, { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_NAME) connect();   // SW 被回收后的兜底拉起
});
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);

connect();
