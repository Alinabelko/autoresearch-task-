"""Генератор синтетических 3-дневных кейсов доставки по Санкт-Петербургу.

Каждый кейс сохраняется в JSON-формате ``{"case_id": ..., "fleet": [...], "orders": [...]}``,
что позволяет задавать разный состав автопарка для разных сценариев и скрытых тестов.

Примеры использования:
    python generate_orders.py --build-cases
    python generate_orders.py --seed 777 --count 110 --gazelles 5 --trucks 3 --output hidden/case_01.json
"""
import argparse
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import random
from typing import Any

from city import CITY, PLACES, format_datetime, trip


DEFAULT_START_DATE = "2026-05-11"

DEFAULT_WEIGHTS = [20, 50, 120, 250, 450, 800, 1300, 2200, 3200]
HEAVY_WEIGHTS = [250, 450, 800, 1300, 1800, 2200, 2800, 3200, 4000]

DEFAULT_HOUR_WEIGHTS = [
    (7, 2), (8, 5), (9, 6), (10, 4), (11, 3),
    (12, 3), (13, 5), (14, 5), (15, 4), (16, 2),
]
LATE_HOUR_WEIGHTS = [
    (9, 1), (10, 3), (11, 4), (12, 5), (13, 6),
    (14, 6), (15, 6), (16, 5), (17, 4), (18, 2),
]


def make_fleet(num_gazelles: int = 6, num_trucks: int = 4) -> list[dict[str, Any]]:
    """Создаёт автопарк заданного состава (ГАЗели + фуры)."""
    if num_gazelles < 0 or num_trucks < 0 or (num_gazelles + num_trucks) == 0:
        raise ValueError("В автопарке должна быть хотя бы одна машина")

    fleet: list[dict[str, Any]] = []
    idx = 1
    for g in range(1, num_gazelles + 1):
        fleet.append(
            {
                "id": f"G{idx:02d}",
                "name": f"ГАЗель #{g}",
                "type": "gazelle",
                "max_kg": 1500,
                "max_m3": 12.0,
                "max_kmh": 60,
                "rub_km": 30.0,
                "driver_rub_h": 500.0,
                "overtime_rub_h": 1000.0,
                "shift_duration_min": 720,
                "shift_start_bounds": ["06:00", "12:00"],
            }
        )
        idx += 1
    for t in range(1, num_trucks + 1):
        fleet.append(
            {
                "id": f"T{idx:02d}",
                "name": f"Фура #{t}",
                "type": "truck",
                "max_kg": 5000,
                "max_m3": 32.0,
                "max_kmh": 45,
                "rub_km": 50.0,
                "driver_rub_h": 650.0,
                "overtime_rub_h": 1300.0,
                "shift_duration_min": 720,
                "shift_start_bounds": ["06:00", "12:00"],
            }
        )
        idx += 1
    return fleet


