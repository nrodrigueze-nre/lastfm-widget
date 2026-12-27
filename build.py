"""Build data.json: a summary of one public Last.fm profile, read by a phone widget.

The API key comes from the environment (a GitHub Actions secret) and is never written to a file.
"""
import json
import os
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

USER = "lartzrodriguez"
ZONE = ZoneInfo("America/Vancouver")
LASTFM = os.environ.get("LASTFM_URL", "https://ws.audioscrobbler.com/2.0/")
BRAINZ = os.environ.get("BRAINZ_URL", "https://musicbrainz.org/ws/2/artist")
AGENT = "lastfm-widget/1.0 (https://github.com/nrodrigueze-nre/lastfm-widget)"
PERIODS = {"week": "7day", "month": "1month", "quarter": "3month", "half": "6month", "year": "12month", "all": "overall"}
SHOWN = 8            # rows on a page of the widget
DEEP = 40            # artists that count for genres and countries
LOOKUP_SECONDS = 120 # time for new artists in one run; the next run goes on from there
NO_COVER = "2a96cbd8b46e442fc41c2b86b821562f"  # Last.fm's grey star
DULL = {"seen live", "favorites", "favourites", "spanish", "espanol", "latin", "latino", "all", "male vocalists",
        "female vocalists", "music", "under 2000 listeners", "colombia", "mexico", "puerto rico", "venezuela"}


def get(url, params, tries=3, wait=30):
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"User-Agent": AGENT})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=wait) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != 429:
                try:
                    detail = json.load(error).get("message", "")
                except ValueError:
                    detail = ""
                raise RuntimeError(f"HTTP {error.code} {detail}") from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError("no answer after several tries")


def lastfm(method, **params):
    reply = get(LASTFM, {"method": method, "api_key": KEY, "format": "json", **params})
    if "error" in reply:
        raise RuntimeError(f"Last.fm error {reply['error']}: {reply.get('message', '')}")
    return reply


def many(value):
    """Last.fm gives a single item as an object, not as a list."""
    return value if isinstance(value, list) else [value] if value else []


def plain(text):
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn").strip()


def cover(item):
    by_size = {i.get("size"): i.get("#text", "") for i in many(item.get("image"))}
    url = by_size.get("large") or by_size.get("medium") or ""
    return "" if NO_COVER in url or not url.startswith("https://") else url


def name_of(value):
    return value.get("name") or value.get("#text") or "" if isinstance(value, dict) else value or ""


def plays(start, end):
    reply = lastfm("user.getRecentTracks", user=USER, limit=1, **{"from": int(start.timestamp()), "to": int(end.timestamp()) - 1})
    return int(reply["recenttracks"]["@attr"]["total"])


def recent_month(start):
    """Times of all plays since start, at most 25 pages of 200."""
    times = []
    for page in range(1, 26):
        box = lastfm("user.getRecentTracks", user=USER, limit=200, page=page, **{"from": int(start.timestamp())})["recenttracks"]
        times += [datetime.fromtimestamp(int(t["date"]["uts"]), ZONE) for t in many(box.get("track")) if t.get("date")]
        if page >= int(box["@attr"].get("totalPages", 1)):
            break
    return times


def genre(artist):
    tags = many(lastfm("artist.getTopTags", artist=artist, autocorrect=1).get("toptags", {}).get("tag"))
    for tag in tags[:10]:
        label = plain(tag["name"])
        if label not in DULL and label != plain(artist) and not label[:1].isdigit():
            return label
    return ""


def artist_cover(artist, images):
    """Last.fm gives no artist photos to apps, so this is the cover of the artist's top album."""
    key = "artist|" + artist
    if key not in images:
        albums = many(lastfm("artist.getTopAlbums", artist=artist, autocorrect=1, limit=5).get("topalbums", {}).get("album"))
        images[key] = next((c for c in map(cover, albums) if c), "")
    return images[key]


def track_cover(artist, track, images):
    key = "track|" + artist + "|" + track
    if key not in images:
        try:
            found = lastfm("track.getInfo", artist=artist, track=track, autocorrect=1).get("track", {})
        except RuntimeError as error:
            if "not found" not in str(error).lower():
                raise
            found = {}
        images[key] = cover(found.get("album") or {})
    return images[key] or artist_cover(artist, images)


def times_played(artist, track):
    """How often the user has played this track in all, or 0 if Last.fm does not say."""
    try:
        found = lastfm("track.getInfo", artist=artist, track=track, username=USER, autocorrect=1).get("track", {})
        return int(found.get("userplaycount") or 0)
    except (RuntimeError, ValueError) as error:
        print("no play count:", error)
        return 0


def pictured(function, *names):
    """A missing cover never stops the run: the widget then draws an icon."""
    try:
        return function(*names)
    except (RuntimeError, KeyError, TypeError) as error:
        print("no cover:", error)
        return ""


def country(artist):
    time.sleep(1.1)  # MusicBrainz allows one request a second
    quoted = artist.replace("\\", "").replace('"', "")
    found = get(BRAINZ, {"query": f'artist:"{quoted}"', "fmt": "json", "limit": 3}, tries=1, wait=8).get("artists", [])
    for match in found:
        if int(match.get("score", 0)) >= 90 and match.get("country"):
            return match["country"]
    return ""


