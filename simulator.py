"""Симулятор и валидатор 3-дневного плана доставок по Санкт-Петербургу.

Проверяет жёсткие ограничения (грузоподъёмность, объём, порядок pickup -> delivery
в рамках одной смены, допустимый старт смен, не более одной смены на машину в день,
даты горизонта планирования, возврат в депо до 02:00 следующей ночи, невозможность
забрать заказ раньше его даты) и считает:
  - заказы, выполненные в срок,
  - заказы с опозданием в свой день (штраф 5 ₽/мин, довольность до 0% за 180 мин),
  - перенесённые на следующие дни (фиксированный штраф 500 ₽/день, довольность 50% / 25%),
  - не взятые заказы (0 ₽ штрафа, 0% довольности),
  - полную телеметрию по пробегу, бензину, оплате водителей, простоям и переработкам.
"""
from datetime import date as dt_date, datetime, time as dt_time, timedelta
from typing import Any

from city import PLACES, format_datetime, parse_datetime, parse_time, trip
from solver_interface import Plan, Shift, Stop


MIN_SATISFACTION_PCT = 70.0
POSTPONE_PENALTY_PER_DAY_RUB = 500.0
LATE_PENALTY_PER_MIN_RUB = 5.0


def _minutes_since_midnight(dt: datetime, day_midnight: datetime) -> int:
    return int(round((dt - day_midnight).total_seconds() / 60.0))


