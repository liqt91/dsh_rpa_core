/* 信息板的单元格画法（VTable 是 canvas 表格，格子里的东西要自己画）。
 *
 * 为什么单独一个文件：`boards/panel.js` 保持「零 import」——判据脚本把它当脚本跑在
 * vm 沙箱里，只要一个最小 DOM 替身就能验全部交互。渲染器依赖 vrender，就放在这里，
 * 由 console.js 组装成 `cells` 注入进去。
 *
 * 两条硬约定：
 * - 所有文本都是 canvas 里 `createText` 画的，**不是 HTML**。板里的值可能来自抓取的
 *   网页文本，这层天然没有 XSS 面。
 * - 图形一律 `pickable: false`：不设的话它会吃掉鼠标事件，单元格点不进编辑器、
 *   底部「+ 新增记录」点了没反应，而且**不报错**。
 */

const STATUS_COLORS = {
  待付款: { bg: '#fff3e0', fg: '#c2410c' },
  已付款: { bg: '#e8f0ff', fg: '#1d4ed8' },
  已发货: { bg: '#e9f7ef', fg: '#047857' },
  已完成: { bg: '#eef2f6', fg: '#475569' },
  已取消: { bg: '#fdecec', fg: '#b91c1c' },
}

const PALETTE = [
  { bg: '#e8f0ff', fg: '#1d4ed8' },
  { bg: '#e9f7ef', fg: '#047857' },
  { bg: '#fff3e0', fg: '#b45309' },
  { bg: '#f3e8ff', fg: '#7e22ce' },
  { bg: '#e0f2fe', fg: '#0369a1' },
  { bg: '#fdecec', fg: '#b91c1c' },
]

/** 选项 → 配色：常见业务状态用固定色，其余按名字稳定散列，保证同值同色。 */
export function tagColor(value) {
  if (STATUS_COLORS[value]) return STATUS_COLORS[value]
  let sum = 0
  for (const ch of String(value)) sum = (sum + ch.codePointAt(0)) % 997
  return PALETTE[sum % PALETTE.length]
}

/** 超出列宽就裁掉并省略号：canvas 里不会自动换行，画出去就是压到隔壁格子。 */
function fitText(text, maxWidth, fontSize) {
  const max = Math.max(1, Math.floor(maxWidth / (fontSize * 0.92)))
  const value = String(text)
  return value.length > max ? `${value.slice(0, Math.max(1, max - 1))}…` : value
}

/**
 * @param {object} vrender `@visactor/vtable/es/vrender` 的导出
 * @returns {object} 各类字段的 customLayout
 */
