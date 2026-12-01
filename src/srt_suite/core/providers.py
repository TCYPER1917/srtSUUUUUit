from __future__ import annotations

import time
from dataclasses import dataclass

import requests
from requests.exceptions import HTTPError

try:
    from deep_translator import GoogleTranslator
    DEEP_TRANSLATOR_AVAILABLE = True
except ImportError:
    DEEP_TRANSLATOR_AVAILABLE = False

try:
    import google.generativeai as genai
    GOOGLE_GENAI_AVAILABLE = True
except ImportError:
    GOOGLE_GENAI_AVAILABLE = False

try:
    import argostranslate.package as _argos_package
    import argostranslate.translate as _argos_translate
    ARGOSTRANSLATE_AVAILABLE = True
except ImportError:
    _argos_package = None
    _argos_translate = None
    ARGOSTRANSLATE_AVAILABLE = False

# Building an argostranslate Translation object reads the package metadata.
# Doing that per cue made long subtitles crawl, so keep the object around.
_OFFLINE_TRANSLATIONS: dict[tuple[str, str], object] = {}


@dataclass(frozen=True)
class ProviderConfig:
    provider: str
    api_key: str
    endpoint: str
    model: str


PROVIDER_DEFAULTS = {
    "Google Translate (Free)": {
        "endpoint": "",
        "model": "google-translate-free",
    },
    "Zhipu AI (GLM-4)": {
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "model": "glm-4",
    },
    "Google Gemini (API)": {
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models",
        "model": "gemini-2.5-flash",
    },
    "Custom (OpenAI-compatible API)": {
        "endpoint": "",
        "model": "",
    },
    "Offline Local (No API Key)": {
        "endpoint": "",
        "model": "",
    },
}

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3-flash-preview",
    "gemini-3.1-pro-preview",
    "gemini-flash-latest",
    "gemini-pro-latest",
]


def build_translation_prompt(text: str, source_language: str, target_language: str) -> str:
    return (
        f"Translate the following subtitle text from {source_language} to {target_language}. "
        "Do not translate timestamps. "
        "Do not add explanations. "
        "Return only the translated subtitle text.\n\n"
        f"{text}"
    )


def translate_text(
    text: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig
) -> str:
    """
    Main translation dispatcher.
    """
    # ✅ Free Google Translate (no API key needed)
    if config.provider.startswith("Google Translate"):
        return _translate_free(text, source_language, target_language)

    # Zhipu AI
    if config.provider.startswith("Zhipu"):
        return _translate_zhipu(text, source_language, target_language, config)

    # Google Gemini API
    if config.provider.startswith("Google Gemini"):
        if not config.api_key:
            raise ValueError("Google Gemini requires API key")
        return _translate_gemini(text, source_language, target_language, config)

    # Custom OpenAI-compatible API
    if config.provider.startswith("Custom"):
        if not config.api_key:
            raise ValueError("Custom provider requires API key")
        if not config.endpoint:
            raise ValueError("Custom provider requires Endpoint URL")
        if not config.model:
            raise ValueError("Custom provider requires Model")
        return _translate_custom(text, source_language, target_language, config)

    # ✅ Offline Local (No API Key) — لا يحتاج api_key/endpoint/model
    if config.provider.startswith("Offline Local"):
        if not ARGOSTRANSLATE_AVAILABLE:
            raise RuntimeError(
                "Offline Local translation requires argostranslate package. "
                "Run: pip install argostranslate"
            )
        return _translate_offline_local(
            text, source_language, target_language, config
        )

    raise ValueError(f"Unsupported provider: {config.provider}")

def _translate_free(text: str, source_language: str, target_language: str) -> str:
    """
    Free Google Translate using deep_translator.
    No API key required, no rate limiting.
    """
    if not DEEP_TRANSLATOR_AVAILABLE:
        raise RuntimeError(
            "deep-translator not installed. "
            "Run: pip install deep-translator"
        )
    
    try:
        translator = GoogleTranslator(
            source=source_language,
            target=target_language
        )
        result = translator.translate(text)
        return result.strip() if result else ""
    except Exception as e:
        # Retry once on failure
        time.sleep(1)
        try:
            translator = GoogleTranslator(
                source=source_language,
                target=target_language
            )
            result = translator.translate(text)
            return result.strip() if result else ""
        except Exception:
            raise RuntimeError(f"Google Translate failed: {str(e)}")


