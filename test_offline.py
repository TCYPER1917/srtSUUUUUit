import sys
sys.path.insert(0, 'src')
from PyQt6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from srt_suite.gui.tabs.settings_tab import SettingsTab

tab = SettingsTab()
providers = [tab.provider_combo.itemText(i) for i in range(tab.provider_combo.count())]
print('Providers list:', providers)
print('Check Offline in providers:', any('Offline Local' in p for p in providers))
for p in providers:
    is_offline = p.startswith('Offline Local')
    print(f'{p} - is_offline={is_offline}')
tab.close()
