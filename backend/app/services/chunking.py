"""Split article text (markdown) into retrieval chunks.

Sizes are in characters, not tokens: no tokenizer dependency, and roughly
4 characters make a token in English prose (fewer in Arabic or code).
"""
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_END = re.compile(r"[.!?؟۔]\s")


@dataclass(frozen=True)
class Chunk:
    index: int
    heading: str | None  # heading path, e.g. "Install > Linux"
    text: str


@dataclass(frozen=True)
class _Block:
    heading: str | None
    text: str
    is_heading: bool = False


def _blocks(text: str) -> list[_Block]:
    """Headings and paragraphs in order. Fenced code stays in one block."""
    blocks: list[_Block] = []
    path: list[tuple[int, str]] = []
    lines: list[str] = []
    fence: str | None = None

    def current() -> str | None:
        return " > ".join(title for _, title in path) or None

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            blocks.append(_Block(current(), body))
        lines.clear()

    for line in text.replace("\r\n", "\n").split("\n"):
        marker = _FENCE.match(line)
        if fence:
            lines.append(line)
            if marker and marker.group(1) == fence:
                fence = None
        elif marker:
            fence = marker.group(1)
            lines.append(line)
        elif heading := _HEADING.match(line):
            flush()
            level = len(heading.group(1))
            path[:] = [entry for entry in path if entry[0] < level]
            path.append((level, heading.group(2)))
            blocks.append(_Block(current(), line.strip(), is_heading=True))
        elif line.strip():
            lines.append(line)
        else:
            flush()
    flush()
    return blocks


def _split_long(text: str, limit: int) -> list[str]:
    """Cut an oversize paragraph at a sentence end, else a space, else mid-word."""
    pieces = []
    while len(text) > limit:
        window = text[: limit + 1]
        ends = [m.end() for m in _SENTENCE_END.finditer(window)]
        cut = ends[-1] if ends and ends[-1] > limit // 2 else window.rfind(" ")
        if cut <= limit // 2:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return pieces


def _tail(text: str, length: int) -> str:
    """Last `length` characters or fewer, starting at a word boundary."""
    if length <= 0:
        return ""
    if len(text) <= length:
        return text
    tail = text[-length:]
    if not text[-length - 1].isspace():
        parts = tail.split(None, 1)
        tail = parts[1] if len(parts) == 2 else ""
    return tail.strip()


def chunk_text(text: str, size: int, overlap: int) -> list[Chunk]:
    """Pack paragraphs into chunks of at most `size` characters.

    A heading starts a new chunk, unless the chunk so far is under a quarter of
    `size`; this avoids many tiny chunks. A chunk that continues a section
    starts with up to `overlap` characters from the end of the previous one.
    """
    if size < 100 or not 0 <= overlap <= size // 2:
        raise ValueError("size must be >= 100 and overlap between 0 and size // 2")

    chunks: list[Chunk] = []
    buffer = ""
    heading: str | None = None

    def emit() -> None:
        chunks.append(Chunk(len(chunks), heading, buffer))

    for block in _blocks(text):
        if block.is_heading and len(buffer) >= size // 4:
            emit()
            buffer = ""
        # Leave room for the overlap and separator in front of a split piece.
        for piece in _split_long(block.text, size - overlap - 2):
            if not buffer:
                buffer, heading = piece, block.heading
            elif len(buffer) + 2 + len(piece) <= size:
                buffer = f"{buffer}\n\n{piece}"
            else:
                emit()
                carried = _tail(buffer, overlap)
                buffer = f"{carried}\n\n{piece}" if carried else piece
                heading = block.heading
    if buffer:
        emit()
    return chunks
