"""Media tools (Stage 8, part 3): search and play media.

Opens YouTube search results in the default browser. If a YouTube Data API key
is configured, real search results are returned; otherwise it deep-links a
search, which is what a JARVIS-style assistant needs most of the time.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from security.permissions import Risk
from tools.base import Tool

_API_KEY = ""


def configure(api_key: str) -> None:
    global _API_KEY
    _API_KEY = api_key or ""


def search_media(query: str, kind: str = "video", max_results: int = 5) -> list[dict]:
    if _API_KEY:
        q = urllib.parse.urlencode(
            {"part": "snippet", "q": query, "maxResults": max_results,
             "type": kind, "key": _API_KEY}
        )
        try:
            with urllib.request.urlopen(
                f"https://www.googleapis.com/youtube/v3/search?{q}", timeout=15
            ) as r:
                data = json.load(r)
            return [
                {
                    "title": item["snippet"]["title"],
                    "channel": item["snippet"]["channelTitle"],
                    "id": item["id"].get("videoId", ""),
                    "url": f"https://youtu.be/{item['id'].get('videoId', '')}",
                }
                for item in data.get("items", [])
            ]
        except Exception as exc:
            return [{"error": str(exc)}]
    return [{
        "query": query,
        "url": "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query),
    }]


def play_media(query: str) -> str:
    results = search_media(query)
    if results and results[0].get("url"):
        url = results[0]["url"]
    else:
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    webbrowser.open(url)
    return f"playing '{query}' from {url}"


def play_local(path: str) -> str:
    p = Path(path).expanduser()
    if not p.exists():
        return f"file not found: {p}"
    webbrowser.open(p.resolve().as_uri())
    return f"opened media {p}"


def build_media_tools() -> list[Tool]:
    return [
        Tool("search_media", "Search YouTube for a video or song.", Risk.SAFE, search_media),
        Tool("play_media", "Play a video or song by searching for it.", Risk.SAFE, play_media),
        Tool("play_local", "Play a local media file.", Risk.SAFE, play_local),
    ]
