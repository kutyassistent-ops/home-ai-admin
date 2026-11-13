/** Модульный бандл не должен монтировать собственный React-корень. */
export function createRoot() {
  throw new Error("Модуль не должен создавать собственный React root");
}

export function hydrateRoot() {
  throw new Error("Модуль не должен создавать собственный React root");
}