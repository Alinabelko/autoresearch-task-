"""Контракт (интерфейс) системы планирования доставок компании «Невский Экспресс».

Любой алгоритм студента должен наследоваться от ``BasePlanner`` и реализовывать
метод ``plan(orders, fleet, city, dates) -> Plan``, возвращающий список смен ``Shift``
на 3-дневный горизонт.
"""
from abc import ABC, abstractmethod
import copy
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import time
from typing import Any, Literal


ActionType = Literal["pickup", "delivery"]


def _normalize_datetime(value: str | datetime) -> str:
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    return str(value).strip()


@dataclass
class Stop:
    """Одна остановка машины внутри смены: забор или доставка конкретного заказа."""

    order_id: str
    action: ActionType

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "action": self.action,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Stop":
        return cls(
            order_id=str(data["order_id"]),
            action=data["action"],
        )


@dataclass
class Shift:
    """Одна смена конкретной машины: дата и время выезда из депо + список остановок.

    Attributes:
        vehicle_id: ID машины (например, ``"G01"`` или ``"T07"``).
        start: дата и время старта смены (``datetime`` или ISO-строка ``"2026-05-18T08:00"``).
            Должно попадать в ``vehicle["shift_start_bounds"]``.
        stops: упорядоченный список остановок ``Stop`` в рамках этой смены.
    """

    vehicle_id: str
    start: str | datetime
    stops: list[Stop] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "vehicle_id": self.vehicle_id,
            "start": _normalize_datetime(self.start),
            "stops": [stop.to_dict() for stop in self.stops],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Shift":
        return cls(
            vehicle_id=str(data["vehicle_id"]),
            start=str(data["start"]),
            stops=[Stop.from_dict(item) for item in data.get("stops", [])],
        )


@dataclass
class Plan:
    """План работы автопарка на 3-дневный период: список смен ``Shift``."""

    shifts: list[Shift] = field(default_factory=list)
    planner_name: str = "UnknownPlanner"
    compute_time_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "planner_name": self.planner_name,
            "compute_time_sec": round(self.compute_time_sec, 6),
            "shifts": [shift.to_dict() for shift in self.shifts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        shifts = [Shift.from_dict(item) for item in data.get("shifts", [])]
        return cls(
            shifts=shifts,
            planner_name=str(data.get("planner_name", "UnknownPlanner")),
            compute_time_sec=float(data.get("compute_time_sec", 0.0)),
        )

    def save(self, path: Path | str) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | str) -> "Plan":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


class BasePlanner(ABC):
    """Абстрактный базовый класс алгоритма планирования доставок."""

    name: str = "BasePlanner"

    @abstractmethod
    def plan(
        self,
        orders: list[dict[str, Any]],
        fleet: list[dict[str, Any]],
        city: dict[str, Any],
        dates: list[str],
    ) -> Plan:
        """Строит план смен и маршрутов для автопарка на 3-дневный период.

        Args:
            orders: список заказов периода, отсортированный по началу окна забора.
            fleet: список машин автопарка с ограничениями, тарифами и параметрами смен.
            city: граф Санкт-Петербурга (точки, дороги, депо, пробки).
            dates: отсортированный список дат горизонта планирования (``["2026-05-18", ...]``).

        Returns:
            Объект ``Plan`` со списком смен ``Shift``.
        """


def _strip_city_geometry(city: dict[str, Any]) -> dict[str, Any]:
    """Возвращает копию графа города без массивов geometry (нужных только для карты)."""
    clean = {k: copy.deepcopy(v) for k, v in city.items() if k != "roads"}
    clean["roads"] = [
        {k: copy.deepcopy(v) for k, v in road.items() if k != "geometry"}
        for road in city.get("roads", [])
    ]
    return clean


def run_planner(
    planner: BasePlanner,
    orders: list[dict[str, Any]],
    fleet: list[dict[str, Any]],
    city: dict[str, Any],
) -> Plan:
    """Запускает планировщик на изолированных копиях данных и замеряет чистое время работы."""
    dates = sorted({str(o["pickup_window"][0])[:10] for o in orders})
    orders_copy = copy.deepcopy(orders)
    fleet_copy = copy.deepcopy(fleet)
    city_copy = _strip_city_geometry(city)

    start = time.perf_counter()
    plan = planner.plan(orders=orders_copy, fleet=fleet_copy, city=city_copy, dates=dates)
    elapsed = time.perf_counter() - start
    plan.compute_time_sec = round(elapsed, 6)
    if not plan.planner_name or plan.planner_name == "UnknownPlanner":
        plan.planner_name = getattr(planner, "name", planner.__class__.__name__)
    return plan
