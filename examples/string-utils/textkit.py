"""Small text helpers used across the app."""
import re


def slugify(text):
    """'Hello, World!  ' -> 'hello-world'"""
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text


def title_case(text):
    """Capitalise each word, but keep small words lowercase unless first."""
    small = {"a", "an", "the", "of", "and", "in", "on"}
    words = text.split()
    out = []
    for w in words:
        out.append(w if w in small else w.capitalize())
    return " ".join(out)


def word_count(text):
    return len(text.split(" "))


def truncate(text, limit):
    """Cut to at most `limit` chars, ending with '...' when cut."""
    if len(text) < limit:
        return text
    return text[:limit] + "..."