def simulate_plan(
    plan: Plan,
    orders: list[dict[str, Any]],
    fleet: list[dict[str, Any]],
    city: dict[str, Any],
) -> dict[str, Any]:
    """Симулирует выполнение 3-дневного плана и возвращает полный отчёт."""
    errors: list[str] = []
    depot = city["depot"]
    fleet_by_id = {v["id"]: v for v in fleet}
    orders_by_id = {o["id"]: o for o in orders}

    order_dates = {
        o["id"]: parse_datetime(o["pickup_window"][0]).date().isoformat()
        for o in orders
    }
    dates = sorted(set(order_dates.values()))
    date_to_idx = {d: idx for idx, d in enumerate(dates)}
    num_days = len(dates)

    # Индексируем смены: (date_iso, vehicle_id) -> (start_dt, Shift)
    shifts_by_key: dict[tuple[str, str], tuple[datetime, Shift]] = {}
    for shift in plan.shifts:
        vid = shift.vehicle_id
        if vid not in fleet_by_id:
            errors.append(f"Неизвестная машина в смене: {vid}")
            continue
        try:
            start_dt = parse_datetime(shift.start)
        except ValueError as exc:
            errors.append(f"[{vid}] Некорректный datetime старта смены {shift.start!r}: {exc}")
            continue
        d_key = start_dt.date().isoformat()
        if d_key not in date_to_idx:
            errors.append(
                f"[{vid}] Смена {format_datetime(start_dt)} выходит за горизонт планирования {dates}"
            )
            continue
        key = (d_key, vid)
        if key in shifts_by_key:
            errors.append(f"[{d_key} | {vid}] Задано несколько смен для одной машины на одну дату")
            continue
        shifts_by_key[key] = (start_dt, shift)

    picked_up_global: dict[str, str] = {}
    delivered_global: dict[str, str] = {}
    order_results: dict[str, dict[str, Any]] = {}
    vehicle_timelines: list[dict[str, Any]] = []

    total_km = 0.0
    loaded_km = 0.0
    empty_km = 0.0
    total_fuel_cost_rub = 0.0
    total_driver_cost_rub = 0.0
    total_work_min = 0
    total_drive_min = 0
    total_service_min = 0
    total_idle_min = 0
    total_overtime_min = 0
    overtime_shifts_count = 0
    max_overtime_min = 0
    used_vehicle_ids: set[str] = set()

    for day_idx, date_str in enumerate(dates):
        cur_date_obj = dt_date.fromisoformat(date_str)
        day_midnight = datetime.combine(cur_date_obj, dt_time(0, 0))
        hard_limit_dt = datetime.combine(cur_date_obj + timedelta(days=1), dt_time(2, 0))

        for vehicle in fleet:
            vid = vehicle["id"]
            min_start_str, max_start_str = vehicle["shift_start_bounds"]
            min_start_dt = day_midnight + timedelta(minutes=parse_time(min_start_str))
            max_start_dt = day_midnight + timedelta(minutes=parse_time(max_start_str))
            shift_duration = int(vehicle["shift_duration_min"])

            entry = shifts_by_key.get((date_str, vid))
            if entry is not None:
                shift_start_dt, shift_obj = entry
                stops: list[Stop] = shift_obj.stops
                if not (min_start_dt <= shift_start_dt <= max_start_dt):
                    errors.append(
                        f"[{date_str} | {vid}] Старт смены {format_datetime(shift_start_dt)} вне допустимого "
                        f"диапазона [{min_start_str}, {max_start_str}]"
                    )
            else:
                shift_start_dt = min_start_dt
                stops = []

            shift_end_dt = shift_start_dt + timedelta(minutes=shift_duration)
            shift_start_min = _minutes_since_midnight(shift_start_dt, day_midnight)
            shift_end_min = _minutes_since_midnight(shift_end_dt, day_midnight)

            if not stops:
                vehicle_timelines.append(
                    {
                        "day": day_idx,
                        "date": date_str,
                        "vehicle_id": vid,
                        "vehicle_name": vehicle["name"],
                        "vehicle_type": vehicle["type"],
                        "used": False,
                        "shift": [format_datetime(shift_start_dt), format_datetime(shift_end_dt)],
                        "shift_min": [shift_start_min, shift_end_min],
                        "start_min": shift_start_min,
                        "end_min": shift_start_min,
                        "total_km": 0.0,
                        "loaded_km": 0.0,
                        "empty_km": 0.0,
                        "fuel_cost_rub": 0.0,
                        "driver_cost_rub": 0.0,
                        "work_min": 0,
                        "drive_min": 0,
                        "service_min": 0,
                        "idle_min": 0,
                        "overtime_min": 0,
                        "late_stops_count": 0,
                        "total_late_min": 0,
                        "orders_served": 0,
                        "legs": [],
                        "stops": [],
                    }
                )
                continue

            used_vehicle_ids.add(vid)
            now_dt = shift_start_dt
            cur_node = depot
            onboard: set[str] = set()
            load_kg = 0.0
            load_m3 = 0.0

            v_km = 0.0
            v_loaded_km = 0.0
            v_empty_km = 0.0
            v_drive_min = 0
            v_service_min = 0
            v_idle_min = 0
            v_legs: list[dict[str, Any]] = []
            v_stops: list[dict[str, Any]] = []
            v_orders_delivered = 0

            for step_idx, stop in enumerate(stops):
                oid = stop.order_id
                action = stop.action

                if oid not in orders_by_id:
                    errors.append(f"[{date_str} | {vid}] Шаг {step_idx}: неизвестный заказ {oid}")
                    continue
                if action not in ("pickup", "delivery"):
                    errors.append(f"[{date_str} | {vid}] Шаг {step_idx}: неизвестное действие {action!r}")
                    continue

                order = orders_by_id[oid]
                node = order["pickup"] if action == "pickup" else order["delivery"]
                if node not in PLACES:
                    errors.append(f"[{date_str} | {vid}] Шаг {step_idx}: неизвестная точка {node}")
                    continue

                order_date_str = order_dates[oid]
                order_date_obj = dt_date.fromisoformat(order_date_str)
                postponed_days = (cur_date_obj - order_date_obj).days

                if postponed_days < 0:
                    errors.append(
                        f"[{date_str} | {vid}] Заказ {oid} появляется только {order_date_str} "
                        f"(нельзя выполнить раньше)"
                    )
                    continue

                if action == "pickup":
                    if oid in picked_up_global:
                        errors.append(
                            f"[{date_str} | {vid}] Повторный забор заказа {oid} "
                            f"(уже взят машиной {picked_up_global[oid]})"
                        )
                        continue
                else:
                    if oid not in onboard:
                        errors.append(
                            f"[{date_str} | {vid}] Попытка доставить заказ {oid}, которого нет в кузове"
                        )
                        continue
                    if oid in delivered_global:
                        errors.append(f"[{date_str} | {vid}] Повторная доставка заказа {oid}")
                        continue

                try:
                    seg = trip(cur_node, node, now_dt, vehicle)
                except ValueError as exc:
                    errors.append(
                        f"[{date_str} | {vid}] Ошибка маршрута {cur_node} -> {node} в {format_datetime(now_dt)}: {exc}"
                    )
                    break

                depart_dt = now_dt
                arrive_dt = now_dt + timedelta(minutes=seg["minutes"])
                seg_km = float(seg["km"])
                is_loaded = len(onboard) > 0

                if seg_km > 0 or cur_node != node:
                    v_legs.append(
                        {
                            "from": cur_node,
                            "to": node,
                            "path": seg["path"],
                            "depart_at": format_datetime(depart_dt),
                            "arrive_at": format_datetime(arrive_dt),
                            "depart_min": _minutes_since_midnight(depart_dt, day_midnight),
                            "arrive_min": _minutes_since_midnight(arrive_dt, day_midnight),
                            "minutes": seg["minutes"],
                            "km": seg_km,
                            "loaded": is_loaded,
                            "load_kg": round(load_kg, 2),
                            "load_m3": round(load_m3, 2),
                            "onboard_orders": sorted(onboard),
                        }
                    )

                v_km += seg_km
                if is_loaded:
                    v_loaded_km += seg_km
                else:
                    v_empty_km += seg_km
                v_drive_min += seg["minutes"]
                now_dt = arrive_dt
                cur_node = node

                window = order["pickup_window"] if action == "pickup" else order["delivery_window"]
                win_start_dt = parse_datetime(window[0])
                win_end_dt = parse_datetime(window[1])

                # При переносе на следующий день заказ уже готов к выдаче без ожидания окна;
                # вместо поминутного штрафа начисляется фиксированный штраф за перенос.
                if postponed_days == 0:
                    wait_min = max(0, int(round((win_start_dt - now_dt).total_seconds() / 60.0)))
                    service_start_dt = now_dt + timedelta(minutes=wait_min)
                    late_min = max(0, int(round((service_start_dt - win_end_dt).total_seconds() / 60.0)))
                else:
                    wait_min = 0
                    service_start_dt = now_dt
                    late_min = 0

                now_dt = service_start_dt
                v_idle_min += wait_min

                service_dur = int(order["loading_min"] if action == "pickup" else order["unloading_min"])
                now_dt += timedelta(minutes=service_dur)
                v_service_min += service_dur

                arrive_min = _minutes_since_midnight(arrive_dt, day_midnight)
                service_start_min = _minutes_since_midnight(service_start_dt, day_midnight)
                service_end_min = _minutes_since_midnight(now_dt, day_midnight)

                if action == "pickup":
                    picked_up_global[oid] = vid
                    onboard.add(oid)
                    load_kg += float(order["weight_kg"])
                    load_m3 += float(order["volume_m3"])
                    if load_kg > float(vehicle["max_kg"]) + 1e-6:
                        errors.append(
                            f"[{date_str} | {vid}] Перегруз по массе при заборе {oid}: "
                            f"{load_kg:.1f} > {vehicle['max_kg']} кг"
                        )
                    if load_m3 > float(vehicle["max_m3"]) + 1e-6:
                        errors.append(
                            f"[{date_str} | {vid}] Перегруз по объёму при заборе {oid}: "
                            f"{load_m3:.2f} > {vehicle['max_m3']} м³"
                        )
                    order_results[oid] = {
                        "order_id": oid,
                        "target_date": order_date_str,
                        "actual_date": date_str,
                        "target_day": date_to_idx[order_date_str],
                        "actual_day": day_idx,
                        "postponed_days": postponed_days,
                        "vehicle_id": vid,
                        "pickup_arrive_at": format_datetime(arrive_dt),
                        "pickup_start_at": format_datetime(service_start_dt),
                        "pickup_arrive_min": arrive_min,
                        "pickup_start_min": service_start_min,
                        "pickup_window": order["pickup_window"],
                        "pickup_late_min": late_min,
                        "delivery_arrive_at": None,
                        "delivery_start_at": None,
                        "delivery_arrive_min": None,
                        "delivery_start_min": None,
                        "delivery_window": order["delivery_window"],
                        "delivery_late_min": 0,
                        "total_late_min": late_min,
                        "status": "in_progress",
                        "price_rub": float(order["price_rub"]),
                    }
                else:
                    delivered_global[oid] = vid
                    onboard.remove(oid)
                    load_kg = max(0.0, load_kg - float(order["weight_kg"]))
                    load_m3 = max(0.0, load_m3 - float(order["volume_m3"]))
                    v_orders_delivered += 1

                    rec = order_results[oid]
                    rec["delivery_arrive_at"] = format_datetime(arrive_dt)
                    rec["delivery_start_at"] = format_datetime(service_start_dt)
                    rec["delivery_arrive_min"] = arrive_min
                    rec["delivery_start_min"] = service_start_min
                    rec["delivery_late_min"] = late_min
                    if postponed_days > 0:
                        rec["total_late_min"] = 0
                        rec["status"] = "postponed"
                    else:
                        rec["total_late_min"] = rec["pickup_late_min"] + late_min
                        rec["status"] = "successful" if rec["total_late_min"] == 0 else "late"

                v_stops.append(
                    {
                        "day": day_idx,
                        "date": date_str,
                        "node": node,
                        "node_name": PLACES[node]["name"],
                        "action": action,
                        "order_id": oid,
                        "arrive_at": format_datetime(arrive_dt),
                        "service_start_at": format_datetime(service_start_dt),
                        "service_end_at": format_datetime(now_dt),
                        "arrive_min": arrive_min,
                        "service_start_min": service_start_min,
                        "service_end_min": service_end_min,
                        "wait_min": wait_min,
                        "window": list(window),
                        "late_min": late_min,
                        "postponed_days": postponed_days,
                        "load_kg_after": round(load_kg, 2),
                        "load_m3_after": round(load_m3, 2),
                    }
                )

            if onboard:
                errors.append(
                    f"[{date_str} | {vid}] Остались недоставленные заказы к концу смены: {sorted(onboard)}"
                )

            if cur_node != depot:
                try:
                    back = trip(cur_node, depot, now_dt, vehicle)
                    back_arrive_dt = now_dt + timedelta(minutes=back["minutes"])
                    v_legs.append(
                        {
                            "from": cur_node,
                            "to": depot,
                            "path": back["path"],
                            "depart_at": format_datetime(now_dt),
                            "arrive_at": format_datetime(back_arrive_dt),
                            "depart_min": _minutes_since_midnight(now_dt, day_midnight),
                            "arrive_min": _minutes_since_midnight(back_arrive_dt, day_midnight),
                            "minutes": back["minutes"],
                            "km": float(back["km"]),
                            "loaded": False,
                            "load_kg": 0.0,
                            "load_m3": 0.0,
                            "onboard_orders": [],
                        }
                    )
                    v_km += float(back["km"])
                    v_empty_km += float(back["km"])
                    v_drive_min += back["minutes"]
                    now_dt = back_arrive_dt
                except ValueError as exc:
                    errors.append(
                        f"[{date_str} | {vid}] Не удалось вернуться в депо из {cur_node} "
                        f"в {format_datetime(now_dt)}: {exc}"
                    )

            if now_dt > hard_limit_dt:
                errors.append(
                    f"[{date_str} | {vid}] Смена завершилась в {format_datetime(now_dt)} "
                    f"(позже лимита {format_datetime(hard_limit_dt)})"
                )

            # Переработки допустимы, но оплачиваются по повышенной ставке (overtime_rub_h)
            v_overtime_min = max(0, int(round((now_dt - shift_end_dt).total_seconds() / 60.0)))
            if v_overtime_min > 0:
                overtime_shifts_count += 1
                total_overtime_min += v_overtime_min
                max_overtime_min = max(max_overtime_min, v_overtime_min)

            v_work_min = int(round((now_dt - shift_start_dt).total_seconds() / 60.0))
            v_regular_min = max(0, v_work_min - v_overtime_min)
            base_rate = float(vehicle["driver_rub_h"])
            overtime_rate = float(vehicle.get("overtime_rub_h", base_rate * 2.0))
            v_fuel_cost = round(v_km * float(vehicle["rub_km"]), 2)
            v_driver_cost = round(
                (v_regular_min / 60.0) * base_rate + (v_overtime_min / 60.0) * overtime_rate,
                2,
            )
            v_late_stops = sum(1 for st in v_stops if st["late_min"] > 0)
            v_total_late = sum(st["late_min"] for st in v_stops)

            total_km += v_km
            loaded_km += v_loaded_km
            empty_km += v_empty_km
            total_fuel_cost_rub += v_fuel_cost
            total_driver_cost_rub += v_driver_cost
            total_work_min += v_work_min
            total_drive_min += v_drive_min
            total_service_min += v_service_min
            total_idle_min += v_idle_min

            vehicle_timelines.append(
                {
                    "day": day_idx,
                    "date": date_str,
                    "vehicle_id": vid,
                    "vehicle_name": vehicle["name"],
                    "vehicle_type": vehicle["type"],
                    "used": True,
                    "shift": [format_datetime(shift_start_dt), format_datetime(shift_end_dt)],
                    "shift_min": [shift_start_min, shift_end_min],
                    "start_min": shift_start_min,
                    "end_min": _minutes_since_midnight(now_dt, day_midnight),
                    "total_km": round(v_km, 2),
                    "loaded_km": round(v_loaded_km, 2),
                    "empty_km": round(v_empty_km, 2),
                    "fuel_cost_rub": v_fuel_cost,
                    "driver_cost_rub": v_driver_cost,
                    "work_min": v_work_min,
                    "drive_min": v_drive_min,
                    "service_min": v_service_min,
                    "idle_min": v_idle_min,
                    "overtime_min": v_overtime_min,
                    "late_stops_count": v_late_stops,
                    "total_late_min": v_total_late,
                    "orders_served": v_orders_delivered,
                    "legs": v_legs,
                    "stops": v_stops,
                }
            )

    # Неназначенные заказы
    for order in orders:
        oid = order["id"]
        if oid not in order_results:
            order_date_str = order_dates[oid]
            order_results[oid] = {
                "order_id": oid,
                "target_date": order_date_str,
                "actual_date": None,
                "target_day": date_to_idx[order_date_str],
                "actual_day": None,
                "postponed_days": 0,
                "vehicle_id": None,
                "pickup_arrive_at": None,
                "pickup_start_at": None,
                "pickup_arrive_min": None,
                "pickup_start_min": None,
                "pickup_window": order["pickup_window"],
                "pickup_late_min": 0,
                "delivery_arrive_at": None,
                "delivery_start_at": None,
                "delivery_arrive_min": None,
                "delivery_start_min": None,
                "delivery_window": order["delivery_window"],
                "delivery_late_min": 0,
                "total_late_min": 0,
                "status": "unassigned",
                "price_rub": float(order["price_rub"]),
            }

    all_order_records = [order_results[o["id"]] for o in orders]
    successful = [r for r in all_order_records if r["status"] == "successful"]
    late = [r for r in all_order_records if r["status"] == "late"]
    postponed = [r for r in all_order_records if r["status"] == "postponed"]
    unassigned = [r for r in all_order_records if r["status"] == "unassigned"]

    total_orders = len(orders)
    successful_count = len(successful)
    late_count = len(late)
    postponed_count = len(postponed)
    unassigned_count = len(unassigned)
    failed_count = total_orders - successful_count

    late_minutes_list = [r["total_late_min"] for r in late]
    total_late_minutes = sum(late_minutes_list)
    max_late_minutes = max(late_minutes_list) if late_minutes_list else 0
    avg_late_on_late = round(total_late_minutes / late_count, 2) if late_count else 0.0

    # Штрафы и довольность клиентов:
    # - в срок: штраф 0 ₽, довольность 100%
    # - опоздание в свой день: штраф 5 ₽/мин (до 100% цены), довольность 100% -> 0% за 180 мин
    # - перенос на другой день: фикс. штраф 500 ₽/день переноса (до 100% цены), довольность 50% (1 д.) / 25% (2 д.)
    # - не взят: штраф 0 ₽, довольность 0%
    total_late_penalty_rub = 0.0
    total_postpone_penalty_rub = 0.0
    satisfaction_sum = 0.0
    for rec in all_order_records:
        if rec["status"] == "successful":
            rec["penalty_rub"] = 0.0
            rec["satisfaction"] = 1.0
        elif rec["status"] == "late":
            penalty = min(rec["price_rub"], round(rec["total_late_min"] * LATE_PENALTY_PER_MIN_RUB, 2))
            rec["penalty_rub"] = penalty
            rec["satisfaction"] = round(max(0.0, 1.0 - rec["total_late_min"] / 180.0), 4)
            total_late_penalty_rub += penalty
        elif rec["status"] == "postponed":
            p_days = max(1, int(rec["postponed_days"]))
            penalty = min(rec["price_rub"], round(POSTPONE_PENALTY_PER_DAY_RUB * p_days, 2))
            rec["penalty_rub"] = penalty
            rec["satisfaction"] = round(0.5 ** p_days, 4)
            total_postpone_penalty_rub += penalty
        else:
            rec["penalty_rub"] = 0.0
            rec["satisfaction"] = 0.0
        satisfaction_sum += rec["satisfaction"]

    total_late_penalty_rub = round(total_late_penalty_rub, 2)
    total_postpone_penalty_rub = round(total_postpone_penalty_rub, 2)
    total_penalty_rub = round(total_late_penalty_rub + total_postpone_penalty_rub, 2)
    customer_satisfaction_pct = round(100.0 * satisfaction_sum / total_orders, 2) if total_orders else 0.0
    meets_satisfaction = customer_satisfaction_pct >= MIN_SATISFACTION_PCT

    revenue_successful = round(sum(r["price_rub"] for r in successful), 2)
    revenue_all_delivered = round(sum(r["price_rub"] for r in successful + late + postponed), 2)
    potential_revenue = round(sum(float(o["price_rub"]) for o in orders), 2)
    total_operating_cost = round(total_fuel_cost_rub + total_driver_cost_rub, 2)
    net_profit_rub = round(revenue_all_delivered - total_penalty_rub - total_operating_cost, 2)

    summary = {
        "planner_name": plan.planner_name,
        "dates": dates,
        "num_days": num_days,
        "valid": len(errors) == 0,
        "errors_count": len(errors),
        "meets_satisfaction": meets_satisfaction,
        "total_orders": total_orders,
        "successful_orders": successful_count,
        "failed_orders": failed_count,
        "late_orders": late_count,
        "postponed_orders": postponed_count,
        "unassigned_orders": unassigned_count,
        "success_rate_pct": round(100.0 * successful_count / total_orders, 2) if total_orders else 0.0,
        "customer_satisfaction_pct": customer_satisfaction_pct,
        "total_late_minutes": total_late_minutes,
        "avg_late_minutes_on_late": avg_late_on_late,
        "max_late_minutes": max_late_minutes,
        "total_late_penalty_rub": total_late_penalty_rub,
        "total_postpone_penalty_rub": total_postpone_penalty_rub,
        "total_penalty_rub": total_penalty_rub,
        "total_km": round(total_km, 2),
        "loaded_km": round(loaded_km, 2),
        "empty_km": round(empty_km, 2),
        "empty_km_ratio_pct": round(100.0 * empty_km / total_km, 2) if total_km > 0 else 0.0,
        "total_fuel_cost_rub": round(total_fuel_cost_rub, 2),
        "total_driver_cost_rub": round(total_driver_cost_rub, 2),
        "total_operating_cost_rub": total_operating_cost,
        "revenue_successful_rub": revenue_successful,
        "revenue_all_delivered_rub": revenue_all_delivered,
        "net_profit_rub": net_profit_rub,
        "potential_revenue_rub": potential_revenue,
        "total_driver_work_min": total_work_min,
        "total_driver_drive_min": total_drive_min,
        "total_driver_service_min": total_service_min,
        "total_driver_idle_min": total_idle_min,
        "driver_idle_ratio_pct": round(100.0 * total_idle_min / total_work_min, 1) if total_work_min else 0.0,
        "total_overtime_min": total_overtime_min,
        "overtime_vehicles_count": overtime_shifts_count,
        "max_overtime_min": max_overtime_min,
        "vehicles_used": len(used_vehicle_ids),
        "fleet_size": len(fleet),
        "compute_time_sec": round(plan.compute_time_sec, 6),
    }

    return {
        "summary": summary,
        "errors": errors,
        "orders": all_order_records,
        "vehicles": vehicle_timelines,
    }
