"""Базовый планировщик компании «Невский Экспресс» (baseline).

Простая жадная реализация:
- все машины выходят на смену в 07:00;
- каждая машина везёт по одному заказу за рейс (без консолидации);
- перебор машин идёт с конца списка;
- допускаются переработки до +90 мин сверх смены, не влезшие заказы переносятся на следующий день.
"""
from datetime import datetime, timedelta
from typing import Any

from city import parse_datetime, trip
from solver_interface import BasePlanner, Plan, Shift, Stop


class LegacyNaivePlanner(BasePlanner):
    """Базовый планировщик (baseline)."""

    name = "LegacyNaivePlanner"

    def plan(
        self,
        orders: list[dict[str, Any]],
        fleet: list[dict[str, Any]],
        city: dict[str, Any],
        dates: list[str],
    ) -> Plan:
        depot = city["depot"]
        date_to_idx = {d: i for i, d in enumerate(dates)}

        shifts_map: dict[tuple[str, str], Shift] = {}
        state: dict[tuple[str, str], tuple[str, datetime]] = {}
        shift_ends: dict[tuple[str, str], datetime] = {}

        for v in fleet:
            vid = v["id"]
            for d_str in dates:
                start_dt = parse_datetime(f"{d_str}T07:00")
                shifts_map[(d_str, vid)] = Shift(vehicle_id=vid, start=start_dt, stops=[])
                state[(d_str, vid)] = (depot, start_dt)
                shift_ends[(d_str, vid)] = start_dt + timedelta(minutes=int(v["shift_duration_min"]))

        fleet_order = list(reversed(fleet))

        for order in orders:
            oid = order["id"]
            p_win_start = parse_datetime(order["pickup_window"][0])
            d_win_start = parse_datetime(order["delivery_window"][0])
            order_date = p_win_start.date().isoformat()
            start_day_idx = date_to_idx[order_date]
            weight = float(order["weight_kg"])
            volume = float(order["volume_m3"])
            pickup = order["pickup"]
            delivery = order["delivery"]
            load_td = timedelta(minutes=int(order["loading_min"]))
            unload_td = timedelta(minutes=int(order["unloading_min"]))

            placed = False
            for d_str in dates[start_day_idx:]:
                for vehicle in fleet_order:
                    vid = vehicle["id"]
                    if weight > float(vehicle["max_kg"]) or volume > float(vehicle["max_m3"]):
                        continue

                    cur_node, cur_dt = state[(d_str, vid)]
                    hard_cutoff = shift_ends[(d_str, vid)] + timedelta(minutes=90)

                    try:
                        to_pickup = trip(cur_node, pickup, cur_dt, vehicle)
                        arrive_pickup = cur_dt + timedelta(minutes=to_pickup["minutes"])
                        t_start_pickup = max(arrive_pickup, p_win_start) if d_str == order_date else arrive_pickup
                        t_after_pickup = t_start_pickup + load_td

                        to_delivery = trip(pickup, delivery, t_after_pickup, vehicle)
                        arrive_delivery = t_after_pickup + timedelta(minutes=to_delivery["minutes"])
                        t_start_delivery = max(arrive_delivery, d_win_start) if d_str == order_date else arrive_delivery
                        t_after_delivery = t_start_delivery + unload_td

                        back_to_depot = trip(delivery, depot, t_after_delivery, vehicle)
                        t_finish = t_after_delivery + timedelta(minutes=back_to_depot["minutes"])
                    except ValueError:
                        continue

                    if t_finish <= hard_cutoff:
                        shift = shifts_map[(d_str, vid)]
                        shift.stops.append(Stop(order_id=oid, action="pickup"))
                        shift.stops.append(Stop(order_id=oid, action="delivery"))
                        state[(d_str, vid)] = (delivery, t_after_delivery)
                        placed = True
                        break
                if placed:
                    break

        active_shifts = [s for s in shifts_map.values() if s.stops]
        return Plan(shifts=active_shifts, planner_name=self.name)
