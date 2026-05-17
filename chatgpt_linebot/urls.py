import sys
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError
from linebot.models import *

from chatgpt_linebot.memory import Memory
from chatgpt_linebot.modules import (
    Horoscope,
    ImageCrawler,
    RapidAPIs,
    RestaurantFinder,
    chat,
    chat_completion,
    format_restaurants_text,
    g4f_generate_image,
    recommend_videos,
)
from chatgpt_linebot.prompts import agent_template, girlfriend

sys.path.append(".")

import config

line_app = APIRouter()
memory = Memory(3)
horoscope = Horoscope()
rapidapis = RapidAPIs(config.RAPID)
restaurant_finder = RestaurantFinder(config.SERPAPI_API_KEY)

line_bot_api = LineBotApi(config.LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(config.LINE_CHANNEL_SECRET)


@line_app.post("/callback")
async def callback(request: Request) -> str:
    """LINE Bot webhook callback

    Args:
        request (Request): Request Object.

    Raises:
        HTTPException: Invalid Signature Error

    Returns:
        str: OK
    """
    signature = request.headers["X-Line-Signature"]
    body = await request.body()

    # handle webhook body
    try:
        handler.handle(body.decode(), signature)
    except InvalidSignatureError:
        raise HTTPException(status_code=400, detail="Missing Parameter")
    return "OK"


def is_url(string: str) -> bool:
    try:
        result = urlparse(string)
        return all([result.scheme, result.netloc])
    except ValueError:
        return False


def agent(query: str) -> tuple[str]:
    """Auto use correct tool by user query."""
    prompt = agent_template + query
    message = [{'role': 'user', 'content': prompt}]

    tool, input = chat(message).split(', ')

    print(f"""
    Agent
    =========================================
    Query: {query}
    Tool: {tool}
    Input: {input}
    """)

    return tool, input


def search_image_url(query: str) -> str:
    """Fetches image URL from different search sources."""
    img_crawler = ImageCrawler(nums=5)
    img_url = img_crawler.get_url(query)
    if not img_url:
        img_serp = ImageCrawler(engine='serpapi', nums=5, api_key=config.SERPAPI_API_KEY)
        img_url = img_serp.get_url(query)
        print('Used Serpapi search image instead of icrawler.')
    return img_url


def send_image_reply(reply_token, img_url: str) -> None:
    """Sends an image message to the user."""
    if not img_url:
        send_text_reply(reply_token, 'Cannot get image.')
    image_message = ImageSendMessage(original_content_url=img_url, preview_image_url=img_url)
    line_bot_api.reply_message(reply_token, messages=image_message)


def send_text_reply(reply_token, text: str) -> None:
    """Sends a text message to the user."""
    if not text:
        text = "There're some problem in server."
    text_message = TextSendMessage(text=text)
    line_bot_api.reply_message(reply_token, messages=text_message)


def _restaurant_bubble(r: dict) -> dict:
    rating = r.get("rating")
    reviews = r.get("reviews")
    rating_text = f"★ {rating}" + (f" ({reviews})" if reviews else "") if rating else "No rating"
    distance = f"{r['distance_km']} km" if r.get("distance_km") is not None else ""
    hero = r.get("thumbnail") or "https://via.placeholder.com/1024x682.png?text=Restaurant"

    body_contents = [
        {"type": "text", "text": r.get("name", "Unknown"), "weight": "bold", "size": "lg", "wrap": True},
        {
            "type": "box",
            "layout": "baseline",
            "margin": "sm",
            "contents": [
                {"type": "text", "text": rating_text, "size": "sm", "color": "#FF8C00", "flex": 0},
                {"type": "text", "text": distance, "size": "sm", "color": "#888888", "align": "end"},
            ],
        },
    ]
    if r.get("address"):
        body_contents.append(
            {"type": "text", "text": r["address"], "size": "xs", "color": "#666666", "wrap": True, "margin": "md"}
        )
    if r.get("hours"):
        body_contents.append(
            {"type": "text", "text": str(r["hours"]), "size": "xs", "color": "#666666", "wrap": True}
        )

    return {
        "type": "bubble",
        "size": "kilo",
        "hero": {
            "type": "image",
            "url": hero,
            "size": "full",
            "aspectRatio": "20:13",
            "aspectMode": "cover",
        },
        "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body_contents},
        "footer": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#1DB446",
                    "action": {"type": "uri", "label": "Open in Maps", "uri": r.get("maps_url") or "https://maps.google.com"},
                }
            ],
        },
    }


def build_restaurant_flex(restaurants: list[dict]) -> FlexSendMessage:
    bubbles = [_restaurant_bubble(r) for r in restaurants[:10]]
    carousel = {"type": "carousel", "contents": bubbles}
    return FlexSendMessage(alt_text="🍽️ Quán ăn gần bạn", contents=carousel)


