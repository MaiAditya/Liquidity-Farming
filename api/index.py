"""
Vercel serverless handler for FastAPI
Note: WebSocket endpoints are not supported on Vercel serverless functions
Optimized for minimal bundle size
"""
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict
import sys
import importlib.util
import os
import requests
import time
import glob
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import json

# Import the liquidity farming module with error handling
try:
    current_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(current_dir)
    
    # Try multiple paths for the Liquidity Farming.py file
    possible_paths = [
        os.path.join(parent_dir, "Liquidity Farming.py"),
        os.path.join(os.getcwd(), "Liquidity Farming.py"),
    ]
    
    liquidity_file = None
    for path in possible_paths:
        if os.path.exists(path):
            liquidity_file = path
            break
    
    if not liquidity_file:
        # Try to find it recursively
        for root, dirs, files in os.walk(parent_dir):
            if "Liquidity Farming.py" in files:
                liquidity_file = os.path.join(root, "Liquidity Farming.py")
                break
    
    if not liquidity_file or not os.path.exists(liquidity_file):
        raise FileNotFoundError(
            f"Could not find 'Liquidity Farming.py'. "
            f"Current dir: {os.getcwd()}, __file__: {__file__}, "
            f"parent_dir: {parent_dir}, paths tried: {possible_paths}"
        )
    
    spec = importlib.util.spec_from_file_location("liquidity_farming", liquidity_file)
    liquidity_farming = importlib.util.module_from_spec(spec)
    sys.modules["liquidity_farming"] = liquidity_farming
    spec.loader.exec_module(liquidity_farming)
except Exception as e:
    # Store error for debugging
    import_error = str(e)
    import traceback
    error_traceback = traceback.format_exc()
    print(f"ERROR loading liquidity_farming: {import_error}")
    print(error_traceback)
    liquidity_farming = None

app = FastAPI(title="Liquidity Farming API", version="1.0.0")

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Import all models and functions from main api.py
# We'll need to copy the essential parts here or import them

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
    daily_reward_pool_usd: float = 0.0
    liquidity_usd: float = 0.0
    max_spread_cents: float = 0.0
    min_order_size_shares: int = 0
    order_book_depth_usd: float = 0.0
    order_book_depth_2pct_usd: float = 0.0
    order_book_depth_5pct_usd: float = 0.0
    current_spread_cents: float = 0.0
    volume_24h: Optional[float] = None
    liquidity_gamma: Optional[float] = None
    vol_liq_ratio: Optional[float] = None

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
    markets: List[MarketResult]
    volume_24h: Optional[float] = None
    liquidity_gamma: Optional[float] = None
    vol_liq_ratio: Optional[float] = None
    image: Optional[str] = None  # Event image URL from Gamma API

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

# Import analysis functions - we'll need to copy them or import from a shared module
# For now, let's create a simplified version that imports from the main api

def analyze_event_api(slug: str):
    """Wrapper around analyze_event that returns data without printing"""
    try:
        event = liquidity_farming.fetch_market_from_slug(slug)
        
        if not event or "markets" not in event:
            raise ValueError("Invalid event data: no markets found")
        
        results = []
        errors = []

        for market in event["markets"]:
            try:
                if "clobTokenIds" not in market:
                    continue
                clob_rewards = market.get("clobRewards")
                if not clob_rewards or (isinstance(clob_rewards, list) and len(clob_rewards) == 0):
                    continue
                if "rewardsMinSize" not in market or "rewardsMaxSpread" not in market:
                    continue
                    
                res = liquidity_farming.analyze_binary_market(market)
                if res is not None:
                    if res.get("roi_daily_pct", 0) <= 100:
                        results.append(res)
            except Exception as e:
                market_question = market.get("question", "Unknown market")
                errors.append(f"{market_question}: {str(e)}")
                continue

        if results:
            results.sort(key=lambda x: x["roi_daily_pct"], reverse=True)

        return results, errors
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error analyzing event: {str(e)}")

