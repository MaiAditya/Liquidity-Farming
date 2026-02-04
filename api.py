from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, TYPE_CHECKING
from contextlib import asynccontextmanager

if TYPE_CHECKING:
    from typing import ForwardRef
import sys
import importlib.util
import os
import requests
import time
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import threading

# Import the liquidity farming module
current_dir = os.path.dirname(os.path.abspath(__file__))
liquidity_file = os.path.join(current_dir, "Liquidity Farming.py")
spec = importlib.util.spec_from_file_location("liquidity_farming", liquidity_file)
liquidity_farming = importlib.util.module_from_spec(spec)
sys.modules["liquidity_farming"] = liquidity_farming
spec.loader.exec_module(liquidity_farming)

# In-memory cache for top events
# Structure: {cache_key: {"data": response, "timestamp": float, "expires_at": float}}
_events_cache: Dict[str, Dict] = {}
_cache_lock = threading.Lock()
CACHE_TTL = 600  # 10 minutes in seconds

# Background task flag
_cache_refresh_task: Optional[asyncio.Task] = None
_cache_initialized = threading.Event()
_cache_refreshing = threading.Event()

def get_cache_key(limit: int, top_n: int) -> str:
    """Generate cache key for top events"""
    return f"top_events_{limit}_{top_n}"

def get_cached_events(limit: int, top_n: int) -> Optional["DiscoverEventsResponse"]:
    """Get cached events if available and fresh"""
    cache_key = get_cache_key(limit, top_n)
    with _cache_lock:
        if cache_key in _events_cache:
            cache_entry = _events_cache[cache_key]
            current_time = time.time()
            if current_time < cache_entry["expires_at"]:
                # Return cached data (it's already a DiscoverEventsResponse object)
                cached_data = cache_entry["data"]
                print(f"[Cache] Returning cached data: {len(cached_data.top_events) if cached_data and hasattr(cached_data, 'top_events') else 0} events")
                return cached_data
            else:
                # Cache expired, remove it
                print(f"[Cache] Cache expired for key: {cache_key}")
                del _events_cache[cache_key]
        else:
            print(f"[Cache] No cache found for key: {cache_key}")
    return None

def set_cached_events(limit: int, top_n: int, data: "DiscoverEventsResponse"):
    """Store events in cache"""
    cache_key = get_cache_key(limit, top_n)
    with _cache_lock:
        _events_cache[cache_key] = {
            "data": data,  # Store the Pydantic model directly
            "timestamp": time.time(),
            "expires_at": time.time() + CACHE_TTL
        }
        print(f"[Cache] Stored {len(data.top_events)} events in cache with key: {cache_key}")
        print(f"[Cache] Cache will expire at: {datetime.fromtimestamp(_events_cache[cache_key]['expires_at']).isoformat()}")
        
        # Verify cache was stored
        if cache_key in _events_cache:
            verify_data = _events_cache[cache_key]["data"]
            print(f"[Cache] Verification: Cache contains {len(verify_data.top_events) if verify_data and hasattr(verify_data, 'top_events') else 0} events")
        print(f"[Cache] Cache will expire at: {datetime.fromtimestamp(_events_cache[cache_key]['expires_at']).isoformat()}")

