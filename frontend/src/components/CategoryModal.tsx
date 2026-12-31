import { useEffect, useState } from "react";
import {
  createCategory,
  deleteCategory,
  triggerSync,
  updateCategory,
  validateCategoryPaths,
} from "../api/client";
import type {
  Category,
  CategoryInput,
  CategoryPaths,
  HardcoreFilter,
  RecordsFilterMode,
  RunType,
} from "../api/types";

interface CategoryModalProps {
  open: boolean;
  categories: Category[];
  onClose: () => void;
  onChanged: (nextSelectedId?: string) => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

const EMPTY_FORM: CategoryInput = {
  id: "",
  label: "",
  color: "#38bdf8",
  instance_dir: "",
  pb_archive_dir: null,
  world_prefix: "Random Speedrun",
  uses_seedqueue: true,
  run_type: "random_seed",
  mc_version: "1.16.1",
  hardcore_filter: "exclude",
  records_filter_mode: "log_matched",
  legacy_before_date: null,
  keep_overworld_runs: false,
};

function toInput(cat: Category): CategoryInput {
  return {
    id: cat.id,
    label: cat.label,
    color: cat.color,
    instance_dir: cat.instance_dir,
    pb_archive_dir: cat.pb_archive_dir,
    world_prefix: cat.world_prefix,
    uses_seedqueue: cat.uses_seedqueue,
    run_type: cat.run_type,
    mc_version: cat.mc_version,
    hardcore_filter: cat.hardcore_filter,
    records_filter_mode: cat.records_filter_mode,
    legacy_before_date: cat.legacy_before_date,
    keep_overworld_runs: cat.keep_overworld_runs,
  };
}

export function CategoryModal({
  open,
  categories,
  onClose,
  onChanged,
  onNotify,
}: CategoryModalProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<CategoryInput>(EMPTY_FORM);
  const [syncAfterSave, setSyncAfterSave] = useState(true);
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [pathCheck, setPathCheck] = useState<CategoryPaths | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    if (categories.length > 0) {
      setEditingId(categories[0].id);
      setForm(toInput(categories[0]));
      setPathCheck(categories[0].paths);
    } else {
      setEditingId(null);
      setForm(EMPTY_FORM);
      setPathCheck(null);
    }
  }, [open, categories]);

  if (!open) return null;

  const isNew = editingId === null;

  const selectExisting = (cat: Category) => {
    setEditingId(cat.id);
    setForm(toInput(cat));
    setPathCheck(cat.paths);
    setErrorMsg(null);
  };

  const startNew = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setPathCheck(null);
    setErrorMsg(null);
  };

  const handleCheckPaths = async () => {
    if (!form.instance_dir.trim()) {
      setErrorMsg("instance_dir を入力してください。");
      return;
    }
    setValidating(true);
    setErrorMsg(null);
    try {
      const res = await validateCategoryPaths(
        form.instance_dir.trim(),
        form.pb_archive_dir?.trim() || null
      );
      setPathCheck(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "パス確認に失敗しました");
    } finally {
      setValidating(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setErrorMsg(null);
    const payload: CategoryInput = {
      ...form,
      id: form.id.trim().toLowerCase(),
      label: form.label.trim(),
      instance_dir: form.instance_dir.trim(),
      pb_archive_dir: form.pb_archive_dir?.trim() || null,
      world_prefix: form.world_prefix.trim(),
      mc_version: form.mc_version?.trim() || null,
      legacy_before_date:
        form.records_filter_mode === "log_matched_with_legacy"
          ? form.legacy_before_date?.trim() || null
          : null,
    };

    try {
      const saved = isNew
        ? await createCategory(payload)
        : await updateCategory(editingId, payload);

      if (syncAfterSave) {
        await triggerSync([saved.id], false);
      }

      onNotify(
        isNew
          ? `カテゴリ「${saved.label}」を追加しました`
          : `カテゴリ「${saved.label}」を更新しました`
      );
      await onChanged(saved.id);
      setEditingId(saved.id);
      setPathCheck(saved.paths);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "保存に失敗しました");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!editingId) return;
    const target = categories.find((c) => c.id === editingId);
    const ok = window.confirm(
      `カテゴリ「${target?.label ?? editingId}」を削除しますか？\n` +
        "（config.toml から削除され、SQLiteキャッシュも整理されます。元のログやアーカイブファイルは一切削除されません）"
    );
    if (!ok) return;

    setSaving(true);
    setErrorMsg(null);
    try {
      await deleteCategory(editingId);
      onNotify(`カテゴリ「${target?.label ?? editingId}」を削除しました`);
      await onChanged();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "削除に失敗しました");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="カテゴリ管理"
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="modal-card">
        <div className="modal-header">
          <h2>⚙️ カテゴリ管理（config.toml 連動）</h2>
          <button type="button" onClick={onClose} disabled={saving}>
            ✕ 閉じる
          </button>
        </div>

        <div className="modal-layout">
          <aside className="cat-list-panel">
            <button
              type="button"
              className="primary"
              onClick={startNew}
              disabled={saving}
            >
              ＋ 新規カテゴリを追加
            </button>

            {categories.map((cat) => (
              <div
                key={cat.id}
                className={`cat-list-item ${editingId === cat.id ? "selected" : ""}`}
                onClick={() => selectExisting(cat)}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="cat-dot" style={{ background: cat.color }} />
                  <div>
                    <div style={{ fontWeight: 700, fontSize: "0.88rem" }}>
                      {cat.label}
                    </div>
                    <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                      {cat.id}
                    </div>
                  </div>
                </div>
                <span
                  className={`badge ${
                    cat.paths.logs_dir.exists ? "badge-ok" : "badge-warn"
                  }`}
                >
                  {cat.paths.logs_dir.exists ? "OK" : "確認"}
                </span>
              </div>
            ))}
          </aside>

          <form onSubmit={handleSubmit}>
            <div style={{ marginBottom: 10, fontWeight: 700 }}>
              {isNew ? "新規カテゴリ作成" : `カテゴリ編集: ${editingId}`}
            </div>

            {errorMsg && (
              <div
                style={{
                  marginBottom: 12,
                  padding: "8px 10px",
                  borderRadius: 8,
                  background: "rgba(239, 68, 68, 0.16)",
                  border: "1px solid var(--danger)",
                  color: "#fca5a5",
                  fontSize: "0.82rem",
                }}
              >
                {errorMsg}
              </div>
            )}

            <div className="form-grid">
              <div className="form-field">
                <label htmlFor="cat-id">ID（英小文字・数字・-_）</label>
                <input
                  id="cat-id"
                  type="text"
                  required
                  placeholder="例: rsg, fsg, hhh, afh"
                  value={form.id}
                  onChange={(e) => setForm({ ...form, id: e.target.value })}
                />
              </div>

              <div className="form-field">
                <label htmlFor="cat-label">表示名</label>
                <input
                  id="cat-label"
                  type="text"
                  required
                  placeholder="例: RSG"
                  value={form.label}
                  onChange={(e) => setForm({ ...form, label: e.target.value })}
                />
              </div>

              <div className="form-field full">
                <label htmlFor="cat-inst">
                  Minecraft インスタンスディレクトリ (.minecraft)
                </label>
                <div style={{ display: "flex", gap: 8 }}>
                  <input
                    id="cat-inst"
                    type="text"
                    required
                    style={{ flex: 1 }}
                    placeholder="C:/Users/.../instances/rsg/.minecraft"
                    value={form.instance_dir}
                    onChange={(e) =>
                      setForm({ ...form, instance_dir: e.target.value })
                    }
                  />
                  <button
                    type="button"
                    onClick={handleCheckPaths}
                    disabled={validating || saving}
                  >
                    {validating ? "確認中..." : "パス確認"}
                  </button>
                </div>
                {pathCheck && (
                  <div className="path-check-box">
                    <span
                      className={`badge ${
                        pathCheck.instance_dir.exists ? "badge-ok" : "badge-err"
                      }`}
                    >
                      instance: {pathCheck.instance_dir.exists ? "OK" : "なし"}
                    </span>
                    <span
                      className={`badge ${
                        pathCheck.logs_dir.exists ? "badge-ok" : "badge-err"
                      }`}
                    >
                      logs:{" "}
                      {pathCheck.logs_dir.exists
                        ? `${pathCheck.logs_dir.file_count ?? 0}件`
                        : "なし"}
                    </span>
                    <span
                      className={`badge ${
                        pathCheck.saves_dir.exists ? "badge-ok" : "badge-muted"
                      }`}
                    >
                      saves: {pathCheck.saves_dir.exists ? "OK" : "なし"}
                    </span>
                    <span
                      className={`badge ${
                        pathCheck.hermes_dir.exists ? "badge-ok" : "badge-muted"
                      }`}
                    >
                      hermes:{" "}
                      {pathCheck.hermes_dir.exists
                        ? `${pathCheck.hermes_dir.file_count ?? 0}件`
                        : "なし"}
                    </span>
                    {pathCheck.pb_archive_dir.path && (
                      <span
                        className={`badge ${
                          pathCheck.pb_archive_dir.exists ? "badge-ok" : "badge-warn"
                        }`}
                      >
                        PBアーカイブ:{" "}
                        {pathCheck.pb_archive_dir.exists ? "OK" : "なし"}
                      </span>
                    )}
                  </div>
                )}
              </div>

              <div className="form-field full">
                <label htmlFor="cat-pb">PB アーカイブディレクトリ（任意）</label>
                <input
                  id="cat-pb"
                  type="text"
                  placeholder="C:/Minecraft/rta_archives/archives/rsg"
                  value={form.pb_archive_dir ?? ""}
                  onChange={(e) =>
                    setForm({ ...form, pb_archive_dir: e.target.value || null })
                  }
                />
              </div>

              <div className="form-field">
                <label htmlFor="cat-prefix">ワールド名プレフィックス</label>
                <input
                  id="cat-prefix"
                  type="text"
                  required
                  value={form.world_prefix}
                  onChange={(e) =>
                    setForm({ ...form, world_prefix: e.target.value })
                  }
                />
              </div>

              <div className="form-field">
                <label htmlFor="cat-color">テーマカラー</label>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <input
                    id="cat-color"
                    type="color"
                    value={form.color}
                    onChange={(e) => setForm({ ...form, color: e.target.value })}
                    style={{ width: 44, height: 34, padding: 2 }}
                  />
                  <input
                    type="text"
                    value={form.color}
                    onChange={(e) => setForm({ ...form, color: e.target.value })}
                    style={{ flex: 1 }}
                  />
                </div>
              </div>

              <div className="form-field">
                <label htmlFor="cat-runtype">Run Type</label>
                <select
                  id="cat-runtype"
                  value={form.run_type}
                  onChange={(e) =>
                    setForm({ ...form, run_type: e.target.value as RunType })
                  }
                >
                  <option value="random_seed">random_seed (RSG系)</option>
                  <option value="set_seed">set_seed (FSG/SSG系)</option>
                  <option value="any">any (すべて)</option>
                </select>
              </div>

              <div className="form-field">
                <label htmlFor="cat-mcver">MC バージョン（空欄で全対象）</label>
                <input
                  id="cat-mcver"
                  type="text"
                  placeholder="1.16.1"
                  value={form.mc_version ?? ""}
                  onChange={(e) =>
                    setForm({ ...form, mc_version: e.target.value || null })
                  }
                />
              </div>

              <div className="form-field">
                <label htmlFor="cat-hc">ハードコア判定</label>
                <select
                  id="cat-hc"
                  value={form.hardcore_filter}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      hardcore_filter: e.target.value as HardcoreFilter,
                    })
                  }
                >
                  <option value="exclude">通常のみ（ハードコア除外）</option>
                  <option value="only">ハードコアのみ（HHH等）</option>
                  <option value="any">両方含める</option>
                </select>
              </div>

              <div className="form-field">
                <label htmlFor="cat-rec">SpeedRunIGT レコード照合</label>
                <select
                  id="cat-rec"
                  value={form.records_filter_mode}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      records_filter_mode: e.target.value as RecordsFilterMode,
                    })
                  }
                >
                  <option value="log_matched">ログ照合（混入防止・推奨）</option>
                  <option value="log_matched_with_legacy">
                    ログ照合＋指定日以前の履歴を含む
                  </option>
                  <option value="prefix_only">プレフィックス一致のみ（FSG等）</option>
                </select>
              </div>

              {form.records_filter_mode === "log_matched_with_legacy" && (
                <div className="form-field">
                  <label htmlFor="cat-legacy">履歴境界日 (YYYY-MM-DD)</label>
                  <input
                    id="cat-legacy"
                    type="date"
                    required
                    value={form.legacy_before_date ?? ""}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        legacy_before_date: e.target.value || null,
                      })
                    }
                  />
                </div>
              )}

              <div className="form-field full" style={{ flexDirection: "row", gap: 18 }}>
                <label className="toggle-label">
                  <input
                    type="checkbox"
                    checked={form.uses_seedqueue}
                    onChange={(e) =>
                      setForm({ ...form, uses_seedqueue: e.target.checked })
                    }
                  />
                  SeedQueue 使用
                </label>
                <label className="toggle-label">
                  <input
                    type="checkbox"
                    checked={form.keep_overworld_runs}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        keep_overworld_runs: e.target.checked,
                      })
                    }
                  />
                  Overworld ランも Run Reach に保持（FSG向け）
                </label>
              </div>
            </div>

            <div className="form-actions">
              <div>
                {!isNew && (
                  <button
                    type="button"
                    className="danger"
                    onClick={handleDelete}
                    disabled={saving}
                  >
                    🗑 削除
                  </button>
                )}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <label className="toggle-label">
                  <input
                    type="checkbox"
                    checked={syncAfterSave}
                    onChange={(e) => setSyncAfterSave(e.target.checked)}
                  />
                  保存後に同期
                </label>
                <button type="submit" className="primary" disabled={saving}>
                  {saving ? "処理中..." : isNew ? "追加する" : "変更を保存"}
                </button>
              </div>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
