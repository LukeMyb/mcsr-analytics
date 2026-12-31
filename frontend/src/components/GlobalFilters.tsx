import { Calendar, Layers } from "lucide-react";
import type { Granularity } from "../api/types";

interface GlobalFiltersProps {
  readonly from: string;
  readonly to: string;
  readonly onChangeRange: (from: string, to: string) => void;
  readonly showGranularity: boolean;
  readonly granularity: Granularity;
  readonly onChangeGranularity: (g: Granularity) => void;
  readonly showPbMarkers: boolean;
  readonly onTogglePbMarkers: () => void;
  readonly showMovingAvg: boolean;
  readonly onToggleMovingAvg: () => void;
}

function todayLocalIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function daysAgoIso(days: number): string {
  const now = new Date();
  now.setDate(now.getDate() - days);
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function GlobalFilters({
  from,
  to,
  onChangeRange,
  showGranularity,
  granularity,
  onChangeGranularity,
  showPbMarkers,
  onTogglePbMarkers,
  showMovingAvg,
  onToggleMovingAvg,
}: GlobalFiltersProps) {
  const today = todayLocalIso();
  const thisMonthStart = `${today.slice(0, 7)}-01`;

  const presets = [
    { label: "全期間", f: "", t: "" },
    { label: "今日", f: today, t: today },
    { label: "直近7日", f: daysAgoIso(6), t: today },
    { label: "直近30日", f: daysAgoIso(29), t: today },
    { label: "直近90日", f: daysAgoIso(89), t: today },
    { label: "今月", f: thisMonthStart, t: today },
  ] as const;

  return (
    <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-3.5">
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
        {/* 期間指定 */}
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
          <div className="flex items-center gap-2">
            <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs font-medium text-slate-400">
              <Calendar className="h-3.5 w-3.5" />
              期間
            </span>

            <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto sm:flex-wrap sm:overflow-visible">
              {presets.map((preset) => {
                const active = from === preset.f && to === preset.t;
                return (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => onChangeRange(preset.f, preset.t)}
                    className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                      active
                        ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                        : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                    }`}
                  >
                    {preset.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid w-full grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-1.5 sm:flex sm:w-auto">
            <input
              type="date"
              aria-label="開始日"
              value={from}
              onChange={(e) => onChangeRange(e.target.value, to)}
              className="w-full min-w-0 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 tabular-nums focus:border-emerald-500 focus:outline-none sm:w-auto"
            />
            <span className="text-xs text-slate-500">〜</span>
            <input
              type="date"
              aria-label="終了日"
              value={to}
              onChange={(e) => onChangeRange(from, e.target.value)}
              className="w-full min-w-0 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 tabular-nums focus:border-emerald-500 focus:outline-none sm:w-auto"
            />
          </div>
        </div>

        {/* 右側: 集計粒度 & 表示トグル */}
        {showGranularity && (
          <div className="no-scrollbar flex flex-nowrap items-center gap-1.5 overflow-x-auto sm:flex-wrap sm:overflow-visible">
            <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs font-medium text-slate-400">
              <Layers className="h-3.5 w-3.5" />
              粒度
            </span>

            <div className="inline-flex shrink-0 rounded-md bg-slate-900 p-0.5 ring-1 ring-slate-800">
              {(
                [
                  ["daily", "日別"],
                  ["weekly", "週別"],
                  ["monthly", "月別"],
                ] as const
              ).map(([g, label]) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => onChangeGranularity(g)}
                  className={`whitespace-nowrap rounded px-2.5 py-0.5 text-xs font-medium transition ${
                    granularity === g
                      ? "bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            <span className="mx-1 h-4 w-px shrink-0 bg-slate-800" />

            <button
              type="button"
              onClick={onTogglePbMarkers}
              className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                showPbMarkers
                  ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                  : "bg-slate-900 text-slate-400 ring-1 ring-slate-800 hover:text-slate-200"
              }`}
            >
              PBマーカー
            </button>

            {granularity === "daily" && (
              <button
                type="button"
                onClick={onToggleMovingAvg}
                className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                  showMovingAvg
                    ? "bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40"
                    : "bg-slate-900 text-slate-400 ring-1 ring-slate-800 hover:text-slate-200"
                }`}
              >
                7日MA
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