def build(now, known, images):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    info = lastfm("user.getInfo", user=USER)["user"]
    since = datetime.fromtimestamp(int(info["registered"]["unixtime"]), ZONE)
    data = {"at": int(now.timestamp() * 1000), "user": USER, "plays": int(info["playcount"]), "p": {}}

    latest = lastfm("user.getRecentTracks", user=USER, limit=SHOWN + 1)["recenttracks"]
    data["rec"] = []
    for t in many(latest.get("track")):
        if t.get("date"):  # the song that is playing has no date yet
            data["rec"].append({"n": t["name"], "a": name_of(t["artist"]), "i": cover(t), "t": int(t["date"]["uts"]) * 1000})
    data["rec"] = data["rec"][:SHOWN]
    for t in data["rec"]:
        t["k"] = times_played(t["a"], t["n"])

    tops = {}
    for key, period in PERIODS.items():
        ask = {"user": USER, "period": period}
        tops[key] = many(lastfm("user.getTopArtists", limit=DEEP, **ask)["topartists"].get("artist"))
        artists = lastfm("user.getTopArtists", limit=1, **ask)["topartists"]["@attr"]
        tracks = many(lastfm("user.getTopTracks", limit=SHOWN, **ask)["toptracks"].get("track"))
        albums = many(lastfm("user.getTopAlbums", limit=SHOWN, **ask)["topalbums"].get("album"))
        data["p"][key] = {
            "tr": [{"n": t["name"], "a": name_of(t["artist"]), "c": int(t["playcount"])} for t in tracks],
            "ar": [{"n": a["name"], "c": int(a["playcount"])} for a in tops[key][:SHOWN]],
            "al": [{"n": a["name"], "a": name_of(a["artist"]), "c": int(a["playcount"]), "i": cover(a)} for a in albums],
            "na": int(artists["total"]),
        }

    # Plays by day, month and year, and by hour of the day
    first = today - timedelta(days=29)
    times = recent_month(first)
    by_day = Counter(t.date() for t in times)
    days = [(first + timedelta(days=i)).date() for i in range(30)]
    data["p"]["month"]["act"] = [[f"{d.day}/{d.month}", by_day[d]] for d in days]
    data["p"]["week"]["act"] = data["p"]["month"]["act"][-7:]
    for key, span in (("week", 7), ("month", 30)):
        hours = Counter(t.hour for t in times if t.date() in days[-span:])
        data["p"][key]["hr"] = [hours[h] for h in range(24)]

    # 90 and 180 days in steps of 6 days, so that both charts end today
    steps = []
    for i in range(30, 0, -1):
        start, end = today + timedelta(days=1 - 6 * i), today + timedelta(days=7 - 6 * i)
        steps.append([f"{start.day}/{start.month}", plays(start, end)])
    data["p"]["half"]["act"], data["p"]["quarter"]["act"] = steps, steps[-15:]

    months, edge = [], today.replace(day=1)
    for _ in range(12):
        after = (edge + timedelta(days=32)).replace(day=1)
        months.insert(0, [f"{edge.month}/{edge.year % 100:02d}", plays(edge, after)])
        edge = (edge - timedelta(days=1)).replace(day=1)
    data["p"]["year"]["act"] = months
    january = lambda y: datetime(y, 1, 1, tzinfo=ZONE)
    data["p"]["all"]["act"] = [[str(y), plays(january(y), january(y + 1))] for y in range(since.year, now.year + 1)]
    for key in PERIODS:
        data["p"][key]["tot"] = data["plays"] if key == "all" else sum(n for _, n in data["p"][key]["act"])

    for key in PERIODS:
        for t in data["p"][key]["tr"]:
            t["i"] = pictured(track_cover, t["a"], t["n"], images)
        for a in data["p"][key]["ar"]:
            a["i"] = pictured(artist_cover, a["n"], images)

    # Genres and countries, weighed by plays
    wanted = list(dict.fromkeys(a["name"] for key in PERIODS for a in tops[key]))
    end, misses = time.monotonic() + LOOKUP_SECONDS, 0
    for artist in [a for a in wanted if len(known.get(a, {})) < 2]:  # kept in artists.json
        if time.monotonic() > end:
            break
        entry = known.setdefault(artist, {})
        try:
            if "g" not in entry:
                entry["g"] = genre(artist)
            if misses < 25:
                entry["c"] = country(artist)
        except (RuntimeError, KeyError) as error:
            misses += 1
            print("skipped one artist:", error)
    for key in PERIODS:
        for field, name in (("g", "ge"), ("c", "co")):
            sums = Counter()
            for a in tops[key]:
                label = known.get(a["name"], {}).get(field)
                if label:
                    sums[label] += int(a["playcount"])
            data["p"][key][name] = [{"n": n, "c": c} for n, c in sums.most_common(SHOWN)]
        for a in data["p"][key]["ar"]:
            a["g"] = known.get(a["n"], {}).get("g", "")
    return data


if __name__ == "__main__":
    KEY = os.environ.get("LASTFM_API_KEY", "").strip()
    if not KEY:
        sys.exit("The secret LASTFM_API_KEY is missing: add it under Settings > Secrets and variables > Actions.")
    store = Path("artists.json")
    known = json.loads(store.read_text("utf-8")) if store.exists() else {}
    started = time.monotonic()
    pictures = Path("images.json")
    images = json.loads(pictures.read_text("utf-8")) if pictures.exists() else {}
    result = build(datetime.now(ZONE), known, images)
    pictures.write_text(json.dumps(images, ensure_ascii=False, indent=0, sort_keys=True), "utf-8")
    store.write_text(json.dumps(known, ensure_ascii=False, indent=0, sort_keys=True), "utf-8")
    Path("data.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print("wrote data.json:", {k: v["tot"] for k, v in result["p"].items()}, "recent:", len(result["rec"]),
          "artists known:", len(known), "seconds:", round(time.monotonic() - started))
