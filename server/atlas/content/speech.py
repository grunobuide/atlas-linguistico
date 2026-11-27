"""Reconhecimento de fala local (faster-whisper) nas gravações dos cursos e na fala do estudante.

- transcribe_track: transcreve uma faixa com o tempo de cada palavra, uma vez só; a transcrição
  fica no banco pela identidade do arquivo (`audio.track_key`), que sobrevive à reindexação.
- transcribe_bytes: transcreve uma gravação curta do estudante (learn/speaking.py); nada é
  guardado em disco, e o modelo é liberado depois de alguns minutos sem uso.
- find_form: procura a forma de um exemplo nas palavras reconhecidas (sem vogais curtas e com
  alef unificado no árabe, tolerando poucas letras de diferença em formas longas).
- clip_file: recorta o trecho com o ffmpeg (cache em data/audio/clips).

O Whisper recebe a língua do curso. As falas em inglês dos cursos saem como ruído nessa
língua, mas só procuramos formas do livro, com comparação estrita para formas curtas.
"""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from . import audio
from .text import fold, search_form
from ..i18n import N_, tr

# ISO 639-3 (languages.toml) → código do Whisper; línguas sem modelo (irlandês) ficam de fora
WHISPER_LANG = {
    "ara": "ar", "nor": "no", "ces": "cs", "cmn": "zh", "dan": "da", "deu": "de", "ell": "el",
    "eus": "eu", "fas": "fa", "fra": "fr", "hbs": "hr", "hin": "hi", "hun": "hu", "ita": "it",
    "jpn": "ja", "kor": "ko", "pol": "pl", "rus": "ru", "spa": "es", "swa": "sw", "swe": "sv",
    "tur": "tr", "ukr": "uk", "urd": "ur", "vie": "vi", "eng": "en", "fin": "fi", "por": "pt",
}  # fmt: skip

PAD_BEFORE, PAD_AFTER = 0.25, 0.4  # segundos em volta das palavras achadas
MIN_PROB = 0.35  # confiança média mínima das palavras do trecho
MAX_CLIPS = 3  # trechos guardados por exemplo (o primeiro não rejeitado é o usado)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _settings():
    from ..config import get_settings

    return get_settings()


def models_dir() -> Path:
    return _settings().db_path.parent / "models"


@lru_cache(maxsize=1)
def _available() -> tuple[bool, str | None]:
    if importlib.util.find_spec("faster_whisper") is None:
        return False, N_("o faster-whisper não está instalado (uv sync no servidor)")
    if not audio.ffmpeg():
        return False, N_("o ffmpeg não foi encontrado (recorta os trechos)")
    return True, None


def available() -> tuple[bool, str | None]:
    """(pronto, motivo). Não carrega o modelo: só confere as dependências."""
    ok, reason = _available()
    return ok, tr(reason) if reason else None


# ---------------------------------------------------------------- modelo

_model = None
_model_lock = threading.Lock()


def _cuda_dirs() -> list[Path]:
    """Pastas bin/ dos pacotes nvidia-cublas-cu12 e nvidia-cudnn-cu12 (DLLs no Windows)."""
    out = []
    for pkg in ("nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_nvrtc", "nvidia.cuda_runtime"):
        try:
            spec = importlib.util.find_spec(pkg)
        except ModuleNotFoundError:
            continue
        for loc in (spec.submodule_search_locations or []) if spec else []:
            for sub in ("bin", "lib"):
                if (Path(loc) / sub).is_dir():
                    out.append(Path(loc) / sub)
    return out


def _prepare_cuda() -> None:
    dirs = _cuda_dirs()
    if not dirs:
        return
    if sys.platform == "win32":
        for d in dirs:
            os.add_dll_directory(str(d))
    # o CTranslate2 carrega cuBLAS/cuDNN sob demanda, pelo PATH
    os.environ["PATH"] = os.pathsep.join([*map(str, dirs), os.environ.get("PATH", "")])


