# MCSR Analytics

Minecraft Speedrun (MCSR) のインスタンスログ・SpeedrunIGT レコード・PB アーカイブを統合し、
**Activity（リセット活動量）** と **Run Reach（全ラン到達度 & スプリット）** を一覧・分析できるローカル Web アプリです。

## 構成

- **Backend**: Python (`uv` + FastAPI + SQLite 増分キャッシュ)
- **Frontend**: React + TypeScript (Vite)

## セットアップ

### 1. 設定ファイルの作成

`config.example.toml` をコピーして `config.toml` を作成し、ご自身の環境に合わせてパスとプレイヤー名を編集します。

```powershell
Copy-Item config.example.toml config.toml
```

### 2. Backend 環境構築

```powershell
uv sync
```

### 3. Frontend 環境構築

```powershell
cd frontend
npm install
```
