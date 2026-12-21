import base64
import datetime as dt
import io
import json
import os
from pathlib import Path
import textwrap
import time
from PIL import Image, ImageDraw, ImageFont
import requests

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
PROMPTS_DIR = ROOT / "prompts"
DATA_DIR = ROOT / "data"

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
BLOGGER_BLOG_ID = os.environ["BLOGGER_BLOG_ID"]
GOOGLE_CLIENT_ID = os.environ["GOOGLE_CLIENT_ID"]
GOOGLE_CLIENT_SECRET = os.environ["GOOGLE_CLIENT_SECRET"]
GOOGLE_REFRESH_TOKEN = os.environ["GOOGLE_REFRESH_TOKEN"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
IS_DRAFT = os.environ.get("BLOGGER_IS_DRAFT", "true").lower() == "true"

DESK_STYLE = {
    "post1_wire_desk": ("WIRE DESK", "#B91C1C"),      # Crimson
    "post2_deep_dive": ("DEEP DIVE", "#1D4ED8"),      # Royal Blue
    "post3_intel_memo": ("INTEL MEMO", "#0F766E"),    # Teal
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def generate_banner_data_uri(post_key: str, title: str, date_str: str) -> str:
    label, accent = DESK_STYLE.get(post_key, ("DIPLOMAN TIMES", "#1E293B"))
    w, h = 1200, 630
    img = Image.new("RGB", (w, h), "#0F172A")
    draw = ImageDraw.Draw(img)

    # Left accent bar & top badge
    draw.rectangle([0, 0, 24, h], fill=accent)
    draw.rectangle([64, 64, 340, 122], fill=accent)

    try:
        font_badge = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 54)
        font_meta = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
    except OSError:
        font_badge = font_title = font_meta = ImageFont.load_default()

    draw.text((84, 78), label, fill="#FFFFFF", font=font_badge)

    wrapped = textwrap.wrap(title, width=30)[:4]
    y = 175
    for line in wrapped:
        draw.text((64, y), line, fill="#F8FAFC", font=font_title)
        y += 70

    draw.line([(64, 520), (1136, 520)], fill="#334155", width=2)
    draw.text((64, 545), f"DIPLOMAN TIMES  |  {date_str}", fill="#94A3B8", font=font_meta)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def get_blogger_access_token() -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": GOOGLE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if not resp.ok:
        print("OAuth token error:", resp.status_code, resp.text)
    resp.raise_for_status()
    return resp.json()["access_token"]


def list_available_models() -> list[str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    skip = ("tts", "image", "embedding", "vision", "audio")
    preferred = ["gemini-3-flash-preview", "gemini-flash-lite-latest"]
    models = []
    for m in resp.json().get("models", []):
        if "generateContent" in m.get("supportedGenerationMethods", []):
            name = m["name"].replace("models/", "")
            if any(s in name for s in skip):
                continue
            if "flash" in name or "pro" in name:
                models.append(name)
    return preferred + [m for m in models if m not in preferred]


def call_gemini(prompt: str) -> dict:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
    }
    try:
        candidates = list_available_models() + [MODEL]
    except Exception:
        candidates = ["gemini-3-flash-preview", "gemini-flash-lite-latest", MODEL]

    last_error = None
    for model_name in dict.fromkeys(candidates):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        for attempt in range(2):
            try:
                resp = requests.post(url, json=payload, timeout=120)
            except requests.exceptions.RequestException as exc:
                last_error = f"{model_name} -> {type(exc).__name__}: {exc}"
                print(f"Gemini {model_name} network error/timeout ({type(exc).__name__}), retrying/falling back...")
                time.sleep(3)
                continue

            if resp.status_code in (404, 429, 500, 502, 503, 504):
                last_error = f"{model_name} -> {resp.status_code}: {resp.text[:200]}"
                print(f"Gemini {model_name} returned {resp.status_code}, retrying/falling back...")
                time.sleep(3)
                continue
            resp.raise_for_status()
            raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            print(f"Success using model: {model_name}")
            return json.loads(raw_text)
    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def publish_to_blogger(
    title: str, html: str, labels: list[str], published_utc: str, access_token: str
):
    url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOGGER_BLOG_ID}/posts/?isDraft={'true' if IS_DRAFT else 'false'}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "kind": "blogger#post",
        "title": title,
        "content": html,
        "labels": labels,
        "published": published_utc,
    }
    resp = requests.post(url, headers=headers, json=body, timeout=30)
    resp.raise_for_status()
    return resp.json()


