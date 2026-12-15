"""Label-anchored SAI extraction over OCR word boxes from either engine.

Engines:
- Tesseract (primary): tiny binary, TSV word boxes. Preferred when installed.
- RapidOCR (fallback): PaddleOCR detection/recognition models on ONNX via the
  `rapidocr-onnxruntime` package (no PaddlePaddle framework). Used when
  Tesseract is missing or its extraction scores poorly.

Extraction is label-anchored, never coordinate-fixed and never logo-based:
find label token sequences ("STUDENT", "NAME", …), then take the value tokens
to their right on the same text line, stopping at the next label or at the
right-hand column.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from ..config import Config
from .preprocess import load_image, variants
from .quality import LEFT_COLUMN_CUTOFF, QualityMetrics, classify, measure_quality
from .validate import (
    ValidationResult,
    normalize_student_number,
    validate_fields,
)

# key -> (label token sequence, side) ; side "left" values stop at the right column.
LABELS: list[tuple[str, tuple[str, ...], str]] = [
    ("student_name", ("STUDENT", "NAME"), "left"),
    ("student_number", ("STUDENT", "NUMBER"), "left"),
    ("school_email", ("MS", "OFFICE"), "left"),
    ("program", ("PROGRAM", "YEAR", "LEVEL"), "right"),
    ("school_year_term", ("SCHOOL", "YEAR", "AND", "TERM"), "right"),
    ("date", ("DATE",), "right"),
]
_LABEL_KEYS = {key for key, _, _ in LABELS}


class EngineUnavailable(RuntimeError):
    pass


@dataclass
class WordBox:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float  # 0..100

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return max(1.0, self.y1 - self.y0)


@dataclass
class ExtractedSAI:
    fields: dict[str, str] = field(default_factory=dict)
    confidences: dict[str, float] = field(default_factory=dict)
    labels_found: set[str] = field(default_factory=set)
    engine: str = "none"
    variant: str = ""
    score: float = 0.0


@dataclass
class AnalysisResult:
    extracted: ExtractedSAI
    validation: ValidationResult
    metrics: QualityMetrics
    route: str
    reasons: list[str]
    feedback_codes: list[str]


def _norm(token: str) -> str:
    return re.sub(r"[^A-Z0-9/]", "", token.upper())


def _tokenize(words: list[WordBox]) -> list[WordBox]:
    """Split multi-word OCR segments (RapidOCR lines) into single tokens."""
    out: list[WordBox] = []
    for w in words:
        parts = w.text.split()
        if len(parts) <= 1:
            out.append(w)
            continue
        span = max(1.0, w.x1 - w.x0)
        step = span / len(parts)
        for i, part in enumerate(parts):
            out.append(
                WordBox(part, w.x0 + i * step, w.y0, w.x0 + (i + 1) * step, w.y1, w.conf)
            )
    return out


def _cluster_lines(tokens: list[WordBox]) -> list[list[WordBox]]:
    lines: list[list[WordBox]] = []
    for tok in sorted(tokens, key=lambda t: (t.cy, t.x0)):
        placed = False
        for line in lines:
            ref = line[0]
            overlap = min(tok.y1, ref.y1) - max(tok.y0, ref.y0)
            if overlap > 0.4 * min(tok.height, ref.height) or abs(tok.cy - ref.cy) < 0.6 * ref.height:
                line.append(tok)
                placed = True
                break
        if not placed:
            lines.append([tok])
    for line in lines:
        line.sort(key=lambda t: t.x0)
    lines.sort(key=lambda line: line[0].cy)
    return lines


def _find_label_span(tokens: list[WordBox], sequence: tuple[str, ...]) -> tuple[int, int]:
    """(start, end_exclusive) of the label sequence in this line, or (-1, -1).

    Tolerates a stray "/" token inside the label ("PROGRAM / YEAR LEVEL").
    """
    matched = 0
    start = -1
    for i, tok in enumerate(tokens):
        norm = _norm(tok.text)
        if matched > 0 and norm == "/":
            continue
        if matched < len(sequence) and norm == sequence[matched]:
            if start < 0:
                start = i
            matched += 1
            if matched == len(sequence):
                return start, i + 1
        else:
            matched = 0
            start = -1
            if norm == sequence[0]:
                start = i
                matched = 1
                if matched == len(sequence):
                    return start, i + 1
    return -1, -1


def _find_label(tokens: list[WordBox], sequence: tuple[str, ...]) -> int:
    return _find_label_span(tokens, sequence)[0]


def _label_starts(tokens: list[WordBox]) -> set[int]:
    starts: set[int] = set()
    for _, seq, _ in LABELS:
        idx = _find_label(tokens, seq)
        if idx >= 0:
            starts.add(idx)
    return starts


def _clean_value(key: str, tokens: list[WordBox]) -> str:
    text = " ".join(t.text for t in tokens).strip()
    text = text.strip(" :,-")
    if key == "student_number":
        cleaned = normalize_student_number(text)
        # Auto-correct common OCR digit confusions in an all-digits field.
        translated = cleaned.translate(
            str.maketrans({"O": "0", "Q": "0", "o": "0", "I": "1", "l": "1", "|": "1",
                           "Z": "2", "z": "2", "S": "5", "s": "5", "B": "8"})
        )
        digits_only = re.sub(r"[^0-9]", "", translated)
        return digits_only if digits_only else cleaned
    if key == "school_email":
        return text.lower().replace(" ", "")
    if key in {"student_name", "program", "school_year_term", "branch"}:
        return re.sub(r"\s+", " ", text).strip(" ,:")
    return text


def extract_from_words(words: list[WordBox], width: int, height: int) -> ExtractedSAI:
    """Pure extraction over word boxes (unit-testable without any OCR binary)."""
    tokens = _tokenize(words)
    lines = _cluster_lines(tokens)
    result = ExtractedSAI()
    right_column_x = width * LEFT_COLUMN_CUTOFF

    for key, sequence, side in LABELS:
        best: tuple[float, list[WordBox]] | None = None
        for line in lines:
            # Identity labels only count in the top band of the page — this
            # stops the "STUDENT NAME AND SIGNATURE" caption at the bottom
            # from satisfying the name field on cropped-top photos.
            if key in {"student_name", "student_number", "school_email"} and line and line[0].cy / max(1, height) >= 0.40:
                continue
            idx, idx_end = _find_label_span(line, sequence)
            if idx < 0:
                continue
            starts = _label_starts(line)
            value_tokens: list[WordBox] = []
            for tok in line[idx_end:]:
                tok_idx = line.index(tok)
                if tok_idx in starts:
                    break
                if side == "left" and tok.x0 >= right_column_x:
                    break
                value_tokens.append(tok)
            if not value_tokens:
                continue
            # Prefer the highest occurrence (identity band is at the top);
            # a DATE deep in the payment schedule should not win.
            y_rank = line[0].cy / max(1, height)
            if best is None or y_rank < best[0]:
                best = (y_rank, value_tokens)
        if best is not None:
            value_tokens = best[1]
            cleaned = _clean_value(key, value_tokens)
            # The "STUDENT NAME AND SIGNATURE" caption must never satisfy the
            # name field (it appears on cropped photos where the real identity
            # band is gone, and in rotated rescue variants).
            if key == "student_name" and "SIGNATURE" in cleaned.upper():
                continue
            result.fields[key] = cleaned
            result.confidences[key] = sum(t.conf for t in value_tokens) / len(value_tokens)
            result.labels_found.add(key)

    _compact_fallback(lines, width, height, result)

    # Branch (top band only): text after "COLLEGE" on a header line like
    # "STI COLLEGE ORTIGAS-CAINTA". Handles spaceless RapidOCR tokens such as
    # "STICOLLEGEORTIGAS-CAINTA" via compact substring search.
    for line in lines:
        if not line or line[0].cy / max(1, height) > 0.15:
            continue
        matched = False
        for tok in line:
            compact_tok = tok.text.replace(" ", "").upper()
            idx = compact_tok.find("COLLEGE")
            if idx < 0:
                continue
            rest = compact_tok[idx + len("COLLEGE"):]
            m = re.match(r"[^A-Z0-9]*([A-Z][A-Z0-9-]*)", rest)
            if m and 3 <= len(m.group(1)) <= 30 and m.group(1) != "EDUCATION":
                result.fields["branch"] = m.group(1).title()
                matched = True
                break
        if matched:
            break
    if "branch" not in result.fields:
        for line in lines:
            if not line or line[0].cy / max(1, height) > 0.15:
                continue
            normed = [_norm(t.text) for t in line]
            if "COLLEGE" in normed:
                idx = normed.index("COLLEGE")
                rest = line[idx + 1: idx + 4]
                if rest:
                    branch = _clean_value("branch", rest)
                    if branch:
                        result.fields["branch"] = branch.title()
                        break
    return result


_COMPACT_PATTERNS: dict[str, re.Pattern[str]] = {
    "student_name": re.compile(r"STUDENTNAME:?"),
    "student_number": re.compile(r"STUDENTNUMBER:?"),
    "school_email": re.compile(r"MSOFFICE:?"),
    "program": re.compile(r"PROGRAM/?YEARLEVEL:?"),
    "school_year_term": re.compile(r"SCHOOLYEARANDTERM:?"),
    "date": re.compile(r"DATE:"),
}
_IDENTITY_KEYS = {"student_name", "student_number", "school_email"}


def _compact_fallback(lines: list[list[WordBox]], width: int, height: int, result: ExtractedSAI) -> None:
    """Space-insensitive label matching for engines (RapidOCR) that drop
    spaces: 'STUDENTNAME:' / 'PROGRAM/YEARLEVEL:' as single tokens.

    For any field the token matcher missed, search each line's compact
    (space-free, uppercased) text for the label substring, then take the
    compact remainder up to the next label as the value, preserving original
    characters/token boundaries from the OCR segments.
    """
    side_by_key = {key: side for key, _, side in LABELS}
    right_column_x = width * LEFT_COLUMN_CUTOFF
    missing = [k for k in _LABEL_KEYS if k not in result.fields]
    if not missing:
        return
    for line in lines:
        if not line:
            continue
        y_rank = line[0].cy / max(1, height)
        stripped = [t.text.replace(" ", "") for t in line]
        owners: list[tuple[int, int]] = []
        for ti, s in enumerate(stripped):
            owners.extend((ti, off) for off in range(len(s)))
        compact = "".join(stripped).upper()
        matches: list[tuple[int, int, str]] = []
        for key, pat in _COMPACT_PATTERNS.items():
            for m in pat.finditer(compact):
                matches.append((m.start(), m.end(), key))
        if not matches:
            continue
        matches.sort()
        for mi, (_s, e, key) in enumerate(matches):
            if key in result.fields or key not in missing:
                continue
            if key in _IDENTITY_KEYS and y_rank >= 0.40:
                continue
            value_end = matches[mi + 1][0] if mi + 1 < len(matches) else len(compact)
            if value_end <= e:
                continue
            chars: list[str] = []
            confs: list[float] = []
            prev_ti = -1
            for pos in range(e, value_end):
                ti, off = owners[pos]
                if ti != prev_ti:
                    if side_by_key.get(key) == "left" and ti != owners[e][0] and line[ti].x0 >= right_column_x:
                        break
                    if chars:
                        chars.append(" ")
                    if line[ti].conf not in confs:
                        confs.append(line[ti].conf)
                    prev_ti = ti
                chars.append(stripped[ti][off])
            value_text = "".join(chars).strip()
            if not value_text:
                continue
            fake = WordBox(value_text, 0, 0, 1, 1, sum(confs) / len(confs) if confs else 0.0)
            cleaned = _clean_value(key, [fake])
            if key == "student_name" and "SIGNATURE" in cleaned.upper():
                continue
            if cleaned:
                result.fields[key] = cleaned
                result.confidences[key] = fake.conf
                result.labels_found.add(key)


# --- engines -------------------------------------------------------------

_RAPID_ENGINE = None


def tesseract_available(cfg: Config) -> bool:
    cmd = cfg.tesseract_cmd or "tesseract"
    return shutil.which(cmd) is not None or Path(cmd).exists()


def rapid_available() -> bool:
    try:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except (ImportError, ValueError):
        return False


def _tesseract_words(image: Image.Image, cfg: Config) -> list[WordBox]:
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise EngineUnavailable("pytesseract not installed") from exc
    if cfg.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = cfg.tesseract_cmd
    try:
        data = pytesseract.image_to_data(image, config="--psm 6", output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractNotFoundError as exc:
        raise EngineUnavailable("tesseract binary not found") from exc
    words: list[WordBox] = []
    for i, text in enumerate(data.get("text", [])):
        text = (text or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][i])
        except (KeyError, TypeError, ValueError):
            conf = -1.0
        if conf < 0:
            conf = 0.0
        x, y, w, h = (data["left"][i], data["top"][i], data["width"][i], data["height"][i])
        words.append(WordBox(text, float(x), float(y), float(x + w), float(y + h), conf))
    return words


def _rapid_words(image: Image.Image) -> list[WordBox]:
    global _RAPID_ENGINE
    if _RAPID_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise EngineUnavailable("rapidocr-onnxruntime not installed") from exc
        _RAPID_ENGINE = RapidOCR()
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp = tf.name
    try:
        image.save(tmp)
        result, _elapse = _RAPID_ENGINE(tmp)
    except EngineUnavailable:
        raise
    except Exception as exc:  # engine runtime failures degrade gracefully
        raise EngineUnavailable(str(exc)) from exc
    finally:
        Path(tmp).unlink(missing_ok=True)
    words: list[WordBox] = []
    for entry in result or []:
        box, text, score = entry[0], str(entry[1]), float(entry[2])
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        words.append(
            WordBox(text, float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys)), score * 100)
        )
    return words


def _ocrs_executable(cfg: Config) -> str | None:
    if cfg.ocrs_cmd:
        return cfg.ocrs_cmd if Path(cfg.ocrs_cmd).exists() or shutil.which(cfg.ocrs_cmd) else None
    found = shutil.which("ocrs")
    if found:
        return found
    for cand in (Path(".tools/ocrs/bin/ocrs.exe"), Path(".tools/ocrs/bin/ocrs")):
        if cand.exists():
            return str(cand)
    return None


def ocrs_available(cfg: Config) -> bool:
    return _ocrs_executable(cfg) is not None


def _ocrs_words_from_json(data: object) -> list[WordBox]:
    """Parse ocrs --json output: paragraphs -> lines -> words[{text, vertices}]."""
    words: list[WordBox] = []
    if not isinstance(data, dict):
        return words
    for para in data.get("paragraphs", []) or []:
        for line in para.get("lines", []) or []:
            for w in line.get("words", []) or []:
                text = str(w.get("text", "")).strip()
                verts = w.get("vertices") or []
                if not text or len(verts) < 2:
                    continue
                try:
                    xs = [float(p[0]) for p in verts]
                    ys = [float(p[1]) for p in verts]
                except (TypeError, ValueError, IndexError):
                    continue
                conf_raw = w.get("confidence", 80)
                try:
                    conf = float(conf_raw)
                except (TypeError, ValueError):
                    conf = 80.0
                if 0 <= conf <= 1:
                    conf *= 100
                words.append(WordBox(text, min(xs), min(ys), max(xs), max(ys), conf))
    return words


def _ocrs_words(image: Image.Image, cfg: Config) -> list[WordBox]:
    exe = _ocrs_executable(cfg)
    if exe is None:
        raise EngineUnavailable("ocrs binary not found (set OCRS_CMD or install ocrs-cli)")
    with tempfile.TemporaryDirectory() as td:
        img_path = Path(td) / "img.png"
        out_path = Path(td) / "out.json"
        image.save(img_path)
        try:
            proc = subprocess.run(
                [exe, str(img_path), "--json", "-o", str(out_path)],
                capture_output=True, text=True, timeout=180, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EngineUnavailable(str(exc)) from exc
        if proc.returncode != 0 or not out_path.exists():
            raise EngineUnavailable((proc.stderr or "ocrs failed")[:200])
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EngineUnavailable(f"bad ocrs json: {exc}") from exc
    return _ocrs_words_from_json(data)


def paddle_available() -> bool:
    try:
        return importlib.util.find_spec("paddleocr") is not None and importlib.util.find_spec("paddle") is not None
    except (ImportError, ValueError):
        return False


_PADDLE_ENGINE = None


def _paddle_words_from_result(result: object) -> list[WordBox]:
    """Parse PaddleOCR 2.x ocr() output: [page][line] = [box, [text, score]]."""
    words: list[WordBox] = []
    if not result:
        return words
    pages = result if isinstance(result, list) else [result]
    for page in pages:
        if not page:
            continue
        for entry in page:
            try:
                box, text_score = entry[0], entry[1]
                text = str(text_score[0]).strip()
                score = float(text_score[1])
            except (TypeError, ValueError, IndexError):
                continue
            if not text:
                continue
            try:
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
            except (TypeError, ValueError, IndexError):
                continue
            conf = score * 100 if 0 <= score <= 1 else score
            words.append(WordBox(text, min(xs), min(ys), max(xs), max(ys), conf))
    return words


def _paddle_words(image: Image.Image, cfg: Config) -> list[WordBox]:
    global _PADDLE_ENGINE
    if _PADDLE_ENGINE is None:
        try:
            from paddleocr import PaddleOCR
            _PADDLE_ENGINE = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
        except EngineUnavailable:
            raise
        except Exception as exc:
            raise EngineUnavailable(f"paddleocr init failed: {exc}") from exc
    with tempfile.TemporaryDirectory() as td:
        img_path = Path(td) / "img.png"
        image.save(img_path)
        try:
            result = _PADDLE_ENGINE.ocr(str(img_path), cls=True)
        except Exception as exc:
            raise EngineUnavailable(str(exc)) from exc
    return _paddle_words_from_result(result)


def _engine_words(engine: str, image: Image.Image, cfg: Config) -> list[WordBox]:
    if engine == "tesseract":
        return _tesseract_words(image, cfg)
    if engine == "rapid":
        return _rapid_words(image)
    if engine == "ocrs":
        return _ocrs_words(image, cfg)
    if engine == "paddle":
        return _paddle_words(image, cfg)
    raise EngineUnavailable(f"unknown engine {engine!r}")


def _engine_order(cfg: Config) -> list[str]:
    avail_t = tesseract_available(cfg)
    avail_r = rapid_available()
    avail_o = ocrs_available(cfg)
    if cfg.ocr_engine == "tesseract":
        return ["tesseract"] if avail_t else []
    if cfg.ocr_engine == "rapid":
        return ["rapid"] if avail_r else []
    if cfg.ocr_engine == "ocrs":
        return ["ocrs"] if avail_o else []
    if cfg.ocr_engine == "paddle":
        return ["paddle"] if paddle_available() else []
    # auto: tesseract -> rapid. ocrs is opt-in (OCR_ENGINE=ocrs) so rescue
    # attempts don't pay a third engine's subprocess cost by default.
    order: list[str] = []
    if avail_t:
        order.append("tesseract")
    if avail_r:
        order.append("rapid")
    return order


def _score(extracted: ExtractedSAI, cfg: Config) -> float:
    validation = validate_fields(extracted.fields, cfg.domain_whitelist)
    avg_conf = (
        sum(extracted.confidences.values()) / len(extracted.confidences)
        if extracted.confidences
        else 0.0
    )
    return (
        len(extracted.labels_found & _LABEL_KEYS) * 20
        + len(validation.valid_required) * 15
        + avg_conf * 0.3
    )


def _acceptable(extracted: ExtractedSAI, cfg: Config) -> bool:
    validation = validate_fields(extracted.fields, cfg.domain_whitelist)
    return len(extracted.labels_found & _LABEL_KEYS) >= 5 and validation.required_ok


def _snap_email_domain(email: str, cfg: Config) -> str:
    """Snap a near-miss domain onto the whitelist storage (e.g. commas/dashes
    OCR'd instead of dots), only when the compact domain unambiguously ends
    with a whitelisted suffix."""
    if "@" not in email:
        return email
    local, domain = email.rsplit("@", 1)
    domain = domain.strip().lower()
    if any(domain == allowed or domain.endswith("." + allowed) for allowed in cfg.domain_whitelist):
        return email
    compact = re.sub(r"[^a-z0-9]", "", domain)
    for allowed in cfg.domain_whitelist:
        compact_allowed = re.sub(r"[^a-z0-9]", "", allowed)
        if compact.endswith(compact_allowed) and len(compact) > len(compact_allowed):
            prefix = compact[: -len(compact_allowed)]
            return f"{local}@{prefix}.{allowed}"
        if compact == compact_allowed:
            return f"{local}@{allowed}"
    return email


def _apply_corrections(extracted: ExtractedSAI, cfg: Config) -> None:
    email = extracted.fields.get("school_email")
    if email:
        extracted.fields["school_email"] = _snap_email_domain(email, cfg)


def _field_is_valid(key: str, value: str, cfg: Config) -> bool:
    if not value:
        return False
    if key == "branch":
        return True
    validation = validate_fields({key: value}, cfg.domain_whitelist)
    return bool(validation.validity.get(key))


def _merge_candidates(candidates: list[ExtractedSAI], cfg: Config) -> ExtractedSAI:
    """Per-field ensemble: best value per field across all OCR attempts.

    Ranking per field: validates > confidence > overall candidate score.
    Branch uses majority vote (ties -> highest-scoring candidate's branch).
    """
    merged = ExtractedSAI(engine="ensemble", variant="merged")
    if not candidates:
        return merged
    keys = [key for key, _, _ in LABELS]
    for key in keys:
        options = [c for c in candidates if c.fields.get(key)]
        if key == "student_name":
            options = [c for c in options if "SIGNATURE" not in c.fields[key].upper()]
        if not options:
            continue
        best = max(
            options,
            key=lambda c: (
                _field_is_valid(key, c.fields[key], cfg),
                c.confidences.get(key, 0.0),
                c.score,
            ),
        )
        merged.fields[key] = best.fields[key]
        if key in best.confidences:
            merged.confidences[key] = best.confidences[key]
        merged.labels_found.add(key)
    branches = [c.fields["branch"] for c in candidates if c.fields.get("branch")]
    if branches:
        counts: dict[str, int] = {}
        for b in branches:
            counts[b] = counts.get(b, 0) + 1
        top = max(counts.values())
        winners = [b for b, n in counts.items() if n == top]
        merged.fields["branch"] = max(
            (c for c in candidates if c.fields.get("branch") in winners),
            key=lambda c: c.score,
        ).fields["branch"]
    merged.score = _score(merged, cfg)
    return merged


VLM_FIELDS = ("student_name", "student_number", "school_email", "program", "school_year_term", "branch")
VLM_PROMPT = (
    "This is a photo of a Student Assessment Invoice (top section) or possibly another document. "
    "Extract these fields exactly as printed: student_name, student_number, school_email, program, "
    "school_year_term, branch. If the document is not a Student Assessment Invoice or a field is not "
    "visible, use an empty string. Return ONLY a JSON object with those keys. No explanation."
)


def _parse_vlm_json(text: str) -> dict[str, str]:
    """Extract the first JSON object from a VLM response; keep known fields."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(data.get(k, "")).strip() for k in VLM_FIELDS if str(data.get(k, "")).strip()}


def _vlm_fields_from_response(data: object) -> dict[str, str]:
    """OpenAI-compatible chat response -> fields dict (pure, unit-testable)."""
    try:
        content = data["choices"][0]["message"]["content"]  # type: ignore[index]
    except (TypeError, KeyError, IndexError):
        return {}
    return _parse_vlm_json(str(content))


def _vlm_candidate(image_path: str | Path, cfg: Config) -> ExtractedSAI | None:
    """One VLM rescue attempt via an OpenAI-compatible vision endpoint.

    Production target is llama.cpp `llama-server` (same API); Ollama's
    /v1/chat/completions works too for local evaluation. Raises
    EngineUnavailable on any transport/parse failure (rescue is optional).
    """
    image = load_image(image_path)
    if max(image.size) > cfg.vlm_max_image_side:
        image.thumbnail((cfg.vlm_max_image_side, cfg.vlm_max_image_side), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=85)
    data_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    payload = json.dumps({
        "model": cfg.vlm_model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": VLM_PROMPT},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]}],
        "temperature": 0,
        "max_tokens": 300,
    }).encode()
    req = urllib.request.Request(
        cfg.vlm_url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg.vlm_timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise EngineUnavailable(f"vlm request failed: {exc}") from exc
    raw_fields = _vlm_fields_from_response(data)
    if not raw_fields:
        return None
    extracted = ExtractedSAI(engine="vlm", variant="rescue")
    for key, value in raw_fields.items():
        fake = WordBox(value, 0, 0, 1, 1, 70.0)
        extracted.fields[key] = _clean_value(key, [fake])
        extracted.confidences[key] = 70.0
        if key in _LABEL_KEYS:
            extracted.labels_found.add(key)
    _apply_corrections(extracted, cfg)
    extracted.score = _score(extracted, cfg)
    return extracted


def extract_sai_sync(image_path: str | Path, cfg: Config) -> ExtractedSAI:
    """Automated rescue pipeline (see PLAN.md §7):

    clean pass (base, each engine) -> rescue variants per engine ->
    second-engine rescue -> per-field ensemble merge. Returns as soon as any
    single candidate is acceptable; dirty photos that never become acceptable
    still return the merged best-effort extraction for the admin queue.
    """
    image = load_image(image_path)
    engines = _engine_order(cfg)
    var_list = variants(image)
    var_dict = dict(var_list)
    candidates: list[ExtractedSAI] = []
    dead_engines: set[str] = set()

    def attempt(engine: str, variant_name: str) -> ExtractedSAI | None:
        if engine in dead_engines or variant_name not in var_dict:
            return None
        variant = var_dict[variant_name]
        try:
            words = _engine_words(engine, variant, cfg)
        except EngineUnavailable:
            dead_engines.add(engine)
            return None
        extracted = extract_from_words(words, variant.width, variant.height)
        extracted.engine = engine
        extracted.variant = variant_name
        _apply_corrections(extracted, cfg)
        extracted.score = _score(extracted, cfg)
        candidates.append(extracted)
        return extracted

    def variants_for(engine: str) -> list[str]:
        names = [name for name, _ in var_list]
        if engine in {"rapid", "ocrs", "paddle"}:
            # Their detectors handle small rotations natively; skip the
            # ±5°/±10° deskews, keep quarter-turns for sideways/upside-down.
            names = [n for n in names if not (n.startswith("rot+") or n.startswith("rot-"))]
        return names

    # Stage 1: clean pass — base variant on every available engine.
    for engine in engines:
        got = attempt(engine, "base")
        if got is not None and _acceptable(got, cfg):
            return got

    # Stage 2/3: rescue variants, first engine then the fallback engine.
    for engine in engines:
        for name in variants_for(engine):
            if name == "base":
                continue
            got = attempt(engine, name)
            if got is not None and _acceptable(got, cfg):
                return got

    merged = _merge_candidates(candidates, cfg) if candidates else None
    if cfg.vlm_enabled and (merged is None or not _acceptable(merged, cfg)):
        # Final rescue: small VLM via llama-server/Ollama OpenAI-compatible API.
        try:
            vlm = _vlm_candidate(image_path, cfg)
        except EngineUnavailable:
            vlm = None
        if vlm is not None and vlm.fields:
            candidates.append(vlm)
            return _merge_candidates(candidates, cfg)
    if merged is not None:
        return merged
    return ExtractedSAI(engine="none")


def analyze_sai(image_path: str | Path, cfg: Config) -> AnalysisResult:
    """Full pipeline: quality metrics + extraction + validation + routing."""
    image = load_image(image_path)
    metrics = measure_quality(image)
    extracted = extract_sai_sync(image_path, cfg)
    validation = validate_fields(extracted.fields, cfg.domain_whitelist)
    decision = classify(
        extracted.labels_found, validation, extracted.confidences, metrics,
        min_confidence=cfg.ocr_min_field_confidence,
        has_branch=bool(extracted.fields.get("branch")),
    )
    return AnalysisResult(
        extracted=extracted,
        validation=validation,
        metrics=metrics,
        route=decision.route,
        reasons=decision.reasons,
        feedback_codes=decision.feedback_codes,
    )
