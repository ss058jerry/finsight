#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FinSight AI 財經分析平台 - Streamlit 互動式財經分析網頁 (streamlit_app.py)

架構與設計說明（適合商管與財金系學生閱讀）：
1. 展示層與資料層分離：
   本程式為前端互動介面（Presentation Layer），直接匯入同目錄下既有的 app.py
   資料存取與財務計算模組（Data & Analytics Layer），不重複撰寫 SQL 查詢，
   也不另外啟動 HTTP 伺服器或呼叫 localhost API。
2. 嚴格唯讀原則：
   所有資料庫讀取皆透過 app.py 內的唯讀連線（SQLite URI ?mode=ro 與 PRAGMA query_only = ON）
   存取專案根目錄下的 database/finsight.db，絕不修改資料庫結構或資料內容。
3. 金融分析嚴謹性：
   - 綜合損益表保留證交所「年度累計」原始口徑，避免誤將累計季報當作單季損益。
   - 資產負債表嚴格區分「百分比（負債比率 %）」與「倍數（流動比率 倍）」。
   - 移動平均線（MA5、MA20、MA60、MA120）直接使用 app.py 預先向前多抓 119 筆交易日
     計算完成的結果，不會僅依畫面顯示區間重新計算而產生失真。
   - 價格報酬率明確標示「未含股利、未進行除權息還原」。
   - 缺漏值（None / NaN）一律保留為缺失或顯示「— / 無法計算」，絕不任意補 0。
