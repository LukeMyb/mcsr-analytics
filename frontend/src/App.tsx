import { useCallback, useEffect, useState } from "react";
import { fetchCategories, triggerSync } from "./api/client";
import type { Category } from "./api/types";
import { ActivityView } from "./components/ActivityView";
import { CategoryModal } from "./components/CategoryModal";
import { Header, type ActiveTab } from "./components/Header";

const THEME_STORAGE_KEY = "mcsr-analytics-theme";
const CAT_STORAGE_KEY = "mcsr-analytics-category";

export function App() {
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    return saved === "light" ? "light" : "dark";
  });
  const [categories, setCategories] = useState<Category[]>([]);
  const [selectedCategoryId, setSelectedCategoryId] = useState<string | null>(
    () => localStorage.getItem(CAT_STORAGE_KEY)
  );
  const [activeTab, setActiveTab] = useState<ActiveTab>("activity");
  const [loadingCats, setLoadingCats] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [autoRefreshMin, setAutoRefreshMin] = useState(0);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [toast, setToast] = useState<{ msg: string; isError: boolean } | null>(
    null
  );

  const notify = useCallback((msg: string, isError = false) => {
    setToast({ msg, isError });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    document.body.classList.toggle("light", theme === "light");
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  }, [theme]);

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
  }, [selectedCategoryId]);

  const handleSync = useCallback(async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      const res = await triggerSync(null, false);
      await loadCategories();
      setRefreshNonce((n) => n + 1);
      notify(`同期完了 (${res.elapsed_sec.toFixed(2)}秒)`);
    } catch (err) {
      notify(
        err instanceof Error ? `同期失敗: ${err.message}` : "同期に失敗しました",
        true
      );
    } finally {
      setSyncing(false);
    }
  }, [syncing, loadCategories, notify]);

  // Optional in-tab polling when user enables auto-refresh
  useEffect(() => {
    if (autoRefreshMin <= 0) return;
    const ms = autoRefreshMin * 60 * 1000;
    const id = window.setInterval(() => {
      void handleSync();
    }, ms);
    return () => window.clearInterval(id);
  }, [autoRefreshMin, handleSync]);

  const selectedCategory =
    categories.find((c) => c.id === selectedCategoryId) ?? null;

  return (
    <div className="app-shell">
      <Header
        categories={categories}
        selectedCategoryId={selectedCategoryId}
        activeTab={activeTab}
        syncing={syncing}
        autoRefreshMin={autoRefreshMin}
        theme={theme}
        onSelectCategory={setSelectedCategoryId}
        onSelectTab={setActiveTab}
        onSync={() => void handleSync()}
        onChangeAutoRefresh={setAutoRefreshMin}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        onOpenCategoryModal={() => setModalOpen(true)}
      />

      {loadingCats ? (
        <div className="panel">
          <div className="empty-state">読み込み中...</div>
        </div>
      ) : !selectedCategory ? (
        <div className="panel">
          <div className="empty-state">
            <p>カテゴリが登録されていません。</p>
            <button
              type="button"
              className="primary"
              onClick={() => setModalOpen(true)}
            >
              ＋ 最初のカテゴリを追加
            </button>
          </div>
        </div>
      ) : activeTab === "activity" ? (
        <ActivityView category={selectedCategory} refreshNonce={refreshNonce} />
      ) : (
        <div className="panel">
          <div className="empty-state">
            <h2>Run Reach — {selectedCategory.label}</h2>
            <p>
              Phase 5 で実装予定です（現在の同期済みワールド数:{" "}
              <strong>
                {selectedCategory.sync_state.total_worlds.toLocaleString("ja-JP")}
              </strong>
              ）。
            </p>
          </div>
        </div>
      )}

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

      {toast && (
        <div className={`toast ${toast.isError ? "error" : ""}`}>{toast.msg}</div>
      )}
    </div>
  );
}
