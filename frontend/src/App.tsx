import { useCallback, useEffect, useState } from "react";
import { X } from "lucide-react";
import { fetchCategories, triggerSync } from "./api/client";
import type { Category, Granularity } from "./api/types";
import { ActivityView } from "./components/ActivityView";
import { CategoryModal } from "./components/CategoryModal";
import { GlobalFilters } from "./components/GlobalFilters";
import { Header, type ActiveTab } from "./components/Header";
import { RunReachView } from "./components/RunReachView";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { TargetSplitsView } from "./components/TargetSplitsView";
import { useServerSession } from "./hooks/useServerSession";

const CAT_STORAGE_KEY = "mcsr-analytics.category";
const TAB_STORAGE_KEY = "mcsr-analytics.tab";

export function App() {
  const { serverDisconnected } = useServerSession();
  const [categories, setCategories] = useState<Category[]>([]);
  const [selectedCategoryId, setSelectedCategoryId] = useState<string | null>(
    () => localStorage.getItem(CAT_STORAGE_KEY)
  );
  const [activeTab, setActiveTab] = useState<ActiveTab>(() => {
    const saved = localStorage.getItem(TAB_STORAGE_KEY);
    if (saved === "run_reach" || saved === "target_splits") return saved;
    return "activity";
  });

  // Global filter state
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [granularity, setGranularity] = useState<Granularity>("daily");
  const [showPbMarkers, setShowPbMarkers] = useState(true);
  const [showMovingAvg, setShowMovingAvg] = useState(true);
  const [showDataZoom, setShowDataZoom] = useState(true);

  const [currentPbLabel, setCurrentPbLabel] = useState<string | null>(null);
  const [loadingCats, setLoadingCats] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [autoRefreshMin, setAutoRefreshMin] = useState(0);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [banner, setBanner] = useState<{ msg: string; isError: boolean } | null>(
    null
  );

  const notify = useCallback((msg: string, isError = false) => {
    setBanner({ msg, isError });
  }, []);

  const loadCategories = useCallback(
    async (preferId?: string) => {
      try {
        const list = await fetchCategories();
        setCategories(list);
        setSelectedCategoryId((prev) => {
          const target = preferId ?? prev;
          if (target && list.some((c) => c.id === target)) {
            return target;
          }
          return list[0]?.id ?? null;
        });
      } catch (err) {
        notify(
          err instanceof Error
            ? `カテゴリ取得失敗: ${err.message}`
            : "カテゴリ取得に失敗しました",
          true
        );
      } finally {
        setLoadingCats(false);
      }
    },
    [notify]
  );

  useEffect(() => {
    void loadCategories();
  }, [loadCategories]);

  useEffect(() => {
    if (selectedCategoryId) {
      localStorage.setItem(CAT_STORAGE_KEY, selectedCategoryId);
    }
    setCurrentPbLabel(null);
  }, [selectedCategoryId]);

  useEffect(() => {
    localStorage.setItem(TAB_STORAGE_KEY, activeTab);
  }, [activeTab]);

  const handleSync = useCallback(
    async (fullRescan = false) => {
      if (syncing) return;
      setSyncing(true);
      try {
        const res = await triggerSync(null, fullRescan);
        await loadCategories();
        setRefreshNonce((n) => n + 1);
        notify(
          `${fullRescan ? "フル再スキャン" : "増分同期"}が完了しました（${res.elapsed_sec.toFixed(2)}秒）`
        );
      } catch (err) {
        notify(
          err instanceof Error ? `同期失敗: ${err.message}` : "同期に失敗しました",
          true
        );
      } finally {
        setSyncing(false);
      }
    },
    [syncing, loadCategories, notify]
  );

  useEffect(() => {
    if (autoRefreshMin <= 0) return;
    const id = window.setInterval(() => {
      void handleSync(false);
    }, autoRefreshMin * 60 * 1000);
    return () => window.clearInterval(id);
  }, [autoRefreshMin, handleSync]);

  const selectedCategory =
    categories.find((c) => c.id === selectedCategoryId) ?? null;

  return (
    <div className="min-h-screen bg-[#0d1117] text-slate-100">
      <Header
        categories={categories}
        selectedCategoryId={selectedCategoryId}
        currentPbLabel={currentPbLabel}
        activeTab={activeTab}
        syncing={syncing}
        autoRefreshMin={autoRefreshMin}
        onSelectCategory={setSelectedCategoryId}
        onSelectTab={setActiveTab}
        onSync={() => void handleSync(false)}
        onOpenCategoryModal={() => setModalOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <main className="mx-auto max-w-7xl space-y-4 px-3 py-4 sm:px-4 sm:py-5">
        {banner && (
          <div
            className={`flex items-center justify-between gap-3 rounded-lg border px-3.5 py-2 text-xs ${
              banner.isError
                ? "border-rose-500/40 bg-rose-500/10 text-rose-200"
                : "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
            }`}
          >
            <span>{banner.msg}</span>
            <button
              type="button"
              aria-label="通知を閉じる"
              onClick={() => setBanner(null)}
              className="rounded p-0.5 text-current opacity-70 hover:opacity-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {selectedCategory && (
          <GlobalFilters
            from={fromDate}
            to={toDate}
            onChangeRange={(f, t) => {
              setFromDate(f);
              setToDate(t);
            }}
            showGranularity={activeTab === "activity"}
            granularity={granularity}
            onChangeGranularity={setGranularity}
            showPbMarkers={showPbMarkers}
            onTogglePbMarkers={() => setShowPbMarkers((v) => !v)}
            showMovingAvg={showMovingAvg}
            onToggleMovingAvg={() => setShowMovingAvg((v) => !v)}
          />
        )}

        {loadingCats ? (
          <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center text-sm text-slate-400">
            読み込み中...
          </div>
        ) : !selectedCategory ? (
          <div className="rounded-xl border border-slate-800 bg-[#161b22] p-12 text-center">
            <p className="mb-3 text-sm text-slate-400">
              カテゴリが登録されていません。
            </p>
            <button
              type="button"
              onClick={() => setModalOpen(true)}
              className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500"
            >
              最初のカテゴリを追加
            </button>
          </div>
        ) : activeTab === "activity" ? (
          <ActivityView
            category={selectedCategory}
            from={fromDate}
            to={toDate}
            granularity={granularity}
            showPbMarkers={showPbMarkers}
            showMovingAvg={showMovingAvg}
            showDataZoom={showDataZoom}
            refreshNonce={refreshNonce}
            onCurrentPbResolved={setCurrentPbLabel}
          />
        ) : activeTab === "run_reach" ? (
          <RunReachView
            category={selectedCategory}
            from={fromDate}
            to={toDate}
            refreshNonce={refreshNonce}
            onCurrentPbResolved={setCurrentPbLabel}
          />
        ) : (
          <TargetSplitsView
            category={selectedCategory}
            from={fromDate}
            to={toDate}
            refreshNonce={refreshNonce}
            onCurrentPbResolved={setCurrentPbLabel}
          />
        )}
      </main>

      <CategoryModal
        open={modalOpen}
        categories={categories}
        onClose={() => setModalOpen(false)}
        onChanged={async (nextId) => {
          await loadCategories(nextId);
          setRefreshNonce((n) => n + 1);
        }}
        onNotify={notify}
      />

      <SettingsDrawer
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        autoRefreshMin={autoRefreshMin}
        onChangeAutoRefresh={setAutoRefreshMin}
        showDataZoom={showDataZoom}
        onToggleDataZoom={() => setShowDataZoom((v) => !v)}
        syncing={syncing}
        onFullRescan={() => {
          setSettingsOpen(false);
          void handleSync(true);
        }}
      />

      {serverDisconnected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-xs">
          <div className="w-full max-w-md rounded-xl border border-slate-700 bg-[#161b22] p-6 text-center shadow-2xl">
            <h2 className="text-sm font-bold text-slate-100">
              サーバーが停止しました
            </h2>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              コンソールウィンドウが閉じられたため接続が終了しました。このブラウザタブは閉じて問題ありません。
            </p>
            <div className="mt-4 flex justify-center gap-2">
              <button
                type="button"
                onClick={() => window.close()}
                className="rounded-lg bg-slate-800 px-3.5 py-1.5 text-xs font-semibold text-slate-200 ring-1 ring-slate-700 transition hover:bg-slate-700"
              >
                タブを閉じる
              </button>
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500"
              >
                再接続を試す
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
