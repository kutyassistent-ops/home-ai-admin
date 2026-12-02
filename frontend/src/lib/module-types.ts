/**
 * Типы модулей, которые отдаёт GET /api/modules.
 * Дублируются в бандлах модулей только как типы — во время выполнения
 * модуль получает данные через props.
 */

import type * as React from "react";

export interface ModuleTab {
  module_id: string;
  id: string;
  title: string;
  icon: string;
  order: number;
  route: string;
  asset_url: string;
}

export interface ModuleSettingSchema {
  key: string;
  type: "string" | "integer" | "number" | "boolean" | "json" | "secret";
  default: unknown;
  label: string;
  description: string;
  required: boolean;
}

export interface ModuleInfo {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  icon: string;
  is_core: boolean;
  enabled: boolean;
  available: boolean;
  state: "discovered" | "active" | "disabled" | "error";
  error: string | null;
  source: "builtin" | "installed";
  sort_order: number;
  permissions: string[];
  dangerous_actions: string[];
  dependencies: string[];
  settings: ModuleSettingSchema[];
  tab: ModuleTab | null;
  api_prefixes: string[];
}

export interface PendingRestart {
  action: string;
  module_id: string | null;
  username: string | null;
  at: string;
}

export interface ModulesResponse {
  modules: ModuleInfo[];
  discovery_errors: Array<{ id: string; error: string }>;
  restart_required: boolean;
  pending_restart: PendingRestart | null;
}

export interface ModuleComponentProps {
  module: ModuleInfo;
}

export type ModuleComponent = React.ComponentType<ModuleComponentProps>;