def _translate_zhipu(
    text: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig
) -> str:
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": config.model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "user",
                "content": build_translation_prompt(text, source_language, target_language),
            }
        ],
    }

    max_retries = 5
    base_delay = 1.0

    for attempt in range(max_retries):
        try:
            response = requests.post(
                config.endpoint,
                headers=headers,
                json=payload,
                timeout=60
            )
            
            if response.status_code == 429:
                delay = base_delay * (2 ** attempt)
                time.sleep(delay)
                continue
            
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"].strip()

        except HTTPError as e:
            if e.response.status_code in (429, 500, 503):
                delay = base_delay * (2 ** attempt)
                time.sleep(delay)
                continue
            raise

    raise RuntimeError(f"Zhipu API failed after {max_retries} retries")


def _translate_gemini(
    text: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig
) -> str:
    """
    Use official Google Generative AI SDK or HTTP fallback.
    """
    prompt = build_translation_prompt(text, source_language, target_language)
    
    if GOOGLE_GENAI_AVAILABLE:
        return _translate_gemini_sdk(prompt, config)
    else:
        return _translate_gemini_http(prompt, config)


def _translate_gemini_sdk(prompt: str, config: ProviderConfig) -> str:
    max_retries = 5
    base_delay = 2.0
    
    for attempt in range(max_retries):
        try:
            genai.configure(api_key=config.api_key)
            model = genai.GenerativeModel(config.model)
            response = model.generate_content(prompt)
            
            if response.text:
                return response.text.strip()
            else:
                raise ValueError("Empty response from model")
                
        except Exception as e:
            error_msg = str(e)
            
            if any(code in error_msg for code in ["429", "500", "503", "RESOURCE_EXHAUSTED"]):
                delay = base_delay * (2 ** attempt) + 1.0
                time.sleep(delay)
                continue
            
            if "404" in error_msg or "not found" in error_msg.lower():
                available = _discover_gemini_models(config.api_key, config.endpoint)
                if available:
                    raise ValueError(
                        f"Model '{config.model}' not found. "
                        f"Available: {', '.join(available[:5])}"
                    )
            
            raise
    
    raise RuntimeError(f"Gemini API failed after {max_retries} retries")


def _translate_gemini_http(prompt: str, config: ProviderConfig) -> str:
    base_url = config.endpoint.rstrip("/")
    full_endpoint = f"{base_url}/{config.model}:generateContent?key={config.api_key}"

    headers = {
        "Content-Type": "application/json",
    }

    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": prompt
                    }
                ]
            }
        ]
    }

    max_retries = 5
    base_delay = 2.0

    for attempt in range(max_retries):
        try:
            response = requests.post(
                full_endpoint,
                headers=headers,
                json=payload,
                timeout=60
            )
            
            if response.status_code == 404:
                available = _discover_gemini_models(config.api_key, config.endpoint)
                if available:
                    raise ValueError(
                        f"Model '{config.model}' not found. "
                        f"Available: {', '.join(available[:5])}"
                    )
            
            if response.status_code == 429:
                delay = base_delay * (2 ** attempt) + 1.0
                time.sleep(delay)
                continue
            
            response.raise_for_status()
            data = response.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()

        except HTTPError as e:
            if e.response.status_code in (429, 500, 503):
                delay = base_delay * (2 ** attempt) + 1.0
                time.sleep(delay)
                continue
            raise

    raise RuntimeError(f"Gemini HTTP API failed after {max_retries} retries")


