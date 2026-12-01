# -*- coding: utf-8 -*-
"""
Shared GitHub Release Client, Version Comparator, Resilient Downloader,
and Local PE Addon/Model Inspector for DM-Toolbox (app2_mfg & app6_dlss5).

Features:
1. GitHub Releases API query with automatic Atom + expanded_assets HTML mirror fallback
   when GitHub API is rate-limited (403/429) or blocked.
2. Multi-mirror failover downloading with `.part` resume and optional SHA-256 verification.
3. SemVer + pre-release (`-devN`, `-betaN`, `-rcN`) version parsing & comparison.
4. Safe local PE addon / DLL inspection (headers, channel signature detection, SHA-256).
"""

from __future__ import annotations

import ctypes
import hashlib
import html as _html
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes
import inspect
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


CANCELLED_ERROR_MSG = "用户已取消下载"


class DownloadCancelledError(Exception):
    """Raised internally when a download is cancelled by the user."""


class DownloadCancelToken:
    """Thread-safe cancellation token that also closes active HTTP responses immediately."""

    def __init__(self) -> None:
        self._cancelled = False
        self._lock = threading.Lock()
        self._active_resp: Any = None

    def __call__(self) -> bool:
        return self._cancelled

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def attach_response(self, resp: Any) -> None:
        with self._lock:
            self._active_resp = resp
            already_cancelled = self._cancelled
        if already_cancelled and resp is not None:
            self._close_resp(resp)

    def detach_response(self) -> None:
        with self._lock:
            self._active_resp = None

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            resp = self._active_resp
        if resp is not None:
            self._close_resp(resp)

    @staticmethod
    def _close_resp(resp: Any) -> None:
        try:
            fp = getattr(resp, "fp", None)
            raw = getattr(fp, "raw", None)
            sock = getattr(raw, "_sock", None)
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            resp.close()
        except Exception:
            pass


def format_speed_text(speed_bps: float) -> str:
    """Format download speed in human-readable KB/s or MB/s."""
    spd = max(0.0, float(speed_bps or 0.0))
    if spd >= 1024 * 1024:
        return f"{spd / (1024 * 1024):.2f} MB/s"
    if spd >= 1024:
        return f"{spd / 1024:.0f} KB/s"
    if spd > 0:
        return f"{spd:.0f} B/s"
    return "0 KB/s"


def format_download_progress(downloaded: int, total: int, speed_bps: float) -> Tuple[int, str]:
    """Return `(percentage, summary_text)` for progress bars and status labels."""
    dl_mb = max(0, int(downloaded)) / (1024 * 1024)
    spd_str = format_speed_text(speed_bps)
    if total and total > 0:
        pct = int(min(100, max(0, (downloaded * 100) / total)))
        tot_mb = total / (1024 * 1024)
        return pct, f"{dl_mb:.1f} MB / {tot_mb:.1f} MB ({pct}%) · 速度: {spd_str}"
    return 0, f"已下载 {dl_mb:.1f} MB · 速度: {spd_str}"


class DownloadSpeedTracker:
    """Computes smoothed download speed (bytes/sec) across chunks and resets."""

    def __init__(self, min_interval: float = 0.15) -> None:
        self.min_interval = max(0.05, float(min_interval))
        self._last_time = time.monotonic()
        self._last_bytes = 0
        self._speed = 0.0

    def reset(self) -> None:
        self._last_time = time.monotonic()
        self._last_bytes = 0
        self._speed = 0.0

    def update(self, downloaded: int, total: int = 0, force: bool = False) -> Optional[float]:
        """Record downloaded bytes; return speed_bps when an emit interval elapsed (or None to throttle)."""
        now = time.monotonic()
        if downloaded < self._last_bytes:
            self._last_bytes = 0
            self._last_time = now
            self._speed = 0.0

        elapsed = now - self._last_time
        is_complete = total > 0 and downloaded >= total
        is_first_chunk = self._last_bytes == 0 and downloaded > 0
        if not force and not is_complete and not is_first_chunk and elapsed < self.min_interval:
            return None

        if elapsed > 0.001:
            inst = max(0.0, (downloaded - self._last_bytes) / elapsed)
            self._speed = inst if self._speed <= 0.0 else (0.35 * inst + 0.65 * self._speed)
        self._last_time = now
        self._last_bytes = downloaded
        return self._speed


