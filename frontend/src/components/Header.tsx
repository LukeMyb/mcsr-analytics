import type { Category } from "../api/types";

export type ActiveTab = "activity" | "run_reach";

interface HeaderProps {
  categories: Category[];
  selectedCategoryId: string | null;
  activeTab: ActiveTab;
  syncing: boolean;
  autoRefreshMin: number;
  theme: "dark" | "light";
  onSelectCategory: (id: string) => void;
  onSelectTab: (tab: ActiveTab) => void;
  onSync: () => void;
  onChangeAutoRefresh: (minutes: number) => void;
  onToggleTheme: () => void;
  onOpenCategoryModal: () => void;
}

export function Header({
  categories,
  selectedCategoryId,
  activeTab,
  syncing,
  autoRefreshMin,
  theme,
  onSelectCategory,
  onSelectTab,
  onSync,
  onChangeAutoRefresh,
  onToggleTheme,
  onOpenCategoryModal,
}: HeaderProps) {
  const activeCat = categories.find((c) => c.id === selectedCategoryId) ?? null;
  const lastSynced = activeCat?.sync_state.last_synced_at;

  return (
    <header className="app-header">
      <div className="header-top">
        <div className="brand">
          <h1>MCSR Analytics</h1>
          <span className="brand-sub">Activity &amp; Run Reach Dashboard</span>
        </div>

        <div className="header-controls">
          {lastSynced && (
            <span className="sync-meta" title="最終同期日時">
              最終同期: {lastSynced.replace("T", " ")}
            </span>
          )}

          <button
            type="button"
            className="primary"
            onClick={onSync}
            disabled={syncing || categories.length === 0}
            title="最新のログ・SpeedRunIGTレコードを増分同期します"
          >
            {syncing ? "同期中..." : "🔄 Sync"}
          </button>

          <select
            aria-label="自動更新間隔"
            value={autoRefreshMin}
            onChange={(e) => onChangeAutoRefresh(Number(e.target.value))}
            title="画面を開いている間のみ自動で増分同期を実行します"
          >
            <option value={0}>自動更新: OFF</option>
            <option value={1}>自動更新: 1分</option>
            <option value={5}>自動更新: 5分</option>
            <option value={10}>自動更新: 10分</option>
          </select>

          <button type="button" onClick={onToggleTheme}>
            {theme === "dark" ? "☀️ ライト" : "🌙 ダーク"}
          </button>
        </div>
      </div>

      <nav className="header-nav">
        <div className="category-tabs">
          {categories.map((cat) => (
            <button
              key={cat.id}
              type="button"
              className={`cat-tab ${cat.id === selectedCategoryId ? "active" : ""}`}
              onClick={() => onSelectCategory(cat.id)}
            >
              <span className="cat-dot" style={{ background: cat.color }} />
              <span>{cat.label}</span>
            </button>
          ))}
          <button
            type="button"
            onClick={onOpenCategoryModal}
            title="カテゴリーを手動で追加・編集・削除します"
          >
            ⚙️ カテゴリ管理
          </button>
        </div>

        <div className="view-tabs">
          <button
            type="button"
            className={`view-tab ${activeTab === "activity" ? "active" : ""}`}
            onClick={() => onSelectTab("activity")}
          >
            Activity
          </button>
          <button
            type="button"
            className={`view-tab ${activeTab === "run_reach" ? "active" : ""}`}
            onClick={() => onSelectTab("run_reach")}
          >
            Run Reach
          </button>
        </div>
      </nav>
    </header>
  );
}
