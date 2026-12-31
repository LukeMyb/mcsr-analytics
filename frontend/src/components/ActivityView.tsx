import { useEffect, useMemo, useState } from "react";
import type { EChartsCoreOption } from "echarts";
import { fetchActivity } from "../api/client";
import type {
  ActivityRecord,
  ActivityReport,
  Category,
  Granularity,
} from "../api/types";
import { EChart } from "./EChart";

interface ActivityViewProps {
  readonly category: Category;
  readonly from: string;
  readonly to: string;
  readonly granularity: Granularity;
  readonly showPbMarkers: boolean;
  readonly showMovingAvg: boolean;
  readonly showDataZoom: boolean;
  readonly refreshNonce: number;
  readonly onCurrentPbResolved?: (pbLabel: string | null) => void;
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
  from,
  to,
  granularity,
  showPbMarkers,
  showMovingAvg,
  showDataZoom,
  refreshNonce,
  onCurrentPbResolved,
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
        startDate: from || undefined,
        endDate: to || undefined,
      }),
      fetchActivity(category.id, {
        granularity: "monthly",
        startDate: from || undefined,
        endDate: to || undefined,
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
  }, [category.id, from, to, granularity, refreshNonce, onCurrentPbResolved]);

  const records = useMemo(() => report?.records ?? [], [report]);
  const summary = report?.summary;

  const movingAvg = useMemo(() => {
    if (granularity !== "daily" || records.length === 0) return [];
    const win = 7;
    let acc = 0;
    return records.map((r, i) => {
      acc += r.resets;
      if (i >= win) acc -= records[i - win].resets;
      return Number((acc / Math.min(i + 1, win)).toFixed(1));
    });
  }, [granularity, records]);

  const chartOption = useMemo<EChartsCoreOption>(() => {
    const labels = records.map((r) =>
      granularity === "monthly" ? r.date : r.date.slice(5)
    );
    const maxVal = records.reduce((m, r) => Math.max(m, r.resets), 0);
    const baseColor = category.color || "#38bdf8";

    const barData = records.map((r) => {
      const isPeak = r.resets > 0 && r.resets === maxVal;
      return {
        value: r.resets,
        itemStyle: {
          color: isPeak ? "#f43f5e" : baseColor,
          borderRadius: [3, 3, 0, 0],
        },
      };
    });

    const pbMarkPoints: Record<string, unknown>[] = [];
    const pbMarkLines: Record<string, unknown>[] = [];
    if (showPbMarkers) {
      records.forEach((r, idx) => {
        if (!r.pbs || r.pbs.length === 0) return;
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

    const series: Record<string, unknown>[] = [
      {
        name: "リセット数",
        type: "bar",
        barMaxWidth: 32,
        data: barData,
        markPoint: pbMarkPoints.length > 0 ? { data: pbMarkPoints } : undefined,
        markLine:
          pbMarkLines.length > 0
            ? { silent: true, symbol: ["none", "none"], data: pbMarkLines }
            : undefined,
      },
    ];

    if (granularity === "daily" && showMovingAvg && movingAvg.length > 1) {
      series.push({
        name: "7日移動平均",
        type: "line",
        data: movingAvg,
        smooth: true,
        showSymbol: false,
        lineStyle: {
          color: "#f59e0b",
          width: 2,
        },
        itemStyle: { color: "#f59e0b" },
      });
    }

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
        top: 34,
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

          const playPct =
            rec.resets > 0 ? ((rec.played / rec.resets) * 100).toFixed(1) : "0.0";
          const titleRange =
            rec.start_date && rec.end_date && rec.start_date !== rec.end_date
              ? ` <span style="color:#94a3b8;font-weight:400">(${rec.start_date} 〜 ${rec.end_date})</span>`
              : "";

          const rows = [
            `<div style="font-weight:700;margin-bottom:6px;padding-bottom:4px;border-bottom:1px solid #334155">${escapeHtml(rec.label)}${titleRange}</div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">リセット数</span><b>${fmtInt(rec.resets)}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">実プレイ</span><b>${fmtInt(rec.played)} (${playPct}%)</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">セッション</span><b>${rec.sessions}</b></div>`,
            `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#94a3b8">累計リセット</span><b>${fmtInt(rec.cumulative)}</b></div>`,
          ];

          if (granularity === "daily" && showMovingAvg && movingAvg[idx] !== undefined) {
            rows.push(
              `<div style="display:flex;justify-content:space-between;gap:16px"><span style="color:#f59e0b">7日移動平均</span><b>${fmtDec(movingAvg[idx], 1)}</b></div>`
            );
          }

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

          for (const pb of rec.pbs) {
            const wPart = pb.world_num ? ` (#${fmtInt(pb.world_num)})` : "";
            rows.push(
              `<div style="margin-top:6px;padding:3px 7px;border-radius:6px;background:rgba(16,185,129,0.18);border:1px solid rgba(16,185,129,0.45);color:#6ee7b7;font-weight:700">★ PB更新: ${escapeHtml(pb.time_label)}${wPart}</div>`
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
  }, [records, granularity, category.color, showPbMarkers, showMovingAvg, showDataZoom, movingAvg]);

  const monthlyRecords = useMemo(
    () => [...(monthlyReport?.records ?? [])].reverse(),
    [monthlyReport]
  );
  const maxMonthlyResets = useMemo(
    () => monthlyRecords.reduce((m, r) => Math.max(m, r.resets), 1),
    [monthlyRecords]
  );

  if (error) {
    return (
      <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-6 text-center text-sm text-rose-200">
        エラー: {error}
      </div>
    );
  }

  if (loading && !report) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center text-sm text-slate-400">
        データを読み込み中...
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
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              プレイ率 {fmtDec(summary?.play_rate_pct, 1)}%
            </div>
          </div>

          <div className="rounded-lg border border-slate-800/80 bg-[#0d1117] p-2.5 sm:p-3">
            <div className="whitespace-nowrap text-[11px] text-slate-400">実プレイ数</div>
            <div className="mt-1 whitespace-nowrap text-lg font-bold tabular-nums text-sky-400 sm:text-xl">
              {fmtInt(summary?.total_played)}
            </div>
            <div className="mt-0.5 whitespace-nowrap text-[10px] text-slate-500 tabular-nums">
              Hermes補完 +{fmtInt(summary?.hermes_complemented)}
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
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-xs"
                style={{ backgroundColor: category.color || "#38bdf8" }}
              />
              リセット数
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-xs bg-rose-500" />
              ピーク
            </span>
            {granularity === "daily" && showMovingAvg && (
              <span className="inline-flex items-center gap-1.5">
                <span className="h-0.5 w-3 bg-amber-400" />
                7日MA
              </span>
            )}
            {showPbMarkers && (
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" />
                PB更新
              </span>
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
      <section className="grid grid-cols-1 gap-4 lg:grid-cols-2">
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
              PB アーカイブが見つかりません。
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
                    <th className="py-1.5 pl-2 text-right font-medium">PB</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 tabular-nums">
                  {monthlyRecords.map((m) => {
                    const pct = Math.max(
                      3,
                      Math.round((m.resets / maxMonthlyResets) * 100)
                    );
                    return (
                      <tr key={m.date} className="hover:bg-slate-800/40">
                        <td className="whitespace-nowrap py-2 pr-2 font-medium text-slate-200">
                          {m.date}
                        </td>
                        <td className="whitespace-nowrap px-2 py-2">
                          <div className="flex items-center gap-2">
                            <div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-slate-800 sm:block">
                              <div
                                className="h-full rounded-full"
                                style={{
                                  width: `${pct}%`,
                                  backgroundColor: category.color || "#38bdf8",
                                }}
                              />
                            </div>
                            <span className="font-semibold text-slate-200">
                              {fmtInt(m.resets)}
                            </span>
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right text-slate-300">
                          {fmtInt(m.played)}
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right text-slate-400">
                          {m.active_days ?? "—"}日
                        </td>
                        <td className="whitespace-nowrap py-2 pl-2 text-right">
                          {m.pbs.length > 0 ? (
                            <span className="inline-block rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/30">
                              {m.pbs.map((p) => p.time_label).join(", ")}
                            </span>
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
