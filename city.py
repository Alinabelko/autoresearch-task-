"""Дорожная сеть Санкт-Петербурга и готовая маршрутизация A -> B.

Время в заказах и расписаниях задаётся стандартным ISO-форматом ``datetime``
(например, ``"2026-05-18T09:30"``). Функция ``trip(origin, dest, depart_time, vehicle)``
принимает объект ``datetime``, ISO-строку (``"2026-05-18T09:30"`` или ``"09:30"``)
либо число минут от полуночи.
"""
from datetime import datetime
from functools import lru_cache
from heapq import heappop, heappush
import json
from math import ceil
from pathlib import Path
from typing import Any


ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
DEFAULT_CITY_PATH = DATA_DIR / "spb_city.json"
DEFAULT_FLEET_PATH = DATA_DIR / "vehicles.json"


def parse_datetime(value: str | datetime) -> datetime:
    """Преобразует ISO-строку (или ``datetime``) в ``datetime``."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.strip())
    raise ValueError(f"Ожидался datetime или ISO-строка, получено: {value!r}")


def format_datetime(dt: datetime) -> str:
    """Форматирует ``datetime`` в строку ``ГГГГ-ММ-ДДTЧЧ:ММ``."""
    return dt.isoformat(timespec="minutes")


def parse_time(value: str | int | datetime) -> int:
    """Преобразует ``datetime``, строку ``'ЧЧ:ММ'`` / ISO-datetime или int в минуты от полуночи."""
    if isinstance(value, bool):
        raise ValueError(f"Некорректное значение времени: {value!r}")
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        if "T" in s or " " in s:
            dt = datetime.fromisoformat(s)
            return dt.hour * 60 + dt.minute
        parts = s.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"Ожидался формат времени 'ЧЧ:ММ' или ISO datetime, получено: {value!r}")
        hours, mins = int(parts[0]), int(parts[1])
        if hours < 0 or not (0 <= mins < 60):
            raise ValueError(f"Некорректное время: {value!r}")
        return hours * 60 + mins
    raise ValueError(f"Некорректный тип времени: {type(value).__name__}")


def format_time(minute: int) -> str:
    """Форматирует минуты от полуночи в строку ``ЧЧ:ММ``."""
    total = int(minute)
    hours = total // 60
    mins = total % 60
    return f"{hours:02d}:{mins:02d}"


def load_city(path: Path | str = DEFAULT_CITY_PATH) -> dict[str, Any]:
    """Загружает описание дорожного графа Санкт-Петербурга."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_fleet(path: Path | str = DEFAULT_FLEET_PATH) -> list[dict[str, Any]]:
    """Загружает список доступных машин автопарка."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_orders(path: Path | str) -> list[dict[str, Any]]:
    """Загружает список заказов кейса из JSON-файла."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return list(raw["orders"])
    return list(raw)


def load_case(path: Path | str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Загружает кейс целиком: кортеж ``(orders, fleet)``."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        orders = list(raw["orders"])
        fleet = list(raw.get("fleet") or FLEET)
        return orders, fleet
    return list(raw), list(FLEET)


CITY: dict[str, Any] = load_city()
FLEET: list[dict[str, Any]] = load_fleet()
PLACES: dict[str, dict[str, Any]] = {p["id"]: p for p in CITY["places"]}
ROADS: dict[str, dict[str, dict[str, Any]]] = {p["id"]: {} for p in CITY["places"]}
for _road in CITY["roads"]:
    _a, _b = _road["ends"]
    ROADS[_a][_b] = ROADS[_b][_a] = _road

_TRAFFIC_MIN: dict[str, list[tuple[int, float]]] = {}
for _rtype, _sched in CITY["traffic"].items():
    parsed = [(parse_time(end), float(factor)) for end, factor in _sched]
    if parsed and parsed[-1][0] < 1680:
        parsed.append((1680, parsed[-1][1]))
    _TRAFFIC_MIN[_rtype] = parsed


def traffic_factor(road_type: str, depart_time: str | int | datetime) -> float:
    """Возвращает коэффициент скорости дороги в указанное время суток."""
    minute = parse_time(depart_time) % 1440
    schedule = _TRAFFIC_MIN[road_type]
    for end, factor in schedule:
        if minute < end:
            return factor
    return schedule[-1][1]


def _edge_minutes_by_max_kmh(road: dict[str, Any], minute: int, max_kmh: float) -> int:
    """Время проезда ребра с учётом смены пробок прямо во время движения."""
    left = float(road["km"])
    start = minute
    for end, factor in _TRAFFIC_MIN[road["type"]]:
        if end <= minute:
            continue
        speed = min(max_kmh, road["kmh"] * factor) / 60.0
        duration = ceil(left / speed - 1e-10)
        if minute + duration <= end:
            return minute + duration - start
        left -= (end - minute) * speed
        minute = end
    raise ValueError("Поездка выходит за пределы расписания суток")


def edge_minutes(road: dict[str, Any], depart_time: str | int | datetime, vehicle: dict[str, Any]) -> int:
    """Время проезда конкретного участка дороги для указанной машины (в минутах)."""
    return _edge_minutes_by_max_kmh(road, parse_time(depart_time), float(vehicle["max_kmh"]))


@lru_cache(maxsize=250_000)
def _cached_trip(origin: str, dest: str, minute: int, max_kmh: float) -> tuple[int, float, tuple[str, ...]]:
    """Кэшированный поиск кратчайшего по времени маршрута (алгоритм Дейкстры)."""
    if origin not in ROADS or dest not in ROADS:
        raise ValueError(f"Неизвестная точка на карте СПб: origin={origin!r}, dest={dest!r}")
    if not 0 <= minute <= 1560:
        raise ValueError(f"Время выезда вне допустимого диапазона: {format_time(minute)}")
    if origin == dest:
        return 0, 0.0, (origin,)

    queue: list[tuple[int, float, list[str]]] = [(minute, 0.0, [origin])]
    visited: set[str] = set()
    while queue:
        now, km, path = heappop(queue)
        node = path[-1]
        if node in visited:
            continue
        if node == dest:
            return now - minute, round(km, 2), tuple(path)
        visited.add(node)
        for other, road in ROADS[node].items():
            if other not in visited:
                arrival = now + _edge_minutes_by_max_kmh(road, now, max_kmh)
                heappush(queue, (arrival, km + road["km"], path + [other]))
    raise ValueError(f"Точки {origin} и {dest} не связаны дорожной сетью")


def trip(origin: str, dest: str, depart_time: str | int | datetime, vehicle: dict[str, Any]) -> dict[str, Any]:
    """Возвращает время (мин), расстояние (км) и путь между двумя точками СПб.

    Учитывает ограничение скорости машины и пробки в Санкт-Петербурге
    (включая перегруженность мостов через Неву и разницу скоростей КАД/ЗСД).
    Параметр ``depart_time`` принимает ``datetime``, ISO-строку или минуты от полуночи.
    """
    minutes, km, path = _cached_trip(origin, dest, parse_time(depart_time), float(vehicle["max_kmh"]))
    return {"minutes": minutes, "km": km, "path": list(path)}
