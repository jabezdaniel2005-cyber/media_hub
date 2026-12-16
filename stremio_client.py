from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.parse
import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def normalize_addon_base(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return ""
    if url.startswith("stremio://"):
        url = "https://" + url[len("stremio://") :]
    if url.endswith("/manifest.json"):
        url = url[: -len("/manifest.json")]
    return url.rstrip("/")


def fetch_addon_manifest(raw_url: str, timeout: int = 8) -> dict:
    base = normalize_addon_base(raw_url)
    if not base:
        raise ValueError("Empty addon URL")
    r = requests.get(f"{base}/manifest.json", headers={"User-Agent": USER_AGENT}, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or "id" not in data:
        raise ValueError("Invalid Stremio manifest.json")
    data["_base_url"] = base
    return data


def _addon_supports(manifest: dict, stremio_type: str, stremio_id: str) -> bool:
    types = manifest.get("types") or []
    if types and stremio_type not in types:
        return False

    resources = manifest.get("resources") or []
    has_stream = False
    for res in resources:
        if res == "stream":
            has_stream = True
        elif isinstance(res, dict) and res.get("name") == "stream":
            res_types = res.get("types") or types
            if not res_types or stremio_type in res_types:
                has_stream = True
    if not has_stream:
        return False

    prefixes = manifest.get("idPrefixes")
    if prefixes and isinstance(prefixes, list):
        if not any(stremio_id.startswith(p) for p in prefixes):
            return False

    return True


def _query_single_addon(raw_url: str, stremio_type: str, stremio_id: str) -> list[dict]:
    manifest = fetch_addon_manifest(raw_url, timeout=8)
    if not _addon_supports(manifest, stremio_type, stremio_id):
        return []

    base = manifest["_base_url"]
    addon_name = manifest.get("name") or urllib.parse.urlparse(base).netloc
    encoded_id = urllib.parse.quote(stremio_id, safe=":")
    endpoint = f"{base}/stream/{stremio_type}/{encoded_id}.json"

    r = requests.get(endpoint, headers={"User-Agent": USER_AGENT}, timeout=12)
    r.raise_for_status()
    payload = r.json()
    raw_streams = payload.get("streams") or []

    parsed: list[dict] = []
    for st in raw_streams:
        if not isinstance(st, dict):
            continue
        direct_url = st.get("url") or ""
        info_hash = st.get("infoHash") or ""
        yt_id = st.get("ytId") or ""

        if not direct_url and not info_hash and not yt_id:
            continue

        hints = st.get("behaviorHints") or {}
        proxy_req = (hints.get("proxyHeaders") or {}).get("request") or {}
        headers = {str(k): str(v) for k, v in proxy_req.items()}

        raw_title = (st.get("title") or st.get("description") or st.get("name") or "").strip()
        one_line = " | ".join(line.strip() for line in raw_title.splitlines() if line.strip())
        if len(one_line) > 72:
            one_line = one_line[:69] + "..."

        if direct_url:
            kind = "http"
            display = f"[{addon_name}] {one_line or 'Direct Stream'}"
        elif yt_id:
            kind = "youtube"
            direct_url = f"https://www.youtube.com/watch?v={yt_id}"
            display = f"[{addon_name}] YouTube: {one_line or yt_id}"
        else:
            kind = "torrent"
            display = f"[{addon_name}] [P2P InfoHash] {one_line or info_hash[:12]}"

        parsed.append(
            {
                "display": display,
                "addon_name": addon_name,
                "kind": kind,
                "url": direct_url,
                "info_hash": info_hash,
                "headers": headers,
                "filename": hints.get("filename") or "",
            }
        )
    return parsed


def fetch_streams_from_addons(
    addon_urls: list[str], media_type: str, imdb_id: str, season: int = 1, episode: int = 1
) -> tuple[list[dict], list[str]]:
    clean_urls = [u.strip() for u in addon_urls if u and u.strip()]
    if not clean_urls:
        return [], ["No Stremio addon manifest URLs configured in Me → Settings."]

    stremio_type = "series" if media_type == "tv" else "movie"
    stremio_id = f"{imdb_id}:{season}:{episode}" if stremio_type == "series" else imdb_id

    all_streams: list[dict] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=min(6, len(clean_urls))) as pool:
        futures = {
            pool.submit(_query_single_addon, url, stremio_type, stremio_id): url
            for url in clean_urls
        }
        for fut in as_completed(futures):
            src = futures[fut]
            try:
                all_streams.extend(fut.result())
            except Exception as exc:
                errors.append(f"{src}: {exc}")

    # Prioritize direct HTTP/HLS streams first
    all_streams.sort(key=lambda s: 0 if s["kind"] == "http" else 1)
    return all_streams, errors