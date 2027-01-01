# MCSR Analytics

Minecraft Speedrun (MCSR) のインスタンスログ・Hermes・SpeedRunIGT レコード・PB アーカイブを統合し、
**アクティビティ（リセット活動量）** と **ラン到達度（全ラン到達度 & スプリット）** を一覧・分析できるローカル Web アプリです。

## 主な機能

- **アクティビティ分析**:
  - 6列サマリーKPI（総リセット数・実プレイ率・稼働日数・1日平均/中央値・最大リセット日・現在PB）
  - 日別 / 週別 / 月別のリセット推移グラフ（Apache ECharts、ホイール拡縮・ズームスライダー・7日移動平均・PB更新マーカー）
  - PB達成履歴テーブル / 月別サマリーテーブル
- **ラン到達度（Run Reach）分析**:
  - 9段階の到達度サマリー（Total Worlds → Nether → Bastion → Fort → Rod → Blind → SH → End → Clear）
  - PB クイックジャンプ、3ビュー切替（ラン別棒グラフ / ワールド数比例 / 一覧テーブル）
  - クリック可能な全期間ミニマップ、キーボード `← / →` ページ送り、詳細スプリット＆死因ツールチップ
- **SQLite 増分キャッシュ**:
  - 処理済みログ・グローバル `speedrunigt/records` を SQLite に増分キャッシュするため、2回目以降の同期は数秒で完了
- **動的なカテゴリー管理**:
  - `config.toml` または Web UI 上の「管理」モーダルから、任意のカテゴリー（RSG / FSG / HHH / カスタム等）を手動で追加・編集・削除可能

## 技術構成

- **Backend**: Python 3.10+ (`uv` / FastAPI / Pydantic / SQLite)
- **Frontend**: React 19 + TypeScript (Vite / Tailwind CSS v4 / Apache ECharts / Lucide)

## 初回セットアップ

### 1. 設定ファイルの作成

`config.example.toml` をコピーして `config.toml` を作成し、ご自身の環境に合わせてパスとプレイヤー名を編集します（`config.toml` と `data/` は `.gitignore` 対象です）。

```powershell
Copy-Item config.example.toml config.toml
```

### 2. Backend 環境構築 & パス確認

```powershell
uv sync
uv run mcsr-analytics check-config
```

### 3. 初回データ同期

```powershell
uv run mcsr-analytics sync
```

### 4. Frontend ビルド

```powershell
npm install --prefix frontend
npm run build --prefix frontend
```

## 普段の起動方法

### ダブルクリック起動（おすすめ）

リポジトリ直下の **`start.bat`** をダブルクリックすると、ローカルサーバーが起動して既定のブラウザが自動で開きます。
（すでに起動済みの場合は新しいブラウザタブだけを開きます）

起動時に自動同期も走らせたい場合はコマンドラインから `--sync-on-start` を渡せます：

```powershell
.\start.bat --sync-on-start
```

### CLI コマンド一覧

```powershell
# 設定とパス存在確認・DB初期化
uv run mcsr-analytics check-config

# 増分同期（特定カテゴリのみ / フル再スキャンも可能）
uv run mcsr-analytics sync
uv run mcsr-analytics sync --category rsg
uv run mcsr-analytics sync --full

# ローカルWebサーバー起動（--open でブラウザ自動オープン）
uv run mcsr-analytics serve --open
```

## カテゴリーの追加・編集・削除

Web アプリ上部の **「管理」** ボタンから、以下の項目を設定して手動で追加・編集・削除できます（変更は `config.toml` に即座に反映され、削除時は SQLite キャッシュも自動整理されます。元のログやアーカイブファイルは一切変更しません）。

- `instance_dir`（`.minecraft` フォルダ — 「パス確認」ボタンで `logs / saves / hermes` の存在を即時チェック可能）
- `pb_archive_dir`（任意：PBアーカイブフォルダ）
- `world_prefix`（例: `Random Speedrun`, `Set Speedrun`）
- `hardcore_filter`（`exclude` / `only` / `any` — HHH 等のハードコアカテゴリー対応）
- `records_filter_mode`（`log_matched` / `log_matched_with_legacy` / `prefix_only`）
- `uses_seedqueue` / `keep_overworld_runs`

## 開発・テスト

```powershell
# Backend Lint & Test
uv run ruff check backend tests
uv run pytest -v

# Frontend 開発サーバー（HMR、Backend を別ターミナルで起動して併用）
npm run dev --prefix frontend

# Frontend 本番ビルド
npm run build --prefix frontend
```
