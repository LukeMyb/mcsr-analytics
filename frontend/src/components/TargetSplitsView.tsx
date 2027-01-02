import { useCallback, useEffect, useMemo, useState } from "react";
import type { EChartsCoreOption } from "echarts";
import {
  AlertTriangle,
  BookOpen,
  Calculator,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  HelpCircle,
  Minus,
  Plus,
  RotateCcw,
  Sliders,
} from "lucide-react";
import { fetchTargetSplits } from "../api/client";
import type {
  ActiveRangeFilter,
  Category,
  PolicyMode,
  TargetSplitsReport,
  TargetSplitsRequest,
} from "../api/types";
import { EChart } from "./EChart";
import {
  readStoredJson,
  useStoredState,
  writeStoredJson,
} from "../hooks/useStoredState";
import type { ExportViewData } from "../lib/export";

const isPolicyMode = (v: unknown): v is PolicyMode =>
  v === "best-real" || v === "sweet-98" || v === "sweet-95" || v === "bellman-opt";
const isBoolean = (v: unknown): v is boolean => typeof v === "boolean";

interface StoredCategoryTargetOpts {
  targetInput: string;
  zeroCycleOnly: boolean;
  endMaxSecInput: string;
  endRateInput: string;
  netherCostInput: string;
}

const DEFAULT_CAT_OPTS: StoredCategoryTargetOpts = {
  targetInput: "",
  zeroCycleOnly: false,
  endMaxSecInput: "65",
  endRateInput: "",
  netherCostInput: "",
};

const isStoredCategoryTargetOpts = (v: unknown): v is StoredCategoryTargetOpts => {
  if (typeof v !== "object" || v === null) return false;
  const o = v as Record<string, unknown>;
  return (
    typeof o.targetInput === "string" &&
    typeof o.zeroCycleOnly === "boolean" &&
    typeof o.endMaxSecInput === "string" &&
    typeof o.endRateInput === "string" &&
    typeof o.netherCostInput === "string"
  );
};

function targetOptsStorageKey(catId: string): string {
  return `mcsr-analytics.targetSplits.opts.${catId}`;
}

interface TargetSplitsViewProps {
  readonly category: Category;
  readonly rangeFilter: ActiveRangeFilter;
  readonly refreshNonce: number;
  readonly syncing?: boolean;
  readonly onCurrentPbResolved?: (pbLabel: string | null) => void;
  readonly onExportDataChange?: (data: ExportViewData | null) => void;
}

const MODE_OPTIONS: ReadonlyArray<{
  readonly value: PolicyMode;
  readonly label: string;
  readonly desc: string;
}> = [
  {
    value: "best-real",
    label: "実戦最適",
    desc: "序盤〜中盤98%スイートスポット + 終盤は理論最適維持",
  },
  {
    value: "sweet-98",
    label: "98%効率",
    desc: "全ステージ単体98%効率まで引き締め",
  },
  {
    value: "sweet-95",
    label: "95%引き締め",
    desc: "より厳しめの早期リセット基準",
  },
  {
    value: "bellman-opt",
    label: "理論最適 (100%)",
    desc: "Bellman方程式による時間効率の理論最大値",
  },
];