export function createCells({ createGroup, createRect, createText, createCircle, createImage }) {
  const group = (w, h) => createGroup({ pickable: false, width: w, height: h })

  /** 单选：一个彩色圆角标签 */
  function tag({ value, rect }) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    const text = String(value ?? '')
    if (!text) return { rootContainer: null, renderDefault: true }
    const color = tagColor(text)
    const label = fitText(text, w - 30, 12)
    const tagWidth = Math.min(w - 16, label.length * 12 + 18)
    const box = group(w, h)
    box.add(createRect({ pickable: false, stroke: 'transparent', x: 6, y: (h - 22) / 2, width: tagWidth, height: 22, fill: color.bg, cornerRadius: 4 }))
    box.add(createText({ pickable: false, x: 15, y: h / 2, text: label, fontSize: 12, fill: color.fg, textBaseline: 'middle' }))
    return { rootContainer: box, renderDefault: false }
  }

  /** 多选：一行小标签，放不下就省略 */
  function multiTag({ value, rect }) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    // 值可能是数组（面板写入的）或逗号串（流程 append 写进来的）：两种都认。
    const list = (Array.isArray(value) ? value.map((item) => String(item)) : String(value ?? '').split(/[,，]/))
      .map((item) => item.trim())
      .filter(Boolean)
    if (!list.length) return { rootContainer: null, renderDefault: true }
    const box = group(w, h)
    let x = 6
    for (const item of list) {
      const color = tagColor(item)
      const itemWidth = item.length * 12 + 16
      if (x + itemWidth > w - 4) {
        box.add(createText({ pickable: false, x, y: h / 2, text: '…', fontSize: 12, fill: '#c9cdd4', textBaseline: 'middle' }))
        break
      }
      box.add(createRect({ pickable: false, stroke: 'transparent', x, y: (h - 22) / 2, width: itemWidth, height: 22, fill: color.bg, cornerRadius: 4 }))
      box.add(createText({ pickable: false, x: x + 8, y: h / 2, text: item, fontSize: 12, fill: color.fg, textBaseline: 'middle' }))
      x += itemWidth + 4
    }
    return { rootContainer: box, renderDefault: false }
  }

  /** 布尔：勾选框（只在画布上，真编辑走编辑器） */
  function check({ value, rect }) {
    const h = rect?.height ?? 38
    const on = value === true || value === 'true' || value === 1
    const box = group(rect?.width ?? 80, h)
    if (on) {
      box.add(createRect({ pickable: false, stroke: 'transparent', x: 8, y: h / 2 - 8, width: 16, height: 16, fill: '#3370ff', cornerRadius: 3 }))
      box.add(createText({ pickable: false, x: 16, y: h / 2, text: '✓', fontSize: 12, fill: '#ffffff', textAlign: 'center', textBaseline: 'middle' }))
    } else {
      box.add(createRect({ pickable: false, x: 8, y: h / 2 - 8, width: 16, height: 16, fill: '#ffffff', stroke: '#d0d3d9', lineWidth: 1, cornerRadius: 3 }))
    }
    return { rootContainer: box, renderDefault: false }
  }

  /** 数字：进度条 + 百分比（字段类型里叫 progress 时用；普通 number 走默认右对齐） */
  function progress({ value, rect }) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    const pct = Math.max(0, Math.min(100, Number(value) || 0))
    const barWidth = Math.max(40, w - 60)
    const box = group(w, h)
    box.add(createRect({ pickable: false, stroke: 'transparent', x: 8, y: h / 2 - 3, width: barWidth, height: 6, fill: '#eef0f4', cornerRadius: 3 }))
    if (pct > 0) {
      box.add(
        createRect({
          pickable: false,
          stroke: 'transparent',
          x: 8,
          y: h / 2 - 3,
          width: Math.max(6, (barWidth * pct) / 100),
          height: 6,
          fill: pct >= 100 ? '#0f9d58' : '#3370ff',
          cornerRadius: 3,
        }),
      )
    }
    box.add(createText({ pickable: false, x: 8 + barWidth + 8, y: h / 2, text: `${pct}%`, fontSize: 12, fill: '#646a73', textBaseline: 'middle' }))
    return { rootContainer: box, renderDefault: false }
  }

  /**
   * 附件格：横排多个缩略图（图片）/ 扩展名徽标（文件），每个附件左上角一个小叉。
   *
   * `options.names` 是这一格的附件名列表（数组），`options.images` 是面板预载并
   * 解码好的 `<img>`（null=还没到位/资产缺失）。为什么由面板喂元素而不是给 URL：
   * canvas 里画 URL 要等异步加载，画的时候还没有图，格子就是空的。
   *
   * 几何与 `panel.js` 的 `hitAttachment` / `attachmentSlotXs` 共用：
   * 附件左缘 x = 6 + i*34，小叉命中区是每个附件自己左上角的 16×16。
   * **改一边必须改另一边**，否则点了没反应（或点在中间也会删）。
   */
  const SLOT = 34
  const MAX_VISIBLE = 3

  /** 一个附件左上角的小叉（圆 + ✕）。 */
  function removeBadge(box, x, y) {
    box.add(
      createCircle({
        pickable: false,
        x: x + 8,
        y: y + 8,
        radius: 8,
        fill: 'rgba(17,24,39,0.72)',
        stroke: '#ffffff',
        lineWidth: 1.5,
      }),
    )
    box.add(
      createText({
        pickable: false,
        x: x + 8,
        y: y + 8,
        text: '✕',
        fontSize: 10,
        fontWeight: 600,
        fill: '#ffffff',
        textAlign: 'center',
        textBaseline: 'middle',
      }),
    )
  }

  /** 尾部「+N」徽标：附件多于可见数时画在最后，点开预览能从第一张开始看。 */
  function overflowBadge(box, x, h, extra) {
    const side = Math.max(18, Math.min(h - 8, 30))
    const top = (h - side) / 2
    box.add(
      createRect({
        pickable: false,
        stroke: 'transparent',
        x,
        y: top,
        width: side,
        height: side,
        fill: '#eef0f4',
        cornerRadius: 4,
      }),
    )
    box.add(
      createText({
        pickable: false,
        x: x + side / 2,
        y: h / 2,
        text: `+${extra}`,
        fontSize: 12,
        fill: '#646a73',
        textAlign: 'center',
        textBaseline: 'middle',
      }),
    )
  }

  function image({ rect }, options = {}) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    const box = group(w, h)
    const names = options.names || []
    const images = options.images || []
    if (!names.length) {
      box.add(
        createText({
          pickable: false,
          x: 10,
          y: h / 2,
          text: '可粘贴图片',
          fontSize: 12,
          fill: '#b9bec7',
          textBaseline: 'middle',
        }),
      )
      return { rootContainer: box, renderDefault: false }
    }
    const side = Math.max(18, Math.min(h - 8, 30))
    const top = (h - side) / 2
    names.slice(0, MAX_VISIBLE).forEach((name, i) => {
      const x = 6 + i * SLOT
      const el = images[i]
      if (el) {
        box.add(
          createImage({
            pickable: false,
            x,
            y: top,
            width: side,
            height: side,
            image: el,
            cornerRadius: 4,
          }),
        )
      } else {
        // 图没到位：画个占位块，让「这里有一张图」和「没图」区分得开。
        box.add(
          createRect({
            pickable: false,
            stroke: 'transparent',
            x,
            y: top,
            width: side,
            height: side,
            fill: '#eef0f4',
            cornerRadius: 4,
          }),
        )
      }
      removeBadge(box, x, top)
    })
    if (names.length > MAX_VISIBLE) overflowBadge(box, 6 + MAX_VISIBLE * SLOT, h, names.length - MAX_VISIBLE)
    return { rootContainer: box, renderDefault: false }
  }

  /** 文件列：每个附件一个扩展名徽标（PDF / xlsx / zip…），一样有小叉与点开。 */
  function file({ rect }, options = {}) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    const box = group(w, h)
    const names = options.names || []
    if (!names.length) {
      box.add(
        createText({
          pickable: false,
          x: 10,
          y: h / 2,
          text: '可粘贴文件',
          fontSize: 12,
          fill: '#b9bec7',
          textBaseline: 'middle',
        }),
      )
      return { rootContainer: box, renderDefault: false }
    }
    const side = Math.max(18, Math.min(h - 8, 30))
    const top = (h - side) / 2
    names.slice(0, MAX_VISIBLE).forEach((name, i) => {
      const x = 6 + i * SLOT
      const ext = String(name).split('.').pop().toUpperCase().slice(0, 4) || 'FILE'
      box.add(
        createRect({
          pickable: false,
          x,
          y: top,
          width: side,
          height: side,
          fill: '#e8f0ff',
          stroke: '#c7d7f5',
          lineWidth: 1,
          cornerRadius: 4,
        }),
      )
      box.add(
        createText({
          pickable: false,
          x: x + side / 2,
          y: h / 2,
          text: ext,
          fontSize: 9,
          fontWeight: 600,
          fill: '#1d4ed8',
          textAlign: 'center',
          textBaseline: 'middle',
        }),
      )
      removeBadge(box, x, top)
    })
    if (names.length > MAX_VISIBLE) overflowBadge(box, 6 + MAX_VISIBLE * SLOT, h, names.length - MAX_VISIBLE)
    return { rootContainer: box, renderDefault: false }
  }

  /**
   * 表格底部那条「+ 新增记录」：数据行之外额外投影一行，点它就地新增。
   * 只在第一列写字，其余列铺白底，视觉上是一条横贯整表的行。
   */
  function addRow(isFirstColumn) {
    return ({ rect }) => {
      const w = rect?.width ?? 150
      const h = rect?.height ?? 38
      const box = group(w, h)
      box.add(createRect({ pickable: false, stroke: 'transparent', x: 0, y: 0, width: w, height: h, fill: '#ffffff' }))
      if (isFirstColumn) {
        box.add(createText({ pickable: false, x: 14, y: h / 2, text: '+  新增记录', fontSize: 13, fill: '#b9bec7', textBaseline: 'middle' }))
      }
      return { rootContainer: box, renderDefault: false }
    }
  }

  /** 日期：ISO 原文 → 本地时区「MM-DD HH:mm」（今年省掉年份，跨年补上）。 */
  function date({ value, rect }) {
    const w = rect?.width ?? 150
    const h = rect?.height ?? 38
    const raw = String(value ?? '')
    if (!raw) return { rootContainer: null, renderDefault: true }
    const d = new Date(raw)
    if (Number.isNaN(d.getTime())) return { rootContainer: null, renderDefault: true }
    const now = new Date()
    const sameYear = d.getFullYear() === now.getFullYear()
    const mm = String(d.getMonth() + 1).padStart(2, '0')
    const dd = String(d.getDate()).padStart(2, '0')
    const hh = String(d.getHours()).padStart(2, '0')
    const min = String(d.getMinutes()).padStart(2, '0')
    const text = sameYear ? `${mm}-${dd} ${hh}:${min}` : `${d.getFullYear()}-${mm}-${dd} ${hh}:${min}`
    const box = group(w, h)
    box.add(createText({ pickable: false, x: 8, y: h / 2, text, fontSize: 12, fill: '#646a73', textBaseline: 'middle' }))
    return { rootContainer: box, renderDefault: false }
  }

  return { tag, multiTag, check, progress, image, file, date, addRow }
}

