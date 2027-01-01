import { useEffect, useState, type Dispatch, type SetStateAction } from "react";

export function readStoredJson<T>(
  key: string,
  fallback: T,
  validate?: (val: unknown) => val is T
): T {
  try {
    const raw = window.localStorage.getItem(key);
    if (raw === null) return fallback;
    const parsed: unknown = JSON.parse(raw);
    if (validate && !validate(parsed)) {
      return fallback;
    }
    return parsed as T;
  } catch {
    return fallback;
  }
}

export function writeStoredJson<T>(key: string, value: T): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // ignore storage quota / privacy mode errors
  }
}

export function useStoredState<T>(
  key: string,
  defaultValue: T,
  validate?: (val: unknown) => val is T
): [T, Dispatch<SetStateAction<T>>] {
  const [state, setState] = useState<T>(() =>
    readStoredJson(key, defaultValue, validate)
  );

  useEffect(() => {
    writeStoredJson(key, state);
  }, [key, state]);

  return [state, setState];
}