def reply_nearby_restaurants(reply_token: str, latitude: float, longitude: float, keyword: str = "restaurant") -> None:
    try:
        results = restaurant_finder.search(latitude, longitude, keyword=keyword, limit=10)
    except Exception as e:
        print(f"\033[31mRestaurant search failed: {e}")
        send_text_reply(reply_token, "Không tra cứu được quán ăn lúc này, thử lại sau nhé.")
        return

    if not results:
        send_text_reply(reply_token, "Không tìm thấy quán ăn nào gần vị trí của bạn.")
        return

    line_bot_api.reply_message(reply_token, messages=build_restaurant_flex(results))


@handler.add(MessageEvent, message=(TextMessage))
def handle_message(event) -> None:
    """Event - User sent message

    Args:
        event (LINE Event Object)

    Refs:
        https://developers.line.biz/en/reference/messaging-api/#message-event
        https://www.21cs.tw/Nurse/showLiangArticle.xhtml?liangArticleId=503
    """
    if not isinstance(event.message, TextMessage):
        return

    reply_token = event.reply_token
    user_message = event.message.text

    source_type = event.source.type
    source_id = getattr(event.source, f"{source_type}_id", None)

    if source_type == 'user':
        user_name = line_bot_api.get_profile(source_id).display_name
        print(f'{user_name}: {user_message}')

    else:
        if not user_message.startswith('@chat'):
            return
        else:
            user_message = user_message.replace('@chat', '')

    tool, input_query = agent(user_message)

    if tool == 'find_nearby_restaurants':
        send_text_reply(
            reply_token,
            "🍽️ Hãy gửi vị trí của bạn (nhấn vào biểu tượng + > Vị trí) "
            "hoặc mở trang web https://your-domain/nearby để mình tìm quán ăn gần đó nhé!",
        )
        return

    if tool in ['chat_completion']:
        input_query = f"{girlfriend}:\n {input_query}"
        memory.append(source_id, 'user', f"{girlfriend}:\n {user_message}")

    try:
        if tool in ['chat_completion']:
            response = chat_completion(source_id, memory)
        else:
            response = eval(f"{tool}('{input_query}')")

        if is_url(response):
            send_image_reply(reply_token, response)
        else:
            send_text_reply(reply_token, response)

    except Exception as e:
        send_text_reply(reply_token, e)


@handler.add(MessageEvent, message=LocationMessage)
def handle_location(event) -> None:
    """Event - User shared a location. Reply with nearby restaurants."""
    reply_token = event.reply_token
    latitude = event.message.latitude
    longitude = event.message.longitude
    reply_nearby_restaurants(reply_token, latitude, longitude)


@line_app.get("/recommend")
def recommend_from_yt() -> None:
    """Line Bot Broadcast

    Descriptions
    ------------
    Recommend youtube videos to all followed users.
    (Use cron-job.org to call this api)

    References
    ----------
    https://www.cnblogs.com/pungchur/p/14385539.html
    https://steam.oxxostudio.tw/category/python/example/line-push-message.html
    """
    videos = recommend_videos()

    if videos and "There're something wrong in openai api when call, please try again." not in videos:
        line_bot_api.broadcast(TextSendMessage(text=videos))

        # Push message to group via known group (event.source.group_id)
        known_group_ids = [
            'C6d-xxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
            'Ccc-xxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
            'Cbb-xxxxxxxxxxxxxxxxxxxxxxxxxxxxx',
        ]
        for group_id in known_group_ids:
            line_bot_api.push_message(group_id, TextSendMessage(text=videos))

        print('Successfully recommended videos')
        return {"status": "success", "message": "recommended videos."}

    else:
        print('Failed recommended videos')
        return {"status": "failed", "message": "no get recommended videos."}


@line_app.get("/api/restaurants")
def api_restaurants(
    lat: float = Query(..., description="Latitude"),
    lng: float = Query(..., description="Longitude"),
    keyword: str = Query("restaurant", description="Search keyword"),
    limit: int = Query(10, ge=1, le=20),
) -> JSONResponse:
    """Return nearby restaurants as JSON (used by /nearby web frontend)."""
    try:
        results = restaurant_finder.search(lat, lng, keyword=keyword, limit=limit)
        return JSONResponse({"status": "success", "count": len(results), "results": results})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


@line_app.get("/nearby", response_class=HTMLResponse)
def nearby_page() -> HTMLResponse:
    """Render the restaurant discovery web page."""
    return HTMLResponse(content=_NEARBY_HTML)