function fmtMmss(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || Number.isNaN(sec)) return "—";
  const sign = sec < 0 ? "-" : "";
  const total = Math.round(Math.abs(sec));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${sign}${m}:${String(s).padStart(2, "0")}`;
}

function parseMmssInput(raw: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  const m = /^(\d+):(\d{1,2})$/.exec(s);
  if (m) {
    const mins = Number(m[1]);
    const secs = Number(m[2]);
    if (secs < 60) return mins * 60 + secs;
  }
  if (/^\d+$/.test(s)) {
    const n = Number(s);
    if (n >= 30 && n <= 7200) return n;
  }
  return null;
}

function fmtHours(h: number | null | undefined): string {
  if (h === null || h === undefined || !Number.isFinite(h)) return "—";
  return `${h.toFixed(h >= 100 ? 0 : 1)}h`;
}

function InfoTip({ text }: { readonly text: string }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);

  return (
    <span
      data-export-ignore
      className="inline-flex items-center align-middle"
      onMouseEnter={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const x = Math.min(window.innerWidth - 130, Math.max(130, rect.left + rect.width / 2));
        setPos({ x, y: rect.top });
      }}
      onMouseLeave={() => setPos(null)}
    >
      <HelpCircle
        className="h-3.5 w-3.5 cursor-help text-slate-500 transition hover:text-sky-400"
        aria-label={text}
      />
      {pos && (
        <span
          role="tooltip"
          style={{ left: pos.x, top: Math.max(12, pos.y - 8) }}
          className="pointer-events-none fixed z-50 w-60 -translate-x-1/2 -translate-y-full rounded-lg border border-slate-700 bg-[#0d1117]/95 px-2.5 py-2 text-left text-[11px] font-normal leading-relaxed whitespace-normal text-slate-200 shadow-2xl"
        >
          {text}
        </span>
      )}
    </span>
  );
}

export function TargetSplitsView({
  category,
  rangeFilter,
  refreshNonce,
  syncing = false,
  onCurrentPbResolved,
  onExportDataChange,
}: TargetSplitsViewProps) {
  const initialOpts = useMemo(
    () =>
      readStoredJson(
        targetOptsStorageKey(category.id),
        DEFAULT_CAT_OPTS,
        isStoredCategoryTargetOpts
      ),
    [category.id]
  );

  const [mode, setMode] = useStoredState<PolicyMode>(
    "mcsr-analytics.targetSplits.mode",
    "best-real",
    isPolicyMode
  );
  const [autoRecency, setAutoRecency] = useStoredState<boolean>(
    "mcsr-analytics.targetSplits.autoRecency",
    true,
    isBoolean
  );
  const [targetInput, setTargetInput] = useState(initialOpts.targetInput);
  const [zeroCycleOnly, setZeroCycleOnly] = useState(initialOpts.zeroCycleOnly);
  const [endMaxSecInput, setEndMaxSecInput] = useState(initialOpts.endMaxSecInput);
  const [endRateInput, setEndRateInput] = useState(initialOpts.endRateInput);
  const [netherCostInput, setNetherCostInput] = useState(
    initialOpts.netherCostInput
  );

  const [report, setReport] = useState<TargetSplitsReport | null>(null);
  const [customDraft, setCustomDraft] = useState<Record<string, number>>({});
  const [customDirty, setCustomDirty] = useState(false);
  const [loading, setLoading] = useState(true);
  const [calculating, setCalculating] = useState(false);
  const [inputError, setInputError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [guideOpen, setGuideOpen] = useStoredState<boolean>(
    "mcsr-analytics.targetSplits.guideOpen",
    false,
    isBoolean
  );

  // Persist category-specific target options whenever they change
  useEffect(() => {
    writeStoredJson<StoredCategoryTargetOpts>(targetOptsStorageKey(category.id), {
      targetInput,
      zeroCycleOnly,
      endMaxSecInput,
      endRateInput,
      netherCostInput,
    });
  }, [
    category.id,
    targetInput,
    zeroCycleOnly,
    endMaxSecInput,
    endRateInput,
    netherCostInput,
  ]);

  const effStartDate = autoRecency ? null : (rangeFilter.startDate ?? null);
  const effEndDate = autoRecency ? null : (rangeFilter.endDate ?? null);
  const effRecentRuns = autoRecency ? null : (rangeFilter.recentRuns ?? null);
  const effMinWorldNum = autoRecency ? null : (rangeFilter.minWorldNum ?? null);
  const effMaxWorldNum = autoRecency ? null : (rangeFilter.maxWorldNum ?? null);

  const buildRequestPayload = useCallback(
    (includeCustom: boolean): TargetSplitsRequest | null => {
      setInputError(null);
      let targetSec: number | null = null;
      if (targetInput.trim()) {
        const parsed = parseMmssInput(targetInput);
        if (parsed === null || parsed < 30 || parsed > 7200) {
          setInputError("目標タイムは M:SS 形式（例: 14:25）で入力してください。");
          return null;
        }
        targetSec = parsed;
      }

      let endClearRate: number | null = null;
      if (endRateInput.trim()) {
        const pct = Number(endRateInput);
        if (!Number.isFinite(pct) || pct < 5 || pct > 100) {
          setInputError("エンド成功率は 5〜100 (%) の範囲で入力してください。");
          return null;
        }
        endClearRate = pct / 100;
      }

      let endMaxSec: number | null = null;
      if (zeroCycleOnly) {
        const parsed = Number(endMaxSecInput);
        if (!Number.isFinite(parsed) || parsed < 15 || parsed > 1800) {
          setInputError("エンド上限秒数は 15〜1800 秒で入力してください。");
          return null;
        }
        endMaxSec = Math.round(parsed);
      }

      let netherCostOverride: number | null = null;
      if (netherCostInput.trim()) {
        const parsed = parseMmssInput(netherCostInput);
        if (parsed === null || parsed < 10 || parsed > 7200) {
          setInputError("ネザー生成コストは M:SS 形式（例: 10:00）で入力してください。");
          return null;
        }
        netherCostOverride = parsed;
      }

      return {
        target_sec: targetSec,
        start_date: effStartDate,
        end_date: effEndDate,
        recent_runs: effRecentRuns,
        min_world_num: effMinWorldNum,
        max_world_num: effMaxWorldNum,
        auto_recency: autoRecency,
        mode,
        end_clear_rate: endClearRate,
        end_max_sec: endMaxSec,
        nether_cost_override_sec: netherCostOverride,
        custom_cutoffs: includeCustom ? customDraft : null,
      };
    },
    [
      targetInput,
      endRateInput,
      zeroCycleOnly,
      endMaxSecInput,
      netherCostInput,
      effStartDate,
      effEndDate,
      effRecentRuns,
      effMinWorldNum,
      effMaxWorldNum,
      autoRecency,
      mode,
      customDraft,
    ]
  );

  const runCalculate = useCallback(
    async (includeCustom = false) => {
      const payload = buildRequestPayload(includeCustom);
      if (!payload) return;
      setCalculating(true);
      try {
        const res = await fetchTargetSplits(category.id, payload);
        setReport(res);
        if (res.current_pb_sec) {
          onCurrentPbResolved?.(fmtMmss(res.current_pb_sec));
        }
        if (!includeCustom && res.feasible) {
          const nextDraft: Record<string, number> = {};
          for (const sp of res.splits) {
            if (sp.key !== "clear") {
              nextDraft[sp.key] = sp.target_sec;
            }
          }
          setCustomDraft(nextDraft);
          setCustomDirty(false);
        }
      } catch (err) {
        setInputError(err instanceof Error ? err.message : "算出に失敗しました");
      } finally {
        setLoading(false);
        setCalculating(false);
      }
    },
    [buildRequestPayload, category.id, onCurrentPbResolved]
  );

  // Auto-calculate on category / range / recency mode / policy mode / sync change
  useEffect(() => {
    void runCalculate(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    category.id,
    effStartDate,
    effEndDate,
    effRecentRuns,
    effMinWorldNum,
    effMaxWorldNum,
    autoRecency,
    mode,
    zeroCycleOnly,
    refreshNonce,
  ]);

  useEffect(() => {
    if (!onExportDataChange) return;
    if (!report) {
      onExportDataChange(null);
      return;
    }
    onExportDataChange({
      kind: "target_splits",
      categoryId: category.id,
      report,
    });
  }, [category.id, report, onExportDataChange]);

  const adjustCustomSplit = (key: string, deltaSec: number) => {
    const maxSec = report?.target_sec ?? 3600;
    setCustomDraft((prev) => {
      const current = prev[key] ?? 0;
      const next = Math.max(10, Math.min(maxSec, current + deltaSec));
      return { ...prev, [key]: next };
    });
    setCustomDirty(true);
  };

  const resetCustomToModel = () => {
    if (!report) return;
    const nextDraft: Record<string, number> = {};
    for (const sp of report.splits) {
      if (sp.key !== "clear") nextDraft[sp.key] = sp.target_sec;
    }
    setCustomDraft(nextDraft);
    setCustomDirty(false);
    void runCalculate(false);
  };

  const buildActiveExportText = useCallback((): string => {
    if (!report || !report.feasible) return "";
    const useCustom = Boolean(report.custom_metrics && !customDirty);
    return (
      report.splits
        .map((sp) => {
          const sec =
            sp.key === "clear"
              ? sp.target_sec
              : useCustom
                ? sp.custom_sec
                : sp.target_sec;
          return `${sp.label} ${fmtMmss(sec)}`;
        })
        .join("\n") + "\n"
    );
  }, [report, customDirty]);

  const handleCopy = async () => {
    const txt = buildActiveExportText();
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setInputError("クリップボードへのコピーに失敗しました。");
    }
  };

  const handleDownloadTxt = () => {
    const txt = buildActiveExportText();
    if (!txt || !report?.target_sec) return;
    const mins = Math.floor(report.target_sec / 60);
    const secs = String(report.target_sec % 60).padStart(2, "0");
    const blob = new Blob([txt], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${category.id}_target_${mins}m${secs}s.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // ECharts comparison chart: Adopted Target vs Theoretical Optimal (cumulative)
  const chartOption = useMemo<EChartsCoreOption>(() => {
    const splits = report?.splits ?? [];
    const labels = splits.map((s) => s.short);
    const adopted = splits.map((s) => s.target_sec);
    const optimal = splits.map((s) => s.optimal_sec);
    const custom = splits.map((s) =>
      s.key === "clear" ? s.target_sec : (customDraft[s.key] ?? s.target_sec)
    );
    const hasCustomDiff = splits.some(
      (s) => s.key !== "clear" && customDraft[s.key] !== undefined && customDraft[s.key] !== s.target_sec
    );

    const series: Record<string, unknown>[] = [
      {
        name: "採用基準",
        type: "bar",
        barMaxWidth: 26,
        data: adopted.map((v, idx) => ({
          value: v,
          itemStyle: {
            color: splits[idx]?.color || "#38bdf8",
            borderRadius: [3, 3, 0, 0],
          },
        })),
      },
      {
        name: "理論最適 (100%)",
        type: "line",
        data: optimal,
        smooth: false,
        symbol: "circle",
        symbolSize: 6,
        lineStyle: { color: "#94a3b8", width: 1.8, type: "dashed" },
        itemStyle: { color: "#cbd5e1" },
      },
    ];

    if (hasCustomDiff) {
      series.push({
        name: "カスタム調整",
        type: "line",
        data: custom,
        smooth: false,
        symbol: "diamond",
        symbolSize: 8,
        lineStyle: { color: "#fbbf24", width: 2.2 },
        itemStyle: { color: "#fbbf24" },
      });
    }

    return {
      backgroundColor: "transparent",
      textStyle: {
        fontFamily:
          "'Inter', 'Noto Sans JP', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
      },
      animationDuration: 220,
      grid: { left: 50, right: 16, top: 34, bottom: 32 },
      legend: {
        top: 2,
        right: 8,
        textStyle: { color: "#94a3b8", fontSize: 11 },
      },
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(13, 17, 23, 0.96)",
        borderColor: "#334155",
        textStyle: { color: "#e6edf3", fontSize: 12 },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const sp = splits[first?.dataIndex ?? -1];
          if (!sp) return "";
          const cVal = sp.key === "clear" ? sp.target_sec : (customDraft[sp.key] ?? sp.target_sec);
          const rows = [
            `<div style="font-weight:700;margin-bottom:4px;border-bottom:1px solid #334155;padding-bottom:3px">${sp.label}</div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px"><span style="color:#94a3b8">採用基準</span><b>${fmtMmss(sp.target_sec)}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px"><span style="color:#94a3b8">区間幅 (Δ)</span><b>+${fmtMmss(sp.delta_sec)}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:14px"><span style="color:#94a3b8">理論最適</span><b>${fmtMmss(sp.optimal_sec)}</b></div>`,
          ];
          if (cVal !== sp.target_sec) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:14px"><span style="color:#fbbf24">カスタム調整</span><b>${fmtMmss(cVal)}</b></div>`
            );
          }
          return rows.join("");
        },
      },
      xAxis: {
        type: "category",
        data: labels,
        axisLine: { lineStyle: { color: "#334155" } },
        axisTick: { show: false },
        axisLabel: { color: "#94a3b8", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)", type: "dashed" } },
        axisLabel: {
          color: "#94a3b8",
          fontSize: 11,
          formatter: (val: number) => fmtMmss(val),
        },
      },
      series,
    };
  }, [report, customDraft]);

  const activeMetrics = report?.custom_metrics ?? report?.metrics;
  const isShowingCustom = Boolean(report?.custom_metrics && !customDirty);

  return (
    <div className="space-y-4">
      {/* 1. パラメータ設定パネル */}
      <section
        data-export-section="target-settings"
        className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4"
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Sliders className="h-4 w-4 text-emerald-400" />
            <h2 className="text-sm font-semibold text-slate-200">
              目標スプリット算出条件（{category.label}）
            </h2>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex items-center gap-1.5">
              <span className="text-[11px] text-slate-400">データ選定:</span>
              <div className="inline-flex rounded-md bg-slate-900 p-0.5 ring-1 ring-slate-800">
                <button
                  type="button"
                  onClick={() => setAutoRecency(true)}
                  className={`whitespace-nowrap rounded px-2 py-0.5 text-[11px] font-medium transition ${
                    autoRecency
                      ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  自動推定
                </button>
                <button
                  type="button"
                  onClick={() => setAutoRecency(false)}
                  className={`whitespace-nowrap rounded px-2 py-0.5 text-[11px] font-medium transition ${
                    !autoRecency
                      ? "bg-slate-700 text-slate-100"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  上部フィルタ範囲
                </button>
              </div>
              <InfoTip text="自動推定（推奨）は時系列交差検証で半減期を自動決定し、最近のランほど重く、終盤などサンプルが少ない区間は自動で過去まで緩やかに補完します（上部フィルタの影響を受けません）。" />
            </div>
            <button
              type="button"
              onClick={() => setGuideOpen((v) => !v)}
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition ${
                guideOpen
                  ? "border-sky-500/50 bg-sky-500/15 text-sky-200"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:border-sky-500/50 hover:text-sky-200"
              }`}
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span>見方ガイド</span>
              {guideOpen ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </div>

        {guideOpen && (
          <div className="mb-3.5 rounded-lg border border-sky-500/30 bg-[#0d1117] p-3.5 text-xs leading-relaxed text-slate-300">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div>
                <div className="mb-1 font-semibold text-emerald-300">
                  1. 一番大事な場所：「採用基準」＝リセットライン
                </div>
                <p className="m-0 text-[11px] text-slate-400">
                  各スプリットに到達した時点で<strong className="text-slate-200">「採用基準」のタイムを超えていたらリセット</strong>すると、同じプレイ時間で最も早くPBが出ます。右上の「コピー」でそのままメモやタイマーに貼れます。
                </p>
              </div>
              <div>
                <div className="mb-1 font-semibold text-sky-300">
                  2. 「採用基準」と「理論最適」の違い
                </div>
                <p className="m-0 text-[11px] text-slate-400">
                  <strong className="text-slate-200">理論最適 (100%)</strong> は数学上の純粋最大効率ですが、ネザー入りコストが大きいため少し緩めに出ます。<strong className="text-slate-200">採用基準（実戦最適）</strong>は効率をほとんど落とさず疲労を減らせるよう引き締めた実戦用ラインです。
                </p>
              </div>
              <div>
                <div className="mb-1 font-semibold text-amber-300">
                  3. 「What-if 調整」の使い方
                </div>
                <p className="m-0 text-[11px] text-slate-400">
                  「この区間はもう少し早く切りたい」と思ったら、表の右端の <strong className="text-slate-200">− / +</strong> でタイムを動かして<strong className="text-slate-200">「このカスタム基準を評価」</strong>を押すと、時間効率や期待時間がどう変わるか実験できます。
                </p>
              </div>
              <div>
                <div className="mb-1 font-semibold text-violet-300">
                  4. 「自動推定」による現在実力の算出
                </div>
                <p className="m-0 text-[11px] text-slate-400">
                  デフォルトの<strong className="text-slate-200">自動推定</strong>では、時系列交差検証で最適な減衰半減期を自動決定し、序盤は直近の実力に追従しつつ終盤のサンプル不足も自動で補完します。特定の期間だけで検証したいときは「上部フィルタ範囲」に切り替えてください。
                </p>
              </div>
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-4">
          {/* 目標タイム */}
          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5">
            <label className="mb-1 block text-[11px] font-medium text-slate-400">
              目標クリアタイム (M:SS / 空欄で PB-1s)
            </label>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                placeholder={
                  report?.current_pb_sec
                    ? fmtMmss(Math.max(60, report.current_pb_sec - 1))
                    : "例: 14:25"
                }
                value={targetInput}
                onChange={(e) => setTargetInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void runCalculate(false);
                }}
                className="w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-100 tabular-nums placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none"
              />
              {report?.current_pb_sec && (
                <button
                  type="button"
                  onClick={() => {
                    setTargetInput("");
                  }}
                  title="現在PB - 1秒に戻す"
                  className="shrink-0 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[11px] text-slate-300 hover:border-slate-500"
                >
                  PB-1s
                </button>
              )}
            </div>
          </div>

          {/* 算出モード */}
          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 lg:col-span-2">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-[11px] font-medium text-slate-400">算出モード</span>
              <span className="truncate text-[10px] text-slate-500">
                {MODE_OPTIONS.find((o) => o.value === mode)?.desc}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-1 sm:grid-cols-4">
              {MODE_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setMode(opt.value)}
                  className={`rounded-md px-2 py-1 text-[11px] font-semibold transition ${
                    mode === opt.value
                      ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                      : "bg-slate-900 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {/* 実行ボタン */}
          <div className="flex flex-col justify-between gap-2 rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5">
            <div className="flex items-center justify-between gap-2">
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-300">
                <input
                  type="checkbox"
                  checked={zeroCycleOnly}
                  onChange={(e) => setZeroCycleOnly(e.target.checked)}
                  className="h-3.5 w-3.5 accent-emerald-500"
                />
                ゼロ前提
                <InfoTip text="ONにすると、エンド戦（end in→clear）の分布をゼロサイクル成功時の速い完走記録のみに絞って算出します。" />
              </label>
              {zeroCycleOnly && (
                <div className="inline-flex items-center gap-1 text-[11px] text-slate-400">
                  <span>≤</span>
                  <input
                    type="number"
                    min={15}
                    max={600}
                    value={endMaxSecInput}
                    onChange={(e) => setEndMaxSecInput(e.target.value)}
                    className="w-14 rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-right text-[11px] text-slate-100 tabular-nums"
                  />
                  <span>s</span>
                </div>
              )}
            </div>

            <button
              type="button"
              disabled={calculating}
              onClick={() => void runCalculate(false)}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
            >
              <Calculator className="h-3.5 w-3.5" />
              {calculating ? "計算中..." : "条件を反映して再計算"}
            </button>
          </div>
        </div>

        {/* 詳細オプション行 */}
        <div className="mt-2.5 flex flex-wrap items-center gap-4 border-t border-slate-800/80 pt-2.5 text-[11px]">
          <label className="inline-flex items-center gap-1.5 text-slate-400">
            <span>エンド成功率上書き (%):</span>
            <InfoTip text="空欄なら過去の実測クリア率を自動使用します。ゼロサイクル練習中などで想定成功率（例: 70%）を指定したいときに入力します。" />
            <input
              type="number"
              min={5}
              max={100}
              placeholder="自動"
              value={endRateInput}
              onChange={(e) => setEndRateInput(e.target.value)}
              className="w-16 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-right text-xs text-slate-100 tabular-nums placeholder:text-slate-600 focus:border-emerald-500 focus:outline-none"
            />
          </label>

          <label className="inline-flex items-center gap-1.5 text-slate-400">
            <span>ネザー生成コスト上書き (M:SS):</span>
            <InfoTip text="ネザー1回に入るまでに掛かる平均時間（リセット連打＋OW込み）。空欄なら実測ログから自動算出します。" />
            <input
              type="text"
              placeholder={
                report?.data_summary
                  ? fmtMmss(report.data_summary.empirical_nether_cost_sec)
                  : "自動"
              }
              value={netherCostInput}
              onChange={(e) => setNetherCostInput(e.target.value)}
              className="w-20 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-right text-xs text-slate-100 tabular-nums placeholder:text-slate-600 focus:border-emerald-500 focus:outline-none"
            />
          </label>

          {(targetInput || endRateInput || netherCostInput || zeroCycleOnly) && (
            <button
              type="button"
              onClick={() => {
                setTargetInput("");
                setEndRateInput("");
                setNetherCostInput("");
                setZeroCycleOnly(false);
              }}
              className="inline-flex items-center gap-1 text-slate-400 hover:text-slate-200"
            >
              <RotateCcw className="h-3 w-3" />
              条件リセット
            </button>
          )}
        </div>

        {inputError && !syncing && (
          <div className="mt-2.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {inputError}
          </div>
        )}
      </section>

      {(loading && !report) || (syncing && (!report || !report.feasible)) ? (
        <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center text-sm text-slate-400">
          {syncing
            ? "データを同期中... 完了後に最適スプリットを計算します"
            : "最適スプリットを計算中..."}
        </div>
      ) : !report || !report.feasible ? (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-6 text-center text-xs text-amber-200">
          {report?.error ?? "目標スプリットを算出できませんでした。"}
        </div>
      ) : (
        <>
          {/* 警告一覧 */}
          {report.warnings.length > 0 && (
            <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-200">
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px]">
                  {report.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          {/* 2. KPI サマリー */}
          <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-semibold text-slate-200">
                  期待効率サマリー（{category.label}）
                </h2>
                {isShowingCustom && (
                  <span className="rounded bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-300 ring-1 ring-amber-500/40">
                    What-if カスタム基準を評価中
                  </span>
                )}
              </div>
              {report.data_summary && (
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums">
                  {report.data_summary.auto_recency ? (
                    <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-emerald-200 ring-1 ring-emerald-500/35">
                      {report.data_summary.half_life_runs != null
                        ? `自動推定: 半減期 ${report.data_summary.half_life_runs}ラン / 有効N=${Math.round(report.data_summary.effective_n ?? report.data_summary.nether_count)}${report.data_summary.effective_start_date ? `（実質 ${report.data_summary.effective_start_date}〜）` : ""}`
                        : `自動推定: 分布安定のため全期間均等（N=${report.data_summary.nether_count}）`}
                    </span>
                  ) : (
                    <span className="rounded bg-slate-900/90 px-2 py-0.5 text-slate-300 ring-1 ring-slate-800">
                      指定範囲均等: {report.data_summary.start_date} 〜{" "}
                      {report.data_summary.end_date} ({report.data_summary.active_hours}h / N=
                      {report.data_summary.nether_count})
                    </span>
                  )}
                </div>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-3 lg:grid-cols-6">
              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>目標タイム</span>
                  <InfoTip text="目指すクリアタイム（初期値は現在PB - 1秒）。SoBは各区間の過去最速を合計した理論最速タイムです。" />
                </div>
                <div className="mt-1 text-lg font-bold tabular-nums text-emerald-400 sm:text-xl">
                  {fmtMmss(report.target_sec)}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  PB {fmtMmss(report.current_pb_sec)} / SoB{" "}
                  {fmtMmss(report.sum_of_best_sec)}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>期待更新時間</span>
                  <InfoTip text="このリセット基準で走り続けたとき、平均して何時間のプレイで1回目標タイムを切れるかの期待値です。" />
                </div>
                <div className="mt-1 text-lg font-bold tabular-nums text-slate-100 sm:text-xl">
                  {fmtHours(activeMetrics?.hours_per_pb)}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  理論最適 {fmtHours(report.optimal_metrics?.hours_per_pb)}
                </div>
              </div>

              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>時間効率</span>
                  <InfoTip text="理論最適（100%）と比べて何%のスピードで目標達成できるか。90%以上ならほぼロスなく走れています。" />
                </div>
                <div
                  className={`mt-1 text-lg font-bold tabular-nums sm:text-xl ${
                    (activeMetrics?.efficiency_pct ?? 0) >= 90
                      ? "text-emerald-400"
                      : (activeMetrics?.efficiency_pct ?? 0) >= 75
                        ? "text-amber-300"
                        : "text-rose-400"
                  }`}
                >
                  {activeMetrics ? `${activeMetrics.efficiency_pct.toFixed(1)}%` : "—"}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  標準モデル {report.metrics?.efficiency_pct.toFixed(1)}%
                </div>
              </div>

              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>1ネザー更新確率</span>
                  <InfoTip text="ネザーに1回入れたとき、そのまま目標タイム切りで完走できる確率です。" />
                </div>
                <div className="mt-1 text-lg font-bold tabular-nums text-sky-400 sm:text-xl">
                  {activeMetrics
                    ? `${activeMetrics.pb_prob_per_nether_pct.toFixed(3)}%`
                    : "—"}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  期待 約{activeMetrics?.expected_nethers ?? "—"} ネザー
                </div>
              </div>

              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>50%更新目安</span>
                  <InfoTip text="50%の確率（中央値・ふつうの運）で目標タイムが出るまでの目安プレイ時間とネザー回数です。" />
                </div>
                <div className="mt-1 text-lg font-bold tabular-nums text-amber-300 sm:text-xl">
                  {fmtHours(activeMetrics?.median_hours)}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  約 {activeMetrics?.median_nethers ?? "—"} ネザー
                </div>
              </div>

              <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
                <div className="flex items-center gap-1 text-[11px] text-slate-400">
                  <span>ネザー生成コスト</span>
                  <InfoTip text="リセット連打＋OWを含めてネザー1回を作るのにかかる平均時間。NPHは1時間あたりのネザー入り回数です。" />
                </div>
                <div className="mt-1 text-lg font-bold tabular-nums text-slate-100 sm:text-xl">
                  {fmtMmss(report.data_summary?.used_nether_cost_sec)}
                </div>
                <div className="mt-0.5 text-[10px] text-slate-500 tabular-nums">
                  実測 NPH {report.data_summary?.nph.toFixed(2)}
                </div>
              </div>
            </div>
          </section>

          {/* 3. 採用基準表 & What-if + 比較チャート */}
          <section className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4 lg:col-span-7">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-slate-200">
                    採用リセット基準 &amp; What-if 微調整
                  </h2>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    ±10秒ボタンで任意の基準を動かして期待効率への影響を確認できます
                  </p>
                </div>

                <div data-export-ignore className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleCopy()}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:border-emerald-500/50 hover:text-emerald-200"
                  >
                    {copied ? (
                      <>
                        <Check className="h-3.5 w-3.5 text-emerald-400" />
                        コピー済み
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        コピー
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadTxt}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200"
                  >
                    <Download className="h-3.5 w-3.5" />
                    .txt
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                      <th className="py-1.5 pr-2 font-medium">スプリット</th>
                      <th className="px-2 py-1.5 text-right font-medium">
                        <span className="inline-flex items-center justify-end gap-1">
                          採用基準
                          <InfoTip text="この時刻を過ぎて到達したらリセットすべき実戦ラインです。" />
                        </span>
                      </th>
                      <th className="px-2 py-1.5 text-right font-medium">
                        <span className="inline-flex items-center justify-end gap-1">
                          区間Δ
                          <InfoTip text="1つ前のスプリットからここまでに使ってよい持ち時間です。" />
                        </span>
                      </th>
                      <th className="px-2 py-1.5 text-right font-medium">
                        <span className="inline-flex items-center justify-end gap-1">
                          理論最適
                          <InfoTip text="数理上の純粋な効率100%ライン（粘り強めに出ます）。" />
                        </span>
                      </th>
                      <th className="px-2 py-1.5 text-right font-medium">理論差</th>
                      <th className="py-1.5 pl-2 text-right font-medium">
                        <span className="inline-flex items-center justify-end gap-1">
                          What-if 調整
                          <InfoTip text="±10秒で好みの基準に動かして「評価」を押すと、効率の変化をシミュレーションできます。" />
                        </span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70 tabular-nums">
                    {report.splits.map((sp) => {
                      const draftVal =
                        sp.key === "clear"
                          ? sp.target_sec
                          : (customDraft[sp.key] ?? sp.target_sec);
                      const isEdited =
                        sp.key !== "clear" && draftVal !== sp.target_sec;
                      return (
                        <tr key={sp.key} className="hover:bg-slate-800/40">
                          <td className="whitespace-nowrap py-2 pr-2">
                            <span className="inline-flex items-center gap-1.5 font-medium text-slate-200">
                              <span
                                className="h-2.5 w-2.5 rounded-xs"
                                style={{ backgroundColor: sp.color }}
                              />
                              {sp.label}
                            </span>
                          </td>
                          <td className="whitespace-nowrap px-2 py-2 text-right font-bold text-slate-100">
                            {fmtMmss(sp.target_sec)}
                          </td>
                          <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                            +{fmtMmss(sp.delta_sec)}
                          </td>
                          <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                            {fmtMmss(sp.optimal_sec)}
                          </td>
                          <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                            {sp.diff_sec === 0
                              ? "0s"
                              : `${sp.diff_sec > 0 ? "+" : ""}${sp.diff_sec}s`}
                          </td>
                          <td className="whitespace-nowrap py-2 pl-2 text-right">
                            {sp.key === "clear" ? (
                              <span className="text-[11px] text-slate-500">固定</span>
                            ) : (
                              <div className="inline-flex items-center gap-1">
                                <button
                                  type="button"
                                  data-export-ignore
                                  onClick={() => adjustCustomSplit(sp.key, -10)}
                                  className="rounded border border-slate-700 bg-slate-900 p-0.5 text-slate-300 hover:border-slate-500"
                                  title="-10秒"
                                >
                                  <Minus className="h-3 w-3" />
                                </button>
                                <span
                                  className={`min-w-[40px] text-center font-semibold ${
                                    isEdited ? "text-amber-300" : "text-slate-300"
                                  }`}
                                >
                                  {fmtMmss(draftVal)}
                                </span>
                                <button
                                  type="button"
                                  data-export-ignore
                                  onClick={() => adjustCustomSplit(sp.key, 10)}
                                  className="rounded border border-slate-700 bg-slate-900 p-0.5 text-slate-300 hover:border-slate-500"
                                  title="+10秒"
                                >
                                  <Plus className="h-3 w-3" />
                                </button>
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {(customDirty || report.custom_metrics) && (
                <div
                  data-export-ignore
                  className="mt-3 flex flex-wrap items-center justify-end gap-2 border-t border-slate-800/80 pt-3"
                >
                  <button
                    type="button"
                    onClick={resetCustomToModel}
                    className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-xs text-slate-300 hover:border-slate-500"
                  >
                    <RotateCcw className="h-3 w-3" />
                    モデル基準に戻す
                  </button>
                  <button
                    type="button"
                    disabled={calculating}
                    onClick={() => void runCalculate(true)}
                    className="inline-flex items-center gap-1.5 rounded-md bg-amber-500 px-3 py-1 text-xs font-semibold text-slate-950 transition hover:bg-amber-400 disabled:opacity-50"
                  >
                    <Calculator className="h-3.5 w-3.5" />
                    {calculating ? "評価中..." : "このカスタム基準を評価"}
                  </button>
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4 lg:col-span-5">
              <div className="mb-2">
                <h2 className="text-sm font-semibold text-slate-200">
                  採用基準 vs 理論最適 タイムライン
                </h2>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  棒＝採用基準 / 破線＝理論最適（100%）
                </p>
              </div>
              <EChart option={chartOption} height={330} />
            </div>
          </section>

          {/* 4. 各区間の実測 IGT 分布テーブル */}
          <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-200">
                各区間の実測 IGT 分布 &amp; 突破率（算出根拠）
              </h2>
              <span className="text-[11px] text-slate-400">
                SpeedRunIGT 実測値より自動抽出（突破率は上位60%好ペースラン基準）
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                    <th className="py-1.5 pr-2 font-medium">区間</th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      <span className="inline-flex items-center justify-end gap-1">
                        {report.data_summary?.auto_recency ? "有効N / 全N" : "N"}
                        {report.data_summary?.auto_recency && (
                          <InfoTip text="重み付け後の実効サンプル数（Kish N_eff）と全サンプル数です。終盤など全Nが少ない区間は自動で過去まで緩やかに拾います。" />
                        )}
                      </span>
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">最速</th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      <span className="inline-flex items-center justify-end gap-1">
                        P25
                        <InfoTip text="上位25%（速く通過できたとき）のタイムです。" />
                      </span>
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      <span className="inline-flex items-center justify-end gap-1">
                        中央値
                        <InfoTip text="ちょうど真ん中（ふつうのペース）のタイムです。" />
                      </span>
                    </th>
                    <th className="px-2 py-1.5 text-right font-medium">平均</th>
                    <th className="px-2 py-1.5 text-right font-medium">P75</th>
                    <th className="px-2 py-1.5 text-right font-medium">
                      <span className="inline-flex items-center justify-end gap-1">
                        突破率
                        <InfoTip text="好ペース（上位60%）で入ったランのうち次の区間まで進めた割合です。" />
                      </span>
                    </th>
                    <th className="py-1.5 pl-2 text-right font-medium">
                      <span className="inline-flex items-center justify-end gap-1">
                        失敗時滞在
                        <InfoTip text="次の区間に進めずリセット・死亡したとき、この区間で費やした時間の中央値です。" />
                      </span>
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 tabular-nums">
                  {report.stage_stats.map((st) => (
                    <tr key={`${st.from_key}-${st.to_key}`} className="hover:bg-slate-800/40">
                      <td className="whitespace-nowrap py-2 pr-2 font-medium text-slate-200">
                        {st.label}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                        {report.data_summary?.auto_recency &&
                        st.n_eff !== undefined &&
                        Math.round(st.n_eff) < st.count ? (
                          <span>
                            <b className="text-emerald-300">{Math.round(st.n_eff)}</b>
                            <span className="text-slate-500"> / {st.count}</span>
                          </span>
                        ) : (
                          st.count
                        )}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right font-semibold text-emerald-400">
                        {fmtMmss(st.min_sec)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                        {fmtMmss(st.p25_sec)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right font-semibold text-slate-100">
                        {fmtMmss(st.median_sec)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                        {fmtMmss(st.mean_sec)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                        {fmtMmss(st.p75_sec)}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right">
                        {st.p_surv !== null ? (
                          <span className="font-semibold text-sky-400">
                            {st.p_surv.toFixed(1)}%
                          </span>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                      </td>
                      <td className="whitespace-nowrap py-2 pl-2 text-right text-slate-400">
                        {st.fail_sec !== null ? fmtMmss(st.fail_sec) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
