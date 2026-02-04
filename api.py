from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict
import sys
import importlib.util
import os
import requests
import time
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
from datetime import datetime

# Import the liquidity farming module
current_dir = os.path.dirname(os.path.abspath(__file__))
liquidity_file = os.path.join(current_dir, "Liquidity Farming.py")
spec = importlib.util.spec_from_file_location("liquidity_farming", liquidity_file)
liquidity_farming = importlib.util.module_from_spec(spec)
sys.modules["liquidity_farming"] = liquidity_farming
spec.loader.exec_module(liquidity_farming)

app = FastAPI(title="Liquidity Farming API", version="1.0.0")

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

class DiscoverEventsRequest(BaseModel):
    limit: Optional[int] = 100
    top_n: Optional[int] = 25
    max_events_to_analyze: Optional[int] = 50  # Cap parallel analysis to avoid timeout
    request_timeout_seconds: Optional[float] = 90  # Return partial results after this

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


def analyze_event_api_from_event(event: dict, market_workers: int = 8):
    """
    Analyze an event using already-fetched event dict (no extra API call).
    Runs market analyses in parallel for speed.
    """
    try:
        if not event or "markets" not in event:
            raise ValueError("Invalid event data: no markets found")
        results = []
        errors = []
        markets_to_analyze = []
        for market in event["markets"]:
            if "clobTokenIds" not in market:
                continue
            clob_rewards = market.get("clobRewards")
            if not clob_rewards or (isinstance(clob_rewards, list) and len(clob_rewards) == 0):
                continue
            if "rewardsMinSize" not in market or "rewardsMaxSpread" not in market:
                continue
            markets_to_analyze.append(market)

        if not markets_to_analyze:
            return [], []

        def analyze_one(mkt):
            try:
                res = liquidity_farming.analyze_binary_market(mkt)
                if res is not None and res.get("roi_daily_pct", 0) <= 100:
                    return (res, None)
            except Exception as e:
                return (None, f"{mkt.get('question', '?')}: {str(e)}")
            return (None, None)

        workers = min(market_workers, len(markets_to_analyze))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            for res, err in executor.map(analyze_one, markets_to_analyze):
                if res is not None:
                    results.append(res)
                if err:
                    errors.append(err)

        if results:
            results.sort(key=lambda x: x["roi_daily_pct"], reverse=True)
        return results, errors
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error analyzing event: {str(e)}")


def analyze_event_aggregated(slug: str, event_title: str = None, event_data: dict = None):
    """
    Analyze an event and aggregate metrics at event level
    Returns event-level aggregated metrics with all LP-worthy markets.
    If event_data is provided (from discover), uses it and avoids re-fetching.
    """
    try:
        if event_data is not None:
            market_results, errors = analyze_event_api_from_event(event_data)
            if event_title is None:
                event_title = event_data.get("title", slug)
        else:
            market_results, errors = analyze_event_api(slug)
            if event_title is None:
                try:
                    event = liquidity_farming.fetch_market_from_slug(slug)
                    event_title = event.get("title", slug)
                except Exception:
                    event_title = slug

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
        
        # Convert market results to MarketResult models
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
                    roi_daily_pct=r["roi_daily_pct"]
                ))
            except Exception as e:
                continue
        
        return EventAnalysisResult(
            event_slug=slug,
            event_title=event_title,
            total_daily_reward=total_daily_reward,
            total_capital=total_capital,
            capital_efficiency_score=capital_efficiency_score,
            weighted_avg_roi=weighted_avg_roi,
            lp_markets_count=len(market_result_models),
            best_market_roi=best_market_roi,
            markets=market_result_models
        )
    except Exception as e:
        # Return None if event analysis fails
        return None

@app.get("/")
def root():
    return {"message": "Liquidity Farming API", "version": "1.0.0"}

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
        
        # Convert results to response model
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
                    roi_daily_pct=r["roi_daily_pct"]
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
    """Helper function to analyze a single event (for parallel processing).
    Passes event_data so we skip re-fetching and use parallel market analysis."""
    slug = event_data.get("slug")
    title = event_data.get("title", slug)
    if not slug:
        return None
    try:
        return analyze_event_aggregated(slug, title, event_data=event_data)
    except Exception:
        return None

