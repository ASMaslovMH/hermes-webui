"""Instance-wide cosmetics must not depend on one browser's stored preferences."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'static/agent-smith'


def test_every_installed_page_loads_the_same_skin():
    for page in ['index.html', 'share.html', 'project-plan/index.html',
                 'llm-tokens/index.html']:
        html = (ROOT / 'static' / page).read_text()
        assert 'agent-smith/skin.css' in html, page
        assert 'agent-smith/skin.js' in html, page
    login = (ROOT / 'static/login.js').read_text()
    assert 'agent-smith/skin.js' in login
    assert 'agent-smith/skin.css' in login


def test_instance_theme_wins_only_when_explicitly_enabled():
    source = (ROOT / 'static/boot.js').read_text()
    start = source.index('function _normalizeAppearance(theme,skin){')
    end = source.index('// Sync <meta', start)
    harness = '''const window={}; const _LEGACY_THEME_MAP={};
const _VALID_THEMES=new Set(['dark','light','system']);
const _VALID_SKINS=new Set(['default','graphite']);
'''+source[start:end]+'''
const before=_normalizeAppearance('light','graphite');
window.AgentSmithAppearance={enabled:true,skin:'agent-smith',theme:'dark'};
const after=_normalizeAppearance('light','graphite');
console.log(JSON.stringify({before,after}));'''
    run = subprocess.run(['node'], input=harness, text=True, capture_output=True, timeout=15)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {
        'before': {'theme': 'light', 'skin': 'graphite'},
        'after': {'theme': 'dark', 'skin': 'agent-smith'}}


def test_palette_is_shared_accessible_and_non_animated():
    css = (ASSETS / 'skin.css').read_text()
    assert '--bg: #090e0c' in css
    assert '--accent: #70e69a' in css
    assert '--text: #e7eee9' in css
    assert 'animation:' not in css
    assert '@import' not in css
    assert 'portrait.svg' in css
    # Meaningful body/status text remains AA legible on the main surface.
    def luminance(color):
        c = [int(color[i:i+2],16)/255 for i in (1,3,5)]
        c = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in c]
        return sum(a*b for a,b in zip(c,[.2126,.7152,.0722]))
    for foreground in ['#e7eee9','#9bafa3','#70e69a','#f0c77f','#ff9295']:
        assert (luminance(foreground)+.05)/(luminance('#111a16')+.05) >= 4.5


def test_bootstrap_does_not_touch_secrets_history_or_auth():
    source = (ASSETS / 'skin.js').read_text()
    assert 'hermes-agent-smith-previous-appearance' in source
    assert 'AgentSmithAppearance' in source
    assert 'registerHermesSkin' in source
    for forbidden in ['fetch(', 'document.cookie', 'innerHTML', 'localStorage.clear', '/api/']:
        assert forbidden not in source
    svg = (ASSETS / 'portrait.svg').read_text()
    assert '<script' not in svg
    assert 'href=' not in svg
    assert '<svg' in svg
    assert 'Agent Smith' in svg or 'Агент Смит' in svg


def test_personal_portrait_and_small_icon_are_the_previously_created_artwork():
    # Approved assets from the earlier branding conversation, not a new drawing.
    from hashlib import sha256
    expected = {
        ASSETS / 'portrait.svg': '331b27ac3501ec1fc600a834f7b4728635d7042740d0c7e0cfe094a4aa664217',
        ASSETS / 'favicon.svg': 'b6bcad53bc750dab4cdaec39b1c9a7062537176e5db8886397dcae83ddca8321',
        ROOT / 'static/favicon.svg': 'b6bcad53bc750dab4cdaec39b1c9a7062537176e5db8886397dcae83ddca8321',
        ROOT / 'static/favicon.ico': 'be632ff866e71aa901384aa0fd78bee749722345fefe7034fd9a435d4849f84a',
    }
    for path, digest in expected.items():
        assert path.exists(), path
        assert sha256(path.read_bytes()).hexdigest() == digest, path
    source = (ASSETS / 'skin.js').read_text()
    assert "new URL('favicon.svg?v=personal-1',assetBase)" in source
    assert "new URL('portrait.svg',assetBase)" not in source
    css = (ASSETS / 'skin.css').read_text()
    assert 'portrait.svg?v=personal-1' in css
    for page in ['index.html', 'share.html', 'project-plan/index.html',
                 'llm-tokens/index.html', 'login.js']:
        assert 'smith-personal-1' in (ROOT / 'static' / page).read_text(), page