def generate_orders(
    seed: int = 42,
    count: int = 95,
    order_date: str = DEFAULT_START_DATE,
    *,
    fleet: list[dict[str, Any]] | None = None,
    weight_pool: list[int] | None = None,
    hour_profile: list[tuple[int, int]] | None = None,
    window_scale: float = 1.0,
) -> list[dict[str, Any]]:
    """Генерирует заказы на конкретную дату в составе 3-дневного периода."""
    if count < 1:
        raise ValueError("Число заказов должно быть положительным")

    rng = random.Random(seed)
    all_nodes = [p["id"] for p in CITY["places"] if p["site"] != "Развязка"]
    hubs = list(CITY["hubs"])
    depot = CITY["depot"]
    active_fleet = fleet or make_fleet()
    slowest_vehicle = min(active_fleet, key=lambda v: v["max_kmh"])
    max_fleet_kg = max(float(v["max_kg"]) for v in active_fleet)

    raw_weights = weight_pool or DEFAULT_WEIGHTS
    weights = [w for w in raw_weights if w <= max_fleet_kg] or [min(raw_weights)]
    profile = hour_profile or DEFAULT_HOUR_WEIGHTS
    hours = [h for h, _ in profile]
    h_weights = [w for _, w in profile]
    day_midnight = datetime.combine(date.fromisoformat(order_date), time(0, 0))
    date_tag = order_date.replace("-", "")

    orders: list[dict[str, Any]] = []
    for idx in range(1, count + 1):
        hour = rng.choices(hours, weights=h_weights)[0]
        ready_min = hour * 60 + rng.randrange(0, 60, 5)

        pickup = rng.choice(hubs if rng.random() < 0.65 else all_nodes)
        delivery = rng.choice([n for n in all_nodes if n != pickup])

        weight_kg = rng.choice(weights)
        density = rng.randint(150, 350)
        volume_m3 = round(max(0.1, weight_kg / density), 2)

        loading_min = 8 if weight_kg <= 450 else (12 if weight_kg <= 1300 else 18)
        unloading_min = max(5, loading_min - 3)

        depot_to_pickup = trip(depot, pickup, max(360, ready_min - 30), slowest_vehicle)
        earliest_feasible_pickup = max(ready_min, 360 + depot_to_pickup["minutes"])

        pickup_start = earliest_feasible_pickup + rng.randint(0, 25)
        pickup_window_len = max(25, int(round(rng.choice([45, 60, 90]) * window_scale)))
        pickup_end = min(1260, pickup_start + pickup_window_len)

        depart_after_load = pickup_start + loading_min
        direct = trip(pickup, delivery, depart_after_load, slowest_vehicle)
        delivery_start = depart_after_load + direct["minutes"] + rng.randint(5, 25)
        delivery_window_len = max(25, int(round(rng.choice([30, 45, 60, 90]) * window_scale)))
        delivery_end = min(1350, delivery_start + delivery_window_len)
        if delivery_end <= delivery_start:
            delivery_end = delivery_start + 30

        # Стоимость заказа от 1 500 до 7 000 ₽ с шагом 100 ₽
        price_rub = float(rng.randint(15, 70) * 100)

        p_start_dt = day_midnight + timedelta(minutes=pickup_start)
        p_end_dt = day_midnight + timedelta(minutes=pickup_end)
        d_start_dt = day_midnight + timedelta(minutes=delivery_start)
        d_end_dt = day_midnight + timedelta(minutes=delivery_end)

        orders.append(
            {
                "id": f"SPB-{date_tag}-{idx:04d}",
                "pickup": pickup,
                "delivery": delivery,
                "pickup_name": PLACES[pickup]["name"],
                "delivery_name": PLACES[delivery]["name"],
                "pickup_window": [format_datetime(p_start_dt), format_datetime(p_end_dt)],
                "delivery_window": [format_datetime(d_start_dt), format_datetime(d_end_dt)],
                "loading_min": loading_min,
                "unloading_min": unloading_min,
                "weight_kg": weight_kg,
                "volume_m3": volume_m3,
                "price_rub": price_rub,
            }
        )

    orders.sort(key=lambda o: (o["pickup_window"][0], o["id"]))
    return orders


def generate_case(
    case_id: str,
    seed: int = 42,
    counts_per_day: list[int] | None = None,
    *,
    start_date: str = DEFAULT_START_DATE,
    num_gazelles: int = 6,
    num_trucks: int = 4,
    weight_pool: list[int] | None = None,
    hour_profile: list[tuple[int, int]] | None = None,
    window_scale: float = 1.0,
) -> dict[str, Any]:
    """Генерирует единый 3-дневный кейс со своим автопарком и заказами."""
    counts = counts_per_day or [95, 95, 95]
    fleet = make_fleet(num_gazelles=num_gazelles, num_trucks=num_trucks)
    base_date = date.fromisoformat(start_date)
    all_orders: list[dict[str, Any]] = []
    for day_idx, cnt in enumerate(counts):
        cur_date = (base_date + timedelta(days=day_idx)).isoformat()
        day_orders = generate_orders(
            seed=seed + day_idx * 1000,
            count=cnt,
            order_date=cur_date,
            fleet=fleet,
            weight_pool=weight_pool,
            hour_profile=hour_profile,
            window_scale=window_scale,
        )
        all_orders.extend(day_orders)
    return {
        "case_id": case_id,
        "fleet": fleet,
        "orders": all_orders,
    }


