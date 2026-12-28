"""CLI-бенчмарк для запуска и оценки алгоритмов планирования доставок по кейсам.

Примеры:
    python run_benchmark.py
    python run_benchmark.py --planner my_solver:MyPlanner
    python run_benchmark.py --planner my_solver:MyPlanner --orders data/cases/03_peak_day.json
"""
import argparse
import importlib
import json
from pathlib import Path
from typing import Any

from city import CITY, load_case
from simulator import MIN_SATISFACTION_PCT, simulate_plan
from solver_interface import BasePlanner, run_planner


DEFAULT_CASES_DIR = Path(__file__).parent / "data" / "cases"
DEFAULT_TIME_LIMIT_SEC = 30.0


def load_planner(spec: str) -> BasePlanner:
    """Загружает класс планировщика по строке вида 'module:ClassName'."""
    if ":" not in spec:
        raise ValueError(f"Ожидался формат 'module:ClassName', получено: {spec!r}")
    module_name, class_name = spec.split(":", 1)
    module = importlib.import_module(module_name)
    cls = getattr(module, class_name)
    instance = cls()
    if not isinstance(instance, BasePlanner):
        raise TypeError(f"{spec} должен наследоваться от BasePlanner")
    return instance


def print_single_report(title: str, report: dict[str, Any], time_limit_sec: float = DEFAULT_TIME_LIMIT_SEC) -> None:
    """Выводит в консоль сводку по одному 3-дневному кейсу."""
    s = report["summary"]
    sat_ok = s["customer_satisfaction_pct"] >= MIN_SATISFACTION_PCT
    time_ok = s["compute_time_sec"] <= time_limit_sec
    passed = s["valid"] and sat_ok and time_ok

    flags: list[str] = []
    if not s["valid"]:
        flags.append(f"НЕВАЛИДЕН ({s['errors_count']} ош.)")
    if not sat_ok:
        flags.append(f"ДОВОЛЬНОСТЬ < {MIN_SATISFACTION_PCT:.0f}%")
    if not time_ok:
        flags.append(f"ВРЕМЯ > {time_limit_sec:.0f}с")
    status = "ЗАЧЁТ" if passed else "НЕ ЗАЧЁТ: " + ", ".join(flags)

    print("=" * 76)
    print(f"Кейс: {title} ({s['fleet_size']} маш.) | Алгоритм: {s['planner_name']} | Статус: {status}")
    print("-" * 76)
    print(
        f"Заказы:      в срок {s['successful_orders']}/{s['total_orders']} ({s['success_rate_pct']}%) | "
        f"опозд. в свой день {s['late_orders']} | перенесено {s['postponed_orders']} | "
        f"не взято {s['unassigned_orders']}"
    )
    print(
        f"Качество:    довольность {s['customer_satisfaction_pct']}% (порог ≥ {MIN_SATISFACTION_PCT:.0f}%) | "
        f"ср. опоздание +{s['avg_late_minutes_on_late']} мин (макс. +{s['max_late_minutes']} мин)"
    )
    print(
        f"Штрафы:      всего {s['total_penalty_rub']:,.0f} ₽ "
        f"(опоздания {s['total_late_penalty_rub']:,.0f} ₽ + переносы {s['total_postpone_penalty_rub']:,.0f} ₽)"
    )
    print(
        f"Бензин/ГСМ:  {s['total_fuel_cost_rub']:,.0f} ₽ | "
        f"пробег {s['total_km']} км (холостой {s['empty_km']} км / {s['empty_km_ratio_pct']}%)"
    )
    print(
        f"Водители:    оплата {s['total_driver_cost_rub']:,.0f} ₽ | "
        f"простои {s['total_driver_idle_min'] / 60:.1f} ч ({s['driver_idle_ratio_pct']}% смен) | "
        f"переработки {s['total_overtime_min']} мин ({s['overtime_vehicles_count']} смен)"
    )
    print(
        f"Экономика:   чистая прибыль {s['net_profit_rub']:,.0f} ₽ "
        f"(выручка {s['revenue_all_delivered_rub']:,.0f} ₽ − штрафы {s['total_penalty_rub']:,.0f} ₽ "
        f"− операц. {s['total_operating_cost_rub']:,.0f} ₽)"
    )
    print(f"Вычисление:  {s['compute_time_sec']:.4f} сек (лимит {time_limit_sec:.0f} с)")
    if report["errors"]:
        print("-" * 76)
        print("Ошибки валидации (первые 10):")
        for err in report["errors"][:10]:
            print(f"  - {err}")
    print("=" * 76)


