"""Domain tools for Doggocation Planner."""

from doggocation_planner.tools.hotel_tools import (
    calculate_stay_cost,
    filter_hotels_confirmed_dog_friendly,
    record_hotel_candidates,
    search_demo_hotel_catalog,
)
from doggocation_planner.tools.inquiry_tools import save_booking_inquiry_draft
from doggocation_planner.tools.location_tools import (
    calculate_distance_from_home_city,
    find_nearest_builtin_region,
    locate_hotel_on_map,
)
from doggocation_planner.tools.ranking_tools import (
    rank_hotels_for_trip,
    update_ranking_preferences,
)
from doggocation_planner.tools.rules_tools import (
    get_country_dog_travel_rules,
    record_rule_differences,
)
from doggocation_planner.tools.season_tools import (
    check_travel_period_crowding,
    suggest_quieter_alternative_regions,
    suggest_regions_for_open_destination,
)

__all__ = [
    "calculate_distance_from_home_city",
    "calculate_stay_cost",
    "check_travel_period_crowding",
    "filter_hotels_confirmed_dog_friendly",
    "find_nearest_builtin_region",
    "get_country_dog_travel_rules",
    "locate_hotel_on_map",
    "rank_hotels_for_trip",
    "record_hotel_candidates",
    "record_rule_differences",
    "save_booking_inquiry_draft",
    "search_demo_hotel_catalog",
    "suggest_quieter_alternative_regions",
    "suggest_regions_for_open_destination",
    "update_ranking_preferences",
]
