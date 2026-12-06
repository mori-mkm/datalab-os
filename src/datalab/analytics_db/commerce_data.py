"""Deterministic synthetic commerce base for `pg_commerce` (ANALYTICS-003). Stdlib only, no I/O.

`generate(seed)` returns the raw rows of the four base tables (column order = `COLUMNS`), used both by the
bootstrap (COPY) and by the independent test oracle. Synthetic: names are invented, `tax_id` is a sentinel.
Encoded patterns (docs/analytics/SEMANTICS.md §1/§4): 23 complete months 2025-01..2026-11, growth, seasonality
(Nov/Dec peak, Jan dip = declining pair across the year boundary), category/segment ticket differences, repeat
customers, cancellations, rows in denied regions, category "Café" empty in 2025-01/02 and revenue 0 in 2025-03
(free samples only), and a planted product revenue tie in 2026-06.
"""

from __future__ import annotations

import csv
import hashlib
import io
import random
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

SEED = 20250101

REGIONS_AUTHORIZED = ("SP", "MG", "PR", "RS")
REGIONS_DENIED = ("RJ", "BA")
SEGMENTS = ("Consumidor", "Pequena Empresa", "Corporativo")

# Deliberate §5 case: the Mercearia product "Café" has the same name as the category "Café".
_CATALOG = {
    "Eletrônicos": [
        ("Smartphone Aurora X", "1899.00"), ("Notebook Lumen 14", "3499.00"), ("Fone Bluetooth Pulse", "249.90"),
        ("Smart TV 50 Vista", "2599.00"), ("Tablet Nimbus 10", "1299.00"), ("Carregador Turbo 30W", "89.90"),
        ("Caixa de Som Eco", "399.00"), ("Smartwatch Ritmo", "899.00"),
    ],
    "Casa": [
        ("Jogo de Panelas Inox", "459.90"), ("Liquidificador Vórtex", "189.90"), ("Aspirador Robô Clean", "1199.00"),
        ("Jogo de Cama Casal", "229.90"), ("Luminária de Mesa LED", "119.90"), ("Organizador Multiuso", "49.90"),
        ("Air Fryer Crocante", "499.00"),
    ],
    "Moda": [
        ("Camiseta Algodão Básica", "59.90"), ("Calça Jeans Reta", "179.90"), ("Tênis Casual Urbano", "299.90"),
        ("Jaqueta Corta-Vento", "249.90"), ("Vestido Midi Floral", "199.90"), ("Mochila Executiva", "219.90"),
        ("Boné Aba Curva", "69.90"),
    ],
    "Esportes": [
        ("Bola de Futebol Oficial", "149.90"), ("Tapete de Yoga", "99.90"), ("Halteres 5kg Par", "159.90"),
        ("Bicicleta Aro 29", "1899.00"), ("Garrafa Térmica 1L", "89.90"), ("Raquete de Tênis Pro", "449.00"),
        ("Corda de Pular", "29.90"),
    ],
    "Mercearia": [
        ("Café", "34.90"), ("Azeite Extravirgem 500ml", "49.90"), ("Chocolate 70% Cacau", "19.90"),
        ("Mel Orgânico 300g", "39.90"), ("Granola Integral 1kg", "32.90"), ("Castanha-do-Pará 200g", "44.90"),
    ],
    "Café": [
        ("Cafeteira Expresso Barista", "899.00"), ("Moedor de Café Elétrico", "229.90"),
        ("Cápsulas Espresso 50un", "119.90"), ("Prensa Francesa 600ml", "129.90"),
        ("Amostra Grátis de Cápsulas", "0.00"),  # pre-launch free sample, sold only in 2025-03
    ],
}
CATEGORIES = tuple(_CATALOG)
_SAMPLE = "Amostra Grátis de Cápsulas"
_PRICE = {name: Decimal(price) for items in _CATALOG.values() for name, price in items}
PRODUCTS = {
    f"SKU-{i:03d}": (name, category)
    for i, (name, category) in enumerate(((n, c) for c, items in _CATALOG.items() for n, _ in items), start=1)
}

COLUMNS = {  # base table -> column order (generator tuples, COPY, read-back and fingerprint)
    "products": ("sku", "name", "category"),
    "customers": ("customer_id", "name", "segment", "region", "tax_id"),
    "orders": ("order_id", "order_date", "customer_id", "region", "status"),
    "order_items": ("order_id", "line_no", "sku", "quantity", "unit_price", "net_line_amount"),
}
TAX_ID_SENTINEL = "SENSITIVE_FIXTURE_ONLY"

_CENT = Decimal("0.01")
_FIRST = ("Ana", "Bruno", "Carla", "Diego", "Elisa", "Fábio", "Gabriela", "Heitor", "Isabela", "João", "Larissa",
          "Marcos", "Natália", "Otávio", "Paula", "Rafael", "Sofia", "Tiago", "Vanessa", "Wagner")
_LAST = ("Silva", "Souza", "Oliveira", "Santos", "Pereira", "Costa", "Rodrigues", "Almeida", "Nascimento", "Lima",
         "Araújo", "Fernandes", "Carvalho", "Gomes", "Martins", "Rocha")
