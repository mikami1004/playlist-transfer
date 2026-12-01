"""Spotify → YouTube Music プレイリスト転送ツール

起動: python app.py  →  http://127.0.0.1:8000
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from ytmusicapi import YTMusic

import matcher

BASE = Path(__file__).parent


def _load_env() -> None:
    path = BASE / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
PORT = int(os.environ.get("PORT", "8000"))
REDIRECT_URI = os.environ.get("SPOTIFY_REDIRECT_URI", f"http://127.0.0.1:{PORT}/callback")
YT_AUTH_FILE = BASE / os.environ.get("YTMUSIC_AUTH_FILE", "browser.json")
TOKEN_FILE = BASE / ".spotify_token.json"
SCOPES = "playlist-read-private playlist-read-collaborative user-library-read"
SPOTIFY_API = "https://api.spotify.com/v1"

app = FastAPI(title="Spotify to YouTube Music")


# ---------------------------------------------------------------- Spotify 認証

_token: dict = {}
_pending: dict[str, str] = {}  # state -> code_verifier


def _save_token() -> None:
    TOKEN_FILE.write_text(json.dumps(_token), encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass


def _load_token() -> None:
    if TOKEN_FILE.exists():
        try:
            _token.update(json.loads(TOKEN_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass


def _clear_token() -> None:
    _token.clear()
    if TOKEN_FILE.exists():
        TOKEN_FILE.unlink()


def _store_token(data: dict) -> None:
    _token["access_token"] = data["access_token"]
    _token["expires_at"] = time.time() + int(data.get("expires_in", 3600)) - 30
    if data.get("refresh_token"):
        _token["refresh_token"] = data["refresh_token"]
    _save_token()


def _refresh_token() -> None:
    if not _token.get("refresh_token"):
        _clear_token()
        raise HTTPException(401, "Spotifyにログインしてください")
    r = requests.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": _token["refresh_token"],
            "client_id": CLIENT_ID,
        },
        timeout=20,
    )
    if r.status_code != 200:
        _clear_token()
        raise HTTPException(401, "Spotifyのログインが切れました。もう一度接続してください")
    _store_token(r.json())


_load_token()


@app.get("/login")
def login():
    if not CLIENT_ID:
        raise HTTPException(500, ".env に SPOTIFY_CLIENT_ID を設定してください")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    _pending[state] = verifier
    query = urlencode(
        {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
    )
    return RedirectResponse(f"https://accounts.spotify.com/authorize?{query}")


@app.get("/callback")
def callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return RedirectResponse("/?" + urlencode({"auth_error": f"Spotifyの認可が拒否されました ({error})"}))
    verifier = _pending.pop(state, None)
    if not verifier or not code:
        return RedirectResponse("/?" + urlencode({"auth_error": "認可の状態が一致しません。もう一度お試しください"}))
    r = requests.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "code_verifier": verifier,
        },
        timeout=20,
    )
    if r.status_code != 200:
        return RedirectResponse("/?" + urlencode({"auth_error": f"トークン取得に失敗しました: {r.text[:120]}"}))
    _store_token(r.json())
    return RedirectResponse("/")


@app.post("/api/logout")
def logout():
    _clear_token()
    return {"ok": True}


# ---------------------------------------------------------------- Spotify API

def spotify_get(path: str, params: dict | None = None) -> dict:
    if not _token.get("access_token"):
        raise HTTPException(401, "Spotifyに接続してください")
    if time.time() >= _token.get("expires_at", 0):
        _refresh_token()
    r = None
    for _ in range(4):
        r = requests.get(
            SPOTIFY_API + path,
            headers={"Authorization": f"Bearer {_token['access_token']}"},
            params=params,
            timeout=20,
        )
        if r.status_code == 429:
            time.sleep(min(int(r.headers.get("Retry-After", "2")), 30) + 0.5)
            continue
        break
    if r.status_code == 401:
        _clear_token()
        raise HTTPException(401, "Spotifyのログインが切れました。もう一度接続してください")
    if r.status_code >= 400:
        raise HTTPException(r.status_code, f"Spotify APIエラー ({r.status_code}): {r.text[:160]}")
    return r.json()


def spotify_paged(path: str, params: dict | None = None, page: int = 50) -> list:
    query = dict(params or {})
    query["limit"] = page
    query["offset"] = 0
    out: list = []
    while True:
        data = spotify_get(path, query)
        out.extend(data.get("items", []))
        if not data.get("next"):
            return out
        query["offset"] += page


@app.get("/api/status")
def status():
    return {
        "spotify": bool(_token.get("access_token")),
        "spotify_configured": bool(CLIENT_ID),
        "ytmusic": YT_AUTH_FILE.exists(),
        "ytmusic_file": YT_AUTH_FILE.name,
    }


@app.get("/api/playlists")
def playlists():
    my_id = spotify_get("/me")["id"]
    result = []
    try:
        liked_total = spotify_get("/me/tracks", {"limit": 1}).get("total")
    except HTTPException:
        liked_total = None
    result.append(
        {"id": "liked", "name": "お気に入りの曲", "total": liked_total, "readable": True, "owner": "あなた", "image": None}
    )
    for p in spotify_paged("/me/playlists"):
        if not p:
            continue
        owner = p.get("owner") or {}
        # 2026年2月以降 tracks は items に改名されている。両方に対応しておく
        total = (p.get("items") or p.get("tracks") or {}).get("total")
        images = p.get("images") or []
        result.append(
            {
                "id": p["id"],
                "name": p.get("name") or "(名前なし)",
                "total": total,
                "readable": owner.get("id") == my_id or bool(p.get("collaborative")),
                "owner": owner.get("display_name") or owner.get("id") or "",
                "image": images[-1]["url"] if images else None,
            }
        )
    return result


def _parse_entry(entry: dict) -> dict | None:
    # 新形式は "item"、旧形式は "track"
    t = entry.get("item") or entry.get("track")
    if not t or t.get("type", "track") != "track":
        return None
    duration = round((t.get("duration_ms") or 0) / 1000)
    return {
        "title": t.get("name") or "",
        "artists": [a.get("name", "") for a in t.get("artists", []) if a.get("name")],
        "album": (t.get("album") or {}).get("name", ""),
        "duration": max(duration, 0),
    }


@app.get("/api/playlists/{playlist_id}/tracks")
def playlist_tracks(playlist_id: str):
    try:
        if playlist_id == "liked":
            entries = spotify_paged("/me/tracks")
        else:
            entries = spotify_paged(f"/playlists/{playlist_id}/items")
    except HTTPException as e:
        if e.status_code in (403, 404) and playlist_id != "liked":
            raise HTTPException(
                403,
                "このプレイリストの曲一覧は取得できません。Spotifyの仕様で、自分が作成したか共同編集中のプレイリストしか読み込めません。"
                "「曲を貼り付けて取り込む」を使うか、Spotify上で自分のプレイリストに曲をコピーしてください",
            )
        raise
    tracks, skipped = [], 0
    for e in entries:
        parsed = _parse_entry(e or {})
        if parsed and parsed["title"]:
            tracks.append(parsed)
        else:
            skipped += 1
    return {"tracks": tracks, "skipped": skipped}


# ---------------------------------------------------------------- YouTube Music

_yt: YTMusic | None = None


def yt() -> YTMusic:
    global _yt
    if _yt is None:
        if not YT_AUTH_FILE.exists():
            raise HTTPException(503, f"{YT_AUTH_FILE.name} がありません。README の手順で作成してください")
        try:
            _yt = YTMusic(str(YT_AUTH_FILE))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(503, f"認証ファイルを読み込めません: {e}")
    return _yt


def _search(query: str, filter_: str) -> list[dict]:
    try:
        return yt().search(query, filter=filter_, limit=8)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"YouTube Musicの検索に失敗しました: {e}")


def _to_candidate(raw: dict, src: "MatchReq") -> dict | None:
    video_id = raw.get("videoId")
    if not video_id:
        return None
    names = [a.get("name", "") for a in (raw.get("artists") or []) if a.get("name")]
    duration = raw.get("duration_seconds") or matcher.parse_duration(raw.get("duration"))
    title = raw.get("title") or ""
    score = matcher.score_candidate(src.title, src.artists, src.duration, title, names, duration)
    return {
        "video_id": video_id,
        "title": title,
        "artists": ", ".join(names),
        "duration": duration,
        "type": raw.get("resultType", ""),
        "score": round(score, 3),
    }


class MatchReq(BaseModel):
    title: str
    artists: list[str] = []
    duration: int = 0


@app.post("/api/match")
def match(req: MatchReq):
    query = matcher.search_title(req.title)
    if req.artists:
        query += " " + req.artists[0]

    found: dict[str, dict] = {}
    for filter_ in ("songs", "videos"):
        for raw in _search(query, filter_):
            cand = _to_candidate(raw, req)
            if cand and cand["video_id"] not in found:
                found[cand["video_id"]] = cand
        best = max((c["score"] for c in found.values()), default=0.0)
        if best >= matcher.OK_THRESHOLD:  # 十分良ければ動画検索は省略
            break

    ranked = sorted(found.values(), key=lambda c: c["score"], reverse=True)[:5]
    top = ranked[0]["score"] if ranked else 0.0
    return {"status": matcher.classify(top), "score": top, "candidates": ranked}


class CreateReq(BaseModel):
    title: str
    description: str = ""
    privacy: str = "PRIVATE"
    video_ids: list[str]


@app.post("/api/create")
def create(req: CreateReq):
    if req.privacy not in ("PRIVATE", "UNLISTED", "PUBLIC"):
        raise HTTPException(400, "公開設定が正しくありません")
    ids = list(dict.fromkeys(v for v in req.video_ids if v))  # 重複を除去(順序は維持)
    if not ids:
        raise HTTPException(400, "追加する曲がありません")
    title = req.title.strip() or "Spotifyから転送"

    client = yt()
    try:
        playlist_id = client.create_playlist(title, req.description, privacy_status=req.privacy)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"プレイリストを作成できませんでした: {e}")
    if not isinstance(playlist_id, str):
        raise HTTPException(502, f"プレイリストを作成できませんでした: {playlist_id}")

    def add(chunk: list[str]) -> bool:
        try:
            res = client.add_playlist_items(playlist_id, chunk, duplicates=False)
        except Exception:  # noqa: BLE001
            return False
        return not (isinstance(res, dict) and "FAILED" in str(res.get("status", "")))

    added, failed = 0, []
    for i in range(0, len(ids), 50):
        chunk = ids[i : i + 50]
        if add(chunk):
            added += len(chunk)
            continue
        for vid in chunk:  # 失敗した塊は1曲ずつ再試行して原因の曲だけを特定する
            if add([vid]):
                added += 1
            else:
                failed.append(vid)

    return {
        "playlist_id": playlist_id,
        "url": f"https://music.youtube.com/playlist?list={playlist_id}",
        "added": added,
        "failed": failed,
    }


# ---------------------------------------------------------------- 画面

@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=PORT)
