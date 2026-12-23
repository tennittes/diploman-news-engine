import datetime as dt
import html
import json
import os
from pathlib import Path
import re
import textwrap
import time
import cairosvg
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
    "post1_wire_desk": ("WIRE DESK", "#B91C1C", "#7F1D1D"),     # Crimson
    "post2_deep_dive": ("DEEP DIVE", "#1D4ED8", "#1E3A8A"),     # Royal Blue
    "post3_intel_memo": ("INTEL MEMO", "#0F766E", "#134E4A"),   # Teal
}
REPO_RAW_BASE = "https://raw.githubusercontent.com/tennittes/diploman-news-engine/main"

NIGERIAN_JURISDICTIONS = (
    "Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue",
    "Borno", "Cross River", "Delta", "Ebonyi", "Edo", "Ekiti", "Enugu",
    "FCT", "Federal Capital Territory", "Abuja", "Gombe", "Imo", "Jigawa",
    "Kaduna", "Kano", "Katsina", "Kebbi", "Kogi", "Kwara", "Lagos",
    "Nasarawa", "Niger", "Ogun", "Ondo", "Osun", "Oyo", "Plateau",
    "Rivers", "Sokoto", "Taraba", "Yobe", "Zamfara",
)

RISK_KEYWORDS = (
    "security", "kidnap", "abduct", "bandit", "insurg", "attack", "clash",
    "fire", "flood", "collapse", "accident", "crash", "rescue", "casualt",
    "fatal", "displac", "humanitarian", "food crisis", "famine", "outbreak",
    "epidemic", "cholera", "screening", "emergency", "hazard", "curfew",
    "protest", "unrest", "evacuat", "alert", "migrant", "influx",
)

FISCAL_LEAK_TERMS = (
    "appropriation", "budget", "trillion", "capital expenditure",
    "fiscal", "commissioning", "inauguration", "handover",
)

