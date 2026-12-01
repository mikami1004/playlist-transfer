"""Spotify の曲と YouTube Music の検索結果を照合するスコア計算。

外部ライブラリに依存しないので単体でテストできる。
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

OK_THRESHOLD = 0.78      # これ以上: 一致
CHECK_THRESHOLD = 0.55   # これ以上: 要確認(未満は「見つからない」)

_BRACKETS = re.compile(r"[\(\[（【［〈《].*?[\)\]）】］〉》]")
_SUFFIX = re.compile(r"\s-\s.*$")  # 「Song - Remastered 2011」の後半
_ASCII_VERSION = re.compile(
    r"\b(live|remix|instrumental|karaoke|cover|acoustic|sped up|slowed|nightcore|8d|reverb)\b"
)
_JP_VERSION = ("ライブ", "カラオケ", "オフボーカル", "off vocal", "インスト")


def _squash(text: str) -> str:
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize(text: str, strip_suffix: bool = True) -> str:
    """比較用に正規化する(全角半角、大文字小文字、括弧書き、記号を無視)。"""
    s = unicodedata.normalize("NFKC", text or "").lower()
    fallback = _squash(s)
    t = _BRACKETS.sub(" ", s)
    if strip_suffix:
        t = _SUFFIX.sub("", t)
    return _squash(t) or fallback


def search_title(title: str) -> str:
    """検索クエリ用に「- Remastered」などの後ろ側を落とす。"""
    return _SUFFIX.sub("", title or "").strip() or (title or "")


def parse_duration(value) -> int:
    """'3:45' や '1:02:03' を秒に変換する。不明なら 0。"""
    if isinstance(value, (int, float)):
        return int(value)
    if not value:
        return 0
    try:
        parts = [int(p) for p in str(value).split(":")]
    except ValueError:
        return 0
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def version_flags(raw: str) -> set[str]:
    s = unicodedata.normalize("NFKC", raw or "").lower()
    flags = {m.group(1) for m in _ASCII_VERSION.finditer(s)}
    flags |= {w for w in _JP_VERSION if w in s}
    return flags


def _title_score(src_title: str, cand_title: str, src_artists: list[str]) -> float:
    st = normalize(src_title)
    ct = normalize(cand_title, strip_suffix=False)
    ct_cut = normalize(cand_title)  # 「Song - Remastered」の後ろを落とした形
    if not st or not ct:
        return 0.0
    score = max(SequenceMatcher(None, st, ct).ratio(), SequenceMatcher(None, st, ct_cut).ratio())
    # 動画タイトルの「アーティスト - 曲名」形式を拾う
    if len(st) >= 3 and st in ct:
        for a in src_artists:
            na = normalize(a, strip_suffix=False)
            if na and na in ct:
                score = max(score, 0.88)
                break
    return score


def _artist_score(src_artists: list[str], cand_artists: list[str], cand_title: str) -> float:
    names = [normalize(a, strip_suffix=False) for a in src_artists if a]
    names = [n for n in names if n]
    if not names:
        return 0.5
    cands = [normalize(a, strip_suffix=False) for a in cand_artists if a]
    ct = normalize(cand_title, strip_suffix=False)

    def hit(n: str) -> bool:
        if any(n == c or SequenceMatcher(None, n, c).ratio() >= 0.85 for c in cands):
            return True
        return len(n) >= 2 and n in ct

    primary = 1.0 if hit(names[0]) else 0.0
    share = sum(1 for n in names if hit(n)) / len(names)
    return 0.6 * primary + 0.4 * share


def _duration_score(src: int, cand: int) -> float:
    if src <= 0 or cand <= 0:
        return 0.5
    diff = abs(src - cand)
    if diff <= 3:
        return 1.0
    if diff <= 8:
        return 0.8
    if diff <= 15:
        return 0.5
    if diff <= 30:
        return 0.2
    return 0.0


def score_candidate(
    title: str,
    artists: list[str],
    duration: int,
    cand_title: str,
    cand_artists: list[str],
    cand_duration: int,
) -> float:
    total = (
        0.5 * _title_score(title, cand_title, artists)
        + 0.3 * _artist_score(artists, cand_artists, cand_title)
        + 0.2 * _duration_score(duration, cand_duration)
    )
    # 元の曲に無い「ライブ」「リミックス」等の版は大きく減点
    if version_flags(cand_title) - version_flags(title):
        total -= 0.25
    return max(0.0, min(1.0, total))


def classify(score: float) -> str:
    if score >= OK_THRESHOLD:
        return "ok"
    if score >= CHECK_THRESHOLD:
        return "check"
    return "none"
