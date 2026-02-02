# Vercel Deployment Guide

## Important Notes

⚠️ **WebSocket Limitation**: Vercel serverless functions do not support WebSocket connections. The `/ws/realtime/{slug}` endpoint will not work on Vercel. Use the REST endpoint `/realtime/{slug}` for real-time snapshots instead.

⚠️ **Size Optimization**: The deployment has been optimized by:
- Removing heavy dependencies (pandas, numpy, streamlit, uvicorn)
- Replacing numpy.linspace with standard library
- Using excludeFiles in vercel.json to exclude unnecessary files
- Only including essential packages: fastapi, mangum, requests, pydantic
- Total bundle size should be well under 250 MB

## Deployment Steps

### 1. Install Vercel CLI

```bash
npm i -g vercel
```

### 2. Login to Vercel

```bash
vercel login
```

### 3. Deploy

From the project root directory:

```bash
vercel
```

Follow the prompts:
- Set up and deploy? **Yes**
- Which scope? (Select your account)
- Link to existing project? **No**
- Project name? (Enter a name or press Enter for default)
- Directory? (Press Enter for current directory)
- Override settings? **No**

### 4. Production Deployment

```bash
vercel --prod
```

## Project Structure

```
vibetrading/
├── api/
│   ├── __init__.py
│   └── index.py          # Vercel serverless handler
├── Liquidity Farming.py  # Core analysis logic
├── vercel.json           # Vercel configuration
├── requirements.txt      # Python dependencies
└── .vercelignore        # Files to exclude
```

## Configuration Files

### vercel.json
- Configures Python runtime
- Routes all requests to the serverless function

### api/index.py
- Contains the FastAPI app adapted for serverless
- Uses Mangum to convert FastAPI to ASGI for Vercel

## Available Endpoints

After deployment, your API will be available at:
`https://your-project.vercel.app`

### Working Endpoints:

1. **GET** `/` - Health check
2. **POST** `/analyze` - Analyze single event
3. **GET** `/realtime/{slug}` - Real-time snapshot (REST)
4. **POST** `/discover-top-events` - Discover top events

### Not Available:

- **WebSocket** `/ws/realtime/{slug}` - Not supported on Vercel

## Environment Variables

If needed, set environment variables in Vercel dashboard:
1. Go to your project settings
2. Navigate to "Environment Variables"
3. Add any required variables

## Testing Deployment

### Test Health Check:
```bash
curl https://your-project.vercel.app/
```

### Test Analyze Endpoint:
```bash
curl -X POST https://your-project.vercel.app/analyze \
  -H "Content-Type: application/json" \
  -d '{"slug": "your-event-slug"}'
```

### Test Real-time Snapshot:
```bash
curl https://your-project.vercel.app/realtime/your-event-slug
```

## Limitations

1. **Execution Timeout**: Vercel serverless functions have a 10-second timeout on Hobby plan, 60 seconds on Pro
2. **WebSocket**: Not supported - use REST endpoint for real-time snapshots
3. **Cold Starts**: First request may be slower due to serverless cold starts
4. **Concurrent Requests**: Limited by your Vercel plan

## Alternative: Real-time Updates

Since WebSockets aren't supported, you can:
1. Poll the `/realtime/{slug}` endpoint every 2 seconds from your client
2. Use Server-Sent Events (SSE) - requires different implementation
3. Deploy WebSocket endpoint separately (e.g., Railway, Render, or Fly.io)

## Troubleshooting

### Build Errors

If you encounter build errors:
1. Check that all dependencies are in `requirements.txt`
2. Ensure Python version is compatible (3.9+)
3. Check Vercel build logs for specific errors

### Import Errors

If you see import errors:
1. Verify file paths in `api/index.py`
2. Ensure `Liquidity Farming.py` is in the root directory
3. Check that all imports are correct

### Timeout Issues

If requests timeout:
1. Reduce `limit` in `/discover-top-events` requests
2. Increase timeout in Vercel settings (Pro plan)
3. Optimize analysis functions

## Updating Deployment

After making changes:

```bash
vercel --prod
```

Or push to your connected Git repository (if configured).
