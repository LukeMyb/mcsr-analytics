import { useState } from "react";
import { Calendar, Hash, Layers, Trophy } from "lucide-react";
import type { Granularity, PbMilestone, RangeMode } from "../api/types";

interface GlobalFiltersProps {
  readonly rangeMode: RangeMode;
  readonly onChangeRangeMode: (mode: RangeMode) => void;
  readonly from: string;
  readonly to: string;
  readonly onChangeDateRange: (from: string, to: string) => void;
  readonly recentRuns: number | null;
  readonly onChangeRecentRuns: (count: number | null) => void;
  readonly pbs: readonly PbMilestone[];
  readonly pbFromIndex: number | null;
  readonly pbToIndex: number | null;
  readonly onChangePbRange: (fromIdx: number | null, toIdx: number | null) => void;
  readonly showGranularity: boolean;
  readonly granularity: Granularity;
  readonly onChangeGranularity: (g: Granularity) => void;
  readonly showPbMarkers: boolean;
  readonly onTogglePbMarkers: () => void;
  readonly showPbChokeMarkers: boolean;
  readonly onTogglePbChokeMarkers: () => void;
}

const RECENT_RUN_PRESETS = [100, 200, 300, 500, 1000] as const;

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

function formatPbOption(pb: PbMilestone): string {
  const datePart = pb.date ? ` (${pb.date.slice(5)})` : "";
  return `${pb.time_label}${datePart}`;
}

