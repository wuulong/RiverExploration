# -*- coding: utf-8 -*-
"""
WRA-Civ 水文終端瞄準鏡 (Scope TUI)
遵循 tui-scope-architect 黃金結構：
- tty.setraw() 僅包住單次 read_key()
- 事件驅動 + dirty 旗標，無閃爍重繪
- 底部快捷鍵列使用 rich.text.Text 避免 markup 吃字
- 支援 --tab <1..6> --snapshot 靜態渲染驗證
"""

import json
import os
import re
import subprocess
import sys
import termios
import tty
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from rich.console import Console
from rich.layout import Layout
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .exporters import format_authority_links, generate_profile_ascii
from .registry import load_registry
from .topology import lint_topology, trace_topology

TAB_NAMES = {
    1: "全景水脈清單",
    2: "流域聚合排行",
    3: "拓樸異常雷達",
    4: "親緣履歷透視",
    5: "Plugin 外掛透視",
    6: "3D剖面與外鏈",
}

SCOPE_FILTERS = ["all", "official", "civilian"]
SCOPE_LABELS = {"all": "全部", "official": "官方", "civilian": "民間"}

SORT_MODES = ["code", "order", "elev"]
SORT_LABELS = {"code": "代碼", "order": "河階", "elev": "高程"}

PLUGIN_NAMESPACES = ["all", "gis", "elevation", "culture", "pois", "gov_db", "local_probe"]


def read_key() -> str:
    """單次 RAW 模式讀取按鍵，支援方向鍵與 PgUp/PgDn 轉譯。"""
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            if seq == "[A":
                return "k"
            elif seq == "[B":
                return "j"
            elif seq == "[C":
                return "l"
            elif seq == "[D":
                return "h"
            elif seq == "[5":
                sys.stdin.read(1)
                return "H"
            elif seq == "[6":
                sys.stdin.read(1)
                return "L"
            return "\x1b"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _prompt_search(console: Console, current: str) -> str:
    """在標準終端模式下讀取搜尋關鍵字。"""
    console.print(f"\n[bold cyan]搜尋水脈[/bold cyan] (目前: '{current}'，直接 Enter 清除): ", end="")
    try:
        val = input().strip()
        return val
    except (EOFError, KeyboardInterrupt):
        return current


def _safe_elev(rec: Dict[str, Any]) -> Optional[float]:
    val = rec.get("elevation_m")
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _has_gis(rec: Dict[str, Any]) -> bool:
    plugins = rec.get("plugins") or {}
    gis = plugins.get("gis") or {}
    return bool(gis.get("lat") or gis.get("lon") or rec.get("mouth_lat") or rec.get("mouth_lon"))


def _apply_filters_and_sort(
    records: List[Dict[str, Any]],
    search_query: str,
    scope_idx: int,
    sort_idx: int,
) -> List[Dict[str, Any]]:
    scope = SCOPE_FILTERS[scope_idx]
    q = search_query.lower()
    filtered = []
    for r in records:
        if scope == "official" and r.get("is_civilian"):
            continue
        if scope == "civilian" and not r.get("is_civilian"):
            continue
        if q:
            haystack = f"{r.get('river_code', '')} {r.get('river_name', '')} {r.get('basin_name', '')}".lower()
            if q not in haystack:
                continue
        filtered.append(r)

    sort_mode = SORT_MODES[sort_idx]
    if sort_mode == "code":
        filtered.sort(key=lambda x: str(x.get("river_code", "")))
    elif sort_mode == "order":
        filtered.sort(key=lambda x: int(x.get("stream_order") or 0), reverse=True)
    elif sort_mode == "elev":
        filtered.sort(key=lambda x: _safe_elev(x) if _safe_elev(x) is not None else -9999.0, reverse=True)
    return filtered


def _build_header(tab: int, total: int, shown: int, search_query: str, scope_idx: int, sort_idx: int) -> Panel:
    tabs_text = Text()
    for idx, name in TAB_NAMES.items():
        if idx == tab:
            tabs_text.append(f" [{idx}] {name} ", style="bold black on cyan")
        else:
            tabs_text.append(f" [{idx}] {name} ", style="dim white")
        tabs_text.append(" ")

    status = Text()
    status.append(f"\n筆數: {shown}/{total}", style="green")
    status.append(f" | 範疇: {SCOPE_LABELS[SCOPE_FILTERS[scope_idx]]}", style="yellow")
    status.append(f" | 排序: {SORT_LABELS[SORT_MODES[sort_idx]]}", style="magenta")
    if search_query:
        status.append(f" | 搜尋: '{search_query}'", style="bold cyan")

    combined = Text.assemble(tabs_text, status)
    return Panel(combined, title="[bold cyan]WRA-Civ 水文終端瞄準鏡 (River Scope TUI)[/bold cyan]", border_style="cyan")