_NEARBY_HTML = """<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Quán ăn xung quanh</title>
<style>
  :root { --primary:#1DB446; --bg:#f5f6f8; --card:#fff; --muted:#666; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:#222; }
  header { background:var(--primary); color:#fff; padding:16px; position:sticky; top:0; z-index:10; box-shadow:0 2px 4px rgba(0,0,0,.1); }
  header h1 { margin:0; font-size:18px; }
  .controls { padding:12px 16px; background:#fff; display:flex; gap:8px; flex-wrap:wrap; align-items:center; border-bottom:1px solid #eee; }
  .controls input, .controls button { padding:8px 12px; border-radius:8px; border:1px solid #ddd; font-size:14px; }
  .controls button { background:var(--primary); color:#fff; border:none; cursor:pointer; }
  .controls button:disabled { background:#aaa; cursor:not-allowed; }
  #status { padding:8px 16px; font-size:13px; color:var(--muted); }
  .list { display:grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap:12px; padding:12px 16px 32px; }
  .card { background:var(--card); border-radius:12px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,.08); display:flex; flex-direction:column; }
  .card img { width:100%; height:160px; object-fit:cover; background:#eaeaea; }
  .card .body { padding:12px 14px; flex:1; display:flex; flex-direction:column; gap:6px; }
  .card .name { font-weight:600; font-size:16px; }
  .card .meta { font-size:13px; color:var(--muted); display:flex; justify-content:space-between; }
  .card .rating { color:#FF8C00; font-weight:600; }
  .card .addr { font-size:12px; color:#555; }
  .card a.btn { margin:10px 14px 14px; padding:8px; text-align:center; background:var(--primary); color:#fff; text-decoration:none; border-radius:8px; font-size:13px; font-weight:600; }
</style>
</head>
<body>
<header><h1>🍽️ Quán ăn xung quanh bạn</h1></header>
<div class="controls">
  <input id="keyword" type="text" placeholder="Từ khoá (mặc định: restaurant)" />
  <button id="findBtn">Tìm vị trí của tôi</button>
</div>
<div id="status">Nhấn nút để cho phép truy cập vị trí.</div>
<div id="list" class="list"></div>

<script>
const $ = (id) => document.getElementById(id);
const statusEl = $('status');
const listEl = $('list');
const btn = $('findBtn');

function setStatus(msg) { statusEl.textContent = msg; }

function render(results) {
  listEl.innerHTML = '';
  if (!results.length) { setStatus('Không tìm thấy quán ăn nào gần đây.'); return; }
  for (const r of results) {
    const card = document.createElement('div');
    card.className = 'card';
    const img = r.thumbnail || 'https://via.placeholder.com/400x240?text=Restaurant';
    const rating = r.rating ? `★ ${r.rating}` + (r.reviews ? ` (${r.reviews})` : '') : 'Chưa có đánh giá';
    const dist = (r.distance_km != null) ? `${r.distance_km} km` : '';
    card.innerHTML = `
      <img src="${img}" alt="" onerror="this.src='https://via.placeholder.com/400x240?text=Restaurant'"/>
      <div class="body">
        <div class="name"></div>
        <div class="meta"><span class="rating"></span><span class="dist"></span></div>
        <div class="addr"></div>
      </div>
      <a class="btn" target="_blank" rel="noopener">Mở Google Maps</a>
    `;
    card.querySelector('.name').textContent = r.name || '';
    card.querySelector('.rating').textContent = rating;
    card.querySelector('.dist').textContent = dist;
    card.querySelector('.addr').textContent = r.address || '';
    card.querySelector('a.btn').href = r.maps_url || '#';
    listEl.appendChild(card);
  }
}

async function fetchNearby(lat, lng) {
  const keyword = ($('keyword').value || 'restaurant').trim();
  setStatus(`Đang tìm "${keyword}" gần ${lat.toFixed(4)}, ${lng.toFixed(4)}…`);
  try {
    const url = `/api/restaurants?lat=${lat}&lng=${lng}&keyword=${encodeURIComponent(keyword)}`;
    const res = await fetch(url);
    const data = await res.json();
    if (data.status !== 'success') throw new Error(data.message || 'Server error');
    setStatus(`Tìm thấy ${data.count} quán ăn.`);
    render(data.results);
  } catch (e) {
    setStatus('Lỗi: ' + e.message);
  }
}

btn.addEventListener('click', () => {
  if (!navigator.geolocation) { setStatus('Trình duyệt không hỗ trợ định vị.'); return; }
  btn.disabled = true;
  setStatus('Đang lấy vị trí của bạn…');
  navigator.geolocation.getCurrentPosition(
    (pos) => { btn.disabled = false; fetchNearby(pos.coords.latitude, pos.coords.longitude); },
    (err) => { btn.disabled = false; setStatus('Không lấy được vị trí: ' + err.message); },
    { enableHighAccuracy: true, timeout: 10000 }
  );
});
</script>
</body>
</html>
"""
