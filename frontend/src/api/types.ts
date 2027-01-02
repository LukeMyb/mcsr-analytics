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

export interface DetectedInstanceSettings {
  detected: boolean;
  mc_version?: string | null;
  run_type?: RunType;
  world_prefix?: string;
  hardcore_filter?: HardcoreFilter;
  uses_seedqueue?: boolean | null;
  keep_overworld_runs?: boolean;
  reasons: string[];
}

export interface CategoryPaths {
  instance_dir: PathStatus;
  logs_dir: PathStatus;
  saves_dir: PathStatus;
  hermes_dir: PathStatus;
  pb_archive_dir: PathStatus;
  detected?: DetectedInstanceSettings;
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

export type PbChokeStage = "end_in" | "sh_in";

export type PbChokeEndThresholdSource =
  | "zero_cycle_median"
  | "all_clear_median"
  | "default";

export interface PbChokeThresholds {
  zero_cycle_max_sec: number;
  zero_cycle_count: number;
  all_end_clear_count: number;
  end_threshold_source: PbChokeEndThresholdSource;
  zero_cycle_fallback: boolean;
  end_threshold_sec: number;
  end_threshold_label: string;
  sh_to_end_median_sec: number;
  sh_to_end_count: number;
  sh_to_end_fallback: boolean;
  sh_threshold_sec: number;
  sh_threshold_label: string;
}

export interface RunPbChokeInfo {
  stage: PbChokeStage;
  stage_label: string;
  stage_short: string;
  split_sec: number;
  split_label: string;
  pb_at_time_sec: number | null;
  pb_at_time_label: string | null;
  remaining_sec: number | null;
  remaining_label: string | null;
}

export interface ActivityPbChokeMarker extends RunPbChokeInfo {
  world_num: number;
  duration_sec: number;
  duration_label: string;
  status: "clear" | "death" | "reset";
  outcome_short: string;
  death_msg: string | null;
}

export interface ActivityPbChokeRecord extends ActivityPbChokeMarker {
  world_name: string;
  date: string;
  date_only: string;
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
  estimated?: number;
  played: number;
  sessions: number;
  min_num: number | null;
  max_num: number | null;
  cumulative: number;
  pbs: ActivityPbMarker[];
  chokes?: ActivityPbChokeMarker[];
}

export interface ActivitySummary {
  total_resets: number;
  measured_resets?: number;
  legacy_estimated?: number;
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
  pb_choke_total_count?: number;
  pb_choke_in_range_count?: number;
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
  pb_chokes?: ActivityPbChokeRecord[];
  pb_choke_thresholds?: PbChokeThresholds;
}

export interface HealthResponse {
  status: string;
  version: string;
  syncing: boolean;
  sync_seq: number;
  last_sync_elapsed_sec: number | null;
  last_sync_error: string | null;
  categories_count: number;
}

export interface AppConfigResponse {
  host: string;
  port: number;
  player_name: string;
  global_records_dir: string;
  global_records_exists: boolean;
  db_path: string;
  config_path: string;
}

export interface ExportSaveResponse {
  filename: string;
  date_dir: string;
  relative_path: string;
  saved_path: string;
  size_bytes: number;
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
  is_pb_choke?: boolean;
  pb_choke?: RunPbChokeInfo | null;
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
  pb_chokes?: RunItem[];
  pb_choke_thresholds?: PbChokeThresholds;
  runs: RunItem[];
}

export type PolicyMode = "best-real" | "sweet-98" | "sweet-95" | "bellman-opt";

export type RangeMode = "date" | "count" | "pb";

export interface PbMilestone {
  world_num: number | null;
  date: string;
  time_sec: number;
  time_label: string;
  source: "run" | "archive";
}

export interface ActiveRangeFilter {
  startDate?: string;
  endDate?: string;
  recentRuns?: number;
  minWorldNum?: number;
  maxWorldNum?: number;
}

export interface TargetSplitsRequest {
  target_sec?: number | null;
  start_date?: string | null;
  end_date?: string | null;
  recent_runs?: number | null;
  min_world_num?: number | null;
  max_world_num?: number | null;
  auto_recency?: boolean | null;
  mode?: PolicyMode;
  end_clear_rate?: number | null;
  end_max_sec?: number | null;
  nether_cost_override_sec?: number | null;
  custom_cutoffs?: Record<string, number> | null;
}

export interface TargetSplitMetrics {
  feasible: boolean;
  hours_per_pb: number | null;
  efficiency_pct: number;
  pb_prob_per_nether_pct: number;
  expected_nethers: number | null;
  median_nethers: number | null;
  median_hours: number | null;
  avg_sec_per_nether_attempt: number;
}

export interface TargetSplitRow {
  key: string;
  label: string;
  short: string;
  color: string;
  target_sec: number;
  delta_sec: number;
  optimal_sec: number;
  diff_sec: number;
  custom_sec: number;
}

export interface TargetStageStat {
  from_key: string;
  to_key: string;
  label: string;
  count: number;
  n_eff?: number;
  min_sec: number;
  p25_sec: number;
  median_sec: number;
  mean_sec: number;
  p75_sec: number;
  p_surv: number | null;
  fail_sec: number | null;
}

export interface TargetSplitsReport {
  category_id: string;
  category_label: string;
  feasible: boolean;
  error: string | null;
  warnings: string[];
  current_pb_sec: number | null;
  target_sec: number | null;
  sum_of_best_sec?: number;
  mode: PolicyMode;
  data_summary?: {
    start_date: string | null;
    end_date: string | null;
    log_files_count: number;
    active_hours: number;
    nether_count: number;
    entry_stage?: string;
    entry_stage_label?: string;
    entry_count?: number;
    nph: number;
    empirical_nether_cost_sec: number;
    used_nether_cost_sec: number;
    total_runs_in_range: number;
    auto_recency?: boolean;
    half_life_runs?: number | null;
    effective_n?: number;
    effective_start_date?: string | null;
  };
  optimal_metrics?: TargetSplitMetrics;
  metrics?: TargetSplitMetrics;
  custom_metrics?: TargetSplitMetrics | null;
  splits: TargetSplitRow[];
  stage_stats: TargetStageStat[];
  export_text?: string;
}
