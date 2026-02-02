#!/usr/bin/env python3
"""
Script to check Polymarket events for rewards availability
"""
import requests
import json
from typing import List, Dict
from datetime import datetime

def fetch_active_events(limit: int = 100, active: bool = True, closed: bool = False):
    """Fetch active events from Polymarket Gamma API"""
    url = "https://gamma-api.polymarket.com/events"
    params = {
        "active": str(active).lower(),
        "closed": str(closed).lower(),
        "limit": limit
    }
    
    try:
        response = requests.get(url, params=params, timeout=30)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        print(f"Error fetching events: {e}")
        return None

def check_market_rewards(market: Dict) -> Dict:
    """Check if a market has rewards configured"""
    has_rewards = False
    reward_details = {}
    
    # Check for clobRewards (new format)
    clob_rewards = market.get("clobRewards", [])
    if clob_rewards and len(clob_rewards) > 0:
        has_rewards = True
        reward_details["clobRewards"] = clob_rewards[0]
        reward_details["rewardsDailyRate"] = clob_rewards[0].get("rewardsDailyRate", 0)
        reward_details["rewardsMinSize"] = market.get("rewardsMinSize")
        reward_details["rewardsMaxSpread"] = market.get("rewardsMaxSpread")
    
    # Check for incentive fields (alternative format)
    min_incentive_size = market.get("min_incentive_size")
    max_incentive_spread = market.get("max_incentive_spread")
    
    if min_incentive_size is not None or max_incentive_spread is not None:
        has_rewards = True
        reward_details["min_incentive_size"] = min_incentive_size
        reward_details["max_incentive_spread"] = max_incentive_spread
    
    # Check for rewards object
    rewards = market.get("rewards")
    if rewards:
        has_rewards = True
        reward_details["rewards"] = rewards
    
    return {
        "has_rewards": has_rewards,
        "details": reward_details if has_rewards else None
    }

def analyze_event_rewards(event: Dict) -> Dict:
    """Analyze an event to see which markets have rewards"""
    event_slug = event.get("slug", "unknown")
    event_title = event.get("title", "Unknown Event")
    markets = event.get("markets", [])
    
    markets_with_rewards = []
    markets_without_rewards = []
    
    for market in markets:
        market_question = market.get("question", "Unknown Market")
        reward_check = check_market_rewards(market)
        
        market_info = {
            "question": market_question,
            "market_id": market.get("id"),
            "has_rewards": reward_check["has_rewards"],
            "reward_details": reward_check["details"]
        }
        
        if reward_check["has_rewards"]:
            markets_with_rewards.append(market_info)
        else:
            markets_without_rewards.append(market_info)
    
    return {
        "event_slug": event_slug,
        "event_title": event_title,
        "total_markets": len(markets),
        "markets_with_rewards": markets_with_rewards,
        "markets_without_rewards": markets_without_rewards,
        "has_any_rewards": len(markets_with_rewards) > 0
    }

def main():
    print("=" * 80)
    print("Polymarket Rewards Checker")
    print("=" * 80)
    print()
    
    # Fetch active events
    print("Fetching active events from Polymarket...")
    events_data = fetch_active_events(limit=100)
    
    if not events_data:
        print("Failed to fetch events")
        return
    
    events = events_data if isinstance(events_data, list) else events_data.get("data", [])
    print(f"Found {len(events)} events\n")
    
    # Analyze each event
    events_with_rewards = []
    events_without_rewards = []
    all_markets_with_rewards = []
    
    for i, event in enumerate(events, 1):
        print(f"Analyzing event {i}/{len(events)}: {event.get('slug', 'unknown')}...", end=" ")
        analysis = analyze_event_rewards(event)
        
        if analysis["has_any_rewards"]:
            events_with_rewards.append(analysis)
            all_markets_with_rewards.extend(analysis["markets_with_rewards"])
            print(f"✅ {len(analysis['markets_with_rewards'])}/{analysis['total_markets']} markets have rewards")
        else:
            events_without_rewards.append(analysis)
            print("❌ No rewards")
    
    # Summary
    print("\n" + "=" * 80)
    print("SUMMARY")
    print("=" * 80)
    print(f"Total Events: {len(events)}")
    print(f"Events with Rewards: {len(events_with_rewards)}")
    print(f"Events without Rewards: {len(events_without_rewards)}")
    print(f"Total Markets with Rewards: {len(all_markets_with_rewards)}")
    print()
    
    # Show events with rewards
    if events_with_rewards:
        print("=" * 80)
        print("EVENTS WITH REWARDS")
        print("=" * 80)
        for event_analysis in events_with_rewards:
            print(f"\n📊 {event_analysis['event_title']}")
            print(f"   Slug: {event_analysis['event_slug']}")
            print(f"   Markets with rewards: {len(event_analysis['markets_with_rewards'])}/{event_analysis['total_markets']}")
            print(f"   URL: https://polymarket.com/event/{event_analysis['event_slug']}")
            
            for market in event_analysis['markets_with_rewards']:
                print(f"      • {market['question']}")
                if market['reward_details']:
                    if 'rewardsDailyRate' in market['reward_details']:
                        print(f"        Daily Rate: ${market['reward_details']['rewardsDailyRate']:.2f}")
                    if 'rewardsMinSize' in market['reward_details']:
                        print(f"        Min Size: {market['reward_details']['rewardsMinSize']}")
                    if 'rewardsMaxSpread' in market['reward_details']:
                        print(f"        Max Spread: {market['reward_details']['rewardsMaxSpread']}")
    
    # Export to JSON
    export_data = {
        "timestamp": datetime.now().isoformat(),
        "total_events": len(events),
        "events_with_rewards": len(events_with_rewards),
        "events_without_rewards": len(events_without_rewards),
        "total_markets_with_rewards": len(all_markets_with_rewards),
        "events_with_rewards_details": events_with_rewards
    }
    
    filename = f"rewards_check_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(filename, 'w') as f:
        json.dump(export_data, f, indent=2)
    
    print(f"\n✅ Results exported to: {filename}")
    
    # Show events slugs with rewards (for automation)
    if events_with_rewards:
        print("\n" + "=" * 80)
        print("EVENT SLUGS WITH REWARDS (for automation)")
        print("=" * 80)
        slugs = [e['event_slug'] for e in events_with_rewards]
        print("\n".join(slugs))
        print(f"\nTotal: {len(slugs)} events")

if __name__ == "__main__":
    main()
