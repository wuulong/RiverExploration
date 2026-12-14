# 規格書：river_scope (WRA-Civ 水文終端瞄準鏡 Scope TUI)

* **規格版本**：v1.0
* **對應 CLI**：`events/AIBooks/RiverExploration/scripts/river_cli.py scope`
* **核心模組**：`events/AIBooks/RiverExploration/scripts/wra_river/scope_tui.py`
* **遵循規範**：`tui-scope-architect`（6-Tab 彈性分頁典範、Keyboard-First、防錯位黃金結構）與 CGS v2.4

---

## 1. 設計目標與依賴原則

1. **零滑鼠、鍵盤優先**：所有分頁切換、清單導航、搜尋、排序、外掛切換與外部資產開啟均透過單鍵完成。
2. **極簡原生依賴**：僅使用 Python 標準函式庫（`termios`, `tty`, `subprocess`, `json`, `os`, `sys`）與 `rich`（`Console`, `Layout`, `Table`, `Panel`, `Text`）。
3. **跨系統解耦**：預設純讀取 `taiwan_river_topology_registry.jsonl`（或 `-i -` 管道輸入）；若本地存在 `tw-gov-db`（`g30_cli.py`）或 `tw-moea-db`（`moea_cli.py`），可作為可選外部增強探針，不強制依賴。
4. **靜態快照支援**：必須支援 `--tab <1..6> --snapshot` 模式，輸出 Rich 靜態渲染畫面後直接退出，供 CI/CD 與自動化驗證使用。

---

## 2. 六大分頁架構 (`1` ~ `6` 秒切)

| 按鍵 | 分頁名稱 | 核心內容與欄位定義 |
| :---: | :--- | :--- |
| `1` | **全景水脈清單** | 顯示全台 1,380 筆水脈：`river_code`、`river_name`、`basin_name`、`stream_order`、官方/民間標記 (`is_civilian`)、匯流點高程 (`m`)。支援 `/` 搜尋、`w` 切換（全部 / 官方 / 民間）、`s` 排序。 |
| `2` | **流域聚合與排行** | 依 `basin_name` 聚合顯示：支流總數、官方/民間比例、最高/最低海拔、總落差 $\Delta H$、GIS 覆蓋率。 |
| `3` | **拓樸品質與異常雷達** | 即時執行 `lint_topology()`，列出孤兒節點、重力守恆疑慮、以及缺高程或缺 GIS 座標的待補齊水脈。 |
| `4` | **水脈親緣與履歷透視** | 針對選定水脈，顯示上下游親緣鏈（`trace_topology`）與 `attribute_json` 治理履歷（`code_status`、`deprecated_codes`、`merged_draft_codes`、`aliases`、縣市歸屬推導）。 |
| `5` | **Plugin 外掛深度透視** | 專門展開選定水脈的 `plugins.*`（`gis`、`elevation`、`culture`、`pois`、`gov_db` 及 `hydrate` 自訂外掛）。支援 `w` 與 `[` / `]` 快速切換外掛命名空間。 |
| `6` | **3D 剖面與權威外鏈** | 顯示選定水脈所屬水系的 3D 海拔 ASCII 剖面降落圖（`generate_profile_ascii`），以及 Wikidata、Wikipedia、OSM、WalkGIS 權威外鏈面板。 |

---

## 3. 標準快捷鍵規範

| 鍵位 | 動作 | 行為說明 |
| :---: | :--- | :--- |
| `1` ~ `6` | 分頁秒切 | 切換至對應分頁，頂部標籤即時高亮 |
| `j` / `k` (或 `↓` / `↑`) | 清單導航 | 移動選中水脈游標 |
| `H` / `L` | 批次翻頁 | 向上 / 向下翻頁 |
| `/` | 即時搜尋 | 輸入關鍵字篩選水脈（`Esc` 或空白 Enter 清除） |
| `s` | 排序輪播 | 依代碼 ➔ 河階 ➔ 高程循環排序 |
| `w` | 範疇切換 | Tab 1：全部/官方/民間；Tab 5：全部外掛/`gis`/`elevation`/`culture`/`pois`/`gov_db` |
| `[` / `]` | 外掛快切 | 在 Tab 5 中前後切換單一外掛命名空間 |
| `o` | 沉浸筆記 (協議 A) | 暫停 TUI，喚醒 `$EDITOR`（預設 `nvim`）開啟對應水脈筆記，離開後乾淨重繪 |
| `p` | 開啟資產 (協議 B) | 背景非阻塞開啟該水脈之 OSM / Wikipedia 網頁或 `data/river_tree/` 目錄 |
| `r` | 資料重載 | 重新載入註冊表並清除搜尋 |
| `q` / `Ctrl+C` | 乾淨退出 | 還原終端游標與設定 |
