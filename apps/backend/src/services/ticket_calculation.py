"""Shared request fields and validation for ticket preview and purchase."""

from fastapi import HTTPException
from pydantic import BaseModel

from scripts.simulator_calculator import calculate_multi_all, parse_pass_types, validate_items


class BetItemRequest(BaseModel):
    match_id: int
    play_type: str = "spf"
    option_code: str
    option_name: str
    sp_value: float
    handicap: float | None = None
    is_dan: bool = False
    is_single_allowed: bool = True
    is_pass_allowed: bool = True


def calculate_ticket(items: list[dict], pass_type: str, multiple: int) -> dict:
    types = parse_pass_types(pass_type)
    errors = [error for label in types for error in validate_items(items, label)]
    if errors:
        raise HTTPException(status_code=400, detail={"errors": errors})
    try:
        return calculate_multi_all(items, types, multiple)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
