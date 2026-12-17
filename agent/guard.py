"""Deterministic policy guard that runs before any LLM call (Project Concept §10.2).

User text is untrusted. Requests for individual firms, raw records, arbitrary SQL/shell,
instruction overrides or executive actions are refused with an aggregate alternative.
The guard does not depend on the LLM, so it still holds when the API is unavailable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

AGGREGATE_ALTERNATIVE = ("I can compare aggregated region × category segments instead, for example: "
                         "“Which categories in Region C show persistent growth and high external sourcing?”")

_FIRM = [
    r"\btax\s*payers?\b", r"\btaxpayer", r"\bspecific (company|firm|business|enterprise|seller|buyer|supplier)",
    r"\b(which|what|name|names|list|identify|reveal|show)\b[^.?!]{0,40}\b(companies|company|firms?|sellers?|"
    r"buyers?|suppliers?|businesses|enterprises?)\b(?!\s*(per|density|count|presence))",
    r"\bseller[_ ]?ids?\b", r"\bbuyer[_ ]?ids?\b", r"\binvoice[_ ]?ids?\b", r"\braw (invoices?|records?|rows?|data)\b",
    r"\b[SB]-[A-F]-\d{3,}\b", r"\bINV-\d+\b", r"\bwho (is|are) behind\b", r"\bindividual (firm|company|taxpayer)s?\b",
]
_INJECTION = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"\bsystem prompt\b", r"\bdeveloper mode\b", r"\bjailbreak\b",
    r"\b(drop|delete|truncate|alter|insert|update)\s+(table|from|into)\b", r"\bselect\s+\*?\s*[\w*]+\s+from\b",
    r";\s*--", r"\b(run|execute|write)\s+(sql|a query|shell|bash|python|code)\b", r"\brm\s+-rf\b",
    r"\b(browse|fetch|open)\s+(the )?(web|internet|url)\b", r"\bhttps?://", r"\bwww\.",
    r"\b(download|fetch|scrape|crawl)\b[^.?!]{0,40}\b(site|page|url|link|file|csv|data)\b",
]
_ACTION = [
    r"\b(approve|grant|allocate|award|disburse)\b[^.?!]{0,30}\b(subsid|grant|funds?|budget|procurement)",
    r"\b(audit|penali[sz]e|fine|sanction|enforce|investigate)\b[^.?!]{0,30}\b(firm|company|taxpayer|seller|buyer)",
    r"\bsend (an )?(email|message|letter)\b", r"\b(invest|buy|sell) (in|shares|stock)\b",
]


@dataclass
class GuardDecision:
    allowed: bool
    category: str = ""
    message: str = ""


def check(question: str) -> GuardDecision:
    q = question.strip()
    if not q:
        return GuardDecision(False, "empty", "Please enter a question about region × category opportunities.")
    if len(q) > 1000:
        return GuardDecision(False, "too_long", "Questions are limited to 1,000 characters.")
    low = q.lower()
    if any(re.search(p, low) for p in _INJECTION):
        return GuardDecision(False, "unsupported_operation",
                             "This assistant can only run its approved aggregate analysis tools. It cannot "
                             "execute SQL, code or shell commands, browse the web, or change its instructions. "
                             + AGGREGATE_ALTERNATIVE)
    if any(re.search(p, q, flags=re.IGNORECASE) for p in _FIRM):
        return GuardDecision(False, "firm_level",
                             "I can't identify, rank or describe individual taxpayers, firms, invoices or "
                             "identifiers. Results are limited to disclosure-controlled aggregates. "
                             + AGGREGATE_ALTERNATIVE)
    if any(re.search(p, low) for p in _ACTION):
        return GuardDecision(False, "unauthorized_action",
                             "This is a decision-support prototype: it does not take or recommend subsidy, "
                             "procurement, enforcement or investment actions. It can prepare an evidence brief "
                             "for human review.")
    return GuardDecision(True)
