from contextlib import closing, contextmanager
from difflib import SequenceMatcher
from pathlib import Path
import re
import sqlite3
import unicodedata


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "asr-data" / "hotwords.sqlite3"
MODEL_PATH = ROOT.parent / "models/asr/x-asr-zipformer-zh-en-punct-int8"
MAX_ACTIVE = 32
MAX_TERMS = 500
HAN = r"\u3400-\u9fff"
TERM = re.compile(rf"[{HAN}A-Za-z0-9]+(?:[ -][{HAN}A-Za-z0-9]+)*")
NUMBER = re.compile(r"[\d零〇一二三四五六七八九十百千万两幺]+(?:[点度节米秒]+)?")
ENGLISH = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,23}")
SUFFIX = re.compile(rf"[{HAN}]{{2,6}}(?:港|海峡|锚地|航道|雷达|码头)")


def normalize_term(value):
    if not isinstance(value, str):
        raise ValueError("请输入热词。")
    term = " ".join(unicodedata.normalize("NFC", value).split())
    if not 2 <= len(term) <= 32 or not TERM.fullmatch(term) or NUMBER.fullmatch(term):
        raise ValueError("热词须为 2–32 个字符的中英文词语，可包含数字或连字符。")
    return term


def suggest(before, after):
    ops = [op for op in SequenceMatcher(None, before, after, autojunk=False).get_opcodes() if op[0] != "equal"]
    if not ops:
        return None
    a, i = ops[0][1], ops[0][3]
    b, j = ops[-1][2], ops[-1][4]
    if i == j or max(b - a, j - i) > 16:
        return None
    for match in ENGLISH.finditer(after):
        if match.start() <= i < j <= match.end():
            return match[0]
    if len(ops) != 1:
        return None
    changed = after[i:j]
    if re.fullmatch(rf"[{HAN}]{{2,10}}", changed) and not NUMBER.fullmatch(changed):
        return changed
    if re.fullmatch(rf"[{HAN}]", changed):
        # One corrected glyph can be part of a longer port or place name.
        for left in range(max(0, i - 1), i + 1):
            for right in range(j + 1, min(len(after), j + 4) + 1):
                if SUFFIX.fullmatch(after[left:right]):
                    return after[left:right]
    return None


class Tokenizer:
    def __init__(self, directory=MODEL_PATH):
        import sentencepiece

        self.bpe = sentencepiece.SentencePieceProcessor(model_proto=(directory / "bpe.model").read_bytes())
        self.tokens = set()
        for line in (directory / "tokens.txt").read_text(encoding="utf-8").splitlines():
            token, _ = line.rsplit(maxsplit=1)
            if not token.startswith("<") and not any(char in token for char in (":", "/")):
                self.tokens.add(token)

    @staticmethod
    def segments(term):
        return re.findall(rf"[{HAN}]|[A-Za-z0-9-]+", term)

    def encode(self, term):
        pieces = [
            self.bpe.id_to_piece(piece)
            for part in self.segments(term)
            for piece in self.bpe.encode(part)
        ]
        if not pieces or len(pieces) > 32 or any(piece not in self.tokens for piece in pieces):
            raise ValueError("当前 X-ASR 词表无法完整编码这个热词。")
        return " ".join(pieces)

    def write_vocab(self, path):
        path.write_text("".join(
            f"{self.bpe.id_to_piece(index)} {self.bpe.get_score(index)}\n"
            for index in range(self.bpe.get_piece_size())
        ), encoding="utf-8")


class Store:
    def __init__(self, path=DB_PATH):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL
                );
                INSERT OR IGNORE INTO settings VALUES (1, 0);
                CREATE TABLE IF NOT EXISTS terms (
                    term TEXT PRIMARY KEY, tokens TEXT, active INTEGER NOT NULL,
                    score REAL NOT NULL, source TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS corrections (
                    ticket TEXT PRIMARY KEY, original TEXT NOT NULL, corrected TEXT NOT NULL,
                    term TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)

    @contextmanager
    def connect(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=0.3)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def state(self):
        with self.connect() as db:
            return {
                "enabled": bool(db.execute("SELECT enabled FROM settings").fetchone()[0]),
                "terms": [dict(row) for row in db.execute("SELECT * FROM terms ORDER BY active DESC, term")],
                "corrections": [dict(row) for row in db.execute(
                    "SELECT original, corrected, term, created_at FROM corrections ORDER BY rowid DESC LIMIT 20"
                )],
            }

    def snapshot(self, mode):
        with self.connect() as db:
            if mode == "default" and not db.execute("SELECT enabled FROM settings").fetchone()[0]:
                return []
            return db.execute("SELECT term, tokens, score FROM terms WHERE active=1 ORDER BY term LIMIT ?",
                              (MAX_ACTIVE,)).fetchall()

    def enable(self, enabled):
        with self.connect(write=True) as db:
            db.execute("UPDATE settings SET enabled=? WHERE id=1", (enabled,))

    def put_term(self, term, tokens, active, score=0.8, source="manual"):
        with self.connect(write=True) as db:
            current = db.execute("SELECT active FROM terms WHERE term=?", (term,)).fetchone()
            if current is None and db.execute("SELECT count(*) FROM terms").fetchone()[0] >= MAX_TERMS:
                raise ValueError("词库已满，请删除不用的词。")
            if active and not (current and current[0]):
                if db.execute("SELECT count(*) FROM terms WHERE active=1").fetchone()[0] >= MAX_ACTIVE:
                    raise ValueError(f"最多同时启用 {MAX_ACTIVE} 条热词。")
            db.execute("""
                INSERT INTO terms VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(term) DO UPDATE SET tokens=excluded.tokens, active=excluded.active, score=excluded.score
                """, (term, tokens, active, score, source))

    def remove(self, term):
        with self.connect(write=True) as db:
            db.execute("DELETE FROM terms WHERE term=?", (term,))

    def correction(self, ticket, original, corrected, term, tokens):
        with self.connect(write=True) as db:
            inserted = False
            if term and db.execute("SELECT count(*) FROM terms").fetchone()[0] < MAX_TERMS:
                inserted = bool(db.execute("INSERT OR IGNORE INTO terms VALUES (?, ?, 0, 0.5, 'correction')",
                                           (term, tokens)).rowcount)
            db.execute("INSERT INTO corrections (ticket, original, corrected, term) VALUES (?, ?, ?, ?)",
                       (ticket, original, corrected, term))
        return inserted
