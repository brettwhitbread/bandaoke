"""Channel assignments and revision recovery for the existing song packages."""
import json

from native_routing import split_source


class RevisionConflict(ValueError):
    pass


def sources_for(song):
    sources = {}
    for media in song.get("files", []):
        path = media["path"]
        sources[path] = path.partition("/")[2]
    project = song.get("project") or song.get("preparation") or {}
    if isinstance(project, str):
        project = json.loads(project)
    if not isinstance(project, dict):
        project = {}
    for track in project.get("tracks") or []:
        path = "audio/" + (track.get("fileName") or "")
        side = track.get("channel")
        if path in sources and track.get("split") and side in ("L", "R"):
            sources[split_source(path, side)] = f"{sources[path]} ({side})"
    flow = project.get("gpInstrumentFlow") or {}
    arrangements = flow.get("tracks", []) if isinstance(flow, dict) else []
    for arrangement in arrangements:
        if isinstance(arrangement, dict) and arrangement.get("id"):
            key = "arrangement:" + str(arrangement["id"])
            sources[key] = str(arrangement.get("name") or arrangement.get("track") or key)
    for arrangement in song.get("arrangements", []):
        if isinstance(arrangement, dict) and arrangement.get("id"):
            key = "arrangement:" + str(arrangement["id"])
            sources[key] = str(arrangement.get("name") or key)
    if (project.get("rhythmGuitar") or {}).get("pins"):
        sources["arrangement:rhythm-pins"] = "Rhythm guitar chord pins"
    return sources


def assignment_view(song):
    return {
        "id": song["id"],
        "revision": song["revision"],
        "sources": [{"id": key, "name": name} for key, name in sources_for(song).items()],
        "channels": song.get("channel_assignments", []),
    }


def require_revision(song, revision):
    if type(revision) is not int or song["revision"] != revision:
        raise RevisionConflict("Song changed since last load. Reload before saving.")


def save_assignments(store, payload):
    with store.lock:
        song = store.get(payload["id"])
        require_revision(song, payload["revision"])
        channels = payload["channels"]
        if not isinstance(channels, list) or len(channels) > 128:
            raise ValueError("Expected at most 128 channels")
        sources = sources_for(song)
        old_pairs = {(c["name"].casefold(), c["source"]) for c in song.get("channel_assignments", [])}
        names = set()
        clean = []
        for channel in channels:
            name = channel["name"].strip()
            source = channel["source"]
            destination = channel.get("destination", "").strip()
            folded = name.casefold()
            if not name or len(name) > 120 or folded in names:
                raise ValueError("Channel names must be unique and 1–120 characters")
            if source not in sources and (folded, source) not in old_pairs:
                raise ValueError("Unknown assignment source")
            if len(destination) > 120:
                raise ValueError("Output destination exceeds 120 characters")
            clean.append(dict(name=name, source=source, destination=destination))
            names.add(folded)
        if clean == song.get("channel_assignments", []):
            return assignment_view(song)
        song.update(channel_assignments=clean, expected_revision=song["revision"])
        return assignment_view(store.save(song))


def song_history(store, sid):
    with store.lock:
        song = store.get(sid)
        folder = store.songs / song["id"] / "history"
        prev=store.previous(sid)
        return sorted(
            {int(path.stem) for path in folder.glob("*.json")
             if path.stem.isascii() and path.stem.isdecimal() and int(path.stem) < song["revision"]} | ({prev["revision"]} if prev else set()),
            reverse=True,
        )


def restore_song(store, payload):
    with store.lock:
        song = store.get(payload["id"])
        require_revision(song, payload["revision"])
        target = payload["restore_revision"]
        if type(target) is not int or target not in song_history(store, song["id"]):
            raise ValueError("Historical revision not found")
        path = store.songs / song["id"] / "history" / f"{target:06}.json"
        previous = store.previous(song["id"])
        if not previous or previous["revision"] != target:
            previous = json.loads(path.read_text(encoding="utf-8"))
        if previous.get("id") != song["id"] or previous.get("revision") != target:
            raise ValueError("Historical revision does not match the song")
        if not {entry["path"]: entry["sha256"] for entry in previous.get("files", [])}.items() <= {
            entry["path"]: entry["sha256"] for entry in song["files"]
        }.items():
            raise ValueError("Historical revision requires media missing from the current song")
        # Write the previous document as a new revision. Keep the current media inventory.
        previous["files"] = song["files"]
        store._write_song(previous,song["revision"])
        return assignment_view(previous)