def call_with_optional_cancel(fn: Callable[..., Any], *args: Any, cancel_check: Any = None, **kwargs: Any) -> Any:
    """Invoke `fn` passing `cancel_check` only if `fn` accepts it (keeps mocked tests compatible)."""
    if cancel_check is not None:
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            if "cancel_check" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                kwargs["cancel_check"] = cancel_check
        except (ValueError, TypeError):
            pass
    return fn(*args, **kwargs)


DEFAULT_MIRROR_PREFIXES: List[str] = [
    "https://gh-proxy.com/",
    "https://ghfast.top/",
    "https://ghproxy.net/",
    "",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def calculate_sha256(filepath: str | Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def get_pe_file_version(filepath: str | Path) -> Optional[str]:
    """Extract VS_FIXEDFILEINFO file version string (e.g. '15.1.0.3000') via Win32 API."""
    fp = str(filepath)
    if not os.path.exists(fp):
        return None
    try:
        version_dll = ctypes.windll.version
        dummy = wintypes.DWORD()
        size = version_dll.GetFileVersionInfoSizeW(fp, ctypes.byref(dummy))
        if size == 0:
            return None
        data = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(fp, 0, size, data):
            return None
        p_val = ctypes.c_void_p()
        val_len = wintypes.UINT()
        if not version_dll.VerQueryValueW(data, "\\", ctypes.byref(p_val), ctypes.byref(val_len)):
            return None
        ptr = ctypes.cast(p_val, ctypes.POINTER(ctypes.c_uint32))
        ms, ls = ptr[2], ptr[3]
        return f"{(ms >> 16) & 0xFFFF}.{ms & 0xFFFF}.{(ls >> 16) & 0xFFFF}.{ls & 0xFFFF}"
    except Exception:
        return None


def extract_version_from_tag(tag: str, tag_prefix: Optional[str] = None) -> str:
    """Extract clean version string from release tag or filename."""
    t = str(tag or "").strip()
    if tag_prefix and t.lower().startswith(tag_prefix.lower()):
        t = t[len(tag_prefix):]
    t = re.sub(r"^(?:lecram-|mfg-|rhi-|dlssnr-|renodx-dlss-sf-)", "", t, flags=re.I)
    t = t.lstrip("vV-")
    # ShortFuse date tag like 26.1025.0009 -> keep readable
    m_sf = re.match(r"^(\d{2})\.(\d{2})(\d{2})\.(\d+)$", t)
    if m_sf:
        return f"{m_sf.group(1)}.{m_sf.group(2)}{m_sf.group(3)}.{m_sf.group(4)}"
    m_ver = re.search(r"(\d+(?:\.\d+)*(?:-(?:dev|beta|rc|alpha|pre|hotfix)[.-]?\d*)?)", t, re.I)
    return m_ver.group(1) if m_ver else t


def parse_version_key(version_str: str) -> Tuple[Tuple[int, ...], int, int]:
    """
    Parse version string into a sortable key:
    (numeric_tuple, stability_rank, pre_num)
    where stable release has stability_rank=100, rc=80, beta=60, alpha=40, dev/pre=20.
    Example:
      15.2-dev2 > 15.1.0 > 15.1-dev6 > 14.0-dev10
    """
    clean = extract_version_from_tag(version_str)
    m = re.match(r"^(\d+(?:\.\d+)*)(?:-([a-z]+)[.-]?(\d+)?)?", clean, re.I)
    if not m:
        nums = [int(x) for x in re.findall(r"\d+", clean)]
        return (tuple(nums) if nums else (0,), 100, 0)

    nums_list = [int(x) for x in m.group(1).split(".") if x.isdigit()]
    # Pad trailing zeros up to 4 segments? No, strip trailing zeros so 15.1 == 15.1.0
    while len(nums_list) > 1 and nums_list[-1] == 0:
        nums_list.pop()
    nums = tuple(nums_list) if nums_list else (0,)

    pre_tag = (m.group(2) or "").lower()
    pre_num = int(m.group(3)) if m.group(3) else 0
    if not pre_tag:
        stability = 100
    elif pre_tag == "hotfix":
        stability = 110
    elif pre_tag == "rc":
        stability = 80
    elif pre_tag == "beta":
        stability = 60
    elif pre_tag == "alpha":
        stability = 40
    else:  # dev / pre
        stability = 20
    return (nums, stability, pre_num)


def compare_versions(a: str, b: str) -> int:
    """Return 1 if a > b, -1 if a < b, 0 if equal."""
    ka = parse_version_key(a)
    kb = parse_version_key(b)
    if ka > kb:
        return 1
    if ka < kb:
        return -1
    return 0


def is_newer_version(candidate: str, current: Optional[str]) -> bool:
    """Return True if candidate version is strictly newer than current."""
    if not candidate:
        return False
    if not current:
        return True
    try:
        return compare_versions(candidate, current) > 0
    except Exception:
        return False


def _apply_mirror(url: str, mirror_prefix: Optional[str]) -> str:
    if not mirror_prefix:
        return url
    pref = mirror_prefix.rstrip("/")
    if url.startswith(pref + "/"):
        return url
    return f"{pref}/{url.lstrip('/')}"


def _build_mirror_candidates(preferred_prefix: Optional[str] = None) -> List[str]:
    candidates: List[str] = []
    if preferred_prefix:
        candidates.append(preferred_prefix)
    for m in DEFAULT_MIRROR_PREFIXES:
        if m not in candidates:
            candidates.append(m)
    return candidates


def _http_get_text(url: str, timeout: int = 10, headers: Optional[Dict[str, str]] = None) -> Tuple[bool, str, int, Dict[str, str], str]:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return True, raw, getattr(resp, "status", 200), resp_headers, ""
    except urllib.error.HTTPError as e:
        resp_headers = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        return False, "", e.code, resp_headers, f"HTTP {e.code}: {e.reason}"
    except Exception as e:
        return False, "", 0, {}, str(e)


def _parse_size_text(val_str: str, unit_str: str) -> int:
    try:
        val = float(val_str)
    except Exception:
        return 0
    u = unit_str.upper()
    if u == "GB":
        return int(val * 1024 * 1024 * 1024)
    if u == "MB":
        return int(val * 1024 * 1024)
    if u == "KB":
        return int(val * 1024)
    return int(val)


def _parse_expanded_assets_html(html_text: str, repo: str, tag: str) -> List[Dict[str, Any]]:
    """Parse assets (name, download URL, approximate size, sha256) from GitHub expanded_assets HTML."""
    assets: List[Dict[str, Any]] = []
    seen = set()
    # Match each <li> block or download link
    li_blocks = re.findall(r"<li\b[^>]*>([\s\S]*?)</li>", html_text, flags=re.I)
    if not li_blocks:
        li_blocks = [html_text]

    for block in li_blocks:
        m_href = re.search(
            r'href="([^"]*?/releases/download/[^"]+)"',
            block,
            flags=re.I,
        )
        if not m_href:
            continue
        raw_href = _html.unescape(m_href.group(1))
        # Normalize stripped mirror prefix if HTML came through ghproxy/ghfast
        dl_idx = raw_href.find(f"/{repo}/releases/download/")
        if dl_idx >= 0:
            clean_url = "https://github.com" + raw_href[dl_idx:]
        elif raw_href.startswith("http"):
            clean_url = raw_href
        else:
            clean_url = "https://github.com/" + raw_href.lstrip("/")

        filename = urllib.parse.unquote(clean_url.rsplit("/", 1)[-1].split("?", 1)[0])
        if not filename or filename.lower() in seen:
            continue
        seen.add(filename.lower())

        m_sha = re.search(r"sha256:([a-f0-9]{64})", block, flags=re.I)
        sha256 = m_sha.group(1).lower() if m_sha else ""

        m_sz = re.search(r">\s*([\d.]+)\s*(KB|MB|GB|Bytes)\s*<", block, flags=re.I)
        size = _parse_size_text(m_sz.group(1), m_sz.group(2)) if m_sz else 0

        assets.append({
            "name": filename,
            "browser_download_url": clean_url,
            "size": size,
            "sha256": sha256,
        })
    return assets


def _fetch_releases_via_atom_html(
    repo: str,
    tag_prefix: Optional[str] = None,
    mirror_prefix: Optional[str] = None,
    max_results: int = 12,
    timeout: int = 10,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    """Fallback when GitHub API is rate-limited: query releases.atom + expanded_assets HTML."""
    atom_url = f"https://github.com/{repo}/releases.atom"
    mirrors = _build_mirror_candidates(mirror_prefix)
    atom_text = ""
    working_mirror = ""
    last_err = ""

    for mp in mirrors:
        ok, text, _code, _hdrs, err = _http_get_text(
            _apply_mirror(atom_url, mp),
            timeout=timeout,
            headers={"Accept-Language": "zh-CN,zh;q=0.9"},
        )
        if ok and "<entry>" in text and "<feed" in text:
            atom_text = text
            working_mirror = mp
            break
        last_err = err or "atom-unavailable"

    if not atom_text:
        return False, [], last_err or "atom-fetch-failed"

    entries = re.findall(r"<entry>([\s\S]*?)</entry>", atom_text, flags=re.I)
    candidates: List[Tuple[str, str]] = []
    for entry in entries:
        m_tag = re.search(r"/releases/tag/([^<\"'\s]+)", entry)
        if not m_tag:
            m_tag = re.search(r"<id>tag:github\.com,[^:]+:[^<]*?/releases/tag/([^<]+)</id>", entry)
        if not m_tag:
            continue
        tag = urllib.parse.unquote(_html.unescape(m_tag.group(1)))
        if tag_prefix and not tag.lower().startswith(tag_prefix.lower()):
            continue
        m_upd = re.search(r"<updated>([^<]+)</updated>", entry)
        published_at = m_upd.group(1).strip() if m_upd else ""
        candidates.append((tag, published_at))
        if len(candidates) >= max_results:
            break

    releases: List[Dict[str, Any]] = []
    for tag, published_at in candidates:
        exp_url = f"https://github.com/{repo}/releases/expanded_assets/{urllib.parse.quote(tag)}"
        assets: List[Dict[str, Any]] = []
        for mp in ([working_mirror] + [m for m in mirrors if m != working_mirror]):
            ok, html_body, _code, _hdrs, _err = _http_get_text(
                _apply_mirror(exp_url, mp),
                timeout=timeout,
                headers={"Accept-Language": "zh-CN,zh;q=0.9"},
            )
            if ok and "/releases/download/" in html_body:
                assets = _parse_expanded_assets_html(html_body, repo, tag)
                if assets:
                    break
        if assets:
            releases.append({
                "tag_name": tag,
                "version": extract_version_from_tag(tag, tag_prefix),
                "published_at": published_at,
                "body": "",
                "assets": assets,
                "source": "html-atom",
            })

    if not releases:
        return False, [], "no-usable-releases-via-atom"
    return True, releases, ""


def fetch_github_releases(
    repo: str,
    tag_prefix: Optional[str] = None,
    mirror_prefix: Optional[str] = None,
    per_page: int = 25,
    max_results: int = 12,
    timeout: int = 10,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    """
    Fetch recent GitHub releases for `repo` (e.g. 'zexprokk/zexpro-addons').
    Tries GitHub API first (direct, then mirror), and transparently falls back to
    Atom + expanded_assets HTML scraping if API is rate-limited or unreachable.
    """
    api_url = f"https://api.github.com/repos/{repo}/releases?per_page={per_page}"
    api_headers = {
        "User-Agent": "DM-Toolbox-Updater/1.0",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    api_candidates = [""]
    if mirror_prefix:
        api_candidates.append(mirror_prefix)

    last_err = ""
    raw_items: Optional[List[Dict[str, Any]]] = None

    for mp in api_candidates:
        ok, raw, code, hdrs, err = _http_get_text(_apply_mirror(api_url, mp), timeout=timeout, headers=api_headers)
        if ok and raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    raw_items = parsed
                    break
            except Exception as e:
                last_err = str(e)
        else:
            if code in (403, 429) or hdrs.get("x-ratelimit-remaining") == "0":
                last_err = f"rate-limited ({code})"
            else:
                last_err = err or f"HTTP {code}"

    if raw_items is not None:
        normalized: List[Dict[str, Any]] = []
        for rel in raw_items:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or "").strip()
            if not tag:
                continue
            if tag_prefix and not tag.lower().startswith(tag_prefix.lower()):
                continue
            assets = []
            for a in rel.get("assets", []) or []:
                if not isinstance(a, dict):
                    continue
                digest = str(a.get("digest") or "")
                sha = digest[7:].lower() if digest.lower().startswith("sha256:") else ""
                assets.append({
                    "name": a.get("name", ""),
                    "browser_download_url": a.get("browser_download_url", ""),
                    "size": int(a.get("size") or 0),
                    "sha256": sha,
                })
            if not assets:
                continue
            normalized.append({
                "tag_name": tag,
                "version": extract_version_from_tag(tag, tag_prefix),
                "published_at": rel.get("published_at", ""),
                "body": rel.get("body", "") or "",
                "assets": assets,
                "source": "api",
            })
            if len(normalized) >= max_results:
                break
        if normalized:
            return True, normalized, ""
        # Empty list after prefix filter or zero assets: do not treat as fatal if repo genuinely has none
        if not tag_prefix:
            return False, [], "no-usable-release"

    # Fallback to Atom + HTML mirrors
    ok_html, html_rels, html_err = _fetch_releases_via_atom_html(
        repo=repo,
        tag_prefix=tag_prefix,
        mirror_prefix=mirror_prefix,
        max_results=max_results,
        timeout=timeout,
    )
    if ok_html:
        return True, html_rels, ""
    return False, [], last_err or html_err or "all-sources-failed"


def download_file_resilient(
    url: str,
    dest_path: str | Path,
    mirror_prefix: Optional[str] = None,
    expected_sha256: str = "",
    timeout: int = 30,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    Download a file with multi-mirror failover, `.part` resume, cancellation, and optional SHA-256 verification.
    """
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")

    def _is_cancelled() -> bool:
        try:
            return bool(cancel_check and cancel_check())
        except Exception:
            return False

    def _cleanup_part() -> None:
        try:
            part.unlink(missing_ok=True)
        except Exception:
            pass

    if _is_cancelled():
        return False, CANCELLED_ERROR_MSG

    mirrors = _build_mirror_candidates(mirror_prefix)
    last_err = "all-mirrors-failed"

    for mp in mirrors:
        if _is_cancelled():
            _cleanup_part()
            return False, CANCELLED_ERROR_MSG

        target_url = _apply_mirror(url, mp)
        existing_size = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": "DM-Toolbox-Downloader/1.0"}
        if existing_size > 0:
            headers["Range"] = f"bytes={existing_size}-"

        req = urllib.request.Request(target_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if hasattr(cancel_check, "attach_response"):
                    cancel_check.attach_response(resp)
                try:
                    status = getattr(resp, "status", 200)
                    if status == 206 and existing_size > 0:
                        mode = "ab"
                        downloaded = existing_size
                    else:
                        mode = "wb"
                        downloaded = 0

                    cl = resp.headers.get("Content-Length")
                    chunk_total = int(cl) if cl and cl.isdigit() else 0
                    total = (downloaded + chunk_total) if (status == 206 and chunk_total > 0) else chunk_total

                    with open(part, mode) as out_f:
                        while True:
                            if _is_cancelled():
                                raise DownloadCancelledError(CANCELLED_ERROR_MSG)
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            if _is_cancelled():
                                raise DownloadCancelledError(CANCELLED_ERROR_MSG)
                            out_f.write(chunk)
                            downloaded += len(chunk)
                            if progress_cb:
                                try:
                                    progress_cb(downloaded, total)
                                except DownloadCancelledError:
                                    raise
                                except Exception:
                                    pass
                finally:
                    if hasattr(cancel_check, "detach_response"):
                        cancel_check.detach_response()

            if _is_cancelled():
                _cleanup_part()
                return False, CANCELLED_ERROR_MSG

            if expected_sha256:
                actual = calculate_sha256(part)
                if actual != expected_sha256.lower():
                    _cleanup_part()
                    last_err = f"sha256-mismatch (expected {expected_sha256[:12]}, got {actual[:12]})"
                    continue

            os.replace(str(part), str(dest))
            return True, ""

        except DownloadCancelledError:
            _cleanup_part()
            return False, CANCELLED_ERROR_MSG
        except urllib.error.HTTPError as e:
            if _is_cancelled():
                _cleanup_part()
                return False, CANCELLED_ERROR_MSG
            if e.code == 416 and part.exists():
                part.unlink(missing_ok=True)
            last_err = f"HTTP {e.code}: {e.reason}"
        except Exception as e:
            if _is_cancelled():
                _cleanup_part()
                return False, CANCELLED_ERROR_MSG
            last_err = str(e)

    _cleanup_part()
    return False, last_err


def inspect_local_pe_addon(file_path: str | Path) -> Dict[str, Any]:
    """
    Validate a local `.addon64` / `.addon32` / `.dll` file before importing:
    1. File extension check
    2. File size sanity check (100 KB .. 400 MB)
    3. PE magic check (`MZ` + `PE\\x00\\x00`)
    4. Channel signature detection (lecram, shortfuse, mfg, uplift, dashdogy, dlssnr)
    5. Version extraction & SHA-256 hash
    """
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": "文件不存在或不可读"}

    ext = p.suffix.lower()
    if ext not in (".addon64", ".addon32", ".dll"):
        return {"ok": False, "error": f"不支持的文件扩展名: {ext}（仅支持 .addon64 / .addon32 / .dll）"}

    size = p.stat().st_size
    if size < 50 * 1024:
        return {"ok": False, "error": f"文件过小 ({size} bytes)，不是有效的组件二进制"}
    if size > 450 * 1024 * 1024:
        return {"ok": False, "error": f"文件过大 ({size // (1024*1024)} MB)，超出允许上限"}

    try:
        with open(p, "rb") as f:
            head = f.read(min(size, 24 * 1024 * 1024))
    except Exception as e:
        return {"ok": False, "error": f"读取文件失败: {e}"}

    if len(head) < 0x40 or not head.startswith(b"MZ"):
        return {"ok": False, "error": "不是有效的 Windows PE 文件（缺少 MZ 头）"}
    pe_off = int.from_bytes(head[0x3C:0x40], "little")
    if pe_off <= 0 or pe_off + 4 > len(head) or head[pe_off:pe_off + 4] != b"PE\x00\x00":
        return {"ok": False, "error": "不是有效的 Windows PE 文件（缺少 PE 签名）"}

    low = head.lower()
    name_low = p.name.lower()

    # Channel classification
    channel = "unknown"
    if b"mfgunlocker" in low or b"rtx40mfg" in low or "mfgunlocker" in name_low:
        channel = "dashdogy"
    elif b"mfgadaunlock" in low or b"renodx.mfgunlock" in low or "mfgunlock" in name_low:
        channel = "mavismmg"
    elif b"gitc-uplift" in low or b"gitc uplift" in low or "gitc-uplift" in name_low:
        channel = "uplift"
    elif b"dlss5-nr" in low or b"lecram" in low or "lecram" in name_low or "dlss5-nr" in name_low:
        channel = "lecram"
    elif b"renodx-dlss" in low or b"renodx dlss" in low or b"shortfuse" in low or "renodx-dlss" in name_low:
        channel = "shortfuse"
    elif "nvngx_dlssnr" in name_low or b"nvngx_dlssnr" in low:
        channel = "dlssnr"
    elif "optiscaler" in name_low or b"optiscaler" in low:
        channel = "optiscaler"

    # Version detection: PE FileVersion -> embedded build=v... -> filename -> mtime
    ver = get_pe_file_version(p)
    if not ver:
        m_build = re.search(rb"build=v(\d[\d.]*(?:-[a-z]+\d*)?)", head, flags=re.I)
        if m_build:
            ver = m_build.group(1).decode("ascii", errors="ignore")
    if not ver:
        m_fn = re.search(r"v?(\d+(?:\.\d+)+(?:-(?:dev|beta|rc|alpha|pre)\d*)?)", p.name, flags=re.I)
        if m_fn:
            ver = m_fn.group(1)
    if not ver:
        ver = time.strftime("%Y%m%d", time.localtime(p.stat().st_mtime))

    sha256 = calculate_sha256(p)
    return {
        "ok": True,
        "file": p.name,
        "ext": ext,
        "size": size,
        "channel": channel,
        "version": ver,
        "sha256": sha256,
    }