"""

import calendar
import math
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

# ==============================================================================
# 1. 路徑設定與匯入既有後端模組 (app.py)
# ==============================================================================
# 取得 streamlit_app.py 所在的專案根目錄（相對於程式檔案本身，不使用特定電腦絕對路徑）
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# 匯入既有 app.py 中的資料庫檢查、驗證與核心查詢分析函數（不呼叫 app.main()）
from app import (
    DB_PATH,
    PROJECT_NAME,
    query_company_financials,
    query_report_status,
    query_stock_price_analysis,
    query_stock_price_range,
    validate_stock_id,
    verify_database_structure,
)

# ==============================================================================
# 2. Streamlit 頁面基本配置與樣式設定
# ==============================================================================
st.set_page_config(
    page_title=PROJECT_NAME,
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# 臺股慣用視覺配色常數（紅漲綠跌）
TW_UP_COLOR = "#dc2626"      # 上漲 / 陽線：紅色
TW_DOWN_COLOR = "#16a34a"    # 下跌 / 陰線：綠色
TW_FLAT_COLOR = "#64748b"    # 平盤：中性灰

# 均線顏色對照（對齊既有 index.html 配色）
MA_LINE_CONFIGS = [
    {"key": "ma5", "label": "MA5（5日均線）", "short": "MA5", "color": "#f59e0b", "default": True},
    {"key": "ma20", "label": "MA20（20日均線）", "short": "MA20", "color": "#2563eb", "default": True},
    {"key": "ma60", "label": "MA60（60日均線）", "short": "MA60", "color": "#8b5cf6", "default": False},
    {"key": "ma120", "label": "MA120（120日均線）", "short": "MA120", "color": "#ec4899", "default": False},
]


# ==============================================================================
# 3. 數值與日期格式化輔助函數（防禦缺漏值，不任意補零）
# ==============================================================================
def is_missing(val: Any) -> bool:
    """判斷數值是否為 None、NaN 或無限大。"""
    if val is None or isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        return not math.isfinite(float(val))
    try:
        return pd.isna(val)
    except Exception:
        return False


def fmt_int(val: Any, suffix: str = "") -> str:
    """格式化整數（加上千分位逗號）；若缺漏則回傳 '—'，絕不補 0。"""
    if is_missing(val):
        return "—"
    return f"{round(float(val)):,}{suffix}"


def fmt_float(val: Any, decimals: int = 2, suffix: str = "") -> str:
    """格式化浮點數（指定小數位數與千分位）；若缺漏則回傳 '—'。"""
    if is_missing(val):
        return "—"
    return f"{float(val):,.{decimals}f}{suffix}"


def fmt_pct(val: Any, show_plus: bool = False) -> str:
    """格式化百分比數值；若缺漏或分母為零無法計算，回傳 '無法計算'。"""
    if is_missing(val):
        return "無法計算"
    num = float(val)
    prefix = "+" if (show_plus and num > 0) else ""
    return f"{prefix}{num:.2f}%"


def fmt_multiple(val: Any) -> str:
    """格式化倍數指標（例如流動比率）；若缺漏則回傳 '無法計算'。"""
    if is_missing(val):
        return "無法計算"
    return f"{float(val):.2f} 倍"


def subtract_calendar_months(target_date: date, months: int) -> date:
    """
    實際日曆月數回推（參考既有 index.html 的 subtractCalendarMonths 邏輯）：
    妥善處理月底日期邊界，例如 2025-03-31 往前推 1 個月會自動對齊 2025-02-28，
    不會因為簡單減 30 天而產生日期偏移。
    """
    total_months = (target_date.year * 12 + (target_date.month - 1)) - months
    new_year = total_months // 12
    new_month = (total_months % 12) + 1
    last_day = calendar.monthrange(new_year, new_month)[1]
    new_day = min(target_date.day, last_day)
    return date(new_year, new_month, new_day)


def compute_quick_range_dates(
    range_key: str, earliest_iso: str, latest_iso: str
) -> Tuple[date, date]:
    """
    計算快速區間（1M、3M、6M、1Y、YTD、ALL）的起始與結束日期：
    - 以資料庫該公司最新交易日（latest_iso）為基準往回推算。
    - 若計算出的起始日早於資料庫最早交易日（earliest_iso），自動夾擠至 earliest_iso。
    """
    earliest_dt = datetime.strptime(earliest_iso, "%Y-%m-%d").date()
    latest_dt = datetime.strptime(latest_iso, "%Y-%m-%d").date()

    if range_key == "1M":
        start_dt = subtract_calendar_months(latest_dt, 1)
    elif range_key == "3M":
        start_dt = subtract_calendar_months(latest_dt, 3)
    elif range_key == "6M":
        start_dt = subtract_calendar_months(latest_dt, 6)
    elif range_key == "1Y":
        start_dt = subtract_calendar_months(latest_dt, 12)
    elif range_key == "YTD":
        start_dt = date(latest_dt.year, 1, 1)
    else:  # "ALL"
        start_dt = earliest_dt

    if start_dt < earliest_dt:
        start_dt = earliest_dt
    return start_dt, latest_dt


def format_raw_fields_dataframe(raw_fields: Dict[str, Any]) -> pd.DataFrame:
    """將報表中的原始欄位明細字典轉換為適合閱讀的雙欄 DataFrame。"""
    rows = []
    for k, v in raw_fields.items():
        display_val = "—" if (v is None or str(v).strip() == "") else str(v)
        rows.append({"原始資料庫欄位名稱": str(k), "欄位內容": display_val})
    return pd.DataFrame(rows)


# ==============================================================================
# 4. Session State 初始化與公司資料查詢控制
# ==============================================================================
def init_session_state() -> None:
    """
    初始化 Streamlit session_state：
    將已查詢的股票代號與股價區間狀態保存在 session_state 中，
    確保使用者在切換分頁、調整均線勾選或變更日期時，不會遺失目前查詢的公司。
    """
    if "active_stock_id" not in st.session_state:
        st.session_state["active_stock_id"] = "2330"
    if "stock_input_box" not in st.session_state:
        st.session_state["stock_input_box"] = "2330"
    if "quick_range_key" not in st.session_state:
        st.session_state["quick_range_key"] = "3M"
    if "custom_start_date" not in st.session_state:
        st.session_state["custom_start_date"] = None
    if "custom_end_date" not in st.session_state:
        st.session_state["custom_end_date"] = None
    if "price_range_stock_id" not in st.session_state:
        st.session_state["price_range_stock_id"] = ""


def sync_stock_date_state(stock_id: str, range_info: Dict[str, Any]) -> None:
    """
    當切換到新的股票代號時，根據該公司在資料庫中的實際股價區間，
    重設預設快速區間為 3M，並同步更新起訖日期狀態。
    """
    if not range_info.get("has_data"):
        st.session_state["price_range_stock_id"] = stock_id
        st.session_state["custom_start_date"] = None
        st.session_state["custom_end_date"] = None
        return

    earliest_iso = range_info["earliest_date"]
    latest_iso = range_info["latest_date"]

    # 若尚未為此股票初始化日期區間，套用預設 3M 區間
    if st.session_state["price_range_stock_id"] != stock_id:
        st.session_state["price_range_stock_id"] = stock_id
        st.session_state["quick_range_key"] = "3M"
        start_dt, end_dt = compute_quick_range_dates("3M", earliest_iso, latest_iso)
        st.session_state["custom_start_date"] = start_dt
        st.session_state["custom_end_date"] = end_dt


# ==============================================================================
# 5. 頂部資料庫狀態面板渲染
# ==============================================================================
def render_database_status_section() -> None:
    """
    呼叫 app.py 的 query_report_status() 讀取四張主要報表最新狀態：
    - 綜合損益表 (income_statement)
    - 資產負債表 (balance_sheet)
    - 月營收 (monthly_revenue)
    - 每日股價 (daily_stock_price)
    不進行長期快取，每次重新載入網頁或重新查詢皆即時讀取 SQLite 最新資料。
    """
    status_data = query_report_status()
    reports = status_data.get("reports", [])

    with st.expander("📊 資料庫四種報表最新匯入狀態（唯讀 SQLite 連線）", expanded=True):
        cols = st.columns(4)
        for idx, rep in enumerate(reports):
            with cols[idx % 4]:
                report_name = rep.get("report_name", rep.get("table_name", "未知報表"))
                earliest = rep.get("earliest_period")
                latest = rep.get("latest_period")
                period_str = f"{earliest} ~ {latest}" if (earliest and latest) else "尚無資料"
                row_cnt = fmt_int(rep.get("row_count", 0))
                stock_cnt = fmt_int(rep.get("stock_count", 0))
                imported_at = rep.get("imported_at")
                imported_str = imported_at.replace("T", " ")[:19] if imported_at else "—"
                warning_msg = rep.get("warning")

                with st.container(border=True):
                    st.markdown(f"**{report_name}**")
                    st.caption(
                        f"可用期間：{period_str}  \n"
                        f"資料筆數：{row_cnt} 筆（{stock_cnt} 家公司）  \n"
                        f"匯入時間：{imported_str}"
                    )
                    if warning_msg:
                        st.warning(f"⚠️ {warning_msg}")


# ==============================================================================
# 6. 頁籤一：綜合損益分析
# ==============================================================================
def render_income_statement_tab(stock_id: str, income_section: Dict[str, Any]) -> None:
    """渲染綜合損益表分析頁籤。"""
    if not income_section.get("has_data"):
        st.info(
            f"目前資料庫尚未包含 **{stock_id}** 的綜合損益表資料。"
            "請先執行 `download_income.py` 下載報表並執行 `import_data.py` 匯入資料庫。"
        )
        return

    records: List[Dict[str, Any]] = income_section["records"]
    # 依期間由新到舊排列供下拉選單使用
    reversed_records = list(reversed(records))
    period_labels = [
        f"{r['period']}（民國 {r['roc_year'] or '?'} 年第 {r['quarter']} 季）"
        for r in reversed_records
    ]

    ctrl_col1, ctrl_col2 = st.columns([2, 3])
    with ctrl_col1:
        selected_label = st.selectbox(
            "選擇綜合損益表期間",
            options=period_labels,
            index=0,
            key=f"income_period_{stock_id}",
        )
    selected_idx = period_labels.index(selected_label)
    rec = reversed_records[selected_idx]

    with ctrl_col2:
        st.info(
            f"**財報口徑：{rec['basis_label']}** ｜ **金額單位：{rec['unit']}**  \n"
            "註：臺灣證券交易所一般業綜合損益表為「年度累計」口徑，本系統完整保留原始累計數據，不自行拆算為單季損益。"
        )

    # 第一排 KPI：核心損益金額與 EPS
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("營業收入", fmt_int(rec.get("revenue"), " 仟元"), help=rec["basis_label"])
    m2.metric("營業成本", fmt_int(rec.get("operating_cost"), " 仟元"))
    m3.metric("營業毛利", fmt_int(rec.get("gross_profit"), " 仟元"))
    m4.metric("營業利益", fmt_int(rec.get("operating_income"), " 仟元"))
    m5.metric("稅後淨利", fmt_int(rec.get("net_income"), " 仟元"))
    m6.metric("基本每股盈餘 (EPS)", fmt_float(rec.get("eps"), 2, " 元"), help=rec["basis_label"])

    # 第二排 KPI：三大獲利能力比率（%）
    r1, r2, r3 = st.columns(3)
    r1.metric("毛利率（營業毛利 ÷ 營業收入）", fmt_pct(rec.get("gross_margin_pct")))
    r2.metric("營業利益率（營業利益 ÷ 營業收入）", fmt_pct(rec.get("operating_margin_pct")))
    r3.metric("淨利率（稅後淨利 ÷ 營業收入）", fmt_pct(rec.get("net_margin_pct")))

    # 若有多期資料，繪製歷期綜合損益與獲利能力趨勢圖
    if len(records) > 1:
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        periods_asc = [r["period"] for r in records]

        fig.add_trace(
            go.Bar(
                name="營業收入 (仟元)",
                x=periods_asc,
                y=[r.get("revenue") for r in records],
                marker_color="#3b82f6",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Bar(
                name="營業利益 (仟元)",
                x=periods_asc,
                y=[r.get("operating_income") for r in records],
                marker_color="#10b981",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Bar(
                name="稅後淨利 (仟元)",
                x=periods_asc,
                y=[r.get("net_income") for r in records],
                marker_color="#6366f1",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                name="毛利率 (%)",
                x=periods_asc,
                y=[r.get("gross_margin_pct") for r in records],
                mode="lines+markers",
                line=dict(color="#f59e0b", width=2.5),
            ),
            secondary_y=True,
        )
        fig.add_trace(
            go.Scatter(
                name="淨利率 (%)",
                x=periods_asc,
                y=[r.get("net_margin_pct") for r in records],
                mode="lines+markers",
                line=dict(color="#dc2626", width=2.5),
            ),
            secondary_y=True,
        )

        fig.update_layout(
            title="歷期綜合損益與獲利能力趨勢（原始年度累計口徑）",
            barmode="group",
            hovermode="x unified",
            height=380,
            margin=dict(l=40, r=40, t=55, b=35),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        )
        fig.update_yaxes(title_text="金額（新台幣仟元）", secondary_y=False)
        fig.update_yaxes(title_text="獲利比率（%）", secondary_y=True)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.caption("目前資料庫僅包含 1 期綜合損益表資料，已顯示當期完整損益與獲利能力指標。")

    # 歷期綜合損益彙總表
    st.markdown("#### 歷期綜合損益明細總表（單位：新台幣仟元；EPS 為元）")
    summary_rows = []
    for r in reversed_records:
        summary_rows.append({
            "報表期間": r["period"],
            "損益口徑": r["basis_label"],
            "營業收入": fmt_int(r.get("revenue")),
            "營業成本": fmt_int(r.get("operating_cost")),
            "營業毛利": fmt_int(r.get("gross_profit")),
            "營業利益": fmt_int(r.get("operating_income")),
            "稅後淨利": fmt_int(r.get("net_income")),
            "EPS (元)": fmt_float(r.get("eps"), 2),
            "毛利率": fmt_pct(r.get("gross_margin_pct")),
            "營業利益率": fmt_pct(r.get("operating_margin_pct")),
            "淨利率": fmt_pct(r.get("net_margin_pct")),
        })
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

    # 保留當期原始報表欄位明細
    with st.expander(f"🔍 查看 {rec['period']} 原始資料表欄位明細（raw_fields）", expanded=False):
        raw_fields = rec.get("raw_fields", {})
        if raw_fields:
            st.dataframe(format_raw_fields_dataframe(raw_fields), use_container_width=True, hide_index=True)
        else:
            st.caption("此筆紀錄無額外原始文字欄位。")


# ==============================================================================
# 7. 頁籤二：資產負債分析
# ==============================================================================
def render_balance_sheet_tab(stock_id: str, balance_section: Dict[str, Any]) -> None:
    """渲染資產負債表分析頁籤。"""
    if not balance_section.get("has_data"):
        st.info(
            f"目前資料庫尚未包含 **{stock_id}** 的資產負債表資料。"
            "請先執行 `download_balance.py` 下載報表並執行 `import_data.py` 匯入資料庫。"
        )
        return

    records: List[Dict[str, Any]] = balance_section["records"]
    reversed_records = list(reversed(records))
    period_labels = [
        f"{r['period']}（民國 {r['roc_year'] or '?'} 年第 {r['quarter']} 季）"
        for r in reversed_records
    ]

    ctrl_col1, ctrl_col2 = st.columns([2, 3])
    with ctrl_col1:
        selected_label = st.selectbox(
            "選擇資產負債表期間",
            options=period_labels,
            index=0,
            key=f"balance_period_{stock_id}",
        )
    selected_idx = period_labels.index(selected_label)
    rec = reversed_records[selected_idx]

    with ctrl_col2:
        st.info(
            f"**金額單位：{rec['unit']}（期末時點餘額）**  \n"
            "指標單位說明：**負債比率**以「百分比（%）」表示，**流動比率**以「倍數（倍）」表示。"
        )

    # 第一排 KPI：五大核心資產負債與權益科目
    b1, b2, b3, b4, b5 = st.columns(5)
    b1.metric("流動資產", fmt_int(rec.get("current_assets"), " 仟元"))
    b2.metric("資產總額", fmt_int(rec.get("total_assets"), " 仟元"))
    b3.metric("流動負債", fmt_int(rec.get("current_liabilities"), " 仟元"))
    b4.metric("負債總額", fmt_int(rec.get("total_liabilities"), " 仟元"))
    b5.metric("權益總額", fmt_int(rec.get("total_equity"), " 仟元"))

    # 第二排 KPI：財務結構與償債能力比率（明確區分百分比與倍數）
    s1, s2 = st.columns(2)
    s1.metric(
        "負債比率（負債總額 ÷ 資產總額）【百分比】",
        fmt_pct(rec.get("debt_ratio_pct")),
        help="衡量財務槓桿程度，單位為百分比（%）。",
    )
    s2.metric(
        "流動比率（流動資產 ÷ 流動負債）【倍數】",
        fmt_multiple(rec.get("current_ratio")),
        help="衡量短期償債能力，單位為倍數（倍）。",
    )

    # 若有多期資料，繪製歷期資產負債結構與負債比率趨勢圖
    if len(records) > 1:
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        periods_asc = [r["period"] for r in records]

        fig.add_trace(
            go.Bar(
                name="資產總額 (仟元)",
                x=periods_asc,
                y=[r.get("total_assets") for r in records],
                marker_color="#2563eb",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Bar(
                name="負債總額 (仟元)",
                x=periods_asc,
                y=[r.get("total_liabilities") for r in records],
                marker_color="#f97316",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Bar(
                name="權益總額 (仟元)",
                x=periods_asc,
                y=[r.get("total_equity") for r in records],
                marker_color="#10b981",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                name="負債比率 (%)",
                x=periods_asc,
                y=[r.get("debt_ratio_pct") for r in records],
                mode="lines+markers",
                line=dict(color="#dc2626", width=2.5),
            ),
            secondary_y=True,
        )

        fig.update_layout(
            title="歷期資產負債結構與負債比率趨勢",
            barmode="group",
            hovermode="x unified",
            height=380,
            margin=dict(l=40, r=40, t=55, b=35),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        )
        fig.update_yaxes(title_text="金額（新台幣仟元）", secondary_y=False)
        fig.update_yaxes(title_text="負債比率（%）", secondary_y=True)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.caption("目前資料庫僅包含 1 期資產負債表資料，已顯示當期財務結構與償債比率。")

    # 歷期資產負債明細總表
    st.markdown("#### 歷期資產負債明細總表（單位：新台幣仟元）")
    bal_rows = []
    for r in reversed_records:
        bal_rows.append({
            "報表期間": r["period"],
            "流動資產": fmt_int(r.get("current_assets")),
            "資產總額": fmt_int(r.get("total_assets")),
            "流動負債": fmt_int(r.get("current_liabilities")),
            "負債總額": fmt_int(r.get("total_liabilities")),
            "權益總額": fmt_int(r.get("total_equity")),
            "負債比率 (%)": fmt_pct(r.get("debt_ratio_pct")),
            "流動比率 (倍)": fmt_multiple(r.get("current_ratio")),
        })
    st.dataframe(pd.DataFrame(bal_rows), use_container_width=True, hide_index=True)

    # 保留當期原始報表欄位明細
    with st.expander(f"🔍 查看 {rec['period']} 原始資料表欄位明細（raw_fields）", expanded=False):
        raw_fields = rec.get("raw_fields", {})
        if raw_fields:
            st.dataframe(format_raw_fields_dataframe(raw_fields), use_container_width=True, hide_index=True)
        else:
            st.caption("此筆紀錄無額外原始文字欄位。")


# ==============================================================================
# 8. 頁籤三：月營收分析
# ==============================================================================
def render_monthly_revenue_tab(stock_id: str, revenue_section: Dict[str, Any]) -> None:
    """渲染月營業收入分析頁籤。"""
    if not revenue_section.get("has_data"):
        st.info(
            f"目前資料庫尚未包含 **{stock_id}** 的月營業收入資料。"
            "請先執行 `download_revenue.py` 下載報表並執行 `import_data.py` 匯入資料庫。"
        )
        return

    records: List[Dict[str, Any]] = revenue_section["records"]
    reversed_records = list(reversed(records))
    ym_labels = [
        f"{r['year_month']}（原始年月：{r.get('raw_ym') or r['year_month']}）"
        for r in reversed_records
    ]

    ctrl_col1, ctrl_col2 = st.columns([2, 3])
    with ctrl_col1:
        selected_label = st.selectbox(
            "選擇月營收資料年月",
            options=ym_labels,
            index=0,
            key=f"rev_ym_{stock_id}",
        )
    selected_idx = ym_labels.index(selected_label)
    rec = reversed_records[selected_idx]

    industry_text = rec.get("industry") or "—"
    note_text = rec.get("note") if (rec.get("note") and str(rec.get("note")).strip()) else "無特殊備註"

    with ctrl_col2:
        st.info(
            f"**產業別：{industry_text}** ｜ **金額單位：{rec['unit']}**  \n"
            f"**備註說明：**{note_text}"
        )

    # 第一排 KPI：當月、上月、去年同月營收與成長率
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(f"當月營收 ({rec['year_month']})", fmt_int(rec.get("monthly_revenue"), " 仟元"))
    k2.metric("上月營收", fmt_int(rec.get("previous_month_revenue"), " 仟元"))
    k3.metric("去年同月營收", fmt_int(rec.get("previous_year_month_revenue"), " 仟元"))
    k4.metric("月增率 (MoM)", fmt_pct(rec.get("mom_growth_pct"), show_plus=True))
    k5.metric("年增率 (YoY)", fmt_pct(rec.get("yoy_growth_pct"), show_plus=True))

    # 第二排 KPI：本年累計營收指標
    c1, c2, c3 = st.columns(3)
    c1.metric("本年累計營收", fmt_int(rec.get("cumulative_revenue"), " 仟元"))
    c2.metric("去年同期累計營收", fmt_int(rec.get("previous_year_cumulative_revenue"), " 仟元"))
    c3.metric("累計營收年增率", fmt_pct(rec.get("cumulative_yoy_growth_pct"), show_plus=True))

    # 圖表區：左側為選定月份三期比較長條圖，右側（或多月份）為歷史月營收趨勢圖
    chart_col1, chart_col2 = st.columns([1, 2]) if len(records) > 1 else (st.container(), None)

    with chart_col1:
        cmp_fig = go.Figure(
            data=[
                go.Bar(
                    x=["去年同月營收", "上月營收", "當月營收"],
                    y=[
                        rec.get("previous_year_month_revenue"),
                        rec.get("previous_month_revenue"),
                        rec.get("monthly_revenue"),
                    ],
                    marker_color=["#94a3b8", "#60a5fa", "#2563eb"],
                    width=0.45,
                )
            ]
        )
        cmp_fig.update_layout(
            title=f"{rec['year_month']} 營收三期比較（仟元）",
            yaxis_title="金額（新台幣仟元）",
            height=350,
            margin=dict(l=35, r=20, t=50, b=35),
        )
        st.plotly_chart(cmp_fig, use_container_width=True)

    if len(records) > 1 and chart_col2 is not None:
        with chart_col2:
            trend_fig = make_subplots(specs=[[{"secondary_y": True}]])
            ym_asc = [r["year_month"] for r in records]

            trend_fig.add_trace(
                go.Bar(
                    name="當月營收 (仟元)",
                    x=ym_asc,
                    y=[r.get("monthly_revenue") for r in records],
                    marker_color="#3b82f6",
                ),
                secondary_y=False,
            )
            trend_fig.add_trace(
                go.Scatter(
                    name="年增率 YoY (%)",
                    x=ym_asc,
                    y=[r.get("yoy_growth_pct") for r in records],
                    mode="lines+markers",
                    line=dict(color=TW_UP_COLOR, width=2.5),
                ),
                secondary_y=True,
            )
            trend_fig.update_layout(
                title="資料庫既有歷史月營收與年增率趨勢",
                hovermode="x unified",
                height=350,
                margin=dict(l=35, r=35, t=50, b=35),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            )
            trend_fig.update_yaxes(title_text="營收（新台幣仟元）", secondary_y=False)
            trend_fig.update_yaxes(title_text="年增率（%）", secondary_y=True)
            st.plotly_chart(trend_fig, use_container_width=True)
    else:
        st.caption("目前資料庫僅包含 1 個月之營收資料，不虛構其他月份歷史紀錄。")

    # 歷史月營收完整明細表
    st.markdown("#### 歷史月營業收入明細總表（單位：新台幣仟元）")
    rev_rows = []
    for r in reversed_records:
        rev_rows.append({
            "資料年月": r["year_month"],
            "產業別": r.get("industry") or "—",
            "當月營收": fmt_int(r.get("monthly_revenue")),
            "上月營收": fmt_int(r.get("previous_month_revenue")),
            "去年同月營收": fmt_int(r.get("previous_year_month_revenue")),
            "月增率 (MoM)": fmt_pct(r.get("mom_growth_pct"), show_plus=True),
            "年增率 (YoY)": fmt_pct(r.get("yoy_growth_pct"), show_plus=True),
            "本年累計營收": fmt_int(r.get("cumulative_revenue")),
            "去年同期累計": fmt_int(r.get("previous_year_cumulative_revenue")),
            "累計年增率": fmt_pct(r.get("cumulative_yoy_growth_pct"), show_plus=True),
            "備註": r.get("note") if (r.get("note") and str(r.get("note")).strip()) else "—",
        })
    st.dataframe(pd.DataFrame(rev_rows), use_container_width=True, hide_index=True)


# ==============================================================================
# 9. 頁籤四：每日股價分析（Plotly K 線圖 + 成交量 + 預計算均線）
# ==============================================================================
def build_candlestick_plotly_figure(
    stock_id: str,
    company_name: str,
    records: List[Dict[str, Any]],
    selected_mas: Dict[str, bool],
    vol_unit: str,
) -> Tuple[go.Figure, int]:
    """
    使用 Plotly 繪製互動式日 K 線圖與成交量長條圖（上下雙子圖共軸連動）：
    - 嚴格採用臺股紅漲綠跌配色（收盤 > 開盤 為紅色 #dc2626，收盤 < 開盤 為綠色 #16a34a）。
    - 移動平均線（MA5、MA20、MA60、MA120）直接使用 app.py 計算完成的欄位，
      絕不重新計算；若均線筆數不足（None），設為 connectgaps=False 避免錯誤連線。
    - 若當日 OHLC 缺值或不符價格邏輯（ohlc_valid == False），該日 K 線欄位設為 None，
      不繪製虛假 K 線，並回傳異常日數供提示使用。
    """
    dates = [r["trade_date"] for r in records]
    vol_divisor = 1000.0 if vol_unit == "lots" else 1.0
    vol_unit_label = "張" if vol_unit == "lots" else "股"

    open_vals: List[Optional[float]] = []
    high_vals: List[Optional[float]] = []
    low_vals: List[Optional[float]] = []
    close_vals: List[Optional[float]] = []
    vol_vals: List[Optional[float]] = []
    vol_colors: List[str] = []
    hover_texts: List[str] = []
    invalid_ohlc_count = 0

    for r in records:
        o_p = r.get("open_price")
        h_p = r.get("high_price")
        l_p = r.get("low_price")
        c_p = r.get("close_price")
        ohlc_ok = bool(r.get("ohlc_valid"))

        if ohlc_ok:
            open_vals.append(o_p)
            high_vals.append(h_p)
            low_vals.append(l_p)
            close_vals.append(c_p)
        else:
            invalid_ohlc_count += 1
            open_vals.append(None)
            high_vals.append(None)
            low_vals.append(None)
            close_vals.append(None)

        raw_vol = r.get("trading_volume")
        vol_vals.append((raw_vol / vol_divisor) if not is_missing(raw_vol) else None)

        # 成交量柱狀圖顏色與當日 K 線一致（紅漲、綠跌、平盤灰）
        if not is_missing(o_p) and not is_missing(c_p):
            if float(c_p) > float(o_p):
                vol_colors.append(TW_UP_COLOR)
            elif float(c_p) < float(o_p):
                vol_colors.append(TW_DOWN_COLOR)
            else:
                vol_colors.append(TW_FLAT_COLOR)
        else:
            vol_colors.append(TW_FLAT_COLOR)

        # 自訂懸浮提示文字（顯示完整 OHLC、成交量與四條均線）
        raw_chg = r.get("raw_price_change")
        num_chg = r.get("price_change")
        if raw_chg and str(raw_chg).strip():
            chg_str = str(raw_chg).strip()
        elif not is_missing(num_chg):
            chg_str = f"{float(num_chg):+.2f}"
        else:
            chg_str = "—"

        vol_str = (
            f"{fmt_int(raw_vol)} 股（{fmt_float(float(raw_vol) / 1000.0, 1)} 張）"
            if not is_missing(raw_vol)
            else "—"
        )
        warn_line = "<br>⚠ 當日 OHLC 缺值或異常，略過繪製 K 線" if not ohlc_ok else ""

        hover_html = (
            f"<b>{r['trade_date']}</b> ｜ {stock_id} {company_name}<br>"
            f"開盤：{fmt_float(o_p, 2)} 元 ｜ 最高：{fmt_float(h_p, 2)} 元<br>"
            f"最低：{fmt_float(l_p, 2)} 元 ｜ 收盤：{fmt_float(c_p, 2)} 元<br>"
            f"漲跌價差：{chg_str}<br>"
            f"成交量：{vol_str}<br>"
            f"MA5：{fmt_float(r.get('ma5'), 2)} ｜ MA20：{fmt_float(r.get('ma20'), 2)}<br>"
            f"MA60：{fmt_float(r.get('ma60'), 2)} ｜ MA120：{fmt_float(r.get('ma120'), 2)}"
            f"{warn_line}"
        )
        hover_texts.append(hover_html)

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.06,
        row_heights=[0.72, 0.28],
    )

    # 1. 上方子圖：日 K 線圖（臺股紅漲綠跌）
    fig.add_trace(
        go.Candlestick(
            x=dates,
            open=open_vals,
            high=high_vals,
            low=low_vals,
            close=close_vals,
            name="日K線",
            increasing=dict(line=dict(color=TW_UP_COLOR), fillcolor=TW_UP_COLOR),
            decreasing=dict(line=dict(color=TW_DOWN_COLOR), fillcolor=TW_DOWN_COLOR),
            hovertext=hover_texts,
            hoverinfo="text",
        ),
        row=1,
        col=1,
    )

    # 2. 疊加勾選的移動平均線（直接使用 app.py 計算完成的 ma5 / ma20 / ma60 / ma120）
    for ma_cfg in MA_LINE_CONFIGS:
        if selected_mas.get(ma_cfg["key"], False):
            fig.add_trace(
                go.Scatter(
                    x=dates,
                    y=[r.get(ma_cfg["key"]) for r in records],
                    mode="lines",
                    name=ma_cfg["short"],
                    line=dict(color=ma_cfg["color"], width=1.6),
                    connectgaps=False,  # 均線不足 N 日時保持斷開，絕不跨缺口連線
                    hoverinfo="skip",
                ),
                row=1,
                col=1,
            )

    # 3. 下方子圖：成交量長條圖
    fig.add_trace(
        go.Bar(
            x=dates,
            y=vol_vals,
            name=f"成交量 ({vol_unit_label})",
            marker_color=vol_colors,
            hovertemplate=f"日期：%{{x}}<br>成交量：%{{y:,.1f}} {vol_unit_label}<extra></extra>",
        ),
        row=2,
        col=1,
    )

    fig.update_layout(
        title=f"{stock_id} {company_name} 歷史每日股價 K 線與成交量",
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        height=600,
        margin=dict(l=50, r=30, t=60, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
    )

    # 使用 category 類型 x 軸，自動跳過週末與國定假日休市空白縫隙
    fig.update_xaxes(type="category", nticks=12, row=1, col=1)
    fig.update_xaxes(type="category", nticks=12, title_text="交易日期", row=2, col=1)
    fig.update_yaxes(title_text="股價（元）", row=1, col=1)
    fig.update_yaxes(title_text=f"成交量（{vol_unit_label}）", row=2, col=1)

    return fig, invalid_ohlc_count


def render_stock_price_tab(stock_id: str, company_name: str, range_info: Dict[str, Any]) -> None:
    """渲染每日股價分析頁籤。"""
    if not range_info.get("has_data"):
        st.info(
            range_info.get("message")
            or f"目前資料庫尚未包含 **{stock_id}** 的每日股價資料。"
        )
        return

    earliest_iso: str = range_info["earliest_date"]
    latest_iso: str = range_info["latest_date"]
    earliest_dt = datetime.strptime(earliest_iso, "%Y-%m-%d").date()
    latest_dt = datetime.strptime(latest_iso, "%Y-%m-%d").date()

    # 確保此股票的日期狀態已同步初始化
    sync_stock_date_state(stock_id, range_info)

    st.caption(
        f"資料庫已有股價資料期間：**{earliest_iso} ~ {latest_iso}**"
        f"（總筆數：{fmt_int(range_info.get('total_rows'))} 筆，"
        f"有效收盤價筆數：{fmt_int(range_info.get('valid_price_rows'))} 筆）"
    )

    # 1. 快速期間按鈕列（1M、3M、6M、1Y、YTD、ALL）
    quick_keys = ["1M", "3M", "6M", "1Y", "YTD", "ALL"]
    q_cols = st.columns([1.2, 1, 1, 1, 1, 1, 1, 3.8])
    q_cols[0].markdown("**快速期間：**")
    for idx, qk in enumerate(quick_keys):
        is_active = st.session_state.get("quick_range_key") == qk
        btn_type = "primary" if is_active else "secondary"
        if q_cols[idx + 1].button(
            qk,
            key=f"quick_btn_{stock_id}_{qk}",
            type=btn_type,
            use_container_width=True,
        ):
            st.session_state["quick_range_key"] = qk
            s_dt, e_dt = compute_quick_range_dates(qk, earliest_iso, latest_iso)
            st.session_state["custom_start_date"] = s_dt
            st.session_state["custom_end_date"] = e_dt
            st.rerun()

    # 2. 自訂起始與結束日期選擇器
    d_col1, d_col2, d_col3 = st.columns([1.5, 1.5, 4])
    current_start = st.session_state.get("custom_start_date") or earliest_dt
    current_end = st.session_state.get("custom_end_date") or latest_dt

    with d_col1:
        picked_start: date = st.date_input(
            "起始日期",
            value=current_start,
            min_value=earliest_dt,
            max_value=latest_dt,
            key=f"start_date_picker_{stock_id}",
        )
    with d_col2:
        picked_end: date = st.date_input(
            "結束日期",
            value=current_end,
            min_value=earliest_dt,
            max_value=latest_dt,
            key=f"end_date_picker_{stock_id}",
        )

    # 若使用者手動修改日期選擇器，同步回 session_state 並取消快速區間高亮
    if picked_start != current_start or picked_end != current_end:
        st.session_state["custom_start_date"] = picked_start
        st.session_state["custom_end_date"] = picked_end
        st.session_state["quick_range_key"] = ""

    # 驗證日期區間合法性
    if picked_start > picked_end:
        st.error(
            f"❌ 日期區間錯誤：起始日期（{picked_start.isoformat()}）不得晚於結束日期（{picked_end.isoformat()}）。"
            "請重新選擇有效的日期範圍。"
        )
        return

    # 3. 均線勾選開關與成交量單位選擇
    opt_col1, opt_col2 = st.columns([3, 1.5])
    selected_mas: Dict[str, bool] = {}
    with opt_col1:
        st.markdown("**移動平均線顯示設定（採用後端預計算全歷史均線）：**")
        ma_cols = st.columns(4)
        for idx, ma_cfg in enumerate(MA_LINE_CONFIGS):
            selected_mas[ma_cfg["key"]] = ma_cols[idx].checkbox(
                ma_cfg["label"],
                value=ma_cfg["default"],
                key=f"chk_{stock_id}_{ma_cfg['key']}",
            )
    with opt_col2:
        vol_unit_label = st.selectbox(
            "成交量顯示單位",
            options=["股（資料庫原始單位）", "張（1 張 = 1,000 股）"],
            index=0,
            key=f"vol_unit_{stock_id}",
        )
        vol_unit = "lots" if vol_unit_label.startswith("張") else "shares"

    # 4. 呼叫 app.py 的 query_stock_price_analysis() 執行查詢與預計算均線
    try:
        price_data = query_stock_price_analysis(
            stock_id,
            picked_start.isoformat(),
            picked_end.isoformat(),
        )
    except ValueError as val_err:
        st.error(f"❌ 查詢參數錯誤：{val_err}")
        return

    if price_data.get("warnings"):
        for w_msg in price_data["warnings"]:
            st.warning(f"⚠️ {w_msg}")

    records: List[Dict[str, Any]] = price_data.get("records", [])
    if not price_data.get("has_data") or len(records) == 0:
        st.warning(price_data.get("message") or "指定日期區間內查無成交紀錄。")
        return

    # 5. 顯示區間統計指標卡片（嚴格依據正式查詢區間計算）
    stats = price_data.get("statistics", {})
    ret_pct = stats.get("price_return_pct")
    ret_display = fmt_pct(ret_pct, show_plus=True)

    st.markdown("#### 選定區間股價統計摘要")
    s_row1 = st.columns(4)
    s_row1[0].metric(
        "有效交易區間與日數",
        f"{fmt_int(stats.get('valid_price_count'))} 個有效交易日",
        delta=f"{stats.get('first_valid_date') or '—'} ~ {stats.get('last_valid_date') or '—'}",
        delta_color="off",
    )
    s_row1[1].metric(
        "起始 / 結束收盤價",
        f"{fmt_float(stats.get('start_close'), 2)} / {fmt_float(stats.get('end_close'), 2)} 元",
        help="資料庫原始未還原收盤價",
    )
    s_row1[2].metric(
        "區間最高價 / 最低價",
        f"{fmt_float(stats.get('period_high'), 2)} / {fmt_float(stats.get('period_low'), 2)} 元",
        help="取選定區間內 high_price 最大值與 low_price 最小值",
    )
    s_row1[3].metric(
        "區間價格報酬率",
        ret_display,
        delta=stats.get("return_basis_note", "未含股利、未進行除權息還原"),
        delta_color="off",
    )

    s_row2 = st.columns(4)
    s_row2[0].metric(
        "平均收盤價",
        fmt_float(stats.get("avg_close"), 2, " 元"),
        help="僅計算有效收盤價交易日，缺失值不補 0。",
    )
    s_row2[1].metric(
        "平均每日成交量",
        fmt_int(stats.get("avg_daily_volume"), " 股"),
        help=f"約 {fmt_float(float(stats['avg_daily_volume']) / 1000.0, 1)} 張"
        if not is_missing(stats.get("avg_daily_volume"))
        else None,
    )
    s_row2[2].metric(
        "區間總交易日筆數",
        fmt_int(stats.get("total_trading_days"), " 筆"),
    )
    s_row2[3].metric(
        "前置均線計算緩衝筆數",
        fmt_int(price_data.get("pre_history_loaded", 0), " 筆"),
        help="系統自動向起始日前多抓取最多 119 筆歷史交易日，確保 MA120 計算準確。",
    )

    st.info(
        f"📌 **報酬率計算口徑提醒**：區間價格報酬率為 **{stats.get('return_basis_note', '未含股利、未進行除權息還原之價格報酬率')}**，"
        "計算公式為 `(期末收盤價 ÷ 期初收盤價 - 1) × 100%`。"
    )

    # 6. 繪製互動式 K 線圖與成交量長條圖
    kline_fig, invalid_ohlc_cnt = build_candlestick_plotly_figure(
        stock_id=stock_id,
        company_name=company_name,
        records=records,
        selected_mas=selected_mas,
        vol_unit=vol_unit,
    )
    if invalid_ohlc_cnt > 0:
        st.warning(
            f"⚠️ 選定區間內共有 **{invalid_ohlc_cnt}** 筆交易日的 OHLC 價格缺值或不符合高低價邏輯，"
            "圖表已自動略過繪製該日 K 線以避免產生錯誤圖形。"
        )
    st.plotly_chart(kline_fig, use_container_width=True)
    st.caption(
        "圖表說明：臺股慣例紅 K 代表「收盤價 > 開盤價」、綠 K 代表「收盤價 < 開盤價」；"
        "成交量長條圖顏色與當日 K 線一致。若早期交易日歷史筆數不足 5 / 20 / 60 / 120 日，對應均線自動保留空白。"
    )

    # 7. 每日股價明細表（支援日期排序與成交量單位聯動）
    tbl_hdr_col, tbl_sort_col = st.columns([3, 1.2])
    with tbl_hdr_col:
        st.markdown("#### 每日股價與移動平均線明細表")
    with tbl_sort_col:
        sort_order = st.selectbox(
            "日期排序方式",
            options=["由新到舊（降冪）", "由舊到新（升冪）"],
            index=0,
            key=f"price_sort_{stock_id}",
        )

    ordered_records = (
        list(reversed(records)) if sort_order.startswith("由新到舊") else list(records)
    )
    vol_col_title = "成交張數 (張)" if vol_unit == "lots" else "成交股數 (股)"

    detail_rows = []
    for r in ordered_records:
        raw_chg = r.get("raw_price_change")
        num_chg = r.get("price_change")
        if raw_chg and str(raw_chg).strip():
            chg_text = str(raw_chg).strip()
        elif not is_missing(num_chg):
            chg_text = f"{float(num_chg):+.2f}"
        else:
            chg_text = "—"

        raw_v = r.get("trading_volume")
        if is_missing(raw_v):
            vol_text = "—"
        elif vol_unit == "lots":
            vol_text = fmt_float(float(raw_v) / 1000.0, 2)
        else:
            vol_text = fmt_int(raw_v)

        detail_rows.append({
            "交易日期": r["trade_date"],
            "開盤價 (元)": fmt_float(r.get("open_price"), 2),
            "最高價 (元)": fmt_float(r.get("high_price"), 2),
            "最低價 (元)": fmt_float(r.get("low_price"), 2),
            "收盤價 (元)": fmt_float(r.get("close_price"), 2),
            "漲跌價差 (元)": chg_text,
            vol_col_title: vol_text,
            "成交金額 (元)": fmt_int(r.get("trading_value")),
            "成交筆數 (筆)": fmt_int(r.get("transaction_count")),
            "MA5": fmt_float(r.get("ma5"), 2),
            "MA20": fmt_float(r.get("ma20"), 2),
            "MA60": fmt_float(r.get("ma60"), 2),
            "MA120": fmt_float(r.get("ma120"), 2),
        })

    st.dataframe(pd.DataFrame(detail_rows), use_container_width=True, hide_index=True)


# ==============================================================================
# 10. 主程式進入點
# ==============================================================================
def run_streamlit_app() -> None:
    """FinSight AI 財經分析平台 Streamlit 主介面控制流程。"""
    init_session_state()

    # 頁面主標題區
    st.title(f"📈 {PROJECT_NAME}")
    st.caption(
        f"臺灣證券交易所財報與歷史每日股價分析系統（唯讀 SQLite 模式 ｜ 資料庫路徑：`{DB_PATH.relative_to(BASE_DIR)}`）"
    )

    # 啟動時驗證 SQLite 資料庫是否存在且七張必要資料表完整
    try:
        verify_database_structure()
    except FileNotFoundError as fnf_err:
        st.error(
            f"❌ **找不到 SQLite 資料庫檔案**\n\n{fnf_err}\n\n"
            "請確認專案根目錄下已建立 `database/finsight.db` 後再重新整理本頁面。"
        )
        st.stop()
    except RuntimeError as struct_err:
        st.error(
            f"❌ **資料庫結構不完整**\n\n{struct_err}\n\n"
            "請檢查資料表結構是否齊全後再重新啟動。"
        )
        st.stop()
    except sqlite3.OperationalError as op_err:
        st.error(
            f"❌ **無法讀取 SQLite 資料庫**\n\n資料庫目前可能處於忙碌或鎖定狀態，或檔案異常：{op_err}"
        )
        st.stop()
    except Exception as exc:
        st.error(f"❌ **資料庫初始化檢查發生未預期錯誤**：{exc}")
        st.stop()

    # 顯示四種報表最新資料狀態
    try:
        render_database_status_section()
    except Exception as status_err:
        st.error(f"❌ 讀取報表狀態失敗：{status_err}")

    st.divider()

    # 股票代號查詢表單（預設 2330）
    with st.form(key="stock_search_form", clear_on_submit=False):
        f_col1, f_col2, f_col3 = st.columns([2.2, 1, 5])
        with f_col1:
            raw_input = st.text_input(
                "輸入股票代號（例如 2330、0050）",
                value=st.session_state["stock_input_box"],
                max_chars=6,
                placeholder="請輸入 4 至 6 碼股票代號",
            )
        with f_col2:
            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
            submitted = st.form_submit_button("🔍 查詢公司", type="primary", use_container_width=True)
        with f_col3:
            st.markdown("<div style='height: 34px;'></div>", unsafe_allow_html=True)
            st.caption("提示：資料庫若剛匯入新資料，重新整理網頁或再次點擊「查詢公司」即可立即讀取最新數據。")

    if submitted:
        st.session_state["stock_input_box"] = raw_input
        st.session_state["active_stock_id"] = raw_input

    target_raw_id = st.session_state.get("active_stock_id", "2330")

    # 驗證股票代號格式
    try:
        stock_id = validate_stock_id(target_raw_id)
    except ValueError as val_err:
        st.error(f"❌ {val_err}")
        st.stop()

    # 即時向唯讀資料庫查詢公司三大報表與股價日期範圍
    try:
        company_data = query_company_financials(stock_id)
        range_info = query_stock_price_range(stock_id)
    except sqlite3.OperationalError as db_err:
        msg = str(db_err)
        if "locked" in msg.lower() or "busy" in msg.lower():
            st.warning("⏳ 資料庫目前正在執行增量匯入或處於忙碌狀態，請稍候數秒後重新查詢。")
        else:
            st.error(f"❌ 查詢資料庫時發生錯誤：{msg}")
        st.stop()
    except Exception as query_err:
        st.error(f"❌ 查詢公司資料時發生未預期錯誤：{query_err}")
        st.stop()

    inc_sec = company_data.get("income_statement", {})
    bal_sec = company_data.get("balance_sheet", {})
    rev_sec = company_data.get("monthly_revenue", {})

    has_any_data = (
        inc_sec.get("has_data")
        or bal_sec.get("has_data")
        or rev_sec.get("has_data")
        or range_info.get("has_data")
    )

    resolved_name = (
        company_data.get("company_name")
        or range_info.get("company_name")
        or "（資料庫尚無公司中文名稱）"
    )

    # 公司標題與資料涵蓋摘要列
    st.subheader(f"🏢 {stock_id}　{resolved_name}")
    stock_span_text = (
        f"{range_info['earliest_date']} ~ {range_info['latest_date']}（共 {fmt_int(range_info['total_rows'])} 交易日）"
        if range_info.get("has_data")
        else "尚無資料"
    )
    st.markdown(
        f"綜合損益表：**{inc_sec.get('count', 0)} 期** ｜ "
        f"資產負債表：**{bal_sec.get('count', 0)} 期** ｜ "
        f"月營收：**{rev_sec.get('count', 0)} 期** ｜ "
        f"每日股價：**{stock_span_text}**"
    )

    if not has_any_data:
        st.warning(
            f"⚠️ 資料庫中目前查無股票代號 **{stock_id}** 的任何財報或股價資料。"
            "請確認股票代號是否正確，或先執行資料下載與匯入程式後再查詢。"
        )
        return

    # 建立四個主要分析頁籤
    tab_income, tab_balance, tab_revenue, tab_stock = st.tabs([
        "1. 綜合損益分析",
        "2. 資產負債分析",
        "3. 月營收分析",
        "4. 股價分析（K 線與均線）",
    ])

    with tab_income:
        render_income_statement_tab(stock_id, inc_sec)

    with tab_balance:
        render_balance_sheet_tab(stock_id, bal_sec)

    with tab_revenue:
        render_monthly_revenue_tab(stock_id, rev_sec)

    with tab_stock:
        render_stock_price_tab(
            stock_id=stock_id,
            company_name=company_data.get("company_name") or range_info.get("company_name") or "",
            range_info=range_info,
        )


if __name__ == "__main__":
    run_streamlit_app()
