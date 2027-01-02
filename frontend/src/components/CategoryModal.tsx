import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FolderCog,
  FolderSearch,
  Plus,
  Trash2,
  X,
} from "lucide-react";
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
  DetectedInstanceSettings,
  HardcoreFilter,
  RecordsFilterMode,
  RunType,
} from "../api/types";

interface CategoryModalProps {
  readonly open: boolean;
  readonly categories: readonly Category[];
  readonly onClose: () => void;
  readonly onChanged: (nextSelectedId?: string) => Promise<void>;
  readonly onNotify: (msg: string, isError?: boolean) => void;
}

const EMPTY_FORM: CategoryInput = {
  id: "",
  label: "",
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

function cleanPathInput(raw: string): string {
  let cleaned = raw.trim();
  while (
    cleaned.length >= 2 &&
    ((cleaned.startsWith('"') && cleaned.endsWith('"')) ||
      (cleaned.startsWith("'") && cleaned.endsWith("'")))
  ) {
    cleaned = cleaned.slice(1, -1).trim();
  }
  return cleaned;
}

function toInput(cat: Category): CategoryInput {
  return {
    id: cat.id,
    label: cat.label,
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

const INPUT_CLS =
  "w-full rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none";
const LABEL_CLS = "mb-1 block text-[11px] font-medium text-slate-400";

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
  const [autoApplied, setAutoApplied] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    setAutoApplied(false);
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

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, saving, onClose]);

  if (!open) return null;

  const isNew = editingId === null;

  const selectExisting = (cat: Category) => {
    setEditingId(cat.id);
    setForm(toInput(cat));
    setPathCheck(cat.paths);
    setAutoApplied(false);
    setErrorMsg(null);
  };

  const startNew = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setPathCheck(null);
    setAutoApplied(false);
    setErrorMsg(null);
  };

  const applyDetected = (det: DetectedInstanceSettings) => {
    setForm((prev) => ({
      ...prev,
      mc_version: det.mc_version !== undefined ? det.mc_version : prev.mc_version,
      run_type: det.run_type ?? prev.run_type,
      world_prefix: det.world_prefix ?? prev.world_prefix,
      hardcore_filter: det.hardcore_filter ?? prev.hardcore_filter,
      uses_seedqueue:
        det.uses_seedqueue !== undefined && det.uses_seedqueue !== null
          ? det.uses_seedqueue
          : prev.uses_seedqueue,
      keep_overworld_runs:
        det.keep_overworld_runs !== undefined
          ? det.keep_overworld_runs
          : prev.keep_overworld_runs,
    }));
    setAutoApplied(true);
  };

  const handleCheckPaths = async () => {
    const cleanedInst = cleanPathInput(form.instance_dir);
    const cleanedPb = cleanPathInput(form.pb_archive_dir ?? "") || null;
    if (!cleanedInst) {
      setErrorMsg("インスタンスディレクトリ (.minecraft) を入力してください。");
      return;
    }
    if (cleanedInst !== form.instance_dir || cleanedPb !== form.pb_archive_dir) {
      setForm((prev) => ({
        ...prev,
        instance_dir: cleanedInst,
        pb_archive_dir: cleanedPb,
      }));
    }
    setValidating(true);
    setErrorMsg(null);
    setAutoApplied(false);
    try {
      const res = await validateCategoryPaths(cleanedInst, cleanedPb);
      setPathCheck(res);
      if (isNew && res.detected?.detected) {
        applyDetected(res.detected);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "パス確認に失敗しました");
    } finally {
      setValidating(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const cleanedInst = cleanPathInput(form.instance_dir);
    const cleanedPb = cleanPathInput(form.pb_archive_dir ?? "") || null;
    if (!cleanedInst) {
      setErrorMsg("インスタンスディレクトリ (.minecraft) を入力してください。");
      return;
    }
    setSaving(true);
    setErrorMsg(null);
    const payload: CategoryInput = {
      ...form,
      id: form.id.trim().toLowerCase(),
      label: form.label.trim(),
      instance_dir: cleanedInst,
      pb_archive_dir: cleanedPb,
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
      setForm(toInput(saved));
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
        "（config.toml と SQLite キャッシュから削除されます。元のログやアーカイブは削除されません）"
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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-3 backdrop-blur-xs sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="カテゴリ管理"
      onClick={(e) => {
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-slate-800 bg-[#0d1117] shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <FolderCog className="h-4 w-4 text-violet-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              カテゴリ管理（config.toml 連動）
            </h2>
          </div>
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            aria-label="閉じる"
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="grid flex-1 grid-cols-1 gap-4 overflow-y-auto p-4 md:grid-cols-[240px_1fr] md:p-5">
          {/* 左リスト */}
          <aside className="flex flex-col gap-2 border-b border-slate-800 pb-4 md:border-b-0 md:border-r md:pb-0 md:pr-4">
            <button
              type="button"
              disabled={saving}
              onClick={startNew}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5" />
              新規カテゴリを追加
            </button>

            <div className="mt-1 space-y-1.5">
              {categories.map((cat) => {
                const selected = editingId === cat.id;
                return (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => selectExisting(cat)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left transition ${
                      selected
                        ? "border-violet-500/60 bg-violet-500/10"
                        : "border-slate-800 bg-[#161b22] hover:border-slate-700"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="truncate text-xs font-semibold text-slate-100">
                        {cat.label}
                      </div>
                      <div className="truncate text-[10px] text-slate-400">
                        {cat.id}
                      </div>
                    </div>
                    {cat.paths.logs_dir.exists ? (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                    ) : (
                      <AlertCircle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                    )}
                  </button>
                );
              })}
            </div>
          </aside>

          {/* 右フォーム */}
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold text-slate-200">
                {isNew ? "新規カテゴリ作成" : `カテゴリ編集: ${editingId}`}
              </h3>
              <span className="text-[11px] text-slate-500">
                変更は config.toml に即保存されます
              </span>
            </div>

            {errorMsg && (
              <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                {errorMsg}
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="cat-id" className={LABEL_CLS}>
                  ID（英小文字・数字・-・_・.）
                </label>
                <input
                  id="cat-id"
                  type="text"
                  required
                  placeholder="rsg / fsg / hhh / afh"
                  value={form.id}
                  onChange={(e) => setForm({ ...form, id: e.target.value })}
                  className={INPUT_CLS}
                />
              </div>

              <div>
                <label htmlFor="cat-label" className={LABEL_CLS}>
                  表示名
                </label>
                <input
                  id="cat-label"
                  type="text"
                  required
                  placeholder="RSG"
                  value={form.label}
                  onChange={(e) => setForm({ ...form, label: e.target.value })}
                  className={INPUT_CLS}
                />
              </div>

              <div className="sm:col-span-2">
                <label htmlFor="cat-inst" className={LABEL_CLS}>
                  Minecraft インスタンスディレクトリ (.minecraft)
                </label>
                <div className="flex gap-2">
                  <input
                    id="cat-inst"
                    type="text"
                    required
                    placeholder="C:/Users/.../instances/rsg/.minecraft"
                    value={form.instance_dir}
                    onChange={(e) =>
                      setForm({ ...form, instance_dir: e.target.value })
                    }
                    className={INPUT_CLS}
                  />
                  <button
                    type="button"
                    disabled={validating || saving}
                    onClick={handleCheckPaths}
                    className="inline-flex shrink-0 items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-sky-500/50 hover:text-sky-200 disabled:opacity-50"
                  >
                    <FolderSearch className="h-3.5 w-3.5" />
                    {validating ? "確認中..." : "パス確認・自動検出"}
                  </button>
                </div>

                {pathCheck && (
                  <div className="mt-2 space-y-2">
                    <div className="flex flex-wrap gap-1.5 text-[11px]">
                      <span
                        className={`rounded px-2 py-0.5 ring-1 ${
                          pathCheck.instance_dir.exists
                            ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                            : "bg-rose-500/15 text-rose-300 ring-rose-500/30"
                        }`}
                      >
                        instance: {pathCheck.instance_dir.exists ? "OK" : "なし"}
                      </span>
                      <span
                        className={`rounded px-2 py-0.5 ring-1 ${
                          pathCheck.logs_dir.exists
                            ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                            : "bg-rose-500/15 text-rose-300 ring-rose-500/30"
                        }`}
                      >
                        logs:{" "}
                        {pathCheck.logs_dir.exists
                          ? `${pathCheck.logs_dir.file_count ?? 0}件`
                          : "なし"}
                      </span>
                      <span
                        className={`rounded px-2 py-0.5 ring-1 ${
                          pathCheck.saves_dir.exists
                            ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                            : "bg-slate-800 text-slate-400 ring-slate-700"
                        }`}
                      >
                        saves: {pathCheck.saves_dir.exists ? "OK" : "なし"}
                      </span>
                      <span
                        className={`rounded px-2 py-0.5 ring-1 ${
                          pathCheck.hermes_dir.exists
                            ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                            : "bg-slate-800 text-slate-400 ring-slate-700"
                        }`}
                      >
                        hermes:{" "}
                        {pathCheck.hermes_dir.exists
                          ? `${pathCheck.hermes_dir.file_count ?? 0}件`
                          : "なし"}
                      </span>
                      {pathCheck.pb_archive_dir.path && (
                        <span
                          className={`rounded px-2 py-0.5 ring-1 ${
                            pathCheck.pb_archive_dir.exists
                              ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                              : "bg-amber-500/15 text-amber-300 ring-amber-500/30"
                          }`}
                        >
                          PBアーカイブ:{" "}
                          {pathCheck.pb_archive_dir.exists ? "OK" : "なし"}
                        </span>
                      )}
                    </div>

                    {pathCheck.detected?.detected &&
                      pathCheck.detected.reasons.length > 0 && (
                        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-sky-500/30 bg-sky-500/10 px-2.5 py-1.5 text-[11px] text-sky-200">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-semibold text-sky-300">
                              {autoApplied ? "自動検出を適用:" : "自動検出:"}
                            </span>
                            {pathCheck.detected.reasons.map((reason) => (
                              <span
                                key={reason}
                                className="rounded bg-sky-950/70 px-1.5 py-0.5 text-[10px] text-sky-200 ring-1 ring-sky-500/30"
                              >
                                {reason}
                              </span>
                            ))}
                          </div>
                          {!autoApplied && (
                            <button
                              type="button"
                              onClick={() =>
                                pathCheck.detected &&
                                applyDetected(pathCheck.detected)
                              }
                              className="shrink-0 rounded border border-sky-400/50 bg-sky-500/20 px-2 py-0.5 text-[10px] font-semibold text-sky-100 transition hover:bg-sky-500/30"
                            >
                              検出設定を適用
                            </button>
                          )}
                        </div>
                      )}
                  </div>
                )}
              </div>

              <div className="sm:col-span-2">
                <label htmlFor="cat-pb" className={LABEL_CLS}>
                  PB アーカイブディレクトリ（任意）
                </label>
                <input
                  id="cat-pb"
                  type="text"
                  placeholder="C:/Minecraft/rta_archives/archives/rsg"
                  value={form.pb_archive_dir ?? ""}
                  onChange={(e) =>
                    setForm({ ...form, pb_archive_dir: e.target.value || null })
                  }
                  className={INPUT_CLS}
                />
              </div>

              <div className="sm:col-span-2">
                <label htmlFor="cat-prefix" className={LABEL_CLS}>
                  ワールド名プレフィックス
                </label>
                <input
                  id="cat-prefix"
                  type="text"
                  required
                  value={form.world_prefix}
                  onChange={(e) =>
                    setForm({ ...form, world_prefix: e.target.value })
                  }
                  className={INPUT_CLS}
                />
              </div>

              <div>
                <label htmlFor="cat-runtype" className={LABEL_CLS}>
                  Run Type
                </label>
                <select
                  id="cat-runtype"
                  value={form.run_type}
                  onChange={(e) =>
                    setForm({ ...form, run_type: e.target.value as RunType })
                  }
                  className={INPUT_CLS}
                >
                  <option value="random_seed">random_seed (RSG系)</option>
                  <option value="set_seed">set_seed (FSG/SSG系)</option>
                  <option value="any">any (すべて)</option>
                </select>
              </div>

              <div>
                <label htmlFor="cat-mcver" className={LABEL_CLS}>
                  MC バージョン（空欄で全対象）
                </label>
                <input
                  id="cat-mcver"
                  type="text"
                  placeholder="1.16.1"
                  value={form.mc_version ?? ""}
                  onChange={(e) =>
                    setForm({ ...form, mc_version: e.target.value || null })
                  }
                  className={INPUT_CLS}
                />
              </div>

              <div>
                <label htmlFor="cat-hc" className={LABEL_CLS}>
                  ハードコア判定
                </label>
                <select
                  id="cat-hc"
                  value={form.hardcore_filter}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      hardcore_filter: e.target.value as HardcoreFilter,
                    })
                  }
                  className={INPUT_CLS}
                >
                  <option value="exclude">通常のみ（ハードコア除外）</option>
                  <option value="only">ハードコアのみ（HHH等）</option>
                  <option value="any">両方含める</option>
                </select>
              </div>

              <div>
                <label htmlFor="cat-rec" className={LABEL_CLS}>
                  SpeedRunIGT レコード照合
                </label>
                <select
                  id="cat-rec"
                  value={form.records_filter_mode}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      records_filter_mode: e.target.value as RecordsFilterMode,
                    })
                  }
                  className={INPUT_CLS}
                >
                  <option value="log_matched">ログ照合（混入防止・推奨）</option>
                  <option value="log_matched_with_legacy">
                    ログ照合＋指定日以前の履歴を含む
                  </option>
                  <option value="prefix_only">プレフィックス一致のみ（FSG等）</option>
                </select>
              </div>

              {form.records_filter_mode === "log_matched_with_legacy" && (
                <div>
                  <label htmlFor="cat-legacy" className={LABEL_CLS}>
                    履歴境界日 (YYYY-MM-DD)
                  </label>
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
                    className={INPUT_CLS}
                  />
                </div>
              )}

              <div className="flex flex-wrap gap-4 pt-1 sm:col-span-2">
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={form.uses_seedqueue}
                    onChange={(e) =>
                      setForm({ ...form, uses_seedqueue: e.target.checked })
                    }
                    className="h-3.5 w-3.5 accent-emerald-500"
                  />
                  SeedQueue 使用
                </label>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={form.keep_overworld_runs}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        keep_overworld_runs: e.target.checked,
                      })
                    }
                    className="h-3.5 w-3.5 accent-emerald-500"
                  />
                  Overworld ランもラン到達度に保持（FSG向け）
                </label>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-3">
              <div>
                {!isNew && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={handleDelete}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-semibold text-rose-300 transition hover:bg-rose-500/20 disabled:opacity-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    削除
                  </button>
                )}
              </div>

              <div className="flex items-center gap-3">
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={syncAfterSave}
                    onChange={(e) => setSyncAfterSave(e.target.checked)}
                    className="h-3.5 w-3.5 accent-emerald-500"
                  />
                  保存後に同期
                </label>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50"
                >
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
