import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import type { Category } from "../api/types";

interface CategoryComboboxProps {
  readonly categories: readonly Category[];
  readonly selectedCategoryId: string | null;
  readonly onSelect: (id: string) => void;
}

export function CategoryCombobox({
  categories,
  selectedCategoryId,
  onSelect,
}: CategoryComboboxProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLUListElement | null>(null);

  const selected =
    categories.find((c) => c.id === selectedCategoryId) ?? null;

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return categories;
    return categories.filter(
      (c) =>
        c.label.toLowerCase().includes(q) ||
        c.id.toLowerCase().includes(q) ||
        (c.mc_version ?? "").toLowerCase().includes(q)
    );
  }, [categories, query]);

  const effectiveIndex =
    filtered.length === 0
      ? -1
      : Math.min(Math.max(activeIndex, 0), filtered.length - 1);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    // Focus search input when opening so user can immediately type or use arrow keys
    const id = window.requestAnimationFrame(() => {
      searchInputRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(id);
  }, [open]);

  useEffect(() => {
    if (!open || effectiveIndex < 0 || !listRef.current) return;
    const el = listRef.current.children[effectiveIndex] as
      | HTMLElement
      | undefined;
    el?.scrollIntoView({ block: "nearest" });
  }, [open, effectiveIndex]);

  const openMenu = () => {
    if (categories.length === 0) return;
    setQuery("");
    const currentIdx = categories.findIndex((c) => c.id === selectedCategoryId);
    setActiveIndex(currentIdx >= 0 ? currentIdx : 0);
    setOpen(true);
  };

  const toggleMenu = () => {
    if (open) {
      setOpen(false);
    } else {
      openMenu();
    }
  };

  const commitSelection = (id: string) => {
    onSelect(id);
    setOpen(false);
    setQuery("");
    triggerRef.current?.focus();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openMenu();
      }
      return;
    }

    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev + 1) % filtered.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (filtered.length > 0) {
        setActiveIndex((prev) => (prev - 1 + filtered.length) % filtered.length);
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (effectiveIndex >= 0 && filtered[effectiveIndex]) {
        commitSelection(filtered[effectiveIndex].id);
      }
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  };

  return (
    <div ref={containerRef} className="relative flex-1 sm:w-48 sm:flex-none md:w-52">
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-controls="header-category-listbox"
        aria-label="カテゴリ切替"
        disabled={categories.length === 0}
        onClick={toggleMenu}
        onKeyDown={handleKeyDown}
        className={`flex w-full items-center justify-between gap-2 rounded-lg border bg-slate-900 px-2.5 py-1.5 text-left text-xs transition disabled:cursor-not-allowed disabled:opacity-50 ${
          open
            ? "border-emerald-500/70 ring-1 ring-emerald-500/30"
            : "border-slate-700 hover:border-slate-600"
        }`}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          {selected ? (
            <>
              <span className="truncate font-semibold text-slate-100">
                {selected.label}
              </span>
              {selected.mc_version && (
                <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-slate-400">
                  {selected.mc_version}
                </span>
              )}
            </>
          ) : (
            <span className="truncate text-slate-500">カテゴリ未登録</span>
          )}
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform ${
            open ? "rotate-180 text-emerald-400" : ""
          }`}
        />
      </button>

      {open && (
        <div
          className="absolute left-0 right-0 z-50 mt-1.5 min-w-[220px] overflow-hidden rounded-lg border border-slate-700/90 bg-[#161b22] shadow-2xl ring-1 ring-black/40 sm:right-auto sm:w-64"
          onKeyDown={handleKeyDown}
        >
          <div className="border-b border-slate-800 p-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                ref={searchInputRef}
                type="text"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setActiveIndex(0);
                }}
                placeholder="カテゴリを検索..."
                aria-label="カテゴリを検索"
                className="w-full rounded-md border border-slate-700/80 bg-[#0d1117] py-1 pl-7 pr-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500/70 focus:outline-none"
              />
            </div>
          </div>

          <ul
            ref={listRef}
            id="header-category-listbox"
            role="listbox"
            aria-label="カテゴリ一覧"
            className="max-h-64 overflow-y-auto p-1"
          >
            {filtered.length === 0 ? (
              <li className="px-2.5 py-3 text-center text-xs text-slate-500">
                一致するカテゴリがありません
              </li>
            ) : (
              filtered.map((cat, idx) => {
                const isSelected = cat.id === selectedCategoryId;
                const isHighlighted = idx === effectiveIndex;
                return (
                  <li
                    key={cat.id}
                    role="option"
                    aria-selected={isSelected}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => commitSelection(cat.id)}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-xs transition ${
                      isHighlighted
                        ? "bg-slate-800 text-slate-100"
                        : isSelected
                          ? "bg-slate-800/50 text-slate-100"
                          : "text-slate-300 hover:bg-slate-800/70"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate font-semibold">
                          {cat.label}
                        </span>
                        {cat.mc_version && (
                          <span className="shrink-0 rounded bg-slate-900/90 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-slate-400 ring-1 ring-slate-700/70">
                            {cat.mc_version}
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 truncate text-[10px] tabular-nums text-slate-500">
                        <span className="truncate">{cat.id}</span>
                        {cat.sync_state.total_worlds > 0 && (
                          <span className="shrink-0">
                            {cat.sync_state.total_worlds.toLocaleString("ja-JP")} worlds
                          </span>
                        )}
                      </div>
                    </div>
                    {isSelected && (
                      <Check className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    )}
                  </li>
                );
              })
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