def _device() -> tuple[str, str]:
    s = _settings()
    device = s.asr_device
    if device == "auto":
        import ctranslate2

        device = "cuda" if ctranslate2.get_cuda_device_count() > 0 and _cuda_dirs() else "cpu"
    compute = s.asr_compute if s.asr_compute != "auto" else ("float16" if device == "cuda" else "int8")
    return device, compute


def load_model():
    """Carrega o modelo (baixa na primeira vez para data/models)."""
    global _model
    with _model_lock:
        if _model is None:
            _prepare_cuda()
            # download por HTTPS comum: o protocolo xet ficou parado em 0 bytes neste Windows,
            # e o HTTPS retoma de onde parou. Lido na importação do huggingface_hub.
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            from faster_whisper import WhisperModel

            device, compute = _device()
            models_dir().mkdir(parents=True, exist_ok=True)
            _model = WhisperModel(
                _settings().asr_model, device=device, compute_type=compute, download_root=str(models_dir())
            )
        return _model


def release_model() -> None:
    """Libera a memória da GPU (o modelo divide a placa com o Ollama)."""
    global _model
    with _model_lock:
        _model = None
    gc.collect()


def loaded() -> bool:
    return _model is not None


IDLE_RELEASE = 600  # segundos sem fala do estudante até liberar o modelo
_idle_timer: threading.Timer | None = None
_last_use = 0.0


def keep_warm() -> None:
    """Depois de uma gravação do estudante: o modelo fica carregado enquanto ele fala e é
    liberado IDLE_RELEASE segundos depois da última gravação."""
    global _idle_timer, _last_use
    import time

    _last_use = time.monotonic()
    if _idle_timer is not None:
        _idle_timer.cancel()
    _idle_timer = threading.Timer(IDLE_RELEASE, _release_if_idle)
    _idle_timer.daemon = True
    _idle_timer.start()


def _release_if_idle() -> None:
    import time

    if time.monotonic() - _last_use >= IDLE_RELEASE - 1:
        release_model()


def model_name() -> str:
    return _settings().asr_model


# ---------------------------------------------------------------- transcrição


SAMPLE_RATE = 16000


class DecodeError(Exception):
    """O arquivo não pôde ser lido como áudio (fica registrado na faixa)."""


def decode(path: Path):
    """Áudio mono a 16 kHz (float32) pelo ffmpeg, que já lê tudo o que os cursos usam (APE, WMA…).

    O decodificador embutido do faster-whisper (PyAV) muda de interface entre versões.
    """
    import numpy as np

    tool = audio.ffmpeg()
    if not tool:
        raise DecodeError(tr("o ffmpeg não foi encontrado"))
    proc = subprocess.run(
        [tool, "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
         "-f", "s16le", "-"],
        capture_output=True, timeout=900,
    )  # fmt: skip
    if proc.returncode != 0 or not proc.stdout:
        raise DecodeError(proc.stderr.decode("utf-8", "replace").strip()[:300] or tr("áudio vazio"))
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


def decode_bytes(data: bytes, *, max_seconds: float = 60):
    """Uma gravação do navegador (WebM/Ogg com Opus, MP4…) pela entrada do ffmpeg, sem arquivo."""
    import numpy as np

    tool = audio.ffmpeg()
    if not tool:
        raise DecodeError(tr("o ffmpeg não foi encontrado"))
    proc = subprocess.run(
        [tool, "-nostdin", "-v", "error", "-i", "pipe:0", "-t", str(max_seconds), "-vn", "-ac", "1",
         "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"],
        input=data, capture_output=True, timeout=60,
    )  # fmt: skip
    if proc.returncode != 0 or not proc.stdout:
        raise DecodeError(proc.stderr.decode("utf-8", "replace").strip()[:300] or tr("áudio vazio"))
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0


