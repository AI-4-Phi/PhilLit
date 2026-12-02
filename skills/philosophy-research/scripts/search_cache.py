#!/usr/bin/env python3
"""
Simple filesystem-based caching for search results.

Cache keys are generated from query parameters and results are stored as
pickled files with timestamps. Stale entries are automatically cleaned up.

Usage:
    from search_cache import get_cache, put_cache, cache_key

    key = cache_key(source="s2", query="free will", limit=20)
    cached = get_cache(key)
    if cached:
        return cached

    results = expensive_search()
    put_cache(key, results)
"""

import hashlib
import json
import os
import pickle
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from cache_root import cache_root

# Test hook: when set, cache_dir() returns it. Otherwise the cache lives under
# cache_root() (per user, under home unless PHILLIT_CACHE_DIR names another
# folder), resolved per call; home also survives reboots, matching the 7-day TTL.
CACHE_DIR: Optional[Path] = None
DEFAULT_TTL = 7 * 24 * 60 * 60  # 7 days in seconds


def cache_dir() -> Path:
    """The search cache folder: the test hook, else cache_root()/search_cache."""
    return CACHE_DIR if CACHE_DIR is not None else cache_root() / "search_cache"


def cache_key(source: str, **params) -> str:
    """
    Generate a cache key from source and parameters.

    Args:
        source: Data source name (e.g., "s2", "openalex", "arxiv")
        **params: Query parameters to include in the key

    Returns:
        SHA256 hash of the normalized parameters

    Example:
        >>> cache_key(source="s2", query="free will", limit=20)
        's2_a1b2c3d4...'
    """
    # Sort params for consistent hashing
    sorted_params = sorted(params.items())

    # Create stable JSON representation
    param_str = json.dumps(sorted_params, sort_keys=True)

    # Hash the parameters
    hash_obj = hashlib.sha256(param_str.encode())
    hash_hex = hash_obj.hexdigest()[:16]  # Use first 16 chars

    return f"{source}_{hash_hex}"


def get_cache(key: str, ttl: int = DEFAULT_TTL) -> Optional[Any]:
    """
    Retrieve cached result if it exists and is fresh.

    Args:
        key: Cache key from cache_key()
        ttl: Time-to-live in seconds (default: 7 days)

    Returns:
        Cached result if found and fresh, None otherwise.

    Limitation: returns None for both a cache miss and a cached None value.
    Callers cannot distinguish the two cases. Caching None values is therefore
    unsupported — put_cache(key, None) will appear to succeed but get_cache
    will always look like a miss for that key.
    """
    cache_file = cache_dir() / f"{key}.pkl"

    if not cache_file.exists():
        return None

    try:
        # Check if cache is stale
        mtime = cache_file.stat().st_mtime
        age = time.time() - mtime

        if age >= ttl:
            # Stale cache, remove it
            cache_file.unlink()
            return None

        # Load and return cached result
        with open(cache_file, "rb") as f:
            return pickle.load(f)

    except Exception:  # noqa: BLE001 - a truncated pickle raises EOFError, others vary
        # Corrupted or inaccessible cache, remove it
        try:
            cache_file.unlink()
        except OSError:
            pass
        return None


def put_cache(key: str, result: Any) -> bool:
    """
    Store result in cache.

    Args:
        key: Cache key from cache_key()
        result: Result to cache (must be picklable)

    Returns:
        True if successful, False otherwise.

    Note: caching None values is unsupported. get_cache() cannot distinguish
    a cached None from a cache miss, so callers will always see a miss.
    """
    try:
        # Ensure cache directory exists
        cache_dir().mkdir(parents=True, exist_ok=True)

        cache_file = cache_dir() / f"{key}.pkl"

        # Write to a temp file of this writer's own (two writers of one key
        # must not truncate each other's), then rename for atomicity. The
        # suffix is not .pkl, so clear_cache and cache_stats never see it.
        fd, tmp_name = tempfile.mkstemp(dir=cache_dir(), prefix=f"{key}.", suffix=".tmp")
        temp_file = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                pickle.dump(result, f, protocol=pickle.HIGHEST_PROTOCOL)
            # Atomic rename
            temp_file.replace(cache_file)
        except BaseException:
            try:
                temp_file.unlink()
            except OSError:
                pass
            raise

        return True

    except (OSError, pickle.PickleError):
        return False


def clear_cache(source: Optional[str] = None) -> int:
    """
    Clear cache entries.

    Args:
        source: If provided, only clear entries for this source.
                If None, clear entire cache.

    Returns:
        Number of entries removed
    """
    if not cache_dir().exists():
        return 0

    count = 0
    pattern = f"{source}_*.pkl" if source else "*.pkl"

    for cache_file in cache_dir().glob(pattern):
        try:
            cache_file.unlink()
            count += 1
        except OSError:
            pass

    return count


def cache_stats() -> dict:
    """
    Get cache statistics.

    Returns:
        Dict with cache size, entry count, oldest/newest timestamps
    """
    if not cache_dir().exists():
        return {
            "exists": False,
            "entry_count": 0,
            "total_size_bytes": 0,
        }

    entries = list(cache_dir().glob("*.pkl"))

    if not entries:
        return {
            "exists": True,
            "entry_count": 0,
            "total_size_bytes": 0,
        }

    total_size = sum(f.stat().st_size for f in entries)
    oldest = min(f.stat().st_mtime for f in entries)
    newest = max(f.stat().st_mtime for f in entries)

    return {
        "exists": True,
        "entry_count": len(entries),
        "total_size_bytes": total_size,
        "oldest_entry_age_seconds": time.time() - oldest,
        "newest_entry_age_seconds": time.time() - newest,
    }


if __name__ == "__main__":
    # Simple CLI for cache management
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Manage philosophy research cache")
    parser.add_argument("--stats", action="store_true", help="Show cache statistics")
    parser.add_argument("--clear", action="store_true", help="Clear entire cache")
    parser.add_argument("--clear-source", metavar="SOURCE", help="Clear cache for specific source")

    args = parser.parse_args()

    if args.stats:
        stats = cache_stats()
        print(json.dumps(stats, indent=2))

    elif args.clear:
        count = clear_cache()
        print(f"Cleared {count} cache entries")

    elif args.clear_source:
        count = clear_cache(args.clear_source)
        print(f"Cleared {count} cache entries for source '{args.clear_source}'")

    else:
        parser.print_help()
        sys.exit(1)
