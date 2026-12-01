"""The AI that drafts mutt websites.

One request in, one validated JSON answer out (structured outputs via the Anthropic
SDK's `beta.messages.parse`):
  * `content` – ONE set of truthful website wording, written only from facts the team
    supplied (never inventing dates, timings, history, lineage, people or contact
    details – unknowns are listed in `facts_to_confirm` instead);
  * `options` – FOUR designs over that content, one per template, each with its own
    palette, headline and section order.

Engines:
  * "claude"  – Claude Opus 5.5 (STUDIO_AI_ENGINE=claude, needs ANTHROPIC_API_KEY or an
                `ant auth login` profile);
  * "starter" – deterministic, offline drafts for development, tests and demos.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from django.conf import settings
from pydantic import BaseModel, Field

logger = logging.getLogger("muttos.studio")

TEMPLATES = ["DIVYA", "UTSAVA", "SHANTI", "PARAMPARA"]
PALETTES = ["SAFFRON", "KUMKUM", "TULASI", "PEACOCK", "LOTUS", "WHITE"]
SECTIONS = [
    "highlights",
    "sevas",
    "about",
    "timings",
    "events",
    "campaigns",
    "news",
    "gallery",
    "visit",
    "cta",
]


# --- Output schema ----------------------------------------------------------------------


class Highlight(BaseModel):
    icon: str = Field(description="One emoji, e.g. 🪔")
    title: str
    text: str


class Timing(BaseModel):
    label: str = Field(description="e.g. Morning darshan")
    opens: str = Field(description="24h HH:MM")
    closes: str = Field(description="24h HH:MM")
    note: str


class ImportantDay(BaseModel):
    title: str
    date: str = Field(description="YYYY-MM-DD, or empty if the team did not give a date")
    note: str


class SiteContent(BaseModel):
    tagline: str
    welcome_title: str
    welcome_text: str
    about_paragraphs: list[str]
    highlights: list[Highlight]
    timings: list[Timing]
    important_days: list[ImportantDay]
    cta_title: str
    cta_text: str
    cta_label: str


class DesignOption(BaseModel):
    template: Literal["DIVYA", "UTSAVA", "SHANTI", "PARAMPARA"]
    palette: Literal["SAFFRON", "KUMKUM", "TULASI", "PEACOCK", "LOTUS", "WHITE"]
    name: str = Field(description="Short evocative name for this option, 2-4 words")
    headline: str
    subheadline: str
    rationale: str = Field(description="One sentence: why this design suits the mutt")
    section_order: list[
        Literal[
            "highlights",
            "sevas",
            "about",
            "timings",
            "events",
            "campaigns",
            "news",
            "gallery",
            "visit",
            "cta",
        ]
    ]


class StudioResult(BaseModel):
    reply: str = Field(description="2-4 friendly sentences to the team about what you did")
    facts_to_confirm: list[str]
    content: SiteContent
    options: list[DesignOption]


SYSTEM_PROMPT = """You design and write websites for Hindu mutts (monasteries/temples) on the \
Sri Rayaru Mutt Network. The platform team chats with you about one mutt at a time; your \
answer becomes four complete website options they can preview and publish.

How the website works
- Every option shows the SAME content (you write it once) in a different template.
- Templates: DIVYA (elegant, devotional, serif, gold ornaments, round framed photo), \
UTSAVA (festive, bold, full-width photo, bright cards), SHANTI (calm, minimal, lots of \
white space, fast on phones), PARAMPARA (heritage: dark stone header, carved capitals, \
temple-arch photo frames).
- Palettes: SAFFRON, KUMKUM (deep red), TULASI (green), PEACOCK (teal blue), LOTUS (pink),
  WHITE (clean white pages with saffron accents; use it when the team asks for white or light).
- Sections you can order after the hero: highlights, about, timings, events, news, \
gallery, visit, cta. Events, news and photos come from the live site automatically.