/** 表头字段类型图标：14×14 线性图标，颜色可调 */
const wrapIcon = (body, color) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14" fill="none" ` +
  `stroke="${color}" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`

const ICON_BODY = {
  text: (c) => `<path d="M2 3h10M2 7h8M2 11h5" stroke="${c}"/>`,
  number: (c) => `<path d="M5 1.5 4 12.5M10 1.5 9 12.5M1.5 5h11M1.5 9h11" stroke="${c}"/>`,
  boolean: (c) => `<rect x="2" y="2" width="10" height="10" rx="2.4" stroke="${c}"/><path d="M4.6 7.1 6.2 8.7 9.5 5.4" stroke="${c}"/>`,
  date: (c) =>
    `<rect x="1.8" y="3" width="10.4" height="9.2" rx="1.4" stroke="${c}"/><path d="M1.8 6.2h10.4M4.6 1.6v2.6M9.4 1.6v2.6" stroke="${c}"/>`,
  select: (c) => `<circle cx="7" cy="7" r="5.2" stroke="${c}"/><circle cx="7" cy="7" r="2" fill="${c}"/>`,
  image: (c) =>
    `<rect x="1.8" y="2.6" width="10.4" height="8.8" rx="1.4" stroke="${c}"/><path d="M2 9.4 5.2 6.4l2.4 2.2 1.8-1.6 2.4 2.2" stroke="${c}"/>`,
  file: (c) =>
    `<path d="M7.4 2.4H3.2v9.2h7.6V5.2z" stroke="${c}"/><path d="M7.4 2.4v2.8h3.4" stroke="${c}"/>`,
  multiselect: (c) => `<path d="M2 4h10M2 7h10M2 10h10" stroke="${c}"/>`,
}

/** 字段类型 → 表头图标（svg 字符串，VTable 的 headerIcon 认这个） */
export function typeIcon(type, color = '#8f959e') {
  const body = (ICON_BODY[type] || ICON_BODY.text)(color)
  return wrapIcon(body, color)
}