def main():
    now_utc = dt.datetime.now(dt.timezone.utc)
    published_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    day_number = now_utc.day
    iso_week = f"{now_utc.isocalendar().year}-W{now_utc.isocalendar().week:02d}"
    formatted_date = now_utc.strftime("%B %d, %Y")

    rules = load_json(CONFIG_DIR / "rotation_rules.json")
    label_cfg = load_json(CONFIG_DIR / "blogger_labels.json")
    history = load_json(DATA_DIR / "history.json")
    payload_path = DATA_DIR / "latest_payload.json"
    data_payload = payload_path.read_text(encoding="utf-8")

    access_token = get_blogger_access_token()

    style_key = str(day_number % rules["rotationModulo"])
    lede_instruction = rules["ledeStyles"][style_key]["instruction"]

    recent_days = rules["constraints"]["avoidRecentLeadStatesDays"]
    forbidden = {
        entry["leadState"]
        for entry in history["entries"][-(recent_days * 3) :]
        if entry.get("leadState")
    }

    fb_teasers = []
    post_keys = ["post1_wire_desk", "post2_deep_dive", "post3_intel_memo"]
    for key in post_keys:
        template = (PROMPTS_DIR / f"{key}.md").read_text(encoding="utf-8")
        prompt = (
            template.replace("{{FORMATTED_DATE}}", formatted_date)
            .replace("{{ISO_WEEK}}", iso_week)
            .replace("{{LEDE_STYLE_INSTRUCTION}}", lede_instruction)
            .replace("{{FORBIDDEN_STATES}}", ", ".join(sorted(forbidden)) or "None")
            .replace("{{DATA_PAYLOAD}}", data_payload)
        )
        article = call_gemini(prompt)
        labels = label_cfg[key]["baseLabels"] + [iso_week]

        banner_src = generate_banner_data_uri(key, article["title"], formatted_date)
        banner_html = (
            f'<div style="margin-bottom:20px;">'
            f'<img src="{banner_src}" alt="{article["title"]}" '
            f'style="width:100%;height:auto;border-radius:8px;display:block;" />'
            f'</div>\n'
        )
        final_html = banner_html + article["html"]

        result = publish_to_blogger(
            article["title"], final_html, labels, published_utc, access_token
        )

        teaser = (article.get("fb_teaser") or "").strip()
        post_url = result.get("url", "")
        if teaser:
            fb_teasers.append(
                f"=== {key.upper()} | {article['title']} ===\n"
                f"{teaser}\n\n"
                f"Link (paste in first comment): {post_url}\n"
            )

        if article.get("leadState"):
            forbidden.add(article["leadState"])
            history["entries"].append(
                {
                    "date": now_utc.strftime("%Y-%m-%d"),
                    "postType": key,
                    "leadState": article["leadState"],
                    "theme": article.get("theme", ""),
                    "bloggerPostId": result.get("id"),
                }
            )
        print(f"Published ({'DRAFT' if IS_DRAFT else 'LIVE'}) {key}: {article['title']}")

    history["entries"] = history["entries"][-21:]
    save_json(DATA_DIR / "history.json", history)

    if fb_teasers:
        teaser_path = DATA_DIR / "latest_fb_teasers.txt"
        teaser_path.write_text(
            f"SOCIO MEMO FACEBOOK TEASERS — {formatted_date}\n\n" + "\n".join(fb_teasers),
            encoding="utf-8",
        )
        print(f"Saved {len(fb_teasers)} Facebook teaser(s) to {teaser_path}")


if __name__ == "__main__":
    main()
