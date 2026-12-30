"""
AI-written parts of a report. Each part gets its own request with only the facts it needs (shorter requests, answered
in parallel), and the answers are put together in the report. For a chat subscription used by hand, all requests are
combined into one text and the pasted answer is split again by part.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from equity_report.models import BulletList, Note, Paragraph, Subheading

# Facts that never go to an AI service: the user's own algorithmic price levels and backtests
PRIVATE_FACTS = ("price_suggestion", "backtest")
PART_MARKER = "=== PART: {key} ==="

RULES = """Rules:
- Base every statement about the company on the facts below. Where you use general industry knowledge instead, begin
  that sentence with "Industry knowledge:".
- Do not invent company figures (market shares, unit costs, selling prices, volumes, customers, suppliers' names you
  are unsure of). If you give an estimate, write "estimate" and its basis; if something is not known, write
  "not available".
- Do not give investment advice. Write percentages from fractions (0.153 is 15.3%). Plain English, concise."""

TEXT_FORMAT = ("Format: for each heading listed, a line '### <heading>' followed by one or two short paragraphs or a "
               "few lines starting with '- '. No other markdown, no tables.")
PLAIN_FORMAT = "Format: 2 to 4 short paragraphs of plain text, no headings, no markdown."


@dataclass
class AITask:
    key: str  # the section's key
    title: str  # the part of the report, e.g. "Industry analysis: value chain"
    instructions: str  # what to write, including the headings to use
    facts: dict = field(default_factory=dict)
    answer_format: str = TEXT_FORMAT  # TEXT_FORMAT, PLAIN_FORMAT, or a JSON description


def public(facts: dict) -> dict:
    return {k: v for k, v in facts.items() if k not in PRIVATE_FACTS}


def build_prompt(task: AITask, company: str, symbol: str) -> str:
    return (f'You are an equity research analyst writing the part "{task.title}" of a research report on {company} '
            f"({symbol}).\n\n{task.instructions}\n\n{RULES}\n{task.answer_format}\n\n"
            f"Facts (JSON):\n{json.dumps(public(task.facts), indent=1, default=str)}\n")


def text_to_blocks(text: str) -> list:
    """Report blocks from an answer: '### ' lines become subheadings, '- ' lines bullet lists, the rest paragraphs."""
    blocks, bullets, paragraph = [], [], []

    def flush():
        if paragraph:
            blocks.append(Paragraph(" ".join(paragraph)))
            paragraph.clear()
        if bullets:
            blocks.append(BulletList(list(bullets)))
            bullets.clear()

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", raw.strip())
        if not line:
            flush()
        elif line.startswith("#"):
            flush()
            blocks.append(Subheading(line.lstrip("#").strip()))
        elif line.startswith(("- ", "* ", "• ")):
            if paragraph:
                blocks.append(Paragraph(" ".join(paragraph)))
                paragraph.clear()
            bullets.append(line[2:].strip())
        else:
            if bullets:
                blocks.append(BulletList(list(bullets)))
                bullets.clear()
            paragraph.append(line)
    flush()
    return blocks


def parse_json(text: str):
    """The first JSON object in an answer (code fences and text around it ignored); None if there is none."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except ValueError:
        return None


def combined_request(tasks: list, company: str, symbol: str) -> str:
    """All parts in one request, for pasting into a chat app."""
    parts = [f"{PART_MARKER.format(key=t.key)}\n{build_prompt(t, company, symbol)}" for t in tasks]
    order = ", ".join(t.key for t in tasks)
    return (f"Below are {len(tasks)} separate requests for parts of an equity research report on {company} ({symbol}). "
            f"Answer every part, in this order: {order}. Begin each answer with its marker line exactly as given "
            f"(for example {PART_MARKER.format(key=tasks[0].key)}), then the answer in the format that part asks for.\n\n"
            + "\n\n".join(parts))


def split_combined_answer(text: str, keys) -> dict:
    """{part key: answer text} from a pasted answer to combined_request(); parts not found are left out."""
    keys = list(keys)
    pattern = re.compile(r"^\W*=+\s*PART:\s*([a-z_]+)\s*=+\W*$", re.M | re.I)
    marks = [(m.group(1).lower(), m.start(), m.end()) for m in pattern.finditer(text or "")]
    answers = {}
    for i, (key, _, end) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else len(text)
        if key in keys:
            answers[key] = text[end:stop].strip()
    if not answers and len(keys) == 1 and (text or "").strip():
        answers[keys[0]] = text.strip()  # a single part pasted without its marker
    return answers


def ai_note(label: str, general_knowledge: bool) -> Note:
    text = f"Written by {label}"
    if general_knowledge:
        text += (". Company figures come from this report's data; sentences marked \"Industry knowledge\" rely on the "
                 "AI's general knowledge and are not verified by ChenQuant.")
    else:
        text += " from the figures in this report only; check them against the sections below."
    return Note(text, "ai")