def build_contest_cases(cases_dir: Path | str = Path(__file__).parent / "data" / "cases") -> None:
    """Генерирует 5 открытых разноплановых 3-дневных кейсов с разным составом автопарка."""
    out_dir = Path(cases_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    specs = [
        ("01_light", 101, "2026-05-11", [60, 60, 60], 4, 2, DEFAULT_WEIGHTS, DEFAULT_HOUR_WEIGHTS, 1.0),
        ("02_standard", 202, "2026-05-18", [95, 95, 95], 6, 4, DEFAULT_WEIGHTS, DEFAULT_HOUR_WEIGHTS, 1.0),
        ("03_peak_day", 303, "2026-05-25", [70, 170, 70], 5, 4, DEFAULT_WEIGHTS, DEFAULT_HOUR_WEIGHTS, 1.0),
        ("04_heavy_evening", 404, "2026-06-01", [80, 80, 80], 3, 5, HEAVY_WEIGHTS, LATE_HOUR_WEIGHTS, 1.0),
        ("05_stress", 505, "2026-06-08", [140, 140, 140], 7, 5, DEFAULT_WEIGHTS, DEFAULT_HOUR_WEIGHTS, 0.85),
    ]
    for case_id, seed, start_date, counts, n_gaz, n_trk, w_pool, h_prof, w_scale in specs:
        case = generate_case(
            case_id=case_id,
            seed=seed,
            counts_per_day=counts,
            start_date=start_date,
            num_gazelles=n_gaz,
            num_trucks=n_trk,
            weight_pool=w_pool,
            hour_profile=h_prof,
            window_scale=w_scale,
        )
        filename = f"{case_id}.json"
        path = out_dir / filename
        path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"Сгенерирован кейс {filename:22s} | {len(case['fleet']):2d} маш. ({n_gaz}G+{n_trk}T) | "
            f"{len(case['orders']):3d} зак. с {start_date}: {counts}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Генератор 3-дневных кейсов доставки по Санкт-Петербургу")
    parser.add_argument("--seed", type=int, default=42, help="Seed генератора случайных чисел")
    parser.add_argument("--count", type=int, default=95, help="Количество заказов в одном дне")
    parser.add_argument("--days", type=int, default=3, help="Число дней в горизонте планирования")
    parser.add_argument("--start-date", type=str, default=DEFAULT_START_DATE, help="Начальная дата (ГГГГ-ММ-ДД)")
    parser.add_argument("--gazelles", type=int, default=6, help="Число ГАЗелей в автопарке кейса")
    parser.add_argument("--trucks", type=int, default=4, help="Число фур в автопарке кейса")
    parser.add_argument("--output", type=str, default="", help="Путь для сохранения JSON (если пусто — stdout)")
    parser.add_argument(
        "--build-cases",
        action="store_true",
        help="Перегенерировать 5 открытых кейсов в data/cases/",
    )
    args = parser.parse_args()

    if args.build_cases:
        build_contest_cases()
        return

    case_id = Path(args.output).stem if args.output else f"custom_{args.seed}"
    case = generate_case(
        case_id=case_id,
        seed=args.seed,
        counts_per_day=[args.count] * args.days,
        start_date=args.start_date,
        num_gazelles=args.gazelles,
        num_trucks=args.trucks,
    )
    payload = json.dumps(case, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
        print(
            f"Сгенерирован кейс {case_id} ({len(case['fleet'])} маш., "
            f"{len(case['orders'])} зак. за {args.days} дн. с {args.start_date}) -> {out_path}"
        )
    else:
        print(payload)


if __name__ == "__main__":
    main()
