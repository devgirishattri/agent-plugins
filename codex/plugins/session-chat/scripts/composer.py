"""Classify styled tmux cells without returning any captured text.

Chat and Workspace ship the same file so either plugin can run on its own.
Callers verify pane identity and compare observations before trusting an idle
result. Coordinates are zero based. Never trim the input row.
"""
import re
import sys

SGR = re.compile(r"\x1b\[[0-9;:]*m")
RULE = re.compile("─{3,}")
MENU = re.compile(r"^ *(?:›|❯|>) *\d+[.)] +")
TITLE = r"^[^a-z0-9\n•]*(?:\d+[.)] *)?"
TRUST = re.compile(TITLE + r"(?:(?:(?:do you|can you|please) )?trust "
                   r"(?:(?:this|these|plugins?|hooks?|folder|workspace|project|changes|settings|files|updated)\b|the .*\?)"
                   r"|plugin trust|trust\?|trust$)", re.I)
SETUP = re.compile(TITLE + r"(?:hooks? (?:settings|configuration|setup|review)|"
                   r"(?:review|enable|configure) hooks?|approval (?:needed|required)|"
                   r"permission request|press enter|enter to confirm)\b", re.I)


def wrapped(phrase):
    return r"\s+".join(r"\s*".join(word) for word in phrase.split()) + r"\b"


TURN = re.compile(wrapped("esc to interrupt") + "|" + wrapped("esc to stop"), re.I)
# Live status rows start in column 0. Both TUIs indent transcript prose, so
# quoted status text does not match. A narrow pane clips the row with "…".
LIVE = {"›": re.compile(r"[•◦] .*\((?=\d)(?:\d+[hms] ?)*(?:•|\d*… *$)"),
        "❯": re.compile(r"[^\w\s●⏺❯] .*…(?: \(.*)? *$")}
# Codex clips finished rows too, but it draws the status below them. Only the
# headings of queued input come after the status.
MARKED = re.compile(r"[•◦›■▸▾] ")
QUEUED = re.compile(r"[•◦›■▸▾] (?:Messages to be |Queued follow)")
DURATION = r"(?:\d+h )?(?:\d+m )?\d+s"
SUMMARY = re.compile(rf"• [^()…]+ \({DURATION} • \d+ \w[^()…]*\) *")
WORKED = re.compile(rf"▸ Worked for {DURATION} *")
OLD_HINT = re.compile(r'› (?:Explain this codebase|Ask anything|Summarize recent commits|'
                      r'Implement \{feature\}|Find and fix a bug in @filename|Write tests for @filename)'
                      r'|❯ Try "[^"\x00-\x1f]+"')
CONTEXT = r"\d{1,3}% (?:context )?left"
DIRECTORY = r"(?:~/|/)[^\r\n]*|~"
FOOTER = re.compile(rf"(?:\? for shortcuts(?: +{CONTEXT})?|{CONTEXT}|"
                    r"[a-zA-Z0-9._-]+(?: (?:low|medium|high|xhigh))?(?: fast)? · "
                    rf"(?:{CONTEXT}(?: · (?:{DIRECTORY}))?|{DIRECTORY}))")
MODES = ("⏵⏵ accept edits", "⏵⏵ bypass permissions", "⏵⏵ auto mode", "⏸ plan mode")


def legacy_footer(glyph, width, rows):
    """Without two full rules the next rows may still belong to a draft."""
    if not rows:
        return glyph != "│ >"
    rule = RULE.fullmatch(rows[0])
    if glyph == "│ >":
        if not re.fullmatch("╰─+╯", rows[0]):
            return False
    elif rows[0] and not rule:
        return False
    footer = [row for row in rows[1:] if row]
    if not footer or (len(footer) == 1 and FOOTER.fullmatch(footer[0].strip())):
        return True
    if glyph not in ("❯", ">") or not rule:
        return False
    if len(footer) > 1 and not footer[0].lstrip().startswith(("⏵⏵", "⏸")):
        footer = footer[1:]
    first = footer[0].lstrip()
    for mode in MODES:
        expected = mode + " on (shift+tab to cycle)"
        if len(footer) == 1 and first == expected:
            return True
        if len(footer[0]) == width and first.startswith(mode + " on (") and expected.startswith(first):
            if len(footer) == 1 or (len(footer) == 2 and expected in (first + footer[1], first + " " + footer[1])):
                return True
    return False


