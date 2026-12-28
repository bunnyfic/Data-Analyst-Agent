from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DashboardColorScheme:
    accent: str
    secondary: str
    soft: str
    border: str
    chart_colors: tuple[str, ...]


DEFAULT_COLOR_SCHEME = "Crystal"

DASHBOARD_COLOR_SCHEMES = {
    "Crystal": DashboardColorScheme(
        accent="#087f8c",
        secondary="#2c7da0",
        soft="#d8f0f1",
        border="#20a3ad",
        chart_colors=("#2468a2", "#16a6a1", "#8b67b8", "#dc8e42", "#cf5d79"),
    ),
    "Ocean": DashboardColorScheme(
        accent="#1769aa",
        secondary="#36a8c7",
        soft="#e3f2fa",
        border="#67b6da",
        chart_colors=("#1769aa", "#36a8c7", "#5b7cbd", "#55a98b", "#e29c45"),
    ),
    "Emerald": DashboardColorScheme(
        accent="#16734a",
        secondary="#56a67b",
        soft="#e5f3e9",
        border="#76bd91",
        chart_colors=("#16734a", "#56a67b", "#9bab4f", "#d69a3e", "#448f98"),
    ),
    "Amethyst": DashboardColorScheme(
        accent="#6941a5",
        secondary="#a16bb7",
        soft="#f0eafa",
        border="#b296d2",
        chart_colors=("#6941a5", "#a16bb7", "#4b76a8", "#d58f68", "#728e75"),
    ),
    "Sunset": DashboardColorScheme(
        accent="#b85036",
        secondary="#df9c46",
        soft="#fbede4",
        border="#e0a56a",
        chart_colors=("#b85036", "#df9c46", "#d86d75", "#668ba5", "#8e6ca8"),
    ),
    "Monochrome": DashboardColorScheme(
        accent="#3d596d",
        secondary="#7b909f",
        soft="#e9eef1",
        border="#9aabb5",
        chart_colors=("#3d596d", "#7b909f", "#a8b5bc", "#627b8e", "#c08d63"),
    ),
}
