from PyQt6.QtCore import QSettings, pyqtSignal, QTimer
from PyQt6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QLabel,
)

from ...core.providers import (
    PROVIDER_DEFAULTS,
    ProviderConfig,
    translate_text,
    GEMINI_MODELS,
    _discover_gemini_models,
    ARGOSTRANSLATE_AVAILABLE,
)

try:
    import keyring
except Exception:
    keyring = None


# 🔑 مفاتيح الإعدادات
ACTIVE_PROVIDER_KEY = "active_provider"
DEFAULT_PROVIDER = "Google Translate (Free)"

# 🔑 موديلات افتراضية لكل مزوّد (identifier فقط، مش موديل حقيقي)
OFFLINE_PLACEHOLDER_MODEL = "argostranslate"
FREE_PLACEHOLDER_MODEL = "google-free"
OFFLINE_PLACEHOLDER_API_KEY = "argos-local"
FREE_PLACEHOLDER_API_KEY = "free"


class SettingsTab(QWidget):
    provider_config_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.settings = QSettings("SRT Suite", "SRT Suite")

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.provider_combo = QComboBox()
        self.provider_combo.addItems(PROVIDER_DEFAULTS.keys())

        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText(
            "API key (not needed for free/offline providers)"
        )

        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setPlaceholderText("https://...")

        self.model_combo = QComboBox()
        self.model_combo.addItems(GEMINI_MODELS)
        self.model_combo.setEditable(True)

        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)

        form.addRow("LLM provider", self.provider_combo)
        form.addRow("API key", self.api_key_edit)
        form.addRow("Endpoint URL", self.endpoint_edit)
        form.addRow("Model", self.model_combo)
        form.addRow("", self.info_label)

        layout.addLayout(form)

        buttons_layout = QHBoxLayout()

        test_button = QPushButton("Test Connection")
        test_button.clicked.connect(self._test_connection)

        discover_button = QPushButton("Discover Models")
        discover_button.clicked.connect(self._discover_models)

        save_button = QPushButton("Save Provider Settings")
        save_button.clicked.connect(self._save)

        buttons_layout.addWidget(test_button)
        buttons_layout.addWidget(discover_button)
        buttons_layout.addWidget(save_button)

        layout.addLayout(buttons_layout)
        layout.addStretch(1)

        # 🔑 استرجاع المزوّد النشط من الإعدادات
        saved_provider = str(self.settings.value(ACTIVE_PROVIDER_KEY, "") or "")
        if saved_provider in PROVIDER_DEFAULTS:
            self.provider_combo.setCurrentText(saved_provider)
        else:
            self.provider_combo.setCurrentText(DEFAULT_PROVIDER)

        self.provider_combo.currentTextChanged.connect(self._on_provider_changed)
        self._load_provider(self.provider_combo.currentText())

        # 🔑 تأكيد أخير: بعد ما الواجهة تخلص تهيئة، ابعت الـ config الصحيح
        # للـ worker — يشتغل حتى لو المستخدم دوس Translate فوراً بدون Save.
        QTimer.singleShot(0, self._emit_current_config)

    # ==================================================================
    # Helpers
    # ==================================================================
    def _safe_sync(self):
        try:
            self.settings.sync()
        except Exception:
            pass

    def _resolved_default_model(self, provider: str) -> str:
        if provider.startswith("Offline Local"):
            return OFFLINE_PLACEHOLDER_MODEL
        if provider.startswith("Google Translate"):
            return FREE_PLACEHOLDER_MODEL
        if provider.startswith("Google Gemini"):
            return "gemini-2.5-flash"
        return ""

    def _resolved_default_endpoint(self, provider: str) -> str:
        return str(PROVIDER_DEFAULTS.get(provider, {}).get("endpoint", "") or "")

    def _resolved_model(self) -> str:
        """يرجّع الموديل الحالي من الـ combo، مع fallback دفاعي."""
        provider = self.provider_combo.currentText()

        # جرّب currentText() الأول
        model = self.model_combo.currentText().strip()

        # لو فاضي جرّب lineEdit مباشرة (بعض إصدارات PyQt على combo معطّل)
        if not model:
            le = self.model_combo.lineEdit()
            if le is not None:
                model = le.text().strip()

        if not model:
            model = self._resolved_default_model(provider)

        return model

    def _resolved_api_key(self) -> str:
        provider = self.provider_combo.currentText()
        api_key = self.api_key_edit.text().strip()

        if api_key:
            return api_key
        if provider.startswith("Offline Local"):
            return OFFLINE_PLACEHOLDER_API_KEY
        if provider.startswith("Google Translate"):
            return FREE_PLACEHOLDER_API_KEY
        return ""

    def _emit_current_config(self):
        """يبعت الـ config الحالي عبر الإشارة."""
        try:
            self.provider_config_changed.emit(self.build_config())
        except Exception:
            pass

    # ==================================================================
    # Events
    # ==================================================================
    def _on_provider_changed(self, provider: str):
        # احفظ المزوّد النشط فوراً
        self.settings.setValue(ACTIVE_PROVIDER_KEY, provider)
        self._safe_sync()

        # حمّل الحقول الخاصة به (و_SsaveResolved هتحفظ القيم على القرص)
        self._load_provider(provider)

        # بلّغ باقي التطبيق
        self._emit_current_config()

    def _load_provider(self, provider: str):
        defaults = PROVIDER_DEFAULTS.get(provider, {})

        saved_endpoint = str(self.settings.value(f"{provider}/endpoint", "") or "")
        saved_model = str(self.settings.value(f"{provider}/model", "") or "")

        # ---------------- Endpoint ----------------
        endpoint = saved_endpoint or str(defaults.get("endpoint", "") or "")
        self.endpoint_edit.setText(endpoint)

        # ---------------- Model ----------------
        default_model = self._resolved_default_model(provider)
        model = saved_model or str(defaults.get("model", "") or "") or default_model

        # فعّل الـ combo مؤقتاً لضمان نجاح setEditText
        self.model_combo.setEnabled(True)
        if model in GEMINI_MODELS:
            self.model_combo.setCurrentText(model)
        else:
            self.model_combo.setEditText(model)
            # لو setEditText فشل لأي سبب، حاول مرة تانية عبر lineEdit
            if not self.model_combo.currentText().strip():
                le = self.model_combo.lineEdit()
                if le is not None:
                    le.setText(model)

        # ---------------- API key ----------------
        self.api_key_edit.setText(self._read_secret(provider))

        # ---------------- UI state ----------------
        is_free = provider.startswith("Google Translate")
        is_gemini = provider.startswith("Google Gemini")
        is_custom = provider.startswith("Custom")
        is_offline = provider.startswith("Offline Local")

        self.api_key_edit.setEnabled(not is_free and not is_offline)
        self.endpoint_edit.setEnabled(not is_free and not is_offline)
        self.model_combo.setEnabled(is_gemini or is_custom)

        if is_free:
            self.info_label.setText("✅ Free Google Translate - No API key needed!")
            self.info_label.setStyleSheet("color: green; font-weight: bold;")
        elif is_gemini:
            self.info_label.setText("⚠️ Requires Google AI Studio API key")
            self.info_label.setStyleSheet("color: orange;")
        elif is_custom:
            self.info_label.setText(
                "🔧 Custom OpenAI-compatible API (Groq, Together, OpenRouter, vLLM, ...)"
            )
            self.info_label.setStyleSheet("color: blue; font-weight: bold;")
        elif is_offline:
            if ARGOSTRANSLATE_AVAILABLE:
                self.info_label.setText(
                    "🖥️ Offline Local (argostranslate) - No API key, no limits, "
                    "runs on your machine"
                )
                self.info_label.setStyleSheet("color: green; font-weight: bold;")
            else:
                self.info_label.setText(
                    "❌ Offline Local requires: pip install argostranslate"
                )
                self.info_label.setStyleSheet("color: red; font-weight: bold;")
        else:
            self.info_label.setText("⚠️ Requires API key from provider")
            self.info_label.setStyleSheet("color: orange;")

        # 🔑🔑🔑 ده أهم سطر في الإصلاح الحالي 🔑🔑🔑
        # احفظ القيم المحلولة على القرص فوراً، عشان أي كود خارجي
        # (زي translation worker) بيقرأ QSettings مباشرة يلاقي قيم صحيحة.
        self._persist_resolved(provider, endpoint, model)

    def _persist_resolved(self, provider: str, endpoint: str, model: str):
        """يحفظ القيم المحلولة على القرص."""
        try:
            self.settings.setValue(f"{provider}/endpoint", endpoint)
            self.settings.setValue(f"{provider}/model", model)

            # للـ Offline والـ Free: احفظ placeholder api_key عشان
            # أي validation خارجي على api_key يعدّي.
            if provider.startswith("Offline Local"):
                stored = self.settings.value(f"{provider}/api_key", "")
                if not stored:
                    self.settings.setValue(
                        f"{provider}/api_key", OFFLINE_PLACEHOLDER_API_KEY
                    )
            elif provider.startswith("Google Translate"):
                stored = self.settings.value(f"{provider}/api_key", "")
                if not stored:
                    self.settings.setValue(
                        f"{provider}/api_key", FREE_PLACEHOLDER_API_KEY
                    )

            self.settings.setValue(ACTIVE_PROVIDER_KEY, provider)
            self._safe_sync()
        except Exception:
            pass

    def _read_secret(self, provider: str) -> str:
        if keyring is not None:
            try:
                val = keyring.get_password("SRT Suite", provider)
                if val:
                    return val
            except Exception:
                pass
        return str(self.settings.value(f"{provider}/api_key", "") or "")

    # ==================================================================
    # Actions
    # ==================================================================
    def _test_connection(self):
        provider = self.provider_combo.currentText()

        if provider.startswith("Google Translate"):
            try:
                from deep_translator import GoogleTranslator
                translator = GoogleTranslator(source="en", target="ar")
                result = translator.translate("Hello world")
                QMessageBox.information(
                    self, "Connection Successful",
                    f"Test translation: Hello world → {result}",
                )
            except Exception as e:
                QMessageBox.critical(
                    self, "Connection Failed",
                    f"deep-translator error: {str(e)}",
                )

        elif provider.startswith("Custom"):
            api_key = self.api_key_edit.text().strip()
            endpoint = self.endpoint_edit.text().strip()
            model = self.model_combo.currentText().strip()

            if not api_key:
                QMessageBox.warning(self, "Missing API Key", "Enter API key first.")
                return
            if not endpoint:
                QMessageBox.warning(self, "Missing Endpoint", "Enter Endpoint URL first.")
                return
            if not model:
                QMessageBox.warning(self, "Missing Model", "Enter Model name first.")
                return

            try:
                cfg = ProviderConfig(
                    provider=provider, api_key=api_key,
                    endpoint=endpoint, model=model,
                )
                result = translate_text("Hello world", "en", "ar", cfg)
                QMessageBox.information(
                    self, "Connection Successful",
                    f"Custom provider test translation:\nHello world → {result}",
                )
            except Exception as e:
                QMessageBox.critical(
                    self, "Connection Failed",
                    f"Custom provider error: {str(e)}",
                )

        elif provider.startswith("Offline Local"):
            if not ARGOSTRANSLATE_AVAILABLE:
                QMessageBox.critical(
                    self, "Offline Not Available",
                    "Install argostranslate first:\n  pip install argostranslate",
                )
                return
            try:
                cfg = self.build_config()  # فيه fallback للموديل والـ key
                result = translate_text("Hello world", "en", "ar", cfg)
                QMessageBox.information(
                    self, "Connection Successful",
                    f"Offline Local translation:\nHello world → {result}",
                )
            except Exception as e:
                QMessageBox.critical(
                    self, "Offline Translation Failed",
                    f"Offline error: {str(e)}",
                )

        else:
            # Zhipu/GLM and any other API provider: do a real round-trip with
            # the values currently in the form instead of only checking that a
            # key was typed.
            cfg = self.build_config()
            if not cfg.api_key:
                QMessageBox.warning(self, "Missing API Key", "Enter API key first.")
                return
            try:
                result = translate_text("Hello world", "en", "ar", cfg)
                QMessageBox.information(
                    self, "Connection Successful",
                    f"{provider} test translation:\nHello world → {result}",
                )
            except Exception as e:
                QMessageBox.critical(
                    self, "Connection Failed",
                    f"{provider} error: {str(e)}",
                )

    def _discover_models(self):
        provider = self.provider_combo.currentText()

        if not provider.startswith("Google Gemini"):
            QMessageBox.warning(
                self, "Not Supported",
                "Model discovery only works for Google Gemini API.",
            )
            return

        api_key = self.api_key_edit.text().strip()
        if not api_key:
            QMessageBox.warning(self, "Missing API Key", "Enter API key first.")
            return

        try:
            available = _discover_gemini_models(
                api_key, self.endpoint_edit.text().strip(),
            )
            if available:
                self.model_combo.clear()
                self.model_combo.addItems(available)
                for default_model in ["gemini-2.5-flash", "gemini-1.5-flash"]:
                    if default_model in available:
                        self.model_combo.setCurrentText(default_model)
                        break
                QMessageBox.information(
                    self, "Models Discovered",
                    f"Found {len(available)} available models.",
                )
            else:
                QMessageBox.warning(
                    self, "No Models Found",
                    "Could not find available models. Check API key permissions.",
                )
        except Exception as e:
            QMessageBox.critical(
                self, "Discovery Failed", f"Error: {str(e)}",
            )

    def _save(self):
        # 🔑 ابنِ الـ config من build_config() — ده اللي فيه fallbacks
        #    وبالتالي القيم اللي هتتحفظ هي القيم الفعلية اللي الـ worker هيستخدمها.
        config = self.build_config()
        provider = config.provider

        if config.endpoint and not config.endpoint.startswith(("http://", "https://")):
            QMessageBox.warning(
                self, "Invalid endpoint",
                "Endpoint must start with http:// or https://",
            )
            return

        if provider.startswith("Offline Local") and not ARGOSTRANSLATE_AVAILABLE:
            QMessageBox.warning(
                self, "Offline Not Available",
                "Install argostranslate first:\n  pip install argostranslate",
            )
            return

        # 1) المزوّد النشط
        self.settings.setValue(ACTIVE_PROVIDER_KEY, provider)

        # 2) القيم المحلولة (من config، مش من الـ widget مباشرة)
        self.settings.setValue(f"{provider}/endpoint", config.endpoint)
        self.settings.setValue(f"{provider}/model", config.model)

        # 3) api_key (keyring أولاً)
        if keyring is not None:
            try:
                keyring.set_password("SRT Suite", provider, config.api_key)
                self.settings.remove(f"{provider}/api_key")
            except Exception:
                self.settings.setValue(f"{provider}/api_key", config.api_key)
        else:
            self.settings.setValue(f"{provider}/api_key", config.api_key)

        self._safe_sync()

        # 4) بلّغ باقي التطبيق
        self.provider_config_changed.emit(config)
        QMessageBox.information(self, "Saved", "Provider settings saved.")

    # ==================================================================
    # Config builder (single source of truth)
    # ==================================================================
    def build_config(self) -> ProviderConfig:
        provider = self.provider_combo.currentText()
        endpoint = self.endpoint_edit.text().strip()
        model = self._resolved_model()
        api_key = self._resolved_api_key()

        # للـ Free: الـ endpoint مش مهم، لكن لو فاضي نمرر "" عادي
        if provider.startswith("Google Translate"):
            endpoint = endpoint or ""

        return ProviderConfig(
            provider=provider,
            api_key=api_key,
            endpoint=endpoint,
            model=model,
        )