/**
 * Шим react-dom. Модули не должны создавать собственные корни,
 * но createPortal иногда нужен (модальные окна).
 */
const runtime =
  typeof window !== "undefined" ? window.__APP_REACT_DOM__ : undefined;

export default runtime ?? {};

export function createPortal(...args) {
  if (!runtime?.createPortal) {
    throw new Error("window.__APP_REACT_DOM__.createPortal недоступен");
  }
  return runtime.createPortal(...args);
}