FRAME = 0.02  # segundos por quadro na detecção de fala
MIN_GAP = 0.4  # pausa que separa duas falas
MIN_SPEECH = 0.12


def speech_regions(samples) -> list[tuple[float, float]]:
    """Falas separadas por pausas, pela energia do sinal.

    Cada fala é transcrita à parte: numa janela de 30 s com narração em inglês e palavras
    árabes, o Whisper transcreve a primeira língua e pula o resto da janela. O filtro de voz
    do faster-whisper junta as falas de novo numa sequência e tem o mesmo problema.
    """
    import numpy as np

    n = int(SAMPLE_RATE * FRAME)
    k = len(samples) // n
    if not k:
        return []
    db = 20 * np.log10(np.sqrt((samples[: k * n].reshape(k, n) ** 2).mean(axis=1)) + 1e-9)
    threshold = max(float(np.percentile(db, 10)) + 12, -50.0)  # 12 dB acima do ruído de fundo
    voiced = np.flatnonzero(db > threshold)
    if not len(voiced):
        return []
    breaks = np.flatnonzero(np.diff(voiced) * FRAME >= MIN_GAP)
    starts = np.concatenate(([voiced[0]], voiced[breaks + 1]))
    ends = np.concatenate((voiced[breaks], [voiced[-1]]))
    total = len(samples) / SAMPLE_RATE
    return [
        (max(0.0, a * FRAME - 0.15), min(total, (b + 1) * FRAME + 0.2))
        for a, b in zip(starts, ends)
        if (b - a + 1) * FRAME >= MIN_SPEECH
    ]


# frases que o Whisper inventa em silêncio ou música (legendas de vídeos do treino)
_HALLUCINATION = re.compile(
    r"(?i)ترجمة\s+نانسي|نانسي\s+قنقر|اشتركوا\s+في\s+(?:ال)?(?:قناة|فيديو)|لا\s+تنسوا\s+الاشتراك|شكرا\s+للمشاهدة"
    r"|thank(?:s| you) for watching|subscribe|subtitles? by|amara\.org|teksting av|nicolai winther"
    r"|untertitel (?:im auftrag|der amara)|sous-titr"
)


def transcribe_file(path: Path, lang: str) -> tuple[list[list], float]:
    """Palavras [[início, fim, palavra, prob], …] e duração do arquivo."""
    return transcribe_samples(decode(path), lang)


def transcribe_bytes(data: bytes, lang: str, *, max_seconds: float = 60) -> tuple[list[list], float]:
    """Uma gravação do estudante: as palavras reconhecidas e a duração."""
    words, duration = transcribe_samples(decode_bytes(data, max_seconds=max_seconds), lang, whole=True)
    keep_warm()
    return words, duration


def transcribe_samples(samples, lang: str, *, whole: bool = False) -> tuple[list[list], float]:
    """whole: uma fala só, do começo da primeira à última região com voz (gravação do estudante,
    sem narração em outra língua no meio: as pausas entre as palavras não cortam nada)."""
    duration = round(len(samples) / SAMPLE_RATE, 2)
    regions = speech_regions(samples)
    if not regions:
        return [], duration
    if whole:
        regions = [(regions[0][0], regions[-1][1])]
    model = load_model()
    segments, _ = model.transcribe(
        samples,
        language=WHISPER_LANG.get(lang, lang),
        word_timestamps=True,
        beam_size=5,
        clip_timestamps=[t for r in regions for t in r],
        vad_filter=False,
        condition_on_previous_text=False,  # evita repetir frases inventadas de uma fala na outra
    )
    words = [
        [round(w.start, 2), round(w.end, 2), w.word.strip(), round(w.probability, 3)]
        for seg in segments
        if not _HALLUCINATION.search(seg.text)
        for w in (seg.words or [])
        if w.word.strip()
    ]
    return words, duration


