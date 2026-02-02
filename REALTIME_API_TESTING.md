# Real-Time API Testing Guide

## API Endpoints

### 1. WebSocket Real-Time Stream (Recommended)

**Endpoint:** `ws://localhost:8000/ws/realtime/{slug}`

**Update Frequency:** Every 2 seconds

**Features:**
- Continuous stream of updates
- Shows data every time (even if unchanged)
- Includes analysis comparing current vs previous data
- Automatic reconnection on errors

**Example Connection:**
```
ws://localhost:8000/ws/realtime/elon-musk-of-tweets-january-23-january-30
```

**Testing in Postman:**
1. Open Postman
2. Click "New" → "WebSocket Request"
3. Enter URL: `ws://localhost:8000/ws/realtime/your-event-slug`
4. Click "Connect"
5. You'll receive messages every 2 seconds

**Response Format:**

**Initial Connection:**
```json
{
  "type": "connected",
  "slug": "event-slug",
  "message": "Connected to real-time stream for event: event-slug",
  "update_interval": 2
}
```

**Update Messages (every 2 seconds):**
```json
{
  "type": "update",
  "slug": "event-slug",
  "timestamp": "2024-01-01T12:00:00.123456",
  "markets_count": 3,
  "markets": [
    {
      "question": "Market question",
      "midpoint": 0.0820,
      "regime": "EXTREME_LOW",
      "expected_usd_per_day": 1.89,
      "capital": 8.20,
      "roi_daily_pct": 23.02,
      "orders": [
        {
          "market": "YES",
          "side": "bid",
          "price": 0.0770,
          "size": 0.1
        },
        {
          "market": "YES",
          "side": "ask",
          "price": 0.0870,
          "size": 0.1
        }
      ],
      "analysis": [
        "Midpoint ↑ 0.0005 (↑ 0.61%)",
        "ROI ↑ 0.15%",
        "Expected $/day ↑ $0.05"
      ]
    }
  ]
}
```

**Analysis Field:**
- Shows changes compared to previous update
- Format: "Metric direction change (percentage change)"
- Examples:
  - `"Midpoint ↑ 0.0005 (↑ 0.61%)"` - Midpoint increased
  - `"ROI ↓ 0.25%"` - ROI decreased
  - `"Expected $/day ↑ $0.05"` - Expected daily reward increased
  - `"No significant changes"` - No meaningful changes detected
  - `"First update - baseline established"` - Initial connection

---

### 2. REST Endpoint (One-Time Snapshot)

**Endpoint:** `GET http://localhost:8000/realtime/{slug}`

**Use Case:** Get current snapshot without WebSocket connection

**Postman Request:**

**Method:** GET

**URL:** 
```
http://localhost:8000/realtime/elon-musk-of-tweets-january-23-january-30
```

**Headers:** (Optional)
```
Content-Type: application/json
```

**Response:**
```json
{
  "success": true,
  "slug": "event-slug",
  "timestamp": "2024-01-01T12:00:00.123456",
  "event_metrics": {
    "total_daily_reward": 15.50,
    "total_capital": 300.00,
    "capital_efficiency_score": 0.0517,
    "lp_markets_count": 3
  },
  "markets": [
    {
      "question": "Market question",
      "midpoint": 0.0820,
      "regime": "EXTREME_LOW",
      "expected_usd_per_day": 1.89,
      "capital": 8.20,
      "roi_daily_pct": 23.02,
      "orders": [
        {
          "market": "YES",
          "side": "bid",
          "price": 0.0770,
          "size": 0.1
        },
        {
          "market": "YES",
          "side": "ask",
          "price": 0.0870,
          "size": 0.1
        }
      ]
    }
  ]
}
```

---

## Testing Examples

### Using cURL (WebSocket - requires wscat or similar)

```bash
# Install wscat if needed: npm install -g wscat
wscat -c ws://localhost:8000/ws/realtime/your-event-slug
```

### Using Python

```python
import asyncio
import websockets
import json

async def test_realtime():
    uri = "ws://localhost:8000/ws/realtime/your-event-slug"
    async with websockets.connect(uri) as websocket:
        while True:
            message = await websocket.recv()
            data = json.loads(message)
            print(json.dumps(data, indent=2))

asyncio.run(test_realtime())
```

### Using JavaScript/Node.js

```javascript
const WebSocket = require('ws');

const ws = new WebSocket('ws://localhost:8000/ws/realtime/your-event-slug');

ws.on('open', () => {
  console.log('Connected to real-time stream');
});

ws.on('message', (data) => {
  const message = JSON.parse(data);
  console.log('Update:', JSON.stringify(message, null, 2));
});

ws.on('error', (error) => {
  console.error('Error:', error);
});
```

---

## Postman WebSocket Testing Steps

1. **Open Postman**
2. **Create New Request:**
   - Click "New" button
   - Select "WebSocket Request"
3. **Enter URL:**
   ```
   ws://localhost:8000/ws/realtime/your-event-slug
   ```
   Replace `your-event-slug` with actual event slug
4. **Connect:**
   - Click "Connect" button
   - You should see "Connected" status
5. **View Messages:**
   - Messages will appear in the "Messages" panel
   - Updates arrive every 2 seconds
   - Each message shows current market data with analysis

---

## Notes

- **Update Interval:** 2 seconds (configurable in code)
- **Data Always Sent:** All markets are included in every update, regardless of changes
- **Analysis:** Compares current values with previous update
- **Error Handling:** Connection continues even if individual updates fail
- **Rate Limiting:** Be mindful of API rate limits when testing

---

## Example Event Slugs for Testing

- `elon-musk-of-tweets-january-23-january-30`
- `who-will-trump-nominate-as-fed-chair`
- (Use any valid Polymarket event slug)
