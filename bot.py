import discord
from discord.ext import tasks
import os
import io
import math
import aiohttp
from datetime import datetime
from zoneinfo import ZoneInfo
from PIL import Image
from dotenv import load_dotenv
from scraper import get_new_posts, ACCOUNTS

load_dotenv()

TOKEN = os.getenv('DISCORD_TOKEN')
CHANNEL_ID = int(os.getenv('CHANNEL_ID'))
POLL_INTERVAL = int(os.environ['POLL_INTERVAL'])

IMAGE_MAX_WIDTH = 400

POLL_START_HOUR = 7
POLL_END_HOUR = 0

TIMEZONE = ZoneInfo("America/New_York")

def now_est() -> datetime:
    return datetime.now(TIMEZONE)

def is_polling_hours() -> bool:
    hour = now_est().hour
    if POLL_START_HOUR == POLL_END_HOUR:
        return True
    if POLL_START_HOUR < POLL_END_HOUR:
        return POLL_START_HOUR <= hour < POLL_END_HOUR
    return hour >= POLL_START_HOUR or hour < POLL_END_HOUR

DAY_ABBREVIATIONS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']

def is_active_day(days) -> bool:
    if not days:
        return True
    today = DAY_ABBREVIATIONS[now_est().weekday()]
    return today in days

VIDEO_API_URLS = [
    "https://api.fxtwitter.com/{username}/status/{post_id}",
    "https://api.vxtwitter.com/{username}/status/{post_id}",
]
 
def extract_mp4_url(data: dict) -> str | None:
    candidates = []
    videos = ((data.get("tweet") or {}).get("media") or {}).get("videos") or []
    candidates += [v.get("url") for v in videos]
    candidates += [
        m.get("url")
        for m in data.get("media_extended") or []
        if m.get("type") in ("video", "gif")
    ]
    candidates += data.get("mediaURLs") or []
    for url in candidates:
        if url and "video.twimg.com" in url and ".mp4" in url:
            return url
    return None
 
async def get_direct_video_url(username: str, post_id: str) -> str | None:
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        for template in VIDEO_API_URLS:
            url = template.format(username=username, post_id=post_id)
            try:
                async with session.get(url, headers={"User-Agent": "Mozilla/5.0"}) as resp:
                    if resp.status != 200:
                        print(f"{url} returned status {resp.status}")
                        continue
                    data = await resp.json(content_type=None)
                video_url = extract_mp4_url(data)
            except Exception as e:
                print(f"Failed to fetch video url from {url}: {e}")
                continue
 
            if video_url:
                return video_url
            print(f"No mp4 url found in response from {url}; response keys: {list(data.keys())}")
    return None

intents = discord.Intents.default()
intents.members = True
intents.messages = True
intents.message_content = True
bot = discord.Client(intents=intents)

@bot.event
async def on_ready():
    print(f'Bot is online as {bot.user}')
    # await seed_seen_posts()
    poll_news.start()

async def seed_seen_posts():
    for account in ACCOUNTS:
        if not os.path.exists(account['seen_file']) or os.path.getsize(account['seen_file']) == 0:
            print(f"First run detected for {account['name']} — seeding seen posts without posting...")
            get_new_posts(account['rss_url'], account['seen_file'], account['name'], seed=True)
    print('Seeding done. Bot will now only post new tweets going forward.')

def resize_image(data: bytes) -> bytes:
    image = Image.open(io.BytesIO(data))
    if image.width <= IMAGE_MAX_WIDTH:
        return data
    ratio = IMAGE_MAX_WIDTH / image.width
    new_size = (IMAGE_MAX_WIDTH, round(image.height * ratio))
    resized = image.resize(new_size, Image.LANCZOS)
    output = io.BytesIO()
    resized.save(output, format=image.format or 'PNG')
    return output.getvalue()

async def download_images(urls: list[str]) -> list[discord.File]:
    files = []
    async with aiohttp.ClientSession() as session:
        for url in urls:
            try:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        data = resize_image(data)
                        filename = url.split('/')[-1].split('?')[0] or 'image.jpg'
                        files.append(discord.File(io.BytesIO(data), filename=filename))
            except Exception as e:
                print(f"Failed to download image {url}: {e}")
    return files

@tasks.loop(seconds=POLL_INTERVAL)
async def poll_news():
    if not is_polling_hours():
        return

    channel = bot.get_channel(CHANNEL_ID)
    if not channel:
        print('Channel not found!')
        return

    for account in ACCOUNTS:
        if not is_active_day(account.get('days')):
            continue

        posts = get_new_posts(account['rss_url'], account['seen_file'], account['name'])

        for post in posts:
            content = f"• {post['text']}"
            if post.get('video_url'):
                direct_url = await get_direct_video_url(post['username'], post['id'])
                content += f"\n[▻]({direct_url})"

            files = await download_images(post.get('images', []))
            await channel.send(content=content, files=files)

bot.run(TOKEN)