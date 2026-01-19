import hashlib
import hmac
import json
import os
import time
from tempfile import gettempdir
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.spotify_exception import SpotifyException


class Spotify:
    def __init__(self, sp_dc):
        self.token_url = "https://open.spotify.com/api/token"
        self.lyrics_url = "https://spclient.wg.spotify.com/color-lyrics/v2/track/"
        self.server_time_url = "https://open.spotify.com/api/server-time"
        self.secret_key_url = (
            "https://github.com/xyloflake/spot-secrets-go/blob/main/secrets/secretDict.json?raw=true"
        )
        self.sp_dc = sp_dc
        self.cache_file = os.path.join(gettempdir(), "spotify_token.json")

    def _get_latest_secret_key_version(self):
        secrets_data = self._fetch_json(self.secret_key_url)
        if not isinstance(secrets_data, dict) or not secrets_data:
            raise SpotifyException("The secret key response is invalid.")

        version = list(secrets_data.keys())[-1]
        original_secret = secrets_data[version]
        if not isinstance(original_secret, list):
            raise SpotifyException("The original secret must be a list of integers.")

        transformed = [
            chr(char ^ ((i % 33) + 9)) for i, char in enumerate(original_secret)
        ]
        return "".join(transformed), version

    def generate_totp(self, server_time_seconds, secret):
        period = 30
        digits = 6

        counter = int(server_time_seconds // period)
        counter_bytes = counter.to_bytes(8, byteorder="big", signed=False)

        hmac_result = hmac.new(secret.encode("utf-8"), counter_bytes, hashlib.sha1).digest()

        offset = hmac_result[-1] & 0x0F
        binary = (
            ((hmac_result[offset] & 0x7F) << 24)
            | ((hmac_result[offset + 1] & 0xFF) << 16)
            | ((hmac_result[offset + 2] & 0xFF) << 8)
            | (hmac_result[offset + 3] & 0xFF)
        )

        code = binary % (10**digits)
        return str(code).zfill(digits)

    def get_server_time_params(self):
        server_time_data = self._fetch_json(self.server_time_url)
        if not server_time_data or "serverTime" not in server_time_data:
            raise SpotifyException("Invalid server time response")

        server_time_seconds = server_time_data["serverTime"]
        secret, version = self._get_latest_secret_key_version()
        totp = self.generate_totp(server_time_seconds, secret)

        timestamp = int(time.time())
        return {
            "reason": "transport",
            "productType": "web-player",
            "totp": totp,
            "totpVer": version,
            "ts": str(timestamp),
        }

    def get_token(self):
        if not self.sp_dc:
            raise SpotifyException("Please set SP_DC as an environmental variable.")

        params = self.get_server_time_params()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Cookie": f"sp_dc={self.sp_dc}",
        }
        url = f"{self.token_url}?{urlencode(params)}"
        response = self._fetch_json(url, headers=headers)
        if response.get("isAnonymous"):
            raise SpotifyException("The SP_DC set seems to be invalid, please correct it!")

        with open(self.cache_file, "w", encoding="utf-8") as cache_file:
            json.dump(response, cache_file)

    def check_token_expire(self):
        if os.path.exists(self.cache_file):
            with open(self.cache_file, "r", encoding="utf-8") as cache_file:
                data = json.load(cache_file)
            time_left = data.get("accessTokenExpirationTimestampMs", 0)
            time_now = int(time.time() * 1000)
            if time_left >= time_now:
                return
        self.get_token()

    def get_lyrics(self, track_id):
        with open(self.cache_file, "r", encoding="utf-8") as cache_file:
            token_data = json.load(cache_file)
        token = token_data.get("accessToken")
        if not token:
            raise SpotifyException("Spotify token is missing or invalid.")

        formatted_url = f"{self.lyrics_url}{track_id}?format=json&market=from_token"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/101.0.0.0 Safari/537.36"
            ),
            "App-platform": "WebPlayer",
            "authorization": f"Bearer {token}",
        }
        response = self._fetch_json(formatted_url, headers=headers, allow_errors=True)
        if "status" in response and isinstance(response["status"], int):
            http_code = response["status"]
            if http_code == 429:
                raise SpotifyException("Rate limited by Spotify. Please try again later.", http_code)
            if http_code == 404:
                raise SpotifyException("Lyrics for this track were not found on Spotify.", http_code)
            if http_code >= 400:
                raise SpotifyException(f"Spotify API error (HTTP {http_code})", http_code)

        if "lyrics" not in response:
            raise SpotifyException("Spotify returned an invalid response.")

        return response

    def get_lrc_lyrics(self, lyrics):
        lrc = []
        for line in lyrics:
            lrc_time = self.format_ms(line["startTimeMs"])
            lrc.append({"timeTag": lrc_time, "words": line["words"]})
        return lrc

    def get_srt_lyrics(self, lyrics):
        srt = []
        for index in range(1, len(lyrics)):
            srt_time = self.format_srt(lyrics[index - 1]["startTimeMs"])
            srt_end_time = self.format_srt(lyrics[index]["startTimeMs"])
            srt.append(
                {
                    "index": index,
                    "startTime": srt_time,
                    "endTime": srt_end_time,
                    "words": lyrics[index - 1]["words"],
                }
            )
        return srt

    def get_raw_lyrics(self, lyrics):
        return "\n".join(line["words"] for line in lyrics) + "\n"

    def format_ms(self, milliseconds):
        total_seconds = int(int(milliseconds) / 1000)
        return f"{total_seconds // 60:02d}:{total_seconds % 60:02d}.{int(milliseconds) % 1000 // 10:02d}"

    def format_srt(self, milliseconds):
        milliseconds = int(milliseconds)
        hours = milliseconds // 3600000
        minutes = (milliseconds % 3600000) // 60000
        seconds = (milliseconds % 60000) // 1000
        millis = milliseconds % 1000
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

    def _fetch_json(self, url, headers=None, allow_errors=False):
        request = Request(url, headers=headers or {})
        try:
            with urlopen(request, timeout=600) as response:
                data = response.read()
                return json.loads(data.decode("utf-8"))
        except Exception as exc:
            if allow_errors and hasattr(exc, "code"):
                return {"status": exc.code}
            raise SpotifyException(str(exc))
