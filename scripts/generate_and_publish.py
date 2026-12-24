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
REPOS_DIR = ROOT / "repos"

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
BLOGGER_BLOG_ID = os.environ["BLOGGER_BLOG_ID"]
GOOGLE_CLIENT_ID = os.environ["GOOGLE_CLIENT_ID"]
GOOGLE_CLIENT_SECRET = os.environ["GOOGLE_CLIENT_SECRET"]
GOOGLE_REFRESH_TOKEN = os.environ["GOOGLE_REFRESH_TOKEN"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3-flash-preview")
IS_DRAFT = os.environ.get("BLOGGER_IS_DRAFT", "true").lower() == "true"

DESK_STYLE = {
    "post1_wire_desk": ("WIRE DESK", "#B91C1C", "#7F1D1D"),
    "post2_deep_dive": ("DEEP DIVE", "#1D4ED8", "#1E3A8A"),
    "post3_intel_memo": ("INTEL MEMO", "#0F766E", "#134E4A"),
    "post4_policing_intel": ("POLICING INTEL", "#4338CA", "#312E81"),
    "post5_football_tally": ("FOOTBALL TALLY", "#047857", "#064E3B"),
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
    "post4_policing_intel": (
        "LANE LOCK (POLICING INTEL GATEKEEPER): Cover ONLY law enforcement operations, convictions, "
        "recoveries, CRU accountability, and preventive police directives from B4. Link to "
        "policingintel.diplomantimes.com."
    ),
    "post5_football_tally": (
        "LANE LOCK (FOOTBALL TALLY GATEKEEPER): Main domain (diplomantimes.com) publishes the "
        "MACRO league index — cumulative and average DFT, STD, and Weak Points across the 8-league "
        "slate, split-table counts, and confederation comparisons. Do NOT write club-vs-same-club "
        "comparisons. Attribute individual club spotlights to footballtally.diplomantimes.com."
    ),
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def parse_js_or_json_object(raw_text: str) -> dict:
    stripped = raw_text.strip()
    if stripped.startswith("{"):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass
    match = re.search(r"=\s*(\{[\s\S]*\})\s*;\s*(?:export\b|$)", raw_text)
    if match:
        return json.loads(match.group(1))
    start = raw_text.find("{")
    if start != -1:
        depth = 0
        for i in range(start, len(raw_text)):
            if raw_text[i] == "{":
                depth += 1
            elif raw_text[i] == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(raw_text[start : i + 1])
    raise ValueError("Could not parse JSON object from payload file.")


def parse_gemini_json(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def resolve_monthly_master(repo_dir: Path, now_utc: dt.datetime) -> Path | None:
    month_slug = now_utc.strftime("%b%Y").lower()
    candidate = repo_dir / month_slug / "master-data.json"
    if candidate.exists():
        return candidate
    matches = sorted(repo_dir.glob("*/master-data.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def load_governance_payload(now_utc: dt.datetime) -> str:
    gov_repo = REPOS_DIR / "governance"
    master_path = resolve_monthly_master(gov_repo, now_utc)
    if master_path:
        print(f"Loaded governance payload from: {master_path}")
        raw = master_path.read_text(encoding="utf-8")
        try:
            bundle = parse_js_or_json_object(raw)
            if "jurisdictions" in bundle:
                slim = {
                    k: bundle[k]
                    for k in (
                        "date", "isoWeek", "displayDate", "formattedDate",
                        "metadata", "reportTitles", "macroAnalysis", "corridorGroups",
                    )
                    if k in bundle
                }
                slim["activeJurisdictions"] = [j for j in bundle["jurisdictions"] if j.get("isActive")]
                return json.dumps(slim, indent=2, ensure_ascii=False)
        except Exception as exc:
            print(f"Governance JS/JSON slimming fallback ({exc}); passing raw text.")
        return raw

    fallback = DATA_DIR / "latest_payload.json"
    if fallback.exists():
        print(f"Using local fallback governance payload: {fallback}")
        return fallback.read_text(encoding="utf-8")
    raise FileNotFoundError("No governance payload found in repos/governance or data/latest_payload.json.")


def load_policing_payload(now_utc: dt.datetime) -> str | None:
    pol_repo = REPOS_DIR / "policing"
    master_path = resolve_monthly_master(pol_repo, now_utc)
    if not master_path:
        print("Policing Intel payload not found; skipping post4_policing_intel.")
        return None
    print(f"Loaded policing intel payload from: {master_path}")
    data = parse_js_or_json_object(master_path.read_text(encoding="utf-8"))
    rows = data.get("globalCodeData_B4", [])
    if not rows:
        return None

    max_day = max((r.get("dayNumber", 0) for r in rows), default=0)
    today_rows = [r for r in rows if r.get("dayNumber") == max_day]
    active_rows = [
        r for r in today_rows
        if r.get("iccsCategory") != "No Relevant Category"
        or r.get("clearanceStatus") != "PROACTIVE_CONTAINMENT"
    ]
    if not active_rows:
        print(f"No active (non-baseline) Policing Intel entries for dayNumber={max_day}; skipping post4_policing_intel.")
        return None

    active_rows.sort(key=lambda r: r.get("rankingNumber", 999))
    slim = {
        "activeMonth": data.get("activeMonth"),
        "dayNumber": max_day,
        "displayDate": active_rows[0].get("displayDate"),
        "activeEntriesCount": len(active_rows),
        "activeEntries": active_rows,
    }
    return json.dumps(slim, indent=2, ensure_ascii=False)


def _extract_queue_reports(queue_path: Path) -> list[dict]:
    if not queue_path.exists():
        return []
    raw = load_json(queue_path)
    if isinstance(raw, list):
        return [r for r in raw if isinstance(r, dict)]
    if isinstance(raw, dict):
        reports = raw.get("newsReports") or raw.get("items") or []
        return [r for r in reports if isinstance(r, dict)]
    return []


def load_football_payload() -> str | None:
    fb_root = REPOS_DIR / "football"
    fb_dir = fb_root / "state" / "footballtally"
    summary_path = fb_dir / "daily_metrics_summary.json"
    selection_path = fb_dir / "latest_selection.json"

    queue_candidates = [
        fb_root / "state" / "news-queue.json",
        fb_root / "news-queue.json",
        fb_dir / "news-queue.json",
    ]
    sub_queue_candidates = [
        fb_root / "state" / "subdomain-queue.json",
        fb_root / "subdomain-queue.json",
        fb_dir / "subdomain-queue.json",
    ]

    main_queue = next((_extract_queue_reports(p) for p in queue_candidates if p.exists()), [])
    sub_queue = next((_extract_queue_reports(p) for p in sub_queue_candidates if p.exists()), [])

    if not summary_path.exists() and not selection_path.exists() and not main_queue:
        print("Football Tally payload not found; skipping post5_football_tally.")
        return None

    payload: dict = {}
    if selection_path.exists():
        payload["selection"] = load_json(selection_path)
    if summary_path.exists():
        summary = load_json(summary_path)
        payload["summary"] = {
            k: summary[k]
            for k in (
                "run_date_utc", "effective_data_date", "latest_match_date_utc",
                "hasNewMatchOutcomes", "isQuietWeekdayRotation", "tracked_league_count",
                "active_league_count", "active_league_codes",
                "active_league_code", "active_league_name", "macro_aggregates",
                "next_fixture_date_utc", "top_primary_entity", "top_primary_score",
                "top_weak_points_club", "maxWeakPoints", "lowest_weak_points_club",
                "minWeakPoints", "hasWeakPointsDivergence", "active_league_standings",
                "leagues",
            )
            if k in summary
        }
        payload["upcomingFixturesSample"] = (summary.get("next_fixtures") or [])[:6]

    if main_queue:
        payload["queuedMainBrief"] = main_queue[0]
    if sub_queue:
        payload["queuedSubdomainBrief"] = {
            k: v for k, v in sub_queue[0].items() if k != "table_html"
        }

    print(f"Loaded Football Tally payload from: {fb_dir} (queued={len(main_queue)}, sub_queued={len(sub_queue)})")
    return json.dumps(payload, indent=2, ensure_ascii=False)


def has_risk_signals(payload_text: str) -> bool:
    lowered = payload_text.lower()
    return any(re.search(rf"\b{re.escape(kw)}", lowered) for kw in RISK_KEYWORDS)


def normalize_jurisdiction(name: str) -> str:
    cleaned = (name or "").strip()
    if cleaned in ("FCT", "Federal Capital Territory", "Abuja", "FCT Abuja"):
        return "FCT Abuja"
    if cleaned.endswith(" State"):
        cleaned = cleaned[:-6].strip()
    return cleaned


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


def generate_banner_png(post_key: str, title: str, date_str: str, date_slug: str) -> str:
    label, accent, accent_dark = DESK_STYLE.get(
        post_key, ("DIPLOMAN TIMES", "#334155", "#1E293B")
    )
    out_dir = ROOT / "assets" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{date_slug}-{post_key}.png"
    out_path = out_dir / filename

    clean_title = " ".join((title or "").split())
    font_size = 52
    base_line_gap = 66
    start_y = 220
    max_lines = max(3, int((510 - 24 - start_y) // base_line_gap) + 1)

    lines = textwrap.wrap(clean_title, width=32)
    if len(lines) > max_lines:
        lines = textwrap.wrap(clean_title, width=38)
    if len(lines) > max_lines:
        lines = textwrap.wrap(clean_title, width=42)

    line_gap = base_line_gap
    if len(lines) > 4:
        line_gap = max(54, int((510 - 24 - start_y) / max(1, len(lines) - 1)))

    tspans = "".join(
        f'<tspan x="64" dy="{0 if i == 0 else line_gap}">{html.escape(line)}</tspan>'
        for i, line in enumerate(lines)
    )

    badge_w = max(230, len(label) * 19 + 48)
    badge_cx = 64 + badge_w / 2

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
  <rect x="64" y="64" width="{badge_w}" height="52" rx="6" fill="{accent}"/>
  <text x="{badge_cx}" y="99" text-anchor="middle" font-family="DejaVu Sans, Arial, sans-serif" font-size="24" font-weight="bold" fill="#FFFFFF" letter-spacing="2">{html.escape(label)}</text>
  <text x="64" y="{start_y}" font-family="DejaVu Sans, Arial, sans-serif" font-size="{font_size}" font-weight="bold" fill="#F8FAFC">{tspans}</text>
  <line x1="64" y1="510" x2="1136" y2="510" stroke="#334155" stroke-width="2"/>
  <text x="64" y="556" font-family="DejaVu Sans, Arial, sans-serif" font-size="24" fill="#94A3B8" letter-spacing="1.5">DIPLOMAN TIMES  |  {html.escape(date_str)}</text>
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
    skip = ("tts", "image", "embedding", "vision", "audio", "lyria", "nano-banana", "omni")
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

class QuotaExhaustedError(RuntimeError):
    pass

def call_gemini(prompt: str) -> dict:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
    }
    candidates = list(dict.fromkeys([MODEL, "gemini-3-flash-preview", "gemini-flash-lite-latest"]))
    last_error = None
    saw_429 = False
    total_attempts = 0

    for model_name in candidates:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        for attempt in range(2):
            try:
                resp = requests.post(url, json=payload, timeout=120)
            except requests.exceptions.RequestException as exc:
                last_error = f"{model_name} -> {type(exc).__name__}: {exc}"
                time.sleep(2 ** attempt)
                continue

            if resp.status_code == 404:
                last_error = f"{model_name} -> 404: {resp.text[:200]}"
                break  # don't retry missing models

            if resp.status_code == 429:
                saw_429 = True
                total_attempts += 1
                last_error = f"{model_name} -> 429: {resp.text[:200]}"
                if attempt == 0:
                    time.sleep(15)
                continue

            if resp.status_code in (500, 502, 503, 504):
                last_error = f"{model_name} -> {resp.status_code}: {resp.text[:200]}"
                if attempt == 0:
                    time.sleep(3)
                continue

            resp.raise_for_status()
            raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return parse_gemini_json(raw_text)

    if saw_429 and total_attempts >= len(candidates):
        raise QuotaExhaustedError(f"All Gemini models hit 429 quota. Last error: {last_error}")
    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


def publish_to_blogger(
    title: str, html_content: str, labels: list[str], published_utc: str, access_token: str
):
    draft_flag = "true" if IS_DRAFT else "false"
    url = (
        "https://www.googleapis.com/blogger/v3/blogs/"
        f"{BLOGGER_BLOG_ID}/posts/?isDraft={draft_flag}"
    )
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "kind": "blogger#post",
        "title": title,
        "content": html_content,
        "labels": labels,
    }
    if not IS_DRAFT:
        body["published"] = published_utc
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
    if not isinstance(history, dict) or not isinstance(history.get("entries"), list):
        history = {"entries": []}

    governance_payload = load_governance_payload(now_utc)
    policing_payload = load_policing_payload(now_utc)
    football_payload = load_football_payload()

    access_token = get_blogger_access_token()

    rotation_modulo = max(1, int(rules.get("rotationModulo", 1)))
    style_key = str(day_number % rotation_modulo)
    lede_styles = rules.get("ledeStyles", {})
    lede_instruction = lede_styles.get(style_key, {}).get("instruction", "")

    recent_days = int(rules.get("constraints", {}).get("avoidRecentLeadStatesDays", 3))
    forbidden = {
        normalize_jurisdiction(entry["leadState"])
        for entry in history["entries"][-(recent_days * 3) :]
        if entry.get("leadState")
    }

    risk_present = has_risk_signals(governance_payload)
    fb_articles = []
    linkedin_posts = []
    used_angles = []
    claimed_states = set()
    failed_desks = []
    published_count = 0

    desk_jobs = [
        ("post1_wire_desk", governance_payload),
        ("post2_deep_dive", governance_payload),
        ("post3_intel_memo", governance_payload if risk_present else None),
        ("post4_policing_intel", policing_payload),
        ("post5_football_tally", football_payload),
    ]

    for key, desk_payload in desk_jobs:
        if not desk_payload:
            print(f"Skipping {key}: no qualifying payload available.")
            continue

        template = (PROMPTS_DIR / f"{key}.md").read_text(encoding="utf-8")
        is_gov_lane = key in ("post1_wire_desk", "post2_deep_dive", "post3_intel_memo")

        anti_overlap = DESK_GUARDRAILS.get(key, "")
        if is_gov_lane:
            excluded_list = ", ".join(sorted(claimed_states)) or "None"
            anti_overlap += (
                f"\nPrior desks today already covered: {', '.join(used_angles) or 'None'}.\n"
                f"EXCLUDED_STATES (already used by prior desks today—do NOT cite or feature): {excluded_list}.\n"
                "Do NOT reuse their lead framing, headlines, or state-by-state lists."
            )

        base_prompt = (
            template.replace("{{FORMATTED_DATE}}", formatted_date)
            .replace("{{ISO_WEEK}}", iso_week)
            .replace("{{LEDE_STYLE_INSTRUCTION}}", lede_instruction)
            .replace("{{FORBIDDEN_STATES}}", ", ".join(sorted(forbidden)) or "None")
            .replace("{{DATA_PAYLOAD}}", desk_payload)
            + f"\n\n{anti_overlap}"
        )

        try:
            article = call_gemini(base_prompt)
            if is_gov_lane:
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
        except QuotaExhaustedError as exc:
            print(f"Quota exhausted on {key}; recording partial run: {exc}")
            failed_desks.append((key, "429_quota"))
            if key in ("post4_policing_intel", "post5_football_tally"):
                continue
            break

        title = (article.get("title") or "").strip()
        body_html = (article.get("html") or "").strip()
        if not title or not body_html:
            print(f"Skipping {key}: Gemini returned missing title or html.")
            failed_desks.append((key, "empty_output"))
            continue

        labels = list(label_cfg[key]["baseLabels"]) + [iso_week]

        banner_url = generate_banner_png(key, title, formatted_date, date_slug)
        banner_html = (
            f'<div style="margin-bottom:20px;">'
            f'<img src="{banner_url}" alt="{html.escape(title, quote=True)}" '
            f'style="width:100%;height:auto;border-radius:8px;display:block;" />'
            f'</div>\n'
        )
        if "<!--more-->" not in body_html:
            if "</p>" in body_html:
                body_html = body_html.replace("</p>", "</p>\n<!--more-->\n", 1)
            else:
                body_html = "<!--more-->\n" + body_html
        final_html = banner_html + body_html

        result = publish_to_blogger(title, final_html, labels, published_utc, access_token)
        published_count += 1

        if is_gov_lane:
            desk_states = extract_states(f"{title} {body_html}")
            if article.get("leadState"):
                desk_states.add(normalize_jurisdiction(article["leadState"]))
            claimed_states.update(desk_states)

        used_angles.append(f"{key} ({article.get('leadState', 'n/a')}: {title})")

        fb_article = (article.get("fb_article") or "").strip()
        if fb_article:
            fb_articles.append(f"=== {key.upper()} | {title} ===\n{fb_article}\n")

        linkedin_post = (article.get("linkedin_post") or "").strip()
        if linkedin_post:
            linkedin_posts.append(f"=== {key.upper()} | {title} ===\n{linkedin_post}\n")

        if article.get("leadState") and is_gov_lane:
            normalized_lead = normalize_jurisdiction(article["leadState"])
            forbidden.add(normalized_lead)
            history["entries"].append(
                {
                    "date": date_slug,
                    "postType": key,
                    "leadState": normalized_lead,
                    "theme": article.get("theme", ""),
                    "bloggerPostId": result.get("id"),
                }
            )
        print(f"Published ({'DRAFT' if IS_DRAFT else 'LIVE'}) {key}: {title}")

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

    if failed_desks:
        summary_line = "MISSING_DESKS: " + ", ".join(f"{k}:{reason}" for k, reason in failed_desks)
        print(summary_line)
        step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if step_summary:
            with open(step_summary, "a", encoding="utf-8") as fh:
                fh.write(f"\n### Partial Run Notice\n- {summary_line}\n- Published count: {published_count}\n")

    if published_count == 0:
        raise RuntimeError("No posts were published during this run.")


if __name__ == "__main__":
    main()
