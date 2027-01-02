import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BarChart3,
  ChevronLeft,
  ChevronRight,
  Compass,
  Crosshair,
  Table2,
  Trophy,
} from "lucide-react";
import { fetchRuns } from "../api/client";
import type {
  ActiveRangeFilter,
  Category,
  RunItem,
  RunsReport,
  StageMeta,
} from "../api/types";
import {
  readStoredJson,
  useStoredState,
  writeStoredJson,
} from "../hooks/useStoredState";
import type { ExportViewData } from "../lib/export";

interface RunReachViewProps {
  readonly category: Category;
  readonly rangeFilter: ActiveRangeFilter;
  readonly showPbChokeMarkers: boolean;
  readonly onTogglePbChokeMarkers: () => void;
  readonly refreshNonce: number;
  readonly syncing?: boolean;
  readonly onCurrentPbResolved?: (pbLabel: string | null) => void;
  readonly onExportDataChange?: (data: ExportViewData | null) => void;
}

type SubTab = "detail" | "world" | "table";
type SortOrder = "newest" | "oldest" | "fastest";
type YScaleMode = "auto" | "fixed";

const isSubTab = (v: unknown): v is SubTab =>
  v === "detail" || v === "world" || v === "table";
const isSortOrder = (v: unknown): v is SortOrder =>
  v === "newest" || v === "oldest" || v === "fastest";
const isYScaleMode = (v: unknown): v is YScaleMode =>
  v === "auto" || v === "fixed";
const isDetailPageSize = (v: unknown): v is number =>
  v === 25 || v === 50 || v === 100 || v === 99_999;
const isTablePageSize = (v: unknown): v is number =>
  v === 30 || v === 50 || v === 100;
const isStageKey = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.length <= 32;
const isPositiveNumber = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v) && v > 0;

function worldSpanStorageKey(catId: string): string {
  return `mcsr-analytics.runReach.worldSpan.${catId}`;
}

const DEFAULT_STAGE_ORDER = [
  "overworld",
  "nether_in",
  "bastion_in",
  "fort_in",
  "blind",
  "sh_in",
  "end_in",
  "clear",
] as const;

const DEFAULT_STAGE_COLORS: Record<string, string> = {
  overworld: "#64748B",
  found_villager: "#84CC16",
  nether_in: "#F87171",
  bastion_in: "#F59E0B",
  fort_in: "#EA580C",
  blind: "#06B6D4",
  nether_travel: "#06B6D4",
  crafted_ender_eye: "#2DD4BF",
  sh_in: "#3B82F6",
  end_in: "#A855F7",
  clear: "#10B981",
};

function fmtInt(n: number): string {
  return n.toLocaleString("ja-JP");
}

function fmtMmss(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || Number.isNaN(sec)) return "—";
  const total = Math.floor(Math.max(0, sec));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function niceYMaxSec(maxSec: number): number {
  const target = Math.max(300, maxSec * 1.14);
  const step = target <= 1800 ? 300 : 600;
  return Math.ceil(target / step) * step;
}

interface BarSegment {
  readonly y0: number;
  readonly y1: number;
  readonly stage: string;
}

interface SplitLine {
  readonly y: number;
  readonly stage: string;
}

function buildBarSegments(
  run: RunItem,
  splitKeys: readonly string[],
  stageRank: Record<string, number>
): {
  segments: BarSegment[];
  splitLines: SplitLine[];
} {
  const dur = Math.max(0, run.duration_sec);
  const events: Array<{ t: number; st: string }> = [];
  for (const key of splitKeys) {
    const val = run.splits[key];
    if (val !== undefined && val >= 0 && val <= dur) {
      events.push({ t: val, st: key });
    }
  }
  events.sort((a, b) =>
    a.t !== b.t ? a.t - b.t : (stageRank[a.st] ?? 99) - (stageRank[b.st] ?? 99)
  );

  const segments: BarSegment[] = [];
  const splitLines: SplitLine[] = [];
  let prevY = 0;
  let currStage = "overworld";

  for (const ev of events) {
    if (ev.st === "clear") continue;
    if (ev.t > prevY) {
      segments.push({ y0: prevY, y1: ev.t, stage: currStage });
    }
    splitLines.push({ y: ev.t, stage: ev.st });
    prevY = ev.t;
    currStage = ev.st;
  }

  if (dur > prevY) {
    segments.push({ y0: prevY, y1: dur, stage: currStage });
  } else if (segments.length === 0 && dur > 0) {
    segments.push({ y0: 0, y1: dur, stage: currStage });
  }

  return { segments, splitLines };
}

function computeSpanOptions(totalWorlds: number): Array<{ label: string; value: number }> {
  if (totalWorlds <= 3000) {
    return [
      { label: "100W", value: 100 },
      { label: "250W", value: 250 },
      { label: "500W", value: 500 },
      { label: "全期間", value: 9_999_999 },
    ];
  }
  return [
    { label: "5千W", value: 5_000 },
    { label: "1万W", value: 10_000 },
    { label: "2万W", value: 20_000 },
    { label: "5万W", value: 50_000 },
    { label: "全期間", value: 9_999_999 },
  ];
}