def transcript(conn: sqlite3.Connection, key: str) -> dict | None:
    r = conn.execute("SELECT * FROM transcripts WHERE key = ?", (key,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["words"] = json.loads(d["words"]) if d["words"] else []
    return d


def transcribe_track(
    conn: sqlite3.Connection, root: Path, track: sqlite3.Row, lang: str, *, force: bool = False
) -> dict:
    """Transcreve a faixa se ainda não foi transcrita (ou se `force`). Erros ficam guardados."""
    key = audio.track_key(track)
    if not force and (have := transcript(conn, key)):
        return have
    words, duration, error = None, None, None
    try:
        path = audio.track_file(conn, root, track["id"])
    except (LookupError, RuntimeError, OSError) as e:  # extração ou conversão da faixa
        error = str(e)[:300] or type(e).__name__
    else:
        # erros do modelo (GPU, memória) não são da faixa: interrompem a preparação
        try:
            words, duration = transcribe_file(path, lang)
        except (DecodeError, subprocess.TimeoutExpired) as e:
            error = str(e)[:300] or type(e).__name__
    with conn:
        conn.execute(
            """INSERT INTO transcripts (key, material_id, file_id, entry, lang, model, duration, words, error, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET lang = excluded.lang, model = excluded.model,
                 duration = excluded.duration, words = excluded.words, error = excluded.error,
                 created_at = excluded.created_at""",
            (key, track["material_id"], track["file_id"], track["entry"], WHISPER_LANG.get(lang, lang),
             model_name(), duration, json.dumps(words, ensure_ascii=False) if words is not None else None,
             error, _now()),
        )  # fmt: skip
    return transcript(conn, key)


# ---------------------------------------------------------------- forma ↔ palavras ouvidas

_NONLETTER = re.compile(r"[\W\d_]+")
_AR_EXTRA = str.maketrans({"ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي", "ء": ""})
_AR_PREFIX = re.compile(r"^(?:وال|فال|بال|كال|لل|ال)")


def match_key(text: str, lang: str) -> str:
    """Forma comparável: sem vogais curtas árabes, diacríticos latinos, caixa e pontuação."""
    k = _NONLETTER.sub("", fold(search_form(text)).casefold())
    return k.translate(_AR_EXTRA) if lang == "ara" else k


def _bare(k: str) -> str:
    """Sem o artigo árabe (al-kutub ~ kutub), se sobra uma palavra."""
    m = _AR_PREFIX.match(k)
    return k[m.end() :] if m and len(k) - m.end() >= 2 else k


def _max_edits(n: int) -> int:
    # formas curtas só exatas: no árabe sem vogais, singular e plural fracto diferem por uma letra
    return 0 if n <= 5 else 1 if n <= 9 else 2 if n <= 14 else int(n * 0.15)


def _distance(a: str, b: str, limit: int) -> int:
    """Levenshtein com corte: devolve limit + 1 quando passa do limite."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


ALTERNATIVES = re.compile(r"\s*[،,;/]\s*")  # "نسوان، نساء": o livro dá duas formas


def find_form(words: list[list], form: str, lang: str, *, limit: int = MAX_CLIPS) -> list[dict]:
    """Trechos (sem sobreposição) em que a forma é dita, do mais parecido ao menos."""
    alts = [a for a in ALTERNATIVES.split(form) if a.strip()]
    if len(alts) > 1:
        hits = [h for a in alts for h in find_form(words, a, lang, limit=limit)]
        hits.sort(key=lambda h: (-h["score"], -h["prob"]))
        return _non_overlapping(hits, limit)
    target = match_key(form, lang)
    if len(target) < 2 or not words:
        return []
    targets = {target, _bare(target)} if lang == "ara" else {target}
    longest = max(len(t) for t in targets)
    keys = [match_key(w[2], lang) for w in words]
    span = len(form.split()) + 2
    hits = []
    for i, k in enumerate(keys):
        if not k:
            continue
        firsts = {k, _bare(k)} if lang == "ara" else {k}
        rest = ""
        for j in range(i, min(len(words), i + span)):
            if j > i:
                if not keys[j]:
                    continue
                rest += keys[j]
            if len(rest) > longest + 3:
                break
            best = None
            for f in firsts:
                cand = f + rest
                for t in targets:
                    allowed = _max_edits(len(t))
                    d = _distance(cand, t, allowed)
                    if d <= allowed:
                        score = 1 - d / max(len(cand), len(t))
                        best = max(best or 0.0, score)
            if best is None:
                continue
            prob = sum(w[3] for w in words[i : j + 1]) / (j - i + 1)
            if prob < MIN_PROB:
                continue
            hits.append(
                {
                    "start": words[i][0], "end": words[j][1], "score": round(best, 3), "prob": round(prob, 3),
                    "heard": " ".join(w[2] for w in words[i : j + 1]),
                }
            )  # fmt: skip
    hits.sort(key=lambda h: (-h["score"], -h["prob"], h["end"] - h["start"]))
    return _non_overlapping(hits, limit)


def _non_overlapping(hits: list[dict], limit: int) -> list[dict]:
    chosen: list[dict] = []
    for h in hits:
        if all(h["end"] <= c["start"] or h["start"] >= c["end"] for c in chosen):
            chosen.append(h)
        if len(chosen) >= limit:
            break
    return chosen


# ---------------------------------------------------------------- recorte


def clip_track(conn: sqlite3.Connection, clip: sqlite3.Row) -> sqlite3.Row:
    """Faixa atual da transcrição de onde veio o trecho."""
    rows = audio.track_rows(
        conn, "t.file_id = ? AND t.entry IS ?", (clip["file_id"], clip["entry"])
    )
    for r in rows:
        if audio.track_key(r) == clip["transcript"]:
            return r
    raise LookupError(tr("a gravação mudou desde a transcrição; prepare a escuta de novo"))


def clip_file(conn: sqlite3.Connection, root: Path, clip_id: int) -> Path:
    c = conn.execute("SELECT transcript, start, end FROM clips WHERE id = ?", (clip_id,)).fetchone()
    if not c:
        raise LookupError(tr("trecho não encontrado"))
    return segment_file(conn, root, c["transcript"], c["start"], c["end"])


def segment_file(conn: sqlite3.Connection, root: Path, key: str, start: float, end: float) -> Path:
    """O trecho [start, end] (com uma folga em volta) da gravação transcrita `key`, em m4a."""
    c = conn.execute(
        "SELECT key AS transcript, file_id, entry, duration FROM transcripts WHERE key = ?", (key,)
    ).fetchone()
    if not c:
        raise LookupError(tr("trecho não encontrado"))
    start = max(0.0, start - PAD_BEFORE)
    end = end + PAD_AFTER
    if c["duration"]:
        end = min(end, c["duration"])
    length = max(0.2, end - start)
    name = hashlib.sha1(f"{c['transcript']}|{start:.2f}|{end:.2f}".encode()).hexdigest()[:24]
    directory = audio.cache_dir() / "clips"
    out = directory / f"{name}.m4a"
    if out.is_file():
        return out
    tool = audio.ffmpeg()
    if not tool:
        raise RuntimeError(tr("o ffmpeg não foi encontrado"))
    src = audio.track_file(conn, root, clip_track(conn, c)["id"])
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f"{name}.part.m4a"
    fade = min(0.05, length / 4)
    proc = subprocess.run(
        [tool, "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-vn",
         "-af", f"afade=t=in:d={fade:.3f},afade=t=out:st={length - fade:.3f}:d={fade:.3f}",
         "-c:a", "aac", "-b:a", "96k", str(tmp)],
        capture_output=True, timeout=120,
    )  # fmt: skip
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[:300] or "falha no recorte")
    tmp.replace(out)
    return out
