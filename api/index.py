import json
import os
import re
from urllib.parse import parse_qs

from src.spotify import Spotify
from src.spotify_exception import SpotifyException

TRACK_URL_REGEX = re.compile(r"[\bhttps://open.\b]*spotify[\b.com\b]*[/:]*track[/:]*([A-Za-z0-9]+)")


def _build_response(status, payload):
    body = json.dumps(payload).encode("utf-8")
    headers = [
        ("Access-Control-Allow-Origin", "*"),
        ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
        ("Access-Control-Allow-Headers", "Content-Type"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
    ]
    return status, headers, body


def _make_response(spotify, lyrics_data, response_format):
    lyrics_lines = lyrics_data["lyrics"]["lines"]
    if response_format == "lrc":
        lines = spotify.get_lrc_lyrics(lyrics_lines)
    elif response_format == "srt":
        lines = spotify.get_srt_lyrics(lyrics_lines)
    elif response_format == "raw":
        lines = spotify.get_raw_lyrics(lyrics_lines)
    else:
        lines = lyrics_lines
    return {
        "error": False,
        "syncType": lyrics_data["lyrics"]["syncType"],
        "lines": lines,
    }


def app(environ, start_response):
    if environ.get("REQUEST_METHOD", "").upper() == "OPTIONS":
        status, headers, body = _build_response("204 No Content", {})
        start_response(status, headers)
        return [body]

    query_params = parse_qs(environ.get("QUERY_STRING", ""))
    track_id = (query_params.get("trackid") or [None])[0]
    url = (query_params.get("url") or [None])[0]
    response_format = (query_params.get("format") or [None])[0]

    if not track_id and not url:
        status, headers, body = _build_response(
            "400 Bad Request",
            {
                "error": True,
                "message": "url or trackid parameter is required!",
                "usage": "https://github.com/akashrchandran/spotify-lyrics-api",
            },
        )
        start_response(status, headers)
        return [body]

    if url:
        match = TRACK_URL_REGEX.search(url)
        track_id = match.group(1) if match else None
        if not track_id:
            status, headers, body = _build_response(
                "400 Bad Request",
                {
                    "error": True,
                    "message": "Invalid Spotify track URL.",
                    "usage": "https://github.com/akashrchandran/spotify-lyrics-api",
                },
            )
            start_response(status, headers)
            return [body]

    try:
        spotify = Spotify(os.getenv("SP_DC"))
        spotify.check_token_expire()
        lyrics_data = spotify.get_lyrics(track_id=track_id)
        payload = _make_response(spotify, lyrics_data, response_format)
        status, headers, body = _build_response("200 OK", payload)
        start_response(status, headers)
        return [body]
    except SpotifyException as exc:
        status_code = exc.status_code if exc.status_code and exc.status_code >= 400 else 500
        status, headers, body = _build_response(
            f"{status_code} Error",
            {
                "error": True,
                "message": str(exc),
            },
        )
        start_response(status, headers)
        return [body]


if __name__ == "__main__":
    from wsgiref.simple_server import make_server

    with make_server("0.0.0.0", 8080, app) as server:
        print("Serving on http://0.0.0.0:8080")
        server.serve_forever()
