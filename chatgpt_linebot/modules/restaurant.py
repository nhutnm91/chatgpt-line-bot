"""Nearby restaurant discovery via SerpAPI Google Maps engine."""
from __future__ import annotations

import math
from typing import Optional

from serpapi import GoogleSearch


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class RestaurantFinder:
    """Find restaurants around a coordinate using SerpAPI's google_maps engine."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def search(
        self,
        latitude: float,
        longitude: float,
        keyword: str = "restaurant",
        zoom: int = 15,
        limit: int = 10,
    ) -> list[dict]:
        """Search nearby restaurants.

        SerpAPI's `ll` parameter accepts `@lat,lng,zoomz` (the trailing `z` is required).
        """
        params = {
            "engine": "google_maps",
            "q": keyword,
            "ll": f"@{latitude},{longitude},{zoom}z",
            "type": "search",
            "api_key": self.api_key,
        }

        search = GoogleSearch(params)
        results = search.get_dict()
        local_results = results.get("local_results") or []

        items: list[dict] = []
        for r in local_results[:limit]:
            gps = r.get("gps_coordinates") or {}
            r_lat = gps.get("latitude")
            r_lng = gps.get("longitude")
            distance_km: Optional[float] = None
            if r_lat is not None and r_lng is not None:
                distance_km = round(_haversine_km(latitude, longitude, r_lat, r_lng), 2)

            place_id = r.get("place_id") or ""
            address = r.get("address", "")
            name = r.get("title", "")
            maps_link = (
                r.get("place_id_search")
                or r.get("link")
                or f"https://www.google.com/maps/search/?api=1&query={r_lat},{r_lng}&query_place_id={place_id}"
            )

            items.append(
                {
                    "name": name,
                    "rating": r.get("rating"),
                    "reviews": r.get("reviews"),
                    "price": r.get("price"),
                    "type": r.get("type"),
                    "address": address,
                    "phone": r.get("phone"),
                    "hours": r.get("hours") or r.get("open_state"),
                    "thumbnail": r.get("thumbnail"),
                    "latitude": r_lat,
                    "longitude": r_lng,
                    "distance_km": distance_km,
                    "maps_url": maps_link,
                    "place_id": place_id,
                }
            )

        items.sort(key=lambda x: (x["distance_km"] is None, x["distance_km"] or 0))
        return items


def format_restaurants_text(restaurants: list[dict]) -> str:
    """Plain-text fallback used when Flex Message isn't appropriate."""
    if not restaurants:
        return "Không tìm thấy quán ăn nào gần vị trí của bạn."

    lines = ["🍽️ Quán ăn gần bạn:\n"]
    for i, r in enumerate(restaurants, 1):
        rating = f"⭐ {r['rating']}" if r.get("rating") else ""
        reviews = f" ({r['reviews']} đánh giá)" if r.get("reviews") else ""
        dist = f" · {r['distance_km']} km" if r.get("distance_km") is not None else ""
        lines.append(f"{i}. {r['name']} {rating}{reviews}{dist}")
        if r.get("address"):
            lines.append(f"   📍 {r['address']}")
        if r.get("maps_url"):
            lines.append(f"   🔗 {r['maps_url']}")
    return "\n".join(lines)
