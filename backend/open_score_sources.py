#!/usr/bin/env python3
"""
DrumPlay - Free Multi-Source Open Drum Score Finder & Downloader
=================================================================
Searches and downloads 100% free, zero-paywall, zero-CAPTCHA Guitar Pro (.gp3/.gp4/.gp5/.gp)
and MIDI (.mid) drum tabs from open community repositories:
  1. GuitarProTabs (guitarprotabs.org)     - Free .gp3/.gp4/.gp5/.gp tabs
  2. GProTab (gprotab.net)                 - Free .gp3/.gp4/.gp5/.gp tabs
  3. TheGuitarLesson (theguitarlesson.com) - Free 50k+ GP3/GP4/GP5 WP-JSON archive
  4. BitMidi (bitmidi.com)                 - Free multi-track .mid files

Ranks candidates by artist/title similarity, studio-version preference (penalizing acoustic/
live/ukulele/cover unless requested), and drum-track availability, downloading cleanly into
a cache folder for Hybrid Audio-to-Score Tournament validation.
"""

import os
import re
import html
import hashlib
import difflib
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

PENALTY_KEYWORDS = (
    "acoustic", "unplugged", "live", "cover", "ukulele", "piano",
    "fingerstyle", "8bit", "8-bit", "remix", "karaoke", "bass only", "guitar only",
    "rock in rio", "concert", "bootleg", "intro only", "solo only",
)


def _norm(s):
    return " ".join(re.sub(r"[^a-z0-9\s]", " ", str(s or "").lower()).split())


def _clean_search_term(s):
    """Strips noisy punctuation like ! ? () [] that can break exact site search forms."""
    return " ".join(re.sub(r"[^a-zA-Z0-9\s'\-]", " ", str(s or "")).split())


def _score_candidate_title(cand_title, cand_artist, query, artist="", title=""):
    q_norm = _norm(query)
    a_norm = _norm(artist)
    t_norm = _norm(title)
    ct_norm = _norm(cand_title)
    ca_norm = _norm(cand_artist)
    comb = f"{ca_norm} {ct_norm}".strip()

    score = 0.0
    if a_norm and t_norm:
        if ca_norm:
            a_sim = difflib.SequenceMatcher(None, a_norm, ca_norm).ratio()
            a_toks = {tok for tok in a_norm.split() if len(tok) >= 2}
            ca_toks = {tok for tok in ca_norm.split() if len(tok) >= 2}
            shared_art = len(a_toks & ca_toks)
            # Reject completely different bands covering/sharing the same song title (e.g. Katatonia vs Papa Roach)
            if a_sim < 0.45 and shared_art == 0:
                return -20.0
        else:
            a_sim = 1.0 if a_norm in ct_norm else 0.35
        t_sim = difflib.SequenceMatcher(None, t_norm, ct_norm).ratio()
        score += a_sim * 30.0 + t_sim * 45.0
        if a_norm and (a_norm == ca_norm or a_norm in ca_norm):
            score += 12.0
        if t_norm and (t_norm == ct_norm or t_norm in ct_norm):
            score += 15.0
    else:
        c_sim = difflib.SequenceMatcher(None, q_norm, comb).ratio()
        t_sim = difflib.SequenceMatcher(None, q_norm, ct_norm).ratio()
        score += max(c_sim, t_sim) * 60.0
        q_toks = set(q_norm.split())
        c_toks = set(comb.split())
        if q_toks:
            score += (len(q_toks & c_toks) / len(q_toks)) * 30.0

    # Penalize non-studio versions unless requested
    for kw in PENALTY_KEYWORDS:
        if kw in comb and kw not in q_norm and kw not in t_norm:
            score -= 28.0

    return round(score, 2)


