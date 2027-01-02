import type { ActiveTab } from "../../components/Header";

export type ExportTab = ActiveTab;

export type ExportAction = "png" | "clipboard" | "html";

export interface ExportOptions {
  readonly anonymous: boolean;
  readonly includeActivityTables: boolean;
  readonly includeTargetSettings: boolean;
}

export interface ExportMetadata {
  readonly tab: ExportTab;
  readonly categoryId: string;
  readonly categoryLabel: string;
  readonly playerName: string;
  readonly currentPbLabel: string | null;
  readonly rangeLabel: string;
  readonly detailLabel: string;
  readonly exportedAt: Date;
}

export const EXPORT_TAB_LABELS: Readonly<Record<ExportTab, string>> = {
  activity: "アクティビティ",
  run_reach: "ラン到達度",
  target_splits: "目標スプリット",
};
