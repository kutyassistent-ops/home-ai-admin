/**
 * Шим React для бандлов модулей.
 * Реальный React публикует ModuleRegistry через window.__APP_REACT__.
 */
const runtime = window.__APP_REACT__;
if (!runtime) {
  throw new Error(
    "window.__APP_REACT__ не инициализирован: модуль загружен вне оболочки",
  );
}

export default runtime;

export const Fragment = runtime.Fragment;
export const StrictMode = runtime.StrictMode;
export const Suspense = runtime.Suspense;
export const Component = runtime.Component;
export const PureComponent = runtime.PureComponent;
export const createContext = runtime.createContext;
export const createElement = runtime.createElement;
export const cloneElement = runtime.cloneElement;
export const isValidElement = runtime.isValidElement;
export const forwardRef = runtime.forwardRef;
export const memo = runtime.memo;
export const lazy = runtime.lazy;
export const startTransition = runtime.startTransition;
export const use = runtime.use;
export const useActionState = runtime.useActionState;
export const useCallback = runtime.useCallback;
export const useContext = runtime.useContext;
export const useDebugValue = runtime.useDebugValue;
export const useDeferredValue = runtime.useDeferredValue;
export const useEffect = runtime.useEffect;
export const useId = runtime.useId;
export const useImperativeHandle = runtime.useImperativeHandle;
export const useInsertionEffect = runtime.useInsertionEffect;
export const useLayoutEffect = runtime.useLayoutEffect;
export const useMemo = runtime.useMemo;
export const useOptimistic = runtime.useOptimistic;
export const useReducer = runtime.useReducer;
export const useRef = runtime.useRef;
export const useState = runtime.useState;
export const useSyncExternalStore = runtime.useSyncExternalStore;
export const useTransition = runtime.useTransition;