def main() -> None:
    parser = argparse.ArgumentParser(description="Бенчмарк алгоритмов планирования доставок по СПб")
    parser.add_argument(
        "--planner",
        type=str,
        default="baseline_solver:LegacyNaivePlanner",
        help="Планировщик в формате 'module:ClassName'",
    )
    parser.add_argument(
        "--orders",
        type=str,
        default="",
        help="Путь к одному файлу кейса (если не указан — прогон всех кейсов из --dir)",
    )
    parser.add_argument(
        "--dir",
        type=str,
        default=str(DEFAULT_CASES_DIR),
        help="Папка с кейсами (*.json) для пакетного прогона",
    )
    parser.add_argument(
        "--time-limit",
        type=float,
        default=DEFAULT_TIME_LIMIT_SEC,
        help="Лимит времени расчёта на 1 кейс (сек)",
    )
    parser.add_argument("--save-plan", type=str, default="", help="Сохранить Plan в JSON (для --orders)")
    parser.add_argument("--save-report", type=str, default="", help="Сохранить отчёт симуляции в JSON")
    args = parser.parse_args()

    planner = load_planner(args.planner)

    if args.orders:
        orders_path = Path(args.orders)
        orders, fleet = load_case(orders_path)
        plan = run_planner(planner, orders, fleet, CITY)
        report = simulate_plan(plan, orders, fleet, CITY)
        print_single_report(orders_path.name, report, time_limit_sec=args.time_limit)

        if args.save_plan:
            plan.save(args.save_plan)
            print(f"План сохранён -> {args.save_plan}")
        if args.save_report:
            out = Path(args.save_report)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Отчёт сохранён -> {args.save_report}")
        return

    case_files = sorted(Path(args.dir).glob("*.json"))
    if not case_files:
        raise FileNotFoundError(f"В папке {args.dir} не найдено JSON-файлов с кейсами")

    summaries: list[dict[str, Any]] = []
    for path in case_files:
        orders, fleet = load_case(path)
        plan = run_planner(planner, orders, fleet, CITY)
        report = simulate_plan(plan, orders, fleet, CITY)
        print_single_report(path.name, report, time_limit_sec=args.time_limit)
        summaries.append({"case": path.name, **report["summary"]})

    n = len(summaries)
    total_profit = sum(s["net_profit_rub"] for s in summaries)
    avg_sat = sum(s["customer_satisfaction_pct"] for s in summaries) / n
    avg_success = sum(s["success_rate_pct"] for s in summaries) / n
    max_time = max(s["compute_time_sec"] for s in summaries)
    all_valid = all(s["valid"] for s in summaries)
    all_sat = all(s["customer_satisfaction_pct"] >= MIN_SATISFACTION_PCT for s in summaries)
    all_time = all(s["compute_time_sec"] <= args.time_limit for s in summaries)
    overall_passed = all_valid and all_sat and all_time

    print(f"\nИТОГ ПО {n} КЕЙСАМ ({planner.name}) | Статус: {'ЗАЧЁТ' if overall_passed else 'НЕ ЗАЧЁТ'}")
    print(f"  Суммарная чистая прибыль (скор): {total_profit:,.0f} ₽")
    print(
        f"  Ср. довольность: {avg_sat:.2f}% (все ≥ {MIN_SATISFACTION_PCT:.0f}%: {all_sat}) | "
        f"В срок: {avg_success:.2f}%"
    )
    print(
        f"  Валидны все: {all_valid} | "
        f"Макс. время кейса: {max_time:.4f} с (все ≤ {args.time_limit:.0f} с: {all_time})"
    )
    if args.save_report:
        out = Path(args.save_report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Сводный отчёт сохранён -> {args.save_report}")


if __name__ == "__main__":
    main()
