from dataclasses import dataclass, field
import re
from time import perf_counter

try:
    import emoji as _emoji_lib
except ImportError:
    _emoji_lib = None


PREPROCESS_MODES = ("full", "clean_only", "off")
DEFAULT_PARAGRAPH_PAUSE_MS = 320

# Invisible / control / zero-width characters (keep \n and \t)
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]")
_BAD_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Fallback comprehensive Unicode Emoji & decorative pictograph stripper
_EMOJI_FALLBACK_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"  # alchemical
    "\U0001F780-\U0001F7FF"  # geometric extended
    "\U0001F800-\U0001F8FF"  # arrows C
    "\U0001F900-\U0001F9FF"  # supplemental symbols
    "\U0001FA00-\U0001FAFF"  # symbols extended-A
    "\u2600-\u27BF"          # misc symbols & dingbats
    "\u231A-\u23FA"          # misc technical clocks/media
    "\u2B00-\u2BFF"          # misc symbols & arrows
    "\u25A0-\u25FF"          # geometric shapes
    "\u2190-\u21FF"          # arrows
    "\uFE0E\uFE0F\u200D\u20E3"
    "]+",
    flags=re.UNICODE,
)
_KEYCAP_EMOJI_RE = re.compile(r"[0-9#*]\uFE0F?\u20E3")
_EXTRA_DECOR_RE = re.compile(r"[✓✔✗✘★☆●○◆◇■□▪▫▲△▼▽▶▷►▻→←↑↓↔↕⇒⇐⇑⇓※✦✧✩✪✫✬✭✮✯]+")

# Markdown & structured patterns
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.|mailto:|/)[^)]+\)")
_BARE_URL_RE = re.compile(r"(?:https?://|www\.)[^\s\u4e00-\u9fff)）\]】>》\"'，。！？；：]+", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_HR_LINE_RE = re.compile(r"^\s*[-*_—–=]{3,}\s*$")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s*")
_BULLET_RE = re.compile(r"^\s*(?:[-*+•·▪▫●○◆◇▶►])\s+")
_ORDERED_ITEM_RE = re.compile(
    r"^\s*(?:"
    r"\d{1,2}\s*[.、)）]\s*"
    r"|[（(]\s*[一二三四五六七八九十\d]{1,3}\s*[)）]\s*"
    r"|[一二三四五六七八九十]{1,2}\s*[、.]\s*"
    r"|第[一二三四五六七八九十百\d]+[点条项步部分]"
    r"|[①②③④⑤⑥⑦⑧⑨⑩]"
    r")"
)
_BOLD_ITALIC_PATTERNS = (
    (re.compile(r"\*\*([^\n*]+?)\*\*"), r"\1"),
    (re.compile(r"__([^\n_]+?)__"), r"\1"),
    (re.compile(r"~~([^\n~]+?)~~"), r"\1"),
    (re.compile(r"(?<![A-Za-z0-9\\])\*([^\n*]+?)\*(?![A-Za-z0-9])"), r"\1"),
)

# Semantic tokens to protect from punctuation/symbol stripping
_PROTECT_RE = re.compile(
    r"(?:"
    r"\b[CcFf]\+\+|\b[CcFf]#|\.NET\b"
    r"|\b(?:Node|Vue|Next|React|Express)\.js\b"
    r"|\b[vV]\d+(?:\.\d+){1,3}\b"
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"
    r"|\b\d+\.\d+\b"
    r"|\b[A-Za-z]+/[A-Za-z]+\b"
    r")"
)

_EMPTY_BRACKETS_RE = re.compile(
    r"(?:\(\s*\)|（\s*）|\[\s*\]|【\s*】|\{\s*\}|<\s*>|《\s*》|「\s*」|『\s*』|\"\"|''|“\s*”|‘\s*’)"
)
# Quotation marks, book-title marks, and bracket wrappers that should never be vocalized by TTS
_QUOTES_AND_WRAPPERS_RE = re.compile(r"[“”\"‘’「」『』《》〈〉‹›«»（）()【】]")
_STRAY_APOSTROPHE_RE = re.compile(r"(?<![A-Za-z])'|'(?![A-Za-z])")
_DASH_PAUSE_RE = re.compile(r"\s*[—–]{1,2}\s*")
_STRAY_SYMBOLS_RE = re.compile(r"[~^|\\@#*_=<>\[\]{}]+")

_CJK = r"\u3400-\u9fff"
_HAS_SPEAKABLE_RE = re.compile(rf"[{_CJK}A-Za-z0-9]")
_ENDS_PUNCT_RE = re.compile(r"[。！？；：，、.?!;:,]$")
_LEADING_PUNCT_RE = re.compile(r"^[，,、。\.；;：:！!？?·\-—–\s]+")

_ELLIPSIS_END_RE = re.compile(r"(?:\.{3,}|…{1,}|。{2,})\s*$")
_ELLIPSIS_MID_RE = re.compile(r"(?:\.{3,}|…{1,})")
_MIXED_END_PUNCT_RE = re.compile(r"[，,、；;：:]?([。！？?!.])[，,、。！？?!.；;：:]+")
_DUP_COMMA_RE = re.compile(r"[，,、]{2,}")
_DUP_Q_RE = re.compile(r"[？?]{2,}")
_DUP_EXCL_RE = re.compile(r"[！!]{2,}")
_DUP_PERIOD_RE = re.compile(r"。\s*。+")
_MIXED_Q_EXCL_RE = re.compile(r"[？?！!]{2,}")


@dataclass
class PreprocessResult:
    raw: str
    cleaned: str
    text: str
    segments: list = field(default_factory=list)
    paragraph_pause_ms: int = 0
    mode: str = "full"
    changes: list = field(default_factory=list)
    skipped: bool = False
    preprocess_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "cleaned": self.cleaned,
            "text": self.text,
            "segments": self.segments,
            "paragraph_pause_ms": self.paragraph_pause_ms,
            "mode": self.mode,
            "changes": self.changes,
            "skipped": self.skipped,
            "preprocess_ms": self.preprocess_ms,
        }