def analyze_event_aggregated(slug: str, event_title: str = None):
    """Analyze an event and aggregate metrics at event level"""
    try:
        market_results, errors = analyze_event_api(slug)
        
        if not market_results:
            return None
        
        total_daily_reward = sum(m["expected_usd_per_day"] for m in market_results)
        total_capital = sum(m["capital"] for m in market_results)
        capital_efficiency_score = total_daily_reward / total_capital if total_capital > 0 else 0
        
        weighted_avg_roi = 0
        if total_capital > 0:
            weighted_sum = sum(m["roi_daily_pct"] * m["capital"] for m in market_results)
            weighted_avg_roi = weighted_sum / total_capital
        
        best_market_roi = max(m["roi_daily_pct"] for m in market_results) if market_results else 0
        
        if event_title is None:
            try:
                event = liquidity_farming.fetch_market_from_slug(slug)
                event_title = event.get("title", slug)
            except:
                event_title = slug
        
        market_result_models = []
        for r in market_results:
            try:
                orders = [Order(**o) for o in r["orders"]]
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
                    daily_reward_pool_usd=r.get("daily_reward_pool_usd", 0),
                    liquidity_usd=r.get("liquidity_usd", 0),
                    max_spread_cents=r.get("max_spread_cents", 0),
                    min_order_size_shares=r.get("min_order_size_shares", 0),
                    order_book_depth_usd=r.get("order_book_depth_usd", 0),
                    order_book_depth_2pct_usd=r.get("order_book_depth_2pct_usd", 0),
                    order_book_depth_5pct_usd=r.get("order_book_depth_5pct_usd", 0),
                    current_spread_cents=r.get("current_spread_cents", 0),
                    volume_24h=r.get("volume_24h"),
                    liquidity_gamma=r.get("liquidity_gamma"),
                    vol_liq_ratio=r.get("vol_liq_ratio"),
                ))
            except Exception as e:
                continue
        
        volume_24h = None
        liquidity_gamma = None
        vol_liq_ratio = None
        event_image = None
        try:
            event = liquidity_farming.fetch_market_from_slug(slug)
            volume_24h = event.get("volume24hr") or event.get("volume24h") or event.get("volume")
            liquidity_gamma = event.get("liquidity")
            event_image = event.get("image") or event.get("icon")
            # Fallback to first market's image
            if not event_image and event.get("markets"):
                first_mkt = event["markets"][0] if event["markets"] else None
                if first_mkt:
                    event_image = first_mkt.get("image") or first_mkt.get("icon")
            if volume_24h is not None and isinstance(volume_24h, str):
                try: volume_24h = float(volume_24h)
                except (TypeError, ValueError): volume_24h = None
            if liquidity_gamma is not None and isinstance(liquidity_gamma, str):
                try: liquidity_gamma = float(liquidity_gamma)
                except (TypeError, ValueError): liquidity_gamma = None
            if volume_24h is not None and liquidity_gamma is not None and liquidity_gamma > 0:
                vol_liq_ratio = round(volume_24h / liquidity_gamma, 2)
        except Exception:
            pass
        
        return EventAnalysisResult(
            event_slug=slug,
            event_title=event_title,
            total_daily_reward=total_daily_reward,
            total_capital=total_capital,
            capital_efficiency_score=capital_efficiency_score,
            weighted_avg_roi=weighted_avg_roi,
            lp_markets_count=len(market_result_models),
            best_market_roi=best_market_roi,
            markets=market_result_models,
            volume_24h=volume_24h,
            liquidity_gamma=liquidity_gamma,
            vol_liq_ratio=vol_liq_ratio,
            image=event_image,
        )
    except Exception as e:
        return None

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

def analyze_single_event(event_data: dict):
    """Helper function to analyze a single event"""
    slug = event_data.get("slug")
    title = event_data.get("title", slug)
    
    if not slug:
        return None
    
    try:
        result = analyze_event_aggregated(slug, title)
        return result
    except Exception as e:
        return None

