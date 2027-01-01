export type RunType = "random_seed" | "set_seed" | "any";
export type HardcoreFilter = "exclude" | "only" | "any";
export type RecordsFilterMode =
  | "log_matched"
  | "log_matched_with_legacy"
  | "prefix_only";
export type Granularity = "daily" | "weekly" | "monthly";

export interface PathStatus {
  path: string | null;
  exists: boolean;
  file_count?: number;
}

export interface CategoryPaths {
  instance_dir: PathStatus;
  logs_dir: PathStatus;
  saves_dir: PathStatus;
  hermes_dir: PathStatus;
  pb_archive_dir: PathStatus;
}

export interface CategorySyncState {
  last_synced_at: string | null;
  total_worlds: number;
  max_log_wid: number;
  atum_attempts: number;
  log_files_count: number;
  hermes_files_count: number;
  pb_count: number;
}

export interface CategoryInput {
  id: string;
  label: string;
  color: string;
  instance_dir: string;
  pb_archive_dir: string | null;
  world_prefix: string;
  uses_seedqueue: boolean;
  run_type: RunType;
  mc_version: string | null;
  hardcore_filter: HardcoreFilter;
  records_filter_mode: RecordsFilterMode;
  legacy_before_date: string | null;
  keep_overworld_runs: boolean;
}

export interface Category extends CategoryInput {
  paths: CategoryPaths;
  sync_state: CategorySyncState;
}

export interface ActivityPbMarker {
  time_str: string;
  time_label: string;
  time_sec: number;
  world_num: number | null;
  dir_name: string;
}

export interface ActivityPbRecord extends ActivityPbMarker {
  date: string;
  in_log_range: boolean;
}

export interface ActivityRecord {
  date: string;
  label: string;
  weekday?: number;
  start_date?: string;
  end_date?: string;
  active_days?: number;
  resets: number;
  complemented: number;
  played: number;
  sessions: number;
  min_num: number | null;
  max_num: number | null;
  cumulative: number;
  pbs: ActivityPbMarker[];
}

export interface ActivitySummary {
  total_resets: number;
  total_played: number;
  play_rate_pct: number;
  active_days: number;
  calendar_days: number;
  start_date: string | null;
  end_date: string | null;
  avg_active_day: number;
  avg_calendar_day: number;
  median_active_day: number;
  max_resets: number;
  max_date: string | null;
  hermes_complemented: number;
  pb_total_count: number;
  pb_in_range_count: number;
  current_pb: ActivityPbRecord | null;
  last_synced_at: string | null;
  log_files_count: number;
  hermes_files_count: number;
  generated_at: string;
}

export interface ActivityReport {
  category_id: string;
  category_label: string;
  granularity: Granularity;
  summary: ActivitySummary;
  records: ActivityRecord[];
  pbs: ActivityPbRecord[];
}

export interface SyncCategoryResult {
  category_id: string;
  label: string;
  elapsed_sec: number;
  synced_at: string;
}

export interface SyncResponse {
  elapsed_sec: number;
  full_rescan: boolean;
  global_records: {
    total_files: number;
    parsed_files: number;
    skipped_files: number;
    error_files?: number;
    elapsed_sec: number;
  };
  categories: SyncCategoryResult[];
}

export interface StageMeta {
  key: string;
  label: string;
  short: string;
  color: string;
}

export interface ReachStatItem {
  key: string;
  label: string;
  short: string;
  color: string;
  count: number;
  pct_of_worlds: number;
  pct_of_nether: number | null;
}

export interface RunItem {
  world_num: number;
  world_name: string;
  date: string;
  date_only: string;
  epoch_ms: number;
  duration_sec: number;
  splits: Record<string, number>;
  furthest: string;
  status: "clear" | "death" | "reset";
  outcome_short: string;
  death_msg: string | null;
  deaths: number;
  rods_collected: number;
  is_pb: boolean;
  source: string;
}

export interface RunsReport {
  category_id: string;
  category_label: string;
  keep_overworld_runs: boolean;
  total_worlds: number;
  total_runs: number;
  filtered_runs: number;
  last_synced_at: string | null;
  stages: StageMeta[];
  reach_stats: ReachStatItem[];
  pbs: RunItem[];
  runs: RunItem[];
}