# Consume an indexed or RGB color as one attribute. In particular the 2
# in 38;2;r;g;b (and every component or palette index) is not faint.
COLOR = re.compile(r"(?<![^;])(?:38|48|58)(?:;5;\d{1,3}|;2(?:;\d{1,3}){3}|"
                   r":5:\d{1,3}|:2:?(?::\d{1,3}){3})(?=;|$)")


def codes(match):
    """Split one SGR sequence. An extended color stays one code."""
    return COLOR.sub(lambda color: color[0].replace(";", ":"), match[0][2:-1]).split(";")


def styles(raw, gray_hint=False):
    """Track muted, reverse and bold cells on the composer row only.

    Claude draws its hint in gray instead of faint in the light themes.
    Typed text keeps the default color in every theme of both TUIs.
    """
    faint = gray = reverse = bold = False
    cells = []
    start = 0
    for match in SGR.finditer(raw + "\033[0m"):
        cells.extend([(faint or (gray and gray_hint), reverse, bold)] * (match.start() - start))
        start = match.end()
        for code in codes(match):
            if code in ("", "0"):
                faint = gray = reverse = bold = False
            elif code == "1":
                bold = True
            elif code == "2":
                faint = True
            elif code == "22":
                faint = bold = False
            elif code == "7":
                reverse = True
            elif code == "27":
                reverse = False
            elif re.fullmatch("3[0-79]|9[0-7]|38:.+", code):
                gray = bool(re.fullmatch(r"90|38:5:24\d", code))
            elif not re.fullmatch("4[0-79]|10[0-7]|59|[45]8:.+", code):
                return None
    return cells


def shades(raw):
    """Return the one background behind every cell of each row, else None."""
    shade = None
    rows = []
    for row in raw:
        seen = set()
        start = 0
        for match in SGR.finditer(row + "\033[m"):
            if match.start() > start:
                seen.add(shade)
            start = match.end()
            for code in codes(match) if start <= len(row) else ():
                if re.fullmatch("4[0-7]|10[0-7]|48:.+", code):
                    shade = code
                elif code in ("", "0", "49"):
                    shade = None
        rows.append(seen.pop() if len(seen) == 1 else None)
    return rows


def prompt_state(raw, line, glyph, x, wake, bounded):
    cells = styles(raw, glyph == "❯")
    if not cells:
        return "DRAFT"
    if glyph == "│ >":
        return "EMPTY" if x == 4 and re.fullmatch("│ > +│", line) else "DRAFT"
    # The prompt mark of Claude turns gray during a turn. Only faint counts.
    if any(faint for faint, _, _ in styles(raw)[:2]):
        return "DRAFT"
    if line == glyph or line == glyph + " ":
        return "EMPTY" if x == 2 else "DRAFT"
    if not line.startswith(glyph + " "):
        return "DRAFT"
    # Claude uses a nonbreaking space in the gutter. Do not normalize
    # whitespace within the body, including after a possible wake.
    body = SGR.sub("", raw)[2:]
    if body.startswith("[Pasted"):
        return "PLACEHOLDER"
    if body.startswith(("[chat:", "[from:")):
        # A redraw can leave old painted blanks after an exact staged wake.
        if (wake and (body.rstrip(" ") if bounded else body) == wake and x == 2 + len(wake)
                and not any(dim or reverse for dim, reverse, _ in cells[2:])):
            return "EXACT"
        if re.search(r"\[chat:[a-f0-9]{16}\]|id:[a-f0-9]{8,16}\]", body):
            return "UNSUBMITTED"
        return "PARTIAL"
    if x != 2 or not (bounded or OLD_HINT.fullmatch(line)):
        return "DRAFT"
    hint = body.rstrip(" ")
    # A cleared composer can retain painted ASCII spaces. At Home these
    # look exactly like a spaces-only draft. Require both rules and x=2.
    if bounded and not hint:
        gutter = SGR.sub("", raw)[:2]
        if gutter in ("❯\u00a0", "› ") and not any(any(cell) for cell in cells[2:]):
            return "EMPTY"
        return "DRAFT"
    if len(hint) < 2 or not hint.isprintable() or hint[0].isspace():
        return "DRAFT"
    for i, (dim, reverse, bold) in enumerate(cells[2:]):
        if i >= len(hint):
            # Painted cells after a suggestion follow an intensity reset.
            if dim or reverse or bold:
                return "DRAFT"
        elif bold or (reverse and i != 0) or not (reverse or dim):
            return "DRAFT"
    return "EMPTY"


