"""استخراج ملفات SRT من الفيديو/الصوت — نسخة طرفية خفيفة (بدون واجهة رسومية).

شغّلها وحدها وهي تسألك عن المسار والنموذج واللغة:

    venv\\Scripts\\python.exe tools\\transcribe_cli.py      (ويندوز)
    venv/bin/python tools/transcribe_cli.py               (Linux / macOS)

أو مرّر الوسائط لتعمل بلا أسئلة (للسكربتات):

    python tools/transcribe_cli.py "C:\\lectures" --model base --language auto --yes

المزايا
-------
* لا تستورد PyQt6 أبدًا: لا واجهة، لا رام إضافية، تعمل على أي طرفية أو SSH.
* نفس محرك Faster-Whisper المستخدم في الواجهة (CPU / int8) بنوافذ ثابتة الذاكرة،
  فملف 6 ساعات يستهلك رامًا أقل من 1 جيجابايت.
* كل نافذة تُكتب في الـ SRT فورًا + ملف حالة ``*.srt.state.json``، وCtrl-C
  يحفظ ما تم ثم يعيد التشغيل استكماله من نفس الثانية.
* الملفات التي عندها SRT أحدث من الفيديو تُتخطى (يمكن إيقاف ذلك).
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


# النص العربي في الوصف والأسئلة يحتاج UTF-8 حتى لو كانت الطرفية cp1252.
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - بعض الطرفيات لا تسمح بذلك
        pass

# تحذيرات huggingface لا تخص المستخدم ولا حاجة لإغراق الطرفية بها.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from srt_suite.core.file_crawler import crawl_media  # noqa: E402
from srt_suite.core.long_media import (  # noqa: E402
    audio_duration,
    free_ram_gb,
    human_duration,
)

# نماذج Whisper المدعومة في هذا المشروع (كلها تعمل على CPU بـ int8).
MODEL_CHOICES = {
    "1": ("tiny", "أسرع وأخف — دقة أقل (الجهاز الضعيف والملفات الطويلة)"),
    "2": ("base", "متوازن — الخيار الموصى به"),
    "3": ("small", "أدق — أبطأ ويحتاج رامًا أكثر"),
}

# نسخ إنجليزية فقط: نفس الحجم ودقة أعلى قليلًا للصوت الإنجليزي.
ENGLISH_ONLY = {"tiny": "tiny.en", "base": "base.en", "small": "small.en"}

LANGUAGE_NAMES = {
    "auto": "كشف تلقائي",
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
    "a": "auto", "تلقائي": "auto", "auto": "auto",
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

BAR = "=" * 60


@dataclass
class CliProfile:
    """أصغر شكل يفهمه محرك التفريغ (نفس حقول Profile + إعدادات الملفات الطويلة)."""

    tier: str = "cli"
    model: str = "base"
    device: str = "cpu"
    cpp_thread_count: int = 0
    buffer_size: int = 16 * 1024 * 1024
    long_media: object | None = None

    def __post_init__(self):
        from srt_suite.core.transcription import LongMediaOptions

        if self.long_media is None:
            self.long_media = LongMediaOptions()


# ---------------------------------------------------------------------------
# الطباعة والتقدّم
# ---------------------------------------------------------------------------

class Reporter:
    """سطر تقدّم واحد يُعاد كتابته + رسائل اللوج فوقه بلا تشويش."""

    def __init__(self) -> None:
        self._line = ""
        # مع إعادة التوجيه إلى ملف لا معنى لسطر متجدّد.
        self._tty = bool(getattr(sys.stdout, "isatty", lambda: False)())

    def _clear(self) -> None:
        if self._line:
            print("\r" + " " * len(self._line) + "\r", end="", flush=True)
            self._line = ""

    def log(self, message: str) -> None:
        self._clear()
        print(message, flush=True)

    def progress(self, path: str, percent: float) -> None:
        if not self._tty:
            return
        line = f"   {Path(str(path)).name}: {percent:5.1f}%"
        pad = max(0, len(self._line) - len(line))
        print("\r" + line + " " * pad, end="", flush=True)
        self._line = line
        if percent >= 100:
            self._clear()

    def newline(self) -> None:
        self._clear()


# ---------------------------------------------------------------------------
# أسئلة الوضع التفاعلي
# ---------------------------------------------------------------------------

def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    return input(f"{prompt}{suffix}: ").strip()


def _ask_bool(prompt: str, default: bool = True) -> bool:
    yes = {"y", "yes", "s", "ن", "نعم", "1", "true"}
    no = {"n", "no", "ل", "لا", "0", "false"}
    while True:
        raw = _ask(prompt, "نعم" if default else "لا").strip().lower()
        if not raw:
            return default
        if raw in yes:
            return True
        if raw in no:
            return False
        print("   أجب بـ نعم / لا (أو Enter للافتراضي).")


def _ask_number(prompt: str, default: float, low: float, high: float) -> float:
    while True:
        raw = _ask(prompt, f"{default:g}")
        if not raw:
            return float(default)
        try:
            value = float(raw)
        except ValueError:
            print("   رقم غير صالح.")
            continue
        if value < low or value > high:
            print(f"   اختر رقمًا بين {low:g} و {high:g}.")
            continue
        return value


def ask_path() -> Path:
    while True:
        raw = _ask("مسار ملف الفيديو/الصوت أو المجلد (اسحب الملف وأفلته هنا)")
        raw = raw.strip('"\'').strip()
        if not raw:
            print("   اكتب مسارًا.")
            continue
        path = Path(raw).expanduser()
        if path.exists():
            return path.resolve()
        print(f"   غير موجود: {path}")


def ask_model(default_model: str = "base") -> str:
    free = free_ram_gb()
    print("\nالنموذج (كلها تعمل على CPU):")
    for key, (name, note) in MODEL_CHOICES.items():
        mark = "*" if name == default_model else " "
        print(f"  {mark}{key}) {name:6s} — {note}")
    print(f"   RAM الحرة على هذا الجهاز: {free:.1f} GB" if free else "   RAM: غير معروفة")

    while True:
        raw = _ask("اختر النموذج", "2" if default_model == "base" else "1").lower()
        if not raw:
            return default_model
        if raw in MODEL_CHOICES:
            return MODEL_CHOICES[raw][0]
        if raw in ("tiny", "base", "small"):
            return raw
        if raw in ("tiny.en", "base.en", "small.en"):
            return raw
        print("   اكتب 1 أو 2 أو 3 (أو اسم النموذج).")


def ask_language(default_language: str = "auto") -> str:
    print("\nلغة الكلام:")
    preview = ", ".join(f"{code}={name}" for code, name in list(LANGUAGE_NAMES.items())[:7])
    print(f"   {preview} ...")
    while True:
        raw = _ask("اللغة (Enter = كشف تلقائي)", LANGUAGE_NAMES.get(default_language, "auto")).lower()
        if not raw:
            return default_language
        code = LANGUAGE_ALIASES.get(raw, raw)
        if code in LANGUAGE_NAMES:
            return code
        print("   لغة غير معروفة. استخدم رمزًا مثل en / ar / fr أو اسمها.")


def ask_advanced() -> dict:
    print("\nخيارات متقدمة:")
    window = _ask_number("طول قطعة الصوت بالدقائق (أصغر = رام أقل)", 5, 1, 30)
    vad = _ask_bool("تخطي الصمت (VAD) — أسرع على الملفات الطويلة", True)
    resume = _ask_bool("استكمال الملفات المقطوعة بدل البدء من الصفر", True)
    skip = _ask_bool("تخطي الملفات التي عندها .srt أحدث من الفيديو", True)
    threads = _ask_number("عدد خيوط المعالج (0 = تلقائي)", 0, 0, 16)
    beam = 5 if _ask_bool("جودة أعلى (beam 5) بدل الأسرع (beam 1)", False) else 1
    return {
        "window_seconds": window * 60.0,
        "vad": vad,
        "resume": resume,
        "skip_existing": skip,
        "threads": int(threads),
        "beam_size": beam,
    }


def interactive(model: str | None, language: str | None) -> tuple[Path, str, str, dict]:
    print(BAR)
    print(" استخراج SRT من الفيديو — نسخة الطرفية (بدون واجهة)")
    print(BAR)

    root = ask_path()

    files = crawl_media(str(root), kind="video")
    if not files:
        print("\nلم أجد أي ملف فيديو/صوت مدعوم في هذا المسار.")
        raise SystemExit(1)

    print(f"\nفي هذا المسار: {len(files)} ملف")
    for name in files[:5]:
        print(f"   - {Path(name).name}")
    if len(files) > 5:
        print(f"   ... و{len(files) - 5} ملفًا آخر")

    free = free_ram_gb()
    cores = os.cpu_count() or 4
    weak = (free is not None and free < 6.0) or cores <= 4
    chosen_model = model or ask_model("tiny" if weak else "base")
    chosen_language = language or ask_language("auto")

    options = {
        "window_seconds": 300.0,
        "vad": True,
        "resume": True,
        "skip_existing": True,
        "threads": 0,
        "beam_size": 1,
    }
    if _ask_bool("\nأتريد ضبط الخيارات المتقدمة؟", False):
        options = ask_advanced()

    return root, chosen_model, chosen_language, options


def _normalize_language(value: str) -> str:
    value = (value or "").strip().lower()
    if not value:
        return "auto"
    code = LANGUAGE_ALIASES.get(value, value)
    return code if code in LANGUAGE_NAMES else value


# ---------------------------------------------------------------------------
# التشغيل
# ---------------------------------------------------------------------------

def transcribe(root: Path, model: str, language: str, options: dict) -> int:
    from srt_suite.core.transcription import LongMediaOptions, transcribe_videos_to_srt

    files = crawl_media(str(root), kind="video")
    if not files:
        print("لم أجد أي ملف مدعوم.")
        return 1

    profile = CliProfile(
        model=model,
        long_media=LongMediaOptions(
            window_seconds=float(options["window_seconds"]),
            vad=bool(options["vad"]),
            resume=bool(options["resume"]),
            beam_size=int(options["beam_size"]),
            threads=int(options["threads"]),
            skip_existing=bool(options["skip_existing"]),
        ),
    )

    reporter = Reporter()
    stop = {"asked": False}

    def on_sigint(_signum, _frame):
        if stop["asked"]:
            raise KeyboardInterrupt
        stop["asked"] = True
        reporter.log(
            "\n! إيقاف مطلوب: سأكمل القطعة الحالية وأحفظ ما تم. "
            "اضغط Ctrl-C مرة أخرى للإنهاء الفوري."
        )

    try:
        signal.signal(signal.SIGINT, on_sigint)
    except (ValueError, OSError):
        pass  # ليس الخيط الرئيسي، أو منصة لا تدعم ذلك

    total_seconds = 0.0
    print(f"\n{len(files)} ملف | النموذج: {model} | اللغة: {language}")
    for name in files:
        try:
            total_seconds += audio_duration(name) or 0.0
        except Exception:  # noqa: BLE001
            pass
    if total_seconds:
        print(f"المدة الكلية: {human_duration(total_seconds)}")

    started = time.time()
    try:
        results = transcribe_videos_to_srt(
            files,
            profile,
            language,
            log=reporter.log,
            should_stop=lambda: stop["asked"],
            progress=reporter.progress,
        )
    except KeyboardInterrupt:
        reporter.newline()
        print("\nأُنهي فورًا. الملفات الجزئية محفوظة، أعد التشغيل لاستكمالها.")
        return 130
    finally:
        reporter.newline()
        try:
            signal.signal(signal.SIGINT, signal.default_int_handler)
        except (ValueError, OSError):
            pass

    done = [item for item in results if item[2] is None and item[1] is not None]
    failed = [item for item in results if item[2] is not None]

    print()
    for video, output, error in results:
        if error:
            print(f"  [فشل] {Path(str(video)).name}: {error}")
        else:
            print(f"  [تم]  {Path(str(output)).name}")

    print(
        f"\nالنتيجة: {len(done)} ملف ناجح، {len(failed)} فاشل، "
        f"الزمن {human_duration(time.time() - started)}."
    )
    print(f"ملفات الـ SRT بجانب الوسائط في: {root if root.is_dir() else root.parent}")

    if stop["asked"]:
        print("توقفت بطلبك. الملفات الجزئية محفوظة — أعد التشغيل للاستكمال.")
        return 130
    return 0 if not failed else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="استخراج SRT من الفيديو/الصوت بدون واجهة رسومية",
    )
    parser.add_argument("root", nargs="?", help="ملف أو مجلد الوسائط")
    parser.add_argument("--model", default=None,
                        help="tiny / base / small (أو tiny.en / base.en / small.en)")
    parser.add_argument("--language", default=None, help="auto / en / ar / ...")
    parser.add_argument("--window", type=float, default=5.0,
                        help="طول قطعة الصوت بالدقائق (افتراضي 5)")
    parser.add_argument("--threads", type=int, default=0, help="0 = تلقائي")
    parser.add_argument("--beam", type=int, default=1, choices=[1, 5])
    parser.add_argument("--no-vad", action="store_true", help="تعطيل تخطي الصمت")
    parser.add_argument("--no-resume", action="store_true", help="البدء من الصفر")
    parser.add_argument("--no-skip", action="store_true",
                        help="إعادة توليد الملفات التي عندها SRT")
    parser.add_argument("--yes", action="store_true", help="بلا سؤال تأكيد")
    args = parser.parse_args()

    model = args.model
    language = _normalize_language(args.language) if args.language else None
    options = {
        "window_seconds": max(1.0, min(30.0, args.window)) * 60.0,
        "vad": not args.no_vad,
        "resume": not args.no_resume,
        "skip_existing": not args.no_skip,
        "threads": max(0, args.threads),
        "beam_size": args.beam,
    }

    interactive_mode = args.root is None
    if interactive_mode:
        try:
            root, model, language, options = interactive(model, language)
        except (EOFError, KeyboardInterrupt):
            print("\nلم يتم إدخال بيانات. شغّل الأداة داخل نافذة طرفية.")
            return 1
    else:
        root = Path(args.root).expanduser().resolve()
        if not root.exists():
            print(f"غير موجود: {root}")
            return 2
        if model is None:
            model = "base"
        if language is None:
            language = "auto"
        print(BAR)
        print(" استخراج SRT من الفيديو — نسخة الطرفية (بدون واجهة)")
        print(BAR)
        print(f"المسار: {root}")
        print(f"النموذج: {model} | اللغة: {language}")

    if not args.yes:
        try:
            if not _ask_bool("\nأبدأ الآن؟", True):
                print("أُلغيت.")
                return 1
        except (EOFError, KeyboardInterrupt):
            print("\nأُلغيت.")
            return 1

    return transcribe(root, model, language, options)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nأُلغيت.")
        raise SystemExit(130)
