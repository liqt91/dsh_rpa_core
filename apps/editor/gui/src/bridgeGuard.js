/* PPX/pywebview 页面切换守卫：旧页面请求迟到时不调用已销毁的回调。
 * 只兜底 pywebview 的数字 value_id；当前页面真实回调及其异常照常透传。
 */

export function installPpxBridgeGuard(target = window) {
  const install = () => {
    const registries = target.pywebview?._returnValuesCallbacks
    const registry = registries?.call
    if (!registry || registry.__rpaStaleReplyGuard) return
    registries.call = new Proxy(registry, {
      get(source, property, receiver) {
        if (property === '__rpaStaleReplyGuard') return true
        if (Reflect.has(source, property)) return Reflect.get(source, property, receiver)
        if (typeof property === 'string' && /^\d+$/.test(property)) {
          return () => {
            target.console?.debug?.('PPX 忽略页面切换前的迟到回执', property)
          }
        }
        return undefined
      },
    })
  }
  if (target.pywebview?._returnValuesCallbacks?.call) install()
  else target.addEventListener('pywebviewready', install, { once: true })
}

if (typeof window !== 'undefined') installPpxBridgeGuard(window)