def _search_guitarprotabs(query, artist="", title="", limit=7):
    """Searches guitarprotabs.org for direct Guitar Pro tab pages."""
    results = []
    # GuitarProTabs works best searching by song title (in=songs), then filtering by artist!
    search_terms = []
    for raw_t in (title, _clean_search_term(title), query, _clean_search_term(query)):
        t_clean = (raw_t or "").strip()
        if t_clean and t_clean.lower() not in [x.lower() for x in search_terms]:
            search_terms.append(t_clean)

    seen_urls = set()
    for term in search_terms:
        try:
            url = f"https://guitarprotabs.org/search.php?search={urllib.parse.quote_plus(term)}&in=songs"
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            # Match direct tab pages: https://guitarprotabs.org/tabs/<artist>/<song>-<id>
            for m in re.finditer(
                r'<a[^>]+href=["\'](https?://guitarprotabs\.org/tabs/([^/"\']+)/([^"\']+-\d+))["\'][^>]*>(.*?)</a>',
                r.text,
                re.I | re.S,
            ):
                page_url = m.group(1)
                if page_url in seen_urls:
                    continue
                seen_urls.add(page_url)
                art_slug = m.group(2).replace("-", " ").title()
                song_slug = re.sub(r"-\d+$", "", m.group(3)).replace("-", " ").title()
                inner_txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(4)))).strip()
                c_title = song_slug or inner_txt
                c_artist = art_slug
                sc = _score_candidate_title(c_title, c_artist, query, artist, title) + 7.0  # GP bonus
                results.append({
                    "source": "guitarprotabs",
                    "source_label": "GuitarProTabs (Gratis)",
                    "title": c_title,
                    "artist": c_artist,
                    "page_url": page_url,
                    "download_url": page_url.rstrip("/") + "/download",
                    "rank_score": sc,
                })
            if any(x["rank_score"] >= 45.0 for x in results):
                break
        except Exception as e:
            print(f"[!] GuitarProTabs search warning: {e}")

    results.sort(key=lambda x: -x["rank_score"])
    return results[:limit]


def _search_gprotab(query, artist="", title="", limit=7):
    """Searches gprotab.net for free Guitar Pro tabs."""
    results = []
    search_terms = []
    combined_at = f"{artist} {title}".strip() if (artist and title) else ""
    for raw_t in (combined_at, _clean_search_term(combined_at), title, _clean_search_term(title), query):
        t_clean = (raw_t or "").strip()
        if t_clean and t_clean.lower() not in [x.lower() for x in search_terms]:
            search_terms.append(t_clean)

    seen_urls = set()
    for term in search_terms:
        try:
            url = f"https://www.gprotab.net/en/search/?q={urllib.parse.quote_plus(term)}"
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for m in re.finditer(
                r'<a[^>]+href=["\'](/en/tabs/([^/"\']+)/([^"\'?#]+))["\'][^>]*>(.*?)</a>',
                r.text,
                re.I | re.S,
            ):
                rel = m.group(1)
                page_url = "https://www.gprotab.net" + rel
                if page_url in seen_urls:
                    continue
                seen_urls.add(page_url)
                art_slug = m.group(2).replace("-", " ").title()
                song_slug = m.group(3).replace("-", " ").title()
                inner_txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(4)))).strip()
                c_title = inner_txt or song_slug
                c_artist = art_slug
                sc = _score_candidate_title(c_title, c_artist, query, artist, title) + 7.0
                results.append({
                    "source": "gprotab",
                    "source_label": "GProTab (Gratis)",
                    "title": c_title,
                    "artist": c_artist,
                    "page_url": page_url,
                    "download_url": page_url + "?download",
                    "rank_score": sc,
                })
            if any(x["rank_score"] >= 45.0 for x in results):
                break
        except Exception as e:
            print(f"[!] GProTab search warning: {e}")

    results.sort(key=lambda x: -x["rank_score"])
    return results[:limit]


