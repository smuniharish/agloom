"""A deterministic, synthetic sales dataset and the read-only tools over it."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field

REGIONS = ("North America", "EMEA", "APAC", "LATAM")
PRODUCTS = ("Atlas", "Beacon", "Cirrus", "Delta")
MONTHS = tuple(f"2025-{month:02d}" for month in range(1, 13))
ACCOUNTS = (
    ("Northwind", "North America"),
    ("Contoso", "North America"),
    ("Fabrikam", "EMEA"),
    ("Tailspin", "EMEA"),
    ("Woodgrove", "APAC"),
    ("Litware", "APAC"),
    ("Adatum", "LATAM"),
    ("Proseware", "LATAM"),
)

_REGION_SCALE = {"North America": 1.6, "EMEA": 1.25, "APAC": 1.05, "LATAM": 0.55}
_PRODUCT_PRICE = {"Atlas": 1_200, "Beacon": 450, "Cirrus": 2_800, "Delta": 90}
_PRODUCT_TREND = {"Atlas": 0.012, "Beacon": -0.018, "Cirrus": 0.035, "Delta": 0.004}

Region = Literal["North America", "EMEA", "APAC", "LATAM"]
Product = Literal["Atlas", "Beacon", "Cirrus", "Delta"]
Dimension = Literal["region", "product", "month"]


@dataclass(frozen=True)
class Sale:
    month: str
    region: str
    product: str
    account: str
    orders: int
    revenue: int


def _build() -> tuple[Sale, ...]:
    sales = []
    for m, month in enumerate(MONTHS):
        for r, region in enumerate(REGIONS):
            accounts = [a for a, home in ACCOUNTS if home == region]
            for p, product in enumerate(PRODUCTS):
                season = 1 + 0.08 * ((m + r + p) % 4 - 1.5)
                growth = 1 + _PRODUCT_TREND[product] * m
                orders = round(40 * _REGION_SCALE[region] * season * growth) + p
                sales.append(
                    Sale(
                        month=month,
                        region=region,
                        product=product,
                        account=accounts[(m + p) % len(accounts)],
                        orders=orders,
                        revenue=orders * _PRODUCT_PRICE[product],
                    )
                )
    return tuple(sales)


SALES = _build()


def _select(region: str | None, product: str | None) -> list[Sale]:
    return [
        s
        for s in SALES
        if (region is None or s.region == region)
        and (product is None or s.product == product)
    ]


def _totals(sales: Iterable[Sale]) -> tuple[int, int]:
    revenue = orders = 0
    for sale in sales:
        revenue += sale.revenue
        orders += sale.orders
    return revenue, orders


def revenue_by(
    dimension: Dimension, region: str | None = None, product: str | None = None
) -> list[dict[str, Any]]:
    groups: dict[str, list[Sale]] = {}
    for sale in _select(region, product):
        groups.setdefault(getattr(sale, dimension), []).append(sale)
    order = {"region": REGIONS, "product": PRODUCTS, "month": MONTHS}[dimension]
    rows = []
    for key in order:
        if key in groups:
            revenue, orders = _totals(groups[key])
            rows.append({dimension: key, "revenue": revenue, "orders": orders})
    return rows


def kpis(region: str | None = None) -> dict[str, Any]:
    sales = _select(region, None)
    revenue, orders = _totals(sales)
    first, _ = _totals(s for s in sales if s.month <= "2025-06")
    second, _ = _totals(s for s in sales if s.month > "2025-06")
    return {
        "scope": region or "All regions",
        "period": f"{MONTHS[0]} to {MONTHS[-1]}",
        "revenue": revenue,
        "orders": orders,
        "average_order_value": round(revenue / orders, 2) if orders else 0,
        "h2_vs_h1_growth_pct": round((second - first) / first * 100, 1) if first else 0,
    }


def top_accounts(limit: int = 5, region: str | None = None) -> list[dict[str, Any]]:
    totals: dict[str, list[int]] = {}
    for sale in _select(region, None):
        total = totals.setdefault(sale.account, [0, 0])
        total[0] += sale.revenue
        total[1] += sale.orders
    ranked = sorted(totals.items(), key=lambda item: item[1][0], reverse=True)
    return [
        {"account": name, "revenue": revenue, "orders": orders}
        for name, (revenue, orders) in ranked[:limit]
    ]


def make_tools() -> list[BaseTool]:
    @tool
    def describe_dataset() -> dict[str, Any]:
        """List the regions, products, and months available in the sales data."""
        return {
            "regions": list(REGIONS),
            "products": list(PRODUCTS),
            "months": [MONTHS[0], MONTHS[-1]],
            "currency": "USD",
        }

    @tool
    def sales_kpis(region: Region | None = None) -> dict[str, Any]:
        """Revenue, orders, average order value, and H2-vs-H1 growth for 2025.

        Args:
            region: Limit to one region; omit for all regions.
        """
        return kpis(region)

    @tool
    def sales_breakdown(
        dimension: Dimension,
        region: Region | None = None,
        product: Product | None = None,
    ) -> list[dict[str, Any]]:
        """Revenue and orders grouped by region, product, or month.

        Args:
            dimension: The field to group by.
            region: Optional region filter.
            product: Optional product filter.
        """
        return revenue_by(dimension, region, product)

    @tool
    def top_customers(
        limit: Annotated[int, Field(ge=1, le=8)] = 5,
        region: Region | None = None,
    ) -> list[dict[str, Any]]:
        """The highest-revenue customer accounts in 2025.

        Args:
            limit: How many accounts to return (1-8).
            region: Optional region filter.
        """
        return top_accounts(limit, region)

    return [describe_dataset, sales_kpis, sales_breakdown, top_customers]
