import streamlit as st
import requests
import pandas as pd
from typing import List, Dict, Optional
import re
from urllib.parse import urlparse
from datetime import datetime

# Page config
st.set_page_config(
    page_title="Liquidity Farming Analyzer",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for better styling
st.markdown("""
    <style>
    .main-header {
        font-size: 2.5rem;
        font-weight: bold;
        color: #1f77b4;
        text-align: center;
        margin-bottom: 2rem;
    }
    .market-card {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 2rem;
        border-radius: 15px;
        margin-bottom: 2rem;
        box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        color: white;
    }
    .market-card-alt {
        background: linear-gradient(135deg, #f093fb 0%, #f5576c 100%);
        padding: 2rem;
        border-radius: 15px;
        margin-bottom: 2rem;
        box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        color: white;
    }
    .market-card-blue {
        background: linear-gradient(135deg, #4facfe 0%, #00f2fe 100%);
        padding: 2rem;
        border-radius: 15px;
        margin-bottom: 2rem;
        box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        color: white;
    }
    .metric-card {
        background-color: rgba(255,255,255,0.2);
        padding: 1rem;
        border-radius: 8px;
        backdrop-filter: blur(10px);
    }
    .roi-high {
        color: #00ff00;
        font-weight: bold;
        font-size: 1.2em;
    }
    .roi-medium {
        color: #ffaa00;
        font-weight: bold;
        font-size: 1.2em;
    }
    .roi-low {
        color: #ff6666;
        font-weight: bold;
        font-size: 1.2em;
    }
    .stButton>button {
        width: 100%;
        background-color: #1f77b4;
        color: white;
        font-weight: bold;
    }
    .question-text {
        font-size: 1.3rem;
        font-weight: 600;
        margin-bottom: 1rem;
        line-height: 1.5;
    }
    .orders-section {
        background-color: rgba(255,255,255,0.95);
        padding: 1.5rem;
        border-radius: 10px;
        margin-top: 1rem;
        color: #333;
    }
    </style>
""", unsafe_allow_html=True)

# API URL
API_URL = st.sidebar.text_input(
    "API URL",
    value="http://localhost:8000",
    help="Enter the FastAPI server URL"
)

def extract_slug_from_url(url_or_slug: str) -> str:
    """Extract slug from Polymarket URL or return as-is if already a slug"""
    # Remove whitespace
    url_or_slug = url_or_slug.strip()
    
    # If it's already a slug (no http/https), return as-is
    if not url_or_slug.startswith(('http://', 'https://')):
        return url_or_slug
    
    # Parse URL
    parsed = urlparse(url_or_slug)
    
    # Extract slug from path
    # Polymarket URLs are like: https://polymarket.com/event/slug-here
    path = parsed.path.strip('/')
    
    # Check if it's a polymarket event URL
    if '/event/' in path:
        slug = path.split('/event/')[-1]
        # Remove any trailing slashes or query params
        slug = slug.split('?')[0].split('#')[0].rstrip('/')
        return slug
    elif path.startswith('event/'):
        slug = path.replace('event/', '')
        slug = slug.split('?')[0].split('#')[0].rstrip('/')
        return slug
    
    # If we can't extract, try using the last part of the path
    if path:
        slug = path.split('/')[-1]
        slug = slug.split('?')[0].split('#')[0]
        return slug
    
    # Fallback: return original
    return url_or_slug

def call_api(slug: str) -> Dict:
    """Call the analyze API endpoint"""
    try:
        response = requests.post(
            f"{API_URL}/analyze",
            json={"slug": slug},
            timeout=60
        )
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        # Try to extract more details from the error
        error_msg = str(e)
        if hasattr(e, 'response') and e.response is not None:
            try:
                error_detail = e.response.json()
                if 'detail' in error_detail:
                    error_msg = error_detail['detail']
            except:
                error_msg = e.response.text or str(e)
        st.error(f"Error calling API: {error_msg}")
        return None

def format_roi(roi: float) -> str:
    """Format ROI with color coding"""
    if roi >= 5:
        return f'<span class="roi-high">{roi:.2f}%</span>'
    elif roi >= 1:
        return f'<span class="roi-medium">{roi:.2f}%</span>'
    else:
        return f'<span class="roi-low">{roi:.2f}%</span>'

def display_market_card(market: Dict, index: int):
    """Display a single market card"""
    # Alternate card styles
    card_styles = ["market-card", "market-card-alt", "market-card-blue"]
    card_style = card_styles[(index - 1) % 3]
    
    with st.container():
        # Market question header
        st.markdown(f"""
            <div class="{card_style}">
                <div class="question-text">#{index}. {market['question']}</div>
            </div>
        """, unsafe_allow_html=True)
        
        # Main metrics in a more visible layout
        st.markdown("#### 💰 Key Metrics")
        col1, col2, col3, col4 = st.columns(4)
        
        with col1:
            st.metric(
                "Expected $/Day", 
                f"${market['expected_usd_per_day']:.2f}",
                delta=None
            )
        
        with col2:
            st.metric(
                "Capital Required", 
                f"${market['capital']:.2f}",
                delta=None
            )
        
        with col3:
            roi_html = format_roi(market['roi_daily_pct'])
            st.markdown(f"**Daily Yield (%):**<br>{roi_html}", unsafe_allow_html=True)
        
        with col4:
            st.metric("Midpoint", f"{market['midpoint']:.4f}")
        
        # Secondary metrics
        st.markdown("#### 📊 Market Details")
        col1, col2, col3, col4 = st.columns(4)
        
        with col1:
            st.metric("Regime", market['regime'])
        
        with col2:
            st.metric("Bottleneck", market['bottleneck'])
        
        with col3:
            st.metric("Q_one", f"{market['Q_one']:.2f}")
        
        with col4:
            st.metric("Q_two", f"{market['Q_two']:.2f}")
        
        # Additional metrics (definitions: Liquidity $, Max Spread ±¢, Min Size shares, Depth $, Current Spread ±¢)
        col1, col2, col3, col4, col5 = st.columns(5)
        with col1:
            st.metric("Total Q (score)", f"{market['total_Q']:.2f}")
        with col2:
            st.metric("ΔQ (Change)", f"{market['delta_Q']:.2f}")
        with col3:
            liq = market.get("liquidity_usd")
            st.metric("Liquidity (Q-score $)", f"${liq:.2f}" if liq is not None else "—")
        with col4:
            ms = market.get("max_spread_cents")
            st.metric("Max Spread", f"±{ms:.1f}¢" if ms is not None else "—")
        with col5:
            min_s = market.get("min_order_size_shares")
            st.metric("Min Order Size", f"{min_s} shares" if min_s is not None else "—")
        col1, col2, col3 = st.columns(3)
        with col1:
            pool = market.get("daily_reward_pool_usd")
            st.metric("Daily Reward Pool", f"${pool:.2f}" if pool is not None else "—")
        with col2:
            depth_usd = market.get("order_book_depth_usd") or market.get("order_book_depth_2pct_usd")
            st.metric("Order book depth (mid ± half spread)", f"${depth_usd:.2f}" if depth_usd is not None else "—")
        with col3:
            cs = market.get("current_spread_cents")
            st.metric("Current Spread", f"±{cs:.2f}¢" if cs is not None else "—")
        
        # Recommended Orders - Always visible
        st.markdown("#### 📋 Recommended Orders")
        orders_df = pd.DataFrame(market['orders'])
        # Style the dataframe
        st.dataframe(
            orders_df,
            use_container_width=True,
            hide_index=True
        )
        
        # Show order details in a more readable format
        st.markdown("**Order Breakdown:**")
        for i, order in enumerate(market['orders'], 1):
            order_cost = order['price'] * order['size']
            st.write(f"  **Order {i}:** {order['side'].upper()} {order['size']} @ ${order['price']:.4f} ({order['market']}) = ${order_cost:.2f}")
        
        st.markdown("---")

def call_discover_api() -> tuple[Optional[Dict], Optional[str]]:
    """Fetch discover top events from cache (GET). Returns (result_dict, error_msg). Fast."""
    try:
        response = requests.get(
            f"{API_URL}/discover-top-events",
            timeout=15,
        )
        if response.status_code == 503:
            try:
                detail = response.json().get("detail", response.text)
            except Exception:
                detail = response.text or "Service temporarily unavailable"
            return None, detail
        response.raise_for_status()
        return response.json(), None
    except requests.exceptions.RequestException as e:
        error_msg = str(e)
        if hasattr(e, "response") and e.response is not None:
            try:
                error_detail = e.response.json()
                if "detail" in error_detail:
                    error_msg = error_detail["detail"]
            except Exception:
                error_msg = e.response.text or str(e)
        return None, error_msg

def display_event_card(event: Dict, index: int):
    """Display a single event card with aggregated metrics"""
    with st.container():
        # Event header
        st.markdown(f"""
            <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); 
                        padding: 1.5rem; border-radius: 15px; margin-bottom: 1rem; 
                        box-shadow: 0 4px 6px rgba(0,0,0,0.1); color: white;">
                <h2>#{index}. {event['event_title']}</h2>
                <p style="margin: 0.5rem 0 0 0; opacity: 0.9;">
                    Slug: <code style="background: rgba(255,255,255,0.2); padding: 2px 6px; border-radius: 4px;">{event['event_slug']}</code>
                </p>
            </div>
        """, unsafe_allow_html=True)
        
        # View on Polymarket button (opens event page in new tab)
        polymarket_url = f"https://polymarket.com/event/{event['event_slug']}"
        st.link_button("🔗 View market on Polymarket", polymarket_url, type="secondary", use_container_width=False)
        
        # Key metrics
        col1, col2, col3, col4, col5 = st.columns(5)
        
        with col1:
            st.metric("Capital Efficiency", f"{event['capital_efficiency_score']:.4f}")
        
        with col2:
            st.metric("Total $/Day", f"${event['total_daily_reward']:.2f}")
        
        with col3:
            st.metric("Total Capital", f"${event['total_capital']:.2f}")
        
        with col4:
            st.metric("Weighted ROI", f"{event['weighted_avg_roi']:.2f}%")
        
        with col5:
            st.metric("LP Markets", event['lp_markets_count'])
        
        # Best market ROI
        st.metric("Best Market ROI", f"{event['best_market_roi']:.2f}%")
        
        # Expandable markets section
        with st.expander(f"View {event['lp_markets_count']} LP-Worthy Market(s) in this Event"):
            for idx, market in enumerate(event['markets'], 1):
                st.markdown(f"### Market {idx}: {market['question']}")
                
                # Market metrics
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.metric("Expected $/Day", f"${market['expected_usd_per_day']:.2f}")
                with col2:
                    st.metric("Capital", f"${market['capital']:.2f}")
                with col3:
                    st.metric("Daily Yield %", f"{market['roi_daily_pct']:.2f}%")
                with col4:
                    st.metric("Midpoint", f"{market['midpoint']:.4f}")
                
                # Additional market details
                col1, col2, col3, col4 = st.columns(4)
                with col1:
                    st.write(f"**Regime:** {market['regime']}")
                with col2:
                    st.write(f"**Bottleneck:** {market['bottleneck']}")
                with col3:
                    st.write(f"**Total Q:** {market['total_Q']:.2f}")
                with col4:
                    st.write(f"**ΔQ:** {market['delta_Q']:.2f}")
                # Per-definition metrics when available
                liq = market.get("liquidity_usd")
                ms = market.get("max_spread_cents")
                min_s = market.get("min_order_size_shares")
                cs = market.get("current_spread_cents")
                pool = market.get("daily_reward_pool_usd")
                depth_usd = market.get("order_book_depth_usd") or market.get("order_book_depth_2pct_usd")
                if any(x is not None for x in (liq, ms, min_s, depth_usd, cs, pool)):
                    st.caption("Liquidity $ | Eligible spread ±¢ | Min shares | Depth (mid ± half spread) $ | Curr. spread ±¢ | Reward Pool $")
                    parts = []
                    if liq is not None: parts.append(f"**Liquidity:** ${liq:.2f}")
                    if ms is not None: parts.append(f"**Eligible spread:** ±{ms:.1f}¢")
                    if min_s is not None: parts.append(f"**Min (shares):** {min_s}")
                    if depth_usd is not None: parts.append(f"**Depth:** ${depth_usd:.2f}")
                    if cs is not None: parts.append(f"**Curr. spread:** ±{cs:.2f}¢")
                    if pool is not None: parts.append(f"**Reward Pool:** ${pool:.2f}")
                    st.write(" | ".join(parts))
                
                # Recommended Orders - Similar to single event analysis
                st.markdown("#### 📋 Recommended Orders")
                if market.get('orders') and len(market['orders']) > 0:
                    orders_df = pd.DataFrame(market['orders'])
                    st.dataframe(
                        orders_df,
                        use_container_width=True,
                        hide_index=True
                    )
                    
                    # Order breakdown
                    st.markdown("**Order Breakdown:**")
                    for i, order in enumerate(market['orders'], 1):
                        order_cost = order['price'] * order['size']
                        st.write(f"  **Order {i}:** {order['side'].upper()} {order['size']} @ ${order['price']:.4f} ({order['market']}) = ${order_cost:.2f}")
                else:
                    st.info("No orders available for this market")
                
                st.divider()
        
        st.markdown("---")

def main():
    st.markdown('<div class="main-header">📊 Liquidity Farming Analyzer</div>', unsafe_allow_html=True)
    
    st.markdown("""
    <div style="text-align: center; margin-bottom: 2rem; color: #666;">
        Analyze Polymarket events to find the best liquidity farming opportunities
    </div>
    """, unsafe_allow_html=True)
    
    # Create tabs for different functionalities
    tab1, tab2 = st.tabs(["🔍 Analyze Single Event", "🚀 Discover Top Events"])
    
    with tab1:
        # Input section
        col1, col2 = st.columns([3, 1])
        
        with col1:
            url_input = st.text_input(
                "Enter Event URL or Slug",
                placeholder="https://polymarket.com/event/elon-musk-of-tweets-january-23-january-30",
                help="Enter the full Polymarket URL or just the event slug"
            )
        
        with col2:
            st.write("")  # Spacing
            st.write("")  # Spacing
            analyze_button = st.button("🔍 Analyze", type="primary", use_container_width=True)
        
        # Extract slug and show it
        if url_input:
            extracted_slug = extract_slug_from_url(url_input)
            if extracted_slug != url_input:
                st.info(f"📌 Extracted slug: `{extracted_slug}`")
        
        # Analysis section
        if analyze_button:
            if not url_input:
                st.warning("Please enter an event URL or slug")
            else:
                # Extract slug from URL
                slug = extract_slug_from_url(url_input)
                
                if not slug:
                    st.error("Could not extract event slug from the provided input")
                else:
                    with st.spinner(f"Analyzing event '{slug}'... This may take a moment."):
                        result = call_api(slug)
                    
                    if result is None:
                        st.error("Failed to analyze event. Please check the API connection.")
                    elif result.get("success"):
                        results = result.get("results", [])
                        message = result.get("message")
                        
                        # Show warning message if any markets were skipped
                        if message:
                            st.warning(f"ℹ️ {message}")
                        
                        if not results:
                            st.info("📭 No LP-worthy markets found for this event.")
                        else:
                            st.success(f"✅ Found {len(results)} LP-worthy market(s)!")
                            st.link_button(
                                "🔗 View event on Polymarket",
                                f"https://polymarket.com/event/{slug}",
                                type="secondary",
                            )
                            # Summary statistics with better visibility
                            st.markdown("---")
                            st.markdown("## 📈 Summary Statistics")
                            summary_cols = st.columns(4)
                            
                            total_capital = sum(m["capital"] for m in results)
                            total_daily_reward = sum(m["expected_usd_per_day"] for m in results)
                            avg_roi = sum(m["roi_daily_pct"] for m in results) / len(results) if results else 0
                            best_roi = max(m["roi_daily_pct"] for m in results) if results else 0
                            
                            with summary_cols[0]:
                                st.metric("Total Markets", len(results))
                            with summary_cols[1]:
                                st.metric("Total Capital", f"${total_capital:.2f}")
                            with summary_cols[2]:
                                st.metric("Total Daily Reward", f"${total_daily_reward:.2f}")
                            with summary_cols[3]:
                                st.metric("Best ROI", f"{best_roi:.2f}%")
                            
                            st.markdown("---")
                            
                            # Display each market
                            st.markdown("## 🎯 Market Opportunities (Ranked by ROI)")
                            st.markdown("")
                            
                            for idx, market in enumerate(results, 1):
                                display_market_card(market, idx)
                            
                            # Download option
                            st.markdown("### 💾 Export Data")
                            results_df = pd.DataFrame([
                                {
                                    "Question": m["question"],
                                    "Midpoint": m["midpoint"],
                                    "Regime": m["regime"],
                                    "Expected $/Day": m["expected_usd_per_day"],
                                    "Capital": m["capital"],
                                    "Daily ROI %": m["roi_daily_pct"],
                                    "Bottleneck": m["bottleneck"],
                                    "Delta Q": m["delta_Q"]
                                }
                                for m in results
                            ])
                            
                            csv = results_df.to_csv(index=False)
                            st.download_button(
                                label="📥 Download Results as CSV",
                                data=csv,
                                file_name=f"liquidity_analysis_{slug}.csv",
                                mime="text/csv"
                            )
                    else:
                        st.error(f"Analysis failed: {result.get('message', 'Unknown error')}")
    
    with tab2:
        st.markdown("## 🚀 Discover Top Events")
        st.markdown("""
        <div style="margin-bottom: 1rem; color: #666;">
            Top Polymarket events ranked by <strong>Capital Efficiency Score</strong>. 
            Data is served from cache and refreshed every <strong>15 minutes</strong> on the server.
        </div>
        """, unsafe_allow_html=True)
        
        col_refresh, col_display = st.columns([1, 1])
        with col_refresh:
            refresh_clicked = st.button("🔄 Refresh from cache", type="primary", use_container_width=True)
        with col_display:
            display_top_n = st.number_input(
                "Show top N events",
                min_value=5,
                max_value=200,
                value=25,
                step=5,
                help="Number of top events to display (data is cached server-side)",
                key="discover_display_n",
            )
        
        if "discover_data" not in st.session_state or refresh_clicked:
            with st.spinner("Loading from cache..."):
                result, error_msg = call_discover_api()
            st.session_state["discover_data"] = (result, error_msg)
        result, error_msg = st.session_state["discover_data"]
        
        if error_msg:
            st.warning(f"**{error_msg}**")
            if "warming" in error_msg.lower() or "503" in str(error_msg):
                st.info("The server is filling the cache on startup. Wait ~1–3 minutes and click **Refresh from cache**.")
            st.stop()
        
        if result is None:
            st.stop()
        
        if not result.get("success"):
            st.error(result.get("message", "Unknown error"))
            st.stop()
        
        top_events_all = result.get("top_events", [])
        total_checked = result.get("total_events_checked", 0)
        events_with_rewards = result.get("events_with_rewards", 0)
        events_with_lp = result.get("events_with_lp_markets", 0)
        processing_time = result.get("processing_time_seconds", 0)
        cache_updated_at = result.get("cache_updated_at")
        
        top_events = top_events_all[: int(display_top_n)]
        
        if cache_updated_at:
            st.caption(f"📅 **Cache last updated:** {cache_updated_at} (refreshes every 15 min)")
        
        st.markdown("### 📊 Summary")
        summary_cols = st.columns(4)
        with summary_cols[0]:
            st.metric("Events checked", total_checked)
        with summary_cols[1]:
            st.metric("Events with rewards", events_with_rewards)
        with summary_cols[2]:
            st.metric("Events with LP markets", events_with_lp)
        with summary_cols[3]:
            st.metric("Last run (server)", f"{processing_time:.1f}s")
        
        if not top_events:
            st.info("📭 No LP-worthy events in cache. Cache may still be warming or no events matched.")
            st.stop()
        
        st.success(f"✅ Showing top **{len(top_events)}** of **{len(top_events_all)}** events (ranked by capital efficiency).")
        st.markdown("---")
        st.markdown(f"### 🏆 Top {len(top_events)} Events")
        
        for idx, event in enumerate(top_events, 1):
            display_event_card(event, idx)
        
        st.markdown("### 💾 Export Data")
        events_df = pd.DataFrame([
            {
                "Rank": idx,
                "Event Title": e["event_title"],
                "Event Slug": e["event_slug"],
                "Capital Efficiency": e["capital_efficiency_score"],
                "Total $/Day": e["total_daily_reward"],
                "Total Capital": e["total_capital"],
                "Weighted ROI %": e["weighted_avg_roi"],
                "Best Market ROI %": e["best_market_roi"],
                "LP Markets Count": e["lp_markets_count"],
            }
            for idx, e in enumerate(top_events, 1)
        ])
        csv = events_df.to_csv(index=False)
        st.download_button(
            label="📥 Download visible events as CSV",
            data=csv,
            file_name=f"top_events_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
        )

if __name__ == "__main__":
    main()