export function RunReachView({
  category,
  rangeFilter,
  showPbChokeMarkers,
  onTogglePbChokeMarkers,
  refreshNonce,
  syncing = false,
  onCurrentPbResolved,
  onExportDataChange,
}: RunReachViewProps) {
  const [report, setReport] = useState<RunsReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [subTab, setSubTab] = useStoredState<SubTab>(
    "mcsr-analytics.runReach.subTab",
    "detail",
    isSubTab
  );
  const [minStage, setMinStage] = useStoredState<string>(
    "mcsr-analytics.runReach.minStage",
    "nether_in",
    isStageKey
  );
  const [detailPageSize, setDetailPageSize] = useStoredState<number>(
    "mcsr-analytics.runReach.detailPageSize",
    50,
    isDetailPageSize
  );
  const [worldSpan, setWorldSpan] = useState<number>(() =>
    readStoredJson(worldSpanStorageKey(category.id), 20_000, isPositiveNumber)
  );
  const [tablePageSize, setTablePageSize] = useStoredState<number>(
    "mcsr-analytics.runReach.tablePageSize",
    50,
    isTablePageSize
  );
  const [sortOrder, setSortOrder] = useStoredState<SortOrder>(
    "mcsr-analytics.runReach.sortOrder",
    "newest",
    isSortOrder
  );
  const [yScaleMode, setYScaleMode] = useStoredState<YScaleMode>(
    "mcsr-analytics.runReach.yScaleMode",
    "auto",
    isYScaleMode
  );

  const [page, setPage] = useState<number>(0);
  const [onlyPbChokes, setOnlyPbChokes] = useState<boolean>(false);
  const [highlightedWorld, setHighlightedWorld] = useState<number | null>(null);
  const [hovered, setHovered] = useState<{
    run: RunItem;
    x: number;
    y: number;
  } | null>(null);

  const handleChangeWorldSpan = useCallback(
    (nextSpan: number) => {
      setWorldSpan(nextSpan);
      writeStoredJson(worldSpanStorageKey(category.id), nextSpan);
    },
    [category.id]
  );

  // Clear transient selection/hover & restore per-category worldSpan on category switch
  useEffect(() => {
    setHighlightedWorld(null);
    setHovered(null);
    setOnlyPbChokes(false);
    setWorldSpan(
      readStoredJson(worldSpanStorageKey(category.id), 20_000, isPositiveNumber)
    );
  }, [category.id]);

  // Fetch runs from API
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    fetchRuns(category.id, {
      startDate: rangeFilter.startDate,
      endDate: rangeFilter.endDate,
      recentRuns: rangeFilter.recentRuns,
      minWorldNum: rangeFilter.minWorldNum,
      maxWorldNum: rangeFilter.maxWorldNum,
    })
      .then((res) => {
        if (cancelled) return;
        setReport(res);
        // Validate minStage against this category's active stage profile
        const validKeys = res.stages.map((s) => s.key);
        const defaultFirstStage = validKeys[1] ?? "nether_in";
        setMinStage((prev) => {
          if (!res.keep_overworld_runs && prev === "overworld") {
            return defaultFirstStage;
          }
          if (validKeys.length > 0 && !validKeys.includes(prev)) {
            return defaultFirstStage;
          }
          return prev;
        });
        // Validate stored worldSpan against available options for this category's scale
        const opts = computeSpanOptions(res.total_worlds);
        const savedSpan = readStoredJson<number | null>(
          worldSpanStorageKey(category.id),
          null,
          (v): v is number | null => v === null || isPositiveNumber(v)
        );
        if (savedSpan !== null && opts.some((o) => o.value === savedSpan)) {
          setWorldSpan(savedSpan);
        } else {
          setWorldSpan((prev) =>
            opts.some((o) => o.value === prev)
              ? prev
              : opts[Math.min(2, opts.length - 1)].value
          );
        }
        if (res.pbs.length > 0) {
          const best = res.pbs[res.pbs.length - 1];
          onCurrentPbResolved?.(fmtMmss(best.duration_sec));
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "ランデータ取得に失敗しました");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [
    category.id,
    rangeFilter.startDate,
    rangeFilter.endDate,
    rangeFilter.recentRuns,
    rangeFilter.minWorldNum,
    rangeFilter.maxWorldNum,
    refreshNonce,
    onCurrentPbResolved,
  ]);

  useEffect(() => {
    if (!onExportDataChange) return;
    if (!report) {
      onExportDataChange(null);
      return;
    }
    onExportDataChange({
      kind: "run_reach",
      categoryId: category.id,
      report,
      viewState: {
        subTab,
        minStage,
        onlyPbChokes,
      },
    });
  }, [category.id, report, subTab, minStage, onlyPbChokes, onExportDataChange]);

  const stageOrder = useMemo<string[]>(() => {
    if (report?.stages && report.stages.length > 0) {
      return report.stages.map((s) => s.key);
    }
    return [...DEFAULT_STAGE_ORDER];
  }, [report]);

  const splitKeys = useMemo<string[]>(
    () => stageOrder.filter((k) => k !== "overworld"),
    [stageOrder]
  );

  const stageRank = useMemo<Record<string, number>>(
    () => Object.fromEntries(stageOrder.map((k, i) => [k, i])),
    [stageOrder]
  );

  const stageMetaMap = useMemo<Record<string, StageMeta>>(() => {
    const map: Record<string, StageMeta> = {};
    for (const st of report?.stages ?? []) {
      map[st.key] = st;
    }
    return map;
  }, [report]);

  const getStageColor = useCallback(
    (key: string) => stageMetaMap[key]?.color ?? DEFAULT_STAGE_COLORS[key] ?? "#64748B",
    [stageMetaMap]
  );

  const getStageLabel = useCallback(
    (key: string) => stageMetaMap[key]?.label ?? key,
    [stageMetaMap]
  );

  const getStageShort = useCallback(
    (key: string) => stageMetaMap[key]?.short ?? key,
    [stageMetaMap]
  );

  // Filtered chronological runs
  const filteredRuns = useMemo(() => {
    const all = report?.runs ?? [];
    const reqRank = stageRank[minStage] ?? 0;
    const byStage =
      reqRank <= 0
        ? all
        : all.filter((r) => (stageRank[r.furthest] ?? 0) >= reqRank);
    return onlyPbChokes ? byStage.filter((r) => r.is_pb_choke) : byStage;
  }, [report, minStage, onlyPbChokes, stageRank]);

  const chokeSummary = useMemo(() => {
    const list = report?.pb_chokes ?? [];
    const endCount = list.filter((r) => r.pb_choke?.stage === "end_in").length;
    const shCount = list.filter((r) => r.pb_choke?.stage === "sh_in").length;
    return { total: list.length, endCount, shCount };
  }, [report]);

  // World-scale range bounds
  const worldBounds = useMemo(() => {
    const maxW = Math.max(
      report?.total_worlds ?? 0,
      filteredRuns.length > 0 ? filteredRuns[filteredRuns.length - 1].world_num : 1
    );
    const minW =
      filteredRuns.length > 0 && filteredRuns[0].world_num > worldSpan
        ? Math.floor((filteredRuns[0].world_num - 1) / Math.max(1, worldSpan)) * worldSpan + 1
        : 1;
    return { minW, maxW: Math.max(minW, maxW) };
  }, [report, filteredRuns, worldSpan]);

  const spanOptions = useMemo(
    () => computeSpanOptions(report?.total_worlds ?? 0),
    [report?.total_worlds]
  );

  // Sorted list for table view
  const tableRuns = useMemo(() => {
    const copy = [...filteredRuns];
    if (sortOrder === "newest") {
      copy.sort((a, b) => b.world_num - a.world_num);
    } else if (sortOrder === "oldest") {
      copy.sort((a, b) => a.world_num - b.world_num);
    } else {
      copy.sort((a, b) => {
        if (a.status === "clear" && b.status !== "clear") return -1;
        if (a.status !== "clear" && b.status === "clear") return 1;
        return a.duration_sec - b.duration_sec;
      });
    }
    return copy;
  }, [filteredRuns, sortOrder]);

  // Total pages for current subTab
  const totalPages = useMemo(() => {
    if (subTab === "detail") {
      if (detailPageSize >= 99_999) return 1;
      return Math.max(1, Math.ceil(filteredRuns.length / detailPageSize));
    }
    if (subTab === "world") {
      if (worldSpan >= 9_999_999) return 1;
      const span = Math.max(1, worldBounds.maxW - worldBounds.minW + 1);
      return Math.max(1, Math.ceil(span / worldSpan));
    }
    return Math.max(1, Math.ceil(tableRuns.length / tablePageSize));
  }, [
    subTab,
    filteredRuns.length,
    detailPageSize,
    worldSpan,
    worldBounds,
    tableRuns.length,
    tablePageSize,
  ]);

  // Default to latest page when data or pagination parameters change
  useEffect(() => {
    setPage(subTab === "table" ? 0 : Math.max(0, totalPages - 1));
  }, [
    subTab,
    minStage,
    onlyPbChokes,
    detailPageSize,
    worldSpan,
    tablePageSize,
    sortOrder,
    category.id,
    rangeFilter.startDate,
    rangeFilter.endDate,
    rangeFilter.recentRuns,
    rangeFilter.minWorldNum,
    rangeFilter.maxWorldNum,
    totalPages,
  ]);

  const safePage = Math.min(Math.max(0, page), totalPages - 1);

  // Keyboard ← / → page navigation
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (e.key === "ArrowLeft") {
        setPage((p) => Math.max(0, p - 1));
      } else if (e.key === "ArrowRight") {
        setPage((p) => Math.min(totalPages - 1, p + 1));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [totalPages]);

  // Slice visible runs for current page
  const pageData = useMemo(() => {
    if (subTab === "detail") {
      if (detailPageSize >= 99_999) {
        return {
          runs: filteredRuns,
          xMin: 0,
          xMax: Math.max(1, filteredRuns.length - 1),
          label: `全 ${fmtInt(filteredRuns.length)} 件を表示`,
        };
      }
      const start = safePage * detailPageSize;
      const slice = filteredRuns.slice(start, start + detailPageSize);
      const firstW = slice[0]?.world_num;
      const lastW = slice[slice.length - 1]?.world_num;
      return {
        runs: slice,
        xMin: start,
        xMax: Math.max(start, start + slice.length - 1),
        label:
          slice.length > 0
            ? `#${fmtInt(firstW!)} 〜 #${fmtInt(lastW!)} (${start + 1}〜${start + slice.length} / ${fmtInt(filteredRuns.length)}件)`
            : "該当ランなし",
      };
    }

    if (subTab === "world") {
      const wStart =
        worldSpan >= 9_999_999
          ? worldBounds.minW
          : worldBounds.minW + safePage * worldSpan;
      const wEnd =
        worldSpan >= 9_999_999
          ? worldBounds.maxW
          : Math.min(worldBounds.maxW, wStart + worldSpan - 1);
      const slice = filteredRuns.filter(
        (r) => r.world_num >= wStart && r.world_num <= wEnd
      );
      return {
        runs: slice,
        xMin: wStart,
        xMax: Math.max(wStart + 1, wEnd),
        label: `World #${fmtInt(wStart)} 〜 #${fmtInt(wEnd)} (${fmtInt(slice.length)}件)`,
      };
    }

    const start = safePage * tablePageSize;
    const slice = tableRuns.slice(start, start + tablePageSize);
    return {
      runs: slice,
      xMin: start,
      xMax: start + slice.length,
      label:
        tableRuns.length > 0
          ? `${start + 1}〜${start + slice.length} / ${fmtInt(tableRuns.length)}件`
          : "該当ランなし",
    };
  }, [
    subTab,
    detailPageSize,
    filteredRuns,
    safePage,
    worldSpan,
    worldBounds,
    tableRuns,
    tablePageSize,
  ]);

  // Fixed vs Auto Y-axis max
  const globalMaxDur = useMemo(
    () =>
      filteredRuns.reduce(
        (m, r) => Math.max(m, Math.min(r.duration_sec, 3600)),
        600
      ),
    [filteredRuns]
  );

  const yMaxSec = useMemo(() => {
    if (yScaleMode === "fixed") return niceYMaxSec(globalMaxDur);
    const localMax = pageData.runs.reduce(
      (m, r) => Math.max(m, r.duration_sec),
      300
    );
    return niceYMaxSec(localMax);
  }, [yScaleMode, globalMaxDur, pageData.runs]);

  const yTicks = useMemo(() => {
    const step = yMaxSec <= 1200 ? 180 : yMaxSec <= 2400 ? 300 : 600;
    const ticks: number[] = [];
    for (let t = 0; t <= yMaxSec; t += step) ticks.push(t);
    if (ticks[ticks.length - 1] !== yMaxSec) ticks.push(yMaxSec);
    return ticks;
  }, [yMaxSec]);

  // Jump directly to a specific world_num (from PB strip or Table)
  const jumpToWorld = useCallback(
    (worldNum: number, targetTab?: SubTab) => {
      const nextTab = targetTab ?? (subTab === "table" ? "detail" : subTab);
      if (nextTab !== subTab) {
        setSubTab(nextTab);
      }
      setHighlightedWorld(worldNum);

      // Ensure stage/choke filter doesn't hide the target run
      const runObj = (report?.runs ?? []).find((r) => r.world_num === worldNum);
      let activeRuns = filteredRuns;
      const needsClearChoke = onlyPbChokes && runObj && !runObj.is_pb_choke;
      const needsClearStage =
        runObj && (stageRank[runObj.furthest] ?? 0) < (stageRank[minStage] ?? 0);
      if (needsClearChoke) {
        setOnlyPbChokes(false);
      }
      if (needsClearStage) {
        setMinStage(
          report?.keep_overworld_runs ? "overworld" : (stageOrder[1] ?? "nether_in")
        );
      }
      if (needsClearChoke || needsClearStage) {
        activeRuns = report?.runs ?? [];
      }

      if (nextTab === "detail") {
        if (detailPageSize >= 99_999) {
          setPage(0);
        } else {
          const idx = activeRuns.findIndex((r) => r.world_num === worldNum);
          if (idx >= 0) {
            setPage(Math.floor(idx / detailPageSize));
          }
        }
      } else if (nextTab === "world") {
        if (worldSpan >= 9_999_999) {
          setPage(0);
        } else {
          const offset = Math.max(0, worldNum - worldBounds.minW);
          setPage(Math.floor(offset / worldSpan));
        }
      }
    },
    [
      subTab,
      report,
      filteredRuns,
      minStage,
      onlyPbChokes,
      detailPageSize,
      worldSpan,
      worldBounds.minW,
      stageOrder,
      stageRank,
    ]
  );

  // Page-level stage badge summary
  const pageStats = useMemo(() => {
    const list = pageData.runs;
    const clears = list.filter((r) => r.status === "clear").length;
    const ends = list.filter((r) => "end_in" in r.splits).length;
    const shs = list.filter((r) => "sh_in" in r.splits).length;
    const deaths = list.filter((r) => r.status === "death").length;
    const pbs = list.filter((r) => r.is_pb).length;
    const chokes = list.filter((r) => r.is_pb_choke).length;
    return { count: list.length, shs, ends, clears, deaths, pbs, chokes };
  }, [pageData.runs]);

  // SVG dimensions
  const chartW = 1260;
  const chartH = 420;
  const padL = 54;
  const padR = 24;
  const padT = 36;
  const padB = 52;
  const plotW = chartW - padL - padR;
  const plotH = chartH - padT - padB;

  const yOf = useCallback(
    (sec: number) => padT + plotH - (Math.min(sec, yMaxSec) / yMaxSec) * plotH,
    [plotH, yMaxSec]
  );

  // Minimap click handler
  const handleMinimapClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    if (subTab === "detail") {
      if (detailPageSize >= 99_999) {
        setPage(0);
      } else {
        const targetIdx = Math.floor(ratio * Math.max(0, filteredRuns.length - 1));
        setPage(Math.floor(targetIdx / detailPageSize));
      }
    } else if (subTab === "world") {
      if (worldSpan >= 9_999_999) {
        setPage(0);
      } else {
        const targetW =
          worldBounds.minW + ratio * Math.max(1, worldBounds.maxW - worldBounds.minW);
        setPage(Math.floor((targetW - worldBounds.minW) / worldSpan));
      }
    }
  };

  if ((loading || syncing) && !report) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center text-sm text-slate-400">
        {syncing ? "データを同期中... 完了後に自動で表示されます" : "ランデータを読み込み中..."}
      </div>
    );
  }

  if (error && !syncing) {
    return (
      <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-6 text-center text-sm text-rose-200">
        エラー: {error}
      </div>
    );
  }

  const stageFilterChoices = stageOrder
    .filter((k) => k !== "overworld" || Boolean(report?.keep_overworld_runs))
    .map((k) => {
      const short = getStageShort(k);
      return {
        key: k,
        label: k === "clear" ? "Clear" : `${short}+`,
      };
    });

  // Minimap viewport highlight ratio
  const minimapHighlight = (() => {
    if (subTab === "detail") {
      if (filteredRuns.length === 0) return { xPct: 0, wPct: 100 };
      if (detailPageSize >= 99_999) return { xPct: 0, wPct: 100 };
      const start = safePage * detailPageSize;
      const len = pageData.runs.length;
      return {
        xPct: (start / filteredRuns.length) * 100,
        wPct: Math.max(1.5, (len / filteredRuns.length) * 100),
      };
    }
    const spanAll = Math.max(1, worldBounds.maxW - worldBounds.minW);
    return {
      xPct: ((pageData.xMin - worldBounds.minW) / spanAll) * 100,
      wPct: Math.max(1.5, ((pageData.xMax - pageData.xMin) / spanAll) * 100),
    };
  })();

  return (
    <div className="space-y-4">
      {/* 1. 到達サマリーセクション */}
      <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-200">
            到達度サマリー（{category.label}）
          </h2>
          <span data-export-ignore className="text-[11px] text-slate-400">
            各ステージをクリックして絞り込み / キーボード{" "}
            <kbd className="rounded border border-slate-700 bg-slate-900 px-1 py-0.5 text-[10px] text-slate-300">
              ←
            </kbd>{" "}
            <kbd className="rounded border border-slate-700 bg-slate-900 px-1 py-0.5 text-[10px] text-slate-300">
              →
            </kbd>{" "}
            でページ移動
          </span>
        </div>

        <div
          className={`grid grid-cols-3 gap-2 sm:grid-cols-4 ${
            (report?.reach_stats.length ?? 0) <= 8
              ? "lg:grid-cols-8"
              : "lg:grid-cols-9"
          }`}
        >
          {(report?.reach_stats ?? []).map((st) => {
            const isFilterable = st.key !== "total_worlds";
            const isActive = isFilterable && minStage === st.key;
            return (
              <button
                key={st.key}
                type="button"
                disabled={!isFilterable}
                onClick={() => {
                  if (isFilterable) setMinStage(st.key);
                }}
                className={`rounded-lg border p-2 text-left transition ${
                  isActive
                    ? "border-sky-500/60 bg-sky-500/10"
                    : "border-slate-800/80 bg-[#0d1117] hover:border-slate-700"
                } ${!isFilterable ? "cursor-default" : "cursor-pointer"}`}
              >
                <div className="flex items-center gap-1.5 text-[10px] text-slate-400">
                  <span
                    className="h-2 w-2 shrink-0 rounded-xs"
                    style={{ backgroundColor: st.color }}
                  />
                  <span className="truncate font-medium">{st.short}</span>
                </div>
                <div className="mt-1 text-base font-bold tabular-nums text-slate-100">
                  {fmtInt(st.count)}
                </div>
                <div className="mt-0.5 truncate text-[10px] tabular-nums text-slate-500">
                  {st.key === "total_worlds"
                    ? "総ワールド"
                    : st.pct_of_nether !== null
                      ? `N比 ${st.pct_of_nether.toFixed(1)}%`
                      : `${st.pct_of_worlds.toFixed(2)}%`}
                </div>
              </button>
            );
          })}
        </div>

        {/* PB クイックジャンプ帯 */}
        {report && report.pbs.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-800/80 pt-3">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-amber-300">
              <Trophy className="h-3.5 w-3.5" />
              PBジャンプ:
            </span>
            {report.pbs.map((pb) => {
              const active = highlightedWorld === pb.world_num;
              return (
                <button
                  key={pb.world_num}
                  type="button"
                  onClick={() => jumpToWorld(pb.world_num)}
                  title={`${pb.world_name} (${pb.date})`}
                  className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold tabular-nums transition ${
                    active
                      ? "bg-amber-400 text-slate-950 ring-1 ring-amber-300"
                      : "bg-amber-500/15 text-amber-200 ring-1 ring-amber-500/35 hover:bg-amber-500/25"
                  }`}
                >
                  <span>★ {fmtMmss(pb.duration_sec)}</span>
                  <span className="text-[10px] opacity-75">
                    #{fmtInt(pb.world_num)}
                  </span>
                </button>
              );
            })}
          </div>
        )}
        {/* PB Choke サマリー帯 */}
        {report && chokeSummary.total > 0 && (
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2.5 text-[11px]">
            <div className="flex flex-wrap items-center gap-2 tabular-nums">
              <span className="inline-flex items-center gap-1 font-semibold text-red-300">
                ✕ PB Choke: {fmtInt(chokeSummary.total)}件
              </span>
              <span className="inline-flex items-center gap-1.5 text-[10.5px]">
                <span className="rounded bg-red-500/25 px-1.5 py-0.5 font-semibold text-red-200 ring-1 ring-red-500/55">
                  End {fmtInt(chokeSummary.endCount)}
                </span>
                <span className="rounded bg-rose-300/10 px-1.5 py-0.5 font-medium text-rose-200/90 ring-1 ring-rose-300/35">
                  SH {fmtInt(chokeSummary.shCount)}
                </span>
              </span>
              {report.pb_choke_thresholds && (
                <span
                  className="rounded bg-slate-900/90 px-2 py-0.5 text-[10px] text-slate-400 ring-1 ring-slate-800"
                  title={
                    report.pb_choke_thresholds.end_threshold_source ===
                    "zero_cycle_median"
                      ? `end in → clear ≤${report.pb_choke_thresholds.zero_cycle_max_sec}s 中央値 (N=${report.pb_choke_thresholds.zero_cycle_count}) + sh in → end in 中央値 (N=${report.pb_choke_thresholds.sh_to_end_count})`
                      : report.pb_choke_thresholds.end_threshold_source ===
                          "all_clear_median"
                        ? `ゼロサイクル実績0件のため全完走 end in → clear 中央値 (N=${report.pb_choke_thresholds.all_end_clear_count}) + sh in → end in 中央値 (N=${report.pb_choke_thresholds.sh_to_end_count})`
                        : "完走実績がないためデフォルト基準を使用"
                  }
                >
                  {report.pb_choke_thresholds.end_threshold_source ===
                  "zero_cycle_median"
                    ? "ゼロ中央値基準"
                    : report.pb_choke_thresholds.end_threshold_source ===
                        "all_clear_median"
                      ? "全完走中央値基準"
                      : "デフォルト基準"}
                  : End残り≥{report.pb_choke_thresholds.end_threshold_label} / SH残り≥
                  {report.pb_choke_thresholds.sh_threshold_label}
                </span>
              )}
            </div>
            <button
              type="button"
              data-export-ignore
              onClick={() => setOnlyPbChokes((v) => !v)}
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold transition ${
                onlyPbChokes
                  ? "bg-rose-500 text-white ring-1 ring-rose-400"
                  : "bg-rose-500/15 text-rose-200 ring-1 ring-rose-500/35 hover:bg-rose-500/25"
              }`}
            >
              {onlyPbChokes ? "✕ Choke絞り込み中（解除）" : "Chokeのみ表示"}
            </button>
          </div>
        )}
      </section>
      <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
        <div className="flex flex-col gap-3">
          {/* サブタブ＋フィルタ行 */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="inline-flex rounded-lg bg-slate-900 p-1 ring-1 ring-slate-800">
              {(
                [
                  ["detail", "ラン別棒グラフ", BarChart3],
                  ["world", "ワールド数比例", Compass],
                  ["table", "一覧テーブル", Table2],
                ] as const
              ).map(([key, label, Icon]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSubTab(key)}
                  className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    subTab === key
                      ? "bg-slate-800 text-slate-100 shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{label}</span>
                </button>
              ))}
            </div>

            <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto sm:flex-wrap sm:overflow-visible">
              <span className="mr-1 text-[11px] font-medium text-slate-400">到達:</span>
              {stageFilterChoices.map((ch) => (
                <button
                  key={ch.key}
                  type="button"
                  onClick={() => setMinStage(ch.key)}
                  className={`shrink-0 whitespace-nowrap rounded-md px-2 py-1 text-[11px] font-medium transition ${
                    minStage === ch.key
                      ? "bg-sky-500/20 text-sky-300 ring-1 ring-sky-500/40"
                      : "bg-slate-900 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {ch.label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setOnlyPbChokes((v) => !v)}
                className={`shrink-0 whitespace-nowrap rounded-md px-2 py-1 text-[11px] font-medium tabular-nums transition ${
                  onlyPbChokes
                    ? "bg-rose-500/25 text-rose-200 ring-1 ring-rose-500/50"
                    : "bg-slate-900 text-slate-400 hover:text-rose-200"
                }`}
              >
                ✕ Choke{chokeSummary.total > 0 ? ` (${chokeSummary.total})` : ""}
              </button>
            </div>
          </div>

          {/* ページサイズ / 縦軸 / ソート＆ページャー行 */}
          <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-slate-800/80 pt-2.5">
            <div className="flex flex-wrap items-center gap-3">
              {subTab === "detail" && (
                <div className="inline-flex items-center gap-1">
                  <span className="text-[11px] text-slate-400">表示数:</span>
                  {[
                    { label: "25", val: 25 },
                    { label: "50", val: 50 },
                    { label: "100", val: 100 },
                    { label: "すべて", val: 99_999 },
                  ].map((opt) => (
                    <button
                      key={opt.val}
                      type="button"
                      onClick={() => setDetailPageSize(opt.val)}
                      className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                        detailPageSize === opt.val
                          ? "bg-slate-700 text-slate-100"
                          : "bg-slate-900 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              )}

              {subTab === "world" && (
                <div className="inline-flex items-center gap-1">
                  <span className="text-[11px] text-slate-400">区間幅:</span>
                  {spanOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => handleChangeWorldSpan(opt.value)}
                      className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                        worldSpan === opt.value
                          ? "bg-slate-700 text-slate-100"
                          : "bg-slate-900 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              )}

              {subTab === "table" ? (
                <>
                  <div className="inline-flex items-center gap-1">
                    <span className="text-[11px] text-slate-400">並び順:</span>
                    {(
                      [
                        ["newest", "新しい順"],
                        ["oldest", "古い順"],
                        ["fastest", "速い順"],
                      ] as const
                    ).map(([k, lbl]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setSortOrder(k)}
                        className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                          sortOrder === k
                            ? "bg-slate-700 text-slate-100"
                            : "bg-slate-900 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {lbl}
                      </button>
                    ))}
                  </div>
                  <div className="inline-flex items-center gap-1">
                    <span className="text-[11px] text-slate-400">行数:</span>
                    {[30, 50, 100].map((n) => (
                      <button
                        key={n}
                        type="button"
                        onClick={() => setTablePageSize(n)}
                        className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                          tablePageSize === n
                            ? "bg-slate-700 text-slate-100"
                            : "bg-slate-900 text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        {n}
                      </button>
                    ))}
                  </div>
                </>
              ) : (
                <div className="inline-flex items-center gap-1">
                  <span className="text-[11px] text-slate-400">縦軸:</span>
                  {(
                    [
                      ["auto", "ページ自動"],
                      ["fixed", "全ページ固定"],
                    ] as const
                  ).map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setYScaleMode(k)}
                      className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                        yScaleMode === k
                          ? "bg-slate-700 text-slate-100"
                          : "bg-slate-900 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                  <span className="mx-1 h-3.5 w-px bg-slate-800" />
                  <button
                    type="button"
                    onClick={onTogglePbChokeMarkers}
                    className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
                      showPbChokeMarkers
                        ? "bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40"
                        : "bg-slate-900 text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    Chokeマーカー
                  </button>
                </div>
              )}
            </div>

            {/* ページャー */}
            <div className="flex items-center gap-2 text-xs tabular-nums">
              <span className="text-[11px] text-slate-400">{pageData.label}</span>
              <div data-export-ignore className="inline-flex items-center gap-1">
                <button
                  type="button"
                  disabled={safePage <= 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  className="inline-flex items-center rounded-md border border-slate-700 bg-slate-900 p-1 text-slate-300 transition hover:border-slate-500 disabled:opacity-40"
                  aria-label="前のページ"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <span className="min-w-[54px] text-center text-[11px] font-semibold text-slate-200">
                  {safePage + 1} / {totalPages}
                </span>
                <button
                  type="button"
                  disabled={safePage >= totalPages - 1}
                  onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                  className="inline-flex items-center rounded-md border border-slate-700 bg-slate-900 p-1 text-slate-300 transition hover:border-slate-500 disabled:opacity-40"
                  aria-label="次のページ"
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 3. メインコンテンツ (Chart or Table) */}
      {subTab !== "table" ? (
        <>
          <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
            {/* ページ内ミニ統計 */}
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-2 text-[11px] text-slate-400 tabular-nums">
              <div className="flex flex-wrap items-center gap-3">
                <span>
                  表示: <b className="text-slate-200">{pageStats.count}</b> 本
                </span>
                <span>
                  SH+: <b className="text-sky-400">{pageStats.shs}</b>
                </span>
                <span>
                  End+: <b className="text-purple-400">{pageStats.ends}</b>
                </span>
                <span>
                  Clear: <b className="text-emerald-400">{pageStats.clears}</b>
                </span>
                <span>
                  死亡終了: <b className="text-rose-400">{pageStats.deaths}</b>
                </span>
                {pageStats.pbs > 0 && (
                  <span className="font-semibold text-amber-300">
                    ★ PB {pageStats.pbs}件
                  </span>
                )}
                {pageStats.chokes > 0 && (
                  <span className="font-semibold text-rose-300">
                    ✕ Choke {pageStats.chokes}件
                  </span>
                )}
              </div>
              <span data-export-ignore>棒にホバーで全スプリット表示</span>
            </div>

            {pageData.runs.length === 0 ? (
              <div className="py-14 text-center text-xs text-slate-500">
                この区間・フィルタ条件に一致するランがありません。
              </div>
            ) : (
              <div className="overflow-x-auto">
                <svg
                  className="block w-full min-w-[740px] select-none"
                  viewBox={`0 0 ${chartW} ${chartH}`}
                  onMouseLeave={() => setHovered(null)}
                >
                  {/* Grid & Y-axis */}
                  {yTicks.map((t) => {
                    const y = yOf(t);
                    return (
                      <g key={t}>
                        <line
                          x1={padL}
                          x2={chartW - padR}
                          y1={y}
                          y2={y}
                          stroke="rgba(148,163,184,0.14)"
                          strokeDasharray={t === 0 ? undefined : "4 4"}
                        />
                        <text
                          x={padL - 8}
                          y={y + 4}
                          textAnchor="end"
                          fill="#94a3b8"
                          fontSize={10.5}
                        >
                          {fmtMmss(t)}
                        </text>
                      </g>
                    );
                  })}

                  {/* World-scale PB progression dashed curve */}
                  {subTab === "world" &&
                    (() => {
                      const span = Math.max(1, pageData.xMax - pageData.xMin);
                      const visiblePbs = pageData.runs.filter((r) => r.is_pb);
                      if (visiblePbs.length < 2) return null;
                      const d = visiblePbs
                        .map((pb, idx) => {
                          const cx =
                            padL + ((pb.world_num - pageData.xMin) / span) * plotW;
                          const cy = yOf(pb.duration_sec);
                          return `${idx === 0 ? "M" : "L"}${cx.toFixed(1)},${cy.toFixed(1)}`;
                        })
                        .join(" ");
                      return (
                        <path
                          d={d}
                          fill="none"
                          stroke="#fbbf24"
                          strokeWidth={1.6}
                          strokeDasharray="5 4"
                          opacity={0.75}
                        />
                      );
                    })()}

                  {/* Run Stacked Bars */}
                  {pageData.runs.map((run, idx) => {
                    const { segments, splitLines } = buildBarSegments(
                      run,
                      splitKeys,
                      stageRank
                    );
                    const isChokeMarked =
                      showPbChokeMarkers &&
                      Boolean(run.is_pb_choke && run.pb_choke);
                    const isEndChoke =
                      isChokeMarked && run.pb_choke?.stage === "end_in";
                    let cx: number;
                    let barW: number;
                    let slotX: number;
                    let slotW: number;

                    if (subTab === "detail") {
                      const n = pageData.runs.length;
                      slotW = plotW / n;
                      slotX = padL + idx * slotW;
                      cx = slotX + slotW / 2;
                      barW = Math.max(3, Math.min(28, slotW * 0.72));
                    } else {
                      const span = Math.max(1, pageData.xMax - pageData.xMin);
                      cx = padL + ((run.world_num - pageData.xMin) / span) * plotW;
                      barW = run.is_pb
                        ? 8
                        : isEndChoke
                          ? Math.max(6, Math.min(8, plotW / 155))
                          : isChokeMarked
                            ? Math.max(5, Math.min(7.5, plotW / 165))
                            : Math.max(3, Math.min(8, plotW / 180));
                      slotW = Math.max(barW + 4, 10);
                      slotX = cx - slotW / 2;
                    }

                    const bx = cx - barW / 2;
                    const topY = yOf(run.duration_sec);
                    const isHighlighted = highlightedWorld === run.world_num;
                    const isHovered = hovered?.run.world_num === run.world_num;
                    const showLabels =
                      subTab === "detail" && pageData.runs.length <= 60;
                    const labelStep = Math.max(
                      1,
                      Math.ceil(pageData.runs.length / 14)
                    );

                    return (
                      <g
                        key={run.world_num}
                        onMouseMove={(e) =>
                          setHovered({ run, x: e.clientX, y: e.clientY })
                        }
                        onClick={() => setHighlightedWorld(run.world_num)}
                        style={{ cursor: "pointer" }}
                      >
                        <rect
                          x={slotX}
                          y={padT}
                          width={slotW}
                          height={plotH}
                          fill={
                            isHighlighted
                              ? "rgba(251, 191, 36, 0.1)"
                              : isHovered
                                ? "rgba(148, 163, 184, 0.08)"
                                : "transparent"
                          }
                        />

                        {segments.map((seg, si) => {
                          const syTop = yOf(seg.y1);
                          const syBot = yOf(seg.y0);
                          const sh = Math.max(1, syBot - syTop);
                          return (
                            <rect
                              key={si}
                              x={bx}
                              y={syTop}
                              width={barW}
                              height={sh}
                              fill={getStageColor(seg.stage)}
                              opacity={isHovered || isHighlighted ? 1 : 0.9}
                            />
                          );
                        })}

                        {/* Crisp border for highlighted/hovered/PB/Choke bar */}
                        {(isHighlighted || isHovered || run.is_pb || isChokeMarked) && (
                          <rect
                            x={bx - 0.5}
                            y={topY - 0.5}
                            width={barW + 1}
                            height={Math.max(2, yOf(0) - topY + 1)}
                            fill="none"
                            stroke={
                              isHighlighted
                                ? "#fbbf24"
                                : run.is_pb
                                  ? "#fde047"
                                  : isEndChoke
                                    ? "#ef4444"
                                    : isChokeMarked
                                      ? "#fda4af"
                                      : "#e2e8f0"
                            }
                            strokeWidth={
                              isHighlighted
                                ? 2
                                : isEndChoke
                                  ? 1.6
                                  : isChokeMarked
                                    ? 1.2
                                    : 1.2
                            }
                            strokeDasharray={
                              !isHighlighted && !run.is_pb && isChokeMarked && !isEndChoke
                                ? "3 2"
                                : undefined
                            }
                          />
                        )}

                        {/* Split separator ticks */}
                        {barW >= 5 &&
                          splitLines.map((sl, sli) => {
                            const sy = yOf(sl.y);
                            return (
                              <line
                                key={sli}
                                x1={bx}
                                x2={bx + barW}
                                y1={sy}
                                y2={sy}
                                stroke="#0d1117"
                                strokeWidth={1}
                              />
                            );
                          })}

                        {/* PB star & time badge */}
                        {run.is_pb && (
                          <g pointerEvents="none">
                            <text
                              x={cx}
                              y={Math.max(14, topY - 14)}
                              textAnchor="middle"
                              fill="#fbbf24"
                              fontSize={11}
                              fontWeight={700}
                            >
                              ★ {fmtMmss(run.duration_sec)}
                            </text>
                          </g>
                        )}

                        {/* PB Choke marker (mm:ss; intensity differentiates end_in vs sh_in) */}
                        {!run.is_pb && isChokeMarked && run.pb_choke && (
                          <g pointerEvents="none">
                            <text
                              x={cx}
                              y={Math.max(13, topY - 6)}
                              textAnchor="middle"
                              fill={isEndChoke ? "#f87171" : "#fecdd3"}
                              fontSize={9.5}
                              fontWeight={isEndChoke ? 700 : 600}
                              opacity={isEndChoke ? 1 : 0.88}
                            >
                              ✕ {run.pb_choke.split_label}
                            </text>
                          </g>
                        )}

                        {/* Outcome short label for detail view */}
                        {!run.is_pb &&
                          !isChokeMarked &&
                          showLabels &&
                          (run.status === "clear" || run.status === "death") && (
                            <text
                              x={cx}
                              y={Math.max(12, topY - 5)}
                              textAnchor="middle"
                              fill={
                                run.status === "clear" ? "#34d399" : "#fda4af"
                              }
                              fontSize={9}
                              fontWeight={600}
                              pointerEvents="none"
                            >
                              {run.outcome_short}
                            </text>
                          )}

                        {/* X-axis tick label in detail mode */}
                        {subTab === "detail" &&
                          (idx % labelStep === 0 ||
                            idx === pageData.runs.length - 1) && (
                            <text
                              x={cx}
                              y={padT + plotH + 18}
                              textAnchor="middle"
                              fill="#94a3b8"
                              fontSize={10}
                            >
                              #{fmtInt(run.world_num)}
                            </text>
                          )}
                      </g>
                    );
                  })}

                  {/* X-axis labels in world-scale mode */}
                  {subTab === "world" &&
                    Array.from({ length: 6 }, (_, i) => {
                      const ratio = i / 5;
                      const wVal = Math.round(
                        pageData.xMin + ratio * (pageData.xMax - pageData.xMin)
                      );
                      const x = padL + ratio * plotW;
                      return (
                        <g key={i}>
                          <line
                            x1={x}
                            x2={x}
                            y1={padT + plotH}
                            y2={padT + plotH + 5}
                            stroke="#475569"
                          />
                          <text
                            x={x}
                            y={padT + plotH + 18}
                            textAnchor="middle"
                            fill="#94a3b8"
                            fontSize={10}
                          >
                            #{fmtInt(wVal)}
                          </text>
                        </g>
                      );
                    })}
                </svg>
              </div>
            )}

            {/* Legend */}
            <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-slate-800/80 pt-2.5 text-[11px] text-slate-400">
              {stageOrder.map((k) => (
                <span key={k} className="inline-flex items-center gap-1.5">
                  <span
                    className="h-2.5 w-2.5 rounded-xs"
                    style={{ backgroundColor: getStageColor(k) }}
                  />
                  <span>{getStageLabel(k)}</span>
                </span>
              ))}
              <span className="inline-flex items-center gap-1 text-amber-300">
                ★ PB Clear
              </span>
              {showPbChokeMarkers && (
                <>
                  <span className="inline-flex items-center gap-1 font-semibold text-red-400">
                    ✕ End Choke
                  </span>
                  <span className="inline-flex items-center gap-1 text-rose-200/85">
                    ✕ SH Choke
                  </span>
                </>
              )}
            </div>
          </section>

          {/* 4. クリック可能な全期間ミニマップ */}
          <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3">
            <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
              <span>
                <b className="text-slate-200">全期間ミニマップ</b>
                （クリックで対象ページへジャンプ / 青枠＝現在表示中）
              </span>
              <span className="tabular-nums">
                全 {fmtInt(filteredRuns.length)} 件 / Max #
                {fmtInt(worldBounds.maxW)}
              </span>
            </div>

            <svg
              className="block h-14 w-full cursor-pointer rounded-md border border-slate-800 bg-[#0d1117]"
              viewBox="0 0 1000 56"
              preserveAspectRatio="none"
              onClick={handleMinimapClick}
            >
              {filteredRuns.map((r, i) => {
                const x =
                  subTab === "detail"
                    ? ((i + 0.5) / Math.max(1, filteredRuns.length)) * 1000
                    : ((r.world_num - worldBounds.minW) /
                        Math.max(1, worldBounds.maxW - worldBounds.minW)) *
                      1000;
                const h = Math.max(
                  4,
                  Math.min(48, (r.duration_sec / Math.max(600, globalMaxDur)) * 46)
                );
                const isChokeMini = showPbChokeMarkers && Boolean(r.is_pb_choke);
                const isEndChokeMini =
                  isChokeMini && r.pb_choke?.stage === "end_in";
                return (
                  <rect
                    key={r.world_num}
                    x={x}
                    y={54 - h}
                    width={
                      r.is_pb
                        ? 3.5
                        : isEndChokeMini
                          ? 3.0
                          : isChokeMini
                            ? 2.2
                            : 1.8
                    }
                    height={h}
                    fill={
                      r.is_pb
                        ? "#fbbf24"
                        : isEndChokeMini
                          ? "#ef4444"
                          : isChokeMini
                            ? "#fda4af"
                            : getStageColor(r.furthest)
                    }
                    opacity={
                      r.is_pb
                        ? 1
                        : isEndChokeMini
                          ? 1
                          : isChokeMini
                            ? 0.78
                            : 0.72
                    }
                  />
                );
              })}

              {/* Current viewport window */}
              <rect
                x={(minimapHighlight.xPct / 100) * 1000}
                y={1}
                width={(minimapHighlight.wPct / 100) * 1000}
                height={54}
                fill="rgba(56, 189, 248, 0.14)"
                stroke="#38bdf8"
                strokeWidth={2}
              />
            </svg>
          </section>
        </>
      ) : (
        /* Table View */
        <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                  <th className="whitespace-nowrap py-2 pr-2 font-medium">World #</th>
                  <th className="whitespace-nowrap px-2 py-2 font-medium">日時</th>
                  <th className="whitespace-nowrap px-2 py-2 text-right font-medium">IGT</th>
                  <th className="whitespace-nowrap px-2 py-2 font-medium">到達</th>
                  <th className="whitespace-nowrap px-2 py-2 font-medium">結果</th>
                  {splitKeys.map((sk) => (
                    <th
                      key={sk}
                      className="whitespace-nowrap px-1.5 py-2 text-right font-medium"
                    >
                      {getStageShort(sk)}
                    </th>
                  ))}
                  <th data-export-ignore className="whitespace-nowrap px-2 py-2 font-medium">操作</th>
                  <th className="whitespace-nowrap py-2 pl-2 font-medium">備考 / 死因</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 tabular-nums">
                {pageData.runs.map((r) => (
                  <tr
                    key={r.world_num}
                    className={`hover:bg-slate-800/40 ${
                      r.is_pb
                        ? "bg-amber-500/5"
                        : r.is_pb_choke
                          ? r.pb_choke?.stage === "end_in"
                            ? "bg-red-500/10"
                            : "bg-rose-300/[0.04]"
                          : ""
                    }`}
                  >
                    <td className="whitespace-nowrap py-2 pr-2 font-semibold text-slate-200">
                      #{fmtInt(r.world_num)}
                    </td>
                    <td className="whitespace-nowrap px-2 py-2 text-slate-400">
                      {r.date || "—"}
                    </td>
                    <td className="whitespace-nowrap px-2 py-2 text-right font-bold text-slate-100">
                      {fmtMmss(r.duration_sec)}
                    </td>
                    <td className="whitespace-nowrap px-2 py-2">
                      <span
                        className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold"
                        style={{
                          backgroundColor: `${getStageColor(r.furthest)}22`,
                          color: getStageColor(r.furthest),
                        }}
                      >
                        {getStageShort(r.furthest)}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-2 py-2">
                      <div className="inline-flex flex-wrap items-center gap-1">
                        {r.is_pb ? (
                          <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-300 ring-1 ring-amber-500/40">
                            ★ PB
                          </span>
                        ) : r.status === "clear" ? (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/30">
                            CLEAR
                          </span>
                        ) : r.status === "death" ? (
                          <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300 ring-1 ring-rose-500/30">
                            {r.outcome_short}
                          </span>
                        ) : (
                          <span className="text-slate-500">Reset</span>
                        )}
                        {r.is_pb_choke && r.pb_choke && (
                          <span
                            title={
                              r.pb_choke.pb_at_time_label && r.pb_choke.remaining_label
                                ? `${r.pb_choke.stage_label} ${r.pb_choke.split_label} / 当時PB ${r.pb_choke.pb_at_time_label} (残り +${r.pb_choke.remaining_label})`
                                : `${r.pb_choke.stage_label} ${r.pb_choke.split_label} / 初クリア前（完走で初PB）`
                            }
                            className={`rounded px-1.5 py-0.5 text-[10px] ring-1 ${
                              r.pb_choke.stage === "end_in"
                                ? "bg-red-500/25 font-bold text-red-200 ring-red-500/60"
                                : "bg-rose-300/10 font-semibold text-rose-200/90 ring-rose-300/35"
                            }`}
                          >
                            ✕ Choke ({r.pb_choke.stage_short} {r.pb_choke.split_label})
                          </span>
                        )}
                      </div>
                    </td>
                    {splitKeys.map((sk) => (
                      <td
                        key={sk}
                        className="whitespace-nowrap px-1.5 py-2 text-right text-slate-300"
                      >
                        {r.splits[sk] !== undefined ? fmtMmss(r.splits[sk]) : "—"}
                      </td>
                    ))}
                    <td data-export-ignore className="whitespace-nowrap px-2 py-2">
                      <button
                        type="button"
                        onClick={() => jumpToWorld(r.world_num, "detail")}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-medium text-sky-300 transition hover:border-sky-500/50"
                      >
                        <Crosshair className="h-3 w-3" />
                        グラフ
                      </button>
                    </td>
                    <td className="max-w-[240px] truncate py-2 pl-2 text-[11px] text-slate-400">
                      {r.death_msg ?? (r.rods_collected > 0 ? `Rods: ${r.rods_collected}` : "")}
                    </td>
                  </tr>
                ))}
                {pageData.runs.length === 0 && (
                  <tr>
                    <td colSpan={7 + splitKeys.length} className="py-10 text-center text-slate-500">
                      該当するランがありません。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Floating Tooltip */}
      {hovered && (
        <div
          data-export-ignore
          className="pointer-events-none fixed z-50 min-w-[225px] rounded-xl border border-slate-700 bg-[#0d1117]/95 p-3 text-xs text-slate-100 shadow-2xl"
          style={{
            left: Math.min(window.innerWidth - 260, hovered.x + 16),
            top: Math.max(12, Math.min(window.innerHeight - 280, hovered.y - 20)),
          }}
        >
          <div className="mb-1.5 flex items-center justify-between gap-3 border-b border-slate-800 pb-1.5">
            <span className="font-bold text-slate-100">
              {hovered.run.world_name}
            </span>
            {hovered.run.is_pb ? (
              <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold text-amber-300">
                ★ PB
              </span>
            ) : hovered.run.is_pb_choke && hovered.run.pb_choke ? (
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] ring-1 ${
                  hovered.run.pb_choke.stage === "end_in"
                    ? "bg-red-500/25 font-bold text-red-200 ring-red-500/60"
                    : "bg-rose-300/10 font-semibold text-rose-200/90 ring-rose-300/35"
                }`}
              >
                ✕ {hovered.run.pb_choke.stage === "end_in" ? "End" : "SH"} Choke
              </span>
            ) : null}
          </div>
          <div className="space-y-0.5 text-[11px] tabular-nums">
            <div className="flex justify-between gap-4">
              <span className="text-slate-400">日時</span>
              <span>{hovered.run.date || "—"}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-slate-400">IGT / 結果</span>
              <span className="font-bold">
                {fmtMmss(hovered.run.duration_sec)} ({hovered.run.outcome_short})
              </span>
            </div>
            {hovered.run.rods_collected > 0 && (
              <div className="flex justify-between gap-4">
                <span className="text-slate-400">Blaze Rods</span>
                <span>{hovered.run.rods_collected}</span>
              </div>
            )}

            {hovered.run.is_pb_choke && hovered.run.pb_choke && (
              <div
                className={`mt-1.5 rounded border px-2 py-1.5 text-[10.5px] ${
                  hovered.run.pb_choke.stage === "end_in"
                    ? "border-red-500/60 bg-red-500/20 text-red-200"
                    : "border-rose-300/35 bg-rose-300/10 text-rose-200/90"
                }`}
              >
                <div className="font-bold">
                  ✕ {hovered.run.pb_choke.stage_label}{" "}
                  {hovered.run.pb_choke.split_label} で PB Choke
                </div>
                <div className="mt-0.5 text-[10px] opacity-85">
                  {hovered.run.pb_choke.pb_at_time_label &&
                  hovered.run.pb_choke.remaining_label
                    ? `当時PB ${hovered.run.pb_choke.pb_at_time_label}（残り +${hovered.run.pb_choke.remaining_label}）`
                    : "初クリア前（完走で初PB）"}
                </div>
              </div>
            )}

            <div className="my-1.5 border-t border-slate-800 pt-1.5">
              {(() => {
                const ordered = splitKeys
                  .filter((k) => hovered.run.splits[k] !== undefined)
                  .sort((a, b) => hovered.run.splits[a] - hovered.run.splits[b]);
                let prev = 0;
                const chokeStage = hovered.run.pb_choke?.stage;
                return ordered.map((k) => {
                  const val = hovered.run.splits[k];
                  const delta = Math.max(0, val - prev);
                  prev = val;
                  const isChokedSplit = Boolean(
                    hovered.run.is_pb_choke && chokeStage === k
                  );
                  return (
                    <div
                      key={k}
                      className={`flex items-center justify-between gap-3 py-0.5 ${
                        isChokedSplit ? "text-rose-300" : ""
                      }`}
                    >
                      <span
                        className={`inline-flex items-center gap-1.5 ${
                          isChokedSplit ? "font-semibold text-rose-300" : "text-slate-300"
                        }`}
                      >
                        <span
                          className="h-2 w-2 rounded-xs"
                          style={{ backgroundColor: getStageColor(k) }}
                        />
                        {getStageLabel(k)}
                        {isChokedSplit && (
                          <span className="text-[9.5px] font-bold text-rose-400">
                            ✕
                          </span>
                        )}
                      </span>
                      <span>
                        <b className={isChokedSplit ? "text-rose-200" : "text-slate-100"}>
                          {fmtMmss(val)}
                        </b>
                        <span className="ml-1 text-[10px] text-slate-500">
                          (+{fmtMmss(delta)})
                        </span>
                      </span>
                    </div>
                  );
                });
              })()}
            </div>

            {hovered.run.death_msg && (
              <div className="mt-1.5 rounded border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-[10px] text-rose-200">
                {hovered.run.death_msg}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
