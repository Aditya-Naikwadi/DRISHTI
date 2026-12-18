"""Geodesic distance, coordinate validation, and text similarity helpers."""

import math
import re


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def validate_coords(lat: float | None, lon: float | None):
    if (lat is None) != (lon is None):
        raise ValueError("Latitude and longitude must be provided together.")
    if lat is not None:
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError("Coordinates out of WGS84 bounds.")
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise ValueError("Coordinates must be finite.")


def jaccard_similarity(a: str, b: str) -> float:
    toks_a = set(re.findall(r"\w+", (a or "").lower()))
    toks_b = set(re.findall(r"\w+", (b or "").lower()))
    if not toks_a or not toks_b:
        return 0.0
    return len(toks_a & toks_b) / len(toks_a | toks_b)


def point_in_bbox(lat: float, lon: float, bbox: list[float]) -> bool:
    if len(bbox) != 4:
        return False
    min_lon, min_lat, max_lon, max_lat = bbox
    return min_lon <= lon <= max_lon and min_lat <= lat <= max_lat
