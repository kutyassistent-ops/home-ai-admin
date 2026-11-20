/**
 * Шим автоматического JSX-рантайма (React 17+).
 *
 * Используем настоящий react/jsx-runtime, опубликованный оболочкой в
 * window.__APP_REACT_JSX__: он корректно различает статические массивы
 * детей (jsxs) и динамические списки (jsx), поэтому React не выдаёт
 * ложных предупреждений о key.
 */
const runtime = window.__APP_REACT_JSX__;
if (!runtime) {
  throw new Error("window.__APP_REACT_JSX__ не инициализирован");
}

export const Fragment = runtime.Fragment;
export const jsx = runtime.jsx;
export const jsxs = runtime.jsxs;
export const jsxDEV = runtime.jsxDEV ?? runtime.jsx;
