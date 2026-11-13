import type * as React from "react";
import type * as ReactDOM from "react-dom";

import type { apiRequest, setCsrfToken } from "../lib/api";

declare global {
  interface Window {
    /** React, который обязаны использовать все ESM-бандлы модулей. */
    __APP_REACT__?: typeof React;
    __APP_REACT_DOM__?: typeof ReactDOM;
    __HOME_AI_CSRF__?: string;
    __HOME_AI__?: {
      request: typeof apiRequest;
      setCsrfToken: typeof setCsrfToken;
    };
  }
}

export {};