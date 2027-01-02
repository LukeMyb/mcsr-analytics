import { useEffect } from "react";
import { RefreshCw, Settings, SlidersHorizontal, Timer, X } from "lucide-react";

interface SettingsDrawerProps {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly autoRefreshMin: number;
  readonly onChangeAutoRefresh: (min: number) => void;
  readonly showDataZoom: boolean;
  readonly onToggleDataZoom: () => void;
  readonly syncing: boolean;
  readonly onFullRescan: () => void;
}

const AUTO_OPTIONS = [
  { value: 0, label: "OFF" },
  { value: 1, label: "1分" },
  { value: 5, label: "5分" },
  { value: 10, label: "10分" },
] as const;

export function SettingsDrawer({
  open,
  onClose,
  autoRefreshMin,
  onChangeAutoRefresh,
  showDataZoom,
  onToggleDataZoom,
  syncing,
  onFullRescan,
}: SettingsDrawerProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-drawer-title"
        className="flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-[#0d1117] shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Settings className="h-4 w-4 text-slate-300" />
            <h2 id="settings-drawer-title" className="text-sm font-semibold text-slate-100">
              設定
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="閉じる"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto px-5 py-4">
          {/* 自動同期 */}
          <section className="space-y-2.5">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <Timer className="h-3.5 w-3.5 text-emerald-400" />
              <span>自動同期（画面表示中のみ）</span>
            </div>
            <p className="text-[11px] leading-relaxed text-slate-400">
              タブを開いている間だけ一定間隔で増分同期を実行します。プレイ中のI/O負荷を避けたい場合は OFF 推奨です。
            </p>
            <div className="grid grid-cols-4 gap-1.5">
              {AUTO_OPTIONS.map((opt) => {
                const active = autoRefreshMin === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => onChangeAutoRefresh(opt.value)}
                    className={`rounded-lg py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-500/40"
                        : "border border-slate-800 bg-[#161b22] text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </section>

          {/* グラフ表示設定 */}
          <section className="space-y-2.5 border-t border-slate-800 pt-5">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <SlidersHorizontal className="h-3.5 w-3.5 text-sky-400" />
              <span>グラフ操作設定</span>
            </div>
            <label className="flex cursor-pointer items-start justify-between gap-3 rounded-lg border border-slate-800 bg-[#161b22] p-3 transition hover:border-slate-700">
              <div>
                <div className="text-xs font-medium text-slate-200">
                  ズームスライダーを表示
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">
                  グラフ下部にドラッグ操作できる範囲スライダーを表示します
                </div>
              </div>
              <input
                type="checkbox"
                checked={showDataZoom}
                onChange={onToggleDataZoom}
                className="mt-0.5 h-4 w-4 accent-emerald-500"
              />
            </label>
          </section>

          {/* キャッシュ再構築 */}
          <section className="space-y-2.5 border-t border-slate-800 pt-5">
            <div className="text-xs font-semibold text-slate-200">
              アーカイブ・同期メンテナンス
            </div>
            <p className="text-[11px] leading-relaxed text-slate-400">
              取り込み済みのログ・Hermes・レコード・セーブ・PBは元ファイルが削除されても DB に永続保持されます。フル再スキャンはディスク上の現存ファイルのみ再解析します。
            </p>
            <button
              type="button"
              disabled={syncing}
              onClick={onFullRescan}
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
              {syncing ? "同期中..." : "現存ファイルをフル再スキャン"}
            </button>
          </section>
        </div>
      </div>
    </div>
  );
}