DESK_GUARDRAILS = {
    "post1_wire_desk": (
        "LANE LOCK (WIRE DESK): Focus on the single biggest breaking governance, fiscal, or "
        "infrastructure shift. Do NOT include a state-by-state digest list (<ul>) or repeat "
        "security/hazard incident roundups."
    ),
    "post2_deep_dive": (
        "LANE LOCK (DEEP DIVE): Write a flowing comparative essay around ONE structural or "
        "execution mechanism. Do NOT list states sequentially or mirror Post 1's breaking lede."
    ),
    "post3_intel_memo": (
        "LANE LOCK (RISK & HUMANITARIAN DESK): Cover ONLY physical security, hazards, emergencies, "
        "public health, or humanitarian conditions. Do NOT cover budgets, appropriations, fiscal "
        "cycles, routine facility handovers, or state-by-state <h3> roll calls; group by corridor "
        "or risk theme in prose."
    ),
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def has_risk_signals(payload_text: str) -> bool:
    lowered = payload_text.lower()
    return any(re.search(rf"\b{re.escape(kw)}", lowered) for kw in RISK_KEYWORDS)


def normalize_jurisdiction(name: str) -> str:
    if name in ("FCT", "Federal Capital Territory", "Abuja"):
        return "FCT Abuja"
    return name


def extract_states(text: str) -> set[str]:
    found = set()
    for jur in NIGERIAN_JURISDICTIONS:
        if re.search(rf"\b{re.escape(jur)}\b", text or ""):
            found.add(normalize_jurisdiction(jur))
    return found


def check_desk_leakage(post_key: str, article: dict, claimed_states: set[str]) -> list[str]:
    issues = []
    combined_text = f"{article.get('title', '')} {article.get('html', '')} {article.get('fb_article', '')}"
    mentioned = extract_states(combined_text)
    overlap = sorted(mentioned & claimed_states)

    if post_key in ("post1_wire_desk", "post2_deep_dive") and overlap:
        issues.append(f"state overlap with prior desk(s): {', '.join(overlap)}")

    if post_key == "post3_intel_memo":
        lowered = combined_text.lower()
        fiscal_hits = [t for t in FISCAL_LEAK_TERMS if re.search(rf"\b{re.escape(t)}\b", lowered)]
        if fiscal_hits:
            issues.append(f"fiscal/governance leakage in Intel Memo: {', '.join(fiscal_hits)}")
        if overlap:
            issues.append(f"state overlap with prior desk(s): {', '.join(overlap)}")

    return issues


def compute_square_safe_layout(title: str) -> tuple[int, int, int, list[str]]:
    """
    Fits headline text inside the centered 630x630 square safe zone of a 1200x630 banner
    (safe X: 312..888, width ~576px; safe Y: ~152..486).
    """
    clean_title = " ".join((title or "").split())
    tlen = len(clean_title)
    if tlen <= 52:
        font_size, wrap_w, line_gap = 44, 24, 54
    elif tlen <= 82:
        font_size, wrap_w, line_gap = 38, 28, 47
    elif tlen <= 115:
        font_size, wrap_w, line_gap = 33, 32, 41
    else:
        font_size, wrap_w, line_gap = 29, 36, 36

    lines = textwrap.wrap(clean_title, width=wrap_w) or [clean_title]
    max_block_h = 310
    while len(lines) * line_gap > max_block_h and font_size > 23:
        font_size -= 2
        line_gap = max(28, int(round(font_size * 1.24)))
        wrap_w = min(44, wrap_w + 3)
        lines = textwrap.wrap(clean_title, width=wrap_w) or [clean_title]

    block_h = len(lines) * line_gap
    # Center vertically inside the 630px square while staying below badge (y<=144) and above divider (y=510).
    safe_top = 154
    safe_bottom = 492
    centered_y = int(round(315 - block_h / 2 + font_size * 0.32))
    start_y = max(safe_top, min(safe_bottom - block_h, centered_y))
    return font_size, line_gap, start_y, lines


def generate_banner_png(post_key: str, title: str, date_str: str, date_slug: str) -> str:
    label, accent, accent_dark = DESK_STYLE.get(
        post_key, ("DIPLOMAN TIMES", "#334155", "#1E293B")
    )
    out_dir = ROOT / "assets" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{date_slug}-{post_key}.png"
    out_path = out_dir / filename

    font_size, line_gap, start_y, lines = compute_square_safe_layout(title)
    tspans = "".join(
        f'<tspan x="312" dy="{0 if i == 0 else line_gap}">{html.escape(line)}</tspan>'
        for i, line in enumerate(lines)
    )

    # Square-safe crop guide: x=285..915 (width 630). Badge sits at top of the square safe zone.
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0F172A"/>
      <stop offset="100%" stop-color="#1E293B"/>
    </linearGradient>
    <linearGradient id="bar" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{accent}"/>
      <stop offset="100%" stop-color="{accent_dark}"/>
    </linearGradient>
  </defs>
  <rect width="1200" height="630" fill="url(#bg)"/>
  <rect width="20" height="630" fill="url(#bar)"/>
  <rect x="312" y="56" width="218" height="46" rx="6" fill="{accent}"/>
  <text x="421" y="87" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="21" font-weight="bold" fill="#FFFFFF" letter-spacing="2">{label}</text>
  <text x="312" y="{start_y}" font-family="DejaVu Sans, Arial, sans-serif" font-size="{font_size}" font-weight="bold" fill="#F8FAFC">{tspans}</text>
  <line x1="285" y1="514" x2="915" y2="514" stroke="#334155" stroke-width="2"/>
  <text x="600" y="558" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="22" fill="#94A3B8" letter-spacing="1.5">DIPLOMAN TIMES  |  {html.escape(date_str)}</text>
</svg>"""

    cairosvg.svg2png(
        bytestring=svg.encode("utf-8"),
        write_to=str(out_path),
        output_width=1200,
        output_height=630,
    )
    return f"{REPO_RAW_BASE}/assets/generated/{filename}"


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
                print(
                    f"Gemini {model_name} network error/timeout ({type(exc).__name__}), retrying/falling back..."
                )
                time.sleep(3)
                continue

            if resp.status_code in (404, 429, 500, 502, 503, 504):
                last_error = f"{model_name} -> {resp.status_code}: {resp.text[:200]}"
                print(
                    f"Gemini {model_name} returned {resp.status_code}, retrying/falling back..."
                )
                time.sleep(3)
                continue
            resp.raise_for_status()
            raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            print(f"Success using model: {model_name}")
            return json.loads(raw_text)
    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def publish_to_blogger(
    title: str, html_content: str, labels: list[str], published_utc: str, access_token: str
):
    url = f"https://www.googleapis.com/blogger/v3/blogs/{BLOGGER_BLOG_ID}/posts/?isDraft={'true' if IS_DRAFT else 'false'}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "kind": "blogger#post",
        "title": title,
        "content": html_content,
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
    date_slug = now_utc.strftime("%Y-%m-%d")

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

    risk_present = has_risk_signals(data_payload)
    fb_articles = []
    linkedin_posts = []
    used_angles = []
    claimed_states = set()
    post_keys = ["post1_wire_desk", "post2_deep_dive", "post3_intel_memo"]

    for key in post_keys:
        if key == "post3_intel_memo" and not risk_present:
            print("Skipping post3_intel_memo: no security/hazard/humanitarian signals in payload.")
            continue

        template = (PROMPTS_DIR / f"{key}.md").read_text(encoding="utf-8")
        excluded_list = ", ".join(sorted(claimed_states)) or "None"
        anti_overlap = (
            f"{DESK_GUARDRAILS.get(key, '')}\n"
            f"Prior desks today already covered: {', '.join(used_angles) or 'None'}.\n"
            f"EXCLUDED_STATES (already used by prior desks today—do NOT cite or feature): {excluded_list}.\n"
            "Do NOT reuse their lead framing, headlines, or state-by-state lists."
        )
        base_prompt = (
            template.replace("{{FORMATTED_DATE}}", formatted_date)
            .replace("{{ISO_WEEK}}", iso_week)
            .replace("{{LEDE_STYLE_INSTRUCTION}}", lede_instruction)
            .replace("{{FORBIDDEN_STATES}}", ", ".join(sorted(forbidden)) or "None")
            .replace("{{DATA_PAYLOAD}}", data_payload)
            + f"\n\n{anti_overlap}"
        )

        article = call_gemini(base_prompt)
        issues = check_desk_leakage(key, article, claimed_states)
        if issues:
            print(f"Leakage detected for {key} ({'; '.join(issues)}); retrying once with strict lock...")
            retry_prompt = (
                base_prompt
                + "\n\nSTRICT RETRY CORRECTION: Your previous draft failed lane isolation: "
                + "; ".join(issues)
                + ". Rewrite completely using only non-excluded jurisdictions and strictly inside this desk's lane."
            )
            article = call_gemini(retry_prompt)

        labels = label_cfg[key]["baseLabels"] + [iso_week]

        banner_url = generate_banner_png(key, article["title"], formatted_date, date_slug)
        banner_html = (
            f'<div style="margin-bottom:20px;">'
            f'<img src="{banner_url}" alt="{html.escape(article["title"], quote=True)}" '
            f'style="width:100%;height:auto;border-radius:8px;display:block;" />'
            f'</div>\n'
        )
        body_html = article["html"]
        if "<!--more-->" not in body_html:
            if "</p>" in body_html:
                body_html = body_html.replace("</p>", "</p>\n<!--more-->\n", 1)
            else:
                body_html = "<!--more-->\n" + body_html
        final_html = banner_html + body_html

        result = publish_to_blogger(
            article["title"], final_html, labels, published_utc, access_token
        )

        desk_states = extract_states(
            f"{article.get('title', '')} {article.get('html', '')}"
        )
        if article.get("leadState"):
            desk_states.add(normalize_jurisdiction(article["leadState"]))
        claimed_states.update(desk_states)

        used_angles.append(f"{key} ({article.get('leadState', 'n/a')}: {article['title']})")

        fb_article = (article.get("fb_article") or "").strip()
        if fb_article:
            fb_articles.append(
                f"=== {key.upper()} | {article['title']} ===\n"
                f"{fb_article}\n"
            )

        linkedin_post = (article.get("linkedin_post") or "").strip()
        if linkedin_post:
            linkedin_posts.append(
                f"=== {key.upper()} | {article['title']} ===\n"
                f"{linkedin_post}\n"
            )

        if article.get("leadState"):
            forbidden.add(article["leadState"])
            history["entries"].append(
                {
                    "date": date_slug,
                    "postType": key,
                    "leadState": article["leadState"],
                    "theme": article.get("theme", ""),
                    "bloggerPostId": result.get("id"),
                }
            )
        print(f"Published ({'DRAFT' if IS_DRAFT else 'LIVE'}) {key}: {article['title']}")

    history["entries"] = history["entries"][-21:]
    save_json(DATA_DIR / "history.json", history)

    if fb_articles:
        fb_path = DATA_DIR / "latest_fb_articles.txt"
        fb_path.write_text(
            f"DIPLOMAN TIMES / SOCIO MEMO — FACEBOOK STANDALONE ARTICLES — {formatted_date}\n\n"
            + "\n".join(fb_articles),
            encoding="utf-8",
        )
        print(f"Saved {len(fb_articles)} Facebook article(s) to {fb_path}")

    if linkedin_posts:
        li_path = DATA_DIR / "latest_linkedin_posts.txt"
        li_path.write_text(
            f"DIPLOMAN TIMES — LINKEDIN POSTS — {formatted_date}\n\n"
            + "\n".join(linkedin_posts),
            encoding="utf-8",
        )
        print(f"Saved {len(linkedin_posts)} LinkedIn post(s) to {li_path}")


if __name__ == "__main__":
    main()
