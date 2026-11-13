/**
 * Шим автоматического JSX-рантайма (React 17+).
 */
const runtime = window.__APP_REACT__;
if (!runtime) {
  throw new Error("window.__APP_REACT__ не инициализирован");
}

export const Fragment = runtime.Fragment;

function createElement(type, props, key) {
  if (key === undefined || key === null) {
    return runtime.createElement(type, props);
  }
  return runtime.createElement(type, { ...props, key });
}

export function jsx(type, props, key) {
  return createElement(type, props, key);
}

export const jsxs = jsx;

export function jsxDEV(type, props, key) {
  return createElement(type, props, key);
}