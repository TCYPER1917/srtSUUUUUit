"""ترجمة ملفات/مجلدات SRT إلى لغة أخرى — تفاعلي أو بسطر أوامر.

شغّله بدون أي وسائط وهو يسألك عن كل شيء:

    python tools/batch_translate_srt.py

أو مرّر الوسائط لتشغيل غير تفاعلي (مفيد للسكربتات):

    python tools/batch_translate_srt.py "C:\\lectures" --source en --target ar --engine google

المحرّكان
---------
* google : نقطة Google المجانية بدون مفتاح، ترسل عدة أسطر في طلب واحد (سريع،
           يحتاج إنترنت). منطق الترجمة نفسه لم يتغيّر.
* local  : argostranslate محليًا بدون إنترنت (أبطأ، مناسب للأسطر القليلة أو
           لمن لا يريد إرسال النص لأي خدمة).

السلوك
------
* يترجم فقط ``*.srt`` ويكتب ``<name>.<lang>.srt`` بجانبه.
* النصوص المتكررة تُترجم مرة واحدة (كاش دائم لكل محرك على حدة).
* ملف منتهٍ يُتخطّى تلقائيًا؛ والمقاطَع له ملف حالة يكمّل منه.
* الترجمة تُكتب تدريجيًا، فأي توقف لا يُفقد العمل السابق.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import requests  # noqa: E402

from srt_suite.core.long_media import (  # noqa: E402
    IncrementalSrtWriter,
    ResumeState,
    human_duration,
)
from srt_suite.core.translation import _existing_cue_count, parse_srt_blocks  # noqa: E402

ENDPOINT = "https://translate.googleapis.com/translate_a/single"
CACHE_DIR = Path.home() / ".srt-suite"
MIN_INTERVAL = 0.25          # ~4 طلبات/ثانية على Google
MAX_BATCH_CHARS = 4500
MAX_BATCH_LINES = 30

LANGUAGE_NAMES = {
    "en": "الإنجليزية",
    "ar": "العربية",
    "fr": "الفرنسية",
    "de": "الألمانية",
    "es": "الإسبانية",
    "it": "الإيطالية",
    "tr": "التركية",
    "ru": "الروسية",
    "zh": "الصينية",
    "ja": "اليابانية",
    "ko": "الكورية",
    "pt": "البرتغالية",
}

LANGUAGE_ALIASES = {
    "english": "en", "انجليزي": "en", "إنجليزي": "en", "انكليزي": "en",
    "arabic": "ar", "عربي": "ar", "عربية": "ar",
    "french": "fr", "فرنسي": "fr",
    "german": "de", "ألماني": "de", "الماني": "de",
    "spanish": "es", "إسباني": "es",
    "italian": "it", "إيطالي": "it",
    "turkish": "tr", "تركي": "tr",
    "russian": "ru", "روسي": "ru",
    "chinese": "zh", "صيني": "zh",
    "japanese": "ja", "ياباني": "ja",
    "korean": "ko", "كوري": "ko",
    "portuguese": "pt", "برتغالي": "pt",
}


# ---------------------------------------------------------------------------
# المحرّكات
# ---------------------------------------------------------------------------

class BaseTranslator:
    engine = "base"
    cache_filename = "cache.json"

    def __init__(self, source: str, target: str, log=print):
        self.source = source
        self.target = target
        self.log = log
        self.requests = 0
        self.failures = 0
        self.cache = self._load_cache()

    @property
    def cache_path(self) -> Path:
        return CACHE_DIR / self.cache_filename

    def _cache_key(self, text: str) -> str:
        # نفس صيغة الكاش القديمة، حتى تُعاد استخدام ترجمات سابقة دون طلبات.
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
        return f"{self.source}>{self.target}:{digest}"

    def _load_cache(self) -> dict:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def save_cache(self) -> None:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.cache_path)
        except Exception:  # noqa: BLE001
            pass

    def translate_batch(self, texts: list[str]) -> list[str]:
        raise NotImplementedError


class GoogleTranslator(BaseTranslator):
    """نفس منطق Google السابق دون أي تغيير: دفعات + تقسيم تلقائي عند الاختلاف."""

    engine = "google"
    cache_filename = "google_web_cache.json"

    def __init__(self, source: str, target: str, log=print):
        super().__init__(source, target, log)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36"
                )
            }
        )
        self._last_request = 0.0

    def _request(self, text: str) -> str:
        params = {
            "client": "gtx",
            "sl": self.source,
            "tl": self.target,
            "dt": "t",
            "q": text,
        }
        delay = 1.0
        for attempt in range(6):
            wait = MIN_INTERVAL - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            try:
                response = self.session.get(ENDPOINT, params=params, timeout=45)
                self.requests += 1
                if response.status_code == 429:
                    self.log(f"    429 rate limit, waiting {delay:.0f}s")
                    time.sleep(max(delay, 20))
                    delay = min(delay * 2, 60)
                    continue
                response.raise_for_status()
                data = response.json()
                parts = []
                for segment in data[0] or []:
                    if segment and segment[0]:
                        parts.append(segment[0])
                return "".join(parts)
            except Exception as exc:  # noqa: BLE001
                if attempt == 5:
                    raise
                self.log(f"    request failed ({type(exc).__name__}: {exc}); retrying")
                time.sleep(delay)
                delay = min(delay * 2, 30)
        return ""

    def translate_batch(self, texts: list[str]) -> list[str]:
        if len(texts) == 1:
            key = self._cache_key(texts[0])
            hit = self.cache.get(key)
            if hit is not None:
                return [hit]
            try:
                out = self._request(texts[0]).strip()
            except Exception as exc:  # noqa: BLE001
                self.log(f"    cue failed: {type(exc).__name__}: {exc}")
                self.failures += 1
                return [texts[0]]
            if not out:
                self.failures += 1
                return [texts[0]]
            self.cache[key] = out
            return [out]

        joined = "\n".join(text.replace("\n", " ").strip() for text in texts)
        if len(joined) > MAX_BATCH_CHARS:
            mid = len(texts) // 2
            return self.translate_batch(texts[:mid]) + self.translate_batch(texts[mid:])

        try:
            out = self._request(joined)
        except Exception as exc:  # noqa: BLE001
            self.log(f"    batch failed ({type(exc).__name__}: {exc}); splitting")
            mid = len(texts) // 2
            return self.translate_batch(texts[:mid]) + self.translate_batch(texts[mid:])

        lines = [line.strip() for line in out.split("\n")]
        if len(lines) == len(texts) and all(line for line in lines):
            for text, line in zip(texts, lines):
                self.cache[self._cache_key(text)] = line
            return lines

        # عدد الأسطر تغيّر (دمج أو تقسيم): نقسّم الدفعة ونعيد.
        mid = len(texts) // 2
        return self.translate_batch(texts[:mid]) + self.translate_batch(texts[mid:])


class LocalTranslator(BaseTranslator):
    """argostranslate محليًا: سطرًا بسطر مع كاش (لا إنترنت، لا مفاتيح)."""

    engine = "local"
    cache_filename = "local_argos_cache.json"

    def __init__(self, source: str, target: str, log=print):
        super().__init__(source, target, log)
        from srt_suite.core.providers import (
            ARGOSTRANSLATE_AVAILABLE,
            ProviderConfig,
            translate_text,
        )

        if not ARGOSTRANSLATE_AVAILABLE:
            raise RuntimeError(
                "argostranslate غير مثبّت في هذه البيئة.\n"
                f'ثبّته بـ:  "{sys.executable}" -m pip install argostranslate'
            )
        self._translate_text = translate_text
        self._config = ProviderConfig(
            provider="Offline Local (No API Key)", api_key="", endpoint="", model=""
        )
        self._check_pair()

    def _check_pair(self) -> None:
        try:
            import argostranslate.translate as at

            installed = {lang.code for lang in at.get_installed_languages()}
        except Exception:  # noqa: BLE001
            return
        missing = [code for code in (self.source, self.target) if code not in installed]
        if missing:
            raise RuntimeError(
                "لغات argostranslate غير المثبّتة: "
                + ", ".join(missing)
                + "\nثبّت الحزمة من داخل بايثون:\n"
                "  import argostranslate.package as p\n"
                "  p.update_package_index()\n"
                "  pkg = next(x for x in p.get_available_packages()\n"
                f"             if x.from_code == '{self.source}' and x.to_code == '{self.target}')\n"
                "  p.install_from_path(pkg.download())"
            )

    def translate_batch(self, texts: list[str]) -> list[str]:
        out: list[str] = []
        for text in texts:
            key = self._cache_key(text)
            hit = self.cache.get(key)
            if hit is not None:
                out.append(hit)
                continue
            try:
                result = self._translate_text(
                    text, self.source, self.target, self._config
                )
                self.requests += 1
            except Exception as exc:  # noqa: BLE001
                self.log(f"    cue failed: {type(exc).__name__}: {exc}")
                self.failures += 1
                out.append(text)
                continue
            if not result or not str(result).strip():
                self.failures += 1
                out.append(text)
                continue
            result = str(result).strip()
            self.cache[key] = result
            out.append(result)
        return out


# ---------------------------------------------------------------------------
# ترجمة ملف واحد
# ---------------------------------------------------------------------------

def _stamp(value: str) -> float:
    value = value.replace(",", ".")
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _timing(header: list[str]) -> tuple[float, float]:
    line = next((h for h in header if "-->" in h), "")
    parts = line.split("-->")
    if len(parts) != 2:
        return 0.0, 0.5
    return _stamp(parts[0].strip()), _stamp(parts[1].strip())


def translate_file(
    path: Path,
    translator: BaseTranslator,
    target_language: str,
    resume: bool = True,
    batch_lines: int = MAX_BATCH_LINES,
) -> tuple[Path, int, int]:
    raw = path.read_text(encoding="utf-8-sig", errors="ignore")
    blocks = parse_srt_blocks(raw)
    total = sum(1 for _b, cue in blocks if cue is not None)

    output = path.with_name(f"{path.stem}.{target_language}.srt")
    state = ResumeState.for_output(output)

    start = 0
    if resume and output.is_file():
        if not state.path.exists() and _existing_cue_count(output) == total:
            print("    مترجم مسبقًا، تم تخطيه", flush=True)
            return output, 0, total
        saved = state.load()
        on_disk = _existing_cue_count(output)
        start = max(0, min(int(saved.get("done") or 0), on_disk))
        if total and start >= total:
            return output, 0, total

    texts: list[str] = []
    cue_no = 0
    for _block, cue in blocks:
        if cue is None:
            continue
        cue_no += 1
        if cue_no <= start or not cue.text.strip():
            continue
        texts.append(cue.text.strip())

    unique = list(dict.fromkeys(texts))
    started = time.time()
    translated: dict[str, str] = {}
    done = 0
    step = max(1, int(batch_lines))
    for i in range(0, len(unique), step):
        chunk = unique[i: i + step]
        results = translator.translate_batch(chunk)
        translated.update(zip(chunk, results))
        done += len(chunk)
        elapsed = time.time() - started
        rate = done / elapsed if elapsed else 0
        remaining = (len(unique) - done) / rate if rate else 0
        print(
            f"    {done}/{len(unique)} سطر فريد "
            f"({elapsed:.0f}ث، متبقي ~{human_duration(remaining)}، "
            f"{translator.requests} طلب)",
            flush=True,
        )
        if done % (step * 10) == 0:
            translator.save_cache()

    writer = IncrementalSrtWriter(output, append=start > 0)
    cue_no = 0
    written = 0
    try:
        for block, cue in blocks:
            if cue is None:
                if cue_no >= start:
                    writer.write_block(block)
                continue
            cue_no += 1
            if cue_no <= start:
                continue
            text = cue.text
            if text.strip():
                text = translated.get(text.strip(), text)
            start_s, end_s = _timing(cue.header)
            if writer.write(start_s, end_s, text):
                written += 1
            if written % 50 == 0:
                writer.flush()
                state.save(
                    source=str(path),
                    source_size=path.stat().st_size,
                    source_mtime=int(path.stat().st_mtime),
                    target_language=target_language,
                    done=cue_no,
                )
    finally:
        writer.close()

    state.save(
        source=str(path),
        source_size=path.stat().st_size,
        source_mtime=int(path.stat().st_mtime),
        target_language=target_language,
        done=cue_no,
    )
    if cue_no >= total:
        state.clear()
    return output, written, total


def find_srt_files(root: Path, target_language: str) -> list[Path]:
    """كل ملفات .srt داخل المجلد وكل المجلدات الفرعية (بأي عمق)."""
    files = sorted(root.rglob("*.srt"))
    suffix = f".{target_language.lower()}.srt"
    return [f for f in files if not f.name.lower().endswith(suffix)]


def _label(path: Path, root: Path) -> str:
    """اسم الملف مع مساره داخل المجلد، حتى تتضح المجلدات الفرعية."""
    if root.is_file():
        return path.name
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# الوضع التفاعلي
# ---------------------------------------------------------------------------

def _normalize_language(value: str) -> str:
    value = value.strip().lower()
    if not value:
        return ""
    if value in LANGUAGE_NAMES:
        return value
    return LANGUAGE_ALIASES.get(value, value)


def ask_language(prompt: str, default: str) -> str:
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        code = _normalize_language(raw)
        if code in LANGUAGE_NAMES:
            return code
        print("   لغة غير معروفة. استخدم رمزًا مثل en / ar / fr أو اسمها.")


def ask_path() -> Path:
    while True:
        raw = input("مسار ملف الـ SRT أو المجلد (اسحب الملف وأفلته هنا): ").strip()
        raw = raw.strip('"\'').strip()
        if not raw:
            print("   اكتب مسارًا.")
            continue
        path = Path(raw).expanduser()
        if path.exists():
            return path.resolve()
        print(f"   غير موجود: {path}")


def ask_engine() -> str:
    print("طريقة الترجمة:")
    print("   1) Google عبر الإنترنت — سريع جدًا (موصى به)")
    print("   2) محلي بدون إنترنت — argostranslate (أبطأ)")
    while True:
        raw = input("اختر [1]: ").strip()
        if raw in ("", "1", "google", "جوجل"):
            return "google"
        if raw in ("2", "local", "محلي"):
            return "local"
        print("   اكتب 1 أو 2.")


def interactive() -> tuple[Path, str, str, str, bool]:
    print("=" * 58)
    print(" ترجمة ملفات SRT — الوضع التفاعلي")
    print("=" * 58)
    source = ask_language("لغة الملف الأصلي (en/ar/...)", "en")
    target = ask_language("اللغة المطلوبة (en/ar/...)", "ar")
    if source == target:
        print("   اللغة الأصلية والهدف متطابقتان، لا شيء لترجمته.")
        raise SystemExit(1)
    path = ask_path()
    engine = ask_engine()
    print(
        f"\n{source} -> {target} | المحرك: {engine} | المسار: {path}\n",
        flush=True,
    )
    return path, source, target, engine, True


# ---------------------------------------------------------------------------
# التشغيل
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="ترجمة SRT تفاعليًا أو بسطر أوامر",
        add_help=True,
    )
    parser.add_argument("root", nargs="?", help="ملف/مجلد SRT")
    parser.add_argument("--source", default=None)
    parser.add_argument("--target", default=None)
    parser.add_argument("--batch", type=int, default=MAX_BATCH_LINES)
    parser.add_argument(
        "--engine", choices=["google", "local"], default=None
    )
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()

    interactive_mode = args.root is None
    if interactive_mode:
        try:
            root, source, target, engine, _ = interactive()
        except EOFError:
            print("\nلم يتم إدخال بيانات. شغّل الأداة من نافذة طرفية.")
            return 1
        resume = not args.no_resume
    else:
        root = Path(args.root).expanduser().resolve()
        source = _normalize_language(args.source or "en") or "en"
        target = _normalize_language(args.target or "ar") or "ar"
        engine = args.engine or "google"
        resume = not args.no_resume
        if not root.exists():
            print(f"غير موجود: {root}")
            return 2

    files = [root] if root.is_file() else find_srt_files(root, target)
    if not files:
        print("لم أجد أي ملف .srt في هذا المسار.")
        return 1

    print(f"{len(files)} ملف، {source} -> {target}، المحرك: {engine}")
    try:
        translator: BaseTranslator = (
            GoogleTranslator(source, target)
            if engine == "google"
            else LocalTranslator(source, target)
        )
    except RuntimeError as exc:
        print(f"\nتعذّر بدء الترجمة:\n{exc}")
        return 3

    grand_total = 0
    started = time.time()
    for index, path in enumerate(files, start=1):
        print(f"[{index}/{len(files)}] {_label(path, root)}", flush=True)
        try:
            output, written, total = translate_file(
                path,
                translator,
                target,
                resume=resume,
                batch_lines=args.batch,
            )
            grand_total += written
            print(f"    -> {output.name} ({written} سطر جديد من {total})", flush=True)
        except KeyboardInterrupt:
            translator.save_cache()
            print("\nتم الإيقاف. أعد التشغيل لتكمل من حيث توقفت.")
            return 130
        except Exception as exc:  # noqa: BLE001
            print(f"    فشل: {type(exc).__name__}: {exc}", flush=True)
        translator.save_cache()

    print(
        f"\nانتهى: {grand_total} سطرًا مكتوبًا، {translator.requests} طلب، "
        f"{translator.failures} سطر فشل، {human_duration(time.time() - started)}."
    )
    print(f"الملفات في: {root if root.is_dir() else root.parent}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nأُلغيت.")
        raise SystemExit(130)