async def refresh_cache_background(limit: int = 5000, top_n: int = 100):
    """
    Background function to refresh cache with optimized batch processing
    Processes 5000 events in parallel batches for faster execution
    """
    while True:
        try:
            print(f"[Cache Refresh] Starting cache refresh at {datetime.now().isoformat()}")
            start_time = time.time()
            
            # Fetch active events from Gamma API with pagination
            # API might limit to 500 per request, so we'll fetch in chunks
            url = "https://gamma-api.polymarket.com/events"
            all_events = []
            page_size = 500  # API limit per request
            max_events = 15000
            offset = 0
            
            print(f"[Cache Refresh] Fetching events (target: {max_events})...")
            while len(all_events) < max_events:
                params = {
                    "active": "true",
                    "closed": "false",
                    "limit": page_size,
                    "offset": offset
                }
                
                try:
                    response = requests.get(url, params=params, timeout=60)
                    response.raise_for_status()
                    data = response.json()
                    
                    if isinstance(data, list):
                        page_events = data
                    else:
                        page_events = data.get("data", [])
                    
                    if not page_events or len(page_events) == 0:
                        break  # No more events
                    
                    all_events.extend(page_events)
                    offset += len(page_events)
                    
                    print(f"[Cache Refresh] Fetched {len(all_events)} events so far...")
                    
                    # If we got fewer than requested, we've reached the end
                    if len(page_events) < page_size:
                        break
                        
                except Exception as e:
                    print(f"[Cache Refresh] Error fetching events at offset {offset}: {e}")
                    break
            
            events = all_events[:max_events]  # Limit to max_events
            total_events_checked = len(events)
            print(f"[Cache Refresh] Total events fetched: {total_events_checked}")
            
            # Filter events with rewards
            events_with_rewards = [e for e in events if check_event_has_rewards(e)]
            events_with_rewards_count = len(events_with_rewards)
            
            print(f"[Cache Refresh] Found {events_with_rewards_count} events with rewards out of {total_events_checked} total events fetched")
            
            if events_with_rewards_count == 0:
                print("[Cache Refresh] No events with rewards found")
                await asyncio.sleep(CACHE_TTL)
                continue
            
            # Process events in batches for better performance
            batch_size = 100  # Process 100 events at a time (larger batches)
            analyzed_events = []
            max_concurrent = 50  # Significantly increased concurrency for faster processing
            semaphore = asyncio.Semaphore(max_concurrent)
            per_event_timeout = 15  # Reduced timeout for faster processing
            
            async def analyze_with_semaphore(event_data):
                async with semaphore:
                    try:
                        result = await asyncio.wait_for(
                            analyze_single_event_async(event_data),
                            timeout=per_event_timeout
                        )
                        return result
                    except (asyncio.TimeoutError, Exception):
                        return None
            
            # Process in batches
            total_batches = (events_with_rewards_count + batch_size - 1) // batch_size
            print(f"[Cache Refresh] Will process {events_with_rewards_count} events in {total_batches} batches")
            completed_count = 0
            
            for batch_num in range(total_batches):
                batch_start = batch_num * batch_size
                batch_end = min(batch_start + batch_size, events_with_rewards_count)
                batch_events = events_with_rewards[batch_start:batch_end]
                
                print(f"[Cache Refresh] Processing batch {batch_num + 1}/{total_batches} ({len(batch_events)} events)")
                
                # Create tasks for this batch
                tasks = [asyncio.create_task(analyze_with_semaphore(event)) for event in batch_events]
                
                # Wait for batch to complete
                batch_results = await asyncio.gather(*tasks, return_exceptions=True)
                
                for result in batch_results:
                    completed_count += 1
                    # Use the SAME logic as the original working version
                    # Only include events with lp_markets_count > 0 (this was working before)
                    if result is not None and hasattr(result, 'lp_markets_count') and result.lp_markets_count > 0:
                        analyzed_events.append(result)
                
                # Small delay between batches to avoid overwhelming the API
                if batch_num < total_batches - 1:
                    await asyncio.sleep(0.1)  # Reduced delay for faster processing
            
            print(f"[Cache Refresh] Analyzed {len(analyzed_events)} events with LP markets (out of {events_with_rewards_count} events with rewards)")
            
            # Use the SAME ranking logic as the original working version
            # Rank by capital efficiency score (descending) - NO ADDITIONAL FILTERING
            analyzed_events.sort(
                key=lambda x: x.capital_efficiency_score,
                reverse=True
            )
            
            # Get top N events - EXACTLY like the original version
            top_events = analyzed_events[:top_n]
            
            print(f"[Cache Refresh] Selected top {len(top_events)} events (requested {top_n})")
            
            processing_time = time.time() - start_time
            
            # DiscoverEventsResponse is defined later in this module, but accessible at runtime
            # Access it from the module's namespace
            import sys
            current_module = sys.modules[__name__]
            DiscoverEventsResponse = getattr(current_module, 'DiscoverEventsResponse')
            
            response = DiscoverEventsResponse(
                success=True,
                total_events_checked=total_events_checked,
                events_with_rewards=events_with_rewards_count,
                events_with_lp_markets=len(top_events),
                top_events=top_events,
                processing_time_seconds=round(processing_time, 2),
                message=f"Cache refreshed - Processed {completed_count}/{events_with_rewards_count} events"
            )
            
            # Update cache
            print(f"[Cache Refresh] Storing {len(top_events)} events in cache...")
            set_cached_events(limit, top_n, response)
            _cache_initialized.set()
            
            # Verify cache was stored
            cached_check = get_cached_events(limit, top_n)
            if cached_check:
                print(f"[Cache Refresh] Cache verified: {len(cached_check.top_events)} events in cache")
            else:
                print(f"[Cache Refresh] WARNING: Cache was not stored properly!")
            
            print(f"[Cache Refresh] Cache updated with {len(top_events)} valid events in {processing_time:.2f}s")
            
            # Wait for next refresh (10 minutes)
            await asyncio.sleep(CACHE_TTL)
            
        except Exception as e:
            print(f"[Cache Refresh] Error: {str(e)}")
            import traceback
            traceback.print_exc()
            # Wait 60 seconds before retrying on error
            await asyncio.sleep(60)

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for startup and shutdown
    Starts background cache refresh task on startup and waits for initial cache
    """
    global _cache_refresh_task
    
    # Startup: Start background cache refresh task
    print("[Startup] Starting background cache refresh task...")
    print("[Startup] Populating initial cache - this may take a few minutes...")
    # Use standard cache key: process 100 events, return top 100
    # This cache will be used for all requests regardless of their limit/top_n params
    _cache_refresh_task = asyncio.create_task(refresh_cache_background(100, 100))
    
    # Wait for initial cache to be populated before allowing server to start
    print("[Startup] Waiting for initial cache population...")
    max_wait_time = 600  # 10 minutes max wait
    for i in range(max_wait_time):
        if _cache_initialized.is_set():
            print(f"[Startup] Initial cache populated successfully after {i} seconds")
            break
        await asyncio.sleep(1)
        if i % 30 == 0 and i > 0:
            print(f"[Startup] Still populating cache... ({i}/{max_wait_time} seconds)")
    else:
        print("[Startup] Warning: Initial cache population taking longer than expected, starting server anyway")
    
    yield
    
    # Shutdown: Cancel background task
    print("[Shutdown] Stopping background cache refresh task...")
    if _cache_refresh_task:
        _cache_refresh_task.cancel()
        try:
            await _cache_refresh_task
        except asyncio.CancelledError:
            pass

app = FastAPI(title="Liquidity Farming API", version="1.0.0", lifespan=lifespan)

def calculate_apy(daily_roi_pct: float) -> float:
    """
    Calculate APY from daily ROI percentage
    APY = (1 + daily_roi_pct / 100) ^ 365 - 1
    Returns APY as percentage
    """
    if daily_roi_pct <= 0:
        return 0.0
    try:
        daily_rate = daily_roi_pct / 100.0
        apy = ((1 + daily_rate) ** 365 - 1) * 100
        return max(0.0, apy)  # Ensure non-negative
    except (OverflowError, ValueError):
        return 0.0

# Enable CORS for Streamlit
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class AnalyzeRequest(BaseModel):
    slug: str

class Order(BaseModel):
    market: str
    side: str
    price: float
    size: float

class MarketResult(BaseModel):
    question: str
    midpoint: float
    regime: str
    Q_one: float
    Q_two: float
    total_Q: float
    bottleneck: str
    orders: List[Order]
    delta_Q: float
    expected_usd_per_day: float
    capital: float
    roi_daily_pct: float
    apy_pct: float = 0.0

class AnalyzeResponse(BaseModel):
    success: bool
    results: List[MarketResult]
    message: Optional[str] = None

class EventAnalysisResult(BaseModel):
    event_slug: str
    event_title: str
    total_daily_reward: float
    total_capital: float
    capital_efficiency_score: float
    weighted_avg_roi: float
    lp_markets_count: int
    best_market_roi: float
    apy_pct: float = 0.0
    markets: List[MarketResult]

class DiscoverEventsRequest(BaseModel):
    limit: Optional[int] = 500
    top_n: Optional[int] = 100

class DiscoverEventsResponse(BaseModel):
    success: bool
    total_events_checked: int
    events_with_rewards: int
    events_with_lp_markets: int
    top_events: List[EventAnalysisResult]
    processing_time_seconds: float
    message: Optional[str] = None

def analyze_event_api(slug: str):
    """
    Wrapper around analyze_event that returns data without printing
    """
    try:
        event = liquidity_farming.fetch_market_from_slug(slug)
        
        if not event or "markets" not in event:
            raise ValueError("Invalid event data: no markets found")
        
        results = []
        errors = []

        # Process each market individually - filtering one market doesn't affect others
        for market in event["markets"]:
            try:
                # Check if market has required fields
                if "clobTokenIds" not in market:
                    continue
                clob_rewards = market.get("clobRewards")
                if not clob_rewards or (isinstance(clob_rewards, list) and len(clob_rewards) == 0):
                    continue
                if "rewardsMinSize" not in market or "rewardsMaxSpread" not in market:
                    continue
                    
                res = liquidity_farming.analyze_binary_market(market)
                if res is not None:
                    # Filter out individual markets with ROI > 100% (likely calculation errors)
                    # This only removes THIS specific market, other markets in the event are still processed
                    if res.get("roi_daily_pct", 0) <= 100:
                        results.append(res)
                    # If ROI > 100%, this market is skipped but we continue to next market
            except Exception as e:
                # Collect errors but continue processing other markets
                # One market failing doesn't remove the entire event
                market_question = market.get("question", "Unknown market")
                errors.append(f"{market_question}: {str(e)}")
                continue

        # Rank by ROI
        if results:
            results.sort(
                key=lambda x: x["roi_daily_pct"],
                reverse=True
            )

        return results, errors
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error analyzing event: {str(e)}")

def analyze_event_aggregated(slug: str, event_title: str = None):
    """
    Analyze an event and aggregate metrics at event level
    Returns event-level aggregated metrics with all LP-worthy markets
    
    Note: Only individual markets with ROI > 100% are filtered out.
    The event is only excluded if ALL markets are filtered out.
    """
    try:
        # Analyze all markets in the event
        # Markets with ROI > 100% are filtered individually, but event continues if other markets exist
        market_results, errors = analyze_event_api(slug)
        
        # Only return None if NO markets remain (all were filtered)
        # If some markets remain, aggregate them and include the event
        if not market_results:
            return None
        
        # Aggregate metrics
        total_daily_reward = sum(m["expected_usd_per_day"] for m in market_results)
        total_capital = sum(m["capital"] for m in market_results)
        
        # Calculate capital efficiency score (primary ranking metric)
        capital_efficiency_score = total_daily_reward / total_capital if total_capital > 0 else 0
        
        # Calculate weighted average ROI
        weighted_avg_roi = 0
        if total_capital > 0:
            weighted_sum = sum(m["roi_daily_pct"] * m["capital"] for m in market_results)
            weighted_avg_roi = weighted_sum / total_capital
        
        # Find best market ROI
        best_market_roi = max(m["roi_daily_pct"] for m in market_results) if market_results else 0
        
        # Get event title if not provided
        if event_title is None:
            try:
                event = liquidity_farming.fetch_market_from_slug(slug)
                event_title = event.get("title", slug)
            except:
                event_title = slug
        
        # Convert market results to MarketResult models with APY
        market_result_models = []
        for r in market_results:
            try:
                orders = [Order(**o) for o in r["orders"]]
                # Calculate APY for each market
                apy_pct = calculate_apy(r["roi_daily_pct"])
                market_result_models.append(MarketResult(
                    question=r["question"],
                    midpoint=r["midpoint"],
                    regime=r["regime"],
                    Q_one=r["Q_one"],
                    Q_two=r["Q_two"],
                    total_Q=r["total_Q"],
                    bottleneck=r["bottleneck"],
                    orders=orders,
                    delta_Q=r["delta_Q"],
                    expected_usd_per_day=r["expected_usd_per_day"],
                    capital=r["capital"],
                    roi_daily_pct=r["roi_daily_pct"],
                    apy_pct=apy_pct
                ))
            except Exception as e:
                continue
        
        # Calculate event-level APY from weighted average ROI
        # Use best_market_roi as fallback if weighted_avg_roi is too low
        if weighted_avg_roi > 0:
            event_apy_pct = calculate_apy(weighted_avg_roi)
        elif best_market_roi > 0:
            event_apy_pct = calculate_apy(best_market_roi)
        else:
            event_apy_pct = 0.0
        
        # Return the event if it has markets - NO ADDITIONAL FILTERING
        # The original version didn't filter by rewards/capital here
        # It only checked if market_results existed (which we already did above)
        
        return EventAnalysisResult(
            event_slug=slug,
            event_title=event_title,
            total_daily_reward=total_daily_reward,
            total_capital=total_capital,
            capital_efficiency_score=capital_efficiency_score,
            weighted_avg_roi=weighted_avg_roi,
            lp_markets_count=len(market_result_models),
            best_market_roi=best_market_roi,
            apy_pct=event_apy_pct,
            markets=market_result_models
        )
    except Exception as e:
        # Return None if event analysis fails
        return None

@app.get("/")
def root():
    return {
        "message": "Liquidity Farming API", 
        "version": "1.0.0",
        "websocket_endpoint": "/ws/realtime/{slug}",
        "example": "ws://localhost:8000/ws/realtime/event-slug-here"
    }

def check_event_has_rewards(event: dict) -> bool:
    """Check if an event has any markets with rewards"""
    markets = event.get("markets", [])
    for market in markets:
        clob_rewards = market.get("clobRewards", [])
        has_rewards = (
            (clob_rewards and len(clob_rewards) > 0) or
            market.get("min_incentive_size") is not None or
            market.get("max_incentive_spread") is not None or
            market.get("rewards") is not None
        )
        if has_rewards:
            return True
    return False

@app.get("/check-rewards")
def check_rewards_endpoint(limit: int = 100):
    """
    Check which Polymarket events have rewards available
    """
    try:
        url = "https://gamma-api.polymarket.com/events"
        params = {
            "active": "true",
            "closed": "false",
            "limit": limit
        }
        
        response = requests.get(url, params=params, timeout=30)
        response.raise_for_status()
        events = response.json()
        
        if not isinstance(events, list):
            events = events.get("data", [])
        
        events_with_rewards = []
        
        for event in events:
            markets = event.get("markets", [])
            markets_with_rewards = []
            
            for market in markets:
                # Check for rewards
                clob_rewards = market.get("clobRewards", [])
                has_rewards = (
                    (clob_rewards and len(clob_rewards) > 0) or
                    market.get("min_incentive_size") is not None or
                    market.get("max_incentive_spread") is not None or
                    market.get("rewards") is not None
                )
                
                if has_rewards:
                    markets_with_rewards.append({
                        "question": market.get("question"),
                        "market_id": market.get("id"),
                        "rewardsMinSize": market.get("rewardsMinSize"),
                        "rewardsMaxSpread": market.get("rewardsMaxSpread"),
                        "clobRewards": clob_rewards[0] if clob_rewards else None
                    })
            
            if markets_with_rewards:
                events_with_rewards.append({
                    "slug": event.get("slug"),
                    "title": event.get("title"),
                    "markets_with_rewards": markets_with_rewards,
                    "total_markets": len(markets),
                    "markets_with_rewards_count": len(markets_with_rewards)
                })
        
        return {
            "success": True,
            "total_events_checked": len(events),
            "events_with_rewards": len(events_with_rewards),
            "events": events_with_rewards
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error checking rewards: {str(e)}")

@app.post("/analyze", response_model=AnalyzeResponse)
def analyze_event_endpoint(request: AnalyzeRequest):
    """
    Analyze a Polymarket event by slug
    """
    try:
        results, errors = analyze_event_api(request.slug)
        
        if not results:
            error_msg = "No LP-worthy markets found."
            if errors:
                error_msg += f" ({len(errors)} market(s) skipped due to errors)"
            return AnalyzeResponse(
                success=True,
                results=[],
                message=error_msg
            )
        
        # Convert results to response model with APY
        market_results = []
        for r in results:
            try:
                orders = [Order(**o) for o in r["orders"]]
                # Calculate APY for each market
                apy_pct = calculate_apy(r["roi_daily_pct"])
                market_results.append(MarketResult(
                    question=r["question"],
                    midpoint=r["midpoint"],
                    regime=r["regime"],
                    Q_one=r["Q_one"],
                    Q_two=r["Q_two"],
                    total_Q=r["total_Q"],
                    bottleneck=r["bottleneck"],
                    orders=orders,
                    delta_Q=r["delta_Q"],
                    expected_usd_per_day=r["expected_usd_per_day"],
                    capital=r["capital"],
                    roi_daily_pct=r["roi_daily_pct"],
                    apy_pct=apy_pct
                ))
            except Exception as e:
                # Skip malformed results
                continue
        
        message = None
        if errors and len(errors) > 0:
            message = f"Note: {len(errors)} market(s) were skipped due to errors"
        
        return AnalyzeResponse(
            success=True,
            results=market_results,
            message=message
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        error_detail = f"Unexpected error: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)

def analyze_single_event(event_data: dict):
    """Helper function to analyze a single event (for parallel processing)"""
    slug = event_data.get("slug")
    title = event_data.get("title", slug)
    
    if not slug:
        return None
    
    try:
        result = analyze_event_aggregated(slug, title)
        return result
    except Exception as e:
        # Return None on error, will be filtered out
        return None

async def analyze_single_event_async(event_data: dict):
    """Async wrapper for analyzing a single event"""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, analyze_single_event, event_data)

@app.post("/discover-top-events", response_model=DiscoverEventsResponse)
async def discover_top_events_endpoint(request: DiscoverEventsRequest):
    """
    Discover and rank top events by capital efficiency score
    Always returns cached data (refreshed every 10 minutes by background task)
    """
    # Always use the standard cache key (100, 100) regardless of request params
    # The background task populates this cache
    STANDARD_CACHE_LIMIT = 100
    STANDARD_CACHE_TOP_N = 100
    
    print(f"[API] Request for limit={request.limit}, top_n={request.top_n}")
    print(f"[API] Using cache key: top_events_{STANDARD_CACHE_LIMIT}_{STANDARD_CACHE_TOP_N}")
    cached_response = get_cached_events(STANDARD_CACHE_LIMIT, STANDARD_CACHE_TOP_N)
    
    if cached_response is not None:
        print(f"[API] Found cache with {len(cached_response.top_events)} events")
        # Limit to requested top_n
        top_events = cached_response.top_events[:request.top_n]
        
        # Create response with requested top_n
        response = DiscoverEventsResponse(
            success=cached_response.success,
            total_events_checked=cached_response.total_events_checked,
            events_with_rewards=cached_response.events_with_rewards,
            events_with_lp_markets=len(top_events),
            top_events=top_events,
            processing_time_seconds=cached_response.processing_time_seconds,
            message=f"Data from cache (refreshes every 10 min) - Showing top {len(top_events)} of {len(cached_response.top_events)} cached events"
        )
        return response
    
    # If cache is not ready yet, wait a bit (only on first request)
    if not _cache_initialized.is_set():
        print("[API] Cache not ready, waiting...")
        # Wait up to 30 seconds for cache to be ready
        for _ in range(30):
            await asyncio.sleep(1)
            cached_response = get_cached_events(STANDARD_CACHE_LIMIT, STANDARD_CACHE_TOP_N)
            if cached_response is not None:
                cached_response.message = "Data from cache (initial load)"
                return cached_response
        
        # If still not ready, return empty response
            return DiscoverEventsResponse(
            success=False,
            total_events_checked=0,
                events_with_rewards=0,
                events_with_lp_markets=0,
                top_events=[],
            processing_time_seconds=0,
            message="Cache is still being populated. Please try again in a moment."
        )
    
    # Fallback: should not happen if background task is running
        return DiscoverEventsResponse(
        success=False,
        total_events_checked=0,
        events_with_rewards=0,
        events_with_lp_markets=0,
        top_events=[],
        processing_time_seconds=0,
        message="Cache not available. Background refresh task may not be running."
    )

def analyze_market_realtime_sync(market: dict, previous_data: Optional[Dict] = None):
    """
    Analyze a single market with real-time order book data (synchronous)
    Returns market analysis or None if invalid
    """
    try:
        import json as json_lib
        token_ids = market["clobTokenIds"]
        if isinstance(token_ids, str):
            token_ids = json_lib.loads(token_ids)
        
        YES_TOKEN, NO_TOKEN = token_ids
        rewards_daily_rate = market["clobRewards"][0]["rewardsDailyRate"]
        min_size = market["rewardsMinSize"]
        max_spread = market["rewardsMaxSpread"]
        
        # Fetch order books (real-time data)
        yes_book = liquidity_farming.fetch_order_book(YES_TOKEN)
        no_book = liquidity_farming.fetch_order_book(NO_TOKEN)
        
        # Compute midpoint
        midpoint = liquidity_farming.compute_midpoint(yes_book, no_book, market)
        
        # Market state
        regime = liquidity_farming.market_regime(midpoint)
        total_Q, Q_one, Q_two = liquidity_farming.compute_total_Q(
            yes_book, no_book, midpoint, max_spread
        )
        bottleneck = liquidity_farming.bottleneck_side(Q_one, Q_two)
        
        # Generate strategy
        orders = liquidity_farming.generate_lp_orders(
            midpoint, bottleneck, min_size, max_spread
        )
        
        # Evaluate strategy
        result = liquidity_farming.compute_your_delta_Q(
            yes_book, no_book, midpoint, max_spread, orders
        )
        
        expected_usd = liquidity_farming.estimate_daily_reward_usd(
            result["delta_Q"], total_Q, rewards_daily_rate
        )
        capital = liquidity_farming.capital_required(orders)
        roi_daily_pct = (100 * expected_usd / capital) if capital > 0 else 0
        
        # Filter invalid markets
        if result["delta_Q"] <= 0 or expected_usd <= 0 or roi_daily_pct > 100:
            return None
        
        # Check if data changed significantly
        changed = True
        if previous_data:
            # Consider changed if midpoint, ROI, or expected USD changed by more than 1%
            midpoint_change = abs(midpoint - previous_data.get("midpoint", 0)) / max(midpoint, 0.01) if midpoint > 0 else 1
            roi_change = abs(roi_daily_pct - previous_data.get("roi_daily_pct", 0)) / max(roi_daily_pct, 0.01) if roi_daily_pct > 0 else 1
            if midpoint_change < 0.01 and roi_change < 0.01:
                changed = False
        
        return {
            "question": market["question"],
            "midpoint": midpoint,
            "regime": regime,
            "Q_one": Q_one,
            "Q_two": Q_two,
            "total_Q": total_Q,
            "bottleneck": bottleneck,
            "orders": orders,
            "delta_Q": result["delta_Q"],
            "expected_usd_per_day": expected_usd,
            "capital": capital,
            "roi_daily_pct": roi_daily_pct,
            "changed": changed,
            "timestamp": datetime.now().isoformat()
        }
    except Exception as e:
        return None

async def analyze_event_realtime(slug: str, previous_markets: Dict = None):
    """
    Analyze an event with real-time data
    Returns list of market results
    Raises exceptions for proper error handling
    """
    if previous_markets is None:
        previous_markets = {}
    
    try:
        # Run blocking operations in thread pool
        loop = asyncio.get_event_loop()
        event = await loop.run_in_executor(
            None, liquidity_farming.fetch_market_from_slug, slug
        )
        
        if not event:
            raise ValueError(f"Event not found for slug: {slug}")
        
        if "markets" not in event:
            return []
        
        results = []
        for market in event["markets"]:
            try:
                if "clobTokenIds" not in market:
                    continue
                clob_rewards = market.get("clobRewards")
                if not clob_rewards or (isinstance(clob_rewards, list) and len(clob_rewards) == 0):
                    continue
                if "rewardsMinSize" not in market or "rewardsMaxSpread" not in market:
                    continue
                
                # Get previous data for this market
                previous = previous_markets.get(market.get("question")) if previous_markets else None
                
                # Run analysis in thread pool with timeout
                market_result = await asyncio.wait_for(
                    loop.run_in_executor(
                        None, analyze_market_realtime_sync, market, previous
                    ),
                    timeout=5  # 5 second timeout per market
                )
                
                if market_result:
                    results.append(market_result)
            except asyncio.TimeoutError:
                # Skip this market if it times out
                continue
            except Exception as e:
                # Skip individual market errors but continue processing
                continue
        
        # Sort by ROI
        results.sort(key=lambda x: x["roi_daily_pct"], reverse=True)
        return results
    except Exception as e:
        # Re-raise to be handled by caller
        raise

@app.websocket("/ws/realtime/{slug}")
async def websocket_realtime(websocket: WebSocket, slug: str):
    """
    WebSocket endpoint for real-time event analysis
    Streams updates as order books and market data change
    """
    try:
        await websocket.accept()
    except Exception as e:
        # Connection already closed or failed
        return
    
    # Store previous data for analysis
    previous_markets = {}
    update_interval = 2  # Update every 2 seconds
    error_count = 0
    max_consecutive_errors = 5
    
    try:
        # Validate slug
        if not slug or len(slug.strip()) == 0:
            await websocket.send_json({
                "type": "error",
                "message": "Invalid slug: slug cannot be empty",
                "timestamp": datetime.now().isoformat()
            })
            await websocket.close()
            return
        
        # Send initial connection message
        try:
            await websocket.send_json({
                "type": "connected",
                "slug": slug,
                "message": f"Connected to real-time stream for event: {slug}",
                "update_interval": update_interval
            })
        except Exception as e:
            # Connection closed immediately
            return
        
        # Start ping task to keep connection alive
        async def ping_task():
            try:
                while True:
                    await asyncio.sleep(30)  # Send ping every 30 seconds
                    try:
                        await websocket.send_json({
                            "type": "ping",
                            "timestamp": datetime.now().isoformat()
                        })
                    except:
                        break
            except:
                pass
        
        ping_task_handle = asyncio.create_task(ping_task())
        
        try:
            while True:
                try:
                    # Analyze event with real-time data (pass previous markets for analysis)
                    markets = await asyncio.wait_for(
                        analyze_event_realtime(slug, previous_markets),
                        timeout=10  # 10 second timeout per analysis
                    )
                    
                    # Reset error count on success
                    error_count = 0
                    
                    # Prepare response
                    response = {
                        "type": "update",
                        "slug": slug,
                        "timestamp": datetime.now().isoformat(),
                        "markets_count": len(markets),
                        "markets": []
                    }
                    
                    # Add market data with analysis
                    for market in markets:
                        try:
                            market_key = market["question"]
                            previous = previous_markets.get(market_key)
                            
                            # Calculate changes for analysis
                            analysis = []
                            if previous:
                                # Midpoint change
                                midpoint_change = market["midpoint"] - previous.get("midpoint", market["midpoint"])
                                if abs(midpoint_change) > 0.0001:
                                    direction = "↑" if midpoint_change > 0 else "↓"
                                    analysis.append(f"Midpoint {direction} {abs(midpoint_change):.4f} ({direction} {abs(midpoint_change/market['midpoint']*100):.2f}%)")
                                
                                # ROI change
                                roi_change = market["roi_daily_pct"] - previous.get("roi_daily_pct", market["roi_daily_pct"])
                                if abs(roi_change) > 0.01:
                                    direction = "↑" if roi_change > 0 else "↓"
                                    analysis.append(f"ROI {direction} {abs(roi_change):.2f}%")
                                
                                # Expected USD change
                                usd_change = market["expected_usd_per_day"] - previous.get("expected_usd_per_day", market["expected_usd_per_day"])
                                if abs(usd_change) > 0.01:
                                    direction = "↑" if usd_change > 0 else "↓"
                                    analysis.append(f"Expected $/day {direction} ${abs(usd_change):.2f}")
                            else:
                                analysis.append("First update - baseline established")
                            
                            market_data = {
                                "question": market["question"],
                                "midpoint": round(market["midpoint"], 4),
                                "regime": market["regime"],
                                "expected_usd_per_day": round(market["expected_usd_per_day"], 2),
                                "capital": round(market["capital"], 2),
                                "roi_daily_pct": round(market["roi_daily_pct"], 2),
                                "orders": market["orders"],
                                "analysis": analysis if analysis else ["No significant changes"]
                            }
                            
                            # Always include all markets (show data every time)
                            response["markets"].append(market_data)
                            
                            # Update previous data for next iteration
                            previous_markets[market_key] = {
                                "midpoint": market["midpoint"],
                                "roi_daily_pct": market["roi_daily_pct"],
                                "expected_usd_per_day": market["expected_usd_per_day"]
                            }
                        except Exception as e:
                            # Skip individual market errors
                            continue
                    
                    # Send update (always send, regardless of changes)
                    try:
                        await websocket.send_json(response)
                    except Exception as e:
                        # Connection closed
                        break
                    
                    # Wait before next update
                    await asyncio.sleep(update_interval)
                    
                except asyncio.TimeoutError:
                    error_count += 1
                    try:
                        await websocket.send_json({
                            "type": "error",
                            "message": "Analysis timeout - event may be too large or API is slow",
                            "timestamp": datetime.now().isoformat()
                        })
                    except:
                        break
                    
                    if error_count >= max_consecutive_errors:
                        try:
                            await websocket.send_json({
                                "type": "error",
                                "message": "Too many consecutive errors. Closing connection.",
                                "timestamp": datetime.now().isoformat()
                            })
                        except:
                            pass
                        break
                    
                    await asyncio.sleep(update_interval)
                    
                except WebSocketDisconnect:
                    break
                except Exception as e:
                    error_count += 1
                    # Send error but continue
                    try:
                        await websocket.send_json({
                            "type": "error",
                    "message": f"Error analyzing event: {str(e)}",
                    "timestamp": datetime.now().isoformat()
                })
                    except:
                        # Connection closed
                        break
                    
                    if error_count >= max_consecutive_errors:
                        try:
                            await websocket.send_json({
                                "type": "error",
                                "message": "Too many consecutive errors. Closing connection.",
                                "timestamp": datetime.now().isoformat()
                            })
                        except:
                            pass
                        break
                    
                await asyncio.sleep(update_interval)
        
        finally:
            # Cancel ping task
            ping_task_handle.cancel()
            try:
                await ping_task_handle
            except asyncio.CancelledError:
                pass
                
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({
                "type": "error",
                "message": f"Connection error: {str(e)}",
                "timestamp": datetime.now().isoformat()
            })
        except:
            pass
    finally:
        try:
            await websocket.close()
        except:
            pass

@app.get("/ws/info")
def websocket_info():
    """
    Get information about WebSocket endpoint
    """
    return {
        "websocket_endpoint": "/ws/realtime/{slug}",
        "description": "WebSocket endpoint for real-time event analysis",
        "usage": {
            "javascript": "const ws = new WebSocket('ws://localhost:8000/ws/realtime/event-slug');",
            "python": "import websockets\nasync with websockets.connect('ws://localhost:8000/ws/realtime/event-slug') as ws: ..."
        },
        "message_types": ["connected", "update", "error", "ping"],
        "update_interval_seconds": 2
    }

@app.get("/realtime/{slug}")
async def get_realtime_snapshot(slug: str):
    """
    Get a one-time snapshot of real-time analysis for an event
    Useful for testing or single requests
    """
    try:
        markets = await analyze_event_realtime(slug)
        
        if not markets:
            return {
                "success": False,
                "message": "No LP-worthy markets found or event not found",
                "slug": slug,
                "markets": []
            }
        
        # Aggregate event-level metrics
        total_daily_reward = sum(m["expected_usd_per_day"] for m in markets)
        total_capital = sum(m["capital"] for m in markets)
        capital_efficiency = total_daily_reward / total_capital if total_capital > 0 else 0
        
        return {
            "success": True,
            "slug": slug,
            "timestamp": datetime.now().isoformat(),
            "event_metrics": {
                "total_daily_reward": round(total_daily_reward, 2),
                "total_capital": round(total_capital, 2),
                "capital_efficiency_score": round(capital_efficiency, 4),
                "lp_markets_count": len(markets)
            },
            "markets": [
                {
                    "question": m["question"],
                    "midpoint": round(m["midpoint"], 4),
                    "regime": m["regime"],
                    "expected_usd_per_day": round(m["expected_usd_per_day"], 2),
                    "capital": round(m["capital"], 2),
                    "roi_daily_pct": round(m["roi_daily_pct"], 2),
                    "orders": m["orders"]
                }
                for m in markets
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error getting real-time snapshot: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
