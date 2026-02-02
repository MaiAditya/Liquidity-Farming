# Liquidity Farming API & UI

A FastAPI backend and Streamlit frontend for analyzing Polymarket liquidity farming opportunities.

## Setup

1. Install dependencies:
```bash
pip install -r requirements.txt
```

**Troubleshooting Installation Issues:**

If you encounter errors installing pandas (especially on macOS), try one of these solutions:

**Option 1: Install with only binary wheels (recommended)**
```bash
pip install --only-binary :all: -r requirements.txt
```

**Option 2: Install numpy first, then the rest**
```bash
pip install numpy
pip install -r requirements.txt
```

**Option 3: Use pip with upgrade flag**
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

**Option 4: Install packages individually**
```bash
pip install fastapi uvicorn[standard] requests streamlit pandas numpy pydantic
```

## Running the API

Start the FastAPI server:
```bash
python api.py
```

Or using uvicorn directly:
```bash
uvicorn api:app --reload --host 0.0.0.0 --port 8000
```

The API will be available at `http://localhost:8000`

## Running the Streamlit UI

In a separate terminal, start the Streamlit app:
```bash
streamlit run streamlit_app.py
```

The UI will open in your browser at `http://localhost:8501`

## Usage

1. Start the API server (port 8000)
2. Start the Streamlit UI (port 8501)
3. Enter a Polymarket event slug in the UI
4. Click "Analyze" to see liquidity farming opportunities

## API Endpoints

### Analyze Single Event

**POST** `/analyze`

Request body:
```json
{
  "slug": "event-slug-here"
}
```

Response:
```json
{
  "success": true,
  "results": [
    {
      "question": "Market question",
      "midpoint": 0.5,
      "regime": "NORMAL",
      "Q_one": 100.0,
      "Q_two": 100.0,
      "total_Q": 100.0,
      "bottleneck": "BALANCED",
      "orders": [...],
      "delta_Q": 10.0,
      "expected_usd_per_day": 5.0,
      "capital": 100.0,
      "roi_daily_pct": 5.0
    }
  ],
  "message": null
}
```

### Real-Time Event Analysis

**WebSocket** `/ws/realtime/{slug}`

Connects to a WebSocket stream that provides real-time updates for an event. Updates are sent every 3 seconds when market data changes.

**Connection:**
```javascript
const ws = new WebSocket('ws://localhost:8000/ws/realtime/event-slug-here');
ws.onmessage = (event) => {
  const data = JSON.parse(event.data);
  console.log(data);
};
```

**Message Types:**

1. **Connection Confirmation:**
```json
{
  "type": "connected",
  "slug": "event-slug",
  "message": "Connected to real-time stream...",
  "update_interval": 3
}
```

2. **Market Updates:**
```json
{
  "type": "update",
  "slug": "event-slug",
  "timestamp": "2024-01-01T12:00:00",
  "markets_count": 3,
  "markets": [
    {
      "question": "Market question",
      "midpoint": 0.5,
      "regime": "NORMAL",
      "expected_usd_per_day": 5.0,
      "capital": 100.0,
      "roi_daily_pct": 5.0,
      "orders": [...],
      "changed": true
    }
  ]
}
```

3. **Errors:**
```json
{
  "type": "error",
  "message": "Error message",
  "timestamp": "2024-01-01T12:00:00"
}
```

**GET** `/realtime/{slug}`

Get a one-time snapshot of real-time analysis (without WebSocket connection).

Response:
```json
{
  "success": true,
  "slug": "event-slug",
  "timestamp": "2024-01-01T12:00:00",
  "event_metrics": {
    "total_daily_reward": 15.0,
    "total_capital": 300.0,
    "capital_efficiency_score": 0.05,
    "lp_markets_count": 3
  },
  "markets": [...]
}
```

### Discover Top Events

**POST** `/discover-top-events`

Request body:
```json
{
  "limit": 500,
  "top_n": 100
}
```

Discovers and ranks top events by capital efficiency score.