export function GlobalFilters({
  rangeMode,
  onChangeRangeMode,
  from,
  to,
  onChangeDateRange,
  recentRuns,
  onChangeRecentRuns,
  pbs,
  pbFromIndex,
  pbToIndex,
  onChangePbRange,
  showGranularity,
  granularity,
  onChangeGranularity,
  showPbMarkers,
  onTogglePbMarkers,
  showPbChokeMarkers,
  onTogglePbChokeMarkers,
}: GlobalFiltersProps) {
  const [editingCount, setEditingCount] = useState<string | null>(null);
  const countInput = editingCount ?? (recentRuns === null ? "" : String(recentRuns));

  const today = todayLocalIso();

  const datePresets = [
    { label: "全期間", f: "", t: "" },
    { label: "直近30日", f: daysAgoIso(29), t: today },
    { label: "直近90日", f: daysAgoIso(89), t: today },
    { label: "直近180日", f: daysAgoIso(179), t: today },
    { label: "直近1年", f: daysAgoIso(364), t: today },
  ] as const;

  const latestPbIdx = pbs.length > 0 ? pbs.length - 1 : null;
  const prev2PbIdx = pbs.length >= 2 ? pbs.length - 2 : null;

  const handleCountInputChange = (raw: string) => {
    setEditingCount(raw);
    if (!raw.trim()) {
      onChangeRecentRuns(null);
      return;
    }
    const parsed = Number(raw);
    if (Number.isInteger(parsed) && parsed >= 1) {
      onChangeRecentRuns(parsed);
    }
  };

  return (
    <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-3.5">
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
        {/* 左側: 範囲指定（日付 / ラン数 / PB） */}
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
          <div className="flex items-center gap-2">
            <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-xs font-medium text-slate-400">
              {rangeMode === "date" ? (
                <Calendar className="h-3.5 w-3.5" />
              ) : rangeMode === "count" ? (
                <Hash className="h-3.5 w-3.5" />
              ) : (
                <Trophy className="h-3.5 w-3.5 text-amber-400" />
              )}
              範囲
            </span>

            <div className="inline-flex shrink-0 rounded-md bg-slate-900 p-0.5 ring-1 ring-slate-800">
              {(
                [
                  ["date", "日付"],
                  ["count", "ラン数"],
                  ["pb", "PB"],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => onChangeRangeMode(mode)}
                  className={`whitespace-nowrap rounded px-2 py-0.5 text-[11px] font-medium transition ${
                    rangeMode === mode
                      ? "bg-slate-700 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {rangeMode === "date" && (
            <>
              <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto sm:flex-wrap sm:overflow-visible">
                {datePresets.map((preset) => {
                  const active = from === preset.f && to === preset.t;
                  return (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => onChangeDateRange(preset.f, preset.t)}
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

              <div className="grid w-full grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-1.5 sm:flex sm:w-auto">
                <input
                  type="date"
                  aria-label="開始日"
                  value={from}
                  onChange={(e) => onChangeDateRange(e.target.value, to)}
                  className="w-full min-w-0 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 tabular-nums focus:border-emerald-500 focus:outline-none sm:w-auto"
                />
                <span className="text-xs text-slate-500">〜</span>
                <input
                  type="date"
                  aria-label="終了日"
                  value={to}
                  onChange={(e) => onChangeDateRange(from, e.target.value)}
                  className="w-full min-w-0 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 tabular-nums focus:border-emerald-500 focus:outline-none sm:w-auto"
                />
              </div>
            </>
          )}

          {rangeMode === "count" && (
            <>
              <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto sm:flex-wrap sm:overflow-visible">
                <button
                  type="button"
                  onClick={() => {
                    setEditingCount(null);
                    onChangeRecentRuns(null);
                  }}
                  className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    recentRuns === null
                      ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                      : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                  }`}
                >
                  全ラン
                </button>
                {RECENT_RUN_PRESETS.map((cnt) => (
                  <button
                    key={cnt}
                    type="button"
                    onClick={() => {
                      setEditingCount(null);
                      onChangeRecentRuns(cnt);
                    }}
                    className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium tabular-nums transition ${
                      recentRuns === cnt
                        ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                        : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                    }`}
                  >
                    直近{cnt}
                  </button>
                ))}
              </div>

              <label className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs text-slate-400">
                <span>直近</span>
                <input
                  type="number"
                  min={50}
                  step={50}
                  placeholder="全ラン"
                  value={countInput}
                  onChange={(e) => handleCountInputChange(e.target.value)}
                  onBlur={() => setEditingCount(null)}
                  className="w-20 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-right text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
                />
                <span>ラン</span>
              </label>
            </>
          )}

          {rangeMode === "pb" && (
            <>
              {pbs.length === 0 ? (
                <span className="text-xs text-slate-500">
                  PB 記録が見つかりません
                </span>
              ) : (
                <>
                  <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto sm:flex-wrap sm:overflow-visible">
                    <button
                      type="button"
                      onClick={() => onChangePbRange(latestPbIdx, null)}
                      className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                        pbFromIndex === latestPbIdx && pbToIndex === null
                          ? "bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40"
                          : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      最新PB以降
                    </button>
                    {prev2PbIdx !== null && (
                      <button
                        type="button"
                        onClick={() => onChangePbRange(prev2PbIdx, null)}
                        className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                          pbFromIndex === prev2PbIdx && pbToIndex === null
                            ? "bg-amber-500/20 text-amber-300 ring-1 ring-amber-500/40"
                            : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                        }`}
                      >
                        2つ前PB以降
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onChangePbRange(null, null)}
                      className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                        pbFromIndex === null && pbToIndex === null
                          ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                          : "bg-slate-900 text-slate-300 hover:bg-slate-800"
                      }`}
                    >
                      全期間
                    </button>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                    <select
                      aria-label="開始PB"
                      value={pbFromIndex === null ? "" : String(pbFromIndex)}
                      onChange={(e) => {
                        const nextFrom = e.target.value === "" ? null : Number(e.target.value);
                        const nextTo =
                          nextFrom !== null && pbToIndex !== null && pbToIndex <= nextFrom
                            ? null
                            : pbToIndex;
                        onChangePbRange(nextFrom, nextTo);
                      }}
                      className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-amber-200 focus:border-amber-500 focus:outline-none"
                    >
                      <option value="">最初から</option>
                      {pbs.map((pb, idx) => (
                        <option key={`${pb.date}-${pb.time_sec}-${idx}`} value={idx}>
                          {formatPbOption(pb)} 以降
                        </option>
                      ))}
                    </select>
                    <span className="text-slate-500">〜</span>
                    <select
                      aria-label="終了PB"
                      value={pbToIndex === null ? "" : String(pbToIndex)}
                      onChange={(e) => {
                        const nextTo = e.target.value === "" ? null : Number(e.target.value);
                        onChangePbRange(pbFromIndex, nextTo);
                      }}
                      className="rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-200 focus:border-amber-500 focus:outline-none"
                    >
                      <option value="">現在まで</option>
                      {pbs.map((pb, idx) => (
                        <option
                          key={`${pb.date}-${pb.time_sec}-to-${idx}`}
                          value={idx}
                          disabled={pbFromIndex !== null && idx <= pbFromIndex}
                        >
                          {formatPbOption(pb)} まで
                        </option>
                      ))}
                    </select>
                  </div>
                </>
              )}
            </>
          )}
        </div>

        {/* 右側: 集計粒度 & PBマーカートグル */}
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

            <button
              type="button"
              onClick={onTogglePbChokeMarkers}
              className={`shrink-0 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                showPbChokeMarkers
                  ? "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40"
                  : "bg-slate-900 text-slate-400 ring-1 ring-slate-800 hover:text-slate-200"
              }`}
            >
              PB Choke
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
