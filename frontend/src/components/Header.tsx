import {
  Activity,
  BarChart3,
  Download,
  Flame,
  FolderCog,
  RefreshCw,
  Settings,
  Target,
} from "lucide-react";
import type { Category } from "../api/types";

export type ActiveTab = "activity" | "run_reach" | "target_splits";

interface HeaderProps {
  readonly categories: readonly Category[];
  readonly selectedCategoryId: string | null;
  readonly currentPbLabel: string | null;
  readonly activeTab: ActiveTab;
  readonly syncing: boolean;
  readonly autoRefreshMin: number;
  readonly onSelectCategory: (id: string) => void;
  readonly onSelectTab: (tab: ActiveTab) => void;
  readonly onSync: () => void;
  readonly onOpenCategoryModal: () => void;
  readonly onOpenExport: () => void;
  readonly onOpenSettings: () => void;
}

function formatSyncTime(iso: string | null | undefined): string {
  if (!iso) return "未同期";
  return iso.replace("T", " ").slice(0, 16);
}

export function Header({
  categories,
  selectedCategoryId,
  currentPbLabel,
  activeTab,
  syncing,
  autoRefreshMin,
  onSelectCategory,
  onSelectTab,
  onSync,
  onOpenCategoryModal,
  onOpenExport,
  onOpenSettings,
}: HeaderProps) {
  const activeCat = categories.find((c) => c.id === selectedCategoryId) ?? null;
  const lastSynced = activeCat?.sync_state.last_synced_at;

  return (
    <header className="sticky -top-px z-30 border-b border-slate-800 bg-[#0d1117]/95 backdrop-blur">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-x-3 gap-y-2 px-3 py-2 sm:px-4 sm:py-3">
        {/* 左: ロゴ + アクティブカテゴリ概要 */}
        <div className="order-1 flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400 shadow-sm ring-1 ring-emerald-500/30">
            <Flame className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-sm font-bold tracking-tight text-slate-100 sm:text-base">
              mcsr-analytics
            </h1>
            {activeCat ? (
              <div className="mt-0.5 flex items-center gap-1.5 whitespace-nowrap text-[11px] tabular-nums">
                <span className="font-semibold text-slate-200">{activeCat.label}</span>
                {currentPbLabel && (
                  <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 ring-1 ring-emerald-500/30">
                    PB {currentPbLabel}
                  </span>
                )}
                {activeCat.sync_state.total_worlds > 0 && (
                  <span className="hidden text-slate-400 sm:inline">
                    {activeCat.sync_state.total_worlds.toLocaleString("ja-JP")} worlds
                  </span>
                )}
              </div>
            ) : (
              <p className="truncate text-[11px] text-slate-400">
                MCSR アクティビティ &amp; ラン到達度トラッカー
              </p>
            )}
          </div>
        </div>

        {/* 左中: カテゴリ切替 + カテゴリ管理 */}
        <div className="order-3 flex w-full items-center gap-1.5 sm:w-auto lg:order-2">
          <div className="no-scrollbar inline-flex max-w-full flex-1 items-center gap-0.5 overflow-x-auto rounded-lg bg-slate-900 p-0.5 ring-1 ring-slate-800 sm:flex-initial sm:p-1">
            {categories.map((cat) => {
              const active = cat.id === selectedCategoryId;
              return (
                <button
                  key={cat.id}
                  type="button"
                  onClick={() => onSelectCategory(cat.id)}
                  className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-semibold transition sm:px-3 ${
                    active
                      ? "bg-slate-800 text-slate-100 ring-1 ring-slate-600/80 shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  <span>{cat.label}</span>
                </button>
              );
            })}
            {categories.length === 0 && (
              <span className="px-2.5 py-1 text-xs text-slate-500">カテゴリ未登録</span>
            )}
          </div>

          <button
            type="button"
            title="カテゴリ追加・編集・削除"
            aria-label="カテゴリ管理"
            onClick={onOpenCategoryModal}
            className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs font-medium text-slate-300 transition hover:border-violet-500/50 hover:text-violet-200"
          >
            <FolderCog className="h-3.5 w-3.5" />
            <span className="hidden md:inline">管理</span>
          </button>
        </div>

        {/* 中央: 画面ナビゲーション */}
        <nav className="order-4 grid w-full grid-cols-3 gap-1 rounded-lg bg-slate-900 p-1 ring-1 ring-slate-800 sm:inline-flex sm:w-auto sm:items-center lg:order-3">
          <button
            type="button"
            onClick={() => onSelectTab("activity")}
            className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition sm:px-3 ${
              activeTab === "activity"
                ? "bg-slate-800 text-slate-100 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Activity className="h-3.5 w-3.5 shrink-0" />
            <span>アクティビティ</span>
          </button>
          <button
            type="button"
            onClick={() => onSelectTab("run_reach")}
            className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition sm:px-3 ${
              activeTab === "run_reach"
                ? "bg-slate-800 text-slate-100 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <BarChart3 className="h-3.5 w-3.5 shrink-0" />
            <span>ラン到達度</span>
          </button>
          <button
            type="button"
            onClick={() => onSelectTab("target_splits")}
            className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-xs font-medium transition sm:px-3 ${
              activeTab === "target_splits"
                ? "bg-slate-800 text-slate-100 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Target className="h-3.5 w-3.5 shrink-0" />
            <span>目標スプリット</span>
          </button>
        </nav>

        {/* 右: エクスポート + 最終同期 + 同期ボタン + 設定 */}
        <div className="order-2 ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2 lg:order-4">
          <button
            type="button"
            disabled={!activeCat}
            onClick={onOpenExport}
            title="現在のタブの分析結果を PNG / HTML でエクスポート"
            aria-label="エクスポート"
            className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200 disabled:cursor-not-allowed disabled:opacity-50 sm:px-3"
          >
            <Download className="h-3.5 w-3.5 shrink-0 text-sky-400" />
            <span className="hidden sm:inline">エクスポート</span>
          </button>

          <div className="hidden text-right text-[11px] leading-tight text-slate-400 xl:block">
            <div className="whitespace-nowrap">
              最終同期{activeCat ? ` (${activeCat.label})` : ""}
            </div>
            <div className="whitespace-nowrap tabular-nums text-slate-300">
              {formatSyncTime(lastSynced)}
              {autoRefreshMin > 0 && (
                <span className="ml-1 text-emerald-400">({autoRefreshMin}m)</span>
              )}
            </div>
          </div>

          <button
            type="button"
            disabled={syncing || categories.length === 0}
            onClick={onSync}
            title={
              lastSynced
                ? `今すぐ同期（最終同期: ${formatSyncTime(lastSynced)}）`
                : "今すぐ同期"
            }
            className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg bg-emerald-600 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 sm:px-3"
          >
            <RefreshCw className={`h-3.5 w-3.5 shrink-0 ${syncing ? "animate-spin" : ""}`} />
            <span className="sm:hidden">{syncing ? "同期中" : "同期"}</span>
            <span className="hidden sm:inline">{syncing ? "同期中..." : "今すぐ同期"}</span>
          </button>

          <button
            type="button"
            onClick={onOpenSettings}
            title="設定"
            aria-label="設定"
            className="relative inline-flex items-center justify-center rounded-lg border border-slate-700 bg-slate-900 p-1.5 text-slate-300 transition hover:border-slate-500 hover:text-slate-100"
          >
            <Settings className="h-4 w-4 shrink-0" />
            {autoRefreshMin > 0 && (
              <span className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-emerald-400 ring-2 ring-[#0d1117]" />
            )}
          </button>
        </div>
      </div>
    </header>
  );
}
