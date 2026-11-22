/** События оболочки, не завязанные на React. */

export const MODULES_CHANGED_EVENT = "home-ai:modules-changed";
export const CONFIRMATIONS_CHANGED_EVENT = "home-ai:confirmations-changed";

export function notifyModulesChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(MODULES_CHANGED_EVENT));
  }
}

export function notifyConfirmationsChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(CONFIRMATIONS_CHANGED_EVENT));
  }
}