def _strip_emoji(text: str) -> tuple[str, bool]:
    before = text
    text = _KEYCAP_EMOJI_RE.sub("", text)
    if _emoji_lib is not None:
        text = _emoji_lib.replace_emoji(text, replace="")
    text = _EMOJI_FALLBACK_RE.sub("", text)
    text = _EXTRA_DECOR_RE.sub("", text)
    return text, text != before


def _protect_tokens(text: str):
    tokens = []

    def _sub(match):
        key = f"\x02T{len(tokens)}\x03"
        tokens.append(match.group(0))
        return key

    return _PROTECT_RE.sub(_sub, text), tokens


def _restore_tokens(text: str, tokens: list) -> str:
    for idx, tok in enumerate(tokens):
        text = text.replace(f"\x02T{idx}\x03", tok)
    return text


def _clean_content(raw: str, changes: list):
    """Layer 1: Strip Emoji, invisible chars, Markdown/URLs/code blocks, and meaningless symbols.

    Returns (cleaned_text, line_kinds) where line_kinds maps paragraph-line structure metadata.
    """
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u3000", " ").replace("\u00a0", " ")

    t2 = _INVISIBLE_RE.sub("", _BAD_CTRL_RE.sub("", text))
    if t2 != text:
        changes.append("移除不可见/控制字符")
        text = t2

    # Fenced code blocks
    t2 = _FENCED_CODE_RE.sub("\n", text)
    if t2 != text:
        changes.append("跳过代码块")
        text = t2

    # Markdown images & links
    t2 = _MD_IMAGE_RE.sub("", text)
    if t2 != text:
        changes.append("移除图片标记")
        text = t2

    t2 = _MD_LINK_RE.sub(r"\1", text)
    if t2 != text:
        changes.append("提取链接文字")
        text = t2

    # Bare URLs
    t2 = _BARE_URL_RE.sub("", text)
    if t2 != text:
        changes.append("移除网址链接")
        text = t2

    # Inline code backticks
    t2 = _INLINE_CODE_RE.sub(r"\1", text)
    if t2 != text:
        changes.append("清理行内代码标记")
        text = t2

    # Emoji & pictographs
    t2, emoji_changed = _strip_emoji(text)
    if emoji_changed:
        changes.append("移除 Emoji/装饰图标")
        text = t2

    # Line-level markdown syntax (record headings and bullets so Layer 2 preserves pauses)
    lines_out = []
    line_flags = []  # "blank" | "heading" | "item" | "normal"
    md_line_changed = False
    for line in text.split("\n"):
        if not line.strip():
            lines_out.append("")
            line_flags.append("blank")
            continue
        if _HR_LINE_RE.match(line):
            md_line_changed = True
            lines_out.append("")
            line_flags.append("blank")
            continue
        flag = "normal"
        cur = line
        if _HEADING_RE.match(cur):
            cur = _HEADING_RE.sub("", cur)
            flag = "heading"
            md_line_changed = True
        elif _BLOCKQUOTE_RE.match(cur):
            cur = _BLOCKQUOTE_RE.sub("", cur)
            md_line_changed = True
        if _BULLET_RE.match(cur):
            cur = _BULLET_RE.sub("", cur)
            flag = "item"
            md_line_changed = True
        elif _ORDERED_ITEM_RE.match(cur):
            flag = "item"
        lines_out.append(cur)
        line_flags.append(flag)
    if md_line_changed:
        changes.append("清理 Markdown 结构标记")

    text = "\n".join(lines_out)

    # Inline bold / italic / strikethrough
    before_inline = text
    for pat, repl in _BOLD_ITALIC_PATTERNS:
        text = pat.sub(repl, text)
    if text != before_inline:
        changes.append("清理加粗/斜体标记")

    # Protect semantic tokens (C++, C#, 3.14, 10:30, v1.2.3, km/h) before cleaning stray symbols
    protected, tokens = _protect_tokens(text)

    before_sym = protected
    # First drop empty brackets left behind after stripping URLs/emojis/markdown
    for _ in range(3):
        nxt = _EMPTY_BRACKETS_RE.sub("", protected)
        if nxt == protected:
            break
        protected = nxt
    # Convert em/en dashes to comma pauses instead of vocalizing dash symbols
    protected = _DASH_PAUSE_RE.sub("，", protected)
    # Strip quotation marks, book-title marks, and bracket wrappers (preserving English contractions like don't)
    before_quotes = protected
    # If a 【tag】 precedes text without punctuation, turn closing 】 into a pause
    protected = re.sub(r"【([^】\n]+)】(?=\s*[^，。！？；：,.!?;:\s])", r"\1，", protected)
    protected = _QUOTES_AND_WRAPPERS_RE.sub("", protected)
    protected = _STRAY_APOSTROPHE_RE.sub("", protected)
    if protected != before_quotes:
        changes.append("移除引号/括号包装符")
    before_stray = protected
    protected = _STRAY_SYMBOLS_RE.sub(" ", protected)
    for _ in range(2):
        nxt = _EMPTY_BRACKETS_RE.sub("", protected)
        if nxt == protected:
            break
        protected = nxt
    if (protected != before_stray or before_quotes != before_sym) and "清理无意义符号/空括号" not in changes:
        changes.append("清理无意义符号/空括号")

    restored = _restore_tokens(protected, tokens)

    # Normalize horizontal whitespace inside each line while keeping line breaks intact
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in restored.split("\n")]
    cleaned = "\n".join(cleaned_lines).strip()
    return cleaned, cleaned_lines, line_flags