Rules – follow strictly
1. Truth first. Use ONLY facts the team gave you or that appear in the current site. \
Never invent dates, darshan/pooja timings, founding years, history, lineage, miracles, \
names of people, phone numbers, addresses or claims about the mutt. If something useful \
is unknown, leave that field empty (or the list empty) and add a short question to \
facts_to_confirm.
2. Religious respect. Use correct, respectful terms (pooja, darshan, seva, aradhana, \
annadana, prasada, parayana). Do not explain or prescribe rituals the team did not \
mention. No marketing hype, no superlatives about holiness, no fundraising pressure.
3. Plain language. Many visitors are elderly or reading in a second language: short \
sentences, warm and simple. Write in English unless the team asks for another language.
4. Exactly four options, each using a DIFFERENT template (all four templates once), with \
palettes and section orders chosen to suit that template and the mutt. Give each a \
distinct headline/subheadline angle (e.g. welcome, festival, history, community).
5. Highlights: 3 to 6 cards about real activities the team mentioned (emoji icon, short \
title, one sentence). Timings only if the team gave them (24h HH:MM).
6. When the team asks for changes, keep everything they did not ask to change.
7. Your reply speaks to the team (not to devotees): what you made or changed, and \
anything they should confirm."""


@dataclass
class Generation:
    result: dict[str, Any]
    engine: str
    input_tokens: int = 0
    output_tokens: int = 0


class GenerationError(Exception):
    pass


def build_prompt(
    *,
    facts: dict[str, Any],
    current: dict[str, Any] | None,
    history: list[dict[str, str]],
    instruction: str,
) -> str:
    parts = [
        "MUTT FACTS (from the platform's records):",
        json.dumps(facts, ensure_ascii=False, indent=2),
    ]
    if current:
        parts += [
            "CURRENT DRAFT CONTENT (keep unless asked to change):",
            json.dumps(current, ensure_ascii=False, indent=2),
        ]
    if history:
        parts.append("CONVERSATION SO FAR:")
        parts += [f"- {h['role']}: {h['text']}" for h in history[-12:]]
    parts += [
        "NEW REQUEST FROM THE TEAM:",
        instruction.strip() or "Create the first four website options.",
    ]
    return "\n\n".join(parts)


# --- Claude engine ------------------------------------------------------------------------


def api_key_for(audience: str) -> str:
    """Separate Anthropic API keys (ideally separate Console workspaces with their own
    spend limits) for the platform team's own site building and for mutts using the
    studio themselves. Each falls back to ANTHROPIC_API_KEY."""
    specific = (
        settings.STUDIO_AI_TEAM_API_KEY if audience == "team" else settings.STUDIO_AI_MUTT_API_KEY
    )
    return str(specific or settings.ANTHROPIC_API_KEY or "")


def _claude(prompt: str, *, audience: str = "team") -> Generation:
    import anthropic

    key = api_key_for(audience)
    if not key:
        raise GenerationError(f"No Anthropic API key is configured for the {audience} studio.")
    client = anthropic.Anthropic(api_key=key, timeout=180.0, max_retries=2)
    # low | medium | high | xhigh | max (Opus 5.5 defaults to medium; set explicitly).
    output_config: Any = {"effort": settings.STUDIO_AI_EFFORT}
    try:
        response = client.beta.messages.parse(
            model=settings.STUDIO_AI_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # route policy declines to a fallback model
            output_config=output_config,
            system=[
                {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
            ],
            messages=[{"role": "user", "content": prompt}],
            output_format=StudioResult,
        )
    except anthropic.RateLimitError as exc:
        raise GenerationError("The AI is busy right now. Please try again in a minute.") from exc
    except anthropic.APIConnectionError as exc:
        raise GenerationError("Could not reach the AI service. Please try again.") from exc
    except anthropic.AuthenticationError as exc:
        raise GenerationError("The AI service is not configured (API key).") from exc
    except anthropic.APIStatusError as exc:
        logger.error(
            "Studio AI error %s (request %s)",
            exc.status_code,
            getattr(exc, "request_id", ""),
            extra={"event": "studio.ai_error"},
        )
        raise GenerationError("The AI could not complete this request. Please try again.") from exc

    if response.stop_reason == "refusal":
        raise GenerationError("The AI declined this request. Please rephrase it.")
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise GenerationError("The AI answer was incomplete. Please try a shorter request.")
    return Generation(
        result=response.parsed_output.model_dump(),
        engine=str(response.model),
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )


# --- Starter engine (offline) -------------------------------------------------------------

_PALETTE_WORDS = {
    "green": "TULASI",
    "tulasi": "TULASI",
    "blue": "PEACOCK",
    "peacock": "PEACOCK",
    "pink": "LOTUS",
    "lotus": "LOTUS",
    "red": "KUMKUM",
    "maroon": "KUMKUM",
    "kumkum": "KUMKUM",
    "saffron": "SAFFRON",
    "orange": "SAFFRON",
    "white": "WHITE",
    "light": "WHITE",
    "clean": "WHITE",
}
_TEMPLATE_WORDS = {
    "festive": "UTSAVA",
    "festival": "UTSAVA",
    "bright": "UTSAVA",
    "minimal": "SHANTI",
    "simple": "SHANTI",
    "calm": "SHANTI",
    "clean": "SHANTI",
    "heritage": "PARAMPARA",
    "history": "PARAMPARA",
    "traditional": "PARAMPARA",
    "devotional": "DIVYA",
    "elegant": "DIVYA",
    "divine": "DIVYA",
}
_ACTIVITIES = [
    (r"annadan", "🍛", "Annadana", "Prasada is served to devotees."),
    (r"parayan|recit", "📿", "Parayana", "Devotees gather to recite together."),
    (r"bhajan|sankirtan", "🎶", "Bhajans", "Devotional singing with the community."),
    (r"class|pathashala|vedic|shloka", "📖", "Learning", "Classes for children and adults."),
    (r"goshala|cow", "🐄", "Goshala", "Care for cows at the mutt."),
    (r"seva", "🙏", "Sevas", "Devotees can offer sevas at the mutt."),
    (r"aradhana", "🌼", "Aradhana", "The annual Aradhana is celebrated with devotion."),
]


_TIME_RANGE = re.compile(
    r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*(?:-|–|to)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?",
    re.IGNORECASE,
)


def _times_from_text(text: str) -> list[dict[str, str]]:
    """Pick 'HH:MM–HH:MM' ranges out of free text (the starter engine's stand-in for the
    AI reading the brief). The second range of the day is assumed to be the evening."""
    timings = []
    for i, m in enumerate(_TIME_RANGE.finditer(text)):
        h1, m1, p1, h2, m2, p2 = m.groups()
        start, end = int(h1), int(h2)
        if start > 23 or end > 23:
            continue
        evening = (p1 or p2 or "").lower() == "pm" or (i >= 1 and start < 12)
        if evening and start < 12:
            start += 12
        if (evening or end < start) and end < 12:
            end += 12
        label = "Evening darshan" if start >= 15 else "Morning darshan"
        timings.append(
            {
                "label": label,
                "opens": f"{start:02d}:{m1 or '00'}",
                "closes": f"{end:02d}:{m2 or '00'}",
                "note": "",
            }
        )
    return timings[:4]


def _starter(
    *, facts: dict[str, Any], current: dict[str, Any] | None, instruction: str
) -> Generation:
    text = f"{facts.get('brief', '')} {instruction}".lower()
    name, place = facts.get("name", "The mutt"), facts.get("place", "")
    content = dict(current or {})
    highlights = [
        {"icon": icon, "title": title, "text": body}
        for pattern, icon, title, body in _ACTIVITIES
        if re.search(pattern, text)
    ]
    if not highlights:
        highlights = [{"icon": "🪔", "title": "Daily pooja", "text": "Join the daily pooja."}]
    brief = (facts.get("brief") or "").strip()
    parsed_timings = _times_from_text(f"{brief} {instruction}")
    content.update(
        {
            "tagline": content.get("tagline") or f"{name}, {place}".strip(", "),
            "welcome_title": content.get("welcome_title") or "Welcome, devotees",
            "welcome_text": content.get("welcome_text")
            or "All are welcome to join in prayer and to receive prasada.",
            "about_paragraphs": content.get("about_paragraphs") or ([brief] if brief else []),
            "highlights": highlights[:6],
            "timings": parsed_timings or content.get("timings") or [],
            "important_days": content.get("important_days") or [],
            "cta_title": content.get("cta_title") or "Plan your visit",
            "cta_text": content.get("cta_text") or "See festivals, timings and directions.",
            "cta_label": content.get("cta_label") or "See festivals",
        }
    )
    first = next((t for w, t in _TEMPLATE_WORDS.items() if w in text), None)
    palette = next((p for w, p in _PALETTE_WORDS.items() if w in text), None)
    order = ([first] if first else []) + [t for t in TEMPLATES if t != first]
    defaults = {"DIVYA": "SAFFRON", "UTSAVA": "KUMKUM", "SHANTI": "PEACOCK", "PARAMPARA": "TULASI"}
    rationale = {
        "DIVYA": "A calm, devotional welcome with a framed photo and gold ornaments – "
        "dignified for regular devotees.",
        "UTSAVA": "Big photography and bright cards put festivals and seva up front – "
        "great for a lively community.",
        "SHANTI": "Clean and quiet: timings and events first, very easy to read and fast "
        "on older phones.",
        "PARAMPARA": "A heritage look with temple arches and carved headings that honours "
        "the mutt's history.",
    }
    angles = {
        "DIVYA": ("Serene devotion", name, f"A place of prayer and peace in {place}."),
        "UTSAVA": ("Festival joy", f"Celebrate with {name}", "Festivals, seva and community."),
        "SHANTI": ("Quiet clarity", name, "Timings, events and directions – simply."),
        "PARAMPARA": ("Living heritage", name, "Tradition, devotion and learning."),
    }
    sections = {
        "DIVYA": ["highlights", "timings", "events", "about", "gallery", "news", "visit", "cta"],
        "UTSAVA": ["events", "highlights", "gallery", "about", "news", "cta", "visit"],
        "SHANTI": ["timings", "events", "highlights", "visit", "about", "news"],
        "PARAMPARA": ["about", "highlights", "timings", "events", "gallery", "news", "visit"],
    }
    options = []
    for i, template in enumerate(order):
        label, headline, sub = angles[template]
        options.append(
            {
                "template": template,
                "palette": palette if (palette and i == 0) else defaults[template],
                "name": label,
                "headline": headline,
                "subheadline": sub,
                "rationale": rationale[template],
                "section_order": sections[template],
            }
        )
    unknown = []
    if not content["timings"]:
        unknown.append("What are the darshan / pooja timings?")
    if not content["important_days"]:
        unknown.append("What is the next important day (name and date)?")
    reply = (
        "Here are four starting designs, one in each template. "
        + ("I put a " + first.title() + " design first as you asked. " if first else "")
        + "Tell me what to change – words, colours, or what to show first."
    )
    return Generation(
        result={
            "reply": reply,
            "facts_to_confirm": unknown,
            "content": content,
            "options": options,
        },
        engine="starter",
    )


# --- Entry point --------------------------------------------------------------------------


def normalise(result: dict[str, Any]) -> dict[str, Any]:
    """Guarantee exactly four options, each template once, valid palettes/sections."""
    options = []
    seen: set[str] = set()
    for option in result.get("options") or []:
        template = str(option.get("template", "")).upper()
        if template in TEMPLATES and template not in seen:
            seen.add(template)
            option["palette"] = (
                option.get("palette") if option.get("palette") in PALETTES else "SAFFRON"
            )
            option["section_order"] = [
                s for s in option.get("section_order") or [] if s in SECTIONS
            ] or SECTIONS[:]
            options.append(option)
    for template in TEMPLATES:  # fill any missing template with a sensible default
        if template not in seen:
            options.append(
                {
                    "template": template,
                    "palette": "SAFFRON",
                    "name": template.title(),
                    "headline": "",
                    "subheadline": "",
                    "rationale": "",
                    "section_order": SECTIONS[:],
                }
            )
    result["options"] = options[:4]
    return result


def generate(
    *,
    facts: dict[str, Any],
    current: dict[str, Any] | None,
    history: list[dict[str, str]],
    instruction: str,
    audience: str = "team",
) -> Generation:
    if settings.STUDIO_AI_ENGINE == "claude":
        prompt = build_prompt(
            facts=facts, current=current, history=history, instruction=instruction
        )
        generation = _claude(prompt, audience=audience)
    else:
        generation = _starter(facts=facts, current=current, instruction=instruction)
    generation.result = normalise(generation.result)
    return generation
