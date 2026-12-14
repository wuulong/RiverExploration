# RiverExploration Scripts (`WRA-Civ` 水文工具鏈)

本目錄包含台灣水文拓樸與流域探索之核心命令列工具 `river_cli.py` 與模組化套件 `wra_river/`。

---

## 📋 Script 與手冊總索引 (Index)

| 腳本檔案 | 說明 | 對應手冊 |
| :--- | :--- | :--- |
| `river_cli.py` | WRA-Civ 主 CLI 入口（含 `scope` 6-Tab TUI、`trace`、`slice`、`hydrate`、`lint`） | [manuals/river_cli.md](manuals/river_cli.md) |
| `river_topology_importer.py` | 台灣水文拓樸資料匯入與建庫工具 | [manuals/river_topology_importer.md](manuals/river_topology_importer.md) |
| `audit_and_repair_river_cache.py` | 水脈快取稽核與自動修復腳本 | [manuals/audit_and_repair_river_cache.md](manuals/audit_and_repair_river_cache.md) |
| `batch_extract_confluence_atlas.py` | 批次萃取匯流點圖集資訊 | [manuals/batch_extract_confluence_atlas.md](manuals/batch_extract_confluence_atlas.md) |
| `batch_import_taiwan_rivers.py` | 批次匯入台灣河川資料 | [manuals/batch_import_taiwan_rivers.md](manuals/batch_import_taiwan_rivers.md) |
| `elevation_hydrator.py` | 匯流點高程資料注入器 | [manuals/elevation_hydrator.md](manuals/elevation_hydrator.md) |
| `import_all_cached_rivers.py` | 匯入所有已快取之河川資料 | [manuals/import_all_cached_rivers.md](manuals/import_all_cached_rivers.md) |
| `clean_and_merge_duplicate_rivers.py` | 清理與合併重複水脈代碼 | - |
| `convert_topology_to_jsonl.py` | 拓樸資料轉檔為 JSONL 註冊表 | - |
| `extract_confluence_coords.py` | 萃取匯流點空間座標 | - |

---

## 📁 核心套件結構 (`wra_river/`)

```text
scripts/
├── river_cli.py            # 主 CLI 入口 (CGS v2.4 Pipeline-Native)
├── manuals/
│   └── river_cli.md        # CLI 詳細使用手冊
└── wra_river/              # 核心水文函式庫
    ├── __init__.py         # 套件公開介面
    ├── registry.py         # 註冊表載入與過濾 (load_registry, filter_records)
    ├── topology.py         # 拓樸演算法 (trace, compute_lca, slice, stats, lint)
    ├── exporters.py        # 多格式轉譯 (Tree, GeoJSON, KML, Mermaid, 3D 剖面, 外鏈)
    ├── operations.py       # 外部情資注入 (hydrate) 與實體目錄樹建構 (export-dirs)
    └── scope_tui.py        # 6 分頁互動式終端瞄準鏡 (Scope TUI)
```

---

## 🚀 核心 CLI：`river_cli.py`

### 1. 互動式終端瞄準鏡 (`scope`)
```bash
python scripts/river_cli.py scope [--tab 1..6] [--snapshot]
```
- **`1` 全景水脈清單**：支援 `/` 即時搜尋、`w` 切換（全部/官方/民間）、`s` 排序（代碼/河階/高程）。
- **`2` 流域聚合排行**：依 `basin_name` 聚合 157 個流域，支援 `j`/`k` 移動與 `H`/`L` 翻頁。
- **`3` 拓樸異常雷達**：即時執行 `lint_topology()` 檢查孤兒節點、重力守恆與缺漏欄位。
- **`4` 互動式水系樹狀瀏覽 (Tree Explorer)**：`j`/`k` 選擇支流、`Enter`/`l` 進入支流、`h`/`u` 退回主幹。
- **`5` Plugin 外掛透視**：展開 `plugins.*`（`gis`, `elevation`, `culture`, `pois`, `gov_db`, `local_probe`），支援 `w` 與 `[`/`]` 快切。
- **`6` 3D 剖面與權威外鏈**：顯示 3D 海拔縱剖面 ASCII 圖與 Wikidata/OSM/WalkGIS 外鏈。
- **快捷操作**：
  - `x` / `f`：開啟**即時探針命令選單**（`river_cli trace/links`、`tw-moea-db`、`tw-gov-db`），執行後依來源寫入 `local_probe` 或 `gov_db`。
  - `o`：喚醒 `$EDITOR` 編輯該水脈 Markdown 筆記；`p`：背景開啟 OSM 網頁查詢。

### 2. 管線與查詢子命令
- **`search <query>`**：模糊搜尋水脈。
- **`trace <query>`**：上下游拓樸追溯。
- **`slice <queries...> [--lca]`**：提取最小連通子圖。
- **`stats` / `lint`**：水文拓樸幾何聚合與完整迴路檢核。
- **`hydrate --namespace <ns>`**：從標準輸入注入外部 JSON 情資至 `plugins.<ns>`。
- **`links <query>` / `profile <query>`**：查詢權威外鏈與 3D 海拔縱剖面。
- **`export-dirs [--target-dir DIR]`**：自動匯出 `[縣市]/[代號_溪名]` 實體目錄樹。