@app.get("/")
def root():
    return {"message": "Liquidity Farming API", "version": "1.0.0", "deployment": "vercel"}

@app.post("/analyze", response_model=AnalyzeResponse)
def analyze_event_endpoint(request: AnalyzeRequest):
    """Analyze a Polymarket event by slug"""
    if liquidity_farming is None:
        raise HTTPException(
            status_code=500,
            detail="Liquidity farming module not loaded. Check server logs."
        )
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
        
        market_results = []
        for r in results:
            try:
                orders = [Order(**o) for o in r["orders"]]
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
                    daily_reward_pool_usd=r.get("daily_reward_pool_usd", 0),
                    liquidity_usd=r.get("liquidity_usd", 0),
                    max_spread_cents=r.get("max_spread_cents", 0),
                    min_order_size_shares=r.get("min_order_size_shares", 0),
                    order_book_depth_usd=r.get("order_book_depth_usd", 0),
                    order_book_depth_2pct_usd=r.get("order_book_depth_2pct_usd", 0),
                    order_book_depth_5pct_usd=r.get("order_book_depth_5pct_usd", 0),
                    current_spread_cents=r.get("current_spread_cents", 0),
                    volume_24h=r.get("volume_24h"),
                    liquidity_gamma=r.get("liquidity_gamma"),
                    vol_liq_ratio=r.get("vol_liq_ratio"),
                ))
            except Exception as e:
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

@app.get("/realtime/{slug}")
async def get_realtime_snapshot(slug: str):
    """Get a one-time snapshot of real-time analysis"""
    try:
        markets, _ = analyze_event_api(slug)
        
        if not markets:
            return {
                "success": False,
                "message": "No LP-worthy markets found or event not found",
                "slug": slug,
                "markets": []
            }
        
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

@app.post("/discover-top-events", response_model=DiscoverEventsResponse)
def discover_top_events_endpoint(request: DiscoverEventsRequest):
    """Discover and rank top events by capital efficiency score"""
    start_time = time.time()
    
    try:
        url = "https://gamma-api.polymarket.com/events"
        params = {
            "active": "true",
            "closed": "false",
            "limit": request.limit
        }
        
        response = requests.get(url, params=params, timeout=60)
        response.raise_for_status()
        events = response.json()
        
        if not isinstance(events, list):
            events = events.get("data", [])
        
        total_events_checked = len(events)
        events_with_rewards = [e for e in events if check_event_has_rewards(e)]
        events_with_rewards_count = len(events_with_rewards)
        
        if events_with_rewards_count == 0:
            return DiscoverEventsResponse(
                success=True,
                total_events_checked=total_events_checked,
                events_with_rewards=0,
                events_with_lp_markets=0,
                top_events=[],
                processing_time_seconds=time.time() - start_time,
                message="No events with rewards found"
            )
        
        analyzed_events = []
        max_workers = 3  # Reduced for serverless
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_event = {
                executor.submit(analyze_single_event, event): event 
                for event in events_with_rewards
            }
            
            for future in as_completed(future_to_event):
                try:
                    result = future.result(timeout=25)  # Reduced timeout for serverless
                    if result is not None and result.lp_markets_count > 0:
                        analyzed_events.append(result)
                except Exception as e:
                    continue
        
        analyzed_events.sort(key=lambda x: x.capital_efficiency_score, reverse=True)
        top_events = analyzed_events[:request.top_n]
        
        processing_time = time.time() - start_time
        
        return DiscoverEventsResponse(
            success=True,
            total_events_checked=total_events_checked,
            events_with_rewards=events_with_rewards_count,
            events_with_lp_markets=len(analyzed_events),
            top_events=top_events,
            processing_time_seconds=round(processing_time, 2),
            message=None
        )
        
    except Exception as e:
        import traceback
        error_detail = f"Error discovering events: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)

# Vercel serverless handler - Mangum adapter
from mangum import Mangum

# Create the ASGI handler
handler = Mangum(app, lifespan="off")
