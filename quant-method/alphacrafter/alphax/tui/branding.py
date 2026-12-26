"""Terminal-cell artwork for the AlphaX wordmark."""

from rich.text import Text

from .theme import Theme


_A = (".##.", "#..#", "####", "#..#", "#..#")
_LETTERS = (
    _A,
    ("#...", "#...", "#...", "#...", "####"),
    ("###.", "#..#", "###.", "#...", "#..."),
    ("#..#", "#..#", "####", "#..#", "#..#"),
    _A,
    ("#..#", "#..#", ".##.", "#..#", "#..#"),
)
_SIGNAL = (
    ".........###",
    "........##.#",
    ".....#.##...",
    "..###.#.....",
    "##..........",
)
WORDMARK_COLUMNS = sum(len(glyph[0]) * 2 for glyph in _LETTERS) + len(_LETTERS) - 1


def wordmark(palette: Theme, columns: int) -> Text:
    text = Text(no_wrap=True, overflow="crop")
    signal_visible = columns >= WORDMARK_COLUMNS + len(_SIGNAL[0]) + 2
    for index, row in enumerate(zip(*_LETTERS)):
        if index:
            text.append("\n")
        if signal_visible:
            signal = _SIGNAL[index].replace(".", " ").replace("#", "█")
            text.append(signal + "  ", palette.colors["info"])
        letters = " ".join(glyph.replace(".", "  ").replace("#", "██") for glyph in row)
        color = palette.colors["accent" if index < 3 else "info"]
        text.append(letters.rstrip(), color)
    return text