def _build_footer(tab: int) -> Text:
    base = "[1-6] 切頁  [j/k] 移動  [H/L] 翻頁  [/] 搜尋  [s] 排序  [w] 範疇"
    if tab == 4:
        base += "  [Enter/l] 進入支流  [h/u] 退回主幹"
    elif tab == 5:
        base += "  [[/]] 切外掛  [x] 探針選單"
    else:
        base += "  [x] 探針選單"
    base += "  [o] 筆記  [p] 資產  [r] 重載  [q] 退出"
    return Text(base, style="dim")


def _render_tab1(filtered: List[Dict[str, Any]], cursor: int, page_size: int = 18) -> Panel:
    table = Table(expand=True, box=None, header_style="bold cyan")
    table.add_column("代碼", width=12)
    table.add_column("水脈名稱", width=18)
    table.add_column("所屬流域", width=16)
    table.add_column("河階", justify="right", width=6)
    table.add_column("類型", width=6)
    table.add_column("匯流高程(m)", justify="right", width=12)

    if not filtered:
        table.add_row("-", "無符合條件之水脈", "-", "-", "-", "-")
        return Panel(table, title="1. 全景水脈清單", border_style="blue")

    start = (cursor // page_size) * page_size
    end = min(start + page_size, len(filtered))
    for i in range(start, end):
        r = filtered[i]
        elev = _safe_elev(r)
        elev_str = f"{elev:.1f}" if elev is not None else "-"
        typ = "民間" if r.get("is_civilian") else "官方"
        style = "bold black on bright_cyan" if i == cursor else ""
        table.add_row(
            str(r.get("river_code", "")),
            str(r.get("river_name", "")),
            str(r.get("basin_name", "")),
            str(r.get("stream_order", "-")),
            typ,
            elev_str,
            style=style,
        )
    return Panel(table, title=f"1. 全景水脈清單 (顯示 {start + 1}-{end} / {len(filtered)})", border_style="blue")


def _aggregate_basins(records: List[Dict[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
    basins: Dict[str, Dict[str, Any]] = {}
    for r in records:
        b = str(r.get("basin_name") or "未分類")
        if b not in basins:
            basins[b] = {"total": 0, "off": 0, "civ": 0, "elevs": [], "gis": 0}
        basins[b]["total"] += 1
        if r.get("is_civilian"):
            basins[b]["civ"] += 1
        else:
            basins[b]["off"] += 1
        ev = _safe_elev(r)
        if ev is not None:
            basins[b]["elevs"].append(ev)
        if _has_gis(r):
            basins[b]["gis"] += 1
    return sorted(basins.items(), key=lambda kv: kv[1]["total"], reverse=True)


def _render_tab2(records: List[Dict[str, Any]], basin_cursor: int = 0, page_size: int = 18) -> Panel:
    sorted_basins = _aggregate_basins(records)
    table = Table(expand=True, box=None, header_style="bold cyan")
    table.add_column("流域名稱", width=18)
    table.add_column("支流總數", justify="right", width=10)
    table.add_column("官方/民間", justify="right", width=12)
    table.add_column("最高/最低(m)", justify="right", width=16)
    table.add_column("總落差 ΔH", justify="right", width=12)
    table.add_column("GIS覆蓋率", justify="right", width=10)

    if not sorted_basins:
        table.add_row("-", "0", "0 / 0", "-", "-", "0%")
        return Panel(table, title="2. 流域聚合與排行", border_style="blue")

    start = (basin_cursor // page_size) * page_size
    end = min(start + page_size, len(sorted_basins))
    for i in range(start, end):
        b_name, st = sorted_basins[i]
        elevs = st["elevs"]
        if elevs:
            hi, lo = max(elevs), min(elevs)
            hl_str = f"{hi:.0f} / {lo:.0f}"
            dh_str = f"{hi - lo:.0f} m"
        else:
            hl_str, dh_str = "-", "-"
        gis_pct = f"{(st['gis'] / st['total'] * 100):.0f}%" if st["total"] else "0%"
        style = "bold black on bright_cyan" if i == basin_cursor else ""
        table.add_row(
            b_name,
            str(st["total"]),
            f"{st['off']} / {st['civ']}",
            hl_str,
            dh_str,
            gis_pct,
            style=style,
        )
    return Panel(table, title=f"2. 流域聚合與排行 (顯示 {start + 1}-{end} / {len(sorted_basins)})", border_style="blue")


def _render_tab3(records: List[Dict[str, Any]]) -> Panel:
    lint_res = lint_topology(records)
    orphans = lint_res.get("orphan_nodes", [])
    gravity = lint_res.get("gravity_anomalies", [])
    no_elev = [r for r in records if _safe_elev(r) is None]
    no_gis = [r for r in records if not _has_gis(r)]

    lines = [
        f"[bold]拓樸檢核摘要[/bold]：總節點 {len(records)} | 孤兒節點 [red]{len(orphans)}[/red] | 重力守恆疑慮 [yellow]{len(gravity)}[/yellow] | 缺高程 [cyan]{len(no_elev)}[/cyan] | 缺 GIS [magenta]{len(no_gis)}[/magenta]",
        "",
        "[bold red]▶ 孤兒節點 (前 5 筆)：[/bold red]",
    ]
    for item in orphans[:5]:
        lines.append(f"  • {item}")
    if not orphans:
        lines.append("  • 無孤兒節點 ✓")

    lines.append("\n[bold yellow]▶ 重力守恆疑慮 (前 5 筆)：[/bold yellow]")
    for item in gravity[:5]:
        lines.append(f"  • {item}")
    if not gravity:
        lines.append("  • 無重力守恆疑慮 ✓")

    lines.append("\n[bold cyan]▶ 缺高程待補齊水脈 (前 5 筆)：[/bold cyan]")
    for r in no_elev[:5]:
        lines.append(f"  • {r.get('river_code')} {r.get('river_name')} ({r.get('basin_name')})")

    return Panel("\n".join(lines), title="3. 拓樸品質與異常雷達", border_style="blue")


def _get_tributaries(records: List[Dict[str, Any]], code: str) -> List[Dict[str, Any]]:
    return sorted(
        [r for r in records if str(r.get("parent_code", "")) == code],
        key=lambda x: str(x.get("river_code", "")),
    )


def _render_tab4(
    records: List[Dict[str, Any]],
    selected: Optional[Dict[str, Any]],
    tree_code: Optional[str] = None,
    tree_cursor: int = 0,
) -> Panel:
    by_code = {str(r.get("river_code", "")): r for r in records}
    focus_code = tree_code or (str(selected.get("river_code", "")) if selected else "")
    focus = by_code.get(focus_code)
    if not focus:
        return Panel("請先在分頁 1 選擇一條水脈。", title="4. 水系樹狀瀏覽與親緣透視", border_style="blue")

    p_code = str(focus.get("parent_code") or "0")
    parent = by_code.get(p_code)
    parent_str = f"{p_code} {parent.get('river_name', '')}" if parent else "(出海口 / 頂層主幹)"

    tribs = _get_tributaries(records, focus_code)
    attr = focus.get("attribute_json") or {}
    if isinstance(attr, str):
        try:
            attr = json.loads(attr)
        except Exception:
            attr = {}

    lines = [
        f"[bold cyan]目前焦點[/bold cyan]：{focus_code} {focus.get('river_name')} ({focus.get('basin_name')})  |  狀態: {attr.get('code_status', 'active')}",
        f"[bold yellow]匯入主幹 (h/u 退回)[/bold yellow]：{parent_str}",
        "",
        f"[bold green]直接支流清單 (共 {len(tribs)} 條，j/k 選擇，Enter/l 進入)：[/bold green]",
    ]
    if not tribs:
        lines.append("  (已達源頭，無更細支流)")
    else:
        start = (tree_cursor // 12) * 12
        end = min(start + 12, len(tribs))
        for i in range(start, end):
            t = tribs[i]
            sub_cnt = len(_get_tributaries(records, str(t.get("river_code", ""))))
            prefix = "▶ " if i == tree_cursor else "  "
            tag = f" (+{sub_cnt} 支流)" if sub_cnt else ""
            row_txt = f"{prefix}├─ {t.get('river_code')} {t.get('river_name')} [河階:{t.get('stream_order', '-')}] {tag}"
            if i == tree_cursor:
                lines.append(f"[bold black on bright_cyan]{row_txt}[/bold black on bright_cyan]")
            else:
                lines.append(row_txt)

    return Panel("\n".join(lines), title="4. 水系樹狀瀏覽與親緣透視 (Tree Explorer)", border_style="blue")


def _render_tab5(selected: Optional[Dict[str, Any]], plugin_idx: int) -> Panel:
    ns = PLUGIN_NAMESPACES[plugin_idx]
    if not selected:
        return Panel("請先在分頁 1 選擇一條水脈。", title=f"5. Plugin 外掛深度透視 [{ns}]", border_style="blue")

    plugins = selected.get("plugins") or {}
    lines = [
        f"[bold cyan]目標水脈[/bold cyan]：{selected.get('river_code')} {selected.get('river_name')}",
        f"[bold yellow]外掛命名空間[/bold yellow]：{ns}  (可用 w 或 [ / ] 切換)",
        "",
    ]

    if ns == "all":
        if not plugins:
            lines.append("(此水脈尚無任何 plugins.* 資料，可使用 river_cli hydrate 注入)")
        else:
            for k, v in plugins.items():
                lines.append(f"[bold green]▶ plugins.{k}[/bold green]")
                lines.append(json.dumps(v, ensure_ascii=False, indent=2)[:400])
    else:
        data = plugins.get(ns)
        if data is None:
            lines.append(f"(plugins.{ns} 目前無資料)")
        else:
            lines.append(f"[bold green]▶ plugins.{ns}[/bold green]")
            lines.append(json.dumps(data, ensure_ascii=False, indent=2))

    return Panel("\n".join(lines), title=f"5. Plugin 外掛深度透視 [{ns}]", border_style="blue")


def _render_tab6(records: List[Dict[str, Any]], selected: Optional[Dict[str, Any]]) -> Panel:
    if not selected:
        return Panel("請先在分頁 1 選擇一條水脈。", title="6. 3D 剖面與權威外鏈", border_style="blue")

    code = str(selected.get("river_code", ""))
    profile_str = generate_profile_ascii(records, code)
    links_str = format_authority_links(selected)
    content = f"[bold cyan]3D 海拔縱剖面降落圖[/bold cyan]\n{profile_str}\n\n[bold cyan]權威外鏈面板[/bold cyan]\n{links_str}"
    return Panel(content, title="6. 3D 剖面與權威外鏈", border_style="blue")


def _render_view(
    console: Console,
    records: List[Dict[str, Any]],
    filtered: List[Dict[str, Any]],
    tab: int,
    cursor: int,
    search_query: str,
    scope_idx: int,
    sort_idx: int,
    plugin_idx: int,
    basin_cursor: int = 0,
    tree_code: Optional[str] = None,
    tree_cursor: int = 0,
    snapshot: bool = False,
) -> None:
    if not snapshot:
        console.clear()
    selected = filtered[cursor] if (filtered and 0 <= cursor < len(filtered)) else None

    header = _build_header(tab, len(records), len(filtered), search_query, scope_idx, sort_idx)
    if tab == 1:
        body = _render_tab1(filtered, cursor)
    elif tab == 2:
        body = _render_tab2(records, basin_cursor)
    elif tab == 3:
        body = _render_tab3(records)
    elif tab == 4:
        body = _render_tab4(records, selected, tree_code, tree_cursor)
    elif tab == 5:
        body = _render_tab5(selected, plugin_idx)
    else:
        body = _render_tab6(records, selected)

    footer = _build_footer(tab)
    console.print(header)
    console.print(body)
    console.print(footer)


def _open_note(console: Console, selected: Optional[Dict[str, Any]]) -> None:
    """協議 A：暫停 TUI 並喚醒編輯器編輯水脈筆記。"""
    if not selected:
        return
    code = re.sub(r"[^A-Za-z0-9_\-]", "_", str(selected.get("river_code", "unknown")))
    notes_dir = Path("data/river_notes")
    notes_dir.mkdir(parents=True, exist_ok=True)
    note_path = notes_dir / f"{code}.md"
    if not note_path.exists():
        note_path.write_text(f"# {code} {selected.get('river_name', '')}\n\n- 流域：{selected.get('basin_name', '')}\n\n## 探索筆記\n", encoding="utf-8")
    editor = os.environ.get("EDITOR", "nvim")
    console.clear()
    subprocess.run([editor, str(note_path)])


def _open_asset(selected: Optional[Dict[str, Any]]) -> None:
    """協議 B：背景非阻塞開啟外部資產或網頁。"""
    if not selected:
        return
    name = str(selected.get("river_name", ""))
    url = f"https://www.openstreetmap.org/search?query={name}"
    subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _get_probe_commands(selected: Dict[str, Any]) -> List[Dict[str, str]]:
    """建立即時外部探針命令選單。"""
    code = str(selected.get("river_code", ""))
    name = str(selected.get("river_name", ""))
    py = sys.executable
    cli = str(Path(__file__).resolve().parent.parent / "river_cli.py")
    return [
        {
            "id": "river_trace",
            "namespace": "local_probe",
            "source": "river_cli (本機水文拓樸)",
            "label": f"本機拓樸追溯 (river_cli trace {code})",
            "cmd": f"{py} {cli} trace {code}",
        },
        {
            "id": "river_links",
            "namespace": "local_probe",
            "source": "river_cli (本機權威外鏈)",
            "label": f"本機權威外鏈 (river_cli links {code})",
            "cmd": f"{py} {cli} links {code}",
        },
        {
            "id": "moea_e40",
            "namespace": "gov_db",
            "source": "tw-moea-db (經濟部水利署)",
            "label": f"經濟部水利署 tw-moea-db (search {name})",
            "cmd": f"{py} events-2026Q4/moea-db-in/tw-moea-db/scripts/moea_cli.py search {name}",
        },
        {
            "id": "gov_g30",
            "namespace": "gov_db",
            "source": "tw-gov-db (政府開放資料)",
            "label": f"政府開放資料 tw-gov-db (search {name})",
            "cmd": f"{py} events-2026Q3/gov-db-in/tw-gov-db/src/modules/g30_hydrology_indexer/g30_cli.py search {name}",
        },
    ]


def _run_probe_menu(console: Console, selected: Optional[Dict[str, Any]]) -> Optional[str]:
    """顯示命令選單，j/k 選擇後 Enter 執行並依來源寫入對應 plugins 命名空間。"""
    if not selected:
        return None
    cmds = _get_probe_commands(selected)
    idx = 0
    while True:
        console.clear()
        lines = [f"[bold cyan]目標水脈[/bold cyan]：{selected.get('river_code')} {selected.get('river_name')}\n"]
        for i, c in enumerate(cmds):
            prefix = "▶ " if i == idx else "  "
            row = f"{prefix}{c['label']}"
            if i == idx:
                lines.append(f"[bold black on bright_cyan]{row}[/bold black on bright_cyan]")
            else:
                lines.append(row)
        console.print(Panel("\n".join(lines), title="即時探針命令選單 (Command Palette)", border_style="yellow"))
        console.print(Text("[j/k] 選擇  [Enter] 執行  [q/Esc] 取消", style="dim"))

        ch = read_key()
        if ch in ("q", "\x1b", "\x03"):
            return None
        elif ch == "j" and idx < len(cmds) - 1:
            idx += 1
        elif ch == "k" and idx > 0:
            idx -= 1
        elif ch in ("\r", "\n"):
            chosen = cmds[idx]
            console.print(f"\n[yellow]執行中：{chosen['cmd']}[/yellow]")
            try:
                res = subprocess.run(chosen["cmd"].split(), capture_output=True, text=True, timeout=15)
                raw_out = res.stdout.strip() or res.stderr.strip() or "(無輸出)"
                output = re.sub(r"\x1b\[[0-9;]*m", "", raw_out)
            except Exception as exc:
                output = f"執行失敗：{exc}"
            ns = chosen["namespace"]
            plugins = selected.setdefault("plugins", {})
            plugins[ns] = {
                "source": chosen["source"],
                "probe": chosen["id"],
                "command": chosen["cmd"],
                "output": output,
            }
            return ns


def run_scope_tui(
    registry_path: str,
    initial_tab: int = 1,
    snapshot: bool = False,
) -> None:
    """啟動 River Scope TUI 主迴圈或輸出靜態快照。"""
    console = Console()
    records = load_registry(registry_path)
    tab = max(1, min(6, initial_tab))
    cursor = 0
    basin_cursor = 0
    tree_code: Optional[str] = None
    tree_cursor = 0
    search_query = ""
    scope_idx = 0
    sort_idx = 0
    plugin_idx = 0

    filtered = _apply_filters_and_sort(records, search_query, scope_idx, sort_idx)
    basin_count = len(_aggregate_basins(records))
    by_code = {str(r.get("river_code", "")): r for r in records}

    if snapshot:
        _render_view(console, records, filtered, tab, cursor, search_query, scope_idx, sort_idx, plugin_idx, basin_cursor, tree_code, tree_cursor, snapshot=True)
        return

    dirty = True
    try:
        while True:
            if dirty:
                filtered = _apply_filters_and_sort(records, search_query, scope_idx, sort_idx)
                if filtered:
                    cursor = max(0, min(cursor, len(filtered) - 1))
                else:
                    cursor = 0
                if basin_count:
                    basin_cursor = max(0, min(basin_cursor, basin_count - 1))
                else:
                    basin_cursor = 0
                if tab == 4 and not tree_code and filtered:
                    tree_code = str(filtered[cursor].get("river_code", ""))
                    tree_cursor = 0
                _render_view(console, records, filtered, tab, cursor, search_query, scope_idx, sort_idx, plugin_idx, basin_cursor, tree_code, tree_cursor)
                dirty = False

            ch = read_key()
            if ch in ("q", "\x03"):
                break
            elif ch in ("1", "2", "3", "4", "5", "6"):
                new_tab = int(ch)
                if new_tab == 4 and tab != 4 and filtered:
                    tree_code = str(filtered[cursor].get("river_code", ""))
                    tree_cursor = 0
                tab, dirty = new_tab, True
            elif ch == "j":
                if tab == 2:
                    if basin_count and basin_cursor < basin_count - 1:
                        basin_cursor += 1
                        dirty = True
                elif tab == 4 and tree_code:
                    tribs = _get_tributaries(records, tree_code)
                    if tribs and tree_cursor < len(tribs) - 1:
                        tree_cursor += 1
                        dirty = True
                elif filtered and cursor < len(filtered) - 1:
                    cursor += 1
                    dirty = True
            elif ch == "k":
                if tab == 2:
                    if basin_count and basin_cursor > 0:
                        basin_cursor -= 1
                        dirty = True
                elif tab == 4 and tree_code:
                    if tree_cursor > 0:
                        tree_cursor -= 1
                        dirty = True
                elif filtered and cursor > 0:
                    cursor -= 1
                    dirty = True
            elif ch in ("\r", "\n", "l"):
                if tab == 4 and tree_code:
                    tribs = _get_tributaries(records, tree_code)
                    if tribs and 0 <= tree_cursor < len(tribs):
                        tree_code = str(tribs[tree_cursor].get("river_code", ""))
                        tree_cursor = 0
                        dirty = True
            elif ch in ("h", "u"):
                if tab == 4 and tree_code and tree_code in by_code:
                    p_code = str(by_code[tree_code].get("parent_code") or "0")
                    if p_code in by_code:
                        tree_code = p_code
                        tree_cursor = 0
                        dirty = True
            elif ch == "H":
                if tab == 2:
                    basin_cursor = max(0, basin_cursor - 18)
                else:
                    cursor = max(0, cursor - 18)
                dirty = True
            elif ch == "L":
                if tab == 2:
                    if basin_count:
                        basin_cursor = min(basin_count - 1, basin_cursor + 18)
                elif filtered:
                    cursor = min(len(filtered) - 1, cursor + 18)
                dirty = True
            elif ch == "/":
                search_query = _prompt_search(console, search_query)
                cursor, dirty = 0, True
            elif ch == "s":
                sort_idx = (sort_idx + 1) % len(SORT_MODES)
                cursor, dirty = 0, True
            elif ch == "w":
                if tab == 5:
                    plugin_idx = (plugin_idx + 1) % len(PLUGIN_NAMESPACES)
                else:
                    scope_idx = (scope_idx + 1) % len(SCOPE_FILTERS)
                    cursor = 0
                dirty = True
            elif ch == "[":
                if tab == 5:
                    plugin_idx = (plugin_idx - 1) % len(PLUGIN_NAMESPACES)
                    dirty = True
            elif ch == "]":
                if tab == 5:
                    plugin_idx = (plugin_idx + 1) % len(PLUGIN_NAMESPACES)
                    dirty = True
            elif ch == "o":
                selected = filtered[cursor] if filtered else None
                _open_note(console, selected)
                dirty = True
            elif ch == "p":
                selected = filtered[cursor] if filtered else None
                _open_asset(selected)
            elif ch in ("x", "f"):
                selected = filtered[cursor] if filtered else None
                ns = _run_probe_menu(console, selected)
                if ns and ns in PLUGIN_NAMESPACES:
                    tab = 5
                    plugin_idx = PLUGIN_NAMESPACES.index(ns)
                dirty = True
            elif ch == "r":
                records = load_registry(registry_path)
                search_query, cursor, dirty = "", 0, True
    finally:
        console.clear()
