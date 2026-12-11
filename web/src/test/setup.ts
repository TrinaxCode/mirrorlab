import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Node 25+ ships an experimental global `localStorage` that is `undefined`
// unless Node is started with `--localstorage-file`. It shadows jsdom's
// Storage, so tests that touch `window.localStorage` crash. Install a small
// in-memory Storage when the environment does not provide a usable one.
function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key) => (data.has(key) ? (data.get(key) as string) : null),
    key: (index) => Array.from(data.keys())[index] ?? null,
    removeItem: (key) => {
      data.delete(key);
    },
    setItem: (key, value) => {
      data.set(key, String(value));
    },
  };
}

for (const name of ["localStorage", "sessionStorage"] as const) {
  let usable = false;
  try {
    usable = typeof window[name]?.getItem === "function";
  } catch {
    usable = false;
  }
  if (!usable) {
    Object.defineProperty(window, name, { value: memoryStorage(), configurable: true });
  }
}

// Vitest runs with `globals: true`, but being explicit keeps the DOM tidy even
// when a test renders several components.
afterEach(() => {
  cleanup();
  window.localStorage.clear();
});