def _search_theguitarlesson(query, artist="", title="", limit=6):
    """
    Searches theguitarlesson.com/guitar-pro-tabs via its open WordPress JSON REST API
    (50,000+ direct .gp3/.gp4/.gp5 files, zero login, zero CAPTCHA).
    """
    results = []
    search_terms = []
    combined_at = f"{artist} {title}".strip() if (artist and title) else ""
    for raw_t in (combined_at, _clean_search_term(combined_at), title, _clean_search_term(title), query):
        t_clean = (raw_t or "").strip()
        if t_clean and t_clean.lower() not in [x.lower() for x in search_terms]:
            search_terms.append(t_clean)

    seen_dls = set()
    api_url = "https://www.theguitarlesson.com/guitar-pro-tabs/wp-json/wp/v2/posts"
    for term in search_terms[:2]:
        try:
            r = requests.get(
                api_url,
                params={"search": term, "per_page": 10, "_fields": "title,link,content"},
                headers=HEADERS,
                timeout=10,
            )
            if r.status_code != 200:
                continue
            posts = r.json()
            if not isinstance(posts, list):
                continue
            for post in posts:
                raw_title = html.unescape(str(post.get("title", {}).get("rendered", ""))).strip()
                page_url = str(post.get("link", "")).strip()
                content = str(post.get("content", {}).get("rendered", ""))
                dl_matches = re.findall(
                    r'href=["\'](https?://[^"\']+/song-files/[^"\']+\.(?:gp5|gp4|gp3|gp))["\']',
                    content,
                    re.I,
                )
                if not dl_matches:
                    continue
                raw_dl = html.unescape(dl_matches[0]).strip()
                dl_url = urllib.parse.quote(raw_dl, safe=":/?=&%+-._~()'")
                if dl_url in seen_dls:
                    continue
                seen_dls.add(dl_url)

                # Format is usually "Song Title (2) – Artist Name"
                parts = re.split(r"\s+[\u2013\u2014\-]\s+", raw_title, maxsplit=1)
                if len(parts) == 2:
                    c_title, c_artist = parts[0].strip(), parts[1].strip()
                else:
                    c_title, c_artist = raw_title, ""

                # Score without trailing "(2)" / "(3)" duplicate index suffix
                score_title = re.sub(r"\s*\(\d+\)\s*$", "", c_title).strip()
                sc = _score_candidate_title(score_title, c_artist, query, artist, title) + 7.0
                # Slight bonus for newer .gp5 / .gp4 formats
                dl_lower = raw_dl.lower()
                if dl_lower.endswith(".gp5"):
                    sc += 1.5
                elif dl_lower.endswith(".gp4"):
                    sc += 1.0
                results.append({
                    "source": "theguitarlesson",
                    "source_label": "TheGuitarLesson (Gratis)",
                    "title": c_title,
                    "artist": c_artist,
                    "page_url": page_url or dl_url,
                    "download_url": dl_url,
                    "rank_score": round(sc, 2),
                })
            if any(x["rank_score"] >= 45.0 for x in results):
                break
        except Exception as e:
            print(f"[!] TheGuitarLesson search warning: {e}")

    results.sort(key=lambda x: -x["rank_score"])
    return results[:limit]


def _search_bitmidi(query, artist="", title="", limit=4):
    """Searches bitmidi.com for free open MIDI files."""
    results = []
    search_terms = []
    for raw_t in (title, _clean_search_term(title), query, _clean_search_term(query)):
        t_clean = (raw_t or "").strip()
        if t_clean and t_clean.lower() not in [x.lower() for x in search_terms]:
            search_terms.append(t_clean)

    seen_urls = set()
    for term in search_terms[:2]:
        try:
            url = f"https://bitmidi.com/search?q={urllib.parse.quote_plus(term)}"
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for m in re.finditer(r'<a[^>]+href=["\'](/[^"\']*-mid)["\'][^>]*>(.*?)</a>', r.text, re.I | re.S):
                rel = m.group(1)
                page_url = "https://bitmidi.com" + rel
                if page_url in seen_urls:
                    continue
                seen_urls.add(page_url)
                slug_title = re.sub(r"-mid$", "", rel.lstrip("/")).replace("-", " ").title()
                inner_txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
                c_title = re.sub(r"\.mid$", "", inner_txt, flags=re.I).strip() or slug_title
                sc = _score_candidate_title(c_title, "", query, artist, title)
                results.append({
                    "source": "bitmidi",
                    "source_label": "BitMidi (MIDI Gratis)",
                    "title": c_title,
                    "artist": artist or "",
                    "page_url": page_url,
                    "download_url": None,  # Resolved from song page on download
                    "rank_score": sc,
                })
            if any(x["rank_score"] >= 45.0 for x in results):
                break
        except Exception as e:
            print(f"[!] BitMidi search warning: {e}")

    results.sort(key=lambda x: -x["rank_score"])
    return results[:limit]