_SEASON = {1: 0.85, 2: 0.85, 3: 0.95, 4: 0.95, 5: 1.0, 6: 0.95, 7: 1.0, 8: 1.0, 9: 0.98, 10: 1.05, 11: 1.35, 12: 1.45}
_CATEGORY_WEIGHT = {"Eletrônicos": 20, "Casa": 20, "Moda": 25, "Esportes": 12, "Mercearia": 15, "Café": 8}
_TIE_MONTH = (2026, 6)


def _months():
    y, m = 2025, 1
    while (y, m) <= (2026, 11):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _days_in(y: int, m: int) -> int:
    nxt = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return (nxt - date(y, m, 1)).days


def generate(seed: int = SEED) -> dict[str, list[tuple]]:
    rng = random.Random(seed)
    products = [(sku, name, cat) for sku, (name, cat) in PRODUCTS.items()]
    sku_of = {name: sku for sku, (name, _) in PRODUCTS.items()}
    pool = {c: [sku_of[n] for n, _ in items if n != _SAMPLE] for c, items in _CATALOG.items()}

    regions = REGIONS_AUTHORIZED + REGIONS_DENIED
    customers = []
    for cid in range(1, 801):
        name = f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"
        segment = rng.choices(SEGMENTS, weights=(70, 20, 10))[0]
        region = rng.choices(regions, weights=(35, 15, 10, 10, 20, 10))[0]
        customers.append((cid, name, segment, region, TAX_ID_SENTINEL))
    loyalty = [rng.paretovariate(1.5) for _ in customers]  # heavy tail -> repeat customers

    orders: list[tuple] = []
    items: list[list] = []
    for k, (y, m) in enumerate(_months()):
        n = round(520 * (1 + 0.025 * k) * _SEASON[m])
        cat_names = [c for c in CATEGORIES if c != "Café" or (y, m) >= (2025, 4)]
        cat_weights = [_CATEGORY_WEIGHT[c] for c in cat_names]
        month = []
        for _ in range(n):
            cust = rng.choices(customers, weights=loyalty)[0]
            day = date(y, m, rng.randint(1, _days_in(y, m)))
            status = "cancelled" if rng.random() < 0.07 else "completed"
            lines, used = [], set()
            for _ in range(rng.choices((1, 2, 3, 4), weights=(50, 30, 15, 5))[0]):
                sku = rng.choice(pool[rng.choices(cat_names, weights=cat_weights)[0]])
                if sku in used:
                    continue
                used.add(sku)
                if cust[2] == "Consumidor":
                    qty = rng.choices((1, 2, 3), weights=(70, 22, 8))[0]
                elif cust[2] == "Pequena Empresa":
                    qty = rng.randint(1, 5)
                else:
                    qty = rng.randint(2, 10)
                price = _PRICE[PRODUCTS[sku][0]]
                net = price * qty * (Decimal("0.90") if rng.random() < 0.15 else 1)
                lines.append([sku, qty, price, net.quantize(_CENT, ROUND_HALF_UP)])
            if (y, m) == (2025, 3) and rng.random() < 0.1:
                lines.append([sku_of[_SAMPLE], 1, Decimal("0.00"), Decimal("0.00")])
            month.append((day, cust[0], cust[3], status, lines))
        month.sort(key=lambda o: o[0])
        for day, cid, region, status, lines in month:
            oid = len(orders) + 1
            orders.append((oid, day, cid, region, status))
            items.extend([oid, no, *line] for no, line in enumerate(lines, start=1))

    _plant_revenue_tie(orders, items)
    return {
        "orders": orders,
        "order_items": [tuple(i) for i in items],
        "products": products,
        "customers": customers,
    }


def _plant_revenue_tie(orders: list[tuple], items: list[list]) -> None:
    """Equalize two adjacent products of the 2026-06 in-scope revenue ranking by discounting one line."""
    eligible = {
        o[0] for o in orders
        if o[4] == "completed" and o[3] in REGIONS_AUTHORIZED and (o[1].year, o[1].month) == _TIE_MONTH
    }
    revenue: dict[str, Decimal] = {}
    for it in items:
        if it[0] in eligible:
            revenue[it[2]] = revenue.get(it[2], Decimal(0)) + it[5]
    ranked = sorted(revenue.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    gaps = sorted((hi[1] - lo[1], hi[0]) for hi, lo in zip(ranked, ranked[1:]) if hi[1] > lo[1])
    for gap, sku in gaps:
        line = next((it for it in items if it[0] in eligible and it[2] == sku and it[5] > gap), None)
        if line:
            line[5] -= gap
            return
    raise AssertionError("no plantable tie")  # pragma: no cover - seed-dependent guard


def fingerprint(data: dict[str, list[tuple]]) -> str:
    """SHA-256 of a canonical CSV: tables in `COLUMNS` order, header row, rows sorted; values via str()."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for table, cols in COLUMNS.items():
        writer.writerow([table, *cols])
        writer.writerows([str(v) for v in row] for row in sorted(data[table]))
    return hashlib.sha256(buf.getvalue().encode("utf-8")).hexdigest()
