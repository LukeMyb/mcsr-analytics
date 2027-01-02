import type {
  ActiveRangeFilter,
  ActivityReport,
  Granularity,
  RunsReport,
  TargetSplitsReport,
} from "../../api/types";
import type { ActiveTab } from "../../components/Header";

export type ExportTab = ActiveTab;

export type ExportAction = "png" | "clipboard" | "html";

export interface ExportOptions {
  readonly anonymous: boolean;
  readonly includeActivityTables: boolean;
  readonly includeTargetSettings: boolean;
  readonly embedJsonInHtml: boolean;
}

export type ExportViewData =
  | {
      readonly kind: "activity";
      readonly categoryId: string;
      readonly granularity: Granularity;
      readonly report: ActivityReport;
      readonly monthlyReport: ActivityReport | null;
    }
  | {
      readonly kind: "run_reach";
      readonly categoryId: string;
      readonly report: RunsReport;
      readonly viewState: {
        readonly subTab: "detail" | "world" | "table";
        readonly minStage: string;
        readonly onlyPbChokes: boolean;
      };
    }
  | {
      readonly kind: "target_splits";
      readonly categoryId: string;
      readonly report: TargetSplitsReport;
    };

export interface ExportMetadata {
  readonly tab: ExportTab;
  readonly categoryId: string;
  readonly categoryLabel: string;
  readonly playerName: string;
  readonly currentPbLabel: string | null;
  readonly rangeLabel: string;
  readonly detailLabel: string;
  readonly rangeFilter: ActiveRangeFilter;
  readonly exportedAt: Date;
}

export interface EmbeddedExportPayload {
  readonly schemaVersion: 1;
  readonly app: "mcsr-analytics";
  readonly exportedAt: string;
  readonly exportedAtJst: string;
  readonly anonymous: boolean;
  readonly tab: ExportTab;
  readonly category: {
    readonly id: string;
    readonly label: string;
  };
  readonly playerName: string | null;
  readonly currentPbLabel: string | null;
  readonly rangeLabel: string;
  readonly detailLabel: string;
  readonly rangeFilter: ActiveRangeFilter;
  readonly data: ExportViewData | null;
}

export const EXPORT_TAB_LABELS: Readonly<Record<ExportTab, string>> = {
  activity: "アクティビティ",
  run_reach: "ラン到達度",
  target_splits: "目標スプリット",
};