def classify(text, width, height, x, y, glyph=None, wake=""):
    """Return state, independently empty, exact transcript echo, layout kind."""
    raw = text.rstrip("\n").split("\n")
    plain = [SGR.sub("", row) for row in raw]
    lines = [row.replace("\u00a0", " ") for row in plain]
    if not (0 <= y < height and 0 <= x < width and len(lines) <= height):
        return "UNKNOWN", False, False, "unknown"
    row = lines[y] if y < len(lines) else ""
    if glyph is None:
        # Workspace also recognizes earlier Claude Code layouts.
        glyph = next((g for g in ("›", "❯", "│ >", ">") if row.startswith(g)), "")
    above = y > 0 and y < len(lines) and lines[y-1] == "─" * width
    below = y + 1 < len(lines) and lines[y+1] == "─" * width
    bounded = above and below
    kind = "rules" if bounded else "legacy"
    if glyph == "›" and not (above or below) and 0 < y < len(lines) - 1:
        # Codex shades the input instead when it knows the terminal color.
        # Only an input of one row has a single blank shaded row below it.
        shade = shades(raw[:y+3])
        if (shade[y] and shade[y-1:y+2] == [shade[y]] * 3 and shade[y+2:] != [shade[y]]
                and not (lines[y-1] + lines[y+1]).strip()):
            bounded, kind = True, "shade"
    echo = bool(wake and glyph and any(line.startswith(glyph + " ") and plain[i][2:].rstrip(" ") == wake
                                        for i, line in enumerate(lines[:y])))

    # Words in the transcript are not dialog titles or turn indicators. In
    # both TUIs its rows start with a mark or a space. A letter in column 0
    # directly above the input can still be a title.
    active = lines
    if bounded:
        nearest = [line for line in lines[:y-1] if line.strip()][-1:]
        active = [line for line in nearest if line[0].isalnum()] + lines[y:]
    if any(TRUST.match(line) for line in active):
        return "TRUST", False, echo, kind
    if any(SETUP.match(line) or MENU.match(line) for line in active):
        return "SETUP", False, echo, kind
    busy = TURN.search("\n".join(active))
    if bounded and glyph in LIVE:
        # A tip, tasks or queued input can separate the status from the input.
        rows = [line for line in lines[:y-1] if line.strip()]
        # A Codex result such as "(12s • 3 skipped)" also matches LIVE.
        # Only a final duration marker with no queued input clears complete
        # result rows. Keep clipped or wrapped progress and interrupt keys.
        if (glyph == "›" and rows and WORKED.fullmatch(rows[-1])
                and not TURN.search("\n".join(rows))
                and not any(QUEUED.match(line) or len(line) > width or line.rstrip().endswith("…")
                            for line in rows)):
            rows = [line for line in rows if not SUMMARY.fullmatch(line)]
        last = [line for line in rows if MARKED.match(line) and not QUEUED.match(line)][-1:]
        busy = (busy or any(LIVE[glyph].match(line) for line in rows)
                or any(line[0] in "•◦" and line[width-1:] == "…" for line in last))
    if not glyph or not row.startswith(glyph) or (glyph == ">" and not (y and RULE.fullmatch(lines[y-1]))):
        state = "UNKNOWN"
    elif glyph == "│ >" and not (y and re.fullmatch("╭─+╮", lines[y-1])):
        state = "UNKNOWN"
    elif above != below or len(row) > width:
        state = "DRAFT"
    elif bounded and any(RULE.fullmatch(line) or line.lstrip().startswith(("❯", "›")) for line in lines[y+2:]):
        state = "DRAFT"
    elif (not bounded and y and lines[y-1].startswith(glyph)
          and not re.fullmatch(r"[›❯] \[chat:[a-f0-9]{16}\] *", lines[y-1])):
        # An apparent second prompt can be the last row of a multiline edit.
        state = "DRAFT"
    elif not bounded and not legacy_footer(glyph, width, lines[y+1:]):
        state = "DRAFT"
    else:
        state = prompt_state(raw[y], row, glyph, x, wake, bounded)
    return "BUSY" if busy else state, state == "EMPTY", echo, kind


if __name__ == "__main__":
    _, glyph, width, height, x, y, wake = sys.argv
    frame = classify(sys.stdin.buffer.read().decode("utf-8"), int(width), int(height), int(x), int(y), glyph, wake)
    print(frame[0], int(frame[1]), int(frame[2]))
