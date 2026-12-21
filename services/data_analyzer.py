"""Local CSV/Excel Data Analysis & Matplotlib Charting Service."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import uuid

from utils.paths import app_data_path


@dataclass
class DataAnalysisResult:
    success: bool
    summary_text: str = ""
    chart_path: str = ""
    error: str = ""


def _load_dataframe(path: str):
    import pandas as pd

    ext = Path(path).suffix.lower()
    if ext == ".csv":
        return pd.read_csv(path)
    if ext in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(path, engine="openpyxl")
    raise ValueError(f"Unsupported tabular file type: {ext} (expected .csv or .xlsx)")


def analyze_tabular_file(
    path: str,
    operation: str = "summary",
    group_by: str = "",
    value_col: str = "",
    chart_type: str = "",
    chart_x: str = "",
    chart_y: str = "",
    out_dir: str = "",
) -> DataAnalysisResult:
    resolved = os.path.abspath(os.path.expanduser((path or "").strip()))
    if not os.path.isfile(resolved):
        return DataAnalysisResult(success=False, error=f"File not found: {resolved}")

    try:
        df = _load_dataframe(resolved)
    except Exception as exc:
        return DataAnalysisResult(success=False, error=f"Failed to load data: {exc}")

    if df.empty:
        return DataAnalysisResult(success=True, summary_text=f"Dataset '{os.path.basename(resolved)}' is empty (0 rows).")

    op = (operation or "summary").strip().lower()
    lines = [f"Dataset: {os.path.basename(resolved)} ({len(df)} rows x {len(df.columns)} cols)"]

    if op == "summary":
        lines.append("Columns: " + ", ".join(f"{c} ({df[c].dtype})" for c in df.columns))
        nulls = df.isnull().sum()
        null_cols = [f"{c}={int(n)}" for c, n in nulls.items() if n > 0]
        if null_cols:
            lines.append("Missing values: " + ", ".join(null_cols))
        num_df = df.select_dtypes(include="number")
        if not num_df.empty:
            lines.append("\nNumeric Summary:")
            lines.append(num_df.describe().round(3).to_string())
        cat_df = df.select_dtypes(exclude="number")
        if not cat_df.empty:
            lines.append("\nTop Categories:")
            for col in list(cat_df.columns)[:4]:
                vc = df[col].dropna().astype(str).value_counts().head(5)
                if not vc.empty:
                    top_str = ", ".join(f"{k} ({v})" for k, v in vc.items())
                    lines.append(f"- {col}: {top_str}")
        return DataAnalysisResult(success=True, summary_text="\n".join(lines))

    if op == "groupby":
        if not group_by or group_by not in df.columns:
            return DataAnalysisResult(success=False, error=f"Invalid group_by column: '{group_by}'. Available: {list(df.columns)}")
        if value_col and value_col in df.columns:
            agg = df.groupby(group_by, dropna=False)[value_col].agg(["count", "sum", "mean", "min", "max"]).round(3)
        else:
            agg = df.groupby(group_by, dropna=False).size().to_frame("count")
        lines.append(f"\nGroupBy '{group_by}':")
        lines.append(agg.head(25).to_string())
        return DataAnalysisResult(success=True, summary_text="\n".join(lines))

    if op == "correlation":
        num_df = df.select_dtypes(include="number")
        if num_df.shape[1] < 2:
            return DataAnalysisResult(success=False, error="Need at least 2 numeric columns for correlation.")
        lines.append("\nCorrelation Matrix:")
        lines.append(num_df.corr().round(3).to_string())
        return DataAnalysisResult(success=True, summary_text="\n".join(lines))

    if op == "chart":
        chart_path = _render_chart(
            df,
            chart_type=(chart_type or "bar").lower().strip(),
            x_col=chart_x,
            y_col=chart_y,
            title=os.path.basename(resolved),
            out_dir=out_dir,
        )
        if not chart_path:
            return DataAnalysisResult(success=False, error="Could not render chart with the specified columns.")
        lines.append(f"Generated {(chart_type or 'bar')} chart saved to: {chart_path}")
        return DataAnalysisResult(success=True, summary_text="\n".join(lines), chart_path=chart_path)

    return DataAnalysisResult(success=False, error=f"Unknown operation: {operation}")


def _render_chart(df, chart_type: str, x_col: str, y_col: str, title: str, out_dir: str = "") -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    target_dir = out_dir or str(app_data_path("core/state/charts"))
    os.makedirs(target_dir, exist_ok=True)
    out_path = os.path.join(target_dir, f"chart_{uuid.uuid4().hex[:8]}.png")

    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=130)
    fig.patch.set_facecolor("#111421")
    ax.set_facecolor("#171B2B")
    ax.tick_params(colors="#CBD5E1")
    ax.xaxis.label.set_color("#F4F3FA")
    ax.yaxis.label.set_color("#F4F3FA")
    ax.title.set_color("#F4F3FA")
    for spine in ax.spines.values():
        spine.set_color("#30344A")

    num_cols = list(df.select_dtypes(include="number").columns)
    all_cols = list(df.columns)
    x = x_col if x_col in all_cols else (all_cols[0] if all_cols else "")
    y = y_col if y_col in num_cols else (num_cols[0] if num_cols else "")

    try:
        if chart_type == "hist" and y:
            ax.hist(df[y].dropna(), bins=15, color="#A78BFA", edgecolor="#111421")
            ax.set_xlabel(y)
            ax.set_ylabel("Frequency")
        elif chart_type == "scatter" and x and y:
            ax.scatter(df[x], df[y], color="#A78BFA", alpha=0.8)
            ax.set_xlabel(x)
            ax.set_ylabel(y)
        elif chart_type == "line" and x and y:
            ax.plot(df[x].astype(str).head(40), df[y].head(40), color="#A78BFA", marker="o")
            ax.set_xlabel(x)
            ax.set_ylabel(y)
            plt.xticks(rotation=30, ha="right")
        elif chart_type == "pie" and x and y:
            grouped = df.groupby(x)[y].sum().head(8)
            ax.pie(grouped.values, labels=grouped.index.astype(str), autopct="%1.1f%%", textprops={"color": "#F4F3FA"})
        elif x and y:
            grouped = df.groupby(x, dropna=False)[y].sum().head(15)
            ax.bar(grouped.index.astype(str), grouped.values, color="#A78BFA")
            ax.set_xlabel(x)
            ax.set_ylabel(y)
            plt.xticks(rotation=30, ha="right")
        else:
            plt.close(fig)
            return ""

        ax.set_title(f"{title} ({chart_type})")
        fig.tight_layout()
        fig.savefig(out_path, facecolor=fig.get_facecolor())
        plt.close(fig)
        return out_path
    except Exception:
        plt.close(fig)
        return ""
