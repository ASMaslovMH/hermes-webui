"""Regression: recording failures must not all claim microphone permission denial."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_capture_errors_are_classified_using_the_actual_exception(tmp_path):
    source = (ROOT / 'static/boot.js').read_text()
    marker = 'function _micToastKeyForCaptureError(error)'
    assert marker in source
    start = source.index(marker)
    helper = source[start:source.index('\n}\n', start) + 2]
    script = tmp_path / 'capture-errors.cjs'
    script.write_text('''const vm=require('node:vm');
const helper=HELPER;
function check(name, ua='', insecure=false){
  return vm.runInNewContext(helper+'; _micToastKeyForCaptureError({name:'+JSON.stringify(name)+'})',{
    navigator:{userAgent:ua},_micOriginNeedsSecureContext:()=>insecure
  });
}
console.log(JSON.stringify({
 denied:check('NotAllowedError'),
 android:check('NotAllowedError','Mozilla/5.0 (Linux; Android 15; Phone; wv) AppleWebKit'),
 missing:check('NotFoundError'), busy:check('NotReadableError'),
 constraints:check('OverconstrainedError'), other:check('AbortError'),
 insecure:check('NotAllowedError','',true)
}));
'''.replace('HELPER', json.dumps(helper)))
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for browser helper execution')
    assert node is not None
    result = subprocess.run([node, str(script)], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == {
        'denied': 'mic_denied', 'android': 'mic_denied_android_app',
        'missing': 'mic_device_unavailable', 'busy': 'mic_device_busy',
        'constraints': 'mic_device_unavailable', 'other': None,
        'insecure': 'mic_insecure_origin',
    }


def test_recording_catch_uses_actual_error_not_a_hardcoded_permission_error():
    source = (ROOT / 'static/boot.js').read_text()
    start = source.index('const captureStream=await navigator.mediaDevices.getUserMedia')
    catch = source[source.index('}catch(err){', start):source.index('async function _toggleMicCapture', start)]
    assert '_micToastKeyForCaptureError(err)' in catch
    assert "_micToastKeyForRecognitionError('not-allowed')" not in catch
    assert "t('mic_error')" in catch