def search_free_open_scores(query, artist="", title="", limit=18):
    """
    Searches GuitarProTabs, GProTab, TheGuitarLesson (50k+ GP archive), and BitMidi
    concurrently and returns a combined ranked list of free, zero-paywall candidates.
    """
    all_cands = []
    tasks = [
        (_search_guitarprotabs, 6),
        (_search_gprotab, 6),
        (_search_theguitarlesson, 6),
        (_search_bitmidi, 4),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(fn, query, artist, title, lim) for fn, lim in tasks]
        for fut in futs:
            try:
                all_cands.extend(fut.result(timeout=14))
            except Exception as e:
                print(f"[!] Free source worker warning: {e}")

    # Filter out obviously unrelated matches (score < 30)
    good = [c for c in all_cands if c["rank_score"] >= 30.0]
    good.sort(key=lambda x: -x["rank_score"])

    # Assign stable candidate IDs for UI selection
    for c in good:
        cid = hashlib.sha256(c["page_url"].encode("utf-8")).hexdigest()[:12]
        c["candidate_id"] = f"{c['source']}_{cid}"

    return good[:limit]


def _detect_score_extension(content, content_disposition="", url=""):
    """Detects exact binary score extension from magic bytes, Content-Disposition, or URL."""
    if content.startswith(b"MThd"):
        return ".mid"
    if content.startswith(b"PK\x03\x04"):
        return ".gp"
    if b"FICHIER GUITAR PRO v5" in content[:40]:
        return ".gp5"
    if b"FICHIER GUITAR PRO v4" in content[:40]:
        return ".gp4"
    if b"FICHIER GUITAR PRO v3" in content[:40]:
        return ".gp3"
    if content[:4] == b"BCFZ" or content[:4] == b"BCFS":
        return ".gpx"

    for hint in (content_disposition, url):
        m = re.search(r"\.(gp5|gp4|gp3|gp|mid|midi)\b", str(hint or ""), re.I)
        if m:
            ext = "." + m.group(1).lower()
            return ".mid" if ext == ".midi" else ext
    return None


def download_free_score_candidate(candidate, dest_folder):
    """
    Downloads a free score candidate (GuitarProTabs / GProTab / BitMidi) into `dest_folder`.
    Validates binary magic headers (rejects HTML error pages or unsupported .gpx) and returns
    (local_file_path, ext) or (None, None) on failure.
    """
    os.makedirs(dest_folder, exist_ok=True)
    source = candidate.get("source")
    page_url = candidate.get("page_url", "")
    dl_url = candidate.get("download_url")

    try:
        if source == "bitmidi" and not dl_url:
            rp = requests.get(page_url, headers=HEADERS, timeout=10)
            if rp.status_code != 200:
                return None, None
            m = re.search(r'href=["\'](/uploads/\d+\.mid)["\']', rp.text, re.I)
            if not m:
                return None, None
            dl_url = "https://bitmidi.com" + m.group(1)

        if not dl_url:
            return None, None

        r = requests.get(dl_url, headers={**HEADERS, "Referer": page_url}, timeout=15)
        if r.status_code != 200 or len(r.content) < 120:
            return None, None

        # Reject HTML pages disguised as 200
        head_lower = r.content[:200].lstrip().lower()
        if head_lower.startswith(b"<!doctype") or head_lower.startswith(b"<html"):
            return None, None

        ext = _detect_score_extension(r.content, r.headers.get("Content-Disposition", ""), dl_url)
        if not ext or ext == ".gpx":
            return None, None

        sha12 = hashlib.sha256(r.content).hexdigest()[:12]
        fpath = os.path.join(dest_folder, f"free_{source}_{sha12}{ext}")
        if not os.path.exists(fpath):
            with open(fpath, "wb") as f:
                f.write(r.content)

        return fpath, ext
    except Exception as e:
        print(f"[!] Download failed for {source} ({page_url}): {e}")
        return None, None
