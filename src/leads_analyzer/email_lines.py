"""Splits an email into its lines and puts it back together. Standard library only."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

GREETING = re.compile(r"^(hi|hello|hey|dear|good (morning|afternoon|evening))\b.{0,60}$", re.IGNORECASE)
CLOSER = re.compile(r"^(best|thanks|thank you|(kind |best |warm )?regards|cheers|sincerely)\b", re.IGNORECASE)
SENTENCE = re.compile(
    r"(?:(?<=[.!?])|(?<=[.!?][”\"’)]))"
    r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)"
    r"\s+(?=[A-Z“\"\[])"
)
LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)(?:\s+(?=[,.;:!?]))?")


@dataclass
class Line:
    # As written, so it can hold Markdown links.
    text: str
    # Lines with the same number sit together.
    paragraph: int


@dataclass
class EmailParts:
    greeting: str = ""
    lines: list[Line] = field(default_factory=list)
    sign_off: str = ""

    def body(self) -> str:
        paragraphs: dict[int, list[str]] = {}
        for line in self.lines:
            paragraphs.setdefault(line.paragraph, []).append(line.text)
        middle = [" ".join(texts) for _, texts in sorted(paragraphs.items())]
        return "\n\n".join(part for part in (self.greeting, *middle, self.sign_off) if part)


def split_email(body: str, sender_name: str = "") -> EmailParts:
    parts = [part.strip() for part in re.split(r"\n\s*\n", body.strip()) if part.strip()]
    email = EmailParts()
    if parts and GREETING.match(parts[0]):
        email.greeting = parts.pop(0)
    for i, part in enumerate(parts):
        first = part.splitlines()[0]
        # "Best, Tobi" ends an email. "Thanks for reading this far" is part of the message.
        short = len(first.split()) <= (2 if first.endswith((".", "?")) else 4)
        closes = CLOSER.match(part) and len(part.split()) < 20 and (short or first.endswith(","))
        # Some drafts end with just the name, without "Best," before it.
        if i and (closes or (sender_name and part.startswith(sender_name))):
            email.sign_off = "\n\n".join(parts[i:])
            del parts[i:]
            break
    email.lines = [
        Line(sentence, number)
        for number, part in enumerate(parts, 1)
        for sentence in SENTENCE.split(part)
    ]
    return email


def plain(text: str) -> str:
    """As the reader sees it, without link addresses."""
    return re.sub(r"\s+", " ", LINK.sub(r"\1", text)).strip()