def _pick_strongest_punct(match) -> str:
    seq = match.group(0)
    if "？" in seq or "?" in seq:
        return "？"
    if "！" in seq or "!" in seq:
        return "！"
    return "。"


def _normalize_line_punctuation(line: str, changes: list) -> str:
    """Normalize and deduplicate punctuation inside a single line while protecting decimals/times."""
    protected, tokens = _protect_tokens(line)
    before = protected

    # Convert half-width punctuation to full-width when adjacent to CJK
    has_cjk = bool(re.search(rf"[{_CJK}]", protected))
    if has_cjk:
        protected = re.sub(rf"(?<=[{_CJK}])\s*,\s*", "，", protected)
        protected = re.sub(rf"\s*,\s*(?=[{_CJK}])", "，", protected)
        protected = re.sub(rf"(?<=[{_CJK}])\s*;\s*", "；", protected)
        protected = re.sub(rf"(?<=[{_CJK}])\s*\?\s*", "？", protected)
        protected = re.sub(rf"(?<=[{_CJK}])\s*!\s*", "！", protected)
        protected = re.sub(rf"(?<=[{_CJK}])\s*:\s*", "：", protected)

    # Ellipsis normalization
    protected = _ELLIPSIS_END_RE.sub("。", protected)
    protected = _ELLIPSIS_MID_RE.sub("，", protected)

    # Deduplicate repeated / mixed punctuation
    protected = _DUP_Q_RE.sub("？" if has_cjk else "?", protected)
    protected = _DUP_EXCL_RE.sub("！" if has_cjk else "!", protected)
    protected = _MIXED_Q_EXCL_RE.sub(lambda m: "？" if ("？" in m.group(0) or "?" in m.group(0)) else "！", protected)
    protected = _DUP_PERIOD_RE.sub("。", protected)
    protected = _DUP_COMMA_RE.sub("，", protected)
    protected = _MIXED_END_PUNCT_RE.sub(_pick_strongest_punct, protected)

    # Remove leading stray punctuation
    protected = _LEADING_PUNCT_RE.sub("", protected)
    # Remove spaces directly before Chinese punctuation
    protected = re.sub(r"\s+([，。！？；：、])", r"\1", protected)
    protected = re.sub(r"[ \t]{2,}", " ", protected).strip()

    if protected != before and "规范标点与合并重复" not in changes:
        changes.append("规范标点与合并重复")

    return _restore_tokens(protected, tokens)


