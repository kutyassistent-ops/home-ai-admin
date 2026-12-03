"use client";

/**
 * Канбан-доска задач.
 *
 * Папки хранят отдельные доски, задачи делятся на четыре этапа. Все
 * изменения сохраняются сразу и попадают в аудит backend. Перетаскивание
 * карточек оптимистично переставляет колонку, при ошибке состояние
 * откатывается и перезагружается с сервера.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type DragEvent,
  type FormEvent,
  type ReactNode,
} from "react";

type Status = "planned" | "in_progress" | "testing" | "done";
type Priority = "low" | "normal" | "high";
type FolderColor = "sky" | "emerald" | "violet" | "amber" | "rose" | "slate";

interface Folder {
  id: string;
  name: string;
  description: string;
  color: FolderColor;
  position: number;
  task_count: number;
  done_count: number;
  overdue_count: number;
  created_at: string;
  updated_at: string;
}

interface Task {
  id: string;
  folder_id: string;
  folder_name: string;
  title: string;
  description: string;
  status: Status;
  priority: Priority;
  position: number;
  scheduled_at: string | null;
  due_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  is_overdue: boolean;
}

interface Info {
  folders: number;
  tasks: number;
  by_status: Record<Status, number>;
  overdue: number;
  can_create: boolean;
  can_update: boolean;
  can_delete: boolean;
}

interface Props {
  module: { id: string; name: string; version: string };
}

interface StatusMeta {
  id: Status;
  title: string;
  hint: string;
  dot: string;
  count: string;
}

interface TaskFormState {
  mode: "create" | "edit";
  id: string | null;
  folderId: string;
  title: string;
  description: string;
  status: Status;
  priority: Priority;
  scheduledAt: string;
  dueAt: string;
}

interface FolderFormState {
  mode: "create" | "edit";
  id: string | null;
  name: string;
  description: string;
  color: FolderColor;
}

type RequestOptions = Omit<RequestInit, "body"> & { json?: unknown };

const STATUSES: StatusMeta[] = [
  {
    id: "planned",
    title: "Спланировано",
    hint: "Задачи, которые ещё не начаты",
    dot: "bg-slate-400",
    count: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
  },
  {
    id: "in_progress",
    title: "В работе",
    hint: "Текущая работа",
    dot: "bg-sky-500",
    count: "bg-sky-100 text-sky-700 dark:bg-sky-950/60 dark:text-sky-300",
  },
  {
    id: "testing",
    title: "Тест",
    hint: "Проверка результата",
    dot: "bg-amber-500",
    count: "bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-200",
  },
  {
    id: "done",
    title: "Выполнено",
    hint: "Завершённые задачи",
    dot: "bg-emerald-500",
    count:
      "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300",
  },
];

const STATUS_BY_ID = Object.fromEntries(
  STATUSES.map((item) => [item.id, item]),
) as Record<Status, StatusMeta>;

const PRIORITIES: Record<Priority, { label: string; className: string }> = {
  high: {
    label: "Высокий",
    className:
      "bg-rose-50 text-rose-700 ring-rose-600/20 dark:bg-rose-950/50 dark:text-rose-300",
  },
  normal: {
    label: "Обычный",
    className:
      "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-800 dark:text-slate-300",
  },
  low: {
    label: "Низкий",
    className:
      "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950/50 dark:text-emerald-300",
  },
};

const COLORS: Record<
  FolderColor,
  { label: string; dot: string; chip: string; bar: string }
> = {
  sky: {
    label: "Небесный",
    dot: "bg-sky-500",
    chip: "bg-sky-50 text-sky-700 ring-sky-600/20 dark:bg-sky-950/50 dark:text-sky-300",
    bar: "bg-sky-500",
  },
  emerald: {
    label: "Зелёный",
    dot: "bg-emerald-500",
    chip:
      "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950/50 dark:text-emerald-300",
    bar: "bg-emerald-500",
  },
  violet: {
    label: "Фиолетовый",
    dot: "bg-violet-500",
    chip:
      "bg-violet-50 text-violet-700 ring-violet-600/20 dark:bg-violet-950/50 dark:text-violet-300",
    bar: "bg-violet-500",
  },
  amber: {
    label: "Янтарный",
    dot: "bg-amber-500",
    chip:
      "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-950/50 dark:text-amber-200",
    bar: "bg-amber-500",
  },
  rose: {
    label: "Красный",
    dot: "bg-rose-500",
    chip:
      "bg-rose-50 text-rose-700 ring-rose-600/20 dark:bg-rose-950/50 dark:text-rose-300",
    bar: "bg-rose-500",
  },
  slate: {
    label: "Серый",
    dot: "bg-slate-500",
    chip:
      "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-800 dark:text-slate-300",
    bar: "bg-slate-500",
  },
};

const CARD =
  "rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900";
const LABEL = "text-xs font-medium uppercase tracking-wide text-slate-400";
const INPUT =
  "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none transition focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950";
const PRIMARY =
  "rounded-lg bg-sky-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-sky-500 disabled:opacity-60";
const SECONDARY =
  "rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:hover:bg-slate-800";
const DANGER =
  "rounded-lg border border-rose-300 px-3 py-2 text-sm font-medium text-rose-700 transition hover:bg-rose-50 disabled:opacity-60 dark:border-rose-900 dark:text-rose-300 dark:hover:bg-rose-950/40";

const EMPTY_TASK_FORM: TaskFormState = {
  mode: "create",
  id: null,
  folderId: "",
  title: "",
  description: "",
  status: "planned",
  priority: "normal",
  scheduledAt: "",
  dueAt: "",
};

const EMPTY_FOLDER_FORM: FolderFormState = {
  mode: "create",
  id: null,
  name: "",
  description: "",
  color: "sky",
};

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const runtime = window.__HOME_AI__;
  if (!runtime) throw new Error("Runtime приложения не инициализирован");
  return runtime.request<T>(path, init);
}

function plural(count: number, forms: [string, string, string]): string {
  const absolute = Math.abs(count) % 100;
  const last = absolute % 10;
  if (absolute > 10 && absolute < 20) return forms[2];
  if (last === 1) return forms[0];
  if (last >= 2 && last <= 4) return forms[1];
  return forms[2];
}

function formatDateTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function toLocalInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString()
    .slice(0, 16);
}

function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString();
}

function dueTone(task: Task): "overdue" | "soon" | "normal" {
  if (!task.due_at || task.status === "done") return "normal";
  const difference = new Date(task.due_at).getTime() - Date.now();
  if (difference < 0) return "overdue";
  if (difference < 24 * 60 * 60 * 1000) return "soon";
  return "normal";
}

function reorderTasks(
  list: Task[],
  taskId: string,
  status: Status,
  index: number,
): Task[] {
  const moved = list.find((task) => task.id === taskId);
  if (!moved) return list;

  const target = list
    .filter((task) => task.status === status && task.id !== taskId)
    .sort((left, right) => left.position - right.position);
  const position = Math.max(0, Math.min(index, target.length));
  target.splice(position, 0, { ...moved, status });

  const positions = new Map<string, number>();
  target.forEach((task, taskIndex) => positions.set(task.id, taskIndex));
  if (moved.status !== status) {
    list
      .filter((task) => task.status === moved.status && task.id !== taskId)
      .sort((left, right) => left.position - right.position)
      .forEach((task, taskIndex) => positions.set(task.id, taskIndex));
  }

  return list.map((task) => {
    const nextPosition = positions.get(task.id);
    if (nextPosition === undefined) return task;
    if (task.id === taskId) {
      return {
        ...task,
        status,
        position: nextPosition,
        completed_at:
          status === "done"
            ? task.completed_at ?? new Date().toISOString()
            : null,
        is_overdue:
          status !== "done" &&
          Boolean(task.due_at) &&
          new Date(task.due_at as string).getTime() < Date.now(),
      };
    }
    return { ...task, position: nextPosition };
  });
}

function Modal({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-slate-950/60 p-4 sm:items-center"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className={cx(
          "my-8 w-full rounded-xl border border-slate-200 bg-white p-5 shadow-xl dark:border-slate-800 dark:bg-slate-900",
          wide ? "max-w-2xl" : "max-w-lg",
        )}
      >
        <div className="flex items-start justify-between gap-3">
          <h2 className="text-base font-semibold">{title}</h2>
          <button
            type="button"
            className="rounded-lg border border-slate-300 px-2 py-1 text-xs dark:border-slate-700"
            onClick={onClose}
            aria-label="Закрыть"
          >
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function Field({
  label,
  htmlFor,
  hint,
  children,
}: {
  label: string;
  htmlFor: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div>
      <label htmlFor={htmlFor} className="text-sm font-medium">
        {label}
      </label>
      {children}
      {hint ? <p className="mt-1 text-xs text-slate-400">{hint}</p> : null}
    </div>
  );
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: "slate" | "sky" | "amber" | "emerald";
}) {
  const tones: Record<string, string> = {
    slate: "text-slate-900 dark:text-slate-100",
    sky: "text-sky-600 dark:text-sky-400",
    amber: "text-amber-600 dark:text-amber-400",
    emerald: "text-emerald-600 dark:text-emerald-400",
  };
  return (
    <div className={cx(CARD, "px-3 py-2")}>
      <p className="text-[11px] uppercase tracking-wide text-slate-400">
        {label}
      </p>
      <p className={cx("mt-1 text-xl font-semibold", tones[tone])}>{value}</p>
    </div>
  );
}

export default function TasksModule({ module }: Props) {
  const [info, setInfo] = useState<Info | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [tasksLoading, setTasksLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [onlyOverdue, setOnlyOverdue] = useState(false);
  const [taskForm, setTaskForm] = useState<TaskFormState | null>(null);
  const [folderForm, setFolderForm] = useState<FolderFormState | null>(null);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState<{
    status: Status;
    beforeId: string | null;
  } | null>(null);

  const selectedFolder =
    folders.find((folder) => folder.id === selectedId) ?? null;

  const loadInfo = useCallback(async () => {
    const data = await request<Info>("/api/tasks/info");
    setInfo(data);
  }, []);

  const loadFolders = useCallback(async (preferredId?: string | null) => {
    const data = await request<{ folders: Folder[] }>("/api/tasks/folders");
    setFolders(data.folders);
    setSelectedId((current) => {
      const target = preferredId ?? current;
      if (target && data.folders.some((folder) => folder.id === target)) {
        return target;
      }
      return data.folders[0]?.id ?? null;
    });
    return data.folders;
  }, []);

  const loadTasks = useCallback(async (folderId: string) => {
    setTasksLoading(true);
    try {
      const data = await request<{ tasks: Task[] }>(
        `/api/tasks/folders/${folderId}/tasks`,
      );
      setTasks(data.tasks);
    } finally {
      setTasksLoading(false);
    }
  }, []);

  const refresh = useCallback(
    async (preferredId?: string | null, silent = false) => {
      if (!silent) setLoading(true);
      try {
        await Promise.all([loadInfo(), loadFolders(preferredId)]);
        setError(null);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка загрузки");
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [loadFolders, loadInfo],
  );

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!selectedId) {
      setTasks([]);
      return;
    }
    let cancelled = false;
    setTasksLoading(true);
    request<{ tasks: Task[] }>(`/api/tasks/folders/${selectedId}/tasks`)
      .then((data) => {
        if (!cancelled) setTasks(data.tasks);
      })
      .catch((cause) => {
        if (!cancelled) {
          setError(
            cause instanceof Error ? cause.message : "Ошибка загрузки задач",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setTasksLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  useEffect(() => {
    if (!taskForm && !folderForm) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !saving) {
        setTaskForm(null);
        setFolderForm(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [taskForm, folderForm, saving]);

  const filteredTasks = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    return tasks.filter((task) => {
      if (onlyOverdue && !task.is_overdue) return false;
      if (!normalized) return true;
      return (
        task.title.toLowerCase().includes(normalized) ||
        task.description.toLowerCase().includes(normalized)
      );
    });
  }, [onlyOverdue, query, tasks]);

  const tasksByStatus = useMemo(() => {
    const groups: Record<Status, Task[]> = {
      planned: [],
      in_progress: [],
      testing: [],
      done: [],
    };
    filteredTasks.forEach((task) => {
      groups[task.status].push(task);
    });
    (Object.keys(groups) as Status[]).forEach((status) => {
      groups[status].sort((left, right) => left.position - right.position);
    });
    return groups;
  }, [filteredTasks]);

  function beginCreateFolder() {
    setFolderForm({ ...EMPTY_FOLDER_FORM });
    setError(null);
    setMessage(null);
  }

  function beginEditFolder(folder: Folder) {
    setFolderForm({
      mode: "edit",
      id: folder.id,
      name: folder.name,
      description: folder.description,
      color: folder.color,
    });
    setError(null);
    setMessage(null);
  }

  function beginCreateTask(status: Status = "planned") {
    if (!selectedFolder) {
      setMessage("Сначала создайте папку и выберите её доску.");
      return;
    }
    setTaskForm({
      ...EMPTY_TASK_FORM,
      folderId: selectedFolder.id,
      status,
    });
    setError(null);
    setMessage(null);
  }

  function beginEditTask(task: Task) {
    setTaskForm({
      mode: "edit",
      id: task.id,
      folderId: task.folder_id,
      title: task.title,
      description: task.description,
      status: task.status,
      priority: task.priority,
      scheduledAt: toLocalInput(task.scheduled_at),
      dueAt: toLocalInput(task.due_at),
    });
    setError(null);
    setMessage(null);
  }

  async function submitFolder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!folderForm) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const payload = {
        name: folderForm.name.trim(),
        description: folderForm.description.trim(),
        color: folderForm.color,
      };
      if (folderForm.mode === "edit" && folderForm.id) {
        const data = await request<{ folder: Folder }>(
          `/api/tasks/folders/${folderForm.id}`,
          { method: "PATCH", json: payload },
        );
        setFolders((current) =>
          current.map((folder) =>
            folder.id === data.folder.id ? data.folder : folder,
          ),
        );
        setMessage(`Папка «${data.folder.name}» сохранена.`);
      } else {
        const data = await request<{ folder: Folder }>("/api/tasks/folders", {
          method: "POST",
          json: payload,
        });
        setMessage(`Папка «${data.folder.name}» создана.`);
        setSelectedId(data.folder.id);
      }
      setFolderForm(null);
      await Promise.all([loadFolders(folderForm.id), loadInfo()]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  }

  async function deleteFolder(folder: Folder) {
    const warning =
      folder.task_count > 0
        ? ` Удалятся все задачи: ${folder.task_count} ${plural(
            folder.task_count,
            ["задача", "задачи", "задач"],
          )}.`
        : "";
    if (!window.confirm(`Удалить папку «${folder.name}»?${warning}`)) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const data = await request<{ tasks_deleted: number }>(
        `/api/tasks/folders/${folder.id}`,
        { method: "DELETE" },
      );
      setFolderForm(null);
      setSelectedId(null);
      setMessage(
        data.tasks_deleted > 0
          ? `Папка удалена вместе с задачами: ${data.tasks_deleted}.`
          : "Папка удалена.",
      );
      await Promise.all([loadFolders(null), loadInfo()]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка удаления");
    } finally {
      setSaving(false);
    }
  }

  async function submitTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!taskForm) return;
    if (taskForm.scheduledAt && taskForm.dueAt) {
      if (new Date(taskForm.dueAt) < new Date(taskForm.scheduledAt)) {
        setError("Срок не может быть раньше даты выполнения.");
        return;
      }
    }
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const payload = {
        folder_id: taskForm.folderId,
        title: taskForm.title.trim(),
        description: taskForm.description.trim(),
        status: taskForm.status,
        priority: taskForm.priority,
        scheduled_at: fromLocalInput(taskForm.scheduledAt),
        due_at: fromLocalInput(taskForm.dueAt),
      };
      const data =
        taskForm.mode === "edit" && taskForm.id
          ? await request<{ task: Task }>(`/api/tasks/tasks/${taskForm.id}`, {
              method: "PATCH",
              json: payload,
            })
          : await request<{ task: Task }>("/api/tasks/tasks", {
              method: "POST",
              json: payload,
            });
      setMessage(
        taskForm.mode === "edit"
          ? `Задача «${data.task.title}» сохранена.`
          : `Задача «${data.task.title}» создана.`,
      );
      setTaskForm(null);
      if (data.task.folder_id !== selectedId) {
        setSelectedId(data.task.folder_id);
      } else {
        await loadTasks(data.task.folder_id);
      }
      await Promise.all([loadFolders(data.task.folder_id), loadInfo()]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка сохранения");
    } finally {
      setSaving(false);
    }
  }

  async function deleteTask(task: Task) {
    if (!window.confirm(`Удалить задачу «${task.title}»?`)) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      await request(`/api/tasks/tasks/${task.id}`, { method: "DELETE" });
      setTaskForm(null);
      setMessage(`Задача «${task.title}» удалена.`);
      await Promise.all([loadTasks(task.folder_id), loadFolders(), loadInfo()]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка удаления");
    } finally {
      setSaving(false);
    }
  }

  async function moveTask(task: Task, status: Status, index: number) {
    if (!info?.can_update) return;
    if (task.status === status && task.position === index) return;
    const previous = tasks;
    setTasks((current) => reorderTasks(current, task.id, status, index));
    setBusy(task.id);
    setError(null);
    try {
      await request(`/api/tasks/tasks/${task.id}/move`, {
        method: "POST",
        json: { status, position: index },
      });
      await Promise.all([loadFolders(), loadInfo()]);
    } catch (cause) {
      setTasks(previous);
      setError(cause instanceof Error ? cause.message : "Ошибка перемещения");
    } finally {
      setBusy(null);
      setDraggingId(null);
      setDragOver(null);
    }
  }

  function handleDrop(status: Status, beforeId: string | null) {
    if (!draggingId) return;
    const task = tasks.find((item) => item.id === draggingId);
    if (!task) return;
    const column = tasks
      .filter(
        (item) => item.status === status && item.id !== draggingId,
      )
      .sort((left, right) => left.position - right.position);
    const index = beforeId
      ? Math.max(
          0,
          column.findIndex((item) => item.id === beforeId),
        )
      : column.length;
    void moveTask(task, status, index === -1 ? column.length : index);
  }

  function handleDragStart(event: DragEvent<HTMLElement>, task: Task) {
    if (!info?.can_update) return;
    setDraggingId(task.id);
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", task.id);
  }

  function stepTask(task: Task, direction: -1 | 1) {
    const currentIndex = STATUSES.findIndex((item) => item.id === task.status);
    const next = STATUSES[currentIndex + direction];
    if (!next) return;
    const targetCount = tasks.filter(
      (item) => item.status === next.id && item.id !== task.id,
    ).length;
    void moveTask(task, next.id, targetCount);
  }

  const totalDone = info?.by_status.done ?? 0;
  const totalTasks = info?.tasks ?? 0;
  const canCreate = info?.can_create ?? false;
  const canUpdate = info?.can_update ?? false;
  const canDelete = info?.can_delete ?? false;

  return (
    <section className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{module.name}</h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-500">
            Канбан-доски внутри папок. Четыре этапа: спланировано, в работе,
            тест и выполнено. Перетаскивайте карточки между колонками, задавайте
            дату выполнения, срок и приоритет. Изменения сохраняются сразу.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={SECONDARY}
            onClick={() => void refresh(selectedId, true)}
            disabled={loading}
          >
            {loading ? "Загрузка…" : "Обновить"}
          </button>
          {canCreate ? (
            <button type="button" className={PRIMARY} onClick={beginCreateFolder}>
              Новая папка
            </button>
          ) : null}
        </div>
      </header>

      {info ? (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Stat label="Папки" value={info.folders} tone="slate" />
          <Stat label="Всего задач" value={totalTasks} tone="sky" />
          <Stat
            label="Выполнено"
            value={totalDone}
            tone="emerald"
          />
          <Stat label="Просрочено" value={info.overdue} tone="amber" />
        </div>
      ) : null}

      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300"
        >
          {error}
        </p>
      ) : null}
      {message ? (
        <p
          role="status"
          className="rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-sm text-sky-700 dark:border-sky-900 dark:bg-sky-950/40 dark:text-sky-300"
        >
          {message}
        </p>
      ) : null}

      {loading && folders.length === 0 ? (
        <p className="text-sm text-slate-500">Загрузка досок…</p>
      ) : null}

      {!loading && folders.length === 0 ? (
        <div className={cx(CARD, "p-8 text-center")}>
          <p className="text-base font-semibold">Пока нет ни одной папки</p>
          <p className="mx-auto mt-2 max-w-lg text-sm text-slate-500">
            Папка — это отдельная канбан-доска. Например, «Сеть» для коммутаторов
            и VLAN или «Оборудование» для серверов и камер.
          </p>
          {canCreate ? (
            <button
              type="button"
              className={cx(PRIMARY, "mt-4")}
              onClick={beginCreateFolder}
            >
              Создать первую папку
            </button>
          ) : null}
        </div>
      ) : null}

      {folders.length > 0 ? (
        <div className="grid gap-5 lg:grid-cols-[260px_minmax(0,1fr)]">
          <aside className="space-y-2">
            <div className="flex items-center justify-between px-1">
              <h2 className={LABEL}>Папки</h2>
              <span className="text-xs text-slate-400">{folders.length}</span>
            </div>
            <nav
              className="flex gap-2 overflow-x-auto pb-1 lg:flex-col lg:overflow-visible lg:pb-0"
              aria-label="Папки задач"
            >
              {folders.map((folder) => {
                const active = folder.id === selectedId;
                const color = COLORS[folder.color] ?? COLORS.sky;
                const percent =
                  folder.task_count === 0
                    ? 0
                    : Math.round((folder.done_count / folder.task_count) * 100);
                return (
                  <button
                    key={folder.id}
                    type="button"
                    onClick={() => setSelectedId(folder.id)}
                    aria-current={active ? "true" : undefined}
                    className={cx(
                      "min-w-[210px] rounded-xl border p-3 text-left transition lg:min-w-0",
                      active
                        ? "border-sky-400 bg-white shadow-sm ring-1 ring-sky-400/30 dark:border-sky-700 dark:bg-slate-900"
                        : "border-slate-200 bg-white/70 hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900/40 dark:hover:border-slate-700",
                    )}
                  >
                    <div className="flex items-center gap-2">
                      <span
                        className={cx("h-2.5 w-2.5 rounded-full", color.dot)}
                      />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">
                        {folder.name}
                      </span>
                      <span className="text-xs text-slate-400">
                        {folder.task_count}
                      </span>
                    </div>
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                      <div
                        className={cx("h-full rounded-full", color.bar)}
                        style={{ width: `${percent}%` }}
                      />
                    </div>
                    <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                      <span>
                        {folder.done_count} из {folder.task_count}
                      </span>
                      {folder.overdue_count > 0 ? (
                        <span className="font-medium text-rose-600 dark:text-rose-400">
                          просрочено: {folder.overdue_count}
                        </span>
                      ) : (
                        <span>{percent}%</span>
                      )}
                    </div>
                  </button>
                );
              })}
            </nav>
            {canCreate ? (
              <button
                type="button"
                className={cx(SECONDARY, "w-full")}
                onClick={beginCreateFolder}
              >
                + Добавить папку
              </button>
            ) : null}
          </aside>

          <div className="min-w-0 space-y-4">
            {selectedFolder ? (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={cx(
                          "rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
                          (COLORS[selectedFolder.color] ?? COLORS.sky).chip,
                        )}
                      >
                        {selectedFolder.name}
                      </span>
                      <span className="text-xs text-slate-400">
                        {selectedFolder.task_count}{" "}
                        {plural(selectedFolder.task_count, [
                          "задача",
                          "задачи",
                          "задач",
                        ])}
                        {selectedFolder.overdue_count > 0
                          ? ` · просрочено ${selectedFolder.overdue_count}`
                          : ""}
                      </span>
                    </div>
                    {selectedFolder.description ? (
                      <p className="mt-1 max-w-2xl text-sm text-slate-500">
                        {selectedFolder.description}
                      </p>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {canCreate ? (
                      <button
                        type="button"
                        className={PRIMARY}
                        onClick={() => beginCreateTask("planned")}
                      >
                        + Задача
                      </button>
                    ) : null}
                    {canUpdate ? (
                      <button
                        type="button"
                        className={SECONDARY}
                        onClick={() => beginEditFolder(selectedFolder)}
                      >
                        Изменить папку
                      </button>
                    ) : null}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <input
                    className={cx(INPUT, "mt-0 w-full sm:max-w-xs")}
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="Поиск по задачам…"
                    aria-label="Поиск по задачам"
                  />
                  <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                    <input
                      type="checkbox"
                      checked={onlyOverdue}
                      onChange={(event) => setOnlyOverdue(event.target.checked)}
                    />
                    Только просроченные
                  </label>
                  {(query || onlyOverdue) && (
                    <button
                      type="button"
                      className="text-xs text-sky-600 hover:underline dark:text-sky-400"
                      onClick={() => {
                        setQuery("");
                        setOnlyOverdue(false);
                      }}
                    >
                      Сбросить фильтры
                    </button>
                  )}
                  <span className="ml-auto text-xs text-slate-400">
                    {tasksLoading
                      ? "Обновление…"
                      : `${filteredTasks.length} из ${tasks.length}`}
                  </span>
                </div>

                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                  {STATUSES.map((meta) => {
                    const columnTasks = tasksByStatus[meta.id];
                    const isOver = dragOver?.status === meta.id;
                    return (
                      <section
                        key={meta.id}
                        className={cx(
                          "flex min-h-[280px] flex-col rounded-xl border bg-slate-50/80 transition dark:bg-slate-950/40",
                          isOver
                            ? "border-sky-400 ring-2 ring-sky-400/30"
                            : "border-slate-200 dark:border-slate-800",
                        )}
                        aria-label={meta.title}
                      >
                        <header className="flex items-center gap-2 border-b border-slate-200 px-3 py-2.5 dark:border-slate-800">
                          <span
                            className={cx("h-2.5 w-2.5 rounded-full", meta.dot)}
                          />
                          <h3 className="text-sm font-semibold">{meta.title}</h3>
                          <span
                            className={cx(
                              "rounded-full px-2 py-0.5 text-xs font-medium",
                              meta.count,
                            )}
                          >
                            {columnTasks.length}
                          </span>
                          {canCreate ? (
                            <button
                              type="button"
                              className="ml-auto rounded-md px-2 py-0.5 text-lg leading-none text-slate-400 transition hover:bg-white hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                              onClick={() => beginCreateTask(meta.id)}
                              title={`Добавить задачу: ${meta.title}`}
                              aria-label={`Добавить задачу: ${meta.title}`}
                            >
                              +
                            </button>
                          ) : null}
                        </header>

                        <div
                          className="flex flex-1 flex-col gap-2 p-2"
                          onDragOver={(event) => {
                            if (!canUpdate) return;
                            event.preventDefault();
                            event.dataTransfer.dropEffect = "move";
                            setDragOver({
                              status: meta.id,
                              beforeId: null,
                            });
                          }}
                          onDrop={(event) => {
                            event.preventDefault();
                            handleDrop(meta.id, null);
                          }}
                        >
                          {columnTasks.length === 0 ? (
                            <p className="rounded-lg border border-dashed border-slate-300 px-3 py-6 text-center text-xs text-slate-400 dark:border-slate-700">
                              {tasksLoading ? "Загрузка…" : meta.hint}
                            </p>
                          ) : null}

                          {columnTasks.map((task) => {
                            const due = dueTone(task);
                            const isDragged = draggingId === task.id;
                            const dropBefore =
                              dragOver?.status === meta.id &&
                              dragOver.beforeId === task.id &&
                              draggingId !== task.id;
                            return (
                              <article
                                key={task.id}
                                draggable={canUpdate}
                                onDragStart={(event) =>
                                  handleDragStart(event, task)
                                }
                                onDragEnd={() => {
                                  setDraggingId(null);
                                  setDragOver(null);
                                }}
                                onDragOver={(event) => {
                                  if (!canUpdate) return;
                                  event.preventDefault();
                                  event.stopPropagation();
                                  event.dataTransfer.dropEffect = "move";
                                  setDragOver({
                                    status: meta.id,
                                    beforeId: task.id,
                                  });
                                }}
                                onDrop={(event) => {
                                  event.preventDefault();
                                  event.stopPropagation();
                                  handleDrop(meta.id, task.id);
                                }}
                                onClick={() => beginEditTask(task)}
                                onKeyDown={(event) => {
                                  if (
                                    event.key === "Enter" ||
                                    event.key === " "
                                  ) {
                                    event.preventDefault();
                                    beginEditTask(task);
                                  }
                                }}
                                tabIndex={0}
                                role="button"
                                aria-label={`Задача: ${task.title}`}
                                className={cx(
                                  "group cursor-pointer rounded-lg border bg-white p-3 text-left shadow-sm outline-none transition hover:border-slate-300 hover:shadow focus-visible:ring-2 focus-visible:ring-sky-500 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700",
                                  isDragged && "opacity-40",
                                  dropBefore &&
                                    "border-sky-400 ring-2 ring-sky-400/30",
                                  busy === task.id && "animate-pulse",
                                )}
                              >
                                <div className="flex items-start justify-between gap-2">
                                  <span
                                    className={cx(
                                      "rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset",
                                      PRIORITIES[task.priority].className,
                                    )}
                                  >
                                    {PRIORITIES[task.priority].label}
                                  </span>
                                  <div className="flex items-center gap-1">
                                    {canUpdate && task.status !== "planned" ? (
                                      <button
                                        type="button"
                                        className="rounded px-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                                        title="В предыдущий этап"
                                        aria-label="В предыдущий этап"
                                        onClick={(event) => {
                                          event.stopPropagation();
                                          stepTask(task, -1);
                                        }}
                                      >
                                        ←
                                      </button>
                                    ) : null}
                                    {canUpdate && task.status !== "done" ? (
                                      <button
                                        type="button"
                                        className="rounded px-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                                        title="В следующий этап"
                                        aria-label="В следующий этап"
                                        onClick={(event) => {
                                          event.stopPropagation();
                                          stepTask(task, 1);
                                        }}
                                      >
                                        →
                                      </button>
                                    ) : null}
                                  </div>
                                </div>

                                <h4 className="mt-2 break-words text-sm font-medium leading-snug">
                                  {task.title}
                                </h4>
                                {task.description ? (
                                  <p className="mt-1 line-clamp-3 whitespace-pre-line break-words text-xs text-slate-500">
                                    {task.description}
                                  </p>
                                ) : null}

                                <div className="mt-2 space-y-1 text-[11px]">
                                  {task.scheduled_at ? (
                                    <p className="text-slate-500">
                                      <span className="text-slate-400">
                                        Выполнить:{" "}
                                      </span>
                                      {formatDateTime(task.scheduled_at)}
                                    </p>
                                  ) : null}
                                  {task.due_at ? (
                                    <p
                                      className={cx(
                                        due === "overdue" &&
                                          "font-medium text-rose-600 dark:text-rose-400",
                                        due === "soon" &&
                                          "font-medium text-amber-600 dark:text-amber-400",
                                        due === "normal" && "text-slate-500",
                                      )}
                                    >
                                      <span className="text-slate-400">
                                        Срок:{" "}
                                      </span>
                                      {formatDateTime(task.due_at)}
                                      {due === "overdue" ? " · просрочено" : ""}
                                      {due === "soon" ? " · скоро" : ""}
                                    </p>
                                  ) : null}
                                  {task.status === "done" &&
                                  task.completed_at ? (
                                    <p className="text-emerald-600 dark:text-emerald-400">
                                      Выполнено:{" "}
                                      {formatDateTime(task.completed_at)}
                                    </p>
                                  ) : null}
                                </div>
                              </article>
                            );
                          })}

                          {canCreate ? (
                            <button
                              type="button"
                              className="mt-auto w-full rounded-lg border border-dashed border-slate-300 px-3 py-2 text-xs text-slate-500 transition hover:border-sky-400 hover:text-sky-600 dark:border-slate-700 dark:hover:border-sky-600 dark:hover:text-sky-400"
                              onClick={() => beginCreateTask(meta.id)}
                            >
                              + Добавить задачу
                            </button>
                          ) : null}
                        </div>
                      </section>
                    );
                  })}
                </div>

                <p className="text-xs text-slate-400">
                  Перетаскивание доступно мышью. На телефоне используйте стрелки
                  ← и → на карточке. Время отображается в часовом поясе браузера.
                </p>
              </>
            ) : (
              <div className={cx(CARD, "p-6 text-sm text-slate-500")}>
                Выберите папку слева, чтобы открыть её доску.
              </div>
            )}
          </div>
        </div>
      ) : null}

      {folderForm ? (
        <Modal
          title={
            folderForm.mode === "edit" ? "Изменить папку" : "Новая папка"
          }
          onClose={() => {
            if (!saving) setFolderForm(null);
          }}
        >
          <form className="mt-4 space-y-3" onSubmit={submitFolder}>
            <Field label="Название" htmlFor="tasks-folder-name">
              <input
                id="tasks-folder-name"
                className={INPUT}
                value={folderForm.name}
                maxLength={80}
                required
                autoFocus
                onChange={(event) =>
                  setFolderForm({ ...folderForm, name: event.target.value })
                }
              />
            </Field>
            <Field
              label="Описание"
              htmlFor="tasks-folder-description"
              hint="Необязательно. Например, какие устройства входят в папку."
            >
              <textarea
                id="tasks-folder-description"
                className={cx(INPUT, "min-h-[80px] resize-y")}
                value={folderForm.description}
                maxLength={1000}
                onChange={(event) =>
                  setFolderForm({
                    ...folderForm,
                    description: event.target.value,
                  })
                }
              />
            </Field>
            <div>
              <p className="text-sm font-medium">Цвет</p>
              <div className="mt-2 flex flex-wrap gap-2">
                {(Object.keys(COLORS) as FolderColor[]).map((color) => (
                  <button
                    key={color}
                    type="button"
                    className={cx(
                      "flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs transition",
                      folderForm.color === color
                        ? "border-sky-400 bg-sky-50 text-sky-700 ring-1 ring-sky-400/30 dark:bg-sky-950/40 dark:text-sky-300"
                        : "border-slate-300 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800",
                    )}
                    onClick={() =>
                      setFolderForm({ ...folderForm, color })
                    }
                  >
                    <span
                      className={cx("h-2.5 w-2.5 rounded-full", COLORS[color].dot)}
                    />
                    {COLORS[color].label}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-2">
              <button type="submit" className={PRIMARY} disabled={saving}>
                {saving
                  ? "Сохранение…"
                  : folderForm.mode === "edit"
                    ? "Сохранить"
                    : "Создать папку"}
              </button>
              <button
                type="button"
                className={SECONDARY}
                onClick={() => setFolderForm(null)}
                disabled={saving}
              >
                Отмена
              </button>
              {folderForm.mode === "edit" && canDelete ? (
                <button
                  type="button"
                  className={cx(DANGER, "ml-auto")}
                  disabled={saving}
                  onClick={() => {
                    const folder = folders.find(
                      (item) => item.id === folderForm.id,
                    );
                    if (folder) void deleteFolder(folder);
                  }}
                >
                  Удалить папку
                </button>
              ) : null}
            </div>
          </form>
        </Modal>
      ) : null}

      {taskForm ? (
        <Modal
          wide
          title={
            taskForm.mode === "edit" ? "Изменить задачу" : "Новая задача"
          }
          onClose={() => {
            if (!saving) setTaskForm(null);
          }}
        >
          <form className="mt-4 space-y-3" onSubmit={submitTask}>
            <Field label="Название" htmlFor="tasks-task-title">
              <input
                id="tasks-task-title"
                className={INPUT}
                value={taskForm.title}
                maxLength={200}
                required
                autoFocus
                onChange={(event) =>
                  setTaskForm({ ...taskForm, title: event.target.value })
                }
              />
            </Field>

            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Папка" htmlFor="tasks-task-folder">
                <select
                  id="tasks-task-folder"
                  className={INPUT}
                  value={taskForm.folderId}
                  onChange={(event) =>
                    setTaskForm({ ...taskForm, folderId: event.target.value })
                  }
                >
                  {folders.map((folder) => (
                    <option key={folder.id} value={folder.id}>
                      {folder.name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Этап" htmlFor="tasks-task-status">
                <select
                  id="tasks-task-status"
                  className={INPUT}
                  value={taskForm.status}
                  onChange={(event) =>
                    setTaskForm({
                      ...taskForm,
                      status: event.target.value as Status,
                    })
                  }
                >
                  {STATUSES.map((status) => (
                    <option key={status.id} value={status.id}>
                      {status.title}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Приоритет" htmlFor="tasks-task-priority">
                <select
                  id="tasks-task-priority"
                  className={INPUT}
                  value={taskForm.priority}
                  onChange={(event) =>
                    setTaskForm({
                      ...taskForm,
                      priority: event.target.value as Priority,
                    })
                  }
                >
                  {(Object.keys(PRIORITIES) as Priority[]).map((priority) => (
                    <option key={priority} value={priority}>
                      {PRIORITIES[priority].label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Дата и время выполнения"
                htmlFor="tasks-task-scheduled"
                hint="Когда планируете начать или выполнить задачу."
              >
                <input
                  id="tasks-task-scheduled"
                  className={INPUT}
                  type="datetime-local"
                  value={taskForm.scheduledAt}
                  onChange={(event) =>
                    setTaskForm({
                      ...taskForm,
                      scheduledAt: event.target.value,
                    })
                  }
                />
              </Field>
              <Field
                label="Срок"
                htmlFor="tasks-task-due"
                hint="Дедлайн. Просроченные задачи подсвечиваются."
              >
                <input
                  id="tasks-task-due"
                  className={INPUT}
                  type="datetime-local"
                  value={taskForm.dueAt}
                  onChange={(event) =>
                    setTaskForm({ ...taskForm, dueAt: event.target.value })
                  }
                />
              </Field>
            </div>

            <Field
              label="Описание"
              htmlFor="tasks-task-description"
              hint="Шаги, адреса, ссылки и всё, что поможет выполнить задачу."
            >
              <textarea
                id="tasks-task-description"
                className={cx(INPUT, "min-h-[110px] resize-y")}
                value={taskForm.description}
                maxLength={5000}
                onChange={(event) =>
                  setTaskForm({
                    ...taskForm,
                    description: event.target.value,
                  })
                }
              />
            </Field>

            <div className="flex flex-wrap items-center gap-2 pt-2">
              <button type="submit" className={PRIMARY} disabled={saving}>
                {saving
                  ? "Сохранение…"
                  : taskForm.mode === "edit"
                    ? "Сохранить задачу"
                    : "Создать задачу"}
              </button>
              <button
                type="button"
                className={SECONDARY}
                onClick={() => setTaskForm(null)}
                disabled={saving}
              >
                Отмена
              </button>
              {taskForm.mode === "edit" && canDelete && taskForm.id ? (
                <button
                  type="button"
                  className={cx(DANGER, "ml-auto")}
                  disabled={saving}
                  onClick={() => {
                    const task = tasks.find(
                      (item) => item.id === taskForm.id,
                    );
                    if (task) void deleteTask(task);
                  }}
                >
                  Удалить задачу
                </button>
              ) : null}
            </div>
          </form>
        </Modal>
      ) : null}
    </section>
  );
}
