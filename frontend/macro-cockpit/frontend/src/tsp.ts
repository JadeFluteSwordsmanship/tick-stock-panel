/** 宿主能力桥 — 页面插件自包含, 只经 ctx 使用宿主 API 与工具。 */
type RequestOptions = { method?: string; body?: string; timeoutMs?: number; quiet?: boolean }
type Bridge = {
  api: {
    extensionRequest: <T = unknown>(extensionId: string, path: string, init?: RequestOptions) => Promise<T>
    [key: string]: unknown
  }
  QK: any
  cn: (...inputs: any[]) => string
  format: any
  ui?: { openStockPreview: (o: unknown) => boolean; closeStockPreview: () => void }
}
export const ctx = (window as unknown as { __TSP_EXT__: Bridge }).__TSP_EXT__
