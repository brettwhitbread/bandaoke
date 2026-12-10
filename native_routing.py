"""Translate saved song assignments into native output channels."""
import re

DESTINATION = re.compile(r"SQ USB ([1-9]|[12][0-9]|3[0-2])", re.IGNORECASE)


def split_source(path, side):
    return f"split:{side}:{path}"


def apply_sq_routes(tracks, assignments):
    routes = {}
    occupied = set()
    available = {track["source"] for track in tracks}
    for assignment in assignments:
        text = assignment.get("destination", "").strip()
        found = DESTINATION.fullmatch(text)
        if not found:
            if text.upper().startswith("SQ USB"):
                raise ValueError(f"Invalid destination {text!r}. Use SQ USB 1 through SQ USB 32.")
            continue
        source = assignment["source"]
        destination = int(found[1])
        if source not in available:
            raise ValueError(f"SQ destination {destination} has no matching audio source")
        if destination in occupied:
            raise ValueError(f"SQ USB {destination} is assigned more than once")
        routes.setdefault(source, []).append(destination)
        occupied.add(destination)
    if not occupied:
        raise ValueError("Assign at least one audio source to SQ USB 1–32 in Song Assignments")
    return [{**track, "outputs": routes[track["source"]]} for track in tracks
            if track["source"] in routes], max(occupied)
