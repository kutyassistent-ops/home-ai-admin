/** Единый список основных разделов приложения. */

import {
  Cpu,
  LayoutDashboard,
  ListChecks,
  ScrollText,
  Settings2,
  UsersRound,
  type LucideIcon,
} from "lucide-react";

export interface AppNavItem {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  permission?: string;
  keywords?: string[];
}

export const APP_NAV_ITEMS: AppNavItem[] = [
  {
    href: "/dashboard",
    label: "Обзор",
    description: "Сводка состояния, модули и последние события",
    icon: LayoutDashboard,
    keywords: ["главная", "dashboard", "статус", "сводка"],
  },
  {
    href: "/modules",
    label: "Модули",
    description: "Управление, настройки и состояние модулей",
    icon: Cpu,
    keywords: ["modules", "настройки", "включить", "отключить"],
  },
  {
    href: "/users",
    label: "Пользователи",
    description: "Учётные записи, роли и активные сессии",
    icon: UsersRound,
    permission: "users.manage",
    keywords: ["users", "роли", "доступ", "сессии", "пароли"],
  },
  {
    href: "/confirmations",
    label: "Подтверждения",
    description: "Опасные действия, ожидающие решения",
    icon: ListChecks,
    permission: "confirmations.read",
    keywords: ["approvals", "approve", "запросы", "опасные"],
  },
  {
    href: "/audit",
    label: "Аудит",
    description: "Append-only журнал всех действий",
    icon: ScrollText,
    permission: "audit.read",
    keywords: ["audit", "журнал", "логи", "события"],
  },
  {
    href: "/settings",
    label: "Настройки",
    description: "Параметры приложения и резервные копии",
    icon: Settings2,
    permission: "settings.manage",
    keywords: ["settings", "настройки", "бэкап", "backup", "ollama"],
  },
];