@app.post("/discover-top-events", response_model=DiscoverEventsResponse)
def discover_top_events_endpoint(request: DiscoverEventsRequest):
    """
    Discover and rank top events by capital efficiency score
    """
    start_time = time.time()
    
    try:
        # Fetch active events from Gamma API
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
        
        # Filter events with rewards
        events_with_rewards = []
        for event in events:
            if check_event_has_rewards(event):
                events_with_rewards.append(event)
        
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
        
        to_analyze = events_with_rewards[: request.max_events_to_analyze]
        deadline = time.time() + request.request_timeout_seconds
        analyzed_events = []
        max_workers = 20  # Parallel events; each event also parallelizes its markets
        per_event_timeout = 30
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_event = {
                executor.submit(analyze_single_event, event): event
                for event in to_analyze
            }
            pending = set(future_to_event.keys())
            
            while pending and time.time() < deadline:
                remaining = min(5.0, deadline - time.time())
                if remaining <= 0:
                    break
                done, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
                for future in done:
                    try:
                        result = future.result(timeout=per_event_timeout)
                        if result is not None and result.lp_markets_count > 0:
                            analyzed_events.append(result)
                    except Exception:
                        continue
                # Reassign pending for next iteration (wait returns new sets)
            
            # Cancel any still pending so executor can shut down
            for f in pending:
                f.cancel()
            try:
                wait(pending, timeout=1)
            except Exception:
                pass
        
        # Rank by capital efficiency score (descending)
        analyzed_events.sort(
            key=lambda x: x.capital_efficiency_score,
            reverse=True
        )
        
        top_events = analyzed_events[: request.top_n]
        processing_time = time.time() - start_time
        
        message = None
        if time.time() >= deadline and pending:
            message = f"Request timeout ({request.request_timeout_seconds}s); returning top events from {len(analyzed_events)} analyzed."
        
        return DiscoverEventsResponse(
            success=True,
            total_events_checked=total_events_checked,
            events_with_rewards=events_with_rewards_count,
            events_with_lp_markets=len(analyzed_events),
            top_events=top_events,
            processing_time_seconds=round(processing_time, 2),
            message=message
        )
        
    except Exception as e:
        import traceback
        error_detail = f"Error discovering events: {str(e)}\n{traceback.format_exc()}"
        raise HTTPException(status_code=500, detail=error_detail)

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
    """
    try:
        # Run blocking operations in thread pool
        loop = asyncio.get_event_loop()
        event = await loop.run_in_executor(
            None, liquidity_farming.fetch_market_from_slug, slug
        )
        
        if not event or "markets" not in event:
            return []
        
        results = []
        for market in event["markets"]:
            if "clobTokenIds" not in market:
                continue
            clob_rewards = market.get("clobRewards")
            if not clob_rewards or (isinstance(clob_rewards, list) and len(clob_rewards) == 0):
                continue
            if "rewardsMinSize" not in market or "rewardsMaxSpread" not in market:
                continue
            
            # Get previous data for this market
            previous = previous_markets.get(market.get("question")) if previous_markets else None
            
            # Run analysis in thread pool
            market_result = await loop.run_in_executor(
                None, analyze_market_realtime_sync, market, previous
            )
            
            if market_result:
                results.append(market_result)
        
        # Sort by ROI
        results.sort(key=lambda x: x["roi_daily_pct"], reverse=True)
        return results
    except Exception as e:
        return []

@app.websocket("/ws/realtime/{slug}")
async def websocket_realtime(websocket: WebSocket, slug: str):
    """
    WebSocket endpoint for real-time event analysis
    Streams updates as order books and market data change
    """
    await websocket.accept()
    
    try:
        # Store previous data for analysis
        previous_markets = {}
        update_interval = 2  # Update every 2 seconds
        
        # Send initial connection message
        await websocket.send_json({
            "type": "connected",
            "slug": slug,
            "message": f"Connected to real-time stream for event: {slug}",
            "update_interval": update_interval
        })
        
        while True:
            try:
                # Analyze event with real-time data (pass previous markets for analysis)
                markets = await analyze_event_realtime(slug, previous_markets)
                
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
                
                # Send update (always send, regardless of changes)
                await websocket.send_json(response)
                
                # Wait before next update
                await asyncio.sleep(update_interval)
                
            except WebSocketDisconnect:
                break
            except Exception as e:
                # Send error but continue
                await websocket.send_json({
                    "type": "error",
                    "message": f"Error analyzing event: {str(e)}",
                    "timestamp": datetime.now().isoformat()
                })
                await asyncio.sleep(update_interval)
                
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
