"""Clean AI-generated text for user-facing display.

The frontend renders most agent narration (notify texts, step-timeline
messages) as plain text, so markdown emphasis markers (``**bold**``) leak as
literal asterisks. Keep one canonical cleaner here and use it at every point
where AI text is turned into a plain-text user-facing event.
"""
import re

# Runs of two or more asterisks: bold markers, stray emphasis, decorative ****
_MARKDOWN_EMPHASIS_RE = re.compile(r"\*{2,}")


def clean_ai_text(text: str) -> str:
    """Remove markdown emphasis artifacts from AI text, preserving content."""
    if not text:
        return text
    return _MARKDOWN_EMPHASIS_RE.sub("", text)
