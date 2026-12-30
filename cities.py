"""Fixed city catalog. Discovery stores city_id only; search uses city centers."""

from math import atan2, cos, radians, sin, sqrt
from typing import Optional

CITIES = {
    "ann_arbor_mi": {"city": "Ann Arbor", "region": "Michigan", "country": "US", "lat": 42.2808, "lng": -83.7430},
    "detroit_mi": {"city": "Detroit", "region": "Michigan", "country": "US", "lat": 42.3314, "lng": -83.0458},
    "chicago_il": {"city": "Chicago", "region": "Illinois", "country": "US", "lat": 41.8781, "lng": -87.6298},
    "new_york_ny": {"city": "New York", "region": "New York", "country": "US", "lat": 40.7128, "lng": -74.0060},
    "los_angeles_ca": {"city": "Los Angeles", "region": "California", "country": "US", "lat": 34.0522, "lng": -118.2437},
    "austin_tx": {"city": "Austin", "region": "Texas", "country": "US", "lat": 30.2672, "lng": -97.7431},
    "atlanta_ga": {"city": "Atlanta", "region": "Georgia", "country": "US", "lat": 33.7490, "lng": -84.3880},
    "seattle_wa": {"city": "Seattle", "region": "Washington", "country": "US", "lat": 47.6062, "lng": -122.3321},
    "denver_co": {"city": "Denver", "region": "Colorado", "country": "US", "lat": 39.7392, "lng": -104.9903},
    "miami_fl": {"city": "Miami", "region": "Florida", "country": "US", "lat": 25.7617, "lng": -80.1918},
    "toronto_on": {"city": "Toronto", "region": "Ontario", "country": "CA", "lat": 43.6532, "lng": -79.3832},
    "london_uk": {"city": "London", "region": "England", "country": "GB", "lat": 51.5074, "lng": -0.1278},
}

ALLOWED_RADIUS_KM = {25, 50, 100, 250}


def get_city(city_id: Optional[str]) -> Optional[dict]:
    if not city_id:
        return None
    return CITIES.get(city_id)


def city_public(city_id: Optional[str]) -> Optional[dict]:
    city = get_city(city_id)
    if not city:
        return None
    return {
        "city_id": city_id,
        "city": city["city"],
        "region": city["region"],
        "country": city["country"],
    }


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlng = radians(lng2 - lng1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlng / 2) ** 2
    return 2 * r * atan2(sqrt(a), sqrt(1 - a))


def cities_within_radius(origin_city_id: str, radius_km: int) -> list[str]:
    origin = get_city(origin_city_id)
    if not origin:
        return []
    nearby = []
    for city_id, city in CITIES.items():
        if haversine_km(origin["lat"], origin["lng"], city["lat"], city["lng"]) <= radius_km:
            nearby.append(city_id)
    return nearby
