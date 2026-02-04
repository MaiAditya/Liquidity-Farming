#!/usr/bin/env python3
"""
Standalone script to run discover-top-events logic with step-by-step logging.
Use this to debug why the API returns no results.

Usage:
  cd Liquidity-Farming && python discover_top_events_debug.py
  python discover_top_events_debug.py --limit 500 --max-events-to-analyze 500   # parallel (default, 10 workers)
  python discover_top_events_debug.py --limit 500 --max-events-to-analyze 500 --workers 15   # faster
  python discover_top_events_debug.py --limit 20 --sequential   # one-by-one (clearer logs, slower)
"""

import argparse
import importlib.util
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

# Ensure we run from script directory so api.py can find "Liquidity Farming.py"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)


def load_api_module():
    """Load api.py (the file) as api_module, since 'api' may be the api/ package."""
    api_py = os.path.join(SCRIPT_DIR, "api.py")
    spec = importlib.util.spec_from_file_location("api_module", api_py)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["api_module"] = mod
    spec.loader.exec_module(mod)
    return mod


def setup_logging(level: str) -> None:
    level_map = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
    }
    log_level = level_map.get(level.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # Reduce noise from requests/urllib3
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Discover top events with step-by-step logging (debug script)"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Max events to fetch from Gamma API; we paginate in batches of 500 (default: 50)",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=10,
        help="Number of top events to return (default: 10)",
    )
    parser.add_argument(
        "--max-events-to-analyze",
        type=int,
        default=20,
        help="Max events to analyze (capped to avoid timeout) (default: 20)",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=None,
        metavar="SECS",
        help="Stop after SECS seconds; if omitted, wait for all events (default: wait for all)",
    )
    parser.add_argument(
        "--sequential",
        action="store_true",
        help="Analyze events one-by-one (slower but clearer logs)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=30,
        help="Parallel event workers when not using --sequential (default: 30)",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Logging level (default: INFO)",
    )
    args = parser.parse_args()

    setup_logging(args.log_level)
    log = logging.getLogger(__name__)

    log.info("=== Discover top events (debug) ===")
    log.info(
        "Config: limit=%s, top_n=%s, max_events_to_analyze=%s, timeout=%s, sequential=%s, workers=%s",
        args.limit,
        args.top_n,
        args.max_events_to_analyze,
        f"{args.request_timeout}s" if args.request_timeout is not None else "none (wait for all)",
        args.sequential,
        args.workers if not args.sequential else 1,
    )

    # Import after logging so we see "Loading API module..." etc.
    log.info("Loading API module (api.py) and liquidity_farming...")
    try:
        api = load_api_module()
        check_event_has_rewards = api.check_event_has_rewards
        analyze_single_event = api.analyze_single_event
    except Exception as e:
        log.exception("Failed to import api: %s", e)
        sys.exit(1)
    log.info("API module loaded OK")

    start_time = time.time()

    # Step 1: Fetch events from Gamma API (paginate; API returns max 500 per request)
    page_size = 500
    to_fetch = min(args.limit, 10000)  # cap single run at 10k
    url = "https://gamma-api.polymarket.com/events"
    events = []
    try:
        import requests
        offset = 0
        while offset < to_fetch:
            params = {
                "active": "true",
                "closed": "false",
                "limit": min(page_size, to_fetch - offset),
                "offset": offset,
            }
            log.info("Step 1: Fetching events from Gamma API (offset=%s, limit=%s)...", offset, params["limit"])
            response = requests.get(url, params=params, timeout=60)
            response.raise_for_status()
            page = response.json()
            if not isinstance(page, list):
                page = page.get("data", [])
            if not page:
                break
            events.extend(page)
            offset += len(page)
            if len(page) < page_size:
                break
            if offset >= to_fetch:
                break
    except Exception as e:
        log.exception("Failed to fetch events: %s", e)
        sys.exit(1)

    # Deduplicate by slug (in case API ignores offset)
    seen = set()
    unique = []
    for e in events:
        s = e.get("slug")
        if s and s not in seen:
            seen.add(s)
            unique.append(e)
    events = unique
    total_events = len(events)
    log.info("Step 1 done: fetched %s unique events (requested up to %s)", total_events, to_fetch)
    if total_events == 0:
        log.warning("No events returned. Check API or limit.")
        sys.exit(0)
    for i, e in enumerate(events[:3]):
        log.debug("  event[%s] slug=%s title=%s", i, e.get("slug"), (e.get("title") or "")[:50])

    # Step 2: Filter events with rewards
    log.info("Step 2: Filtering events with rewards...")
    events_with_rewards = [e for e in events if check_event_has_rewards(e)]
    count_rewards = len(events_with_rewards)
    log.info("Step 2 done: %s events have rewards (out of %s)", count_rewards, total_events)
    if count_rewards == 0:
        log.warning("No events with rewards. Try increasing --limit or check reward criteria.")
        sys.exit(0)
    for i, e in enumerate(events_with_rewards[:5]):
        log.info("  [%s] slug=%s", i, e.get("slug"))

    # Cap how many we analyze
    to_analyze = events_with_rewards[: args.max_events_to_analyze]
    log.info("Step 3: Analyzing %s events (capped from %s)...", len(to_analyze), count_rewards)

    analyzed = []
    deadline = (time.time() + args.request_timeout) if args.request_timeout is not None else None
    per_event_timeout = 15

    if args.sequential:
        # Sequential: one-by-one with clear logs
        for idx, event in enumerate(to_analyze):
            if deadline is not None and time.time() >= deadline:
                log.warning("Stopping: request timeout reached")
                break
            slug = event.get("slug")
            title = (event.get("title") or slug)[:50]
            log.info("  [%s/%s] Analyzing slug=%s ...", idx + 1, len(to_analyze), slug)
            try:
                result = analyze_single_event(event)
                if result is None:
                    log.info("       -> no result (event skipped or failed)")
                elif result.lp_markets_count == 0:
                    log.info("       -> 0 LP-worthy markets")
                else:
                    log.info(
                        "       -> OK lp_markets=%s capital_eff=%.4f weighted_roi=%.2f%%",
                        result.lp_markets_count,
                        result.capital_efficiency_score,
                        result.weighted_avg_roi,
                    )
                    analyzed.append(result)
            except Exception as e:
                log.exception("       -> error: %s", e)
    else:
        # Parallel: wait for all (or until request_timeout if set)
        log.info("Step 3: Using %s parallel workers", args.workers)
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_to_event = {
                executor.submit(analyze_single_event, event): event
                for event in to_analyze
            }
            pending = set(future_to_event.keys())
            completed_count = 0
            while pending:
                if deadline is not None and time.time() >= deadline:
                    log.warning("Stopping: request timeout reached")
                    break
                remaining = (min(5.0, deadline - time.time()) if deadline is not None else 5.0)
                if deadline is not None and remaining <= 0:
                    break
                done, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
                for future in done:
                    completed_count += 1
                    event = future_to_event.get(future)
                    slug = event.get("slug") if event else "?"
                    try:
                        result = future.result(timeout=per_event_timeout)
                        if result is not None and result.lp_markets_count > 0:
                            analyzed.append(result)
                            log.info(
                                "[%s/%s] slug=%s -> lp_markets=%s capital_eff=%.4f",
                                completed_count,
                                len(to_analyze),
                                slug,
                                result.lp_markets_count,
                                result.capital_efficiency_score,
                            )
                        else:
                            log.debug("[%s/%s] slug=%s -> skipped (no LP markets)", completed_count, len(to_analyze), slug)
                    except Exception as e:
                        log.warning("[%s/%s] slug=%s -> error: %s", completed_count, len(to_analyze), slug, e)
            for f in pending:
                f.cancel()
            try:
                wait(pending, timeout=1)
            except Exception:
                pass

    # Step 4: Sort and report
    elapsed = time.time() - start_time
    analyzed.sort(key=lambda x: x.capital_efficiency_score, reverse=True)
    top = analyzed[: args.top_n]

    log.info("=== Summary ===")
    log.info("Total events fetched: %s", total_events)
    log.info("Events with rewards: %s", count_rewards)
    log.info("Events analyzed: %s", len(to_analyze))
    log.info("Events with LP markets: %s", len(analyzed))
    log.info("Top events returned: %s", len(top))
    log.info("Time elapsed: %.1fs", elapsed)

    if not top:
        log.warning("No LP-worthy events found. Check logs above for per-event failures.")
        sys.exit(0)

    log.info("--- Top %s events (by capital efficiency) ---", len(top))
    for i, ev in enumerate(top):
        log.info(
            "  %s. %s | slug=%s | lp_markets=%s | capital_eff=%.4f | roi=%.2f%%",
            i + 1,
            (ev.event_title or ev.event_slug)[:45],
            ev.event_slug,
            ev.lp_markets_count,
            ev.capital_efficiency_score,
            ev.weighted_avg_roi,
        )
    log.info("Done.")


if __name__ == "__main__":
    main()
