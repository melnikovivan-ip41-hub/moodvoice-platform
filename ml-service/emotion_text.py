import math
import os
import re
from typing import Dict, List, Optional, Tuple
from transformers import pipeline

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.getenv(
    "TEXT_MODEL_PATH",
    os.path.join(BASE_DIR, "models", "text_emotion_model_xlmr_v2"),
)

CORE_ORDER = ("calm", "joy", "sadness", "stress")

CONTRAST_WORDS = (
    r"але|проте|однак|хоча|зате|натомість|втім|та\s+все\s+ж|"
    r"но|однако|хотя|зато|впрочем"
)

# Контрастні зв'язки (UA + RU): з них завжди починаємо окремий фрагмент
CONTRAST_START_RE = re.compile(
    rf"^(?:{CONTRAST_WORDS})\b",
    re.IGNORECASE,
)

SPLIT_RE = re.compile(
    rf"(?<=[.!?…])\s+|(?=\b(?:{CONTRAST_WORDS})\b)",
    re.IGNORECASE,
)

MOOD_LABELS_UK = {
    "calm": "Спокій",
    "joy": "Радість",
    "sadness": "Смуток",
    "stress": "Тривога / Стрес",
}

CRISIS_PATTERNS = [
    r"не\s+хочу\s+жити",
    r"хочу\s+померти",
    r"покінчити\s+з\s+собою",
    r"накласти\s+на\s+себе\s+руки",
    r"суїцид",
    r"самогубств",
    r"немає\s+сенсу\s+жити",
    r"вбити\s+себе",
    r"заподіяти\s+собі\s+шкод",
    r"не\s+хочу\s+жить",
    r"хочу\s+умереть",
    r"покончить\s+с\s+собой",
    r"суицид",
    r"самоубийств",
    r"убить\s+себя",
    r"kill\s+myself",
    r"end\s+my\s+life",
    r"want\s+to\s+die",
    r"suicide",
    r"self[- ]?harm",
    r"не\s+хочеться\s+жити",
    r"не\s+бачу\s+сенсу\s+жити",
    r"немає\s+сенсу\s+в\s+житті",
    r"не\s+хочется\s+жить",
    r"не\s+вижу\s+смысла\s+жить",
    r"нет\s+смысла\s+жить",
]

CRISIS_SUPPORT_MESSAGE = (
    "Схоже, ви зараз переживаєте дуже складний емоційний стан. "
    "MoodVoice не замінює професійну медичну чи психологічну допомогу. "
    "Будь ласка, зверніться на цілодобову безкоштовну лінію підтримки Lifeline Ukraine за номером 7333 "
    "або за єдиним номером екстреної допомоги 112."
)

_classifier = None


def get_text_classifier():
    global _classifier
    if _classifier is None:
        print(f"Завантаження донавченої NLP-моделі з {MODEL_PATH}...")
        _classifier = pipeline(
            "text-classification",
            model=MODEL_PATH,
            tokenizer=MODEL_PATH,
            top_k=None,
            device=-1,
            truncation=True,
            max_length=160,
        )
        print("NLP-модель готова.")
    return _classifier


def detect_crisis(text: str) -> Tuple[bool, Optional[str]]:
    lowered = text.lower()
    for pattern in CRISIS_PATTERNS:
        if re.search(pattern, lowered):
            return True, CRISIS_SUPPORT_MESSAGE
    return False, None


def _split_into_chunks(text: str, max_chars: int = 220) -> List[str]:
    """Розбиває довгий монолог на смислові фрагменти з розривом по контрастних зв'язках."""
    cleaned = text.strip()
    sentences = [s.strip() for s in SPLIT_RE.split(cleaned) if s.strip()]
    if len(sentences) <= 1:
        return [cleaned]

    chunks: List[str] = []
    current = ""

    for sentence in sentences:
        is_contrast = bool(CONTRAST_START_RE.match(sentence))
        if not current:
            current = sentence
        elif is_contrast or (len(current) + 1 + len(sentence) > max_chars):
            chunks.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}"

    if current:
        chunks.append(current)

    return chunks


def _score_single_chunk(clf, chunk: str) -> Tuple[Dict[str, float], float]:
    result = clf(chunk)
    if isinstance(result, list) and result and isinstance(result[0], list):
        result = result[0]

    raw_scores = {k: 0.0 for k in CORE_ORDER}
    for item in result:
        label = item["label"].lower()
        if label in raw_scores:
            raw_scores[label] = float(item["score"])

    raw_max = max(raw_scores.values())
    total = sum(raw_scores.values())
    if total <= 1e-6:
        return {"calm": 1.0, "joy": 0.0, "sadness": 0.0, "stress": 0.0}, 0.0

    normalized = {k: raw_scores[k] / total for k in CORE_ORDER}
    return normalized, raw_max


def analyze_text_emotions(text: str) -> Tuple[Dict[str, float], float, bool]:
    """
    Повертає:
    - словник ймовірностей по 4 класах (сума = 1.0)
    - confidence (впевненість у домінуючій емоції)
    - is_low_confidence (True, якщо тексту немає або модель не впевнена)
    """
    if not text or len(text.strip()) < 3:
        return {"calm": 1.0, "joy": 0.0, "sadness": 0.0, "stress": 0.0}, 0.0, True

    clf = get_text_classifier()
    chunks = _split_into_chunks(text)

    weighted_sum = {k: 0.0 for k in CORE_ORDER}
    total_weight = 0.0
    max_raw_peak = 0.0

    for chunk in chunks:
        chunk_probs, chunk_peak = _score_single_chunk(clf, chunk)
        # Вага враховує згладжену довжину та силу емоції (chunk_peak^2)
        weight = math.sqrt(max(len(chunk), 1)) * (max(chunk_peak, 0.1) ** 2)
        for k in CORE_ORDER:
            weighted_sum[k] += chunk_probs[k] * weight
        total_weight += weight
        if chunk_peak > max_raw_peak:
            max_raw_peak = chunk_peak

    if total_weight <= 1e-6:
        return {"calm": 1.0, "joy": 0.0, "sadness": 0.0, "stress": 0.0}, 0.0, True

    normalized = {k: round(weighted_sum[k] / total_weight, 3) for k in CORE_ORDER}
    confidence = round(max(normalized.values()), 2)
    is_low_confidence = (confidence < 0.40) or (max_raw_peak < 0.35)

    return normalized, confidence, is_low_confidence