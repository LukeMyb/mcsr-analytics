import { useEffect, useMemo, useState } from "react";
import { fetchActivity } from "../api/client";
import type {
  ActivityRecord,
  ActivityReport,
  Category,
  Granularity,
} from "../api/types";

interface ActivityViewProps {
  category: Category;
  refreshNonce: number;
}

type RangePreset = "all" | "90" | "30" | "14" | "custom";

function formatNumber(n: number): string {
  return n.toLocaleString("ja-JP");
}

function niceYTop(maxVal: number): number {
  const target = Math.max(5, maxVal * 1.18);
  const exp = 10 ** Math.floor(Math.log10(target));
  const frac = target / exp;
  for (const step of [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) {
    if (frac <= step) {
      return Math.ceil(step * exp);
    }
  }
  return Math.ceil(10 * exp);
}

function shiftDateIso(endIso: string, days: number): string {
  const d = new Date(`${endIso}T00:00:00`);
  d.setDate(d.getDate() - (days - 1));
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function ActivityView({ category, refreshNonce }: ActivityViewProps) {
  const [granularity, setGranularity] = useState<Granularity>("daily");
  const [rangePreset, setRangePreset] = useState<RangePreset>("all");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [showPbMarkers, setShowPbMarkers] = useState(true);
  const [showMovingAvg, setShowMovingAvg] = useState(true);

  const [report, setReport] = useState<ActivityReport | null>(null);
  const [monthlyReport, setMonthlyReport] = useState<ActivityReport | null>(null);
  const [fullDateBounds, setFullDateBounds] = useState<{
    start: string | null;
    end: string | null;
  }>({ start: null, end: null });

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hovered, setHovered] = useState<{
    record: ActivityRecord;
    x: number;
    y: number;
  } | null>(null);

  // Reset custom date inputs when switching categories
  useEffect(() => {
    setRangePreset("all");
    setCustomStart("");
    setCustomEnd("");
    setFullDateBounds({ start: null, end: null });
  }, [category.id]);

  // Compute effective start/end dates
  const effectiveRange = useMemo(() => {
    if (rangePreset === "all") {
      return { startDate: undefined, endDate: undefined };
    }
    if (rangePreset === "custom") {
      return {
        startDate: customStart || undefined,
        endDate: customEnd || undefined,
      };
    }
    const anchorEnd = fullDateBounds.end;
    if (!anchorEnd) {
      return { startDate: undefined, endDate: undefined };
    }
    return {
      startDate: shiftDateIso(anchorEnd, Number(rangePreset)),
      endDate: anchorEnd,
    };
  }, [rangePreset, customStart, customEnd, fullDateBounds.end]);

  // Fetch activity & monthly summary
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    Promise.all([
      fetchActivity(category.id, {
        granularity,
        startDate: effectiveRange.startDate,
        endDate: effectiveRange.endDate,
      }),
      fetchActivity(category.id, {
        granularity: "monthly",
        startDate: effectiveRange.startDate,
        endDate: effectiveRange.endDate,
      }),
    ])
      .then(([mainRes, monthRes]) => {
        if (cancelled) return;
        setReport(mainRes);
        setMonthlyReport(monthRes);
        if (rangePreset === "all") {
          setFullDateBounds({
            start: mainRes.summary.start_date,
            end: mainRes.summary.end_date,
          });
        }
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
    granularity,
    effectiveRange.startDate,
    effectiveRange.endDate,
    refreshNonce,
    rangePreset,
  ]);

  const records = report?.records ?? [];
  const summary = report?.summary;

  // Compute 7-day moving average when in daily granularity
  const movingAvg = useMemo(() => {
    if (granularity !== "daily" || records.length === 0) return [];
    const windowSize = 7;
    let rolling = 0;
    return records.map((r, i) => {
      rolling += r.resets;
      if (i >= windowSize) {
        rolling -= records[i - windowSize].resets;
      }
      const denom = Math.min(i + 1, windowSize);
      return rolling / denom;
    });
  }, [granularity, records]);

  // SVG chart layout
  const chartW = 1280;
  const chartH = 400;
  const padL = 66;
  const padR = 24;
  const padT = 32;
  const padB = 56;
  const plotW = chartW - padL - padR;
  const plotH = chartH - padT - padB;

  const maxResetInView = useMemo(
    () => records.reduce((m, r) => Math.max(m, r.resets), 0),
    [records]
  );
  const yTop = useMemo(() => niceYTop(maxResetInView), [maxResetInView]);
  const yTicks = useMemo(() => {
    const steps = 5;
    return Array.from({ length: steps + 1 }, (_, i) =>
      Math.round((yTop / steps) * i)
    );
  }, [yTop]);

  const xLabelIndices = useMemo(() => {
    const n = records.length;
    if (n === 0) return new Set<number>();
    const maxLabels = 12;
    const step = Math.max(1, Math.ceil(n / maxLabels));
    const s = new Set<number>();
    for (let i = 0; i < n; i += step) s.add(i);
    s.add(n - 1);
    return s;
  }, [records.length]);

  const maPath = useMemo(() => {
    if (!showMovingAvg || granularity !== "daily" || movingAvg.length < 2) {
      return "";
    }
    const n = movingAvg.length;
    const slotW = plotW / n;
    return movingAvg
      .map((val, i) => {
        const cx = padL + i * slotW + slotW / 2;
        const cy = padT + plotH - (val / yTop) * plotH;
        return `${i === 0 ? "M" : "L"}${cx.toFixed(1)},${cy.toFixed(1)}`;
      })
      .join(" ");
  }, [showMovingAvg, granularity, movingAvg, plotW, plotH, yTop]);

  const monthlyRecords = useMemo(() => {
    const list = monthlyReport?.records ?? [];
    return [...list].reverse();
  }, [monthlyReport]);

  const maxMonthlyResets = useMemo(
    () => monthlyRecords.reduce((m, r) => Math.max(m, r.resets), 1),
    [monthlyRecords]
  );

  if (error) {
    return (
      <div className="panel">
        <div className="empty-state" style={{ color: "#f87171" }}>
          エラー: {error}
        </div>
      </div>
    );
  }

  return (
    <div>
      {/* KPI Cards */}
      <section className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">総リセット数</div>
          <div className="kpi-value">
            {summary ? formatNumber(summary.total_resets) : "-"}
          </div>
          <div className="kpi-sub">
            {summary
              ? `実プレイ ${formatNumber(summary.total_played)} (${summary.play_rate_pct}%)`
              : "同期データなし"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">アクティブ日数</div>
          <div className="kpi-value">
            {summary ? `${summary.active_days}日` : "-"}
          </div>
          <div className="kpi-sub">
            {summary
              ? `期間 ${summary.calendar_days}日中${
                  summary.hermes_complemented > 0
                    ? ` / Hermes補完 +${formatNumber(summary.hermes_complemented)}`
                    : ""
                }`
              : "-"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">1日平均リセット</div>
          <div className="kpi-value">
            {summary ? formatNumber(summary.avg_active_day) : "-"}
          </div>
          <div className="kpi-sub">
            {summary
              ? `アクティブ日中央値 ${formatNumber(summary.median_active_day)}`
              : "-"}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">最大リセット日</div>
          <div className="kpi-value">
            {summary ? formatNumber(summary.max_resets) : "-"}
          </div>
          <div className="kpi-sub">{summary?.max_date ?? "-"}</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">現在 PB (アーカイブ)</div>
          <div className="kpi-value" style={{ color: "var(--pb-color)" }}>
            {summary?.current_pb ? summary.current_pb.time_label : "-"}
          </div>
          <div className="kpi-sub">
            {summary?.current_pb
              ? `${summary.current_pb.date} / 全${summary.pb_total_count}件`
              : "PBアーカイブ未設定"}
          </div>
        </div>
      </section>

      {/* Main Chart Panel */}
      <section className="panel">
        <div className="toolbar">
          <div className="btn-group">
            <span className="control-label">集計:</span>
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
                className={granularity === g ? "active-pill" : ""}
                onClick={() => setGranularity(g)}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="btn-group">
            <span className="control-label">期間:</span>
            {(
              [
                ["all", "全期間"],
                ["90", "直近90日"],
                ["30", "直近30日"],
                ["14", "直近14日"],
              ] as const
            ).map(([preset, label]) => (
              <button
                key={preset}
                type="button"
                className={rangePreset === preset ? "active-pill" : ""}
                onClick={() => setRangePreset(preset)}
              >
                {label}
              </button>
            ))}
            <input
              type="date"
              aria-label="開始日"
              value={
                rangePreset === "custom"
                  ? customStart
                  : effectiveRange.startDate ?? fullDateBounds.start ?? ""
              }
              onChange={(e) => {
                setRangePreset("custom");
                setCustomStart(e.target.value);
              }}
            />
            <span style={{ color: "var(--text-muted)" }}>~</span>
            <input
              type="date"
              aria-label="終了日"
              value={
                rangePreset === "custom"
                  ? customEnd
                  : effectiveRange.endDate ?? fullDateBounds.end ?? ""
              }
              onChange={(e) => {
                setRangePreset("custom");
                setCustomEnd(e.target.value);
              }}
            />
          </div>

          <div className="btn-group">
            <label className="toggle-label">
              <input
                type="checkbox"
                checked={showPbMarkers}
                onChange={(e) => setShowPbMarkers(e.target.checked)}
              />
              PBマーカー
            </label>
            {granularity === "daily" && (
              <label className="toggle-label">
                <input
                  type="checkbox"
                  checked={showMovingAvg}
                  onChange={(e) => setShowMovingAvg(e.target.checked)}
                />
                7日移動平均
              </label>
            )}
          </div>
        </div>

        {loading && !report ? (
          <div className="empty-state">読み込み中...</div>
        ) : records.length === 0 ? (
          <div className="empty-state">
            表示できるアクティビティデータがありません。上部の「🔄 Sync」を実行してください。
          </div>
        ) : (
          <div className="chart-wrap">
            <svg
              className="chart-svg"
              viewBox={`0 0 ${chartW} ${chartH}`}
              onMouseLeave={() => setHovered(null)}
            >
              {/* Horizontal Gridlines & Y Labels */}
              {yTicks.map((tv) => {
                const y = padT + plotH - (tv / yTop) * plotH;
                return (
                  <g key={tv}>
                    <line
                      x1={padL}
                      x2={chartW - padR}
                      y1={y}
                      y2={y}
                      stroke="var(--grid)"
                      strokeDasharray={tv === 0 ? undefined : "4 4"}
                    />
                    <text
                      x={padL - 10}
                      y={y + 4}
                      textAnchor="end"
                      fill="var(--text-muted)"
                      fontSize={11}
                    >
                      {formatNumber(tv)}
                    </text>
                  </g>
                );
              })}

              {/* Bars */}
              {records.map((rec, i) => {
                const n = records.length;
                const slotW = plotW / n;
                const barW = Math.max(2, Math.min(36, slotW * 0.72));
                const bx = padL + i * slotW + (slotW - barW) / 2;
                const bh = (rec.resets / yTop) * plotH;
                const by = padT + plotH - bh;
                const isPeak = rec.resets > 0 && rec.resets === maxResetInView;
                const isHovered = hovered?.record.date === rec.date;
                const fill = isHovered
                  ? "#fbbf24"
                  : isPeak
                    ? "var(--bar-peak)"
                    : category.color || "var(--bar)";

                return (
                  <g
                    key={rec.date}
                    onMouseMove={(e) =>
                      setHovered({ record: rec, x: e.clientX, y: e.clientY })
                    }
                  >
                    {/* Invisible full-height hit area for easy hovering */}
                    <rect
                      x={padL + i * slotW}
                      y={padT}
                      width={slotW}
                      height={plotH}
                      fill="transparent"
                    />
                    {rec.resets > 0 && (
                      <rect
                        x={bx}
                        y={by}
                        width={barW}
                        height={Math.max(1.5, bh)}
                        rx={Math.min(3, barW / 2)}
                        fill={fill}
                        opacity={isHovered ? 1 : 0.88}
                      />
                    )}
                    {xLabelIndices.has(i) && (
                      <text
                        x={padL + i * slotW + slotW / 2}
                        y={padT + plotH + 20}
                        textAnchor="middle"
                        fill="var(--text-muted)"
                        fontSize={11}
                      >
                        {granularity === "monthly"
                          ? rec.date
                          : rec.date.slice(5)}
                      </text>
                    )}
                  </g>
                );
              })}

              {/* 7-day Moving Average Line */}
              {maPath && (
                <path
                  d={maPath}
                  fill="none"
                  stroke="var(--ma-line)"
                  strokeWidth={2.2}
                  strokeLinejoin="round"
                  pointerEvents="none"
                />
              )}

              {/* PB Markers */}
              {showPbMarkers &&
                records.map((rec, i) => {
                  if (!rec.pbs || rec.pbs.length === 0) return null;
                  const slotW = plotW / records.length;
                  const cx = padL + i * slotW + slotW / 2;
                  const bh = (rec.resets / yTop) * plotH;
                  const markerY = Math.max(padT + 14, padT + plotH - bh - 12);
                  const bestPb = rec.pbs.reduce((a, b) =>
                    b.time_sec < a.time_sec ? b : a
                  );
                  return (
                    <g key={`pb-${rec.date}`} pointerEvents="none">
                      <line
                        x1={cx}
                        x2={cx}
                        y1={markerY}
                        y2={padT + plotH}
                        stroke="var(--pb-color)"
                        strokeWidth={1.2}
                        strokeDasharray="3 3"
                        opacity={0.7}
                      />
                      <circle
                        cx={cx}
                        cy={markerY}
                        r={5}
                        fill="var(--pb-color)"
                        stroke="#064e3b"
                        strokeWidth={1.5}
                      />
                      <text
                        x={cx}
                        y={markerY - 8}
                        textAnchor="middle"
                        fill="var(--pb-color)"
                        fontSize={10.5}
                        fontWeight={700}
                      >
                        {bestPb.time_label}
                      </text>
                    </g>
                  );
                })}
            </svg>

            <div className="chart-legend">
              <span className="legend-item">
                <span
                  className="legend-swatch"
                  style={{ background: category.color || "var(--bar)" }}
                />
                リセット数
              </span>
              <span className="legend-item">
                <span
                  className="legend-swatch"
                  style={{ background: "var(--bar-peak)" }}
                />
                期間内ピーク
              </span>
              {granularity === "daily" && showMovingAvg && (
                <span className="legend-item">
                  <span
                    className="legend-swatch"
                    style={{ background: "var(--ma-line)" }}
                  />
                  7日移動平均
                </span>
              )}
              {showPbMarkers && (
                <span className="legend-item">
                  <span
                    className="legend-swatch"
                    style={{ background: "var(--pb-color)", borderRadius: 999 }}
                  />
                  PB更新
                </span>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Bottom Tables: PB History + Monthly Summary */}
      <section className="tables-grid">
        <div className="panel">
          <h2>PB 達成履歴 ({category.label})</h2>
          {!report || report.pbs.length === 0 ? (
            <div style={{ color: "var(--text-muted)", fontSize: "0.86rem" }}>
              PB アーカイブが見つかりません。
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>達成日</th>
                  <th>タイム</th>
                  <th>ワールド</th>
                  <th>ログ期間内</th>
                </tr>
              </thead>
              <tbody>
                {[...report.pbs].reverse().map((pb) => (
                  <tr key={pb.dir_name}>
                    <td>{pb.date}</td>
                    <td style={{ fontWeight: 700, color: "var(--pb-color)" }}>
                      {pb.time_label}
                    </td>
                    <td>{pb.world_num ? `#${formatNumber(pb.world_num)}` : "-"}</td>
                    <td>
                      <span
                        className={`badge ${
                          pb.in_log_range ? "badge-ok" : "badge-muted"
                        }`}
                      >
                        {pb.in_log_range ? "期間内" : "期間外"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <div className="panel">
          <h2>月別サマリー ({category.label})</h2>
          {monthlyRecords.length === 0 ? (
            <div style={{ color: "var(--text-muted)", fontSize: "0.86rem" }}>
              データなし
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>月</th>
                  <th>リセット数</th>
                  <th>実プレイ</th>
                  <th>稼働日</th>
                  <th>PB</th>
                </tr>
              </thead>
              <tbody>
                {monthlyRecords.map((m) => (
                  <tr key={m.date}>
                    <td>{m.date}</td>
                    <td>
                      <div className="bar-inline-wrap">
                        <span
                          className="bar-inline"
                          style={{
                            width: `${Math.max(
                              4,
                              Math.round((m.resets / maxMonthlyResets) * 80)
                            )}px`,
                            background: category.color || "var(--bar)",
                          }}
                        />
                        <span>{formatNumber(m.resets)}</span>
                      </div>
                    </td>
                    <td>{formatNumber(m.played)}</td>
                    <td>{m.active_days ?? "-"}日</td>
                    <td>
                      {m.pbs.length > 0 ? (
                        <span className="badge badge-ok">
                          {m.pbs.map((p) => p.time_label).join(", ")}
                        </span>
                      ) : (
                        "-"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>

      {/* Floating Tooltip */}
      {hovered && (
        <div
          className="chart-tooltip"
          style={{
            left: Math.min(window.innerWidth - 240, hovered.x + 14),
            top: Math.max(12, hovered.y - 12),
          }}
        >
          <div className="tt-title">
            {hovered.record.label}
            {hovered.record.start_date &&
              hovered.record.end_date &&
              hovered.record.start_date !== hovered.record.end_date && (
                <span style={{ fontWeight: 400, marginLeft: 6, color: "#94a3b8" }}>
                  ({hovered.record.start_date} ~ {hovered.record.end_date})
                </span>
              )}
          </div>
          <div className="tt-row">
            <span className="tt-key">リセット数</span>
            <span className="tt-val">{formatNumber(hovered.record.resets)}</span>
          </div>
          <div className="tt-row">
            <span className="tt-key">実プレイ数</span>
            <span className="tt-val">
              {formatNumber(hovered.record.played)}
              {hovered.record.resets > 0
                ? ` (${((hovered.record.played / hovered.record.resets) * 100).toFixed(1)}%)`
                : ""}
            </span>
          </div>
          <div className="tt-row">
            <span className="tt-key">セッション数</span>
            <span className="tt-val">{hovered.record.sessions}</span>
          </div>
          <div className="tt-row">
            <span className="tt-key">累計リセット</span>
            <span className="tt-val">
              {formatNumber(hovered.record.cumulative)}
            </span>
          </div>
          {hovered.record.min_num !== null && hovered.record.max_num !== null && (
            <div className="tt-row">
              <span className="tt-key">ワールド範囲</span>
              <span className="tt-val">
                #{formatNumber(hovered.record.min_num)} ~ #
                {formatNumber(hovered.record.max_num)}
              </span>
            </div>
          )}
          {hovered.record.complemented > 0 && (
            <div className="tt-note">
              ※ うち Hermes 補完: +{formatNumber(hovered.record.complemented)}
            </div>
          )}
          {hovered.record.pbs.map((pb) => (
            <div className="tt-pb" key={pb.dir_name}>
              ★ PB更新: {pb.time_label}
              {pb.world_num ? ` (#${formatNumber(pb.world_num)})` : ""}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
