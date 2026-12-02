/**
 * Сборка ESM-бандлов модулей.
 *
 * Каждый модуль с frontend/manifest.json и frontend/src/index.tsx
 * собирается в <module>/frontend/dist/<entry>. Бандл лежит внутри
 * каталога модуля, поэтому установленный ZIP самодостаточен, а backend
 * отдаёт его через /module-assets без участия Next.js.
 *
 * React и ReactDOM не бандлятся: импорты подменяются на шимы,
 * читающие window.__APP_REACT__ / window.__APP_REACT_DOM__.
 * Это гарантирует один экземпляр React на приложение.
 */

import { build, context } from "esbuild";
import { access, mkdir, readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const projectDir = path.resolve(scriptDir, "..", "..");
const packagesDir = path.resolve(projectDir, "packages");
const packagesOnly = process.argv.includes("--packages-only");
// Встроенные модули лежат в репозитории, установленные через UI —
// в data/modules, а пакеты для отдельной установки — в packages/.
const moduleRoots = packagesOnly
  ? [packagesDir]
  : [
      path.resolve(projectDir, "backend", "modules"),
      path.resolve(projectDir, "data", "modules"),
      packagesDir,
    ];
const shimsDir = path.resolve(scriptDir, "shims");

const watch = process.argv.includes("--watch");
const dev = process.argv.includes("--dev") || watch;
const onlyArg = process.argv.find((item) => item.startsWith("--only="));
const only = onlyArg ? onlyArg.slice("--only=".length) : null;

const shimPlugin = {
  name: "home-ai-react-shims",
  setup(builder) {
    builder.onResolve({ filter: /^react$/ }, () => ({
      path: path.join(shimsDir, "react.js"),
    }));
    builder.onResolve({ filter: /^react\/jsx-runtime$/ }, () => ({
      path: path.join(shimsDir, "react-jsx-runtime.js"),
    }));
    builder.onResolve({ filter: /^react\/jsx-dev-runtime$/ }, () => ({
      path: path.join(shimsDir, "react-jsx-runtime.js"),
    }));
    builder.onResolve({ filter: /^react-dom$/ }, () => ({
      path: path.join(shimsDir, "react-dom.js"),
    }));
    builder.onResolve({ filter: /^react-dom\/client$/ }, () => ({
      path: path.join(shimsDir, "react-dom-client.js"),
    }));
  },
};

async function exists(file) {
  try {
    await access(file);
    return true;
  } catch {
    return false;
  }
}

async function findEntry(frontendModuleDir) {
  const candidates = [
    "src/index.tsx",
    "src/index.ts",
    "src/index.jsx",
    "src/index.js",
  ];
  for (const candidate of candidates) {
    const full = path.join(frontendModuleDir, candidate);
    if (await exists(full)) return full;
  }
  return null;
}

async function discoverModules() {
  const result = [];
  const seen = new Map();

  for (const modulesDir of moduleRoots) {
    if (!(await exists(modulesDir))) continue;
    const entries = await readdir(modulesDir, { withFileTypes: true });

    for (const entry of entries) {
      if (!entry.isDirectory() || entry.name.startsWith(".")) continue;
      if (only && entry.name !== only) continue;
      if (seen.has(entry.name)) {
        if (!packagesOnly && modulesDir === packagesDir) {
          console.info(
            `[modules] пакет ${entry.name} пропущен: одноимённый модуль уже найден в ${seen.get(entry.name)}`,
          );
          continue;
        }
        throw new Error(
          `[modules] id ${entry.name} найден в двух корнях: ` +
            `${seen.get(entry.name)} и ${modulesDir}`,
        );
      }

      const moduleDir = path.join(modulesDir, entry.name);
      const frontendManifestPath = path.join(
        moduleDir,
        "frontend",
        "manifest.json",
      );
      if (!(await exists(frontendManifestPath))) continue;

      const manifest = JSON.parse(await readFile(frontendManifestPath, "utf8"));
      if (manifest.id !== entry.name) {
        throw new Error(
          `frontend/manifest.json модуля ${entry.name} содержит id ${manifest.id}`,
        );
      }
      const source = await findEntry(path.join(moduleDir, "frontend"));
      if (!source) {
        console.warn(
          `[modules] ${entry.name}: нет frontend/src/index.*, пропуск`,
        );
        continue;
      }
      const entryFile = manifest.entry ?? "index.js";
      if (!/^[A-Za-z0-9_-]+\.js$/.test(entryFile)) {
        throw new Error(
          `[modules] ${entry.name}: недопустимый entry ${JSON.stringify(entryFile)}`,
        );
      }
      seen.set(entry.name, modulesDir);
      result.push({
        id: entry.name,
        source,
        outfile: path.join(moduleDir, "frontend", "dist", entryFile),
      });
    }
  }

  return result;
}

function buildOptions(item) {
  return {
    entryPoints: [item.source],
    outfile: item.outfile,
    bundle: true,
    format: "esm",
    platform: "browser",
    target: ["es2022"],
    jsx: "automatic",
    jsxDev: false,
    minify: !dev,
    sourcemap: dev ? "external" : false,
    legalComments: "none",
    define: {
      "process.env.NODE_ENV": JSON.stringify(dev ? "development" : "production"),
    },
    plugins: [shimPlugin],
    logLevel: "info",
  };
}

async function main() {
  const availableRoots = [];
  for (const modulesDir of moduleRoots) {
    if (await exists(modulesDir)) availableRoots.push(modulesDir);
  }
  if (availableRoots.length === 0) {
    console.log(`[modules] каталоги не найдены: ${moduleRoots.join(", ")}`);
    return;
  }

  const items = await discoverModules();
  if (items.length === 0) {
    console.log("[modules] нет модулей с фронтендом");
    return;
  }

  for (const item of items) {
    await mkdir(path.dirname(item.outfile), { recursive: true });
  }

  if (watch) {
    const contexts = [];
    for (const item of items) {
      const ctx = await context(buildOptions(item));
      await ctx.watch();
      contexts.push(ctx);
      console.log(`[modules] watching ${item.id} -> ${item.outfile}`);
    }
    console.log("[modules] ожидание изменений (Ctrl+C для выхода)");
    await new Promise(() => {});
    return;
  }

  for (const item of items) {
    await build(buildOptions(item));
    console.log(`[modules] собран ${item.id}: ${item.outfile}`);
  }
}

main().catch((error) => {
  console.error("[modules] ошибка сборки", error);
  process.exitCode = 1;
});