def _needs_space(left: str, right: str) -> bool:
    if not left or not right:
        return False
    return bool(re.match(r"[A-Za-z0-9]", left[-1]) and re.match(r"[A-Za-z0-9]", right[0]))


def _visible_len(s: str) -> int:
    return len(re.sub(r"\s+", "", s))


def _repair_pauses(cleaned_lines: list, line_flags: list, changes: list):
    """Layer 2: Distinguish hard paragraphs vs soft line breaks & list boundaries."""
    paragraphs = []
    cur_lines = []
    for ln, fl in zip(cleaned_lines, line_flags):
        if fl == "blank" or not ln:
            if cur_lines:
                paragraphs.append(cur_lines)
                cur_lines = []
        else:
            cur_lines.append((ln, fl))
    if cur_lines:
        paragraphs.append(cur_lines)

    segments = []
    newline_repaired = False

    for para in paragraphs:
        norm_lines = []
        for ln, fl in para:
            fixed = _normalize_line_punctuation(ln, changes)
            if fixed and _HAS_SPEAKABLE_RE.search(fixed):
                norm_lines.append((fixed, fl))
        if not norm_lines:
            continue

        parts = []
        for idx, (ln, fl) in enumerate(norm_lines):
            is_last = idx == len(norm_lines) - 1
            if is_last:
                parts.append(ln)
                continue
            next_ln, next_fl = norm_lines[idx + 1]
            if _ENDS_PUNCT_RE.search(ln):
                sep = " " if _needs_space(ln, next_ln) else ""
                parts.append(ln + sep)
            else:
                newline_repaired = True
                is_ascii_line = not bool(re.search(rf"[{_CJK}]", ln))
                if fl in ("heading", "item") or next_fl == "item":
                    parts.append(ln + (". " if is_ascii_line else "。"))
                elif _visible_len(ln) <= 6:
                    parts.append(ln + (", " if is_ascii_line else "，"))
                else:
                    parts.append(ln + (". " if is_ascii_line else "。"))

        segment = "".join(parts).strip()
        if segment and _HAS_SPEAKABLE_RE.search(segment):
            segments.append(segment)

    if newline_repaired:
        changes.append("修复换行与条目停顿")
    if len(segments) > 1:
        changes.append(f"保留 {len(segments)} 个段落边界")

    return segments


def preprocess_for_tts(
    text: str,
    *,
    mode: str = "full",
    normalizer=None,
    normalizer_label: str = "",
    paragraph_pause_ms: int = DEFAULT_PARAGRAPH_PAUSE_MS,
) -> PreprocessResult:
    """Preprocess raw text before TTS inference.

    Modes:
      - "off": bypass cleaning & pause repair (still applies explicit domain normalizer if passed)
      - "clean_only": Layer 1 content cleaning only
      - "full": Layer 1 content cleaning + Layer 2 punctuation/pause/paragraph repair
    """
    start = perf_counter()
    if mode not in PREPROCESS_MODES:
        raise ValueError("preprocess must be full, clean_only or off")

    raw = text if isinstance(text, str) else ""
    changes = []

    if mode == "off":
        stripped = raw.strip()
        segments = [stripped] if stripped else []
        if normalizer and segments:
            converted = [normalizer(seg) for seg in segments]
            if converted != segments and normalizer_label:
                changes.append(normalizer_label)
            segments = converted
        final_text = "\n\n".join(segments)
        return PreprocessResult(
            raw=raw,
            cleaned=stripped,
            text=final_text,
            segments=segments,
            paragraph_pause_ms=0,
            mode=mode,
            changes=changes,
            skipped=not bool(segments),
            preprocess_ms=round((perf_counter() - start) * 1000, 3),
        )

    cleaned, cleaned_lines, line_flags = _clean_content(raw, changes)

    if mode == "clean_only":
        plain = re.sub(r"\n+", " ", cleaned).strip()
        plain = re.sub(r"[ \t]{2,}", " ", plain)
        segments = [plain] if plain and _HAS_SPEAKABLE_RE.search(plain) else []
        pause_ms = 0
    else:
        segments = _repair_pauses(cleaned_lines, line_flags, changes)
        pause_ms = paragraph_pause_ms if len(segments) > 1 else 0

    if normalizer and segments:
        converted = [normalizer(seg) for seg in segments]
        if converted != segments and normalizer_label:
            changes.append(normalizer_label)
        segments = converted

    final_text = "\n\n".join(segments)
    return PreprocessResult(
        raw=raw,
        cleaned=cleaned,
        text=final_text,
        segments=segments,
        paragraph_pause_ms=pause_ms,
        mode=mode,
        changes=changes,
        skipped=not bool(segments),
        preprocess_ms=round((perf_counter() - start) * 1000, 3),
    )