def _translate_custom(
    text: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig
) -> str:
    """
    Generic OpenAI-compatible chat/completions endpoint.

    Works with any provider that exposes an OpenAI-style
    POST {endpoint}/chat/completions with a Bearer API key, e.g.
    Groq, Together, DeepInfra, OpenRouter, vLLM, LM Studio, etc.
    """
    base_url = config.endpoint.rstrip("/")

    # Normalize common base URLs to the chat/completions path.
    if base_url.endswith("/chat/completions"):
        full_endpoint = base_url
    elif base_url.endswith("/v1"):
        # ✅ Bug fix: ".../v1" used to be forwarded as-is, so OpenAI-compatible
        # servers were called at the wrong URL (no /chat/completions suffix).
        full_endpoint = f"{base_url}/chat/completions"
    elif "/chat/completions" in base_url:
        full_endpoint = base_url
    else:
        full_endpoint = f"{base_url}/v1/chat/completions"

    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": config.model,
        "temperature": 0.2,
        "messages": [
            {
                "role": "user",
                "content": build_translation_prompt(text, source_language, target_language),
            }
        ],
    }

    max_retries = 5
    base_delay = 2.0

    for attempt in range(max_retries):
        try:
            response = requests.post(
                full_endpoint,
                headers=headers,
                json=payload,
                timeout=60
            )

            if response.status_code == 429:
                delay = base_delay * (2 ** attempt) + 1.0
                time.sleep(delay)
                continue

            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"].strip()

        except HTTPError as e:
            if e.response.status_code in (429, 500, 503):
                delay = base_delay * (2 ** attempt) + 1.0
                time.sleep(delay)
                continue
            raise

    raise RuntimeError(f"Custom provider API failed after {max_retries} retries")


def _translate_offline_local(
    text: str,
    source_language: str,
    target_language: str,
    config: ProviderConfig
) -> str:
    """
    Offline local translation using argostranslate.

    Runs fully on the user's machine with no API key, no network, and no
    per-request limits. Model names look like "en" or "ar" (source and target
    language codes joined with an underscore, e.g. "en_ar").
    """
    from_code = source_language.lower().strip()
    to_code = target_language.lower().strip()

    if from_code in ("auto", "", "none"):
        raise RuntimeError(
            "Offline Local needs an explicit source language. "
            "Pick the spoken language instead of 'auto'."
        )
    if from_code == to_code:
        return text

    key = (from_code, to_code)
    translation = _OFFLINE_TRANSLATIONS.get(key)
    if translation is None:
        installed = _argos_translate.get_installed_languages()
        from_lang = next((l for l in installed if l.code == from_code), None)
        to_lang = next((l for l in installed if l.code == to_code), None)

        if from_lang is None:
            raise RuntimeError(
                f"Offline language '{from_code}' not installed in argostranslate. "
                "Install it via the app's language manager or with "
                "'argostranslate.package.download_and_install(...)' "
                f"or 'pip install argostranslate'."
            )
        if to_lang is None:
            raise RuntimeError(
                f"Offline language '{to_code}' not installed in argostranslate. "
                "Install it via the app's language manager or with "
                "'argostranslate.package.download_and_install(...)' "
                f"or 'pip install argostranslate'."
            )

        try:
            translation = from_lang.get_translation(to_lang)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"Offline translation failed: {e}") from e
        _OFFLINE_TRANSLATIONS[key] = translation

    try:
        result = translation.translate(text)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Offline translation failed: {str(e)}")

    return result.strip() if result else ""


def _discover_gemini_models(api_key: str, endpoint: str) -> list[str]:
    """
    Discover available models.
    """
    endpoint = (endpoint or "https://generativelanguage.googleapis.com/v1beta/models").rstrip("/")
    if endpoint.endswith("/models") is False and "/models/" not in endpoint:
        endpoint = f"{endpoint}/models"

    try:
        if GOOGLE_GENAI_AVAILABLE:
            genai.configure(api_key=api_key)
            models = []
            for model in genai.list_models():
                if "generateContent" in model.supported_generation_methods:
                    model_name = model.name.replace("models/", "")
                    models.append(model_name)
            return models
        else:
            url = f"{endpoint}?key={api_key}"
            response = requests.get(url, timeout=30)
            response.raise_for_status()
            
            data = response.json()
            models = []
            
            for model in data.get("models", []):
                name = model.get("name", "").replace("models/", "")
                if "generateContent" in model.get("supportedGenerationMethods", []):
                    models.append(name)
            
            return models
    except Exception:
        return []