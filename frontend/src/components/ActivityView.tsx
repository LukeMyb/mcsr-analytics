import { useEffect, useMemo, useState } from "react";
import type { EChartsCoreOption } from "echarts";
import { fetchActivity } from "../api/client";
import type {
  ActiveRangeFilter,
  ActivityRecord,
  ActivityReport,
  Category,
  Granularity,
} from "../api/types";
import type { ExportViewData } from "../lib/export";
import { EChart } from "./EChart";

interface ActivityViewProps {
  readonly category: Category;
  readonly rangeFilter: ActiveRangeFilter;
  readonly granularity: Granularity;
  readonly showPbMarkers: boolean;
  readonly showPbChokeMarkers: boolean;
  readonly showDataZoom: boolean;
  readonly refreshNonce: number;
  readonly syncing?: boolean;
  readonly onCurrentPbResolved?: (pbLabel: string | null) => void;
  readonly onExportDataChange?: (data: ExportViewData | null) => void;
}

function fmtInt(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("ja-JP");
}

function fmtDec(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined) return "—";
  return n.toLocaleString("ja-JP", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function escapeHtml(raw: string): string {
  return raw
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function ActivityView({
  category,
  rangeFilter,
  granularity,
  showPbMarkers,
  showPbChokeMarkers,
  showDataZoom,
  refreshNonce,
  syncing = false,
  onCurrentPbResolved,
  onExportDataChange,
}: ActivityViewProps) {
  const [report, setReport] = useState<ActivityReport | null>(null);
  const [monthlyReport, setMonthlyReport] = useState<ActivityReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    Promise.all([
      fetchActivity(category.id, {
        granularity,
        startDate: rangeFilter.startDate,
        endDate: rangeFilter.endDate,
        recentRuns: rangeFilter.recentRuns,
      }),
      fetchActivity(category.id, {
        granularity: "monthly",
        startDate: rangeFilter.startDate,
        endDate: rangeFilter.endDate,
        recentRuns: rangeFilter.recentRuns,
      }),
    ])
      .then(([mainRes, monthRes]) => {
        if (cancelled) return;
        setReport(mainRes);
        setMonthlyReport(monthRes);
        onCurrentPbResolved?.(mainRes.summary.current_pb?.time_label ?? null);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "データ取得に失敗しました");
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
    granularity,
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
      kind: "activity",
      categoryId: category.id,
      granularity,
      report,
      monthlyReport,
    });
  }, [category.id, granularity, report, monthlyReport, onExportDataChange]);

  const records = useMemo(() => report?.records ?? [], [report]);
  const summary = report?.summary;
  const hasEstimated = useMemo(
    () => records.some((r) => (r.estimated ?? 0) > 0),
    [records]
  );

  const chokeInRangeCounts = useMemo(() => {
    let endCount = 0;
    let shCount = 0;
    for (const r of records) {
      for (const ch of r.chokes ?? []) {
        if (ch.stage === "end_in") endCount += 1;
        else shCount += 1;
      }
    }
    return { endCount, shCount };
  }, [records]);

  const chartOption = useMemo<EChartsCoreOption>(() => {
    const labels = records.map((r) =>
      granularity === "monthly" ? r.date : r.date.slice(5)
    );
    const maxVal = records.reduce((m, r) => Math.max(m, r.resets), 0);
    const baseColor = "#38bdf8";

    const barData = records.map((r) => {
      const est = r.estimated ?? 0;
      const meas = Math.max(0, r.resets - est);
      const isPeak = r.resets > 0 && r.resets === maxVal;
      return {
        value: hasEstimated ? meas : r.resets,
        itemStyle: {
          color: isPeak ? "#f43f5e" : baseColor,
          borderRadius: hasEstimated && est > 0 ? [0, 0, 0, 0] : [3, 3, 0, 0],
        },
      };
    });

    const estimatedBarData = hasEstimated
      ? records.map((r) => {
          const est = r.estimated ?? 0;
          const isPeak = r.resets > 0 && r.resets === maxVal;
          return {
            value: est,
            itemStyle: {
              color: isPeak
                ? "rgba(244, 63, 94, 0.72)"
                : "rgba(245, 158, 11, 0.68)",
              borderColor: isPeak ? "#f43f5e" : "#fbbf24",
              borderWidth: est > 0 ? 1 : 0,
              borderType: "dashed" as const,
              borderRadius: [3, 3, 0, 0],
            },
          };
        })
      : [];

    const pbMarkPoints: Record<string, unknown>[] = [];
    const pbMarkLines: Record<string, unknown>[] = [];
    const pbIndices = new Set<number>();
    if (showPbMarkers) {
      records.forEach((r, idx) => {
        if (!r.pbs || r.pbs.length === 0) return;
        pbIndices.add(idx);
        const best = r.pbs.reduce((a, b) => (b.time_sec < a.time_sec ? b : a));
        pbMarkPoints.push({
          name: `PB ${best.time_label}`,
          coord: [idx, r.resets],
          value: best.time_label,
          symbol: "circle",
          symbolSize: 10,
          itemStyle: {
            color: "#10b981",
            borderColor: "#064e3b",
            borderWidth: 2,
          },
          label: {
            show: true,
            position: "top",
            distance: 6,
            color: "#34d399",
            fontSize: 10,
            fontWeight: 700,
            formatter: best.time_label,
          },
        });
        pbMarkLines.push({
          xAxis: idx,
          lineStyle: {
            color: "rgba(16, 185, 129, 0.45)",
            type: "dashed",
            width: 1,
          },
          label: { show: false },
        });
      });
    }

    if (showPbChokeMarkers) {
      records.forEach((r, idx) => {
        const chokes = r.chokes ?? [];
        if (chokes.length === 0) return;
        const rep = chokes.reduce((best, cur) => {
          if (cur.stage !== best.stage) {
            return cur.stage === "end_in" ? cur : best;
          }
          if (cur.remaining_sec === null && best.remaining_sec === null) {
            return cur.split_sec < best.split_sec ? cur : best;
          }
          const curRem = cur.remaining_sec ?? Number.POSITIVE_INFINITY;
          const bestRem = best.remaining_sec ?? Number.POSITIVE_INFINITY;
          return curRem > bestRem ? cur : best;
        });
        const isEnd = rep.stage === "end_in";
        const labelText =
          chokes.length > 1
            ? `${rep.split_label} (+${chokes.length - 1})`
            : rep.split_label;
        const hasPbSameBar = pbIndices.has(idx);
        pbMarkPoints.push({
          name: `PB Choke ${rep.stage_label} ${rep.split_label}`,
          coord: [idx, r.resets],
          value: labelText,
          symbol: "diamond",
          symbolSize: isEnd ? 10 : 9,
          symbolOffset: hasPbSameBar ? [0, -24] : [0, 0],
          itemStyle: isEnd
            ? {
                color: "#ef4444",
                borderColor: "#7f1d1d",
                borderWidth: 2,
              }
            : {
                color: "rgba(253, 164, 175, 0.28)",
                borderColor: "#fda4af",
                borderWidth: 1.8,
              },
          label: {
            show: true,
            position: "top",
            distance: 5,
            color: isEnd ? "#f87171" : "#fecdd3",
            fontSize: 10,
            fontWeight: isEnd ? 700 : 600,
            formatter: labelText,
          },
        });
        if (!hasPbSameBar) {
          pbMarkLines.push({
            xAxis: idx,
            lineStyle: {
              color: isEnd
                ? "rgba(239, 68, 68, 0.50)"
                : "rgba(253, 164, 175, 0.28)",
              type: "dashed",
              width: isEnd ? 1.2 : 1,
            },
            label: { show: false },
          });
        }
      });
    }

    const series: Record<string, unknown>[] = [
      {
        name: hasEstimated ? "実測リセット" : "リセット数",
        type: "bar",
        stack: hasEstimated ? "resets" : undefined,
        barMaxWidth: 32,
        data: barData,
        markPoint: pbMarkPoints.length > 0 ? { data: pbMarkPoints } : undefined,
        markLine:
          pbMarkLines.length > 0
            ? { silent: true, symbol: ["none", "none"], data: pbMarkLines }
            : undefined,
      },
      ...(hasEstimated
        ? [
            {
              name: "推定リセット",
              type: "bar",
              stack: "resets",
              barMaxWidth: 32,
              data: estimatedBarData,
            },
          ]
        : []),
    ];

    return {
      backgroundColor: "transparent",
      textStyle: {
        fontFamily:
          "'Inter', 'Noto Sans JP', system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
      },
      animationDuration: 260,
      grid: {
        left: 56,
        right: 20,
        top: 46,
        bottom: showDataZoom ? 66 : 36,
      },
      tooltip: {
        trigger: "axis",
        axisPointer: {
          type: "shadow",
          shadowStyle: { color: "rgba(148, 163, 184, 0.08)" },
        },
        backgroundColor: "rgba(13, 17, 23, 0.96)",
        borderColor: "#334155",
        borderWidth: 1,
        textStyle: { color: "#e6edf3", fontSize: 12 },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [params];
          const first = list[0] as { dataIndex?: number } | undefined;
          const idx = first?.dataIndex ?? -1;
          const rec: ActivityRecord | undefined = records[idx];
          if (!rec) return "";

          const est = rec.estimated ?? 0;
          const meas = Math.max(0, rec.resets - est);
          const isEstOnly = est > 0 && meas === 0;
          const isMixed = est > 0 && meas > 0;
          const playDenom = isMixed ? meas : rec.resets;
          const playPct =
            playDenom > 0 ? ((rec.played / playDenom) * 100).toFixed(1) : "0.0";
          const titleRange =
            rec.start_date && rec.end_date && rec.start_date !== rec.end_date
              ? ` <span style="color:#94a3b8;font-weight:400">(${rec.start_date} 〜 ${rec.end_date})</span>`
              : "";

          const resetLabel = isEstOnly ? "リセット数 (推定)" : "リセット数";
          const resetValHtml = isMixed
            ? `${fmtInt(rec.resets)} <span style="color:#94a3b8;font-weight:400">(実測 ${fmtInt(meas)} + 推定 ${fmtInt(est)})</span>`
            : fmtInt(rec.resets);
          const playedValHtml = isEstOnly
            ? `<span style="color:#64748b">— (ログなし)</span>`
            : isMixed
              ? `${fmtInt(rec.played)} (${playPct}% ※実測比)`
              : `${fmtInt(rec.played)} (${playPct}%)`;
          const sessionsValHtml = isEstOnly
            ? `<span style="color:#64748b">—</span>`
            : String(rec.sessions);

          const rows = [
            `<div style="font-weight:700;margin-bottom:6px;padding-bottom:4px;border-bottom:1px solid #334155">${escapeHtml(rec.label)}${titleRange}</div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">${resetLabel}</span><b>${resetValHtml}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">実プレイ</span><b>${playedValHtml}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">セッション</span><b>${sessionsValHtml}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">累計リセット</span><b>${fmtInt(rec.cumulative)}</b></div>`,
          ];

          if (rec.min_num !== null && rec.max_num !== null) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">ワールド範囲</span><b>#${fmtInt(rec.min_num)} 〜 #${fmtInt(rec.max_num)}</b></div>`
            );
          }

          if (rec.complemented > 0) {
            rows.push(
              `<div style="margin-top:4px;font-size:11px;color:#fbbf24">※ Hermes補完: +${fmtInt(rec.complemented)}</div>`
            );
          }

          if (isEstOnly) {
            rows.push(
              `<div style="margin-top:4px;font-size:11px;color:#f59e0b">※ レコードのワールド番号差分から推定（ログ欠損期間）</div>`
            );
          } else if (isMixed) {
            rows.push(
              `<div style="margin-top:4px;font-size:11px;color:#f59e0b">※ レコード差分推定を含む: +${fmtInt(est)}</div>`
            );
          }

          for (const pb of rec.pbs) {
            const wPart = pb.world_num ? ` (#${fmtInt(pb.world_num)})` : "";
            rows.push(
              `<div style="margin-top:6px;padding:3px 7px;border-radius:6px;background:rgba(16,185,129,0.18);border:1px solid rgba(16,185,129,0.45);color:#6ee7b7;font-weight:700">★ PB更新: ${escapeHtml(pb.time_label)}${wPart}</div>`
            );
          }

          if (showPbChokeMarkers) {
            for (const ch of rec.chokes ?? []) {
              const isEnd = ch.stage === "end_in";
              const bg = isEnd
                ? "rgba(239,68,68,0.22)"
                : "rgba(253,164,175,0.10)";
              const border = isEnd
                ? "rgba(239,68,68,0.65)"
                : "rgba(253,164,175,0.35)";
              const titleColor = isEnd ? "#fca5a5" : "#fecdd3";
              const subColor = isEnd ? "#fecaca" : "#ffe4e6";
              const outcomeText =
                ch.status === "clear"
                  ? `CLEAR ${ch.duration_label}`
                  : `${ch.outcome_short} (${ch.duration_label})`;
              const pbDetail =
                ch.pb_at_time_label && ch.remaining_label
                  ? `当時PB ${escapeHtml(ch.pb_at_time_label)}（残り +${escapeHtml(ch.remaining_label)}）`
                  : "初クリア前（完走で初PB）";
              rows.push(
                `<div style="margin-top:6px;padding:4px 7px;border-radius:6px;background:${bg};border:1px solid ${border};color:${titleColor}">` +
                  `<div style="font-weight:700">✕ PB Choke: ${escapeHtml(ch.stage_label)} ${escapeHtml(ch.split_label)} <span style="font-weight:400;opacity:0.8">(#${fmtInt(ch.world_num)})</span></div>` +
                  `<div style="margin-top:2px;font-size:11px;color:${subColor}">${pbDetail} → ${escapeHtml(outcomeText)}</div>` +
                  `</div>`
              );
            }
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
        splitLine: { lineStyle: { color: "rgba(148, 163, 184, 0.12)", type: "dashed" } },
        axisLabel: {
          color: "#94a3b8",
          fontSize: 11,
          formatter: (val: number) => val.toLocaleString("ja-JP"),
        },
      },
      dataZoom: showDataZoom
        ? [
            { type: "inside" },
            {
              type: "slider",
              height: 20,
              bottom: 10,
              borderColor: "#334155",
              backgroundColor: "#0d1117",
              fillerColor: "rgba(56, 189, 248, 0.18)",
              handleStyle: { color: "#38bdf8", borderColor: "#0d1117" },
              textStyle: { color: "#94a3b8", fontSize: 10 },
            },
          ]
        : [{ type: "inside" }],
      series,
    };
  }, [
    records,
    hasEstimated,
    granularity,
    showPbMarkers,
    showPbChokeMarkers,
    showDataZoom,
  ]);

  const monthlyRecords = useMemo(
    () => [...(monthlyReport?.records ?? [])].reverse(),
    [monthlyReport]
  );
  const maxMonthlyResets = useMemo(
    () => monthlyRecords.reduce((m, r) => Math.max(m, r.resets), 1),
    [monthlyRecords]
  );

  if ((loading || syncing) && !report) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center text-sm text-slate-400">
        {syncing ? "データを同期中... 完了後に自動で表示されます" : "データを読み込み中..."}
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

  const activeRatePct =
    summary && summary.calendar_days > 0
      ? ((summary.active_days / summary.calendar_days) * 100).toFixed(1)
      : "0.0";

  const resolvedPeriodText =
    summary?.start_date && summary?.end_date
      ? `${summary.start_date} 〜 ${summary.end_date}`
      : null;

  const legacyEstimated = summary?.legacy_estimated ?? 0;
  const measuredResets =
    summary?.measured_resets ??
    Math.max(0, (summary?.total_resets ?? 0) - legacyEstimated);
  const hasLegacyEst = legacyEstimated > 0;
  const isLegacyOnlyRange = hasLegacyEst && measuredResets === 0;

  return (
    <div className="space-y-4">
      {/* 1. サマリーカードセクション */}
      <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-200">
            アクティビティサマリー（{category.label}）
          </h2>
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400 tabular-nums">
            {resolvedPeriodText && (
              <span className="whitespace-nowrap rounded bg-slate-900/90 px-2 py-0.5 text-[11px] text-slate-300 ring-1 ring-slate-800">
                {resolvedPeriodText}
              </span>
            )}
            <span className="whitespace-nowrap text-[11px]">
              ログ {fmtInt(summary?.log_files_count)}件 / Hermes{" "}
              {fmtInt(summary?.hermes_files_count)}件
            </span>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 sm:gap-3 lg:grid-cols-6">
          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">総リセット数</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-slate-100 sm:text-xl">
              {fmtInt(summary?.total_resets)}
            </div>
            <div
              className="mt-0.5 truncate text-[10px] text-slate-500 tabular-nums"
              title={
                hasLegacyEst && !isLegacyOnlyRange
                  ? `ログ実測 ${fmtInt(measuredResets)} + レコード差分推定 ${fmtInt(legacyEstimated)}（プレイ率はログ実測期間のみを対象に算出）`
                  : undefined
              }
            >
              {isLegacyOnlyRange ? (
                <span className="text-amber-400/90">レコード差分推定</span>
              ) : hasLegacyEst ? (
                <>
                  <span className="text-amber-400/90">
                    推定 +{fmtInt(legacyEstimated)}
                  </span>{" "}
                  / プレイ率 {fmtDec(summary?.play_rate_pct, 1)}%
                </>
              ) : (
                <>プレイ率 {fmtDec(summary?.play_rate_pct, 1)}%</>
              )}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">実プレイ数</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-sky-400 sm:text-xl">
              {isLegacyOnlyRange ? "—" : fmtInt(summary?.total_played)}
            </div>
            <div className="mt-0.5 truncate text-[10px] text-slate-500 tabular-nums">
              {isLegacyOnlyRange
                ? "ログ欠損期間のため集計不可"
                : hasLegacyEst
                  ? `ログ期間のみ / Hermes +${fmtInt(summary?.hermes_complemented)}`
                  : `Hermes補完 +${fmtInt(summary?.hermes_complemented)}`}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">稼働日数</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-slate-100 sm:text-xl">
              {summary ? `${summary.active_days}日` : "—"}
            </div>
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              {summary ? `${summary.calendar_days}日中 (${activeRatePct}%)` : "—"}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">1日平均 (稼働日)</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-amber-300 sm:text-xl">
              {fmtDec(summary?.avg_active_day, 1)}
            </div>
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              中央値 {fmtDec(summary?.median_active_day, 1)}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">最大リセット日</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-rose-400 sm:text-xl">
              {fmtInt(summary?.max_resets)}
            </div>
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              {summary?.max_date ?? "—"}
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">現在 PB</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-emerald-400 sm:text-xl">
              {summary?.current_pb?.time_label ?? "—"}
            </div>
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              {summary?.current_pb
                ? `${summary.current_pb.date} / 全${summary.pb_total_count}件`
                : "PBアーカイブ未設定"}
            </div>
          </div>
        </div>
      </section>

      {/* 2. リセット推移チャート */}
      <section className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-200">
              リセット回数推移 &amp; PB タイムライン
            </h2>
            <p className="mt-0.5 text-[11px] text-slate-500">
              マウスホイールで拡大縮小・ホバーで詳細表示
              {showPbChokeMarkers && report?.pb_choke_thresholds && (
                <span
                  className="ml-2 text-rose-300/80 tabular-nums"
                  title={
                    report.pb_choke_thresholds.end_threshold_source ===
                    "zero_cycle_median"
                      ? `end in → clear ≤${report.pb_choke_thresholds.zero_cycle_max_sec}s の中央値 (N=${report.pb_choke_thresholds.zero_cycle_count}) と sh in → end in 中央値 (N=${report.pb_choke_thresholds.sh_to_end_count}) を使用`
                      : report.pb_choke_thresholds.end_threshold_source ===
                          "all_clear_median"
                        ? `ゼロサイクル実績0件のため全完走 end in → clear の中央値 (N=${report.pb_choke_thresholds.all_end_clear_count}) と sh in → end in 中央値 (N=${report.pb_choke_thresholds.sh_to_end_count}) を使用`
                        : "完走実績がないためデフォルト基準を使用"
                  }
                >
                  / Choke基準(
                  {report.pb_choke_thresholds.end_threshold_source ===
                  "zero_cycle_median"
                    ? "ゼロ中央値"
                    : report.pb_choke_thresholds.end_threshold_source ===
                        "all_clear_median"
                      ? "全完走中央値"
                      : "デフォルト"}
                  ): End残り≥{report.pb_choke_thresholds.end_threshold_label}・SH残り≥
                  {report.pb_choke_thresholds.sh_threshold_label}
                </span>
              )}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-xs bg-sky-400" />
              {hasEstimated ? "実測リセット" : "リセット数"}
            </span>
            {hasEstimated && (
              <span
                className="inline-flex items-center gap-1.5 text-amber-300/90"
                title="ログ欠損期間（legacy_before_date以前）をSpeedRunIGTレコードのワールド番号差分から推定"
              >
                <span className="h-2.5 w-2.5 rounded-xs border border-dashed border-amber-400 bg-amber-500/65" />
                推定 (レコード差分)
              </span>
            )}
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-xs bg-rose-500" />
              ピーク
            </span>
            {showPbMarkers && (
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
                PB更新
              </span>
            )}
            {showPbChokeMarkers && (
              <>
                <span className="inline-flex items-center gap-1.5 text-red-300">
                  <span className="h-2.5 w-2.5 rotate-45 rounded-[1px] border border-red-900 bg-red-500" />
                  End Choke ({fmtInt(chokeInRangeCounts.endCount)})
                </span>
                <span className="inline-flex items-center gap-1.5 text-rose-200/85">
                  <span className="h-2.5 w-2.5 rotate-45 rounded-[1px] border border-rose-300 bg-rose-300/25" />
                  SH Choke ({fmtInt(chokeInRangeCounts.shCount)})
                </span>
              </>
            )}
          </div>
        </div>

        {records.length === 0 ? (
          <div className="py-12 text-center text-xs text-slate-400">
            表示できるアクティビティデータがありません。右上の「今すぐ同期」を実行してください。
          </div>
        ) : (
          <EChart option={chartOption} height={380} />
        )}
      </section>

      {/* 3. PB達成履歴 & 月別サマリー */}
      <section
        data-export-section="activity-tables"
        className="grid grid-cols-1 gap-4 lg:grid-cols-2"
      >
        <div className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-200">
              PB 達成履歴 ({category.label})
            </h2>
            <span className="text-[11px] text-slate-400 tabular-nums">
              {report?.pbs.length ?? 0} 件
            </span>
          </div>

          {!report || report.pbs.length === 0 ? (
            <div className="py-6 text-center text-xs text-slate-500">
              PB 記録が見つかりません。
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                    <th className="py-1.5 pr-2 font-medium">達成日</th>
                    <th className="px-2 py-1.5 text-right font-medium">タイム</th>
                    <th className="px-2 py-1.5 text-right font-medium">ワールド</th>
                    <th className="py-1.5 pl-2 text-right font-medium">対象期間</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 tabular-nums">
                  {[...report.pbs].reverse().map((pb) => (
                    <tr key={pb.dir_name} className="hover:bg-slate-800/40">
                      <td className="whitespace-nowrap py-2 pr-2 text-slate-300">
                        {pb.date}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right font-bold text-emerald-400">
                        {pb.time_label}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                        {pb.world_num ? `#${fmtInt(pb.world_num)}` : "—"}
                      </td>
                      <td className="whitespace-nowrap py-2 pl-2 text-right">
                        <span
                          className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-medium ring-1 ${
                            pb.in_log_range
                              ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                              : "bg-slate-800/80 text-slate-400 ring-slate-700"
                          }`}
                        >
                          {pb.in_log_range ? "期間内" : "期間外"}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-800 bg-[#161b22] p-3 sm:p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-200">
              月別サマリー ({category.label})
            </h2>
            <span className="text-[11px] text-slate-400 tabular-nums">
              {monthlyRecords.length} ヶ月
            </span>
          </div>

          {monthlyRecords.length === 0 ? (
            <div className="py-6 text-center text-xs text-slate-500">データなし</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                    <th className="py-1.5 pr-2 font-medium">月</th>
                    <th className="px-2 py-1.5 font-medium">リセット数</th>
                    <th className="px-2 py-1.5 text-right font-medium">実プレイ</th>
                    <th className="px-2 py-1.5 text-right font-medium">稼働日</th>
                    <th className="px-2 py-1.5 text-right font-medium">PB</th>
                    <th className="py-1.5 pl-2 text-right font-medium">Choke</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 tabular-nums">
                  {monthlyRecords.map((m) => {
                    const est = m.estimated ?? 0;
                    const meas = Math.max(0, m.resets - est);
                    const isEstOnly = est > 0 && meas === 0;
                    const isMixed = est > 0 && meas > 0;
                    const pct = Math.max(
                      3,
                      Math.round((m.resets / maxMonthlyResets) * 100)
                    );
                    const measSharePct =
                      m.resets > 0 ? Math.round((meas / m.resets) * 100) : 0;
                    const endChokes = (m.chokes ?? []).filter(
                      (c) => c.stage === "end_in"
                    ).length;
                    const shChokes = (m.chokes ?? []).filter(
                      (c) => c.stage === "sh_in"
                    ).length;
                    return (
                      <tr key={m.date} className="hover:bg-slate-800/40">
                        <td className="whitespace-nowrap py-2 pr-2 font-medium text-slate-200">
                          <span className="inline-flex items-center gap-1.5">
                            <span>{m.date}</span>
                            {isEstOnly && (
                              <span
                                className="rounded bg-amber-500/15 px-1 py-0.25 text-[9.5px] font-medium text-amber-300 ring-1 ring-amber-500/35"
                                title="ログ欠損期間のためSpeedRunIGTレコードのワールド番号差分から推定"
                              >
                                推定
                              </span>
                            )}
                            {isMixed && (
                              <span
                                className="rounded bg-amber-500/10 px-1 py-0.25 text-[9.5px] font-medium text-amber-300/85 ring-1 ring-amber-500/25"
                                title={`実測 ${fmtInt(meas)} + レコード差分推定 ${fmtInt(est)}`}
                              >
                                一部推定
                              </span>
                            )}
                          </span>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2">
                          <div className="flex items-center gap-2">
                            <div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-slate-800 sm:flex">
                              {isEstOnly ? (
                                <div
                                  className="h-full rounded-full bg-amber-400/80"
                                  style={{ width: `${pct}%` }}
                                />
                              ) : isMixed ? (
                                <div
                                  className="flex h-full overflow-hidden rounded-full"
                                  style={{ width: `${pct}%` }}
                                >
                                  <div
                                    className="h-full bg-sky-400"
                                    style={{ width: `${measSharePct}%` }}
                                  />
                                  <div
                                    className="h-full bg-amber-400/80"
                                    style={{ width: `${100 - measSharePct}%` }}
                                  />
                                </div>
                              ) : (
                                <div
                                  className="h-full rounded-full bg-sky-400"
                                  style={{ width: `${pct}%` }}
                                />
                              )}
                            </div>
                            <span
                              className={`font-semibold ${
                                isEstOnly ? "text-amber-200" : "text-slate-200"
                              }`}
                            >
                              {fmtInt(m.resets)}
                            </span>
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                          {isEstOnly ? (
                            <span className="text-slate-600" title="ログ欠損期間のため集計不可">
                              —
                            </span>
                          ) : (
                            fmtInt(m.played)
                          )}
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                          {m.active_days ?? "—"}日
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right">
                          {m.pbs.length > 0 ? (
                            <span className="inline-block rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/30">
                              {m.pbs.map((p) => p.time_label).join(", ")}
                            </span>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap py-2 pl-2 text-right">
                          {endChokes > 0 || shChokes > 0 ? (
                            <div className="inline-flex items-center justify-end gap-1">
                              {endChokes > 0 && (
                                <span className="inline-block rounded bg-red-500/25 px-1.5 py-0.5 text-[10px] font-semibold text-red-200 ring-1 ring-red-500/55">
                                  End {endChokes}
                                </span>
                              )}
                              {shChokes > 0 && (
                                <span className="inline-block rounded bg-rose-300/10 px-1.5 py-0.5 text-[10px] font-medium text-rose-200/90 ring-1 ring-rose-300/35">
                                  SH {shChokes}
                                </span>
                              )}
                            </div>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
